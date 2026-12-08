import json
import os
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

from .app import create_app
from .sync import OpenTask
from .sync_bridge import Bridge


class Model:
    name = "test"

    def __init__(self):
        self.inputs = []

    def ready(self):
        return True

    def complete(self, system, user, *, structured=False):
        self.inputs.append(user)
        if structured:
            return '{"items":[{"kind":"workflow","title":"先核对数据","content":"先核对同步文档中的事实。"}]}'
        return "## 业务方向\n\n最新事实 [S1]"


def snapshot(objective="根据源码和测试用例修复代码并完成部署"):
    return {
        "title": "修复代码并部署", "status": "in_progress", "objective": objective,
        "progress": [], "facts": ["测试已经过去"], "evidence": [], "suggestions": [],
        "open_questions": [], "next_steps": ["核对上线"], "artifacts": [],
    }


class SyncTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.model = Model()
        self.client = self.enterContext(TestClient(create_app(folder, self.model)))
        self.tokens = json.loads((Path(folder) / "sync-access.json").read_text(encoding="utf-8"))
        self.prefix = "/api/v1/sync/tasks"

    def auth(self, client):
        return {"Authorization": "Bearer " + self.tokens[client]}

    def open(self, client, key, existing=None):
        args = {"client_task_id": key, "title": "同名任务"}
        if existing:
            args["work_id"] = existing
        result = self.client.post(self.prefix + "/open", json=args, headers=self.auth(client))
        result.raise_for_status()
        return result.json()

    def put(self, client, work, key, revision, data, event=None):
        return self.client.put(f"{self.prefix}/{work}/snapshot", headers=self.auth(client), json={
            "client_task_id": key, "base_revision": revision, "snapshot": data,
            "event_id": event or uuid4().hex,
        })

    def wait_job(self, url, kind):
        for _ in range(70):
            current = self.client.get(url).json()
            matching = next((job for job in current["jobs"] if job["kind"] == kind), None)
            if matching and matching["status"] == "succeeded":
                return current
            if matching:
                self.assertNotEqual(matching["status"], "failed", matching["error"])
            time.sleep(.04)
        self.fail(f"{kind} test job never completed")

    def test_cross_client_atomic_snapshot_and_replay(self):
        self.assertEqual(self.client.post(self.prefix + "/open", json={"client_task_id": "x"}).status_code, 401)
        first = self.open("workbuddy", "wb.1")
        other = self.open("codex", "cx.other")
        work = first["work_id"]
        self.assertNotEqual(work, other["work_id"])
        self.assertEqual(work, self.open("workbuddy", "wb.1")["work_id"])
        self.assertEqual(first["document_url"], f'/#task-{first["task_id"]}')
        self.assertEqual(self.put("codex", work, "cx.other", 0, snapshot()).status_code, 403)
        self.assertEqual(self.open("codex", "cx.continue", work)["work_id"], work)
        one = self.put("workbuddy", work, "wb.1", 0, snapshot(), "initial")
        self.assertEqual(one.json()["category"], "开发与测试")
        self.assertEqual(one.json()["revision"], 1)
        newer = snapshot("源码已复核，最新结论应先增加测试再部署")
        self.assertEqual(self.put("codex", work, "cx.continue", 1, newer).json()["revision"], 2)
        self.assertEqual(self.put("workbuddy", work, "wb.1", 1, snapshot()).status_code, 409)
        replay = self.put("workbuddy", work, "wb.1", 0, snapshot(), "initial").json()
        self.assertEqual((replay["revision"], replay["accepted_revision"]), (2, 1))
        self.assertEqual(replay["snapshot"], newer)
        self.assertEqual(self.put("workbuddy", work, "wb.1", 2, newer).json()["revision"], 2)
        tasks = self.client.get("/api/tasks").json()["tasks"]
        self.assertEqual(len(tasks), 2)
        self.assertTrue(self.client.get("/api/backup").content.startswith(b"PK"))

    def test_offline_updates_keep_latest_full_snapshot(self):
        folder = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, {"PERSONAL_WORKBENCH_DATA": folder}):
            bridge = Bridge("codex")
        with patch.object(bridge, "request", return_value=(0, {})):
            self.assertEqual(bridge.open(OpenTask(client_task_id="offline"))["delivery"], "pending")
            for event in ("first", "latest"):
                bridge.send("offline", "put", {
                    "event_id": event, "client_task_id": "offline", "base_revision": 0, "snapshot": snapshot(event),
                })
        with patch.object(bridge, "request", side_effect=[
            (200, {"work_id": "WK-1", "revision": 0}),
            (200, {"work_id": "WK-1", "revision": 1}),
        ]) as delivered:
            self.assertTrue(bridge.flush())
        self.assertEqual(delivered.call_count, 2)
        self.assertEqual(delivered.call_args.args[2]["event_id"], "latest")

    def test_snapshots_feed_drafts_and_memory_with_manual_category(self):
        result = self.open("codex", "session-123")
        task_url = f'/api/tasks/{result["task_id"]}'
        self.put("codex", result["work_id"], "session-123", 0, snapshot()).raise_for_status()
        self.client.patch(task_url, json={"business_type": "交付审核"}).raise_for_status()
        self.put("codex", result["work_id"], "session-123", 1, snapshot("先核对客户签字")).raise_for_status()
        self.client.post(task_url + "/runs", json={"mode": "draft"}).raise_for_status()
        task = self.wait_job(task_url, "draft")
        self.assertEqual(task["business_type"], "交付审核")
        self.assertIn("先核对客户签字", self.model.inputs[0])
        self.assertEqual(task["messages"][-1]["sources"][0]["locator"], f'{result["work_id"]} · v2')
        self.assertEqual(task["sync_document"]["revision"], 2)
        self.client.post(task_url + "/archive", json={}).raise_for_status()
        self.wait_job(task_url, "memory")
        self.assertIn("先核对客户签字", self.model.inputs[1])
        self.assertEqual(self.put("codex", result["work_id"], "session-123", 2, snapshot()).status_code, 409)


if __name__ == "__main__":
    unittest.main()
