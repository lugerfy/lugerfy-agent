from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from adapters.sinks.base import BaseSink
from .config import HubConfig
from .frontmatter import parse_markdown
from .governance import run_governance_audit
from .indexer import build_indexes
from .sanitizer import SanitizerGate
from .syncer import discover_project_docs


@dataclass
class CheckResult:
    name: str
    status: str  # OK | WARN | FAIL
    detail: str


def run_doctor(config: HubConfig, sink: BaseSink) -> list[CheckResult]:
    checks: list[CheckResult] = []

    # 1. Operating mode safety check
    if config.mode == "passive-intake" and not config.future_hooks.get("orchestrator_enabled", False):
        checks.append(CheckResult("Operating Mode", "OK", "passive-intake（零侵入被动接收模式，不干扰外部业务工作区）"))
    else:
        checks.append(CheckResult("Operating Mode", "WARN", f"当前模式为 {config.mode}，请确认是否已启用编排能力"))

    # 2. Vault & framework isolation check
    if config.vault_root.exists():
        checks.append(CheckResult("Vault Path", "OK", f"私有内容仓就绪：{config.vault_root}"))
    else:
        checks.append(CheckResult("Vault Path", "FAIL", f"未找到私有内容仓：{config.vault_root}"))

    # 3. Sanitizer rules check
    sanitizer = SanitizerGate.from_config(config)
    checks.append(
        CheckResult(
            "Sanitizer Gate",
            "OK",
            f"已加载 {len(sanitizer.compiled_regex)} 条正则门禁 + {len(sanitizer.forbidden_keywords)} 条私有敏感词",
        )
    )

    # 4. Index budget check
    idx = build_indexes(config)
    idx_status = "WARN" if idx.truncated or idx.redlines_line_count > config.max_redlines_lines else "OK"
    checks.append(
        CheckResult(
            "Redlines Index",
            idx_status,
            f"共 {idx.active_entries} 条有效错题，薄索引 {idx.redlines_line_count}/{config.max_redlines_lines} 行，跨项目互通域 {len(idx.cross_project_domains)} 个",
        )
    )

    # 5. Stale drafts & unsanitized active docs check
    now = time.time()
    stale_drafts: list[Path] = []
    pending_violations = 0
    for doc_path in discover_project_docs(config):
        doc = parse_markdown(doc_path.read_text(encoding="utf-8"))
        stage = str(doc.meta.get("stage", "draft"))
        if stage == "draft":
            age_days = (now - doc_path.stat().st_mtime) / 86400.0
            if age_days > config.draft_stale_days:
                stale_drafts.append(doc_path)
        elif stage in config.sync_stages:
            pending_violations += len(sanitizer.check_document(doc_path, doc))

    if stale_drafts:
        checks.append(CheckResult("Stale Drafts", "WARN", f"发现 {len(stale_drafts)} 份超过 {config.draft_stale_days} 天未收口的草稿"))
    else:
        checks.append(CheckResult("Stale Drafts", "OK", "无超期滞留草稿"))

    if pending_violations:
        checks.append(CheckResult("Active Doc Sanitization", "FAIL", f"待同步文档存在 {pending_violations} 处脱敏门禁违规"))
    else:
        checks.append(CheckResult("Active Doc Sanitization", "OK", "全部待同步文档通过脱敏预检"))

    # 6. Data governance audit (duplicate doc_id, 4-element completeness, impact metadata)
    gov_issues = run_governance_audit(config)
    gov_errors = [i for i in gov_issues if i.severity == "ERROR"]
    gov_warns = [i for i in gov_issues if i.severity == "WARN"]
    if gov_errors:
        checks.append(CheckResult("Data Governance", "FAIL", f"发现 {len(gov_errors)} 项治理错误（如重复 doc_id）和 {len(gov_warns)} 项提醒"))
    elif gov_warns:
        checks.append(CheckResult("Data Governance", "WARN", f"无阻断错误，存在 {len(gov_warns)} 项元数据/错题要素完善建议"))
    else:
        checks.append(CheckResult("Data Governance", "OK", "doc_id 唯一性、错题 4 要素与 impact 元数据全部达标"))

    # 7. Passive inbox & watch-sources readiness
    inbox_pending = [
        p for p in (config.vault_root / "inbox").glob("*.md") if p.name.lower() != "readme.md"
    ] if (config.vault_root / "inbox").exists() else []
    checks.append(
        CheckResult(
            "Passive Draft Intake",
            "WARN" if inbox_pending else "OK",
            f"inbox 待收纳 {len(inbox_pending)} 份草稿；只读登记簿 {'已就绪' if (config.vault_root / 'config' / 'watch-sources.json').exists() else '未配置'}",
        )
    )

    # 8. Sink readiness check
    ok, sink_msg = sink.verify()
    checks.append(CheckResult(f"Sink ({sink.name})", "OK" if ok else "WARN", sink_msg))

    return checks
