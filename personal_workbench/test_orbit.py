"""Regression coverage for capture, journal, and proven reuse."""
from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from .app import create_app
from .store import now
from .test_dispatch import FakeCodex
from .test_sync import Model


class OrbitTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(self.root, Model())
        self.client = self.enterContext(TestClient(self.app))
        self.store = self.app.state.dispatcher.store

    def checked(self, response):
        response.raise_for_status()
        return response.json()

    def capture(self, key):
        return self.checked(self.client.post("/api/orbit/inbox",
            json={"client_key": key, "title": "整理交付说明", "body": "核对两份输入材料。"}))

    def convert(self, item, **body):
        return self.checked(self.client.post(f'/api/orbit/inbox/{item["id"]}/convert', json=body))

    def detail(self, task_id):
        return self.checked(self.client.get(f"/api/workspaces/{task_id}"))

    def test_capture_project_journal_and_restore(self):
        note = self.capture("capture-1")
        self.assertEqual(self.capture("capture-1")["id"], note["id"])
        self.checked(self.client.patch(f'/api/orbit/inbox/{note["id"]}', json={"title":"说明书", "body":"修改后的原始内容"}))
        task_id = self.convert(note)["task_id"]
        self.assertEqual(self.convert(note)["task_id"], task_id)
        self.assertEqual(self.convert(self.capture("capture-2"), task_id=task_id)["task_id"], task_id)
        workspaces = self.checked(self.client.get("/api/workspaces"))["workspaces"]
        self.assertEqual(len(workspaces), 1)
        self.checked(self.client.put(f"/api/orbit/projects/{task_id}",
                         json={"brief":"工作背景","acceptance":"引用原始材料","steps":["查阅","比对"]}))
        project = self.detail(task_id)["project"]
        self.assertEqual((project["acceptance"], project["steps"]), ("引用原始材料", ["查阅", "比对"]))
        self.assertEqual(len(project["inbox"]), 2)
        today = self.checked(self.client.get("/api/orbit/journal"))["day"]
        self.checked(self.client.put(f"/api/orbit/journal/{today}",
                         json={"focus":"交付给业务","notes":"复盘未解决的问题。"}))
        self.checked(self.client.post(f"/api/workspaces/{task_id}/finish"))
        self.checked(self.client.post(f"/api/workspaces/{task_id}/reopen"))
        log = self.checked(self.client.get("/api/orbit/journal"))
        self.assertEqual(log["focus"], "交付给业务")
        self.assertEqual([step["label"] for step in log["activity"]], ["已归档", "已重启"])
        self.assertEqual(log["pending"][0]["id"], task_id)
        backup = self.client.get("/api/backup")
        backup.raise_for_status()
        restored = self.checked(self.client.post("/api/backup/restore", files={"file":("backup.zip",backup.content)}))
        with closing(sqlite3.connect(Path(restored["restored_dir"])/"workbench.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM orbit_inbox WHERE task_id=?", (task_id,)).fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT notes FROM orbit_journal WHERE day=?", (today,)).fetchone()[0],
                             "复盘未解决的问题。")

    def test_journal_uses_shanghai_midnight(self):
        first, second = self.capture("capture-3"), self.capture("capture-4")
        with self.store.connect(write=True) as db:
            db.execute("UPDATE orbit_inbox SET created_at=? WHERE id=?", ("2026-12-08T15:59:59+00:00", first["id"]))
            db.execute("UPDATE orbit_inbox SET created_at=? WHERE id=?", ("2026-12-08T16:00:00+00:00", second["id"]))
        for day, expected in [(date(2026,12,8), first["id"]), (date(2026,12,9), second["id"])]:
            journal = self.checked(self.client.get("/api/orbit/journal", params={"day":day.isoformat()}))
            self.assertEqual([item["id"] for item in journal["inbox"]], [expected])

    def test_proven_provider_reuse_and_file_event(self):
        source = self.convert(self.capture("capture-5"))["task_id"]
        target = self.convert(self.capture("capture-6"))["task_id"]
        with self.store.connect(write=True) as db:
            memory_id = db.execute("""INSERT INTO memories(title,kind,business_type,content,status,source_task_id,created_at)
                VALUES('同类经验','procedure','通用','保留材料版本','approved',?,?)""", (source, now())).lastrowid
        self.assertEqual(self.detail(target)["knowledge"]["adopted"], [])
        with patch("personal_workbench.dispatch.Codex", FakeCodex), \
             patch("personal_workbench.dispatch_routes.codex_command", return_value="codex"):
            self.checked(self.client.post(f"/api/workspaces/{target}/runs", json={
                "provider":"codex", "request":"检查报告", "client_key":"adoption-1", "memory_ids":[memory_id]}))
            for _ in range(150):
                task = self.detail(target)
                if task["runs"][0]["status"] == "succeeded" and any(item["kind"] == "files" for item in task["events"]):
                    break
                time.sleep(.025)
            else:
                self.fail("Expected completion and file watcher event")
        self.assertEqual([item["id"] for item in task["knowledge"]["adopted"]], [memory_id])
        self.assertEqual(self.detail(source)["knowledge"]["created"][0]["id"], memory_id)
        memories = self.checked(self.client.get("/api/memories"))["memories"]
        self.assertEqual(memories[0]["used_by"][0]["id"], target)
        self.assertEqual(task["files"][0]["path"], "报告.md")
