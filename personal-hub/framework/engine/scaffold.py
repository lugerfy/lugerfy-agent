from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .config import HubConfig


@dataclass(frozen=True)
class ScaffoldResult:
    target_dir: Path
    created_files: list[Path]
    skipped_files: list[Path]


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip()).strip("-").lower()
    return slug or "project"


def init_project(
    config: HubConfig,
    project_name: str,
    display_name: str | None = None,
    force: bool = False,
) -> ScaffoldResult:
    """One-command initializer for a new project workspace inside vault/projects/<slug>/."""
    slug = _slugify(project_name)
    display = display_name or project_name.strip() or slug.capitalize()
    proj_dir = config.projects_dir / slug
    milestones_dir = proj_dir / "milestones"
    modules_dir = proj_dir / "modules"
    milestones_dir.mkdir(parents=True, exist_ok=True)
    modules_dir.mkdir(parents=True, exist_ok=True)

    today = date.today().isoformat()
    upper_slug = slug.upper()

    absorption_tpl = config.framework_root / "core" / "templates" / "absorption-map.md"
    if absorption_tpl.exists():
        absorption_content = (
            absorption_tpl.read_text(encoding="utf-8")
            .replace("<project>", slug)
            .replace("<Project>", display)
        )
    else:
        absorption_content = f'---\ndoc_id: "{slug}-absorption-map"\nproject: "{slug}"\nstage: "draft"\nsanitized: true\n---\n\n# {display} 业务吸收总图\n'

    files_to_create: dict[Path, str] = {
        proj_dir / "absorption-map.md": absorption_content,
        proj_dir / "overview.md": (
            f'---\n'
            f'doc_id: "{slug}-overview"\n'
            f'title: "{display} 项目脱敏领域框架总览"\n'
            f'project: "{slug}"\n'
            f'doc_type: "architecture"\n'
            f'stage: "draft"\n'
            f'sanitized: true\n'
            f'impact: "建立 {display} 业务抽象模型与核心模块边界总览"\n'
            f'tags: ["{slug}", "architecture"]\n'
            f'feishu_path: "项目沉淀/{display}"\n'
            f'---\n\n'
            f'# {display} 项目脱敏领域框架总览\n\n'
            f'> 初始状态为 `draft`（不推飞书）；定稿后改为 `active` 再执行 `sync`。\n\n'
            f'## 1. 核心主线与模块边界\n- 待补充\n\n'
            f'## 2. 关键领域口径（已脱敏）\n- 待补充\n'
        ),
        proj_dir / "decisions.md": (
            f'---\n'
            f'doc_id: "{slug}-decisions"\n'
            f'title: "{display} 轻量架构与业务决策记录（Mini-ADR）"\n'
            f'project: "{slug}"\n'
            f'doc_type: "decision-adr"\n'
            f'stage: "draft"\n'
            f'sanitized: true\n'
            f'impact: "沉淀 {display} 关键技术与业务取舍及推翻前提"\n'
            f'tags: ["{slug}", "adr"]\n'
            f'feishu_path: "项目沉淀/{display}"\n'
            f'---\n\n'
            f'# {display} 轻量决策记录（Mini-ADR）\n\n'
            f'## [ADR-{upper_slug}-001] 初始架构边界取舍\n'
            f'- **日期**：{today} | **状态**：draft\n'
            f'- **背景与约束**：待补充\n'
            f'- **备选方案**：A. ... / B. ...\n'
            f'- **最终取舍与理由**：待补充\n'
            f'- **推翻前提**：待补充\n'
        ),
        proj_dir / "mistakes.md": (
            f'---\n'
            f'doc_id: "{slug}-mistakes"\n'
            f'title: "{display} 项目错题本"\n'
            f'project: "{slug}"\n'
            f'doc_type: "mistake-book"\n'
            f'stage: "draft"\n'
            f'sanitized: true\n'
            f'impact: "沉淀 {display} 高频踩坑并转化为跨项目防错红线"\n'
            f'tags: ["{slug}", "mistakes"]\n'
            f'feishu_path: "项目沉淀/{display}"\n'
            f'---\n\n'
            f'# {display} 项目错题本\n\n'
            f'> 录入真实错题后，将 Frontmatter 的 `stage` 改为 `active` 并运行 `python cli.py sync --project {slug}`。\n'
        ),
    }

    created: list[Path] = []
    skipped: list[Path] = []
    for path, content in files_to_create.items():
        if path.exists() and not force:
            skipped.append(path)
            continue
        path.write_text(content, encoding="utf-8")
        created.append(path)

    return ScaffoldResult(target_dir=proj_dir, created_files=created, skipped_files=skipped)


def init_vault(target_dir: Path, owner_name: str, force: bool = False) -> ScaffoldResult:
    """One-command initializer for a clean private vault for a new person/owner."""
    root = target_dir.resolve()
    for sub in ("config", "inbox", "projects", "index", "state", "skill-drafts"):
        (root / sub).mkdir(parents=True, exist_ok=True)

    today = date.today().isoformat()
    files_to_create: dict[Path, str] = {
        root / ".gitignore": ".local-feishu-mirror/\n.cli-preview/\n*.tmp\n",
        root / "vault.meta.json": json.dumps(
            {
                "owner": owner_name,
                "created_at": today,
                "schema_version": 1,
                "isolation_mode": "private-vault",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        root / "config" / "private-sanitize.rules.json": json.dumps(
            {
                "description": f"{owner_name} 私有脱敏黑名单（绝不提交到可公开分享的 framework 仓）",
                "regex_rules": [],
                "forbidden_keywords": ["REPLACE_WITH_INTERNAL_DOMAIN_OR_CLIENT_NAME"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        root / "config" / "watch-sources.json": json.dumps(
            {
                "description": "只读外部业务文档登记簿（绝不写回业务区；拉取后统一落为 draft 草稿，不自动推飞书）",
                "sources": [],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        root / "inbox" / "README.md": (
            "# Passive Inbox（被动投递箱）\n\n"
            "将外部业务工作区产出的脱敏 `.md` 复制到此目录，运行 `python cli.py intake-inbox` 即可批量收纳为 `stage: draft`。\n"
            "提示：文件名使用 `<project>__<doc-name>.md`（或文档内带 `project:` Frontmatter）可自动归类到对应项目。\n"
        ),
        root / "state" / "sync-manifest.json": json.dumps(
            {"schema_version": 1, "folders": {}, "docs": {}}, ensure_ascii=False, indent=2
        )
        + "\n",
    }

    created: list[Path] = []
    skipped: list[Path] = []
    for path, content in files_to_create.items():
        if path.exists() and not force:
            skipped.append(path)
            continue
        path.write_text(content, encoding="utf-8")
        created.append(path)

    return ScaffoldResult(target_dir=root, created_files=created, skipped_files=skipped)
