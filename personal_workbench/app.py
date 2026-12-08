from contextlib import asynccontextmanager
from io import BytesIO
import json
import logging
import os
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import backups, dispatch, dispatch_routes, orbit, sync
from .documents import DocumentError, export_docx, extract_document
from .runner import CITATION, LocalModel, Runner
from .store import (
    SKILL_FIELDS, SOURCES_SELECT, Store, add_skill, event, now, row, rows,
    save_draft, save_skill_version, skill_files, skill_markdown, skill_view,
    suggestions, write_skills,
)

ROOT = Path(__file__).resolve().parent
MODEL_FILENAME = "Qwen3.5-4B-Q4_K_M.gguf"
MODEL_BYTES = 3_032_091_584
UPLOAD_LIMIT = 20 * 1024 * 1024
LOGGER = logging.getLogger(__name__)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TaskInput(Input):
    title: str = Field(min_length=1, max_length=150)
    brief: str = Field(default="", max_length=12000)
    business_type: str = Field(default="通用", min_length=1, max_length=100)


class TaskPatch(Input):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    brief: str | None = Field(default=None, max_length=12000)
    business_type: str | None = Field(default=None, min_length=1, max_length=100)


class RunInput(Input):
    message: str = Field(default="", max_length=12000)
    mode: Literal["draft", "chat"] = "draft"
    memory_ids: list[int] = Field(default_factory=list, max_length=3)
    skill_ids: list[int] = Field(default_factory=list, max_length=3)
    retry_job_id: int | None = None


class DraftInput(Input):
    title: str = Field(min_length=1, max_length=150)
    content: str = Field(min_length=1, max_length=60000)
    source_draft_id: int | None = None


class ArchiveInput(Input):
    draft_id: int | None = None


MemoryKind = Literal["workflow", "preference"]
MemoryStatus = Literal["pending", "approved", "dismissed"]


class MemoryInput(Input):
    title: str = Field(min_length=1, max_length=150)
    kind: MemoryKind
    business_type: str = Field(default="通用", min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=4500)


class MemoryPatch(Input):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    kind: MemoryKind | None = None
    business_type: str | None = Field(default=None, min_length=1, max_length=100)
    content: str | None = Field(default=None, min_length=1, max_length=4500)
    status: MemoryStatus | None = None


class SkillInput(Input):
    title: str = Field(min_length=1, max_length=150)
    description: str = Field(default="", max_length=500)
    business_type: str = Field(default="通用", min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=10000)
    enabled: bool = True


class SkillPatch(Input):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=500)
    business_type: str | None = Field(default=None, min_length=1, max_length=100)
    content: str | None = Field(default=None, min_length=1, max_length=10000)
    enabled: bool | None = None


def task_by_id(db, task_id, *, active=False):
    task = row(db, "SELECT * FROM tasks WHERE id=?", (task_id,))
    if not task:
        raise HTTPException(404, "找不到这个任务。")
    if active and task["status"] != "active":
        raise HTTPException(409, "任务已归档，可创建相似任务继续工作。")
    return task


def full_task(db, task_id):
    task = task_by_id(db, task_id)
    task["documents"] = rows(
        db, "SELECT id,filename,status,error,created_at FROM documents WHERE task_id=? ORDER BY id", (task_id,)
    )
    task["messages"] = rows(db, "SELECT * FROM messages WHERE task_id=? ORDER BY id", (task_id,))
    for message in task["messages"]:
        message["sources"] = json.loads(message["sources"])
    task["drafts"] = rows(db, "SELECT * FROM drafts WHERE task_id=? ORDER BY version DESC", (task_id,))
    task["events"] = rows(db, "SELECT * FROM events WHERE task_id=? ORDER BY id DESC", (task_id,))
    task["archive"] = row(db, "SELECT * FROM archives WHERE task_id=?", (task_id,))
    task["jobs"] = rows(
        db, "SELECT id,kind,status,error,created_at,finished_at FROM jobs WHERE task_id=? ORDER BY id DESC", (task_id,)
    )
    task["sync_document"] = sync.doc(db, task_id)
    task["suggestions"] = suggestions(db, task)
    return task


def active_job(db, task_id):
    return row(db, "SELECT id,kind FROM jobs WHERE task_id=? AND status IN ('queued','running')", (task_id,))


