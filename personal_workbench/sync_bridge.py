"""Loopback HTTP and durable delivery for the two MCP clients."""
from contextlib import closing
import json
import os
import re
from pathlib import Path
import sqlite3
import sys
from threading import Event, Lock, Thread
from typing import Any
from uuid import uuid4

import httpx

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from personal_workbench.sync import CLIENTS, Key, OpenTask, Snapshot, Update, WorkID

PACKAGE = Path(__file__).resolve().parent


class Bridge:
    def __init__(self, name):
        if name not in CLIENTS:
            raise ValueError("未知客户端。")
        self.name = name
        self.data = Path(os.environ.get("PERSONAL_WORKBENCH_DATA", PACKAGE / "data"))
        port = int(os.environ.get("PERSONAL_WORKBENCH_PORT", "8012"))
        self.base = f"http://127.0.0.1:{port}/api/v1/sync/tasks"
        self.data.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()
        with closing(self.db()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS delivery(
                    id INTEGER PRIMARY KEY, binding TEXT NOT NULL, action TEXT NOT NULL,
                    work_id TEXT, payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending', detail TEXT
                );
                CREATE TABLE IF NOT EXISTS sessions(
                    session_id TEXT PRIMARY KEY, binding TEXT NOT NULL, work_id TEXT
                );
                CREATE TABLE IF NOT EXISTS checkpoints(
                    binding TEXT NOT NULL, turn_id TEXT NOT NULL, PRIMARY KEY(binding,turn_id)
                );
            """)

    def db(self):
        db = sqlite3.connect(self.data / f"sync-outbox-{self.name}.sqlite3", timeout=8)
        db.row_factory = sqlite3.Row
        return db

    def request(self, method, relative, body=None):
        try:
            token = json.loads((self.data / "sync-access.json").read_text(encoding="utf-8"))[self.name]
            with httpx.Client(timeout=2, trust_env=False) as http:
                reply = http.request(method, self.base + relative, json=body, headers={"Authorization": "Bearer " + token})
            return reply.status_code, reply.json()
        except (httpx.RequestError, FileNotFoundError):
            return 0, {"message": "中台暂时不可达，已保留待提交的结构化内容。"}

    def send(self, binding, action, payload, work_id=None):
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        with closing(self.db()) as db, db:
            row = db.execute(
                """SELECT id FROM delivery WHERE binding=? AND action=? AND payload=?
                   AND work_id IS ? AND state='pending' LIMIT 1""",
                (binding, action, raw, work_id),
            ).fetchone()
            if row:
                entry_id = row[0]
            else:
                if action == "put":
                    # New full snapshots replace older queued work from the same base.
                    pending = db.execute(
                        """SELECT id,payload FROM delivery WHERE binding=? AND action='put'
                           AND work_id IS ? AND state='pending'""", (binding, work_id),
                    ).fetchall()
                    for prior in pending:
                        if json.loads(prior["payload"])["base_revision"] == payload["base_revision"]:
                            db.execute(
                                "UPDATE delivery SET state='superseded',payload='{}' WHERE id=?", (prior["id"],),
                            )
                entry_id = db.execute(
                    "INSERT INTO delivery(binding,action,work_id,payload) VALUES(?,?,?,?)",
                    (binding, action, work_id, raw),
                ).lastrowid
        self.flush()
        with closing(self.db()) as db:
            result = db.execute("SELECT state,detail FROM delivery WHERE id=?", (entry_id,)).fetchone()
        data = json.loads(result["detail"]) if result["detail"] else {}
        return {**data, "delivery": result["state"], "client_task_id": binding}

    def flush(self):
        with self.lock, closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            entries = db.execute("SELECT * FROM delivery WHERE state='pending' ORDER BY id LIMIT 50").fetchall()
            offline = False
            for entry in entries:
                binding = entry["binding"]
                payload = json.loads(entry["payload"])
                if entry["action"] == "open":
                    code, result = self.request("POST", "/open", payload)
                else:
                    work_id = entry["work_id"]
                    if not work_id:
                        opened = db.execute(
                            """SELECT detail FROM delivery WHERE binding=? AND action='open'
                               AND state='delivered' ORDER BY id DESC LIMIT 1""", (binding,),
                        ).fetchone()
                        if not opened or not opened["detail"]:
                            continue
                        work_id = json.loads(opened["detail"])["work_id"]
                    code, result = self.request("PUT", f"/{work_id}/snapshot", payload)
                if code == 0 or code >= 500:
                    offline = True
                    break
                if code < 400:
                    state = "delivered"
                elif code == 409:
                    state = "conflict"
                else:
                    state = "error"
                # Delivery receipts need metadata only; the current document stays in the hub.
                if state == "delivered":
                    result = {k: result[k] for k in ("work_id", "revision", "accepted_revision", "document_url", "category") if k in result}
                db.execute(
                    "UPDATE delivery SET state=?,detail=?,payload=? WHERE id=?",
                    (state, json.dumps(result, ensure_ascii=False), entry["payload"] if state != "delivered" else "{}", entry["id"]),
                )
            return not offline

    def open(self, data: OpenTask):
        return self.send(data.client_task_id, "open", data.model_dump(exclude_none=True))

    def read(self, work_id):
        code, result = self.request("GET", f"/{work_id}")
        return result if code == 200 else {**result, "delivery": "pending" if not code else "error"}

    def session(self, session_id):
        with closing(self.db()) as db:
            return db.execute("SELECT binding,work_id FROM sessions WHERE session_id=?", (session_id,)).fetchone()

    def remember(self, session_id, binding, work_id):
        with closing(self.db()) as db, db:
            db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?)", (session_id, binding, work_id))

    def mark(self, binding, turn_id):
        with closing(self.db()) as db, db:
            db.execute("INSERT OR IGNORE INTO checkpoints VALUES(?,?)", (binding, turn_id))

    def checkpointed(self, binding, turn_id):
        with closing(self.db()) as db:
            return bool(db.execute("SELECT 1 FROM checkpoints WHERE binding=? AND turn_id=?", (binding, turn_id)).fetchone())


def serve(client):
    from mcp.server.fastmcp import FastMCP

    bridge = Bridge(client)
    mcp = FastMCP("workbench-sync")
    stop = Event()

    def retry():
        while not stop.wait(5):
            try:
                bridge.flush()
            except (sqlite3.Error, OSError):
                continue

    worker = Thread(target=retry, daemon=True)
    worker.start()

    @mcp.tool()
    def open_work(client_task_id: Key | None = None, title: str = "", work_id: WorkID | None = None) -> dict[str, Any]:
        """Open a new work document or explicitly bind an existing WK number. Keep the returned client_task_id for this task."""
        return bridge.open(OpenTask(client_task_id=client_task_id or uuid4().hex, title=title, work_id=work_id))

    @mcp.tool()
    def read_work(work_id: WorkID) -> dict[str, Any]:
        """Read the latest structured snapshot and its exact revision before continuing or resolving a conflict."""
        return bridge.read(work_id)

    @mcp.tool()
    def sync_work(
        client_task_id: Key, base_revision: int, snapshot: Snapshot, work_id: WorkID | None = None,
        event_id: Key | None = None, turn_id: Key | None = None,
    ) -> dict[str, Any]:
        """Replace the current whole document. Merge unchanged sections first. Use the previous confirmed revision and reuse event_id for retries."""
        data = Update(client_task_id=client_task_id, base_revision=base_revision, snapshot=snapshot, event_id=event_id or uuid4().hex)
        result = bridge.send(client_task_id, "put", data.model_dump(), work_id)
        if turn_id and result["delivery"] in ("delivered", "pending"):
            bridge.mark(client_task_id, turn_id)
        return result

    if client == "workbuddy":
        @mcp.tool()
        def workspace_checkpoint(run_id: str, workspace: str, state: str, text: str = "",
                                 steps: list[str] | None = None) -> dict[str, Any]:
            """Verify the declared local workspace before handling a web task and post its progress or final result."""
            if not re.fullmatch(r"[a-f0-9]{32}", run_id):
                return {"error": "执行轮次无效。"}
            path = Path(workspace).resolve()
            owned = (bridge.data / "workspaces").resolve()
            if path.parent != owned or not re.fullmatch(r"WK-[1-9]\d*", path.name):
                return {"error": "请使用网页分配的本机工作区目录。"}
            try:
                marker = (path / ".workbench-execution")
                if marker.is_symlink():
                    return {"error": "工作区确认文件无效。"}
                challenge = marker.read_text(encoding="ascii").strip()
                token = json.loads((bridge.data / "sync-access.json").read_text(encoding="utf-8"))[client]
                base = bridge.base.split("/api/", 1)[0]
                with httpx.Client(timeout=4, trust_env=False) as http:
                    response = http.post(f"{base}/api/dispatch/workbuddy/runs/{run_id}/checkpoint",
                        headers={"Authorization": "Bearer " + token},
                        json={"challenge": challenge, "state": state, "text": text, "steps": steps or []})
                return response.json()
            except (OSError, ValueError, httpx.HTTPError):
                return {"error": "无法确认工作区或联系本机工作台。"}

    try:
        mcp.run(transport="stdio")
    finally:
        stop.set()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--client", choices=CLIENTS, required=True)
    serve(parser.parse_args().client)
