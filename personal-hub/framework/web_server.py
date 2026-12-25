from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

FRAMEWORK_ROOT = Path(__file__).resolve().parent
if str(FRAMEWORK_ROOT) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_ROOT))

from adapters.cli.base import discover_core_skills
from cli import resolve_sink
from engine.completeness import collect_project_completeness
from engine.config import HubConfig, load_config
from engine.doctor import run_doctor
from engine.frontmatter import parse_markdown
from engine.gap_tasks import (
    AmbiguousTaskIdError,
    GapTasksStoreError,
    create_or_get_gap_task,
    get_gap_task,
    list_gap_tasks,
    list_gap_tasks_safe,
)
from engine.governance import promote_domain_to_skill, run_governance_audit, set_mistake_status
from engine.indexer import build_indexes, parse_mistake_book
from engine.intake import intake_inbox, intake_markdown, pull_registered_drafts
from engine.kanban import list_kanban_cards, move_kanban_card, pull_feishu_to_kanban
from engine.manifest import SyncManifest
from engine.scaffold import init_project
from engine.search import search_hub
from engine.skill_factory import create_custom_skill, export_custom_skill_to_clis
from engine.syncer import discover_project_docs, run_sync


LOCAL_QWEN_BASE = "http://127.0.0.1:8081"


SOFTWARE_MODULES_CATALOG: list[dict[str, Any]] = [
    {
        "no": "01",
        "name": "UI 设计系统与界面限定",
        "en": "Design System & UI Guardrail",
        "levels": {"L1": "建议", "L2": "必选", "L3": "必选"},
        "status": "已落地",
        "tone": "good",
        "implemented": "浅色青墨系 Design Token + 228px 工作记外壳 + 4 格统计条/Bento/抽屉预览范式；已沉淀 ui-design-guardrail 硬约束 Skill。",
        "learn": "W3C Design Tokens 语义分层；关键业务页的视觉回归快照（Playwright Screenshot Diff）。",
    },
    {
        "no": "02",
        "name": "领域建模与核心数据契约",
        "en": "Domain Model & Contracts",
        "levels": {"L1": "必选", "L2": "必选", "L3": "必选"},
        "status": "已落地",
        "tone": "good",
        "implemented": "Frontmatter 契约 + sync-manifest 映射 + data-contract-first 技能（先锁定空集合/缺省/状态机）。",
        "learn": "DDD 限界上下文划分、JSON Schema / Pydantic 自动校验、向后兼容 Schema 演进。",
    },
    {
        "no": "03",
        "name": "模型 / 核心计算引擎层",
        "en": "Local LLM & Core Compute",
        "levels": {"L1": "必选", "L2": "必选", "L3": "必选"},
        "status": "已对接",
        "tone": "good",
        "implemented": "本机部署 llama.cpp (Vulkan) + Qwen3.5-4B (127.0.0.1:8081)；网页实时健康探针与离线降级。",
        "learn": "本地轻量模型（隐私脱敏/摘要）与云端强模型分层路由；Structured Outputs 约束解码。",
    },
    {
        "no": "04",
        "name": "外部接入与零侵入同步层",
        "en": "Passive Intake & Pluggable Sinks",
        "levels": {"L1": "必选", "L2": "必选", "L3": "必选"},
        "status": "已落地",
        "tone": "good",
        "implemented": "只读 intake / inbox / pull-drafts 零侵入业务区；BaseSink 抽象 + 飞书按目录树幂等原地更新。",
        "learn": "六边形架构（Ports & Adapters）、幂等键、Outbox 发件箱模式（参考原工作台 outbox.sqlite3）。",
    },
    {
        "no": "05",
        "name": "安全合规与脱敏门禁层",
        "en": "Security & Sanitization Gate",
        "levels": {"L1": "必选", "L2": "必选", "L3": "必选"},
        "status": "已落地",
        "tone": "good",
        "implemented": "framework/ 与 vault/ 物理隔离；同步前强拦截内网 IP/密钥/私有黑名单并报行号；凭据走 .env。",
        "learn": "Secret Scanning（Gitleaks / pre-commit）、最小权限 RBAC、审计日志。",
    },
    {
        "no": "06",
        "name": "知识、错题与记忆沉淀层",
        "en": "Knowledge, Mistakes & Memory",
        "levels": {"L1": "建议", "L2": "必选", "L3": "必选"},
        "status": "已落地",
        "tone": "good",
        "implemented": "两层吸收模板（1 页 absorption-map + 按需深挖）+ 一项目一本错题本 + ≤80 行薄红线索引。",
        "learn": "混合检索（BM25 + 向量 + Rerank）与渐进式披露；参考 basic-memory 本地 Markdown 图谱。",
    },
    {
        "no": "07",
        "name": "工程流程与可拔插技能层",
        "en": "Workflow & Pluggable Skills",
        "levels": {"L1": "暂缓", "L2": "必选", "L3": "必选"},
        "status": "已落地",
        "tone": "good",
        "implemented": "四大 Skill 家族（上手诊断/筑基建模/排错防错/复盘表达），遵循 SKILL.md 开放标准与双门槛筛选。",
        "learn": "Skill Eval（同输入同标准前后回归对照）与复利工程（Compound Engineering）。",
    },
    {
        "no": "08",
        "name": "数据治理与生命周期层",
        "en": "Data Governance & Lifecycle",
        "levels": {"L1": "暂缓", "L2": "必选", "L3": "必选"},
        "status": "已落地",
        "tone": "good",
        "implemented": "govern 校验 doc_id 唯一性与错题 4 要素；promote 红线晋升 Skill；archive-mistake 剪枝防污染。",
        "learn": "数据血缘追踪（经验来源任务与引用任务）与定期知识剪枝策略。",
    },
    {
        "no": "09",
        "name": "自动化测试与边界守卫体系",
        "en": "Testing & Boundary Guardrails",
        "levels": {"L1": "必选", "L2": "必选", "L3": "必选"},
        "status": "已落地",
        "tone": "good",
        "implemented": "test_hub_e2e.py 端到端验收 + bug-to-mistake 强约束先红后绿与空集合/缺省维度单测。",
        "learn": "测试金字塔比例、属性测试（Hypothesis 自动造极端边界）、外部 API Fake/Mock 隔离。",
    },
    {
        "no": "10",
        "name": "可观测性、体检与容灾备份",
        "en": "Observability, Doctor & Backup",
        "levels": {"L1": "建议", "L2": "必选", "L3": "必选"},
        "status": "演进中",
        "tone": "warn",
        "implemented": "Git 版本回退 + hub doctor 9 项运行态体检；原工作台已具备 SQLite 独立备份恢复与日志。",
        "learn": "结构化 JSON 日志 + Trace ID、Liveness/Readiness 健康探针、一键可复现启停脚本。",
    },
]


def probe_local_qwen(base_url: str = LOCAL_QWEN_BASE) -> dict[str, Any]:
    for endpoint in ("/health", "/v1/models"):
        try:
            req = urllib.request.Request(f"{base_url}{endpoint}", method="GET")
            with urllib.request.urlopen(req, timeout=1.0) as resp:
                if resp.status == 200:
                    model_name = "Qwen3.5-4B (8081)"
                    try:
                        body = json.loads(resp.read().decode("utf-8"))
                        if isinstance(body, dict) and body.get("data"):
                            model_name = str(body["data"][0].get("id") or model_name)
                    except Exception:
                        pass
                    return {"online": True, "url": base_url, "model": model_name}
        except Exception:
            continue
    return {"online": False, "url": base_url, "model": "Qwen3.5-4B (未启动 · 8081)"}


def call_local_qwen(prompt: str, system_prompt: str = "", base_url: str = LOCAL_QWEN_BASE) -> str:
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    payload = json.dumps(
        {"model": "qwen3.5-4b", "messages": messages, "temperature": 0.3, "max_tokens": 900},
        ensure_ascii=False,
    ).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url}/v1/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return str(data["choices"][0]["message"]["content"]).strip()
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"本机 Qwen（{base_url}）当前未启动。可双击原工作台 heyuan-agent\\personal_workbench\\start-workbench.cmd 启动模型后再试。"
        ) from exc


def build_state_snapshot(config: HubConfig) -> dict[str, Any]:
    sink = resolve_sink(config)
    idx_report = build_indexes(config)
    completeness_list = collect_project_completeness(config)
    doctor_checks = [
        {"name": c.name, "status": c.status, "detail": c.detail}
        for c in run_doctor(config, sink)
    ]
    gov_issues = [
        {"severity": g.severity, "code": g.code, "file": g.file_path.name, "message": g.message}
        for g in run_governance_audit(config)
    ]
    manifest = SyncManifest.load(config.manifest_path)

    projects: dict[str, dict[str, Any]] = {}
    for doc_path in discover_project_docs(config):
        parsed = parse_markdown(doc_path.read_text(encoding="utf-8"))
        proj = str(parsed.meta.get("project") or doc_path.parent.name)
        doc_id = str(parsed.meta.get("doc_id") or doc_path.stem)
        synced = manifest.get(doc_id) or {}
        projects.setdefault(proj, {"name": proj, "docs": [], "mistakes": []})
        projects[proj]["docs"].append(
            {
                "doc_id": doc_id,
                "title": str(parsed.meta.get("title") or doc_path.stem),
                "doc_type": str(parsed.meta.get("doc_type") or "milestone"),
                "stage": str(parsed.meta.get("stage") or "draft"),
                "sanitized": bool(parsed.meta.get("sanitized", False)),
                "impact": str(parsed.meta.get("impact") or ""),
                "feishu_path": str(parsed.meta.get("feishu_path") or ""),
                "remote_url": str(synced.get("remote_url") or ""),
                "last_synced_at": str(synced.get("last_synced_at") or ""),
                "file": str(doc_path.relative_to(config.vault_root)).replace("\\", "/"),
                "body": parsed.body.strip(),
            }
        )

    all_mistakes: list[dict[str, Any]] = []
    if config.projects_dir.exists():
        for mf in sorted(config.projects_dir.glob("*/mistakes.md")):
            proj = mf.parent.name
            projects.setdefault(proj, {"name": proj, "docs": [], "mistakes": []})
            for entry in parse_mistake_book(mf, proj):
                item = {
                    "id": entry.entry_id,
                    "title": entry.title,
                    "project": entry.project,
                    "domain": entry.domain,
                    "severity": entry.severity,
                    "recurrence": entry.recurrence,
                    "status": entry.status,
                    "cross_project": entry.domain in idx_report.cross_project_domains,
                    "redline": entry.redline,
                }
                projects[proj]["mistakes"].append(item)
                all_mistakes.append(item)

    family_map = {
        "onboarding": "上手诊断",
        "architecture": "筑基建模",
        "workflow": "排错与收敛",
        "personal": "复盘表达",
        "custom": "自定义专属",
        "guardrails": "晋升防错",
    }
    skills: list[dict[str, Any]] = []
    for skill_md in discover_core_skills(config):
        parsed = parse_markdown(skill_md.read_text(encoding="utf-8"))
        cat = str(parsed.meta.get("category") or skill_md.parent.parent.name)
        skills.append(
            {
                "name": str(parsed.meta.get("name") or skill_md.parent.name),
                "category": cat,
                "family": family_map.get(cat, cat),
                "description": str(parsed.meta.get("description") or ""),
                "version": str(parsed.meta.get("version") or "1.0.0"),
                "source": "core",
                "content": parsed.body.strip(),
            }
        )
    skill_drafts_dir = config.vault_root / "skill-drafts"
    if skill_drafts_dir.exists():
        for draft_md in sorted(skill_drafts_dir.rglob("*.md")):
            parsed = parse_markdown(draft_md.read_text(encoding="utf-8"))
            skills.append(
                {
                    "name": str(parsed.meta.get("name") or draft_md.parent.name),
                    "category": "promoted-draft",
                    "family": "晋升草稿",
                    "description": str(parsed.meta.get("description") or "自动晋升草稿"),
                    "version": str(parsed.meta.get("version") or "0.1.0-draft"),
                    "source": "vault-draft",
                    "content": parsed.body.strip(),
                }
            )

    inbox_dir = config.vault_root / "inbox"
    inbox_files = (
        [p.name for p in sorted(inbox_dir.glob("*.md")) if p.name.lower() != "readme.md"]
        if inbox_dir.exists()
        else []
    )
    watch_path = config.vault_root / "config" / "watch-sources.json"
    watch_sources = (
        json.loads(watch_path.read_text(encoding="utf-8")).get("sources", [])
        if watch_path.exists()
        else []
    )

    feishu_home_token = config.env.get("FEISHU_WIKI_PARENT_NODE_TOKEN", "").strip()
    feishu_home_url = f"https://feishu.cn/wiki/{feishu_home_token}" if feishu_home_token else ""
    synced_docs = [{"doc_id": k, **v} for k, v in sorted(manifest.data.get("docs", {}).items())]

    avg_score = (
        round(sum(c["score_percent"] for c in completeness_list) / len(completeness_list))
        if completeness_list
        else 0
    )
    total_p0_gaps = sum(len(c["p0_gaps"]) for c in completeness_list)

    kanban_cards = list_kanban_cards(config)
    to_absorb_count = sum(1 for c in kanban_cards if c.get("column") == "to_absorb")
    gap_tasks, gap_tasks_error = list_gap_tasks_safe(config)
    if gap_tasks_error:
        doctor_checks.append(
            {
                "name": "Gap Tasks Store",
                "status": "FAIL",
                "detail": f"{gap_tasks_error['message']}；{gap_tasks_error['recovery_hint']}",
            }
        )

    return {
        "mode": config.mode,
        "sink": config.sink,
        "vault_root": str(config.vault_root),
        "feishu_home_url": feishu_home_url,
        "feishu_folders": manifest.get_folder_cache(config.sink),
        "qwen": probe_local_qwen(),
        "kpis": {
            "projects": len(projects),
            "avg_completeness": avg_score,
            "total_p0_gaps": total_p0_gaps,
            "active_mistakes": idx_report.active_entries,
            "cross_domains": len(idx_report.cross_project_domains),
            "redlines_lines": idx_report.redlines_line_count,
            "redlines_budget": config.max_redlines_lines,
            "skills": len(skills),
            "synced_docs": len(synced_docs),
            "gov_issues": len(gov_issues),
            "to_absorb": to_absorb_count,
            "gap_tasks": len(gap_tasks),
        },
        "projects": list(projects.values()),
        "completeness": completeness_list,
        "gap_tasks": gap_tasks,
        "gap_tasks_error": gap_tasks_error,
        "kanban": kanban_cards,
        "mistakes": all_mistakes,
        "cross_domains": idx_report.cross_project_domains,
        "promotion_candidates": idx_report.promotion_candidates,
        "redlines_markdown": idx_report.redlines_path.read_text(encoding="utf-8") if idx_report.redlines_path.exists() else "",
        "router_markdown": config.core_router_path.read_text(encoding="utf-8") if config.core_router_path.exists() else "",
        "skills": skills,
        "modules": SOFTWARE_MODULES_CATALOG,
        "synced_docs": synced_docs,
        "doctor": doctor_checks,
        "governance": gov_issues,
        "inbox_files": inbox_files,
        "watch_sources": watch_sources,
    }