def enqueue(db, task_id, kind, payload):
    job_id = db.execute(
        "INSERT INTO jobs(task_id,kind,status,payload,created_at) VALUES(?,?,'queued',?,?)",
        (task_id, kind, json.dumps(payload, ensure_ascii=False), now()),
    ).lastrowid
    labels = {"draft": "方向稿生成", "chat": "对话回复", "memory": "归档经验提炼"}
    event(db, task_id, "run_queued", f"{labels[kind]}已排队。")
    return job_id


def update_values(db, table, identifier, data):
    if data:
        columns = ", ".join(f"{name}=?" for name in data)
        db.execute(f"UPDATE {table} SET {columns} WHERE id=?", (*data.values(), identifier))


def attachment(filename):
    return {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe="")}


def model_download():
    runtime = Path(os.environ.get("PERSONAL_MODEL_DIR", ROOT.parent / ".personal-model"))
    try:
        size = (runtime / f"{MODEL_FILENAME}.part").stat().st_size
    except OSError:
        return None
    return {"percent": min(100, size * 100 // MODEL_BYTES), "bytes": size, "total": MODEL_BYTES}


def create_app(directory=None, model=None):
    store = Store(Path(directory or os.environ.get("PERSONAL_WORKBENCH_DATA", ROOT / "data")).resolve())
    model = model or LocalModel(
        os.environ.get("PERSONAL_MODEL_URL", "http://127.0.0.1:8081/v1"),
        os.environ.get("PERSONAL_MODEL_NAME", "qwen-work"),
    )
    static = ROOT / "static"

    @asynccontextmanager
    async def lifespan(app):
        store.initialize()
        sync.initialize(store)
        dispatch.initialize(store)
        orbit.initialize(store)
        write_skills(store)
        app.state.dispatcher = dispatch.Dispatcher(store, model, app)
        runner = Runner(store, model)
        app.state.runner = runner
        runner.thread.start()
        try:
            yield
        finally:
            app.state.dispatcher.close()
            runner.stop.set()
            runner.wake.set()
            runner.thread.join(timeout=1)

    app = FastAPI(title="个人工作台", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"])
    sync.register(app, store)
    dispatch_routes.register(app, static)
    orbit.register(app, store)

    @app.middleware("http")
    async def restrict_cross_origin(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if (origin and origin != str(request.base_url).rstrip("/")) or request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "请从本机工作台发起请求。"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def bad_input(_, exc):
        field = exc.errors()[0]["loc"][-1] if exc.errors() else ""
        return JSONResponse({"detail": f"输入格式或长度不符合要求：{field}。"}, status_code=422)

    @app.get("/api/status")
    def status():
        ready = model.ready()
        return {
            "model_ready": ready, "model": model.name, "data_dir": str(store.directory),
            "model_download": None if ready else model_download(),
        }

    @app.get("/api/tasks")
    def list_tasks(q: str = ""):
        with store.connect() as db:
            return {"tasks": rows(db, """
                SELECT * FROM tasks WHERE instr(lower(title || ' ' || brief || ' ' || business_type), lower(?)) > 0
                    OR EXISTS (SELECT 1 FROM archives WHERE task_id=tasks.id AND instr(lower(summary), lower(?)) > 0)
                ORDER BY updated_at DESC, id DESC
            """, (q.strip(), q.strip()))}

    @app.post("/api/tasks", status_code=201)
    def create_task(data: TaskInput):
        with store.connect(write=True) as db:
            timestamp = now()
            task_id = db.execute(
                "INSERT INTO tasks(title,brief,business_type,created_at,updated_at) VALUES(?,?,?,?,?)",
                (data.title, data.brief, data.business_type, timestamp, timestamp),
            ).lastrowid
            event(db, task_id, "task_created", "已创建任务。")
            return full_task(db, task_id)

    @app.get("/api/tasks/{task_id}/sync-revision")
    def sync_revision(task_id: int):
        with store.connect() as db:
            document = sync.doc(db, task_id)
            return {"revision": document["revision"] if document else None}

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: int):
        with store.connect() as db:
            return full_task(db, task_id)

    @app.patch("/api/tasks/{task_id}")
    def edit_task(task_id: int, data: TaskPatch):
        with store.connect(write=True) as db:
            task = task_by_id(db, task_id, active=True)
            changes = {key: value for key, value in data.model_dump(exclude_none=True).items() if task[key] != value}
            if changes:
                update_values(db, "tasks", task_id, changes)
                if "business_type" in changes:
                    db.execute("UPDATE sync_documents SET category_locked=1 WHERE task_id=?", (task_id,))
                event(db, task_id, "task_updated", "已更新业务要求或任务信息。")
            return full_task(db, task_id)

    @app.post("/api/tasks/{task_id}/documents", status_code=201)
    def upload_document(task_id: int, file: UploadFile):
        with store.connect() as db:
            task_by_id(db, task_id, active=True)
        filename = (file.filename or "材料").replace("\\", "/").rsplit("/", 1)[-1]
        filename = "".join(char for char in filename if char.isprintable())[-240:] or "材料"
        content = file.file.read(UPLOAD_LIMIT + 1)
        if len(content) > UPLOAD_LIMIT:
            raise HTTPException(413, "单份材料上限为 20 MiB。")
        failure = None
        try:
            sources = extract_document(filename, content)
        except DocumentError as exc:
            failure, sources = str(exc), []
        with store.connect(write=True) as db:
            task_by_id(db, task_id, active=True)
            document_status = "failed" if failure else "ready"
            document_id = db.execute(
                "INSERT INTO documents(task_id,filename,data,status,error,created_at) VALUES(?,?,?,?,?,?)",
                (task_id, filename, content, document_status, failure, now()),
            ).lastrowid
            db.executemany(
                "INSERT INTO sources(document_id,locator,text) VALUES(?,?,?)",
                [(document_id, source["locator"], source["text"]) for source in sources],
            )
            event(db, task_id, "document_failed" if failure else "document_added", f"{filename}：{failure or '已解析。'}")
            return row(db, "SELECT id,filename,status,error,created_at FROM documents WHERE id=?", (document_id,))

    @app.get("/api/tasks/{task_id}/documents/{document_id}/sources")
    def preview_document(task_id: int, document_id: int):
        with store.connect() as db:
            if not row(db, "SELECT id FROM documents WHERE id=? AND task_id=?", (document_id, task_id)):
                raise HTTPException(404, "找不到这份材料。")
            return {"sources": rows(
                db, SOURCES_SELECT + " WHERE d.task_id=? AND d.id=? ORDER BY s.id", (task_id, document_id)
            )}

    @app.get("/api/tasks/{task_id}/documents/{document_id}/download")
    def download_document(task_id: int, document_id: int):
        with store.connect() as db:
            document = row(db, "SELECT filename,data FROM documents WHERE id=? AND task_id=?", (document_id, task_id))
        if not document:
            raise HTTPException(404, "找不到这份材料。")
        return Response(document["data"], media_type="application/octet-stream", headers=attachment(document["filename"]))

    @app.post("/api/tasks/{task_id}/runs", status_code=202)
    def run_task(task_id: int, data: RunInput):
        with store.connect(write=True) as db:
            task = task_by_id(db, task_id, active=True)
            if active_job(db, task_id):
                raise HTTPException(409, "此任务正在生成，请等待本轮结束。")
            if data.retry_job_id is not None:
                failed = row(db, "SELECT * FROM jobs WHERE id=? AND task_id=? AND status='failed'", (data.retry_job_id, task_id))
                if not failed or failed["kind"] not in ("chat", "draft"):
                    raise HTTPException(404, "找不到可以重试的生成。")
                payload, mode = json.loads(failed["payload"]), failed["kind"]
            else:
                mode = data.mode
                message = data.message or ("根据业务要求和材料生成方向稿。" if mode == "draft" else "")
                if not message:
                    raise HTTPException(422, "请输入本轮问题。")
                context = suggestions(db, task)
                payload = {
                    "message": message,
                    "memory_ids": [item["id"] for item in context["memories"] if item["id"] in data.memory_ids],
                    "skill_ids": [item["id"] for item in context["skills"] if item["id"] in data.skill_ids],
                }
                payload["message_id"] = db.execute(
                    "INSERT INTO messages(task_id,role,content,created_at) VALUES(?,'user',?,?)",
                    (task_id, message, now()),
                ).lastrowid
            job_id = enqueue(db, task_id, mode, payload)
        app.state.runner.wake.set()
        return {"job_id": job_id}

    @app.post("/api/tasks/{task_id}/drafts", status_code=201)
    def add_draft(task_id: int, data: DraftInput):
        with store.connect(write=True) as db:
            task_by_id(db, task_id, active=True)
            source_message = None
            if data.source_draft_id is not None:
                base_draft = row(
                    db, "SELECT source_message_id FROM drafts WHERE id=? AND task_id=?",
                    (data.source_draft_id, task_id),
                )
                if not base_draft:
                    raise HTTPException(404, "找不到修订所依据的版本。")
                source_message = base_draft["source_message_id"]
            return save_draft(db, task_id, data.title, data.content, source_message)

    @app.get("/api/tasks/{task_id}/drafts/{draft_id}/export")
    def export_draft(task_id: int, draft_id: int, format: Literal["md", "docx"] = "md"):
        with store.connect() as db:
            draft = row(db, "SELECT * FROM drafts WHERE id=? AND task_id=?", (draft_id, task_id))
            if not draft:
                raise HTTPException(404, "找不到此草稿版本。")
            message = row(
                db, "SELECT sources FROM messages WHERE id=? AND task_id=?",
                (draft["source_message_id"], task_id),
            )
        text = draft["content"]
        source_list = json.loads(message["sources"]) if message else []
        used = sorted({int(number) for number in CITATION.findall(text) if 0 < int(number) <= len(source_list)})
        if used:
            lines = [
                f'- [S{index}] {source_list[index - 1]["filename"]} · {source_list[index - 1]["locator"]}'
                for index in used
            ]
            text += "\n\n## 材料出处\n\n" + "\n".join(lines)
        if format == "docx":
            content = export_docx(draft["title"], text)
            mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        else:
            content = f'# {draft["title"]}\n\n{text}\n'
            mime = "text/markdown"
        filename = f'{draft["title"]}-v{draft["version"]}.{format}'
        return Response(content, media_type=mime, headers=attachment(filename))

    @app.post("/api/tasks/{task_id}/archive")
    def archive_task(task_id: int, data: ArchiveInput):
        with store.connect(write=True) as db:
            if row(db, "SELECT task_id FROM dispatch_workspaces WHERE task_id=?", (task_id,)):
                raise HTTPException(409, "请在调度台结束并归档此工作区。")
            task = task_by_id(db, task_id)
            if task["status"] == "archived":
                return full_task(db, task_id)
            if active_job(db, task_id):
                raise HTTPException(409, "请等待本轮生成结束后归档。")
            if data.draft_id is not None:
                draft = row(db, "SELECT * FROM drafts WHERE task_id=? AND id=?", (task_id, data.draft_id))
                if not draft:
                    raise HTTPException(404, "找不到要归档的草稿。")
            else:
                draft = row(db, "SELECT * FROM drafts WHERE task_id=? ORDER BY version DESC LIMIT 1", (task_id,))
            summary = (draft["content"] if draft else task["brief"] or task["title"]).strip()[:2000]
            db.execute(
                "INSERT INTO archives(task_id,draft_id,summary,created_at) VALUES(?,?,?,?)",
                (task_id, draft["id"] if draft else None, summary, now()),
            )
            db.execute("UPDATE tasks SET status='archived' WHERE id=?", (task_id,))
            event(db, task_id, "task_archived", "已完成归档，保留本次任务的材料、对话和版本。")
            enqueue(db, task_id, "memory", {})
            data = full_task(db, task_id)
        app.state.runner.wake.set()
        return data

    @app.post("/api/tasks/{task_id}/memory-run", status_code=202)
    def retry_memory(task_id: int):
        with store.connect(write=True) as db:
            if task_by_id(db, task_id)["status"] != "archived":
                raise HTTPException(409, "任务完成归档后可以提炼经验。")
            existing = row(
                db, "SELECT id FROM jobs WHERE task_id=? AND kind='memory' AND status!='failed' ORDER BY id DESC LIMIT 1", (task_id,)
            )
            job_id = existing["id"] if existing else enqueue(db, task_id, "memory", {})
        app.state.runner.wake.set()
        return {"job_id": job_id}

    @app.get("/api/memories")
    def list_memories(status: MemoryStatus | None = None, q: str = ""):
        with store.connect() as db:
            memories = rows(db, """
                SELECT * FROM memories WHERE (? IS NULL OR status=?)
                    AND instr(lower(title || ' ' || content || ' ' || business_type), lower(?)) > 0 ORDER BY id DESC
            """, (status, status, q.strip()))
            for memory in memories:
                memory["used_by"] = orbit.users_of(db, memory["id"])
            return {"memories": memories}

    @app.post("/api/memories", status_code=201)
    def create_memory(data: MemoryInput):
        with store.connect(write=True) as db:
            identifier = db.execute(
                "INSERT INTO memories(title,kind,business_type,content,status,created_at) VALUES(?,?,?,?,'pending',?)",
                (data.title, data.kind, data.business_type, data.content, now()),
            ).lastrowid
            return row(db, "SELECT * FROM memories WHERE id=?", (identifier,))

    @app.patch("/api/memories/{memory_id}")
    def edit_memory(memory_id: int, data: MemoryPatch):
        with store.connect(write=True) as db:
            memory = row(db, "SELECT * FROM memories WHERE id=?", (memory_id,))
            if not memory:
                raise HTTPException(404, "找不到这条经验。")
            changes = {key: value for key, value in data.model_dump(exclude_none=True).items() if memory[key] != value}
            update_values(db, "memories", memory_id, changes)
            if changes and memory["source_task_id"]:
                label = {"approved": "已批准", "dismissed": "已搁置", "pending": "待审核"}
                event(db, memory["source_task_id"], "memory_updated", f'{label[changes.get("status", memory["status"])]}经验：{changes.get("title", memory["title"])}')
            return row(db, "SELECT * FROM memories WHERE id=?", (memory_id,))

    @app.get("/api/skills")
    def list_skills():
        with store.connect() as db:
            return {"skills": [skill_view(db, item["id"]) for item in rows(db, "SELECT id FROM skills ORDER BY id")]}

    @app.post("/api/skills", status_code=201)
    def create_skill(data: SkillInput):
        with store.connect(write=True) as db:
            saved = add_skill(db, data.model_dump())
        write_skills(store)
        return saved

    @app.patch("/api/skills/{skill_id}")
    def edit_skill(skill_id: int, data: SkillPatch):
        with store.connect(write=True) as db:
            skill = skill_view(db, skill_id)
            if not skill:
                raise HTTPException(404, "找不到此技能。")
            changes = {key: value for key, value in data.model_dump(exclude_none=True).items() if skill[key] != value}
            new_version = any(field in changes for field in SKILL_FIELDS)
            if new_version:
                changes["version"] = skill["version"] + 1
            update_values(db, "skills", skill_id, changes)
            if new_version:
                save_skill_version(db, skill_id)
            saved = skill_view(db, skill_id)
        write_skills(store)
        return saved

    @app.get("/api/skills/export")
    def export_skills():
        with store.connect() as db:
            files = skill_files(db)
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as bundle:
            for filename, content in files.items():
                bundle.writestr(filename, content)
        return Response(buffer.getvalue(), media_type="application/zip", headers=attachment("skills.zip"))

    @app.get("/api/skills/{skill_id}/export")
    def export_skill(skill_id: int):
        with store.connect() as db:
            skill = skill_view(db, skill_id)
        if not skill:
            raise HTTPException(404, "找不到此技能。")
        return Response(skill_markdown(skill), media_type="text/markdown", headers=attachment("SKILL.md"))

    @app.get("/api/backup")
    def backup():
        try:
            path = backups.create(store)
        except backups.BackupError as exc:
            raise HTTPException(413, str(exc)) from exc
        return FileResponse(
            path, media_type="application/zip", filename="个人工作台备份.zip",
            background=backups.cleanup_task(path),
        )

    @app.post("/api/backup/restore")
    def restore_backup(file: UploadFile):
        try:
            restored = backups.restore(store, file.file)
        except backups.BackupError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"restored_dir": str(restored)}

    @app.get("/")
    def home():
        return FileResponse(static / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=static, check_dir=False), name="static")
    return app


app = create_app()
