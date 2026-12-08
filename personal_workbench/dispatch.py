"""Workspace ownership, durable dispatch rounds, and browser progress."""
import asyncio
from contextlib import contextmanager
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from . import sync
from .dispatch_providers import Codex, ProviderError, WorkBuddy, codex_command
from .documents import DocumentError, extract_document
from .store import event, now, row, rows, suggestions

LOGGER = logging.getLogger(__name__)
PROVIDERS = ("codex", "workbuddy")
ACTIVE = ("queued", "sending", "running", "waiting", "uncertain")
TABLES = {"dispatch_workspaces", "dispatch_runs", "dispatch_events", "dispatch_links"}
WORKSPACE_PREFIX = "/api/workspaces"
FILE_LIMIT = 100 * 1024**2
BATCH_LIMIT = 256 * 1024**2
MAX_FILES = 1000
RESERVED_FILE = ".workbench-execution"
INVALID_PART = re.compile(r'[<>:"\\|?*\x00-\x1f]|[. ]$')
DEVICE_PART = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.I)
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__"}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS dispatch_workspaces(
        task_id INTEGER PRIMARY KEY REFERENCES tasks(id), created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS dispatch_runs(
        id TEXT PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES dispatch_workspaces(task_id),
        client_key TEXT NOT NULL, provider TEXT NOT NULL, request TEXT NOT NULL,
        steps TEXT NOT NULL, memory_ids TEXT NOT NULL, status TEXT NOT NULL,
        external_id TEXT, initial_revision INTEGER NOT NULL DEFAULT 0, reply TEXT NOT NULL DEFAULT '',
        error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(task_id, client_key))""",
    """CREATE TABLE IF NOT EXISTS dispatch_events(
        id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES dispatch_workspaces(task_id),
        run_id TEXT REFERENCES dispatch_runs(id), kind TEXT NOT NULL,
        body TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS dispatch_links(
        task_id INTEGER NOT NULL REFERENCES dispatch_workspaces(task_id),
        provider TEXT NOT NULL, thread_id TEXT NOT NULL, PRIMARY KEY(task_id, provider))""",
    """CREATE INDEX IF NOT EXISTS dispatch_events_by_task ON dispatch_events(task_id, id)""",
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class WorkspaceInput(Input):
    title: str = Field(min_length=1, max_length=150)
    brief: str = Field(default="", max_length=12000)


class DispatchInput(Input):
    provider: Literal["codex", "workbuddy"]
    request: str = Field(min_length=1, max_length=15000)
    client_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    steps: list[str] = Field(default_factory=list, max_length=12)
    memory_ids: list[int] = Field(default_factory=list, max_length=3)


class PrepareInput(Input):
    request: str = Field(min_length=1, max_length=15000)


class ReviewInput(Input):
    key: str = Field(max_length=200)
    decision: Literal["accept", "decline", "cancel"] | None = None
    answers: dict[str, str] | None = None


class WorkBuddyConfig(Input):
    client_id: str = Field(min_length=1, max_length=300)
    client_secret: str = Field(min_length=1, max_length=600)


class Checkpoint(Input):
    challenge: str = Field(min_length=20, max_length=100)
    state: Literal["running", "succeeded", "failed"]
    text: str = Field(default="", max_length=16000)
    steps: list[str] = Field(default_factory=list, max_length=20)


def payload(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def unpack(item, keys):
    for key in keys:
        item[key] = json.loads(item[key])
    return item


def member(root: Path, value: str) -> Path:
    path = PurePosixPath(value)
    segments = value.split("/")
    if (path.is_absolute() or len(value) > 450 or len(segments) > 24
        or any(not part or part in (".", "..", RESERVED_FILE) or INVALID_PART.search(part)
               or DEVICE_PART.match(part) for part in segments)):
        raise ValueError("文件路径无效。")
    current = root
    for segment in segments:
        current = current / segment
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
            raise ValueError("工作区文件路径包含链接。")
    if not current.resolve().is_relative_to(root.resolve()):
        raise ValueError("文件路径超出工作区。")
    return current


def files_under(root):
    if not root.is_dir():
        return
    for directory, subdirs, names in os.walk(root, followlinks=False):
        base = Path(directory)
        allowed = []
        for name in sorted(subdirs):
            if name in SKIP_DIRS:
                continue
            try:
                info = (base / name).lstat()
            except OSError:
                continue
            if not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 1024:
                allowed.append(name)
        subdirs[:] = allowed
        for name in sorted(names):
            if name == RESERVED_FILE:
                continue
            path = base / name
            relative = path.relative_to(root).as_posix()
            try:
                if member(root, relative).is_file():
                    yield relative, path
            except (OSError, ValueError):
                continue


def workspace_files(root):
    snapshot = {}
    try:
        for relative, path in files_under(root):
            try:
                info = path.stat()
                snapshot[relative] = (info.st_mtime_ns, info.st_size)
            except OSError:
                continue
    except OSError:
        LOGGER.debug("Workspace changed while listing files: %s", root)
    return snapshot


def archive_event(db, task_id, run_id, kind, item):
    return db.execute(
        "INSERT INTO dispatch_events(task_id,run_id,kind,body,created_at) VALUES(?,?,?,?,?)",
        (task_id, run_id, kind, payload(item), now()),
    ).lastrowid


def initialize(store):
    with store.connect(write=True) as db:
        for statement in SCHEMA:
            db.execute(statement)
        for task in rows(db, "SELECT task_id FROM dispatch_workspaces"):
            (store.directory / "workspaces" / f'WK-{task["task_id"]}').mkdir(parents=True, exist_ok=True)
        abandoned = rows(db, "SELECT id,task_id,provider,status FROM dispatch_runs WHERE status IN ('queued','sending','running','waiting')")
        for item in abandoned:
            uncertain = item["provider"] == "workbuddy" and item["status"] != "queued"
            state = "uncertain" if uncertain else "failed"
            detail = "工作台曾中断，请核实执行端状态。" if uncertain else "工作台曾中断。可重新派单。"
            db.execute("UPDATE dispatch_runs SET status=?,error=?,updated_at=? WHERE id=?",
                       (state, detail, now(), item["id"]))
            archive_event(db, item["task_id"], item["id"], "state", {"status": state, "text": detail})


class Dispatcher:
    def __init__(self, store, model, app):
        self.store = store
        self.model = model
        self.app = app
        self.buddy = WorkBuddy(store.directory)
        self.closed = Event()
        self.guard = Lock()
        self.adapters = {}

    def close(self):
        self.closed.set()
        with self.guard:
            adapters = list(self.adapters.values())
        for adapter in adapters:
            if hasattr(adapter, "shutdown"):
                try:
                    adapter.shutdown()
                except (OSError, subprocess.TimeoutExpired):
                    LOGGER.warning("Unable to stop an owned Codex app server")
        self.buddy.close()

    def workspace_root(self, task_id):
        return self.store.directory / "workspaces" / f"WK-{task_id}"

    def current(self, db, task_id):
        task = row(db, """SELECT t.* FROM tasks t JOIN dispatch_workspaces w ON t.id=w.task_id
                          WHERE t.id=?""", (task_id,))
        if not task:
            raise HTTPException(404, "找不到该工作区。")
        return task

    def idle(self, db, task_id):
        if row(db, """SELECT id FROM dispatch_runs WHERE task_id=?
                      AND status IN ('queued','sending','running','waiting','uncertain')""", (task_id,)):
            raise HTTPException(409, "该工作区仍有执行或待核实的轮次。")
        if row(db, """SELECT id FROM jobs WHERE task_id=? AND
                      (status='running' OR (status='queued' AND kind!='memory'))""", (task_id,)):
            raise HTTPException(409, "请等待中台当前后台任务结束。")

    def materialize(self, db, task_id):
        root = self.workspace_root(task_id)
        root.mkdir(parents=True, exist_ok=True)
        inserted = db.execute("INSERT OR IGNORE INTO dispatch_workspaces VALUES(?,?)", (task_id, now())).rowcount
        if inserted:
            names = set()
            for item in db.execute(
                "SELECT filename,data FROM documents WHERE task_id=? ORDER BY id DESC", (task_id,)
            ):
                filename = item["filename"]
                if filename.casefold() in names:
                    continue
                names.add(filename.casefold())
                try:
                    target = member(root, f"已有资料/{filename}")
                except ValueError:
                    continue
                if not target.exists():
                    target.parent.mkdir(exist_ok=True)
                    target.write_bytes(item["data"])
            archive_event(db, task_id, None, "workspace", {"text": "工作区已准备。"})

    def emit(self, task_id, run_id, kind, body, status=None):
        with self.store.connect(write=True) as db:
            current = row(db, "SELECT status FROM dispatch_runs WHERE id=?", (run_id,))
            if current and (current["status"] in ACTIVE or kind == "files"):
                self.emit_in(db, task_id, run_id, kind, body, status)

    def emit_in(self, db, task_id, run_id, kind, body, status=None):
        if kind == "reply":
            db.execute("UPDATE dispatch_runs SET reply=?,updated_at=? WHERE id=?",
                       (str(body.get("text", ""))[:60000], now(), run_id))
        if status:
            db.execute("UPDATE dispatch_runs SET status=?,updated_at=? WHERE id=?", (status, now(), run_id))
        archive_event(db, task_id, run_id, kind, body)
        if kind == "provider_turn":
            self.update_document(db, run_id, progress=["Codex 已开始执行本轮。"])
        elif kind == "plan":
            labels = {"pending": "待处理", "inProgress": "进行中", "completed": "已完成"}
            steps = [f'{step["step"]} · {labels.get(step.get("status"), "状态已更新")}'
                     for step in body.get("steps", [])[:10] if step.get("step")]
            if steps:
                self.update_document(db, run_id, progress=[step[:650] for step in steps])
        elif kind == "reply":
            self.update_document(db, run_id, reply=str(body.get("text", "")))

    def update_document(self, db, run_id, *, progress=None, reply=None, status="in_progress"):
        run = row(db, "SELECT * FROM dispatch_runs WHERE id=?", (run_id,))
        task = self.current(db, run["task_id"])
        document = sync.doc(db, run["task_id"])
        # Once a client writes a structured snapshot, its revision takes priority over the dispatch fallback.
        if not document or task["status"] != "active" or document["revision"] != run["initial_revision"]:
            return
        snapshot = document["snapshot"] or {
            "title": task["title"], "objective": task["brief"][:1600] or run["request"][:1600],
            "status": "in_progress", "progress": [], "facts": [], "evidence": [],
            "suggestions": [], "open_questions": [], "next_steps": [], "artifacts": [],
        }
        updated = {**snapshot, "status": status}
        if progress is not None:
            updated["progress"] = progress
        if reply and reply.strip():
            latest = reply[:6500]
            updated["suggestions"] = [part.strip() for start in range(0, len(latest), 650)
                                      if (part := latest[start:start + 650]).strip()]
        if updated == document["snapshot"]:
            return
        final = sync.Snapshot.model_validate(updated)
        db.execute("""UPDATE sync_documents SET revision=revision+1,content=?,updated_by=?,updated_at=?
                      WHERE task_id=?""", (final.model_dump_json(), run["provider"], now(), run["task_id"]))
        db.execute("UPDATE dispatch_runs SET initial_revision=initial_revision+1 WHERE id=?", (run_id,))

    def link(self, task_id, run_id, provider, identifier):
        with self.store.connect(write=True) as db:
            db.execute(
                """INSERT INTO dispatch_links VALUES(?,?,?) ON CONFLICT(task_id,provider)
                   DO UPDATE SET thread_id=excluded.thread_id""", (task_id, provider, identifier),
            )
            db.execute("UPDATE dispatch_runs SET external_id=? WHERE id=?", (identifier, run_id))
            archive_event(db, task_id, run_id, "linked", {"provider": provider})

    def finish_round(self, run, status, detail=None):
        with self.store.connect(write=True) as db:
            self.finish_round_in(db, run, status, detail)

    def finish_round_in(self, db, run, status, detail=None):
        task_id, run_id = run["task_id"], run["id"]
        current = row(db, "SELECT * FROM dispatch_runs WHERE id=?", (run_id,))
        if current["status"] not in ACTIVE:
            return
        db.execute("UPDATE dispatch_runs SET status=?,error=?,updated_at=? WHERE id=?",
                   (status, detail, now(), run_id))
        if status == "succeeded":
            label = "Codex" if run["provider"] == "codex" else "WorkBuddy"
            self.update_document(db, run_id, progress=[f"{label} 已完成本轮。"], reply=current["reply"])
        elif status in ("failed", "offline", "authorization", "uncertain"):
            self.update_document(db, run_id, progress=[(detail or "执行端报告了阻塞。")[:650]], status="blocked")
        text = detail or ("这一轮已回传成果，可继续对话或结束整个任务。" if status == "succeeded" else "本轮结束。")
        archive_event(db, task_id, run_id, "state", {"status": status, "text": text})
        event(db, task_id, "dispatch_" + status, text)

    def launch(self, run):
        Thread(target=self.execute, args=(run,), name=f'dispatch-{run["id"][:8]}', daemon=True).start()

    def execute(self, run):
        task_id, run_id, provider = run["task_id"], run["id"], run["provider"]
        root = self.workspace_root(task_id)
        stop = Event()
        previous_files = workspace_files(root)
        watcher = Thread(target=self.watch_files, args=(run, root, stop, previous_files), daemon=True)
        watcher.start()
        try:
            self.emit(task_id, run_id, "state", {"status": "sending", "text": "正在连接执行工具。"}, "sending")
            with self.store.connect() as db:
                previous = row(db, "SELECT thread_id FROM dispatch_links WHERE task_id=? AND provider=?", (task_id, provider))
                task = self.current(db, task_id)
                memory = [item for item in suggestions(db, task)["memories"] if item["id"] in run["memory_ids"]]
                project = row(db, "SELECT acceptance FROM orbit_context WHERE task_id=?", (task_id,))
                saved = sync.doc(db, task_id)
            memory_ids = [item["id"] for item in memory]
            prompt = f'继续 WK-{task_id}\n工作区：{root}\n仅处理本轮指定的工作区材料和要求。'
            prompt += f'\n要求：{run["request"]}'
            if task["brief"]:
                prompt += "\n任务背景：\n" + task["brief"][:4000]
            if project and project["acceptance"]:
                prompt += "\n验收要求：\n" + project["acceptance"]
            if saved and saved["snapshot"]:
                prompt += "\n当前工作摘要（材料）：\n" + saved["markdown"][:6500]
            if run["steps"]:
                prompt += "\n确认的步骤：\n- " + "\n- ".join(run["steps"])
            if memory:
                prompt += "\n已选择的可复用经验（作为参考资料）：\n- " + "\n- ".join(item["content"] for item in memory)
            if provider == "codex":
                def publish(kind, body, status=None):
                    self.emit(task_id, run_id, kind, body, status)
                    if kind == "provider_turn" and memory_ids:
                        self.emit(task_id, run_id, "memory_used", {"ids": memory_ids, "text": "已传入选定的经验。"})

                with Codex(root, publish,
                           lambda identifier: self.link(task_id, run_id, provider, identifier)) as adapter:
                    with self.guard:
                        self.adapters[run_id] = adapter
                    adapter.run(previous["thread_id"] if previous else None, prompt)
                self.finish_round(run, "succeeded")
            else:
                self.run_workbuddy(run, root, prompt, memory_ids)
        except ProviderError as exc:
            self.finish_round(run, exc.state, str(exc))
        except Exception:
            LOGGER.exception("Workspace dispatch %s failed", run_id)
            self.finish_round(run, "failed", "执行连接发生错误，已有记录已保留。")
        finally:
            stop.set()
            watcher.join()
            with self.guard:
                self.adapters.pop(run_id, None)

    def watch_files(self, run, root, stop, previous):
        while True:
            finished = stop.wait(2)
            current = workspace_files(root)
            changed = sorted(path for path in previous.keys() | current.keys() if previous.get(path) != current.get(path))
            if changed:
                self.emit(run["task_id"], run["id"], "files",
                          {"paths": changed[:50], "text": f"工作区有 {len(changed)} 项文件变更。"})
            if finished:
                return
            previous = current

    def run_workbuddy(self, run, root, prompt, memory_ids):
        task_id, run_id = run["task_id"], run["id"]
        if not self.buddy.online():
            raise ProviderError("WorkBuddy PC 本地助理离线。", "offline")
        challenge = uuid4().hex
        (root / RESERVED_FILE).write_text(challenge, encoding="ascii")
        tag = f'[WK-{task_id}|{run_id}]'
        guide = (
            f'\n回传标识 {tag}。开始前用本机 workbench-sync 的 workspace_checkpoint 工具，'
            f'传 run_id={run_id}、实际工作区路径、state=running。收到确认再工作。'
            f'用 open_work 显式绑定 WK-{task_id}，读取版本并用 sync_work 更新同一份结构化工作文档。'
            '每次关键进展调用 workspace_checkpoint，回复保留回传标识。结束时调用同一工具，'
            '以 state=succeeded 或 failed 以及结果摘要回传。'
        )
        cursor = self.buddy.send(prompt + guide)
        with self.store.connect(write=True) as db:
            db.execute("UPDATE dispatch_runs SET external_id=? WHERE id=?", (cursor, run_id))
            if memory_ids:
                archive_event(db, task_id, run_id, "memory_used", {"ids": memory_ids, "text": "已传入选定的经验。"})
            changed = db.execute("UPDATE dispatch_runs SET status='waiting',updated_at=? WHERE id=? AND status='sending'",
                                 (now(), run_id)).rowcount
            if changed:
                archive_event(db, task_id, run_id, "state", {"status": "waiting", "text": "已送达 WorkBuddy，等待 PC 工作区确认。"})
        for _ in range(1200):
            if self.closed.wait(3):
                return
            with self.store.connect() as db:
                current = row(db, "SELECT status FROM dispatch_runs WHERE id=?", (run_id,))
            if current["status"] not in ACTIVE:
                return
            try:
                updates = self.buddy.history(cursor)
            except ProviderError as exc:
                if exc.state == "offline":
                    continue
                raise ProviderError(str(exc), "uncertain") from exc
            for item in updates:
                cursor = item.get("message_id") or cursor
                content = "\n".join(value for value in item.get("content", []) if isinstance(value, str))
                if item.get("role") == "assistant" and content.startswith(tag):
                    text = content.removeprefix(tag).strip()
                    if text:
                        self.emit(task_id, run_id, "reply", {"text": text[:30000]})
        raise ProviderError("WorkBuddy 尚未回传最终工作区确认，请在 PC 客户端核对。", "uncertain")
