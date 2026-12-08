from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from zipfile import ZipFile

from fastapi.testclient import TestClient

from .app import create_app
from .runner import RunFailure


DRAFT = "## 关键事实\n材料中的项目属于南区 [S1]。\n未确认的出处 [S99]。"


class FakeModel:
    name = "local-test-model"

    def __init__(self, *, fail=False):
        self.calls = []
        self.fail = fail

    def ready(self):
        return True

    def complete(self, system, user, *, structured=False):
        self.calls.append((system, user, structured))
        if self.fail:
            raise RunFailure("测试模拟本地模型不可用。")
        if structured:
            return json.dumps({
                "items": [{
                    "kind": "workflow",
                    "title": "采购业务复核",
                    "content": "先核验采购材料，再分组记录缺项。",
                }]
            }, ensure_ascii=False)
        return DRAFT


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.directory = Path(folder) / "workspace"
        self.model = FakeModel()
        self.client = self.enterContext(TestClient(create_app(self.directory, self.model)))

    def request(self, method, path, code=200, *, client=None, **kwargs):
        response = (client or self.client).request(method, path, **kwargs)
        self.assertEqual(response.status_code, code, response.text)
        return response

    def task(self, title="采购整理", scope="采购业务", brief="梳理南区项目采购材料。"):
        return self.request("POST", "/api/tasks", 201, json={
            "title": title, "business_type": scope, "brief": brief,
        }).json()

    def upload(self, task, filename, content):
        return self.request(
            "POST", f"/api/tasks/{task}/documents", 201,
            files={"file": (filename, content, "application/octet-stream")},
        ).json()

    def wait_for_job(self, task, job, *, expected="succeeded", client=None):
        deadline = time.monotonic() + 8
        path = f"/api/tasks/{task}"
        while time.monotonic() < deadline:
            detail = self.request("GET", path, client=client).json()
            selected = next((item for item in detail["jobs"] if item["id"] == job), None)
            if selected and selected["status"] in {"succeeded", "failed"}:
                self.assertEqual(selected["status"], expected, selected)
                return detail
            time.sleep(.03)
        self.fail(f"Task {task} job {job} did not finish.")

    def test_document_to_draft_is_scoped_and_has_auditable_sources(self):
        task_id = self.task()["id"]
        other_id = self.task("另一个采购任务")["id"]
        own_data = "南区项目需要核验。\n".encode()
        own = self.upload(task_id, "采购记录.txt", own_data)
        private = self.upload(other_id, "其他任务材料.txt", "其他任务独占口令。".encode())
        failed = self.upload(task_id, "坏文件.pdf", b"invalid data")
        self.assertEqual(own["status"], "ready")
        self.assertEqual(failed["status"], "failed")
        self.assertIn("PDF 格式无效", failed["error"])
        self.request("GET", f'/api/tasks/{task_id}/documents/{private["id"]}/sources', 404)
        self.request("GET", f'/api/tasks/{task_id}/documents/{private["id"]}/download', 404)
        self.assertEqual(self.request(
            "GET", f'/api/tasks/{task_id}/documents/{own["id"]}/download'
        ).content, own_data)
        location = self.request(
            "GET", f'/api/tasks/{task_id}/documents/{own["id"]}/sources'
        ).json()["sources"][0]
        self.assertEqual(location["locator"], "第 1 行")

        result = self.request("POST", f"/api/tasks/{task_id}/runs", 202, json={}).json()
        after = self.wait_for_job(task_id, result["job_id"])
        response = after["messages"][-1]
        self.assertEqual(response["role"], "assistant")
        self.assertIn("[S1]", response["content"])
        self.assertIn("【出处待核】", response["content"])
        self.assertNotIn("[S99]", response["content"])
        self.assertEqual(response["sources"], [location])
        self.assertEqual(after["drafts"][0]["content"], response["content"])
        self.assertEqual(after["drafts"][0]["version"], 1)
        self.assertIn("南区项目需要核验", self.model.calls[-1][1])
        self.assertNotIn("其他任务独占口令", self.model.calls[-1][1])
        version_id = after["drafts"][0]["id"]
        export_url = f"/api/tasks/{task_id}/drafts/{version_id}/export"
        self.assertIn("关键事实", self.request("GET", export_url).text)
        docx = self.request("GET", export_url, params={"format": "docx"})
        with ZipFile(BytesIO(docx.content)) as archive:
            self.assertIn("word/document.xml", archive.namelist())

    def test_archive_is_idempotent_and_only_approved_scoped_memory_is_reused(self):
        source = self.task()["id"]
        draft = self.request(
            "POST", f"/api/tasks/{source}/drafts", 201,
            json={"title": "定稿", "content": "确保业务复核有材料依据。"},
        ).json()
        next_id = self.task("采购复核后续")["id"]
        other_id = self.task("客服工单", "客服业务", "")["id"]
        endpoint = f"/api/tasks/{source}/archive"
        archived = self.request("POST", endpoint, json={"draft_id": draft["id"]}).json()
        job_id = archived["jobs"][0]["id"]
        self.assertEqual(self.request("POST", endpoint, json={}).json()["archive"], archived["archive"])
        completed = self.wait_for_job(source, job_id)
        self.assertEqual(completed["status"], "archived")
        self.assertEqual(completed["archive"]["draft_id"], draft["id"])
        self.assertEqual([job["kind"] for job in completed["jobs"]], ["memory"])
        self.request("POST", f"/api/tasks/{source}/runs", 409, json={})
        self.assertEqual(
            self.request("POST", f"/api/tasks/{source}/memory-run", 202).json()["job_id"],
            job_id,
        )
        [memory] = self.request("GET", "/api/memories", params={"status": "pending"}).json()["memories"]
        self.assertEqual(memory["source_task_id"], source)
        self.assertEqual(self.request("GET", f"/api/tasks/{next_id}").json()["suggestions"]["memories"], [])
        self.request("PATCH", f'/api/memories/{memory["id"]}', json={"status": "approved"})
        self.assertEqual(
            [item["id"] for item in self.request("GET", f"/api/tasks/{next_id}").json()["suggestions"]["memories"]],
            [memory["id"]],
        )
        self.assertEqual(self.request("GET", f"/api/tasks/{other_id}").json()["suggestions"]["memories"], [])
        for task, use_memory in ((next_id, True), (other_id, False)):
            run = self.request("POST", f"/api/tasks/{task}/runs", 202, json={"memory_ids": [memory["id"]]}).json()
            self.wait_for_job(task, run["job_id"])
            self.assertEqual("先核验采购材料" in self.model.calls[-1][1], use_memory)

    def test_skills_version_enable_and_markdown_library(self):
        task_id = self.task()["id"]
        skill = self.request(
            "POST", "/api/skills", 201,
            json={"title": "采购处理偏好", "business_type": "采购业务", "content": "先出旧模板。"},
        ).json()
        endpoint = f'/api/skills/{skill["id"]}'
        updated = self.request("PATCH", endpoint, json={"content": "先列审核清单。"}).json()
        self.assertEqual(updated["version"], 2)
        self.assertEqual([item["content"] for item in updated["versions"]], ["先列审核清单。", "先出旧模板。"])
        active = self.request("POST", f"/api/tasks/{task_id}/runs", 202, json={"skill_ids": [skill["id"]]}).json()
        self.wait_for_job(task_id, active["job_id"])
        self.assertIn("先列审核清单", self.model.calls[-1][1])
        disabled = self.request("PATCH", endpoint, json={"enabled": False}).json()
        self.assertEqual(disabled["version"], 2)
        self.assertFalse(disabled["enabled"])
        self.assertNotIn(skill["id"], [
            item["id"] for item in self.request("GET", f"/api/tasks/{task_id}").json()["suggestions"]["skills"]
        ])
        inactive = self.request("POST", f"/api/tasks/{task_id}/runs", 202, json={"skill_ids": [skill["id"]]}).json()
        self.wait_for_job(task_id, inactive["job_id"])
        self.assertNotIn("先列审核清单", self.model.calls[-1][1])
        self.assertIn("停用", self.request("GET", endpoint + "/export").text)
        skill_file = f'skills/skill-{skill["id"]}/SKILL.md'
        with ZipFile(BytesIO(self.request("GET", "/api/skills/export").content)) as archive:
            self.assertIn(skill_file, archive.read("SKILL.md").decode())
            self.assertIn("先列审核清单", archive.read(skill_file).decode())
        self.assertIn("采购处理偏好", (self.directory / "SKILL.md").read_text(encoding="utf-8"))

    def test_backup_restore_opens_separately_and_preserves_original_material(self):
        task_id = self.task()["id"]
        document = self.upload(task_id, "采购材料.txt", "备份原文".encode())
        entry = self.request("GET", "/api/backup")
        self.assertIn("application/zip", entry.headers["content-type"])
        self.request("PATCH", f"/api/tasks/{task_id}", json={"title": "备份后修改"})
        self.request("POST", "/api/backup/restore", 400, files={"file": ("bad.zip", b"invalid")})
        result = self.request(
            "POST", "/api/backup/restore",
            files={"file": ("workbench.zip", entry.content, "application/zip")},
        ).json()
        destination = Path(result["restored_dir"])
        self.assertNotEqual(destination, self.directory)
        self.assertEqual(self.request("GET", f"/api/tasks/{task_id}").json()["title"], "备份后修改")
        with TestClient(create_app(destination, FakeModel())) as restored:
            copy = self.request("GET", f"/api/tasks/{task_id}", client=restored).json()
            self.assertEqual(copy["title"], "采购整理")
            path = f'/api/tasks/{task_id}/documents/{document["id"]}/download'
            self.assertEqual(self.request("GET", path, client=restored).content, "备份原文".encode())

    def test_retry_after_failure_and_restart_retains_only_original_user_message(self):
        self.model.fail = True
        task_id = self.task()["id"]
        endpoint = f"/api/tasks/{task_id}"
        message = "请先确认责任分配。"
        result = self.request("POST", endpoint + "/runs", 202, json={"mode": "chat", "message": message}).json()
        job_id = result["job_id"]
        failed = self.wait_for_job(task_id, job_id, expected="failed")
        self.assertEqual([item["role"] for item in failed["messages"]], ["user"])
        self.assertIn("不可用", failed["jobs"][0]["error"])
        self.assertEqual(failed["drafts"], [])

        # Use an isolated copy to emulate a persisted job left running at a hard stop.
        interrupted = self.directory.with_name("interrupted")
        interrupted.mkdir()
        with closing(sqlite3.connect(self.directory / "workbench.sqlite3")) as current:
            with closing(sqlite3.connect(interrupted / "workbench.sqlite3")) as copied:
                current.backup(copied)
                copied.execute(
                    "UPDATE jobs SET status='running', error=NULL, finished_at=NULL WHERE id=?", (job_id,)
                )
                copied.commit()
        recovered_model = FakeModel()
        with TestClient(create_app(interrupted, recovered_model)) as recovered:
            old = self.request("GET", endpoint, client=recovered).json()
            self.assertEqual(old["jobs"][0]["status"], "failed")
            self.assertIn("中断", old["jobs"][0]["error"])
            retried = self.request(
                "POST", endpoint + "/runs", 202, client=recovered, json={"retry_job_id": job_id}
            ).json()
            finished = self.wait_for_job(task_id, retried["job_id"], client=recovered)
            self.assertEqual([item["role"] for item in finished["messages"]], ["user", "assistant"])
            self.assertEqual(finished["messages"][0]["content"], message)
            self.assertIn(message, recovered_model.calls[-1][1])
            self.assertEqual(finished["drafts"], [])


if __name__ == "__main__":
    unittest.main()
