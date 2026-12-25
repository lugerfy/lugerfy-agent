from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .config import HubConfig
from .frontmatter import parse_markdown
from .indexer import MistakeEntry, build_indexes, parse_mistake_book
from .syncer import discover_project_docs


REQUIRED_MISTAKE_ELEMENTS = (
    "错题本身",
    "犯过哪方面错",
    "最终怎么修好的",
    "可以借鉴的地方（红线）",
)


@dataclass(frozen=True)
class GovernanceIssue:
    severity: str  # ERROR | WARN
    code: str
    file_path: Path
    message: str


@dataclass(frozen=True)
class PromoteResult:
    domain: str
    output_path: Path
    source_entries: list[str]


def _check_mistake_four_elements(file_path: Path) -> list[GovernanceIssue]:
    issues: list[GovernanceIssue] = []
    raw = file_path.read_text(encoding="utf-8")
    doc = parse_markdown(raw)
    lines = doc.body.splitlines()

    current_id: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        if not current_id:
            return
        block = "\n".join(buffer)
        if re.search(r"状态\*\*[:：]\s*deprecated", block, re.IGNORECASE):
            return
        missing = [elem for elem in REQUIRED_MISTAKE_ELEMENTS if elem not in block]
        if missing:
            issues.append(
                GovernanceIssue(
                    severity="WARN",
                    code="MISTAKE_ELEMENTS_INCOMPLETE",
                    file_path=file_path,
                    message=f"错题 [{current_id}] 缺少标准要素：{', '.join(missing)}",
                )
            )

    for line in lines:
        m = re.match(r"^##\s+\[([^\]]+)\]", line)
        if m:
            flush()
            current_id = m.group(1).strip()
            buffer = []
        elif current_id is not None:
            buffer.append(line)
    flush()
    return issues


def run_governance_audit(config: HubConfig) -> list[GovernanceIssue]:
    """Cross-domain data governance audit: doc_id uniqueness, impact metadata, 4-element completeness."""
    issues: list[GovernanceIssue] = []
    doc_id_map: dict[str, list[Path]] = defaultdict(list)

    for path in discover_project_docs(config):
        doc = parse_markdown(path.read_text(encoding="utf-8"))
        doc_id = str(doc.meta.get("doc_id") or "").strip()
        stage = str(doc.meta.get("stage") or "draft").strip()
        doc_type = str(doc.meta.get("doc_type") or "").strip()
        impact = str(doc.meta.get("impact") or "").strip()
        feishu_path = str(doc.meta.get("feishu_path") or "").strip()

        if not doc_id:
            issues.append(
                GovernanceIssue("ERROR", "DOC_ID_MISSING", path, "缺少 Frontmatter `doc_id`，无法保证一文档一映射。")
            )
        else:
            doc_id_map[doc_id].append(path)

        if stage in config.sync_stages and not impact:
            issues.append(
                GovernanceIssue("WARN", "IMPACT_MISSING", path, f"待同步文档 `{doc_id}` 缺少 `impact` 一句话价值说明。")
            )
        if stage in config.sync_stages and not feishu_path:
            issues.append(
                GovernanceIssue("WARN", "FEISHU_PATH_MISSING", path, f"待同步文档 `{doc_id}` 缺少 `feishu_path` 分区路径。")
            )

        if doc_type == "mistake-book" or path.name == "mistakes.md":
            issues.extend(_check_mistake_four_elements(path))

    for doc_id, paths in sorted(doc_id_map.items()):
        if len(paths) > 1:
            joined = ", ".join(p.name for p in paths)
            issues.append(
                GovernanceIssue(
                    severity="ERROR",
                    code="DUPLICATE_DOC_ID",
                    file_path=paths[0],
                    message=f"发现重复 doc_id `{doc_id}` 出现在 {len(paths)} 个文件中（{joined}），会导致飞书互相覆盖。",
                )
            )

    return issues


def set_mistake_status(config: HubConfig, project: str, entry_id: str, new_status: str) -> Path:
    """Update a mistake entry's status (active | promoted | deprecated) and rebuild indexes."""
    if new_status not in {"active", "promoted", "deprecated"}:
        raise ValueError("new_status must be one of: active, promoted, deprecated")
    mistakes_path = config.projects_dir / project / "mistakes.md"
    if not mistakes_path.exists():
        raise FileNotFoundError(f"Mistake book not found: {mistakes_path}")

    lines = mistakes_path.read_text(encoding="utf-8").splitlines()
    in_target = False
    updated = False
    out_lines: list[str] = []

    for line in lines:
        header_m = re.match(r"^##\s+\[([^\]]+)\]", line)
        if header_m:
            in_target = header_m.group(1).strip() == entry_id.strip()
        if in_target and "状态**" in line:
            new_line = re.sub(r"(状态\*\*[:：]\s*)([^|\s]+)", rf"\g<1>{new_status}", line)
            if new_line != line:
                updated = True
            line = new_line
        out_lines.append(line)

    if not updated:
        raise ValueError(f"未在 {mistakes_path} 中找到条目 [{entry_id}] 的状态字段，或状态已为 {new_status}。")

    mistakes_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    build_indexes(config)
    return mistakes_path


def promote_domain_to_skill(config: HubConfig, domain_tag: str) -> PromoteResult:
    """Generate a standardized SKILL.md draft from recurring/cross-project mistakes in a domain."""
    matched: list[MistakeEntry] = []
    if config.projects_dir.exists():
        for mistake_file in sorted(config.projects_dir.glob("*/mistakes.md")):
            project = mistake_file.parent.name
            for entry in parse_mistake_book(mistake_file, project):
                if entry.domain == domain_tag and entry.status != "deprecated":
                    matched.append(entry)

    if not matched:
        raise ValueError(f"未找到互通域 `{domain_tag}` 对应的有效错题记录。")

    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "-", domain_tag.strip()).strip("-").lower() or "guard"
    skill_name = f"guard-{safe_name}"
    out_dir = config.vault_root / "skill-drafts" / skill_name
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "SKILL.md"

    projects = sorted({e.project for e in matched})
    entry_ids = [e.entry_id for e in matched]
    redline_bullets = "\n".join(f"- [{e.entry_id} / {e.project}] {e.redline}" for e in matched)
    checklist_items = "\n".join(f"- [ ] 已针对 `{e.title}` 完成边界检查与回归测试" for e in matched)

    content = (
        f"---\n"
        f"name: {skill_name}\n"
        f"description: 由跨项目错题域 `{domain_tag}`（涉及 {', '.join(projects)}）晋升生成的防错检查技能草稿。\n"
        f"category: guardrails\n"
        f"version: 0.1.0-draft\n"
        f"promoted_from: {entry_ids}\n"
        f"---\n\n"
        f"# 防错专项技能：`{domain_tag}`\n\n"
        f"> 本文件由中台治理命令 `promote` 自动生成草稿，人工审阅微调后可移入 `framework/core/skills/` 正式生效。\n\n"
        f"## 适用场景\n"
        f"- 涉及 `{domain_tag}` 相关业务建模、编码实现、缺陷排查或 Code Review 时。\n\n"
        f"## 核心防错红线（源自真实踩坑）\n"
        f"{redline_bullets}\n\n"
        f"## 标准执行检查清单\n"
        f"{checklist_items}\n\n"
        f"## 可观察验收条件\n"
        f"- [ ] 对应边界与异常场景已覆盖自动化单元测试。\n"
        f"- [ ] 无历史同类缺陷回归。\n"
    )
    out_path.write_text(content, encoding="utf-8")
    return PromoteResult(domain=domain_tag, output_path=out_path, source_entries=entry_ids)
