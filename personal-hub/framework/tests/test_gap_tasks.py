from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
if str(FRAMEWORK_ROOT) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_ROOT))

from engine.completeness import collect_project_completeness
from engine.config import load_config
from engine.gap_tasks import (
    AmbiguousTaskIdError,
    GapTasksStoreError,
    backup_gap_tasks_state,
    create_or_get_gap_task,
    gap_tasks_state_path,
    get_gap_task,
    list_gap_tasks,
    list_gap_tasks_safe,
    restore_gap_tasks_state,
)
from engine.kanban import list_kanban_cards, move_kanban_card
from engine.scaffold import init_project
from web_server import HubRequestHandler


ITALY_FIXTURE = """---
doc_id: "italy-absorption-map"
title: "Italy 项目业务吸收总图与工程完备度诊断"
project: "italy"
doc_type: "architecture"
stage: "active"
sanitized: true
project_mode: "brownfield"
target_level: "L2"
impact: "测试样例"
tags: ["italy"]
feishu_path: "项目沉淀/Italy"
---

# Italy 测试吸收总图

## 6. 软件工程完备度诊断表（对照三档标尺：当前目标 L2）
| 模块编号 | 标准模块 | 当前状态 | 优先级 | 现状说明与下一步动作 |
| :---: | :--- | :---: | :---: | :--- |
| 01 | UI 设计系统与界面限定 | 已有 | P1 | 已有限定 |
| 02 | 领域建模与核心数据契约 | 部分 | P0 | 待固化空集合契约 |
| 03 | 模型 / 核心计算引擎层 | 已有 | P1 | 已跑通 |
| 04 | 外部接入与同步适配层 | 部分 | P1 | 待补重试 |
| 05 | 安全合规与脱敏门禁 | 已有 | P1 | 已配置 |
| 06 | 知识、错题与记忆沉淀 | 已有 | P1 | 已建错题本 |
| 07 | 工程流程与技能制度化 | 已有 | P1 | 已有模板 |
| 08 | 数据治理与生命周期 | 暂缓 | P2 | L3 阶段补齐 |
| 09 | 自动化测试与边界守卫 | 缺失 | P0 | 补齐空门店/缺失大区种子数据回归测试清单 |
| 10 | 可观测性、体检与备份 | 部分 | P1 | 待补日志 |
"""


