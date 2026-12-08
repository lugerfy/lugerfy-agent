"""Shared versioned task snapshots for external desktop agents."""
from hashlib import sha256
import json
import re
from secrets import compare_digest, token_urlsafe
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .store import event, now, row

TABLES = {"sync_documents", "sync_bindings", "sync_receipts"}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS sync_documents(
        task_id INTEGER PRIMARY KEY REFERENCES tasks(id), revision INTEGER NOT NULL DEFAULT 0,
        content TEXT, updated_at TEXT NOT NULL, updated_by TEXT NOT NULL,
        category_locked INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS sync_bindings(
        client TEXT NOT NULL, client_task_id TEXT NOT NULL, task_id INTEGER NOT NULL REFERENCES tasks(id),
        PRIMARY KEY(client, client_task_id))""",
    """CREATE TABLE IF NOT EXISTS sync_receipts(
        client TEXT NOT NULL, event_id TEXT NOT NULL, task_id INTEGER NOT NULL REFERENCES tasks(id),
        request_hash TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(client, event_id))""",
)
CLIENTS = ("codex", "workbuddy")
CATEGORIES = {
    "开发与测试": ("代码", "开发", "测试", "部署", "重构", "bug", "api"),
    "数据分析": ("统计", "指标", "数据分析", "数据清洗", "透视", "sql"),
    "需求与方案": ("需求", "原型", "方案", "设计", "规格"),
    "报告与复盘": ("汇报", "报告", "周报", "复盘", "总结"),
    "文档与沟通": ("纪要", "邮件", "通知", "沟通", "会议"),
}
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=650)]
Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180, pattern=r"^[\w.\-:]+$")]
WorkID = Annotated[str, StringConstraints(pattern=r"^WK-[1-9]\d{0,15}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Reference(Input):
    label: Text
    location: Text | None = None


class Snapshot(Input):
    title: str = Field(min_length=1, max_length=150)
    status: Literal["in_progress", "blocked", "done"]
    objective: str = Field(max_length=1600)
    progress: list[Text] = Field(max_length=10)
    facts: list[Text] = Field(max_length=10)
    evidence: list[Reference] = Field(max_length=12)
    suggestions: list[Text] = Field(max_length=10)
    open_questions: list[Text] = Field(max_length=10)
    next_steps: list[Text] = Field(max_length=10)
    artifacts: list[Reference] = Field(max_length=12)


class OpenTask(Input):
    client_task_id: Key
    title: str = Field(default="", max_length=150)
    work_id: WorkID | None = None


class Update(Input):
    client_task_id: Key
    event_id: Key
    base_revision: int = Field(ge=0)
    snapshot: Snapshot


def initialize(store):
    with store.connect(write=True) as db:
        for statement in SCHEMA:
            db.execute(statement)
    keyfile = store.directory / "sync-access.json"
    if not keyfile.exists():
        try:
            with keyfile.open("x", encoding="utf-8") as target:
                json.dump({client: token_urlsafe(32) for client in CLIENTS}, target)
        except FileExistsError:
            pass
    return keyfile


def category(data):
    text = " ".join((data.title, data.objective, *data.progress[:3])).casefold()
    scores = {name: sum(word in text for word in words) for name, words in CATEGORIES.items()}
    best = max(scores.values())
    winners = [name for name, score in scores.items() if score == best]
    return winners[0] if best and len(winners) == 1 else "通用"


def markdown(data):
    status = {"in_progress": "进行中", "blocked": "受阻", "done": "已完成"}
    refs = lambda items: [f'{item["label"]} · {item["location"]}' if item["location"] else item["label"] for item in items]
    sections = (
        ("工作目标", [data["objective"]] if data["objective"] else []),
        ("当前进展", data["progress"]),
        ("已确认事实与出处", data["facts"] + refs(data["evidence"])),
        ("分析与建议", data["suggestions"]),
        ("待确认事项", data["open_questions"]),
        ("下一步", data["next_steps"]),
        ("产物链接", refs(data["artifacts"])),
    )
    result = [f'# {data["title"]}', "", f'状态：{status[data["status"]]}']
    for heading, values in sections:
        result.extend(("", f"## {heading}", "", *([f"- {value}" for value in values] or ["待补充"])))
    return "\n".join(result)


def doc(db, task_id):
    record = row(db, """SELECT s.*, t.title, t.business_type FROM sync_documents s
                       JOIN tasks t ON t.id=s.task_id WHERE s.task_id=?""", (task_id,))
    if record is None:
        return None
    data = json.loads(record["content"]) if record["content"] is not None else None
    return {
        "work_id": f"WK-{task_id}", "task_id": task_id, "title": data["title"] if data else record["title"],
        "category": record["business_type"], "revision": record["revision"],
        "updated_at": record["updated_at"], "updated_by": record["updated_by"],
        "snapshot": data, "markdown": markdown(data) if data else "", "document_url": f"/#task-{task_id}",
    }


def source(db, task_id):
    document = doc(db, task_id)
    if not document or not document["markdown"]:
        return None
    return {
        "id": f'sync-{task_id}-{document["revision"]}', "document_id": None,
        "filename": document["title"], "source_kind": "sync",
        "locator": f'{document["work_id"]} · v{document["revision"]}', "text": document["markdown"],
    }


def ensure_active(db, task_id):
    task = row(db, "SELECT * FROM tasks WHERE id=?", (task_id,))
    if task is None:
        raise HTTPException(404, "未找到对应的中台任务。")
    if task["status"] != "active":
        raise HTTPException(409, "该任务已归档。请建立新任务继续工作。")
    return task


def register(app: FastAPI, store):
    prefix = "/api/v1/sync"

    def identify(authorization: Annotated[str | None, Header()] = None):
        if authorization and authorization.startswith("Bearer "):
            access = json.loads((store.directory / "sync-access.json").read_text(encoding="utf-8"))
            supplied = authorization.removeprefix("Bearer ").encode()
            for client, token in access.items():
                if client in CLIENTS and compare_digest(token.encode(), supplied):
                    return client
        raise HTTPException(401, "需要同步客户端凭据。", headers={"WWW-Authenticate": "Bearer"})

    @app.post(prefix + "/tasks/open")
    def open_task(data: OpenTask, client: Annotated[str, Depends(identify)]):
        with store.connect(write=True) as db:
            entry = row(db, "SELECT task_id FROM sync_bindings WHERE client=? AND client_task_id=?", (client, data.client_task_id))
            requested = int(data.work_id[3:]) if data.work_id else None
            if entry:
                if requested is not None and requested != entry["task_id"]:
                    raise HTTPException(409, "此客户端任务已绑定其他编号。请使用新的客户端任务标识。")
                return doc(db, entry["task_id"])
            if requested is None:
                timestamp = now()
                requested = db.execute(
                    "INSERT INTO tasks(title,brief,business_type,created_at,updated_at) VALUES(?,?,?,?,?)",
                    (data.title or "外部工作任务", "", "通用", timestamp, timestamp),
                ).lastrowid
                initial_lock = 0
            else:
                existing = ensure_active(db, requested)
                initial_lock = int(existing["business_type"] != "通用")
            db.execute(
                """INSERT OR IGNORE INTO sync_documents(task_id,updated_at,updated_by,category_locked)
                   VALUES(?,?,?,?)""", (requested, now(), client, initial_lock),
            )
            db.execute("INSERT INTO sync_bindings VALUES(?,?,?)", (client, data.client_task_id, requested))
            event(db, requested, "sync_bound", f"{client} 已连接工作文档。")
            return doc(db, requested)

    @app.get(prefix + "/tasks/{work_id}")
    def get_work(work_id: WorkID, client: Annotated[str, Depends(identify)]):
        with store.connect() as db:
            current = doc(db, int(work_id[3:]))
        if current is None:
            raise HTTPException(404, "未找到对应的同步文档。")
        return current

    @app.put(prefix + "/tasks/{work_id}/snapshot")
    def put_work(work_id: WorkID, data: Update, client: Annotated[str, Depends(identify)]):
        task_id = int(work_id[3:])
        content = data.snapshot.model_dump_json()
        fingerprint = sha256((work_id + data.model_dump_json()).encode()).hexdigest()
        with store.connect(write=True) as db:
            current = doc(db, task_id)
            if current is None:
                raise HTTPException(404, "未找到对应的同步文档。")
            receipt = row(db, "SELECT * FROM sync_receipts WHERE client=? AND event_id=?", (client, data.event_id))
            if receipt:
                if receipt["request_hash"] != fingerprint:
                    raise HTTPException(409, "此更新编号已用于其他内容。")
                return {**current, "accepted_revision": receipt["revision"], "replayed": True}
            task = ensure_active(db, task_id)
            binding = row(db, "SELECT task_id FROM sync_bindings WHERE client=? AND client_task_id=?", (client, data.client_task_id))
            if not binding or binding["task_id"] != task_id:
                raise HTTPException(403, "请先将当前客户端任务绑定到此编号。")
            if current["revision"] != data.base_revision:
                raise HTTPException(409, {"message": "文档已更新，请先读取并合并最新版。", "current_revision": current["revision"]})
            revision = current["revision"]
            if current["snapshot"] != data.snapshot.model_dump():
                revision += 1
                db.execute(
                    "UPDATE sync_documents SET revision=?,content=?,updated_at=?,updated_by=? WHERE task_id=?",
                    (revision, content, now(), client, task_id),
                )
                if revision == 1 and task["title"] == "外部工作任务":
                    db.execute("UPDATE tasks SET title=? WHERE id=?", (data.snapshot.title, task_id))
                db.execute(
                    """UPDATE tasks SET business_type=? WHERE id=? AND EXISTS(
                       SELECT 1 FROM sync_documents WHERE task_id=? AND category_locked=0)""",
                    (category(data.snapshot), task_id, task_id),
                )
                event(db, task_id, "sync_updated", f"{client} 已同步工作文档 v{revision}。")
            db.execute("INSERT INTO sync_receipts VALUES(?,?,?,?,?)", (client, data.event_id, task_id, fingerprint, revision))
            return {**doc(db, task_id), "accepted_revision": revision, "replayed": False}
