"""Personal capture, work journal and traceable knowledge links."""
from datetime import date, datetime, time, timedelta, timezone
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .dispatch import archive_event, payload
from .store import event, now, row, rows

try:
    LOCAL = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:
    LOCAL = timezone(timedelta(hours=8), "Asia/Shanghai")

TABLES = {"orbit_inbox", "orbit_journal", "orbit_context"}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS orbit_inbox(
        id INTEGER PRIMARY KEY, client_key TEXT NOT NULL UNIQUE, title TEXT NOT NULL, body TEXT NOT NULL,
        task_id INTEGER REFERENCES tasks(id), created_at TEXT NOT NULL, linked_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS orbit_journal(
        day TEXT PRIMARY KEY, focus TEXT NOT NULL, notes TEXT NOT NULL, updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS orbit_context(
        task_id INTEGER PRIMARY KEY REFERENCES tasks(id), acceptance TEXT NOT NULL, steps TEXT NOT NULL)""",
)

PREFIX = "/api/orbit"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Capture(Input):
    title: str = Field(min_length=1, max_length=150)
    body: str = Field(default="", max_length=12000)
    client_key: str = Field(min_length=8, max_length=100)


class InboxEdit(Input):
    title: str = Field(min_length=1, max_length=150)
    body: str = Field(default="", max_length=12000)


class Convert(Input):
    task_id: int | None = Field(default=None, ge=1)


class JournalInput(Input):
    focus: str = Field(default="", max_length=1600)
    notes: str = Field(default="", max_length=12000)


class Project(Input):
    brief: str = Field(default="", max_length=12000)
    acceptance: str = Field(default="", max_length=3000)
    steps: list[str] = Field(default_factory=list, max_length=12)


def initialize(store):
    with store.connect(write=True) as db:
        for statement in SCHEMA:
            db.execute(statement)


def inbox_item(db, item_id):
    item = row(db, """SELECT i.*,t.title AS task_title FROM orbit_inbox i LEFT JOIN tasks t ON t.id=i.task_id
                       WHERE i.id=?""", (item_id,))
    if not item:
        raise HTTPException(404, "找不到这条收件事项。")
    return item


def context(db, task_id):
    report = row(db, "SELECT acceptance,steps FROM orbit_context WHERE task_id=?", (task_id,))
    if report:
        report["steps"] = json.loads(report["steps"])
        return report
    latest = row(db, "SELECT steps FROM dispatch_runs WHERE task_id=? ORDER BY created_at DESC LIMIT 1", (task_id,))
    return {"acceptance": "", "steps": json.loads(latest["steps"]) if latest else []}


def knowledge(db, task_id):
    created_here = rows(db, """SELECT id,title,status,kind,business_type FROM memories
                               WHERE source_task_id=? ORDER BY id DESC""", (task_id,))
    adopted = rows(db, """SELECT DISTINCT m.id,m.title,m.status,m.kind,m.source_task_id,s.title AS source_title
        FROM dispatch_events e JOIN json_each(e.body,'$.ids') j
        JOIN memories m ON m.id=j.value LEFT JOIN tasks s ON s.id=m.source_task_id
        WHERE e.task_id=? AND e.kind='memory_used' ORDER BY m.title,m.id""", (task_id,))
    return {"created": created_here, "adopted": adopted}


def users_of(db, memory_id):
    return rows(db, """SELECT DISTINCT t.id,t.title FROM dispatch_events e
        JOIN json_each(e.body,'$.ids') j JOIN tasks t ON t.id=e.task_id
        WHERE e.kind='memory_used' AND j.value=? ORDER BY t.id DESC""", (memory_id,))


def day_bounds(day):
    start = datetime.combine(day, time.min, LOCAL)
    return tuple(point.astimezone(timezone.utc).isoformat() for point in (start, start + timedelta(days=1)))


def journal(db, day):
    start, end = day_bounds(day)
    saved = row(db, "SELECT focus,notes,updated_at FROM orbit_journal WHERE day=?", (day.isoformat(),))
    activity = rows(db, """
        SELECT * FROM (
          SELECT e.id,e.task_id,t.title,e.created_at,e.detail AS text,
             CASE e.kind WHEN 'dispatch_succeeded' THEN '已回传'
               WHEN 'task_archived' THEN '已归档' WHEN 'workspace_reopened' THEN '已重启' ELSE '执行异常' END AS label
          FROM events e JOIN tasks t ON t.id=e.task_id
          WHERE e.kind IN ('dispatch_succeeded','dispatch_failed','dispatch_uncertain','task_archived','workspace_reopened')
            AND e.created_at>=? AND e.created_at<?
          UNION ALL
          SELECT e.id,e.task_id,t.title,e.created_at,'已发送到 ' || json_extract(e.body,'$.provider'),'已派单'
          FROM dispatch_events e JOIN tasks t ON t.id=e.task_id
          WHERE e.kind='user' AND e.created_at>=? AND e.created_at<?
        ) ORDER BY created_at,id
    """, (start, end, start, end))
    inbox = rows(db, """SELECT i.id,i.title,i.task_id,t.title AS task_title,i.created_at FROM orbit_inbox i
                       LEFT JOIN tasks t ON t.id=i.task_id WHERE i.created_at>=? AND i.created_at<?
                       ORDER BY i.created_at,i.id""", (start, end))
    current = datetime.now(LOCAL).date()
    pending = rows(db, """SELECT t.id,t.title,t.business_type,
             (SELECT r.status FROM dispatch_runs r WHERE r.task_id=t.id ORDER BY r.created_at DESC LIMIT 1) AS status
             FROM tasks t JOIN dispatch_workspaces w ON w.task_id=t.id
             WHERE t.status='active' ORDER BY t.updated_at DESC""") if day == current else []
    return {"day": day.isoformat(), "today": current.isoformat(), "timezone": "Asia/Shanghai",
            "focus": saved["focus"] if saved else "", "notes": saved["notes"] if saved else "",
            "activity": activity, "inbox": inbox, "pending": pending}


def register(app, store):
    @app.get(PREFIX + "/inbox")
    def list_inbox(processed: bool = False):
        with store.connect() as db:
            return {"items": rows(db, """SELECT i.*,t.title AS task_title FROM orbit_inbox i
                LEFT JOIN tasks t ON t.id=i.task_id WHERE (i.task_id IS NOT NULL)=?
                ORDER BY i.created_at DESC,i.id DESC""", (int(processed),))}

    @app.post(PREFIX + "/inbox", status_code=201)
    def capture(data: Capture):
        with store.connect(write=True) as db:
            known = row(db, "SELECT * FROM orbit_inbox WHERE client_key=?", (data.client_key,))
            if known:
                if (known["title"], known["body"]) != (data.title, data.body):
                    raise HTTPException(409, "保存编号已被另一条事项使用。")
                return inbox_item(db, known["id"])
            identifier = db.execute("INSERT INTO orbit_inbox(client_key,title,body,created_at) VALUES(?,?,?,?)",
                                    (data.client_key, data.title, data.body, now())).lastrowid
            return inbox_item(db, identifier)

    @app.patch(PREFIX + "/inbox/{item_id}")
    def edit_inbox(item_id: int, data: InboxEdit):
        with store.connect(write=True) as db:
            old = inbox_item(db, item_id)
            if old["task_id"]:
                raise HTTPException(409, "已关联事项保留为来源记录。")
            db.execute("UPDATE orbit_inbox SET title=?,body=? WHERE id=?", (data.title, data.body, item_id))
            return inbox_item(db, item_id)

    @app.post(PREFIX + "/inbox/{item_id}/convert")
    def convert(item_id: int, data: Convert):
        controller = app.state.dispatcher
        with store.connect(write=True) as db:
            item = inbox_item(db, item_id)
            if item["task_id"]:
                if data.task_id is not None and data.task_id != item["task_id"]:
                    raise HTTPException(409, "该事项已关联另一个工作区。")
                return item
            stamp = now()
            task_id = data.task_id
            if task_id is None:
                task_id = db.execute("INSERT INTO tasks(title,brief,business_type,created_at,updated_at) VALUES(?,?,?,?,?)",
                    (item["title"], item["body"], "通用", stamp, stamp)).lastrowid
            elif not row(db, "SELECT id FROM tasks WHERE id=?", (task_id,)):
                raise HTTPException(404, "找不到指定的 WK 工作区。")
            controller.materialize(db, task_id)
            db.execute("UPDATE orbit_inbox SET task_id=?,linked_at=? WHERE id=?", (task_id, stamp, item_id))
            archive_event(db, task_id, None, "inbox_linked", {"text": f'已关联收件事项「{item["title"]}」。'})
            event(db, task_id, "inbox_linked", "已关联收件事项。")
            return inbox_item(db, item_id)

    @app.get(PREFIX + "/journal")
    def get_journal(day: date | None = None):
        with store.connect() as db:
            return journal(db, day or datetime.now(LOCAL).date())

    @app.put(PREFIX + "/journal/{day}")
    def save_journal(day: date, data: JournalInput):
        with store.connect(write=True) as db:
            db.execute("""INSERT INTO orbit_journal VALUES(?,?,?,?) ON CONFLICT(day)
                           DO UPDATE SET focus=excluded.focus,notes=excluded.notes,updated_at=excluded.updated_at""",
                       (day.isoformat(), data.focus, data.notes, now()))
            return journal(db, day)

    @app.put(PREFIX + "/projects/{task_id}")
    def save_context(task_id: int, data: Project):
        controller = app.state.dispatcher
        steps = [step.strip()[:250] for step in data.steps if step.strip()]
        with store.connect(write=True) as db:
            task = controller.current(db, task_id)
            controller.idle(db, task_id)
            if task["status"] != "active":
                raise HTTPException(409, "请先重启工作区。")
            db.execute("UPDATE tasks SET brief=?,updated_at=? WHERE id=?", (data.brief, now(), task_id))
            db.execute("""INSERT INTO orbit_context VALUES(?,?,?) ON CONFLICT(task_id)
                       DO UPDATE SET acceptance=excluded.acceptance,steps=excluded.steps""",
                       (task_id, data.acceptance, payload(steps)))
            archive_event(db, task_id, None, "project_context", {"text": "已更新背景、验收和行动。"})
            return context(db, task_id)
