from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

FRAMEWORK_ROOT = Path(__file__).resolve().parent.parent
if str(FRAMEWORK_ROOT) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_ROOT))

from adapters.cli.antigravity import AntigravityAdapter
from adapters.cli.codex import CodexAdapter
from adapters.cli.workbuddy import WorkBuddyAdapter
from adapters.sinks.local_mirror import LocalMirrorSink
from engine.completeness import collect_project_completeness
from engine.config import load_config
from engine.doctor import run_doctor
from engine.governance import promote_domain_to_skill, run_governance_audit, set_mistake_status
from engine.indexer import build_indexes
from engine.intake import intake_inbox, intake_markdown, pull_registered_drafts
from engine.kanban import list_kanban_cards, move_kanban_card
from engine.scaffold import init_project, init_vault
from engine.search import search_hub
from engine.skill_factory import create_custom_skill
from engine.syncer import run_sync
from web_server import build_state_snapshot


class PersonalHubE2ETest(unittest.TestCase):
    def setUp(self) -> None:
        # Isolate tests from any inherited HUB_VAULT_PATH environment variable
        self._env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self._env_patch.start()
        os.environ.pop("HUB_VAULT_PATH", None)
        self.addCleanup(self._env_patch.stop)

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp.name)
        self.vault_dir = self.tmp_root / "vault"
        self.mirror_dir = self.tmp_root / "mirror"
        self.biz_workspace = self.tmp_root / "business-italy-repo"

        (self.vault_dir / "config").mkdir(parents=True)
        (self.vault_dir / "projects").mkdir(parents=True)
        (self.vault_dir / "state").mkdir(parents=True)
        (self.biz_workspace).mkdir(parents=True)

        (self.vault_dir / "config" / "private-sanitize.rules.json").write_text(
            json.dumps(
                {
                    "regex_rules": [],
                    "forbidden_keywords": ["SECRET_CLIENT_ACME"],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        self.config = load_config(
            framework_root=FRAMEWORK_ROOT,
            config_override={
                "vault_path": str(self.vault_dir),
                "local_mirror_dir": str(self.mirror_dir),
                "sink": "local-mirror",
            },
        )
        self.sink = LocalMirrorSink(self.mirror_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_ac1_passive_intake_is_strictly_zero_invasion(self) -> None:
        source_md = self.biz_workspace / "routing-phase1.md"
        original_content = "# 排线模块一阶段方案\n\n先定数据契约，再跑通主线闭环。\n"
        source_md.write_text(original_content, encoding="utf-8")
        mtime_before = source_md.stat().st_mtime_ns

        res = intake_markdown(
            config=self.config,
            source_path=source_md,
            project="italy",
            doc_type="milestone",
            stage="draft",
            impact="锁定排线模块核心契约",
            sanitized=True,
        )

        # Business workspace untouched: exact same bytes, exact same mtime, no extra files created
        self.assertEqual(source_md.read_text(encoding="utf-8"), original_content)
        self.assertEqual(source_md.stat().st_mtime_ns, mtime_before)
        self.assertEqual(list(self.biz_workspace.iterdir()), [source_md])
        self.assertTrue(res.target_path.exists())
        self.assertIn('stage: "draft"', res.target_path.read_text(encoding="utf-8"))

    def test_ac2_stage_filtering_and_idempotent_upsert(self) -> None:
        draft_src = self.biz_workspace / "wip.md"
        draft_src.write_text("# 草稿\n\n未定稿内容。\n", encoding="utf-8")
        intake_markdown(
            self.config,
            source_path=draft_src,
            project="italy",
            doc_type="milestone",
            stage="draft",
            doc_id="italy-wip",
            sanitized=True,
        )

        ready_src = self.biz_workspace / "v1-frame.md"
        ready_src.write_text("# 框架定稿\n\n第一版脱敏框架。\n", encoding="utf-8")
        res = intake_markdown(
            self.config,
            source_path=ready_src,
            project="italy",
            doc_type="milestone",
            stage="milestone",
            doc_id="italy-v1-frame",
            impact="完成主线框架定稿",
            sanitized=True,
        )

        # Sync 1: draft skipped, milestone created
        s1 = run_sync(self.config, self.sink, project_filter="italy")
        actions1 = {i.doc_id: i.action for i in s1.items}
        self.assertEqual(actions1["italy-wip"], "SKIPPED_DRAFT")
        self.assertEqual(actions1["italy-v1-frame"], "CREATED")
        remote_id_1 = next(i.remote_id for i in s1.items if i.doc_id == "italy-v1-frame")

        # Sync 2: unchanged -> SKIPPED_UNCHANGED
        s2 = run_sync(self.config, self.sink, project_filter="italy")
        actions2 = {i.doc_id: i.action for i in s2.items}
        self.assertEqual(actions2["italy-v1-frame"], "SKIPPED_UNCHANGED")

        # Sync 3: modify vault doc -> UPDATED in place with identical remote_id & single mirror file
        res.target_path.write_text(
            res.target_path.read_text(encoding="utf-8") + "\n补充主线验收细节。\n",
            encoding="utf-8",
        )
        s3 = run_sync(self.config, self.sink, project_filter="italy")
        item3 = next(i for i in s3.items if i.doc_id == "italy-v1-frame")
        self.assertEqual(item3.action, "UPDATED")
        self.assertEqual(item3.remote_id, remote_id_1)
        mirrored_docs = list(self.mirror_dir.rglob("*.md"))
        self.assertEqual(len(mirrored_docs), 1)
        self.assertIn("补充主线验收细节", mirrored_docs[0].read_text(encoding="utf-8"))

    def test_ac3_sanitizer_hard_gate_blocks_and_reports_lines(self) -> None:
        bad_src = self.biz_workspace / "unsafe.md"
        bad_src.write_text(
            "# 不安全文档\n\n内网地址 192.168.191.25 属于 SECRET_CLIENT_ACME。\n",
            encoding="utf-8",
        )
        res = intake_markdown(
            self.config,
            source_path=bad_src,
            project="italy",
            doc_type="milestone",
            stage="milestone",
            doc_id="italy-unsafe",
            sanitized=True,
        )

        s_bad = run_sync(self.config, self.sink, project_filter="italy")
        self.assertEqual(s_bad.blocked_count, 1)
        item = s_bad.items[0]
        self.assertEqual(item.action, "BLOCKED")
        rule_ids = {v.rule_id for v in item.violations}
        self.assertIn("INTERNAL_IPV4", rule_ids)
        self.assertIn("FORBIDDEN_KEYWORD", rule_ids)
        self.assertEqual(list(self.mirror_dir.rglob("*.md")), [])

        # Clean sensitive data and verify sync passes
        cleaned = res.target_path.read_text(encoding="utf-8").replace("192.168.191.25", "<internal-ip>").replace(
            "SECRET_CLIENT_ACME", "<abstract-client>"
        )
        res.target_path.write_text(cleaned, encoding="utf-8")
        s_ok = run_sync(self.config, self.sink, project_filter="italy")
        self.assertEqual(s_ok.blocked_count, 0)
        self.assertEqual(s_ok.items[0].action, "CREATED")

    def test_ac4_project_mistake_books_cross_project_highlight_and_thin_index(self) -> None:
        italy_mistakes = self.vault_dir / "projects" / "italy" / "mistakes.md"
        france_mistakes = self.vault_dir / "projects" / "france" / "mistakes.md"
        italy_mistakes.parent.mkdir(parents=True, exist_ok=True)
        france_mistakes.parent.mkdir(parents=True, exist_ok=True)

        italy_mistakes.write_text(
            "---\ndoc_id: \"italy-mistakes\"\nproject: \"italy\"\nstage: \"active\"\nsanitized: true\n---\n\n"
            "## [M-ITALY-001] 排线空门店 503 `🔁 跨项目互通`\n"
            "- **互通域**：`boundary-null-guard` | **严重度**：高 | **复发次数**：2 | **状态**：active\n"
            "- **可以借鉴的地方（红线）**：聚合计算入口必须先校验空集合。\n",
            encoding="utf-8",
        )
        france_mistakes.write_text(
            "---\ndoc_id: \"france-mistakes\"\nproject: \"france\"\nstage: \"active\"\nsanitized: true\n---\n\n"
            "## [M-FRANCE-001] 导出空订单列表报错\n"
            "- **互通域**：`boundary-null-guard` | **严重度**：高 | **复发次数**：1 | **状态**：active\n"
            "- **可以借鉴的地方（红线）**：批量导出前必须拦截空列表并返回空态。\n",
            encoding="utf-8",
        )

        report = build_indexes(self.config)
        self.assertIn("boundary-null-guard", report.cross_project_domains)
        self.assertLessEqual(report.redlines_line_count, self.config.max_redlines_lines)
        self.assertTrue(len(report.promotion_candidates) >= 1)

        map_text = report.cross_map_path.read_text(encoding="utf-8")
        self.assertIn("🔁 `boundary-null-guard`", map_text)
        self.assertIn("france, italy", map_text)
        self.assertIn("🚀 建议晋升 Skill", map_text)

    def test_ac5_decoupled_cli_adapters_respect_dry_run_and_map_core_skills(self) -> None:
        build_indexes(self.config)
        out_dir = self.tmp_root / "cli-export"

        for adapter in (AntigravityAdapter(), CodexAdapter(), WorkBuddyAdapter()):
            preview = adapter.apply(self.config, out_dir / adapter.cli_name, dry_run=True)
            self.assertGreaterEqual(len(preview), 5)
            # Dry-run writes zero files
            self.assertFalse((out_dir / adapter.cli_name).exists())

            applied = adapter.apply(self.config, out_dir / adapter.cli_name, dry_run=False)
            self.assertTrue(all(item.target_path.exists() for item in applied))

        # Verify doctor runs cleanly on isolated setup
        checks = run_doctor(self.config, self.sink)
        self.assertTrue(all(c.status != "FAIL" for c in checks))

    def test_v11_multi_project_multi_user_scaffolding(self) -> None:
        proj_res = init_project(self.config, "spain", display_name="Spain")
        self.assertEqual(len(proj_res.created_files), 4)
        self.assertTrue((self.vault_dir / "projects" / "spain" / "absorption-map.md").exists())
        self.assertTrue((self.vault_dir / "projects" / "spain" / "modules").is_dir())
        self.assertTrue((self.vault_dir / "projects" / "spain" / "mistakes.md").exists())

        comp = collect_project_completeness(self.config)
        self.assertEqual(len(comp), 1)
        self.assertEqual(comp[0]["project"], "spain")
        self.assertEqual(comp[0]["target_level"], "L2")
        self.assertEqual(len(comp[0]["modules"]), 10)
        self.assertGreaterEqual(len(comp[0]["p0_gaps"]), 1)

        other_vault = self.tmp_root / "alice-vault"
        vault_res = init_vault(other_vault, owner_name="Alice")
        self.assertTrue((other_vault / "vault.meta.json").exists())
        self.assertTrue((other_vault / "config" / "watch-sources.json").exists())
        self.assertGreaterEqual(len(vault_res.created_files), 5)

    def test_v11_zero_invasion_inbox_and_watch_draft_pull(self) -> None:
        # 1. Inbox batch intake
        inbox_dir = self.vault_dir / "inbox"
        inbox_dir.mkdir(parents=True, exist_ok=True)
        (inbox_dir / "italy__design-draft.md").write_text("# 架构草稿\n\n细节。\n", encoding="utf-8")
        inbox_rep = intake_inbox(self.config)
        self.assertEqual(len(inbox_rep.processed), 1)
        self.assertEqual(inbox_rep.processed[0].stage, "draft")
        self.assertTrue((inbox_dir / "_processed" / "italy__design-draft.md").exists())

        # 2. Read-only watch-sources pull (zero invasion on external business workspace)
        biz_doc = self.biz_workspace / "auto-note.md"
        biz_doc.write_text("# 业务区工作笔记\n\n第一版内容。\n", encoding="utf-8")
        mtime_before = biz_doc.stat().st_mtime_ns
        (self.vault_dir / "config" / "watch-sources.json").write_text(
            json.dumps(
                {
                    "sources": [
                        {
                            "id": "biz-watch",
                            "enabled": True,
                            "project": "italy",
                            "doc_type": "milestone",
                            "glob": str(self.biz_workspace / "*.md"),
                            "default_tags": ["italy"],
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p1 = pull_registered_drafts(self.config)
        self.assertEqual(len(p1.processed), 1)
        self.assertEqual(biz_doc.stat().st_mtime_ns, mtime_before)
        # Second pull with no change -> skipped
        p2 = pull_registered_drafts(self.config)
        self.assertEqual(len(p2.processed), 0)
        self.assertEqual(len(p2.skipped_unchanged), 1)

    def test_v11_governance_promote_and_prune_and_web_snapshot(self) -> None:
        italy_mistakes = self.vault_dir / "projects" / "italy" / "mistakes.md"
        italy_mistakes.parent.mkdir(parents=True, exist_ok=True)
        italy_mistakes.write_text(
            '---\ndoc_id: "italy-mistakes"\nproject: "italy"\ndoc_type: "mistake-book"\nstage: "active"\n'
            'sanitized: true\nimpact: "沉淀防错"\nfeishu_path: "项目沉淀/Italy"\n---\n\n'
            "## [M-ITALY-001] 边界空集合 `🔁 跨项目互通`\n"
            "- **互通域**：`boundary-null-guard` | **严重度**：高 | **复发次数**：2 | **状态**：active\n"
            "- **错题本身**：空门店抛异常\n"
            "- **犯过哪方面错**：缺前置校验\n"
            "- **最终怎么修好的**：补齐空态校验\n"
            "- **可以借鉴的地方（红线）**：计算入口先验空集合。\n",
            encoding="utf-8",
        )
        self.assertEqual(run_governance_audit(self.config), [])

        # Promote to skill draft
        promo = promote_domain_to_skill(self.config, "boundary-null-guard")
        self.assertTrue(promo.output_path.exists())
        self.assertIn("guard-boundary-null-guard", promo.output_path.read_text(encoding="utf-8"))

        # Prune (deprecate) mistake -> removed from active redlines
        set_mistake_status(self.config, "italy", "M-ITALY-001", "deprecated")
        rep = build_indexes(self.config)
        self.assertEqual(rep.active_entries, 0)

        # Web dashboard snapshot works cleanly
        snap = build_state_snapshot(self.config)
        self.assertEqual(snap["mode"], "passive-intake")
        self.assertIn("kpis", snap)

    def test_v13_unified_search_kanban_and_custom_skill_factory(self) -> None:
        init_project(self.config, "alpha", display_name="Alpha")
        # Search hits local project docs and core skills
        sres = search_hub(self.config, "Alpha 契约", include_feishu_live=False)
        self.assertGreaterEqual(len(sres["hits"]), 1)

        # Kanban surfaces local cards and allows moving columns
        cards = list_kanban_cards(self.config)
        self.assertGreaterEqual(len(cards), 1)
        moved = move_kanban_card(self.config, cards[0]["id"], "absorbed", project="alpha")
        self.assertEqual(moved["column"], "absorbed")

        # Custom Skill Factory creates a clean SKILL.md inside isolated temp framework dir
        custom_cfg = load_config(
            framework_root=FRAMEWORK_ROOT,
            config_override={"vault_path": str(self.vault_dir), "sink": "local-mirror"},
        )
        # Write into temp dir by mocking core_skills_dir via direct test of create_custom_skill
        tmp_skill_root = self.tmp_root / "custom-fw"
        (tmp_skill_root / "config").mkdir(parents=True)
        (tmp_skill_root / "config" / "hub.config.json").write_text(
            (FRAMEWORK_ROOT / "config" / "hub.config.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        iso_cfg = load_config(
            framework_root=tmp_skill_root,
            config_override={"vault_path": str(self.vault_dir), "sink": "local-mirror"},
        )
        cs = create_custom_skill(
            iso_cfg,
            name="alpha-mentor",
            description="Alpha 专属检索与自动建框架技能",
            project="alpha",
            target_level="L2",
            include_feishu_search=True,
            auto_frame=True,
        )
        self.assertTrue(cs.skill_path.exists())
        text = cs.skill_path.read_text(encoding="utf-8")
        self.assertIn("name: alpha-mentor", text)
        self.assertIn("--include-feishu", text)
        self.assertIn("自动化梳理当前步骤框架", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
