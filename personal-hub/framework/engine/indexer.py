from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .config import HubConfig
from .frontmatter import parse_markdown


ENTRY_HEADER_RE = re.compile(r"^##\s+\[([^\]]+)\]\s+(.+?)\s*$")
META_LINE_RE = re.compile(r"互通域\*\*[:：]\s*`?([^`|]+)`?")
SEVERITY_RE = re.compile(r"严重度\*\*[:：]\s*([^|\s]+)")
RECURRENCE_RE = re.compile(r"复发次数\*\*[:：]\s*(\d+)")
STATUS_RE = re.compile(r"状态\*\*[:：]\s*([^|\s]+)")
REDLINE_RE = re.compile(r"可以借鉴的地方（红线）\*\*[:：]\s*(.+)$")

SEVERITY_ORDER = {"高": 0, "中": 1, "低": 2}


@dataclass
class MistakeEntry:
    entry_id: str
    title: str
    project: str
    source_file: Path
    domain: str
    severity: str
    recurrence: int
    status: str
    explicit_cross_project: bool
    redline: str


@dataclass
class IndexReport:
    total_entries: int
    active_entries: int
    cross_project_domains: list[str]
    promotion_candidates: list[str]
    redlines_path: Path
    cross_map_path: Path
    redlines_line_count: int
    truncated: bool


def parse_mistake_book(file_path: Path, project: str) -> list[MistakeEntry]:
    raw = file_path.read_text(encoding="utf-8")
    doc = parse_markdown(raw)
    lines = doc.body.splitlines()
    entries: list[MistakeEntry] = []

    current_header: tuple[str, str, bool] | None = None
    buffer: list[str] = []

    def flush() -> None:
        if not current_header:
            return
        entry_id, title, explicit_cross = current_header
        block = "\n".join(buffer)
        domain_m = META_LINE_RE.search(block)
        sev_m = SEVERITY_RE.search(block)
        rec_m = RECURRENCE_RE.search(block)
        status_m = STATUS_RE.search(block)
        redline_m = REDLINE_RE.search(block)

        entries.append(
            MistakeEntry(
                entry_id=entry_id.strip(),
                title=title.strip(),
                project=project,
                source_file=file_path,
                domain=(domain_m.group(1).strip() if domain_m else "general"),
                severity=(sev_m.group(1).strip() if sev_m else "中"),
                recurrence=(int(rec_m.group(1)) if rec_m else 1),
                status=(status_m.group(1).strip().lower() if status_m else "active"),
                explicit_cross_project=explicit_cross,
                redline=(redline_m.group(1).strip() if redline_m else title.strip()),
            )
        )

    for line in lines:
        m = ENTRY_HEADER_RE.match(line)
        if m:
            flush()
            raw_title = m.group(2)
            explicit_cross = "跨项目互通" in raw_title or "🔁" in raw_title
            clean_title = raw_title.replace("`🔁 跨项目互通`", "").replace("🔁 跨项目互通", "").strip()
            current_header = (m.group(1), clean_title, explicit_cross)
            buffer = []
        elif current_header is not None:
            buffer.append(line)
    flush()
    return entries


