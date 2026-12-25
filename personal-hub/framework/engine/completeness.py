from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import HubConfig
from .frontmatter import parse_markdown


TABLE_ROW_RE = re.compile(
    r"^\|\s*(\d{2})\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|$"
)


@dataclass(frozen=True)
class ModuleAssessment:
    no: str
    name: str
    status: str  # 已有 | 部分 | 缺失 | 暂缓
    priority: str  # P0 | P1 | P2
    note: str
    source_line: int = 0


@dataclass(frozen=True)
class ProjectCompleteness:
    project: str
    title: str
    mode: str  # brownfield | greenfield
    target_level: str  # L1 | L2 | L3
    file_path: Path
    modules: list[ModuleAssessment]
    present_count: int
    partial_count: int
    missing_count: int
    skipped_count: int
    p0_gaps: list[ModuleAssessment]
    score_percent: int
    markdown_body: str


def parse_absorption_map(file_path: Path, project: str) -> ProjectCompleteness:
    raw = file_path.read_text(encoding="utf-8")
    doc = parse_markdown(raw)
    modules: list[ModuleAssessment] = []

    raw_lines = raw.splitlines()
    body_start_offset = len(raw_lines) - len(doc.body.splitlines())

    for idx, line in enumerate(doc.body.splitlines(), start=1):
        m = TABLE_ROW_RE.match(line.strip())
        if not m:
            continue
        modules.append(
            ModuleAssessment(
                no=m.group(1).strip(),
                name=m.group(2).strip(),
                status=m.group(3).strip(),
                priority=m.group(4).strip(),
                note=m.group(5).strip(),
                source_line=body_start_offset + idx,
            )
        )

    present = sum(1 for item in modules if item.status == "已有")
    partial = sum(1 for item in modules if item.status == "部分")
    missing = sum(1 for item in modules if item.status == "缺失")
    skipped = sum(1 for item in modules if item.status == "暂缓")
    p0_gaps = [item for item in modules if item.priority == "P0" and item.status != "已有"]

    applicable = max(1, len(modules) - skipped)
    score = round(((present + 0.5 * partial) / applicable) * 100) if modules else 0

    return ProjectCompleteness(
        project=project,
        title=str(doc.meta.get("title") or f"{project} 业务吸收总图"),
        mode=str(doc.meta.get("project_mode") or "brownfield"),
        target_level=str(doc.meta.get("target_level") or "L2"),
        file_path=file_path,
        modules=modules,
        present_count=present,
        partial_count=partial,
        missing_count=missing,
        skipped_count=skipped,
        p0_gaps=p0_gaps,
        score_percent=score,
        markdown_body=doc.body.strip(),
    )


def collect_project_completeness(config: HubConfig) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if not config.projects_dir.exists():
        return results

    for map_file in sorted(config.projects_dir.glob("*/absorption-map.md")):
        project = map_file.parent.name
        parsed = parse_absorption_map(map_file, project)
        results.append(
            {
                "project": parsed.project,
                "title": parsed.title,
                "mode": parsed.mode,
                "target_level": parsed.target_level,
                "file": str(map_file.relative_to(config.vault_root)).replace("\\", "/"),
                "present_count": parsed.present_count,
                "partial_count": parsed.partial_count,
                "missing_count": parsed.missing_count,
                "skipped_count": parsed.skipped_count,
                "score_percent": parsed.score_percent,
                "p0_gaps": [
                    {
                        "no": g.no,
                        "name": g.name,
                        "status": g.status,
                        "note": g.note,
                        "source_line": g.source_line,
                    }
                    for g in parsed.p0_gaps
                ],
                "modules": [
                    {
                        "no": m.no,
                        "name": m.name,
                        "status": m.status,
                        "priority": m.priority,
                        "note": m.note,
                        "source_line": m.source_line,
                    }
                    for m in parsed.modules
                ],
                "markdown_body": parsed.markdown_body,
            }
        )
    return results