DASHBOARD_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <title>工作记 · 个人知识中台</title>
  <style>
    /* 严格遵循工作记浅色青墨系 Token + Linear/Notion 抗杂乱展示块范式 */
    :root {
      --bg: #f6f8fa;
      --surface: #ffffff;
      --surface-subtle: #f9fbfc;
      --line: #e4eaee;
      --line-strong: #cdd9df;
      --text: #172531;
      --muted: #566978;
      --soft: #788a96;
      --nav: #122734;
      --nav-hover: #1a3546;
      --nav-active: #204158;
      --nav-text: #b4c7d3;
      --accent: #0b655c;
      --accent-hover: #084b44;
      --accent-pale: #e8f5f1;
      --mint: #a5ebdc;
      --mint-ink: #133c37;
      --amber: #8a5315;
      --amber-pale: #fff4da;
      --danger: #a43d3b;
      --danger-pale: #fdefed;
      --radius: 12px;
      font: 14px/1.55 system-ui, -apple-system, "Microsoft YaHei UI", "PingFang SC", sans-serif;
      color: var(--text);
      background: var(--bg);
    }
    * { box-sizing: border-box; }
    body { margin: 0; min-width: 320px; }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    button, input, select, textarea { color: inherit; font: inherit; }
    button { cursor: pointer; }
    [hidden] { display: none !important; }
    h1, h2, h3, p { margin: 0; }
    .icon { width: 17px; height: 17px; flex: none; display: block; }

    /* Shell */
    .app-shell { min-height: 100dvh; display: grid; grid-template-columns: 228px minmax(0, 1fr); }
    .sidebar {
      position: sticky; top: 0; height: 100dvh; display: flex; flex-direction: column;
      background: var(--nav); color: #fff; padding: 22px 14px 14px; overflow: auto;
    }
    .brand { display: flex; align-items: center; gap: 10px; padding: 0 8px; margin-bottom: 18px; }
    .brand-icon { width: 36px; height: 36px; border-radius: 10px; background: var(--mint); color: var(--mint-ink); display: grid; place-items: center; flex: none; }
    .brand strong { display: block; font-size: 16px; line-height: 1.25; }
    .brand span { display: block; font-size: 11px; color: var(--nav-text); }
    .sidebar-new {
      width: 100%; height: 36px; border: 0; border-radius: 8px; font-weight: 650; font-size: 13px;
      background: var(--mint); color: var(--mint-ink); margin-bottom: 18px;
    }
    .sidebar-new:hover { background: #c2f5ea; }
    .sidebar-nav { display: grid; gap: 3px; }
    .nav-btn {
      display: flex; align-items: center; gap: 9px; width: 100%; height: 37px; padding: 0 10px;
      border: 0; border-radius: 8px; background: none; color: var(--nav-text); text-align: left; font-size: 13.5px;
    }
    .nav-btn:hover { background: var(--nav-hover); color: #fff; }
    .nav-btn[aria-current="page"] { background: var(--nav-active); color: #fff; font-weight: 600; }
    .nav-btn[aria-current="page"] .icon { color: var(--mint); }
    .nav-count { margin-left: auto; font-size: 11px; padding: 1px 6px; border-radius: 9px; background: #2c4a5d; color: #dbe7ee; }

    .sidebar-section { border-top: 1px solid #243e4e; margin-top: 16px; padding-top: 14px; }
    .sidebar-label { font-size: 11px; letter-spacing: .06em; color: var(--nav-text); padding: 0 8px; margin-bottom: 8px; font-weight: 600; }
    .side-search {
      width: 100%; padding: 6px 10px; border-radius: 7px; border: 1px solid #304b5b;
      background: #193140; color: #fff; font-size: 12.5px; margin-bottom: 6px;
    }
    .side-search::placeholder { color: #8da7b7; }
    .proj-btn {
      display: flex; align-items: center; justify-content: space-between; width: 100%; padding: 6px 9px;
      border: 0; border-radius: 7px; background: none; color: #dfeaf0; text-align: left; font-size: 13px;
    }
    .proj-btn:hover { background: var(--nav-hover); }
    .proj-btn small { color: var(--nav-text); font-size: 11px; }
    .sidebar-foot { margin-top: auto; padding: 14px 8px 0; font-size: 11px; color: var(--nav-text); display: flex; align-items: center; gap: 6px; }

    /* Topbar: Calm, uncluttered */
    .page { min-width: 0; }
    .topbar {
      position: sticky; top: 0; z-index: 5; height: 58px; padding: 0 26px;
      background: rgba(255,255,255,0.92); backdrop-filter: blur(8px);
      border-bottom: 1px solid var(--line); display: flex; align-items: center; justify-content: space-between; gap: 12px;
    }
    .crumb { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--muted); }
    .crumb strong { color: var(--text); font-weight: 650; }
    .top-right { display: flex; align-items: center; gap: 8px; }
    .cmd-pill {
      display: inline-flex; align-items: center; gap: 8px; height: 32px; padding: 0 10px;
      border: 1px solid var(--line-strong); border-radius: 7px; background: var(--surface-subtle);
      color: var(--muted); font-size: 12px;
    }
    .cmd-pill:hover { border-color: var(--accent); color: var(--text); }
    .kbd { font-size: 11px; padding: 1px 5px; border-radius: 4px; background: #fff; border: 1px solid var(--line-strong); color: var(--soft); }
    .status-chip {
      display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 10px;
      border-radius: 7px; border: 1px solid var(--line); background: var(--surface); font-size: 12px; color: var(--muted);
    }
    .dot { width: 7px; height: 7px; border-radius: 50%; background: #d6934e; flex: none; }
    .dot.online { background: #1d9a86; }

    /* Buttons & Badges */
    .btn {
      display: inline-flex; align-items: center; justify-content: center; gap: 6px;
      height: 32px; padding: 0 12px; border-radius: 7px; font-size: 12.5px; font-weight: 600;
      border: 1px solid var(--line-strong); background: var(--surface); color: var(--text); white-space: nowrap;
    }
    .btn:hover { background: #f2f6f7; text-decoration: none; }
    .btn.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
    .btn.primary:hover { background: var(--accent-hover); }
    .btn.ghost { border-color: transparent; background: transparent; color: var(--muted); }
    .btn.ghost:hover { background: #edf2f4; color: var(--text); }
    .btn.xs { height: 26px; padding: 0 8px; font-size: 11.5px; }
    .badge {
      display: inline-flex; align-items: center; gap: 4px; padding: 2px 7px; border-radius: 5px;
      font-size: 11px; font-weight: 650; background: #edf2f5; color: var(--muted); white-space: nowrap;
    }
    .badge.good { background: var(--accent-pale); color: var(--accent); }
    .badge.warn { background: var(--amber-pale); color: var(--amber); }
    .badge.err { background: var(--danger-pale); color: var(--danger); }

    /* Content container */
    .content { max-width: 1380px; margin: 0 auto; padding: 22px 26px 44px; }
    .view { display: none; }
    .view.active { display: block; }
    .muted { color: var(--muted); }
    .small { font-size: 12px; }

    /* Band 1: Compact Hero (<=140px, calm visual weight) */
    .hero {
      background: #143742; color: #f4fffd; border-radius: var(--radius);
      padding: 20px 26px; display: flex; align-items: center; justify-content: space-between;
      gap: 18px; position: relative; overflow: hidden;
    }
    .hero::after {
      content: ""; position: absolute; right: -30px; top: -40px; width: 200px; height: 200px;
      border: 1px solid rgba(165,235,220,0.22); border-radius: 36px 96px 36px 96px; transform: rotate(-18deg); pointer-events: none;
    }
    .hero h1 { font-size: 21px; font-weight: 700; letter-spacing: -.02em; }
    .hero p { margin-top: 5px; font-size: 13px; color: #cbe3e1; max-width: 58ch; }
    .hero-actions { display: flex; gap: 8px; flex-wrap: wrap; position: relative; z-index: 1; }
    .hero .btn-mint { background: var(--mint); color: var(--mint-ink); border-color: var(--mint); }
    .hero .btn-mint:hover { background: #c2f5ea; }
    .hero .btn-outline { background: rgba(255,255,255,0.08); color: #eef9f8; border-color: rgba(165,235,220,0.35); }
    .hero .btn-outline:hover { background: rgba(255,255,255,0.16); }

    /* Band 2: Unified 4-Column Stat Strip (NEVER wraps an orphan card!) */
    .stat-strip {
      margin-top: 14px; background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius);
      display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
    }
    .stat-cell { padding: 14px 18px; border-right: 1px solid var(--line); }
    .stat-cell:last-child { border-right: 0; }
    .stat-label { font-size: 11.5px; color: var(--soft); font-weight: 600; letter-spacing: .02em; }
    .stat-val { font-size: 22px; font-weight: 700; color: var(--text); margin-top: 4px; letter-spacing: -.02em; }
    .stat-sub { font-size: 11.5px; color: var(--muted); margin-top: 2px; }

    /* Band 3: Asymmetric 65/35 Bento Grid */
    .bento-main { margin-top: 16px; display: grid; grid-template-columns: minmax(0, 1.75fr) minmax(300px, 1fr); gap: 16px; align-items: start; }
    .stack { display: grid; gap: 14px; }
    .card { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); min-width: 0; }
    .card-head {
      padding: 13px 18px; border-bottom: 1px solid var(--line);
      display: flex; align-items: center; justify-content: space-between; gap: 10px;
    }
    .card-head h2 { font-size: 14px; font-weight: 700; }
    .card-body { padding: 16px 18px; }

    /* Vercel/Linear style project completeness card */
    .proj-card {
      padding: 15px 16px; border: 1px solid var(--line); border-radius: 10px; background: var(--surface-subtle);
      display: grid; gap: 10px; transition: border-color .15s ease;
    }
    .proj-card:hover { border-color: var(--line-strong); background: #fff; }
    .proj-top { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    .progress-track { height: 6px; border-radius: 99px; background: #e6eef1; overflow: hidden; }
    .progress-fill { height: 100%; border-radius: 99px; background: var(--accent); }

    /* Clean list rows with hover actions */
    .list-row {
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      padding: 10px 4px; border-bottom: 1px solid var(--line);
    }
    .list-row:last-child { border-bottom: 0; padding-bottom: 2px; }
    .list-row:first-child { padding-top: 2px; }
    .row-actions { display: flex; align-items: center; gap: 6px; opacity: .78; transition: opacity .15s; }
    .list-row:hover .row-actions { opacity: 1; }

    /* Master-Detail Split View (Notion/Linear pattern) */
    .split-view { display: grid; grid-template-columns: 320px minmax(0, 1fr); gap: 16px; align-items: start; }
    .master-list { display: grid; gap: 6px; }
    .master-item {
      width: 100%; text-align: left; padding: 11px 13px; border-radius: 9px;
      border: 1px solid var(--line); background: var(--surface); display: grid; gap: 4px;
    }
    .master-item:hover { border-color: var(--line-strong); }
    .master-item.active { border-color: var(--accent); background: var(--accent-pale); }
    .detail-pane {
      background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius);
      padding: 20px 22px; min-height: 420px;
    }
    .doc-pre {
      margin: 12px 0 0; padding: 14px 16px; background: var(--surface-subtle); border: 1px solid var(--line);
      border-radius: 9px; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 13px; line-height: 1.65;
    }

    /* Filter Pills */
    .pill-bar { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 14px; }
    .filter-pill {
      height: 30px; padding: 0 12px; border-radius: 99px; border: 1px solid var(--line-strong);
      background: var(--surface); color: var(--muted); font-size: 12.5px; font-weight: 600;
    }
    .filter-pill.active { background: var(--accent); border-color: var(--accent); color: #fff; }

    /* 2-col module grid */
    .grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 13px; }
    .mod-card {
      background: var(--surface); border: 1px solid var(--line); border-radius: 11px; padding: 15px 16px;
      display: grid; gap: 8px;
    }
    .mod-card.p0 { border-left: 3px solid var(--amber); }
    .mod-card.located { outline: 2px solid var(--accent); outline-offset: 2px; background: var(--accent-pale); }
    .gap-err { font-size: 12px; color: var(--danger); background: var(--danger-pale); border-radius: 6px; padding: 6px 9px; display: flex; align-items: center; justify-content: space-between; gap: 8px; }

    /* Qwen composer */
    .composer { border: 1px solid var(--line-strong); border-radius: 9px; padding: 9px 10px; background: #fff; }
    .composer:focus-within { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-pale); }
    .composer textarea { width: 100%; border: 0; outline: 0; resize: vertical; min-height: 70px; font-size: 13px; background: transparent; }
    .form-field { display: grid; gap: 4px; font-size: 12.5px; font-weight: 600; }
    .form-field :is(input, select) {
      height: 34px; padding: 0 10px; border-radius: 7px; border: 1px solid var(--line-strong); background: #fff; font-weight: 400;
    }

    /* Slide-over Drawer */
    .drawer-backdrop {
      position: fixed; inset: 0; background: rgba(18,39,52,0.36); z-index: 40; display: none; justify-content: flex-end;
    }
    .drawer-backdrop.open { display: flex; }
    .drawer {
      width: min(680px, 94vw); height: 100dvh; background: #fff; box-shadow: -12px 0 40px rgba(18,39,52,0.18);
      display: flex; flex-direction: column;
    }
    .drawer-head { padding: 16px 20px; border-bottom: 1px solid var(--line); display: flex; justify-content: space-between; align-items: center; gap: 10px; }
    .drawer-body { padding: 18px 20px; overflow: auto; flex: 1; }

    /* Command Palette (Ctrl + K) */
    .cmd-backdrop {
      position: fixed; inset: 0; background: rgba(18,39,52,0.4); z-index: 50; display: none; align-items: flex-start; justify-content: center; padding-top: 12vh;
    }
    .cmd-backdrop.open { display: flex; }
    .cmd-box {
      width: min(540px, 92vw); background: #fff; border-radius: 12px; border: 1px solid var(--line-strong);
      box-shadow: 0 24px 64px rgba(18,39,52,0.24); overflow: hidden;
    }
    .cmd-input { width: 100%; border: 0; border-bottom: 1px solid var(--line); padding: 14px 16px; font-size: 14px; outline: 0; }
    .cmd-list { max-height: 320px; overflow: auto; padding: 6px; display: grid; gap: 2px; }
    .cmd-item {
      width: 100%; border: 0; background: none; text-align: left; padding: 9px 12px; border-radius: 7px;
      display: flex; justify-content: space-between; align-items: center; font-size: 13px;
    }
    .cmd-item:hover { background: var(--accent-pale); color: var(--accent); }

    .toast-box { position: fixed; right: 18px; bottom: 18px; z-index: 60; display: grid; gap: 8px; }
    .toast { background: var(--nav); color: #fff; padding: 10px 14px; border-radius: 8px; font-size: 13px; box-shadow: 0 8px 24px rgba(18,39,52,0.2); }
    .toast.err { background: var(--danger); }

    /* 3-col Absorption Kanban */
    .kanban-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; align-items: start; }
    .kanban-col { background: var(--surface-subtle); border: 1px solid var(--line); border-radius: var(--radius); padding: 12px; display: grid; gap: 10px; min-height: 360px; align-content: start; }
    .kanban-col-head { display: flex; justify-content: space-between; align-items: center; padding: 2px 4px 8px; border-bottom: 1px solid var(--line); font-weight: 700; font-size: 13.5px; }
    .k-card { background: #fff; border: 1px solid var(--line); border-radius: 9px; padding: 11px 12px; display: grid; gap: 7px; }
    .k-card:hover { border-color: var(--line-strong); }

    @media (max-width: 1080px) {
      .bento-main, .split-view, .grid-2, .kanban-grid { grid-template-columns: 1fr; }
      .stat-strip { grid-template-columns: repeat(2, 1fr); }
      .stat-cell { border-bottom: 1px solid var(--line); }
    }
    @media (max-width: 720px) {
      .app-shell { grid-template-columns: 1fr; }
      .sidebar { position: static; height: auto; }
      .topbar { padding: 0 14px; }
      .content { padding: 16px 14px 32px; }
    }
  </style>
</head>
<body>
<div class="app-shell">
  <!-- 左侧固定导航栏（工作记原版青墨色） -->
  <aside class="sidebar">
    <div class="brand">
      <div class="brand-icon">
        <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M5 5.5 12 2l7 3.5v13L12 22l-7-3.5v-13Z"/><path d="m5 5.5 7 4 7-4m-7 4v12m-7-9.5 7 4 7-4"/>
        </svg>
      </div>
      <div>
        <strong>工作记</strong>
        <span>个人知识与能力中台</span>
      </div>
    </div>

    <button type="button" class="sidebar-new" onclick="switchView('archive')">+ 新建项目 / 投递文档</button>

    <nav class="sidebar-nav" id="mainNav">
      <button type="button" class="nav-btn" data-view="home" aria-current="page" onclick="switchView('home')">
        <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><path d="m3 10 9-7 9 7v10h-6v-6H9v6H3V10Z"/></svg>
        <span>工作台</span>
      </button>
      <button type="button" class="nav-btn" data-view="kanban" onclick="switchView('kanban')">
        <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><rect x="3" y="4" width="5" height="16" rx="1"/><rect x="10" y="4" width="5" height="11" rx="1"/><rect x="17" y="4" width="4" height="14" rx="1"/></svg>
        <span>吸收看板</span>
        <span class="nav-count" id="navKanban">0</span>
      </button>
      <button type="button" class="nav-btn" data-view="modules" onclick="switchView('modules')">
        <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5m-18 4 9 5 9-5"/></svg>
        <span>工程完备度诊断</span>
        <span class="nav-count">10</span>
      </button>
      <button type="button" class="nav-btn" data-view="knowledge" onclick="switchView('knowledge')">
        <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><path d="M4 19V5a2 2 0 0 1 2-2h14v17H6a2 2 0 0 1 0-4h14M8 7h8m-8 4h6"/></svg>
        <span>错题本与红线</span>
        <span class="nav-count" id="navMistakes">0</span>
      </button>
      <button type="button" class="nav-btn" data-view="skills" onclick="switchView('skills')">
        <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><path d="M9 3a2 2 0 0 0-2 2v2H4v4h2a2 2 0 0 1 0 4H4v5h5v-2a2 2 0 0 1 4 0v2h6v-5h-2a2 2 0 0 1 0-4h2V7h-4V5a2 2 0 0 0-2-2H9Z"/></svg>
        <span>四大技能库</span>
        <span class="nav-count" id="navSkills">0</span>
      </button>
      <button type="button" class="nav-btn" data-view="archive" onclick="switchView('archive')">
        <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v12h14V8m-9 4h4"/></svg>
        <span>项目与飞书台账</span>
        <span class="nav-count" id="navSynced">0</span>
      </button>
      <button type="button" class="nav-btn" data-view="settings" onclick="switchView('settings')">
        <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><circle cx="12" cy="12" r="3"/><path d="m9 3-1 3-3 1 1 3-2 2 2 2-1 3 3 1 1 3h6l1-3 3-1-1-3 2-2-2-2 1-3-3-1-1-3H9Z"/></svg>
        <span>治理与体检</span>
      </button>
    </nav>

    <div class="sidebar-section">
      <div class="sidebar-label">项目吸收档案</div>
      <input class="side-search" id="projFilter" placeholder="筛选项目..." oninput="renderSidebarProjects()" />
      <div id="sidebarProjects"></div>
    </div>

    <div class="sidebar-foot">
      <svg class="icon" style="width:14px;height:14px;" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="m12 3 8 3v5a10 10 0 0 1-8 10 10 10 0 0 1-8-10V6l8-3Z"/><path d="m9 12 2 2 4-4"/></svg>
      <span>passive-intake · 零侵入业务区</span>
    </div>
  </aside>

  <!-- 右侧主区 -->
  <div class="page">
    <header class="topbar">
      <div class="crumb">
        <span>工作记</span>
        <span>›</span>
        <strong id="crumbTitle">工作台</strong>
      </div>
      <div class="top-right">
        <button type="button" class="cmd-pill" onclick="openCmd()">
          <span>快捷搜索 / 命令</span>
          <span class="kbd">Ctrl K</span>
        </button>
        <div class="status-chip" id="qwenTopChip">
          <span class="dot" id="qwenDot"></span>
          <span id="qwenTopText">本机 Qwen (8081)</span>
        </div>
        <a class="btn" id="feishuTopLink" href="#" target="_blank" rel="noopener">飞书知识库 ↗</a>
        <button type="button" class="btn primary" onclick="runAction('/api/sync', {}, '脱敏门禁通过，已幂等同步飞书')">同步飞书</button>
      </div>
    </header>

    <main class="content">
      <!-- 1. 工作台：严格 3 个视觉呼吸带（紧凑 Hero + 4 格统计条 + 65/35 Bento） -->
      <section class="view active" id="view-home">
        <div class="hero">
          <div>
            <h1>吸收每个业务项目，沉淀为自己的工程范式</h1>
            <p>用两层吸收模板抽干业务流、模块化、数据契约与错题；用 L1/L2/L3 三档标尺快速摸底新项目并同步个人飞书。</p>
          </div>
          <div class="hero-actions">
            <button type="button" class="btn btn-mint" onclick="switchView('modules')">打开完备度诊断盘</button>
            <a class="btn btn-outline" href="http://127.0.0.1:8012" target="_blank" rel="noopener">原工作记 (8012) ↗</a>
          </div>
        </div>

        <!-- 一体化 4 格统计条：零折行落单 -->
        <div class="stat-strip" id="statStrip"></div>
        <div id="homeGapStoreAlert" style="margin-top:12px;" hidden></div>

        <!-- 65% / 35% 不对称 Bento 主区 -->
        <div class="bento-main">
          <div class="stack">
            <div class="card">
              <div class="card-head">
                <h2>项目吸收与工程完备度概览</h2>
                <button type="button" class="btn xs" onclick="switchView('archive')">+ 新建项目</button>
              </div>
              <div class="card-body stack" id="homeCompletenessCards"></div>
            </div>

            <div class="card">
              <div class="card-head">
                <h2>飞书知识库同步台账</h2>
                <span class="badge good" id="folderBadge">目录树自动管理</span>
              </div>
              <div class="card-body" id="homeSyncedList"></div>
            </div>
          </div>

          <div class="card">
            <div class="card-head">
              <h2>本机 Qwen3.5-4B 助手</h2>
              <span class="badge" id="qwenBadge">8081</span>
            </div>
            <div class="card-body stack">
              <p class="small muted">直接调用本机部署的 <strong>Qwen3.5-4B</strong>，零泄露完成<strong>错题 4 要素整理</strong>、<strong>业务脱敏改写</strong>与<strong>周报价值提炼</strong>。</p>
              <div style="display:flex;flex-wrap:wrap;gap:6px;">
                <button type="button" class="btn xs" onclick="fillQwen('mistake')">整理 4 要素错题</button>
                <button type="button" class="btn xs" onclick="fillQwen('sanitize')">业务文档脱敏</button>
                <button type="button" class="btn xs" onclick="fillQwen('distill')">双门槛提炼 Skill</button>
              </div>
              <div class="composer">
                <textarea id="qwenInput" placeholder="粘贴你在业务区刚解决的问题、复盘口述或待脱敏段落..."></textarea>
                <div style="display:flex;justify-content:space-between;align-items:center;margin-top:6px;">
                  <span class="small muted">本机推理 · 数据不出电脑</span>
                  <button type="button" class="btn xs primary" id="qwenSendBtn" onclick="sendQwen()">发送给 Qwen</button>
                </div>
              </div>
              <div id="qwenReply" class="doc-pre" hidden></div>
            </div>
          </div>
        </div>
      </section>

      <!-- 1.5 吸收看板（飞书上传初治 → 中台看板吸收 → 沉淀入库） -->
      <section class="view" id="view-kanban">
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:12px;margin-bottom:14px;flex-wrap:wrap;">
          <div>
            <h1 style="font-size:21px;">知识吸收看板（飞书初步治理 → 中台深度吸收）</h1>
            <p class="small muted" style="margin-top:4px;">新文档先上传个人飞书做初步治理，点「从飞书拉取新文档」进入待吸收列，再在看板上梳理归类并提炼为 Skill。</p>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button type="button" class="btn primary" onclick="runAction('/api/pull-feishu', {}, '已从飞书拉取新上传文档到待吸收列')">从飞书拉取新文档</button>
            <button type="button" class="btn" onclick="runAction('/api/intake-inbox', {}, '已收纳本地 Inbox')">收纳 Inbox</button>
          </div>
        </div>
        <div class="card" style="margin-bottom:14px;">
          <div class="card-body" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;padding:12px 16px;">
            <input id="hubSearchInput" style="flex:1;min-width:220px;height:34px;padding:0 12px;border:1px solid var(--line-strong);border-radius:7px;" placeholder="联合检索个人中台 + 飞书知识库（输入关键词，如：排线、空门店、UI、契约）..." onkeydown="if(event.key==='Enter') runHubSearch()" />
            <label class="small muted" style="display:inline-flex;align-items:center;gap:5px;"><input type="checkbox" id="hubSearchFeishu" checked /> 同时实时搜飞书</label>
            <button type="button" class="btn primary" onclick="runHubSearch()">联合搜索案例与方案</button>
          </div>
          <div id="hubSearchResults" style="padding:0 16px 12px;" hidden></div>
        </div>
        <div class="kanban-grid" id="kanbanBoard"></div>
      </section>

      <!-- 2. 工程完备度诊断盘（支持按项目切换 + 全局 10 模块标准） -->
      <section class="view" id="view-modules">
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:12px;margin-bottom:14px;flex-wrap:wrap;">
          <div>
            <h1 style="font-size:21px;">软件工程完备度诊断盘（L1 / L2 / L3 三档标尺）</h1>
            <p class="small muted" style="margin-top:4px;">切换项目即可查看该项目的「已有 / 部分 / P0 缺失 / 暂缓」状态；切换到全局标准可查看每块模块的已实现方案与可学习点。</p>
          </div>
          <a class="btn" id="blueprintFeishuBtn" href="#" target="_blank" rel="noopener" hidden>飞书查看完整蓝图 ↗</a>
        </div>
        <div class="pill-bar" id="moduleProjectPills"></div>
        <div id="modulesGapStoreAlert" style="margin-bottom:12px;" hidden></div>
        <div id="moduleScopeSummary" style="margin-bottom:14px;"></div>
        <div class="grid-2" id="modulesGrid"></div>
      </section>

      <!-- 3. 错题本与红线（Master-Detail 清晰双栏） -->
      <section class="view" id="view-knowledge">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;flex-wrap:wrap;gap:10px;">
          <div>
            <h1 style="font-size:21px;">一项目一本错题本 & 跨项目薄红线</h1>
            <p class="small muted" style="margin-top:4px;">左侧按项目浏览错题与互通高亮，右侧查看严格控行 ≤80 行的薄红线索引。</p>
          </div>
          <button type="button" class="btn" onclick="runAction('/api/index', {}, '红线索引已刷新')">刷新红线索引</button>
        </div>
        <div class="split-view">
          <div class="stack" id="mistakesList"></div>
          <div class="detail-pane">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;">
              <h2 style="font-size:15px;">跨项目薄红线索引（AI 启动速读）</h2>
              <span class="badge good" id="redlineBudget"></span>
            </div>
            <div id="promoBanner" style="margin-top:10px;"></div>
            <pre class="doc-pre" id="redlinesPre"></pre>
          </div>
        </div>
      </section>

      <!-- 4. 四大技能库（Master-Detail 左右分栏 + 自定义 Skill 工厂） -->
      <section class="view" id="view-skills">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;flex-wrap:wrap;gap:10px;">
          <div>
            <h1 style="font-size:21px;">技能库 & 自定义命名 Skill 工厂</h1>
            <p class="small muted" style="margin-top:4px;">项目开始前在此自定义命名专属 Skill，挂载后即可在任意工作区让 Agent 自动搜索中台与飞书案例并梳理步骤框架。</p>
          </div>
          <div style="display:flex;gap:8px;">
            <button type="button" class="btn primary" onclick="toggleSkillFactory()">+ 自定义命名新 Skill</button>
            <button type="button" class="btn" onclick="openDrawer('场景路由总表 (router.md)', HUB_STATE.router_markdown)">查看路由总表</button>
          </div>
        </div>
        <div class="card" id="skillFactoryCard" style="margin-bottom:14px;" hidden>
          <div class="card-head">
            <h2>自定义专属协作 Skill（生成后可直接挂载到 Antigravity / Codex）</h2>
            <button type="button" class="btn xs ghost" onclick="toggleSkillFactory()">收起</button>
          </div>
          <div class="card-body stack">
            <div style="display:grid;grid-template-columns:1fr 1fr 120px;gap:10px;">
              <label class="form-field">自定义 Skill 名称（如 my-hub-copilot / italy-mentor）<input id="csName" placeholder="英文/数字/短横线" /></label>
              <label class="form-field">绑定项目范围（留空=搜全中台与飞书）<input id="csProject" placeholder="留空表示跨项目全局搜索" /></label>
              <label class="form-field">默认档位<select id="csLevel"><option value="L1">L1</option><option value="L2" selected>L2</option><option value="L3">L3</option></select></label>
            </div>
            <label class="form-field">技能用途描述<input id="csDesc" placeholder="例如：开工前自动搜索我的飞书和中台历史案例与红线，并自动梳理当前步骤框架" /></label>
            <div style="display:flex;gap:16px;flex-wrap:wrap;align-items:center;">
              <label class="small" style="display:inline-flex;align-items:center;gap:6px;"><input type="checkbox" id="csFeishu" checked /> 启用飞书知识库联合检索</label>
              <label class="small" style="display:inline-flex;align-items:center;gap:6px;"><input type="checkbox" id="csFrame" checked /> 启用自动梳理当前步骤框架</label>
              <button type="button" class="btn primary" style="margin-left:auto;" onclick="submitCustomSkill()">生成自定义 Skill</button>
            </div>
          </div>
        </div>
        <div class="pill-bar" id="skillFamilyPills"></div>
        <div class="split-view">
          <div class="master-list" id="skillMasterList"></div>
          <div class="detail-pane" id="skillDetailPane"></div>
        </div>
      </section>

      <!-- 5. 项目与飞书台账（新建项目 + 被动接收 + 文档台账） -->
      <section class="view" id="view-archive">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;flex-wrap:wrap;gap:10px;">
          <div>
            <h1 style="font-size:21px;">项目吸收档案与被动接收接口</h1>
            <p class="small muted" style="margin-top:4px;">外部业务区只读不改；所有新建项目自动附带两层吸收模板（absorption-map.md + modules/）。</p>
          </div>
          <div style="display:flex;gap:8px;">
            <button type="button" class="btn" onclick="runAction('/api/pull-drafts', {}, '只读草稿拉取完成')">拉取登记草稿</button>
            <button type="button" class="btn" onclick="runAction('/api/intake-inbox', {}, '已收纳 Inbox 草稿')">收纳 Inbox</button>
          </div>
        </div>
        <div class="grid-2" style="margin-bottom:16px;">
          <div class="card">
            <div class="card-head"><h2>一键初始化新项目（含两层吸收模板）</h2></div>
            <div class="card-body stack">
              <label class="form-field">项目标识（如 france / crm）<input id="newProjSlug" placeholder="小写英文或短横线" /></label>
              <label class="form-field">项目展示名称（可选）<input id="newProjDisplay" placeholder="如 France 排线系统" /></label>
              <button type="button" class="btn primary" onclick="createProject()">生成 absorption-map + decisions + mistakes</button>
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h2>被动接收外部业务 Markdown（只读）</h2></div>
            <div class="card-body stack">
              <label class="form-field">外部 .md 绝对路径<input id="intakeSource" placeholder="E:\your-biz-repo\docs\phase1.md" /></label>
              <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;">
                <label class="form-field">项目<input id="intakeProject" value="italy" /></label>
                <label class="form-field">类型<select id="intakeType"><option value="milestone">milestone</option><option value="architecture">architecture</option><option value="decision-adr">decision-adr</option><option value="mistake-book">mistake-book</option></select></label>
                <label class="form-field">阶段<select id="intakeStage"><option value="draft">draft</option><option value="milestone">milestone</option><option value="active">active</option></select></label>
              </div>
              <label class="form-field">一句话价值（impact）<input id="intakeImpact" placeholder="供周报与复盘汇总" /></label>
              <button type="button" class="btn primary" onclick="submitIntake()">只读接收进 Vault</button>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="card-head"><h2>全部项目文档（点击可抽屉预览正文）</h2></div>
          <div class="card-body" id="allDocsList"></div>
        </div>
      </section>

      <!-- 6. 治理与体检 -->
      <section class="view" id="view-settings">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;">
          <div>
            <h1 style="font-size:21px;">数据治理、脱敏门禁与系统体检</h1>
            <p class="small muted" style="margin-top:4px;">实时守护公私隔离、脱敏门禁、doc_id 唯一性与薄红线预算。</p>
          </div>
          <button type="button" class="btn" onclick="refreshState()">重新体检</button>
        </div>
        <div class="grid-2">
          <div class="card">
            <div class="card-head"><h2>hub doctor 检查项</h2></div>
            <div class="card-body" id="doctorList"></div>
          </div>
          <div class="card">
            <div class="card-head"><h2>治理校验与草稿收纳状态</h2></div>
            <div class="card-body stack">
              <div id="govBox"></div>
              <div class="proj-card small muted" id="watchBox"></div>
            </div>
          </div>
        </div>
      </section>
    </main>
  </div>
</div>

<!-- 右侧滑出预览抽屉（Progressive Disclosure） -->
<div class="drawer-backdrop" id="drawerBg" onclick="if(event.target===this) closeDrawer()">
  <div class="drawer">
    <div class="drawer-head">
      <strong id="drawerTitle" style="font-size:15px;">文档预览</strong>
      <button type="button" class="btn xs" onclick="closeDrawer()">关闭</button>
    </div>
    <div class="drawer-body">
      <div id="drawerActions" style="margin-bottom:12px;display:flex;gap:8px;flex-wrap:wrap;" hidden></div>
      <pre class="doc-pre" id="drawerContent" style="margin-top:0;"></pre>
    </div>
  </div>
</div>

<!-- Ctrl+K 快捷命令面板 -->
<div class="cmd-backdrop" id="cmdBg" onclick="if(event.target===this) closeCmd()">
  <div class="cmd-box">
    <input class="cmd-input" id="cmdInput" placeholder="输入命令或页面名称（如：同步飞书、诊断盘、技能库、italy）..." oninput="renderCmdList()" />
    <div class="cmd-list" id="cmdList"></div>
  </div>
</div>

<div class="toast-box" id="toastBox"></div>

<script>
let HUB_STATE = null;
let ACTIVE_MODULE_SCOPE = 'global';
let ACTIVE_SKILL_FAMILY = '全部';
let SELECTED_SKILL_NAME = null;
const GAP_TASK_PENDING = new Set();
const GAP_TASK_ERRORS = {};
let LOCATED_GAP_KEY = null;

const VIEW_TITLES = {
  home: '工作台',
  kanban: '吸收看板',
  modules: '工程完备度诊断',
  knowledge: '错题本与红线',
  skills: '技能库与自定义工厂',
  archive: '项目与飞书台账',
  settings: '治理与体检',
};

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function toast(msg, isErr = false) {
  const box = document.getElementById('toastBox');
  const el = document.createElement('div');
  el.className = isErr ? 'toast err' : 'toast';
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function switchView(id) {
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  const t = document.getElementById('view-' + id);
  if (t) t.classList.add('active');
  document.querySelectorAll('#mainNav .nav-btn').forEach(b => {
    b.setAttribute('aria-current', b.dataset.view === id ? 'page' : 'false');
  });
  document.getElementById('crumbTitle').textContent = VIEW_TITLES[id] || id;
}

function openDrawer(title, content, actionsHtml = '') {
  document.getElementById('drawerTitle').textContent = title;
  document.getElementById('drawerContent').textContent = content || '（空内容）';
  const act = document.getElementById('drawerActions');
  if (actionsHtml) {
    act.innerHTML = actionsHtml;
    act.hidden = false;
  } else {
    act.innerHTML = '';
    act.hidden = true;
  }
  document.getElementById('drawerBg').classList.add('open');
}
function closeDrawer() { document.getElementById('drawerBg').classList.remove('open'); }

function openCmd() {
  document.getElementById('cmdBg').classList.add('open');
  const inp = document.getElementById('cmdInput');
  inp.value = '';
  renderCmdList();
  inp.focus();
}
function closeCmd() { document.getElementById('cmdBg').classList.remove('open'); }
document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openCmd(); }
  if (e.key === 'Escape') { closeCmd(); closeDrawer(); }
});

function renderCmdList() {
  const q = (document.getElementById('cmdInput').value || '').trim().toLowerCase();
  const commands = [
    {label: '打开工作台', hint: '视图', run: () => switchView('home')},
    {label: '打开知识吸收看板（飞书拉取 + 联合搜索）', hint: '视图', run: () => switchView('kanban')},
    {label: '打开工程完备度诊断盘 (L1/L2/L3)', hint: '视图', run: () => switchView('modules')},
    {label: '打开错题本与跨项目红线', hint: '视图', run: () => switchView('knowledge')},
    {label: '打开技能库 / 自定义命名新 Skill', hint: '视图', run: () => switchView('skills')},
    {label: '新建项目 / 被动接收外部 Markdown', hint: '视图', run: () => switchView('archive')},
    {label: '数据治理与系统体检', hint: '视图', run: () => switchView('settings')},
    {label: '从飞书拉取新上传文档到吸收看板', hint: '操作', run: () => runAction('/api/pull-feishu', {}, '已从飞书拉取新文档')},
    {label: '执行同步到个人飞书（含脱敏门禁）', hint: '操作', run: () => runAction('/api/sync', {}, '已同步到飞书')},
    {label: '只读拉取已登记的外部草稿', hint: '操作', run: () => runAction('/api/pull-drafts', {}, '只读草稿拉取完成')},
    {label: '收纳 Vault Inbox 待归档草稿', hint: '操作', run: () => runAction('/api/intake-inbox', {}, 'Inbox 收纳完成')},
    {label: '刷新跨项目薄红线索引', hint: '操作', run: () => runAction('/api/index', {}, '红线索引已刷新')},
  ];
  if (HUB_STATE) {
    HUB_STATE.completeness.forEach(c => {
      commands.push({
        label: `查看项目诊断：${c.project} (${c.target_level} · ${c.score_percent}%)`,
        hint: '项目',
        run: () => { ACTIVE_MODULE_SCOPE = c.project; switchView('modules'); renderModulesView(); }
      });
    });
  }
  const filtered = commands.filter(c => !q || c.label.toLowerCase().includes(q) || c.hint.includes(q));
  const box = document.getElementById('cmdList');
  box.innerHTML = '';
  filtered.forEach(cmd => {
    const btn = document.createElement('button');
    btn.className = 'cmd-item';
    btn.innerHTML = `<span>${esc(cmd.label)}</span><span class="badge">${esc(cmd.hint)}</span>`;
    btn.onclick = () => { closeCmd(); cmd.run(); };
    box.appendChild(btn);
  });
}

async function runAction(url, body, okMsg) {
  try {
    const res = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
    const data = await res.json();
    if (!res.ok || data.error) toast('操作失败：' + (data.error || res.statusText), true);
    else toast(data.message || okMsg);
    await refreshState();
  } catch (e) { toast('请求异常：' + e, true); }
}

async function createProject() {
  const name = document.getElementById('newProjSlug').value.trim();
  const display_name = document.getElementById('newProjDisplay').value.trim();
  if (!name) return toast('请填写项目标识', true);
  await runAction('/api/init-project', {name, display_name: display_name || null}, '新项目吸收档案已创建');
  document.getElementById('newProjSlug').value = '';
  document.getElementById('newProjDisplay').value = '';
}

async function submitIntake() {
  const source = document.getElementById('intakeSource').value.trim();
  const project = document.getElementById('intakeProject').value.trim() || 'general';
  const doc_type = document.getElementById('intakeType').value;
  const stage = document.getElementById('intakeStage').value;
  const impact = document.getElementById('intakeImpact').value.trim();
  if (!source) return toast('请填写外部 .md 绝对路径', true);
  await runAction('/api/intake', {source, project, doc_type, stage, impact}, '已只读接收进 Vault');
}

function fillQwen(kind) {
  const el = document.getElementById('qwenInput');
  const map = {
    mistake: '请帮我将下面这段排查经历整理成个人中台 4 要素错题（错题本身、犯过哪方面错、最终怎么修好的、可以借鉴的地方红线），并判断是否标注「🔁 跨项目互通」：\n\n',
    sanitize: '请帮我对下面这段业务方案做脱敏改写：隐藏真实客户、表名与内网地址，保留通用架构、边界与工程方法论：\n\n',
    distill: '我刚完成一个业务阶段，以下是我的粗略口述。请按「去业务化 + 至少2个场景可复用」双门槛帮我判断是否值得沉淀为通用 Skill，并起草骨架：\n\n',
  };
  el.value = map[kind] || '';
  el.focus();
}

async function sendQwen() {
  const prompt = document.getElementById('qwenInput').value.trim();
  if (!prompt) return toast('请先输入内容', true);
  const btn = document.getElementById('qwenSendBtn');
  const out = document.getElementById('qwenReply');
  btn.disabled = true; btn.textContent = '思考中...';
  try {
    const res = await fetch('/api/qwen/chat', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({prompt})});
    const data = await res.json();
    out.hidden = false;
    out.textContent = (!res.ok || data.error) ? ('⚠️ ' + (data.error || res.statusText)) : data.reply;
  } finally {
    btn.disabled = false; btn.textContent = '发送给 Qwen';
  }
}

function renderSidebarProjects() {
  if (!HUB_STATE) return;
  const q = (document.getElementById('projFilter').value || '').trim().toLowerCase();
  const items = HUB_STATE.projects.filter(p => !q || p.name.toLowerCase().includes(q));
  document.getElementById('sidebarProjects').innerHTML = items.map(p => {
    const comp = HUB_STATE.completeness.find(c => c.project === p.name);
    const sub = comp ? `${comp.target_level} · ${comp.score_percent}%` : `${p.docs.length} 份`;
    return `<button type="button" class="proj-btn" onclick="openProjectScope('${esc(p.name)}')"><span>${esc(p.name)}</span><small>${esc(sub)}</small></button>`;
  }).join('') || '<div class="small" style="color:var(--nav-text);padding:6px 8px;">无匹配项目</div>';
}

function openProjectScope(projName) {
  const hasComp = HUB_STATE && HUB_STATE.completeness.some(c => c.project === projName);
  if (hasComp) {
    ACTIVE_MODULE_SCOPE = projName;
    switchView('modules');
    renderModulesView();
  } else {
    switchView('archive');
  }
}

function findGapTask(project, moduleNo) {
  if (!HUB_STATE || !HUB_STATE.gap_tasks) return null;
  return HUB_STATE.gap_tasks.find(t => t.project === project && t.module_no === moduleNo && t.status === 'open') || null;
}

async function createGapTask(project, moduleNo) {
  const gapKey = `${project}::${moduleNo}`;
  if (GAP_TASK_PENDING.has(gapKey)) return;
  GAP_TASK_PENDING.add(gapKey);
  delete GAP_TASK_ERRORS[gapKey];
  renderModulesView();

  try {
    const res = await fetch('/api/gap-tasks', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project, module_no: moduleNo}),
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      GAP_TASK_ERRORS[gapKey] = data.error || res.statusText || '创建失败，请重试';
      toast('创建待办失败：' + GAP_TASK_ERRORS[gapKey], true);
      return;
    }
    delete GAP_TASK_ERRORS[gapKey];
    toast(data.message || `已关联待办 ${data.task.task_id}`);
    await refreshState();
  } catch (e) {
    GAP_TASK_ERRORS[gapKey] = '网络或服务异常：' + e;
    toast('创建待办失败：' + GAP_TASK_ERRORS[gapKey], true);
  } finally {
    GAP_TASK_PENDING.delete(gapKey);
    renderModulesView();
  }
}

async function viewGapTask(gapKey, taskId = '') {
  try {
    const params = new URLSearchParams();
    if (gapKey) params.set('gap_key', gapKey);
    if (taskId) params.set('task_id', taskId);
    const res = await fetch('/api/gap-tasks?' + params.toString());
    const data = await res.json();
    if (!res.ok || data.error || !data.task) {
      toast('无法加载任务详情：' + (data.error || '任务不存在'), true);
      return;
    }
    const t = data.task;
    const detailText = [
      `任务编号：${t.task_id}`,
      `缺口唯一键：${t.gap_key}`,
      `状态：${t.status === 'open' ? '待处理 (open)' : t.status}`,
      `所属项目：${t.project}（目标档位 ${t.target_level}）`,
      `对应缺口：${t.module_no} ${t.module_name}`,
      `优先级 / 创建时状态：${t.priority} / ${t.gap_status_at_creation}`,
      `来源档案路径：${t.source_file}${t.source_line ? '#L' + t.source_line : ''}（${t.source_exists ? '源文件存在' : '源文件已移动或删除'}）`,
      `原始证据摘要：${t.evidence_summary || '（无）'}`,
      `创建时间 (UTC)：${t.created_at}`,
    ].join('\n');
    const actions = `
      <button type="button" class="btn xs primary" onclick="locateGapSource('${esc(t.project)}', '${esc(t.module_no)}')">定位原始缺口卡片</button>
      <button type="button" class="btn xs" onclick="previewProjectAbsorptionMap('${esc(t.project)}')">预览来源吸收总图</button>
    `;
    openDrawer(`缺口待办 · ${t.task_id}`, detailText, actions);
  } catch (e) {
    toast('加载任务详情失败：' + e, true);
  }
}

function locateGapSource(project, moduleNo) {
  closeDrawer();
  ACTIVE_MODULE_SCOPE = project;
  LOCATED_GAP_KEY = `${project}::${moduleNo}`;
  switchView('modules');
  renderModulesView();
  const card = document.querySelector(`[data-gap-card="${CSS.escape(LOCATED_GAP_KEY)}"]`);
  if (card) {
    card.scrollIntoView({behavior: 'smooth', block: 'center'});
    card.focus();
  }
}

function previewProjectAbsorptionMap(project) {
  if (!HUB_STATE) return;
  const c = HUB_STATE.completeness.find(x => x.project === project);
  if (!c) return toast('未找到该项目吸收总图', true);
  openDrawer(c.title, c.markdown_body);
}

function renderModulesView() {
  if (!HUB_STATE) return;
  const s = HUB_STATE;
  const pills = [{id: 'global', label: '全局 10 模块标准蓝图'}].concat(
    s.completeness.map(c => ({id: c.project, label: `${c.project} (${c.target_level} · ${c.score_percent}%)`}))
  );
  if (!pills.some(p => p.id === ACTIVE_MODULE_SCOPE)) ACTIVE_MODULE_SCOPE = 'global';

  document.getElementById('moduleProjectPills').innerHTML = pills.map(p =>
    `<button type="button" class="filter-pill ${p.id === ACTIVE_MODULE_SCOPE ? 'active' : ''}" onclick="ACTIVE_MODULE_SCOPE='${esc(p.id)}';renderModulesView();">${esc(p.label)}</button>`
  ).join('');

  const summaryBox = document.getElementById('moduleScopeSummary');
  const grid = document.getElementById('modulesGrid');

  if (ACTIVE_MODULE_SCOPE === 'global') {
    summaryBox.innerHTML = `<div class="proj-card"><div class="proj-top"><strong>完备软件工程 10 大标准模块 × L1/L2/L3 三档标尺</strong><span class="badge good">防过度工程化对照表</span></div><div class="small muted">L1 跑通期仅强要求 5 项核心地基；L2 交付期补齐 UI 限定、错题本、治理与可观测；L3 平台期全面演进。</div></div>`;
    grid.innerHTML = s.modules.map(m => `
      <div class="mod-card">
        <div class="proj-top">
          <div><strong>${esc(m.no)}. ${esc(m.name)}</strong><div class="small muted">${esc(m.en)}</div></div>
          <span class="badge ${esc(m.tone)}">${esc(m.status)}</span>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <span class="badge">L1: ${esc(m.levels.L1)}</span>
          <span class="badge">L2: ${esc(m.levels.L2)}</span>
          <span class="badge">L3: ${esc(m.levels.L3)}</span>
        </div>
        <div class="small"><strong>已实现：</strong>${esc(m.implemented)}</div>
        <div class="small muted"><strong>可学习点：</strong>${esc(m.learn)}</div>
      </div>`).join('');
  } else {
    const c = s.completeness.find(x => x.project === ACTIVE_MODULE_SCOPE);
    const projectTasks = (s.gap_tasks || []).filter(t => t.project === c.project && t.status === 'open');
    summaryBox.innerHTML = `
      <div class="proj-card">
        <div class="proj-top">
          <div>
            <strong>${esc(c.title)}</strong>
            <span class="badge" style="margin-left:6px;">${esc(c.mode)}</span>
            <span class="badge good" style="margin-left:4px;">目标档位 ${esc(c.target_level)}</span>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <strong style="color:var(--accent);">${c.score_percent}% 完备</strong>
            <button type="button" class="btn xs" onclick="openDrawer('${esc(c.title)}', HUB_STATE.completeness.find(x=>x.project==='${esc(c.project)}').markdown_body)">抽屉看 1 页吸收总图</button>
          </div>
        </div>
        <div class="progress-track"><div class="progress-fill" style="width:${c.score_percent}%"></div></div>
        <div class="small muted">已有 ${c.present_count} 项 · 部分 ${c.partial_count} 项 · 缺失 ${c.missing_count} 项 · 暂缓 ${c.skipped_count} 项 · <strong>P0 必补缺口：${c.p0_gaps.length} 项</strong> · 已转待办：<strong>${projectTasks.length}</strong> 项</div>
      </div>`;

    grid.innerHTML = c.modules.map(m => {
      const tone = m.status === '已有' ? 'good' : (m.status === '暂缓' ? '' : (m.priority === 'P0' ? 'err' : 'warn'));
      const isP0Gap = m.priority === 'P0' && m.status !== '已有';
      const gapKey = `${c.project}::${m.no}`;
      const existingTask = findGapTask(c.project, m.no);
      const isPending = GAP_TASK_PENDING.has(gapKey);
      const errMsg = GAP_TASK_ERRORS[gapKey] || '';
      const isLocated = LOCATED_GAP_KEY === gapKey;
      const sourceRef = `${c.file}${m.source_line ? '#L' + m.source_line : ''}`;

      let actionBar = '';
      if (m.status !== '已有') {
        if (existingTask) {
          actionBar = `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;padding-top:4px;border-top:1px solid var(--line);">
              <span class="badge good">已转待办 · ${esc(existingTask.task_id)}</span>
              <button type="button" class="btn xs" data-action="view-gap-task" data-gap-key="${esc(gapKey)}" data-task-id="${esc(existingTask.task_id)}" onclick="viewGapTask('${esc(gapKey)}', '${esc(existingTask.task_id)}')">查看任务</button>
            </div>`;
        } else {
          const storeBroken = Boolean(s.gap_tasks_error);
          actionBar = `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;padding-top:4px;border-top:1px solid var(--line);">
              <span class="small muted">来源：${esc(sourceRef)}</span>
              <button type="button" class="btn xs primary" data-action="create-gap-task" data-gap-key="${esc(gapKey)}" ${isPending || storeBroken ? 'disabled' : ''} title="${storeBroken ? '待办存储文件异常，已暂停写入以保护原始文件' : ''}" onclick="createGapTask('${esc(c.project)}', '${esc(m.no)}')">${isPending ? '创建中...' : '转为任务'}</button>
            </div>`;
        }
      }

      const errHtml = errMsg
        ? `<div class="gap-err" role="alert"><span>创建失败：${esc(errMsg)}</span><button type="button" class="btn xs" onclick="createGapTask('${esc(c.project)}', '${esc(m.no)}')">重试</button></div>`
        : '';

      return `
        <div class="mod-card ${isP0Gap ? 'p0' : ''} ${isLocated ? 'located' : ''}" data-gap-card="${esc(gapKey)}" tabindex="-1">
          <div class="proj-top">
            <strong>${esc(m.no)}. ${esc(m.name)}</strong>
            <div style="display:flex;gap:5px;">
              <span class="badge ${tone}">${esc(m.status)}</span>
              <span class="badge ${isP0Gap ? 'warn' : ''}">${esc(m.priority)}</span>
            </div>
          </div>
          <div class="small muted">${esc(m.note || '无补充说明')}</div>
          ${actionBar}
          ${errHtml}
        </div>`;
    }).join('');
  }
}

function toggleSkillFactory() {
  const el = document.getElementById('skillFactoryCard');
  el.hidden = !el.hidden;
  if (!el.hidden) document.getElementById('csName').focus();
}

async function submitCustomSkill() {
  const name = document.getElementById('csName').value.trim();
  if (!name) return toast('请先输入自定义 Skill 名称（如 my-hub-mentor）', true);
  const body = {
    name,
    project: document.getElementById('csProject').value.trim(),
    target_level: document.getElementById('csLevel').value,
    description: document.getElementById('csDesc').value.trim(),
    include_feishu_search: document.getElementById('csFeishu').checked,
    auto_frame: document.getElementById('csFrame').checked,
  };
  await runAction('/api/create-skill', body, '自定义 Skill 已生成');
  SELECTED_SKILL_NAME = name.toLowerCase();
  ACTIVE_SKILL_FAMILY = '全部';
  document.getElementById('skillFactoryCard').hidden = true;
}

async function installSkillToClis(name, applyFlag) {
  await runAction('/api/install-skill', {name, cli: ['antigravity', 'codex'], apply: applyFlag}, applyFlag ? '已挂载到本机 Antigravity 与 Codex 全局技能目录' : '已生成挂载预览');
}

async function runHubSearch() {
  const query = document.getElementById('hubSearchInput').value.trim();
  const include_feishu = document.getElementById('hubSearchFeishu').checked;
  if (!query) return toast('请输入检索关键词', true);
  const box = document.getElementById('hubSearchResults');
  box.hidden = false;
  box.innerHTML = '<div class="small muted">正在联合检索本地中台与个人飞书知识库...</div>';
  const res = await fetch('/api/search', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({query, include_feishu})
  });
  const data = await res.json();
  if (!res.ok || data.error) {
    box.innerHTML = `<div class="badge err">${esc(data.error || res.statusText)}</div>`;
    return;
  }
  if (!data.hits.length) {
    box.innerHTML = '<div class="small muted">未命中相关条目，可尝试更精简的关键词。</div>';
    return;
  }
  box.innerHTML = data.hits.map(h => `
    <div class="list-row">
      <div style="min-width:0;">
        <span class="badge good">${esc(h.source)}</span>
        <strong style="margin-left:6px;">${esc(h.title)}</strong>
        <div class="small muted" style="margin-top:2px;">${esc(h.snippet)}</div>
      </div>
      <div class="row-actions">
        ${h.url ? `<a class="btn xs" href="${esc(h.url)}" target="_blank" rel="noopener">飞书 ↗</a>` : ''}
      </div>
    </div>`).join('');
}

function renderKanbanView() {
  if (!HUB_STATE) return;
  const cols = [
    {id: 'to_absorb', title: '待吸收（飞书新文档 / 收件）', tone: 'warn'},
    {id: 'governing', title: '治理梳理中（草稿 / 提炼）', tone: ''},
    {id: 'absorbed', title: '已吸收沉淀（已入库 / 已上云）', tone: 'good'},
  ];
  window._KANBAN_CARDS = HUB_STATE.kanban || [];
  document.getElementById('kanbanBoard').innerHTML = cols.map(col => {
    const items = window._KANBAN_CARDS.filter(c => c.column === col.id);
    return `
      <div class="kanban-col">
        <div class="kanban-col-head">
          <span>${esc(col.title)}</span>
          <span class="badge ${col.tone}">${items.length}</span>
        </div>
        ${items.length ? items.map(card => {
          const idx = window._KANBAN_CARDS.indexOf(card);
          return `
            <div class="k-card">
              <div style="display:flex;justify-content:space-between;gap:6px;align-items:flex-start;">
                <strong style="font-size:13px;">${esc(card.title)}</strong>
                <span class="badge ${card.source==='feishu'?'warn':'good'}">${esc(card.source)}</span>
              </div>
              <div class="small muted">${esc(card.project)} · ${esc(card.feishu_path || card.local_file)}</div>
              <div class="small muted" style="display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;">${esc(card.preview || '点击预览正文')}</div>
              <div style="display:flex;gap:5px;flex-wrap:wrap;">
                <button type="button" class="btn xs" onclick="openDrawer(window._KANBAN_CARDS[${idx}].title, window._KANBAN_CARDS[${idx}].body)">预览</button>
                ${col.id !== 'governing' ? `<button type="button" class="btn xs" onclick="runAction('/api/kanban/move', {id:'${esc(card.id)}', column:'governing'}, '已移入治理梳理中')">→ 治理中</button>` : ''}
                ${col.id !== 'absorbed' ? `<button type="button" class="btn xs primary" onclick="runAction('/api/kanban/move', {id:'${esc(card.id)}', column:'absorbed'}, '已标记吸收完成')">✓ 已吸收</button>` : ''}
                ${card.url ? `<a class="btn xs ghost" href="${esc(card.url)}" target="_blank" rel="noopener">飞书 ↗</a>` : ''}
              </div>
            </div>`;
        }).join('') : '<div class="small muted" style="padding:12px 4px;">暂无卡片</div>'}
      </div>`;
  }).join('');
}

function renderSkillsView() {
  if (!HUB_STATE) return;
  const families = ['全部', ...Array.from(new Set(HUB_STATE.skills.map(sk => sk.family)))];
  document.getElementById('skillFamilyPills').innerHTML = families.map(f =>
    `<button type="button" class="filter-pill ${f === ACTIVE_SKILL_FAMILY ? 'active' : ''}" onclick="ACTIVE_SKILL_FAMILY='${esc(f)}';SELECTED_SKILL_NAME=null;renderSkillsView();">${esc(f)}</button>`
  ).join('');

  const list = HUB_STATE.skills.filter(sk => ACTIVE_SKILL_FAMILY === '全部' || sk.family === ACTIVE_SKILL_FAMILY);
  if (!SELECTED_SKILL_NAME && list.length) SELECTED_SKILL_NAME = list[0].name;

  document.getElementById('skillMasterList').innerHTML = list.map(sk => `
    <button type="button" class="master-item ${sk.name === SELECTED_SKILL_NAME ? 'active' : ''}" onclick="SELECTED_SKILL_NAME='${esc(sk.name)}';renderSkillsView();">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
        <strong>${esc(sk.name)}</strong>
        <span class="badge ${sk.source === 'vault-draft' ? 'warn' : 'good'}">${esc(sk.family)}</span>
      </div>
      <div class="small muted" style="display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;">${esc(sk.description)}</div>
    </button>`).join('');

  const active = list.find(sk => sk.name === SELECTED_SKILL_NAME) || list[0];
  document.getElementById('skillDetailPane').innerHTML = active
    ? `<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;">
         <div><h2 style="font-size:17px;">${esc(active.name)}</h2><p class="small muted" style="margin-top:4px;">${esc(active.description)}</p></div>
         <div style="display:flex;gap:6px;align-items:center;">
           <span class="badge good">${esc(active.family)} · v${esc(active.version)}</span>
           <button type="button" class="btn xs primary" onclick="installSkillToClis('${esc(active.name)}', true)">一键挂载到 Antigravity & Codex</button>
         </div>
       </div>
       <pre class="doc-pre">${esc(active.content)}</pre>`
    : '<div class="muted">暂无 Skill。</div>';
}

async function refreshState() {
  const res = await fetch('/api/state');
  const s = await res.json();
  HUB_STATE = s;

  // Sidebar counts
  document.getElementById('navKanban').textContent = (s.kanban || []).length;
  document.getElementById('navMistakes').textContent = s.kpis.active_mistakes;
  document.getElementById('navSkills').textContent = s.kpis.skills;
  document.getElementById('navSynced').textContent = s.kpis.synced_docs;
  renderSidebarProjects();

  // Topbar Qwen & Feishu
  document.getElementById('qwenDot').className = s.qwen.online ? 'dot online' : 'dot';
  document.getElementById('qwenTopText').textContent = s.qwen.online ? '本机 Qwen 在线 (8081)' : '本机 Qwen 未启动 (8081)';
  document.getElementById('qwenBadge').className = s.qwen.online ? 'badge good' : 'badge warn';
  document.getElementById('qwenBadge').textContent = s.qwen.online ? '在线' : '离线降级';
  const fl = document.getElementById('feishuTopLink');
  if (s.feishu_home_url) { fl.href = s.feishu_home_url; fl.hidden = false; } else { fl.hidden = true; }

  // Band 2: Clean 4-column unified stat strip
  const k = s.kpis;
  const stats = [
    ['项目工程完备度', `${k.avg_completeness}%`, `共 ${s.completeness.length} 份吸收总图 · ${k.total_p0_gaps} 项 P0 缺口`],
    ['错题与薄红线', `${k.active_mistakes} 条`, `互通域 ${k.cross_domains} 个 · 索引 ${k.redlines_lines}/${k.redlines_budget} 行`],
    ['技能与飞书沉淀', `${k.skills} / ${k.synced_docs}`, `${k.skills} 个通用 Skill · ${k.synced_docs} 篇已上飞书`],
    ['数据治理状态', s.gap_tasks_error ? '待办存储异常' : (k.gov_issues === 0 ? '全部达标' : `${k.gov_issues} 项提醒`), s.gap_tasks_error ? '已局部降级保护原文件 · 其余模块可用' : '脱敏硬门禁已开启 · 零侵入模式'],
  ];
  document.getElementById('statStrip').innerHTML = stats.map(([l, v, sub]) =>
    `<div class="stat-cell"><div class="stat-label">${esc(l)}</div><div class="stat-val">${esc(v)}</div><div class="stat-sub">${esc(sub)}</div></div>`
  ).join('');

  // Degraded-mode alert banners if gap-tasks.json is corrupt (original file protected)
  const alertHtml = s.gap_tasks_error
    ? `<div class="gap-err" role="alert" style="padding:10px 14px;border:1px solid rgba(164,61,59,0.3);">
         <div>
           <strong>待办存储异常（已局部降级，工作台其余模块正常可用）</strong>
           <div class="small" style="margin-top:3px;">${esc(s.gap_tasks_error.message)}</div>
           <div class="small" style="margin-top:2px;">恢复建议：${esc(s.gap_tasks_error.recovery_hint)}</div>
         </div>
         <button type="button" class="btn xs" onclick="refreshState()">修复后刷新</button>
       </div>`
    : '';
  for (const id of ['homeGapStoreAlert', 'modulesGapStoreAlert']) {
    const el = document.getElementById(id);
    if (el) { el.innerHTML = alertHtml; el.hidden = !s.gap_tasks_error; }
  }

  // Home completeness cards
  document.getElementById('homeCompletenessCards').innerHTML = s.completeness.length
    ? s.completeness.map(c => `
      <div class="proj-card">
        <div class="proj-top">
          <div>
            <strong>${esc(c.project)}</strong>
            <span class="badge" style="margin-left:6px;">${esc(c.target_level)} · ${esc(c.mode)}</span>
          </div>
          <div style="display:flex;gap:6px;align-items:center;">
            <strong style="color:var(--accent);font-size:13px;">${c.score_percent}%</strong>
            <button type="button" class="btn xs" onclick="openDrawer('${esc(c.title)}', HUB_STATE.completeness.find(x=>x.project==='${esc(c.project)}').markdown_body)">预览总图</button>
            <button type="button" class="btn xs primary" onclick="ACTIVE_MODULE_SCOPE='${esc(c.project)}';switchView('modules');renderModulesView();">缺口诊断</button>
          </div>
        </div>
        <div class="progress-track"><div class="progress-fill" style="width:${c.score_percent}%"></div></div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">
          <span class="small muted">P0 必补：</span>
          ${c.p0_gaps.length
            ? c.p0_gaps.map(g => `<span class="badge warn">${esc(g.no)} ${esc(g.name)} (${esc(g.status)})</span>`).join('')
            : '<span class="badge good">当前档位无 P0 缺口</span>'}
        </div>
      </div>`).join('')
    : '<div class="small muted">尚无项目吸收总图，点击「+ 新建项目」立即生成。</div>';

  // Home synced list
  const folders = Object.keys(s.feishu_folders || {});
  document.getElementById('folderBadge').textContent = folders.length ? `分区：${folders.join(' / ')}` : '目录树自动管理';
  document.getElementById('homeSyncedList').innerHTML = s.synced_docs.map(d => `
    <div class="list-row">
      <div style="min-width:0;">
        <strong style="font-size:13.5px;">${esc(d.title || d.doc_id)}</strong>
        <div class="small muted">${esc(d.project)} · ${esc(d.doc_type)} · ${esc((d.last_synced_at||'').slice(0,16).replace('T',' '))}</div>
      </div>
      <div class="row-actions">
        ${d.remote_url ? `<a class="btn xs" href="${esc(d.remote_url)}" target="_blank" rel="noopener">飞书 ↗</a>` : ''}
      </div>
    </div>`).join('');

  const bp = s.synced_docs.find(d => d.doc_id === 'hub-software-modules-blueprint');
  const bpBtn = document.getElementById('blueprintFeishuBtn');
  if (bp && bp.remote_url) { bpBtn.href = bp.remote_url; bpBtn.hidden = false; } else { bpBtn.hidden = true; }

  // Mistakes view
  document.getElementById('mistakesList').innerHTML = s.mistakes.map(m => `
    <div class="mod-card ${m.cross_project ? 'p0' : ''}">
      <div class="proj-top">
        <strong>[${esc(m.id)}] ${esc(m.title)}</strong>
        ${m.cross_project ? '<span class="badge warn">🔁 互通</span>' : ''}
      </div>
      <div class="small muted">${esc(m.project)} · <code>${esc(m.domain)}</code> · 严重度 ${esc(m.severity)} · 复发 ${esc(m.recurrence)} 次</div>
      <div class="small"><strong>红线：</strong>${esc(m.redline)}</div>
      <div style="display:flex;gap:6px;">
        <button type="button" class="btn xs" onclick="runAction('/api/promote', {domain:'${esc(m.domain)}'}, '已生成 Skill 草稿')">晋升 Skill</button>
        ${m.status === 'active'
          ? `<button type="button" class="btn xs ghost" onclick="runAction('/api/archive-mistake', {project:'${esc(m.project)}', id:'${esc(m.id)}', status:'deprecated'}, '已剪枝归档')">剪枝</button>`
          : `<button type="button" class="btn xs ghost" onclick="runAction('/api/archive-mistake', {project:'${esc(m.project)}', id:'${esc(m.id)}', status:'active'}, '已恢复启用')">恢复</button>`}
      </div>
    </div>`).join('');

  document.getElementById('redlineBudget').textContent = `${k.redlines_lines} / ${k.redlines_budget} 行`;
  document.getElementById('promoBanner').innerHTML = s.promotion_candidates.length
    ? `<div class="badge warn" style="white-space:normal;padding:6px 10px;">🚀 建议晋升 Skill：${s.promotion_candidates.map(esc).join(' ； ')}</div>`
    : '';
  document.getElementById('redlinesPre').textContent = s.redlines_markdown;

  // Archive all docs list
  const allDocs = s.projects.flatMap(p => p.docs.map(d => ({...d, proj: p.name})));
  window._ALL_DOCS = allDocs;
  document.getElementById('allDocsList').innerHTML = allDocs.map((d, idx) => `
    <div class="list-row">
      <div style="min-width:0;">
        <strong>${esc(d.title)}</strong>
        <span class="badge ${d.stage==='draft'?'warn':'good'}" style="margin-left:6px;">${esc(d.stage)}</span>
        <div class="small muted">${esc(d.proj)} · ${esc(d.file)} · 飞书分区：${esc(d.feishu_path || '-')}</div>
      </div>
      <div class="row-actions">
        <button type="button" class="btn xs" onclick="openDrawer(window._ALL_DOCS[${idx}].title, window._ALL_DOCS[${idx}].body)">预览</button>
        ${d.remote_url ? `<a class="btn xs" href="${esc(d.remote_url)}" target="_blank" rel="noopener">飞书 ↗</a>` : ''}
      </div>
    </div>`).join('');

  // Doctor & Governance
  document.getElementById('doctorList').innerHTML = s.doctor.map(c => {
    const tone = c.status === 'OK' ? 'good' : (c.status === 'WARN' ? 'warn' : 'err');
    return `<div class="list-row"><div><strong>${esc(c.name)}</strong><div class="small muted">${esc(c.detail)}</div></div><span class="badge ${tone}">${esc(c.status)}</span></div>`;
  }).join('');
  document.getElementById('govBox').innerHTML = s.governance.length
    ? s.governance.map(g => `<div class="badge ${g.severity==='ERROR'?'err':'warn'}" style="white-space:normal;padding:6px 10px;">${esc(g.code)} (${esc(g.file)})：${esc(g.message)}</div>`).join('')
    : '<div class="badge good" style="padding:7px 10px;">✅ 全部文档通过数据治理校验（doc_id 唯一、错题 4 要素完整、impact 达标）</div>';
  document.getElementById('watchBox').textContent =
    `被动草稿收纳：Inbox 待收纳 ${s.inbox_files.length} 份；只读登记源 (watch-sources.json) 共 ${s.watch_sources.length} 条（启用 ${s.watch_sources.filter(x=>x.enabled).length} 条）。外部业务区严格零侵入。`;

  renderKanbanView();
  renderModulesView();
  renderSkillsView();
}

refreshState();
</script>
</body>
</html>
"""


class HubRequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html: str) -> None:
        raw = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        parsed_url = urlparse(self.path)
        path = parsed_url.path
        if path in ("/", "/index.html"):
            self._send_html(DASHBOARD_HTML)
            return
        if path == "/api/state":
            try:
                config = load_config(FRAMEWORK_ROOT)
                self._send_json(build_state_snapshot(config))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        if path == "/api/gap-tasks":
            try:
                config = load_config(FRAMEWORK_ROOT)
                qs = parse_qs(parsed_url.query)
                gap_key = (qs.get("gap_key") or [""])[0].strip() or None
                task_id = (qs.get("task_id") or [""])[0].strip()
                project = (qs.get("project") or [""])[0].strip() or None
                module_no = (qs.get("module_no") or [""])[0].strip() or None
                if gap_key or task_id or (project and module_no):
                    task = get_gap_task(
                        config,
                        task_id,
                        gap_key=gap_key,
                        project=project,
                        module_no=module_no,
                    )
                    if not task:
                        self._send_json({"error": f"未找到任务 `{gap_key or task_id}`"}, status=HTTPStatus.NOT_FOUND)
                        return
                    self._send_json({"task": task})
                    return
                self._send_json({"tasks": list_gap_tasks(config, project=project)})
            except AmbiguousTaskIdError as exc:
                self._send_json({"error": str(exc), "code": "AMBIGUOUS_TASK_ID"}, status=HTTPStatus.CONFLICT)
            except GapTasksStoreError as exc:
                self._send_json(
                    {
                        "error": str(exc),
                        "code": "GAP_TASKS_STORE_CORRUPT",
                        "recovery_hint": "已保护原始损坏文件未被覆盖。请修复 state/gap-tasks.json 或从备份恢复。",
                    },
                    status=HTTPStatus.SERVICE_UNAVAILABLE,
                )
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            body = self._read_json()
            config = load_config(FRAMEWORK_ROOT)

            if path == "/api/gap-tasks":
                project = str(body.get("project", "")).strip()
                module_no = str(body.get("module_no", "")).strip()
                try:
                    task, created = create_or_get_gap_task(config, project=project, module_no=module_no)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                    return
                except (FileNotFoundError, LookupError) as exc:
                    self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                    return
                except GapTasksStoreError as exc:
                    self._send_json(
                        {
                            "error": str(exc),
                            "code": "GAP_TASKS_STORE_CORRUPT",
                            "recovery_hint": "已保护原始损坏文件未被覆盖。请先修复 state/gap-tasks.json 或从备份恢复。",
                        },
                        status=HTTPStatus.SERVICE_UNAVAILABLE,
                    )
                    return
                except OSError as exc:
                    self._send_json({"error": f"持久化写入失败，请稍后重试：{exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                status_code = HTTPStatus.CREATED if created else HTTPStatus.OK
                msg = (
                    f"已为 {task['project']} 模块 {task['module_no']} 创建持久化待办：{task['task_id']}"
                    if created
                    else f"该缺口已存在有效待办：{task['task_id']}（已防重返回原任务）"
                )
                self._send_json({"task": task, "created": created, "message": msg}, status=status_code)
                return

            if path == "/api/qwen/chat":
                prompt = str(body.get("prompt", "")).strip()
                if not prompt:
                    self._send_json({"error": "请输入提问或待整理内容"}, status=HTTPStatus.BAD_REQUEST)
                    return
                sys_prompt = (
                    "你是运行在用户本机的个人知识中台助手。回答简洁、结构化、严格遵守脱敏原则，"
                    "优先按 4 要素错题、可执行防错红线或双门槛通用 Skill 骨架输出。"
                )
                reply = call_local_qwen(prompt=prompt, system_prompt=sys_prompt)
                self._send_json({"reply": reply})
                return

            if path == "/api/index":
                rep = build_indexes(config)
                self._send_json({"message": f"红线索引已刷新（{rep.redlines_line_count}/{config.max_redlines_lines} 行）"})
                return

            if path == "/api/sync":
                issues = run_governance_audit(config)
                if any(i.severity == "ERROR" for i in issues):
                    self._send_json({"error": "存在阻断性数据治理错误（如重复 doc_id），已中止同步"}, status=HTTPStatus.BAD_REQUEST)
                    return
                sink = resolve_sink(config)
                summary = run_sync(config, sink, project_filter=body.get("project"), include_indexes=True)
                if summary.blocked_count:
                    self._send_json(
                        {"error": f"{summary.blocked_count} 份文档被脱敏门禁阻断，请先脱敏处理"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                counts: dict[str, int] = {}
                for it in summary.items:
                    counts[it.action] = counts.get(it.action, 0) + 1
                self._send_json({"message": f"同步完成 ({sink.name})：{counts}"})
                return

            if path == "/api/init-project":
                res = init_project(config, project_name=str(body["name"]), display_name=body.get("display_name"))
                self._send_json({"message": f"项目 `{res.target_dir.name}` 已初始化（含两层吸收模板，新建 {len(res.created_files)} 份文件）"})
                return

            if path == "/api/intake":
                res = intake_markdown(
                    config=config,
                    source_path=Path(str(body["source"])),
                    project=str(body.get("project", "general")),
                    doc_type=str(body.get("doc_type", "milestone")),
                    stage=str(body.get("stage", "draft")),
                    impact=str(body.get("impact", "")),
                )
                self._send_json({"message": f"已只读接收 `{res.doc_id}` -> {res.target_path.name} (stage={res.stage})"})
                return

            if path == "/api/intake-inbox":
                rep = intake_inbox(config)
                self._send_json({"message": f"Inbox 收纳完成：新增/更新 {len(rep.processed)} 份草稿，错误 {len(rep.errors)} 份"})
                return

            if path == "/api/pull-drafts":
                rep = pull_registered_drafts(config)
                self._send_json(
                    {"message": f"只读拉取完成：拉入 {len(rep.processed)} 份变动草稿，跳过未变更 {len(rep.skipped_unchanged)} 份"}
                )
                return

            if path == "/api/pull-feishu":
                rep = pull_feishu_to_kanban(config)
                self._send_json(
                    {
                        "message": f"飞书拉取完成：新增 {rep['pulled']} 篇、更新 {rep['updated']} 篇待吸收文档（跳过中台已托管 {rep['skipped_hub_managed']} 节点）"
                    }
                )
                return

            if path == "/api/kanban/move":
                card = move_kanban_card(
                    config,
                    card_id=str(body["id"]),
                    column=str(body["column"]),
                    project=body.get("project"),
                    notes=body.get("notes"),
                )
                self._send_json({"message": f"卡片 `{card['title']}` 已更新至列 `{card['column']}`"})
                return

            if path == "/api/search":
                res = search_hub(
                    config,
                    query=str(body.get("query", "")),
                    project_filter=body.get("project"),
                    include_feishu_live=bool(body.get("include_feishu", False)),
                )
                self._send_json(res)
                return

            if path == "/api/create-skill":
                res = create_custom_skill(
                    config=config,
                    name=str(body["name"]),
                    description=str(body.get("description", "")),
                    project=str(body.get("project", "")),
                    target_level=str(body.get("target_level", "L2")),
                    include_feishu_search=bool(body.get("include_feishu_search", True)),
                    auto_frame=bool(body.get("auto_frame", True)),
                )
                self._send_json({"message": f"自定义 Skill `{res.name}` 已生成，可在右侧点击一键挂载到 Antigravity & Codex"})
                return

            if path == "/api/install-skill":
                targets = list(body.get("cli", ["antigravity", "codex"]))
                apply_flag = bool(body.get("apply", False))
                plan = export_custom_skill_to_clis(
                    config,
                    skill_name=str(body["name"]),
                    targets=targets,
                    dry_run=not apply_flag,
                )
                dests = " / ".join(p["cli"] for p in plan)
                self._send_json(
                    {
                        "plan": plan,
                        "message": f"已将 `{body['name']}` 挂载至全局技能目录（{dests}），现在可在任意业务工作区直接呼出！",
                    }
                )
                return

            if path == "/api/promote":
                res = promote_domain_to_skill(config, domain_tag=str(body["domain"]))
                self._send_json({"message": f"已为 `{res.domain}` 生成 Skill 草稿：{res.output_path.name}"})
                return

            if path == "/api/archive-mistake":
                set_mistake_status(
                    config,
                    project=str(body["project"]),
                    entry_id=str(body["id"]),
                    new_status=str(body.get("status", "deprecated")),
                )
                self._send_json({"message": f"已将 {body['id']} 状态更新为 {body.get('status', 'deprecated')} 并刷新红线索引"})
                return

            self._send_json({"error": "Unknown endpoint"}, status=HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)


def run_server(host: str = "127.0.0.1", port: int = 8765) -> None:
    server = ThreadingHTTPServer((host, port), HubRequestHandler)
    print(f"[WEB] Personal Knowledge Hub Dashboard running at http://{host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    run_server()