class GapTasksWK002Test(unittest.TestCase):
    def setUp(self) -> None:
        # Isolate tests from any inherited HUB_VAULT_PATH environment variable
        self._env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self._env_patch.start()
        os.environ.pop("HUB_VAULT_PATH", None)
        self.addCleanup(self._env_patch.stop)

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp.name)
        self.vault_dir = self.tmp_root / "vault"
        (self.vault_dir / "config").mkdir(parents=True)
        (self.vault_dir / "projects" / "italy").mkdir(parents=True)
        (self.vault_dir / "state").mkdir(parents=True)

        self.italy_map = self.vault_dir / "projects" / "italy" / "absorption-map.md"
        self.italy_map.write_text(ITALY_FIXTURE, encoding="utf-8")

        # Seed existing kanban-state.json to verify backward compatibility
        (self.vault_dir / "state" / "kanban-state.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "cards": {
                        "feishu:existing-doc": {
                            "id": "feishu:existing-doc",
                            "source": "feishu",
                            "title": "既有飞书知识卡",
                            "project": "italy",
                            "column": "to_absorb",
                            "feishu_path": "项目沉淀/Italy",
                            "url": "https://feishu.cn/wiki/existing-doc",
                            "local_file": "",
                            "preview": "既有预览",
                            "notes": "",
                            "updated_at": "2026-12-25T00:00:00+00:00",
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        self.config = load_config(
            framework_root=FRAMEWORK_ROOT,
            config_override={
                "vault_path": str(self.vault_dir),
                "local_mirror_dir": str(self.tmp_root / "mirror"),
                "sink": "local-mirror",
            },
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _start_isolated_server(self) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
        server = ThreadingHTTPServer(("127.0.0.1", 0), HubRequestHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread, f"http://127.0.0.1:{port}"

    def _http_json(self, url: str, payload: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"} if data is not None else {},
            method="POST" if data is not None else "GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_case1_double_click_and_concurrent_requests_produce_single_task(self) -> None:
        with mock.patch.dict(os.environ, {"HUB_VAULT_PATH": str(self.vault_dir)}):
            server, _, base_url = self._start_isolated_server()
            try:
                # 1. Sequential double-click
                s1, b1 = self._http_json(f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"})
                s2, b2 = self._http_json(f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"})
                self.assertEqual(s1, 201)
                self.assertEqual(s2, 200)
                self.assertTrue(b1["created"])
                self.assertFalse(b2["created"])
                self.assertEqual(b1["task"]["task_id"], b2["task"]["task_id"])

                # 2. Concurrent burst on module 02 (10 threads racing simultaneously)
                def fire(_: int) -> tuple[int, dict]:
                    return self._http_json(f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "02"})

                with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                    results = list(pool.map(fire, range(10)))

                task_ids = {body["task"]["task_id"] for _, body in results}
                created_flags = [body["created"] for _, body in results]
                self.assertEqual(len(task_ids), 1)
                self.assertEqual(created_flags.count(True), 1)
                self.assertEqual(created_flags.count(False), 9)
                self.assertEqual(len(list_gap_tasks(self.config, project="italy")), 2)
            finally:
                server.shutdown()
                server.server_close()

    def test_case2_persistence_across_reload_and_no_full_doc_copy(self) -> None:
        task, created = create_or_get_gap_task(self.config, "italy", "09")
        self.assertTrue(created)
        self.assertTrue(task["task_id"].startswith("GT-ITALY-"))
        self.assertTrue(task["task_id"].endswith("-09"))
        self.assertEqual(task["gap_key"], "italy::09")

        # Reload cleanly via fresh config instance
        reloaded_cfg = load_config(
            framework_root=FRAMEWORK_ROOT,
            config_override={"vault_path": str(self.vault_dir), "sink": "local-mirror"},
        )
        fetched = get_gap_task(reloaded_cfg, task["task_id"])
        fetched_by_key = get_gap_task(reloaded_cfg, gap_key="italy::09")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched, fetched_by_key)
        assert fetched is not None
        self.assertEqual(fetched["project"], "italy")
        self.assertEqual(fetched["module_no"], "09")
        self.assertEqual(fetched["module_name"], "自动化测试与边界守卫")
        self.assertEqual(fetched["priority"], "P0")
        self.assertEqual(fetched["source_file"], "projects/italy/absorption-map.md")
        self.assertGreater(fetched["source_line"], 1)
        self.assertIn("空门店", fetched["evidence_summary"])
        self.assertTrue(fetched["source_exists"])

        # Verify persisted JSON stays concise (does not copy entire private markdown body)
        raw_store = gap_tasks_state_path(reloaded_cfg).read_text(encoding="utf-8")
        self.assertNotIn("## 6. 软件工程完备度诊断表", raw_store)

    def test_case3_cross_project_isolation_same_module_number(self) -> None:
        init_project(self.config, "spain", display_name="Spain")

        italy_task, c1 = create_or_get_gap_task(self.config, "italy", "09")
        self.assertTrue(c1)
        self.assertEqual(list_gap_tasks(self.config, project="spain"), [])

        spain_task, c2 = create_or_get_gap_task(self.config, "spain", "09")
        self.assertTrue(c2)
        self.assertNotEqual(italy_task["task_id"], spain_task["task_id"])
        self.assertEqual(len(list_gap_tasks(self.config, project="italy")), 1)
        self.assertEqual(len(list_gap_tasks(self.config, project="spain")), 1)
        self.assertEqual(list_gap_tasks(self.config, project="italy")[0]["source_file"], "projects/italy/absorption-map.md")
        self.assertEqual(list_gap_tasks(self.config, project="spain")[0]["source_file"], "projects/spain/absorption-map.md")

    def test_case4_write_failure_leaves_no_partial_state_and_retry_succeeds(self) -> None:
        with mock.patch.dict(os.environ, {"HUB_VAULT_PATH": str(self.vault_dir)}):
            server, _, base_url = self._start_isolated_server()
            try:
                with mock.patch("engine.gap_tasks.os.replace", side_effect=PermissionError("disk locked")):
                    status_err, body_err = self._http_json(
                        f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"}
                    )
                self.assertEqual(status_err, 500)
                self.assertIn("持久化写入失败", body_err["error"])
                # No partial or corrupt file left on disk
                self.assertFalse(gap_tasks_state_path(self.config).exists())
                self.assertEqual(list_gap_tasks(self.config), [])

                # Retry after write recovers -> succeeds cleanly with single record
                status_ok, body_ok = self._http_json(
                    f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"}
                )
                self.assertEqual(status_ok, 201)
                self.assertTrue(body_ok["created"])
                self.assertEqual(len(list_gap_tasks(self.config)), 1)
            finally:
                server.shutdown()
                server.server_close()

    def test_case5_preserves_kanban_scoring_p0_and_source_file_plus_backup_restore(self) -> None:
        before_hash = hashlib.sha256(self.italy_map.read_bytes()).hexdigest()
        before_comp = collect_project_completeness(self.config)[0]
        self.assertEqual(before_comp["score_percent"], 72)
        self.assertEqual(len(before_comp["p0_gaps"]), 2)

        # Create task
        task, created = create_or_get_gap_task(self.config, "italy", "09")
        self.assertTrue(created)

        # Backup & restore roundtrip in isolated temp path
        backup_file = self.tmp_root / "backup" / "gap-tasks.bak.json"
        self.assertTrue(backup_gap_tasks_state(self.config, backup_file))
        gap_tasks_state_path(self.config).unlink()
        self.assertEqual(list_gap_tasks(self.config), [])
        restore_gap_tasks_state(self.config, backup_file)
        self.assertEqual(get_gap_task(self.config, task["task_id"])["task_id"], task["task_id"])

        # Source archive, scoring, P0 count, and existing kanban cards are 100% untouched
        after_hash = hashlib.sha256(self.italy_map.read_bytes()).hexdigest()
        after_comp = collect_project_completeness(self.config)[0]
        self.assertEqual(before_hash, after_hash)
        self.assertEqual(after_comp["score_percent"], 72)
        self.assertEqual(len(after_comp["p0_gaps"]), 2)

        cards = list_kanban_cards(self.config)
        self.assertTrue(any(c["id"] == "feishu:existing-doc" for c in cards))
        moved = move_kanban_card(self.config, "feishu:existing-doc", "governing")
        self.assertEqual(moved["column"], "governing")

    def test_validation_rejects_present_module_and_unknown_project(self) -> None:
        with self.assertRaises(ValueError):
            create_or_get_gap_task(self.config, "italy", "01")  # status is 已有
        with self.assertRaises(FileNotFoundError):
            create_or_get_gap_task(self.config, "nonexistent", "09")
        with self.assertRaises(LookupError):
            create_or_get_gap_task(self.config, "italy", "99")

    def test_r1_hyphen_and_underscore_projects_never_collide_and_legacy_disambiguation(self) -> None:
        init_project(self.config, "demo-a", display_name="Demo Hyphen")
        init_project(self.config, "demo_a", display_name="Demo Underscore")

        # Give each project distinct 09 evidence text
        p_hyphen = self.vault_dir / "projects" / "demo-a" / "absorption-map.md"
        p_under = self.vault_dir / "projects" / "demo_a" / "absorption-map.md"
        p_hyphen.write_text(
            p_hyphen.read_text(encoding="utf-8").replace("待补齐主线与空态边界单测", "HYPHEN-ONLY-EVIDENCE"),
            encoding="utf-8",
        )
        p_under.write_text(
            p_under.read_text(encoding="utf-8").replace("待补齐主线与空态边界单测", "UNDERSCORE-ONLY-EVIDENCE"),
            encoding="utf-8",
        )

        with mock.patch.dict(os.environ, {"HUB_VAULT_PATH": str(self.vault_dir)}):
            server, _, base_url = self._start_isolated_server()
            try:
                s1, b1 = self._http_json(f"{base_url}/api/gap-tasks", {"project": "demo-a", "module_no": "09"})
                s2, b2 = self._http_json(f"{base_url}/api/gap-tasks", {"project": "demo_a", "module_no": "09"})
                self.assertEqual(s1, 201)
                self.assertEqual(s2, 201)
                self.assertNotEqual(b1["task"]["task_id"], b2["task"]["task_id"])

                # Lookup by task_id and by gap_key both return exact project & evidence
                st_a, detail_a = self._http_json(f"{base_url}/api/gap-tasks?gap_key=demo-a::09")
                st_u, detail_u = self._http_json(f"{base_url}/api/gap-tasks?gap_key=demo_a::09")
                self.assertEqual(st_a, 200)
                self.assertEqual(st_u, 200)
                self.assertEqual(detail_a["task"]["project"], "demo-a")
                self.assertIn("HYPHEN-ONLY-EVIDENCE", detail_a["task"]["evidence_summary"])
                self.assertEqual(detail_u["task"]["project"], "demo_a")
                self.assertIn("UNDERSCORE-ONLY-EVIDENCE", detail_u["task"]["evidence_summary"])

                # Lookup by unique task_id also never cross-reads
                st_u2, detail_u2 = self._http_json(
                    f"{base_url}/api/gap-tasks?task_id={b2['task']['task_id']}"
                )
                self.assertEqual(st_u2, 200)
                self.assertEqual(detail_u2["task"]["project"], "demo_a")
            finally:
                server.shutdown()
                server.server_close()

        # Legacy compatibility: even if an older store had colliding task_ids, gap_key resolves cleanly
        # and bare task_id without project raises AmbiguousTaskIdError (never silently cross-reads!)
        gap_tasks_state_path(self.config).write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "tasks": {
                        "demo-a::09": {
                            "task_id": "GT-DEMO-A-09",
                            "gap_key": "demo-a::09",
                            "project": "demo-a",
                            "module_no": "09",
                            "status": "open",
                            "source_file": "projects/demo-a/absorption-map.md",
                            "evidence_summary": "legacy-hyphen",
                        },
                        "demo_a::09": {
                            "task_id": "GT-DEMO-A-09",
                            "gap_key": "demo_a::09",
                            "project": "demo_a",
                            "module_no": "09",
                            "status": "open",
                            "source_file": "projects/demo_a/absorption-map.md",
                            "evidence_summary": "legacy-underscore",
                        },
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.assertEqual(get_gap_task(self.config, gap_key="demo_a::09")["evidence_summary"], "legacy-underscore")
        self.assertEqual(get_gap_task(self.config, "GT-DEMO-A-09", project="demo_a")["project"], "demo_a")
        with self.assertRaises(AmbiguousTaskIdError):
            get_gap_task(self.config, "GT-DEMO-A-09")

    def test_r2_case_insensitive_project_aliases_deduplicate_sequential_and_concurrent(self) -> None:
        with mock.patch.dict(os.environ, {"HUB_VAULT_PATH": str(self.vault_dir)}):
            server, _, base_url = self._start_isolated_server()
            try:
                s1, b1 = self._http_json(f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"})
                s2, b2 = self._http_json(f"{base_url}/api/gap-tasks", {"project": "ITALY", "module_no": "09"})
                s3, b3 = self._http_json(f"{base_url}/api/gap-tasks", {"project": "Italy", "module_no": "9"})
                self.assertEqual(s1, 201)
                self.assertEqual(s2, 200)
                self.assertEqual(s3, 200)
                self.assertTrue(b1["created"])
                self.assertFalse(b2["created"])
                self.assertFalse(b3["created"])
                self.assertEqual(b1["task"]["project"], "italy")
                self.assertEqual(b1["task"]["task_id"], b2["task"]["task_id"])
                self.assertEqual(b1["task"]["task_id"], b3["task"]["task_id"])
                self.assertEqual(len(list_gap_tasks(self.config)), 1)

                # Concurrent mixed-case burst on module 02
                aliases = ["italy", "ITALY", "Italy", "iTaLy", "ITALY", "italy", "Italy", "ITALY"]
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    results = list(
                        pool.map(
                            lambda alias: self._http_json(
                                f"{base_url}/api/gap-tasks", {"project": alias, "module_no": "02"}
                            ),
                            aliases,
                        )
                    )
                self.assertEqual(len({body["task"]["task_id"] for _, body in results}), 1)
                self.assertEqual([body["created"] for _, body in results].count(True), 1)
                self.assertEqual(len(list_gap_tasks(self.config)), 2)
            finally:
                server.shutdown()
                server.server_close()

    def test_r3_corrupt_gap_tasks_json_degrades_gracefully_and_protects_original_file(self) -> None:
        corrupt_payload = '{"schema_version": 1, "tasks": { BROKEN JSON'
        store_path = gap_tasks_state_path(self.config)
        store_path.write_text(corrupt_payload, encoding="utf-8")

        tasks, err = list_gap_tasks_safe(self.config)
        self.assertEqual(tasks, [])
        self.assertIsNotNone(err)
        assert err is not None
        self.assertEqual(err["code"], "GAP_TASKS_STORE_CORRUPT")

        with mock.patch.dict(os.environ, {"HUB_VAULT_PATH": str(self.vault_dir)}):
            server, _, base_url = self._start_isolated_server()
            try:
                # GET /api/state must still return 200 (other workbench modules remain available!)
                st_state, body_state = self._http_json(f"{base_url}/api/state")
                self.assertEqual(st_state, 200)
                self.assertEqual(body_state["gap_tasks"], [])
                self.assertIsNotNone(body_state["gap_tasks_error"])
                self.assertEqual(body_state["gap_tasks_error"]["code"], "GAP_TASKS_STORE_CORRUPT")
                self.assertGreaterEqual(len(body_state["completeness"]), 1)
                self.assertTrue(any(c["id"] == "feishu:existing-doc" for c in body_state["kanban"]))

                # POST /api/gap-tasks must fail with 503 and MUST NOT overwrite corrupt file!
                st_post, body_post = self._http_json(
                    f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"}
                )
                self.assertEqual(st_post, 503)
                self.assertEqual(body_post["code"], "GAP_TASKS_STORE_CORRUPT")
                self.assertEqual(store_path.read_text(encoding="utf-8"), corrupt_payload)
            finally:
                server.shutdown()
                server.server_close()

    def test_r3a_invalid_utf8_bytes_degrades_safely_and_recovers_after_repair(self) -> None:
        bad_bytes = bytes.fromhex("FF FE 7B")
        store_path = gap_tasks_state_path(self.config)
        store_path.write_bytes(bad_bytes)

        with mock.patch.dict(os.environ, {"HUB_VAULT_PATH": str(self.vault_dir)}):
            server, _, base_url = self._start_isolated_server()
            try:
                # 1. GET /api/state -> 200 with gap_tasks_error & recovery hint, other modules intact
                st_state, body_state = self._http_json(f"{base_url}/api/state")
                self.assertEqual(st_state, 200)
                self.assertEqual(body_state["gap_tasks"], [])
                self.assertIsNotNone(body_state["gap_tasks_error"])
                self.assertEqual(body_state["gap_tasks_error"]["code"], "GAP_TASKS_STORE_CORRUPT")
                self.assertTrue(body_state["gap_tasks_error"]["recovery_hint"])
                self.assertGreaterEqual(len(body_state["completeness"]), 1)
                self.assertTrue(any(c["id"] == "feishu:existing-doc" for c in body_state["kanban"]))

                # 2. GET /api/gap-tasks -> 503
                st_get, body_get = self._http_json(f"{base_url}/api/gap-tasks")
                self.assertEqual(st_get, 503)
                self.assertEqual(body_get["code"], "GAP_TASKS_STORE_CORRUPT")

                # 3. POST /api/gap-tasks -> 503 and raw bytes completely untouched
                st_post, body_post = self._http_json(
                    f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"}
                )
                self.assertEqual(st_post, 503)
                self.assertEqual(body_post["code"], "GAP_TASKS_STORE_CORRUPT")
                self.assertEqual(store_path.read_bytes(), bad_bytes)

                # 4. Repair file -> query and creation recover cleanly
                store_path.write_text('{"schema_version": 1, "tasks": {}}\n', encoding="utf-8")
                st_state2, body_state2 = self._http_json(f"{base_url}/api/state")
                self.assertEqual(st_state2, 200)
                self.assertIsNone(body_state2["gap_tasks_error"])
                st_post2, body_post2 = self._http_json(
                    f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"}
                )
                self.assertEqual(st_post2, 201)
                st_get2, body_get2 = self._http_json(f"{base_url}/api/gap-tasks?project=italy")
                self.assertEqual(st_get2, 200)
                self.assertEqual(len(body_get2["tasks"]), 1)
                self.assertEqual(body_get2["tasks"][0]["task_id"], body_post2["task"]["task_id"])
            finally:
                server.shutdown()
                server.server_close()

    def test_r3b_corrupt_inner_record_protects_file_and_keeps_legacy_valid_compatibility(self) -> None:
        store_path = gap_tasks_state_path(self.config)
        corrupt_cases = [
            b'{"tasks":{"italy::09":null}}',
            b'{"schema_version":1,"tasks":{"italy::09":{"task_id":"GT-ONLY-ID"}}}',
            b'{"schema_version":1}',
        ]

        with mock.patch.dict(os.environ, {"HUB_VAULT_PATH": str(self.vault_dir)}):
            server, _, base_url = self._start_isolated_server()
            try:
                for raw_bytes in corrupt_cases:
                    store_path.write_bytes(raw_bytes)

                    st_state, body_state = self._http_json(f"{base_url}/api/state")
                    self.assertEqual(st_state, 200)
                    self.assertEqual(body_state["gap_tasks"], [])
                    self.assertIsNotNone(body_state["gap_tasks_error"])
                    self.assertEqual(body_state["gap_tasks_error"]["code"], "GAP_TASKS_STORE_CORRUPT")
                    self.assertTrue(body_state["gap_tasks_error"]["recovery_hint"])
                    self.assertGreaterEqual(len(body_state["completeness"]), 1)
                    self.assertTrue(any(c["id"] == "feishu:existing-doc" for c in body_state["kanban"]))

                    st_get, body_get = self._http_json(f"{base_url}/api/gap-tasks")
                    self.assertEqual(st_get, 503)
                    self.assertEqual(body_get["code"], "GAP_TASKS_STORE_CORRUPT")

                    st_post, body_post = self._http_json(
                        f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"}
                    )
                    self.assertEqual(st_post, 503)
                    self.assertEqual(body_post["code"], "GAP_TASKS_STORE_CORRUPT")
                    # Original corrupt file bytes must remain 100% untouched
                    self.assertEqual(store_path.read_bytes(), raw_bytes)

                # Repair with legacy valid record (minimal required fields, no optional fields) -> works cleanly
                legacy_valid = {
                    "tasks": {
                        "italy::09": {
                            "task_id": "GT-ITALY-09",
                            "project": "italy",
                            "module_no": "09",
                            "status": "open",
                        }
                    }
                }
                store_path.write_text(json.dumps(legacy_valid, ensure_ascii=False), encoding="utf-8")

                st_state_ok, body_state_ok = self._http_json(f"{base_url}/api/state")
                self.assertEqual(st_state_ok, 200)
                self.assertIsNone(body_state_ok["gap_tasks_error"])
                self.assertEqual(len(body_state_ok["gap_tasks"]), 1)

                st_get_ok, body_get_ok = self._http_json(f"{base_url}/api/gap-tasks?gap_key=italy::09")
                self.assertEqual(st_get_ok, 200)
                self.assertEqual(body_get_ok["task"]["task_id"], "GT-ITALY-09")

                # Idempotent POST returns preserved legacy record without overwriting
                st_post_ok, body_post_ok = self._http_json(
                    f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"}
                )
                self.assertEqual(st_post_ok, 200)
                self.assertFalse(body_post_ok["created"])
                self.assertEqual(body_post_ok["task"]["task_id"], "GT-ITALY-09")
            finally:
                server.shutdown()
                server.server_close()

    def test_r3c_two_tasks_null_timestamp_degrades_safely_and_omitted_timestamp_stays_compatible(self) -> None:
        """
        Regression for Codex final-verification blocker:
        With two valid tasks (italy 09 & 02), setting 09's created_at to JSON null while keeping
        02's string created_at must NOT return HTTP 500 during list sorting; it must trigger
        unified controlled degradation (200 on /api/state with gap_tasks_error, 503 on
        GET/POST /api/gap-tasks, raw bytes untouched). Meanwhile, omitting created_at on a legacy
        record alongside a modern string-timestamped record must remain 100% compatible.
        """
        store_path = gap_tasks_state_path(self.config)
        with mock.patch.dict(os.environ, {"HUB_VAULT_PATH": str(self.vault_dir)}):
            server, _, base_url = self._start_isolated_server()
            try:
                s09, b09 = self._http_json(f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"})
                s02, b02 = self._http_json(f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "02"})
                self.assertEqual(s09, 201)
                self.assertEqual(s02, 201)
                orig_ts_09 = b09["task"]["created_at"]
                self.assertIsInstance(orig_ts_09, str)
                self.assertIsInstance(b02["task"]["created_at"], str)

                # 1. Corrupt ONLY italy::09 created_at -> JSON null while keeping italy::02 intact
                data = json.loads(store_path.read_text(encoding="utf-8"))
                data["tasks"]["italy::09"]["created_at"] = None
                corrupt_bytes = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                store_path.write_bytes(corrupt_bytes)

                st_state, body_state = self._http_json(f"{base_url}/api/state")
                self.assertEqual(st_state, 200)
                self.assertEqual(body_state["gap_tasks"], [])
                self.assertIsNotNone(body_state["gap_tasks_error"])
                self.assertEqual(body_state["gap_tasks_error"]["code"], "GAP_TASKS_STORE_CORRUPT")
                self.assertTrue(body_state["gap_tasks_error"]["recovery_hint"])
                self.assertGreaterEqual(len(body_state["completeness"]), 1)
                self.assertTrue(any(c["id"] == "feishu:existing-doc" for c in body_state["kanban"]))

                st_get, body_get = self._http_json(f"{base_url}/api/gap-tasks")
                self.assertEqual(st_get, 503)
                self.assertEqual(body_get["code"], "GAP_TASKS_STORE_CORRUPT")

                st_post, body_post = self._http_json(
                    f"{base_url}/api/gap-tasks", {"project": "italy", "module_no": "09"}
                )
                self.assertEqual(st_post, 503)
                self.assertEqual(body_post["code"], "GAP_TASKS_STORE_CORRUPT")
                # Raw corrupt file bytes must remain 100% untouched
                self.assertEqual(store_path.read_bytes(), corrupt_bytes)

                # 2. Legacy valid record compatibility: delete created_at from 09, keep 02 string timestamp
                del data["tasks"]["italy::09"]["created_at"]
                store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

                st_state_leg, body_state_leg = self._http_json(f"{base_url}/api/state")
                self.assertEqual(st_state_leg, 200)
                self.assertIsNone(body_state_leg["gap_tasks_error"])
                self.assertEqual(len(body_state_leg["gap_tasks"]), 2)

                st_get_leg, body_get_leg = self._http_json(f"{base_url}/api/gap-tasks?project=italy")
                self.assertEqual(st_get_leg, 200)
                self.assertEqual([t["module_no"] for t in body_get_leg["tasks"]], ["02", "09"])

                # 3. Restore string created_at on 09 -> full recovery
                data["tasks"]["italy::09"]["created_at"] = orig_ts_09
                store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                st_get_ok, body_get_ok = self._http_json(f"{base_url}/api/gap-tasks?project=italy")
                self.assertEqual(st_get_ok, 200)
                self.assertEqual(len(body_get_ok["tasks"]), 2)
            finally:
                server.shutdown()
                server.server_close()

    def test_r4_config_override_beats_inherited_hub_vault_path(self) -> None:
        decoy_vault = self.tmp_root / "decoy-real-vault"
        decoy_vault.mkdir(parents=True, exist_ok=True)
        with mock.patch.dict(os.environ, {"HUB_VAULT_PATH": str(decoy_vault)}):
            cfg = load_config(
                framework_root=FRAMEWORK_ROOT,
                config_override={"vault_path": str(self.vault_dir), "sink": "local-mirror"},
            )
            self.assertEqual(cfg.vault_root, self.vault_dir.resolve())


if __name__ == "__main__":
    unittest.main(verbosity=2)
