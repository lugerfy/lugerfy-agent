from pathlib import Path
from tempfile import TemporaryDirectory
import json
import time
from threading import Event
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from .app import create_app
from .dispatch import RESERVED_FILE
from .dispatch_providers import Codex, WorkBuddy
from .test_sync import Model


class FakeCodex:
    def __init__(self, directory, emit, link):
        self.directory, self.emit, self.link = directory, emit, link

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def run(self, previous, prompt):
        self.link(previous or "thr_first")
        self.emit("provider_turn", {"turn_id":"fake_turn"}, "running")
        self.emit("plan", {"steps": [{"step":"检查报告", "status":"completed"}]})
        self.emit("reply", {"text": "验收内容"})
        (self.directory / "报告.md").write_text("验证完成", encoding="utf-8")


class DeskTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(self.root, Model())
        self.client = self.enterContext(TestClient(self.app))
        self.task = self.checked(self.client.post("/api/workspaces", json={"title": "交付报告", "brief": "明确报告目标"}))
        self.url = f'/api/workspaces/{self.task["id"]}'

    def checked(self, response):
        self.assertLess(response.status_code, 300, response.text)
        return response.json()

    def detail(self):
        return self.checked(self.client.get(self.url))

    def wait(self, status):
        for _ in range(100):
            task = self.detail()
            if task["runs"] and task["runs"][0]["status"] == status:
                return task
            time.sleep(.025)
        self.fail(self.detail()["runs"])

    def test_upload_update_archive_resume_and_backup(self):
        for content in (b"old", b"new"):
            self.checked(self.client.post(self.url + "/files", data={"paths":"materials/nested/summary.txt"},
                         files={"files":("summary.txt", content, "text/plain")}))
        self.assertEqual(self.client.post(self.url+"/files", data={"paths":"../outside.txt"},
                         files={"files":("x",b"x")}).status_code, 422)
        self.assertEqual(self.client.post(self.url+"/files", data={"paths":"NUL.txt"},
                         files={"files":("x",b"x")}).status_code, 422)
        self.assertEqual(self.checked(self.client.get(self.url+"/file",
                         params={"path":"materials/nested/summary.txt","preview":True}))["text"], "new")
        with patch("personal_workbench.dispatch.Codex", FakeCodex), \
             patch("personal_workbench.dispatch_routes.codex_command", return_value="codex"):
            form = {"provider":"codex","request":"完成阶段一","client_key":"dispatch-test-key"}
            one = self.checked(self.client.post(self.url+"/runs",json=form))
            self.assertEqual(self.checked(self.client.post(self.url+"/runs",json=form))["run_id"], one["run_id"])
            self.assertEqual(self.client.post(self.url+"/runs",json={**form,"request":"different"}).status_code, 409)
            result = self.wait("succeeded")
        self.assertEqual(result["links"]["codex"], "thr_first")
        self.assertGreater(result["document"]["revision"], 1)
        self.assertIn("验收内容", result["document"]["markdown"])
        self.assertEqual(len(result["runs"]), 1)
        self.checked(self.client.post(self.url+"/finish"))
        for _ in range(100):
            if self.detail()["memory_job"]["status"] == "succeeded":
                break
            time.sleep(.025)
        archive = self.detail()["archive"]
        self.assertEqual(self.detail()["status"], "archived")
        self.checked(self.client.post(self.url+"/reopen"))
        self.checked(self.client.post(self.url+"/finish"))
        self.assertEqual(self.detail()["archive"]["task_id"], archive["task_id"])
        with self.app.state.dispatcher.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs WHERE kind='memory'").fetchone()[0], 1)
        zipped = self.client.get("/api/backup").content
        restored = self.checked(self.client.post("/api/backup/restore", files={"file":("backup.zip",zipped)}))
        restored_path = Path(restored["restored_dir"]) / "workspaces" / self.task["work_id"]
        self.assertEqual((restored_path / "materials/nested/summary.txt").read_text(), "new")
        self.assertEqual((restored_path / "报告.md").read_text(encoding="utf-8"), "验证完成")

    def test_running_round_updates_the_same_structured_document(self):
        planned = Event()
        proceed = Event()

        class PausedCodex(FakeCodex):
            def run(self, previous, prompt):
                self.emit("provider_turn", {"turn_id": "fake_turn"}, "running")
                self.emit("plan", {"steps": [{"step": "核对事实", "status": "inProgress"}]})
                planned.set()
                if proceed.wait(5):
                    self.emit("reply", {"text": "第二版结果"})

        with patch("personal_workbench.dispatch.Codex", PausedCodex), \
             patch("personal_workbench.dispatch_routes.codex_command", return_value="codex"):
            self.checked(self.client.post(self.url + "/runs", json={
                "provider": "codex", "request": "验收", "client_key": "live-doc-test",
            }))
            try:
                self.assertTrue(planned.wait(3))
                during = self.detail()["document"]
                self.assertIn("核对事实", during["snapshot"]["progress"][0])
            finally:
                proceed.set()
            final = self.wait("succeeded")["document"]
        self.assertEqual(during["work_id"], final["work_id"])
        self.assertGreater(final["revision"], during["revision"])
        self.assertIn("第二版结果", final["markdown"])

    def test_workbuddy_requires_verified_workspace(self):
        with patch.object(self.app.state.dispatcher.buddy, "configured", return_value=False):
            self.assertEqual(self.client.post(self.url+"/runs",json={"provider":"workbuddy",
                                "request":"任务","client_key":"workbuddy-bad"}).status_code, 409)
        buddy = self.app.state.dispatcher.buddy
        with patch.object(buddy, "configured", return_value=True), \
             patch.object(buddy, "online", return_value=True), patch.object(buddy, "send", return_value="msg-test"):
            run = self.checked(self.client.post(self.url+"/runs",json={"provider":"workbuddy",
                               "request":"任务","client_key":"workbuddy-yes"}))["run_id"]
            self.wait("waiting")
        checkpoint = f"/api/dispatch/workbuddy/runs/{run}/checkpoint"
        data = {"state":"running","challenge":"x"*24}
        self.assertEqual(self.client.post(checkpoint,json=data).status_code, 401)
        credentials = json.loads((self.root/"sync-access.json").read_text())["workbuddy"]
        headers = {"Authorization":"Bearer " + credentials}
        self.assertEqual(self.client.post(checkpoint,json=data,headers=headers).status_code, 403)
        marker = Path(self.task["directory"])/RESERVED_FILE
        data["challenge"] = marker.read_text()
        self.checked(self.client.post(checkpoint,json=data,headers=headers))
        self.checked(self.client.post(checkpoint,json=data,headers=headers))
        self.checked(self.client.post(checkpoint,json={**data,"state":"succeeded","text":"验收完成"},headers=headers))
        late = self.checked(self.client.post(checkpoint,json={**data,"text":"迟到的回传"},headers=headers))
        self.assertEqual(late["state"], "succeeded")
        result = self.wait("succeeded")
        self.assertEqual(result["runs"][0]["reply"], "验收完成")
        self.assertEqual(sum(item["kind"] == "buddy_checkpoint" for item in result["events"]), 2)

    def test_oauth_and_provider_loopback_without_live_credentials(self):
        def route(request):
            if request.url.path.endswith("/token"):
                return httpx.Response(200,json={"access_token":"test", "refresh_token":"refresh", "expires_in":3600})
            self.assertEqual(request.headers["Authorization"], "Bearer test")
            answer = {"online":True} if not request.url.path.endswith("/message") else {"message_id":"one"}
            return httpx.Response(200,json={"code":0,"data":answer})
        buddy = WorkBuddy(self.root, httpx.Client(transport=httpx.MockTransport(route)))
        self.addCleanup(buddy.close)
        uri = buddy.configure("app","test-secret","http://127.0.0.1:8012/callback")
        self.assertIn("localassistant.invokable",uri)
        buddy.callback("one-time-code", buddy.read()["state"])
        self.assertTrue(buddy.online())
        self.assertEqual(buddy.send("合成测试"),"one")

    def test_codex_approval_is_explicit(self):
        adapter = Codex(self.root, lambda *args: None, lambda *_:None)
        with patch.object(adapter,"write") as sent:
            adapter.handle({"method":"item/commandExecution/requestApproval","id":7,"params":{"command":"echo test"}})
            sent.assert_not_called()
            self.assertFalse(adapter.decide("7","acceptForSession",None))
            self.assertTrue(adapter.decide("7","accept",None))
            sent.assert_called_once_with({"id":7,"result":{"decision":"accept"}})


if __name__ == "__main__":
    unittest.main()