def build_indexes(config: HubConfig) -> IndexReport:
    all_entries: list[MistakeEntry] = []
    if config.projects_dir.exists():
        for mistake_file in sorted(config.projects_dir.glob("*/mistakes.md")):
            project = mistake_file.parent.name
            all_entries.extend(parse_mistake_book(mistake_file, project))

    active_entries = [e for e in all_entries if e.status == "active"]

    domain_groups: dict[str, list[MistakeEntry]] = defaultdict(list)
    for entry in active_entries:
        domain_groups[entry.domain].append(entry)

    cross_domains: set[str] = set()
    promotion_candidates: list[str] = []

    for domain, items in sorted(domain_groups.items()):
        projects = sorted({i.project for i in items})
        total_recurrence = sum(i.recurrence for i in items)
        has_explicit = any(i.explicit_cross_project for i in items)
        if len(projects) >= 2 or has_explicit:
            cross_domains.add(domain)
        if total_recurrence >= config.min_recurrence or len(projects) >= config.min_projects:
            promotion_candidates.append(
                f"`{domain}`（涉及项目：{', '.join(projects)}；累计复发：{total_recurrence} 次）"
            )

    # Sort entries for thin redline index: cross-project first, then severity, then recurrence desc
    ranked = sorted(
        active_entries,
        key=lambda e: (
            0 if e.domain in cross_domains else 1,
            SEVERITY_ORDER.get(e.severity, 9),
            -e.recurrence,
            e.entry_id,
        ),
    )

    config.index_dir.mkdir(parents=True, exist_ok=True)

    # 1. Build thin redlines.md with strict line budget (including Frontmatter so sync can publish it directly)
    redlines_header = [
        "---",
        'doc_id: "hub-index-redlines"',
        'title: "跨项目薄红线索引（AI 启动速读）"',
        'project: "_hub"',
        'doc_type: "index-summary"',
        'stage: "active"',
        "sanitized: true",
        'impact: "自动聚合全项目高优防错红线，严格控行供 AI 启动速读"',
        'tags: ["index", "redlines", "cross-project"]',
        'feishu_path: "跨项目总览"',
        "---",
        "",
        "# 跨项目薄红线索引（AI 启动速读）",
        "",
        f"> 自动生成自各项目 `mistakes.md`，严格控行 ≤ {config.max_redlines_lines} 行以防上下文污染。",
        "> 命中标签后请按需查阅对应项目错题本全文。",
        "",
    ]
    footer_lines: list[str] = []
    if promotion_candidates:
        footer_lines = [
            "",
            "## 建议晋升为固定 Skill / Checklist",
            *[f"- {item}" for item in promotion_candidates],
        ]

    budget = max(1, config.max_redlines_lines - len(redlines_header) - len(footer_lines) - 2)
    body_lines: list[str] = []
    seen_domains: set[str] = set()
    truncated = False

    for entry in ranked:
        badge = "🔁" if entry.domain in cross_domains else "•"
        projs = ",".join(sorted({i.project for i in domain_groups[entry.domain]}))
        # Deduplicate same domain in thin index while preserving highest-priority redline
        if entry.domain in seen_domains:
            continue
        line = f"- {badge} [`{entry.domain}` | {entry.severity} | {projs}] {entry.redline}（详见 `{entry.entry_id}`）"
        if len(body_lines) >= budget:
            truncated = True
            break
        body_lines.append(line)
        seen_domains.add(entry.domain)

    if not body_lines:
        body_lines.append("- （暂无 active 状态红线条目）")

    redline_lines = redlines_header + body_lines
    if truncated:
        redline_lines.append("- ⚠️ 已达行数上限，请对旧条目执行剪枝或晋升为 Skill。")
    redline_lines.extend(footer_lines)

    redlines_path = config.index_dir / "redlines.md"
    redlines_path.write_text("\n".join(redline_lines) + "\n", encoding="utf-8")

    # 2. Build cross-project-map.md (highlighted cross-project view, syncable to Feishu)
    map_lines = [
        "---",
        'doc_id: "hub-index-cross-project-map"',
        'title: "跨项目互通错题高亮总表"',
        'project: "_hub"',
        'doc_type: "index-summary"',
        'stage: "active"',
        "sanitized: true",
        'impact: "自动汇总跨项目复发与互通问题并给出 Skill 晋升建议"',
        'tags: ["index", "cross-project", "mistakes"]',
        'feishu_path: "跨项目总览"',
        "---",
        "",
        "# 跨项目互通错题高亮总表",
        "",
        "> 自动聚合所有标记 `🔁 跨项目互通` 或在 ≥2 个项目中同时命中的互通域。",
        "",
        "| 互通域 | 涉及项目 | 累计复发 | 关联条目 | 核心防错红线 | 晋升建议 |",
        "| :--- | :--- | :---: | :--- | :--- | :--- |",
    ]
    for domain in sorted(cross_domains):
        items = domain_groups[domain]
        projects = ", ".join(sorted({i.project for i in items}))
        total_rec = sum(i.recurrence for i in items)
        ids = ", ".join(f"`{i.entry_id}`" for i in items)
        best = sorted(items, key=lambda i: (SEVERITY_ORDER.get(i.severity, 9), -i.recurrence))[0]
        promote = "🚀 建议晋升 Skill" if (total_rec >= config.min_recurrence or len({i.project for i in items}) >= config.min_projects) else "持续观察"
        safe_redline = best.redline.replace("|", "\\|")
        map_lines.append(f"| 🔁 `{domain}` | {projects} | {total_rec} | {ids} | {safe_redline} | {promote} |")

    if not cross_domains:
        map_lines.append("| （暂无跨项目互通条目） | - | - | - | - | - |")

    cross_map_path = config.index_dir / "cross-project-map.md"
    cross_map_path.write_text("\n".join(map_lines) + "\n", encoding="utf-8")

    return IndexReport(
        total_entries=len(all_entries),
        active_entries=len(active_entries),
        cross_project_domains=sorted(cross_domains),
        promotion_candidates=promotion_candidates,
        redlines_path=redlines_path,
        cross_map_path=cross_map_path,
        redlines_line_count=len(redline_lines),
        truncated=truncated,
    )
