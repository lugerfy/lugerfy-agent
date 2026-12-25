from __future__ import annotations

import glob
import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import HubConfig
from .frontmatter import parse_markdown, render_markdown


VALID_DOC_TYPES = {"milestone", "architecture", "mistake-book", "decision-adr", "skill-doc"}
VALID_STAGES = {"draft", "milestone", "active"}


@dataclass(frozen=True)
class IntakeResult:
    source_path: Path
    target_path: Path
    doc_id: str
    stage: str
    updated_existing: bool


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+", "-", value.strip()).strip("-").lower()
    return slug or "untitled"


def _infer_title(body: str, fallback: str) -> str:
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return fallback


def _resolve_target_path(config: HubConfig, project: str, doc_type: str, slug: str) -> Path:
    proj_dir = config.projects_dir / project
    if doc_type == "mistake-book":
        return proj_dir / "mistakes.md"
    if doc_type == "architecture":
        return proj_dir / "overview.md"
    if doc_type == "decision-adr":
        return proj_dir / "decisions.md"
    if doc_type == "skill-doc":
        return config.vault_root / "skill-drafts" / f"{slug}.md"
    return proj_dir / "milestones" / f"{slug}.md"


def intake_markdown(
    config: HubConfig,
    source_path: Path,
    project: str,
    doc_type: str = "milestone",
    stage: str = "draft",
    doc_id: str | None = None,
    title: str | None = None,
    impact: str = "",
    tags: list[str] | None = None,
    sanitized: bool | None = None,
    feishu_path: str | None = None,
) -> IntakeResult:
    """
    Passive Intake Interface:
    Strictly READS source_path from any external business workspace and writes a normalized copy
    into vault/. Never modifies, writes to, or hooks into the source business workspace.
    """
    if doc_type not in VALID_DOC_TYPES:
        raise ValueError(f"Unsupported doc_type '{doc_type}'. Expected one of {sorted(VALID_DOC_TYPES)}")
    if stage not in VALID_STAGES:
        raise ValueError(f"Unsupported stage '{stage}'. Expected one of {sorted(VALID_STAGES)}")

    src = source_path.resolve()
    if not src.exists() or not src.is_file():
        raise FileNotFoundError(f"Source markdown file not found: {src}")

    raw_text = src.read_text(encoding="utf-8")
    parsed = parse_markdown(raw_text)
    meta = dict(parsed.meta)

    project_slug = _slugify(project)
    file_slug = _slugify(doc_id or src.stem)
    target_path = _resolve_target_path(config, project_slug, doc_type, file_slug)
    existed = target_path.exists()

    final_doc_id = doc_id or str(meta.get("doc_id") or f"{project_slug}-{doc_type}-{file_slug}")
    final_title = title or str(meta.get("title") or _infer_title(parsed.body, src.stem))
    final_tags = tags if tags is not None else list(meta.get("tags", []))
    if project_slug not in final_tags:
        final_tags.append(project_slug)

    default_feishu_path = (
        f"项目沉淀/{project_slug.capitalize()}/阶段里程碑"
        if doc_type == "milestone"
        else f"项目沉淀/{project_slug.capitalize()}"
    )

    meta["doc_id"] = final_doc_id
    meta["title"] = final_title
    meta["project"] = project_slug
    meta["doc_type"] = doc_type
    meta["stage"] = stage
    meta["sanitized"] = sanitized if sanitized is not None else bool(meta.get("sanitized", False))
    meta["impact"] = impact or str(meta.get("impact", ""))
    meta["tags"] = final_tags
    meta["feishu_path"] = feishu_path or str(meta.get("feishu_path") or default_feishu_path)

    rendered = render_markdown(meta, parsed.body)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(rendered, encoding="utf-8")

    return IntakeResult(
        source_path=src,
        target_path=target_path,
        doc_id=final_doc_id,
        stage=stage,
        updated_existing=existed,
    )


@dataclass(frozen=True)
class BatchDraftReport:
    processed: list[IntakeResult]
    skipped_unchanged: list[Path]
    errors: list[str]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def intake_inbox(config: HubConfig, default_project: str = "general") -> BatchDraftReport:
    """
    Batch-ingest markdown files dropped into vault/inbox/ as stage='draft'.
    Supports project detection via Frontmatter `project:` or filename prefix `<project>__<slug>.md`.
    Moves processed files into vault/inbox/_processed/ so inbox stays clean.
    """
    inbox_dir = config.vault_root / "inbox"
    processed_dir = inbox_dir / "_processed"
    results: list[IntakeResult] = []
    errors: list[str] = []

    if not inbox_dir.exists():
        return BatchDraftReport(processed=[], skipped_unchanged=[], errors=[])

    for md_file in sorted(inbox_dir.glob("*.md")):
        if md_file.name.lower() == "readme.md":
            continue
        try:
            parsed = parse_markdown(md_file.read_text(encoding="utf-8"))
            project = str(parsed.meta.get("project") or "").strip()
            stem = md_file.stem
            if not project and "__" in stem:
                project, stem = stem.split("__", 1)
            project = project or default_project
            doc_type = str(parsed.meta.get("doc_type") or "milestone")
            if doc_type not in VALID_DOC_TYPES:
                doc_type = "milestone"

            res = intake_markdown(
                config=config,
                source_path=md_file,
                project=project,
                doc_type=doc_type,
                stage="draft",
                doc_id=str(parsed.meta.get("doc_id") or f"{_slugify(project)}-{doc_type}-{_slugify(stem)}"),
            )
            results.append(res)
            processed_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(md_file), str(processed_dir / md_file.name))
        except Exception as exc:
            errors.append(f"{md_file.name}: {exc}")

    return BatchDraftReport(processed=results, skipped_unchanged=[], errors=errors)


def pull_registered_drafts(config: HubConfig) -> BatchDraftReport:
    """
    Read-only draft puller based on vault/config/watch-sources.json.
    Never modifies external business workspaces; only pulls changed markdown into vault as stage='draft'.
    """
    watch_cfg_path = config.vault_root / "config" / "watch-sources.json"
    state_path = config.vault_root / "state" / "draft-pull-state.json"

    if not watch_cfg_path.exists():
        return BatchDraftReport(processed=[], skipped_unchanged=[], errors=[])

    raw_cfg = json.loads(watch_cfg_path.read_text(encoding="utf-8"))
    sources: list[dict[str, Any]] = list(raw_cfg.get("sources", []))

    if state_path.exists():
        state: dict[str, Any] = json.loads(state_path.read_text(encoding="utf-8"))
    else:
        state = {"files": {}}
    file_hashes: dict[str, Any] = state.setdefault("files", {})

    processed: list[IntakeResult] = []
    skipped: list[Path] = []
    errors: list[str] = []

    for rule in sources:
        if not rule.get("enabled", False):
            continue
        pattern = str(rule.get("glob", "")).strip()
        project = str(rule.get("project", "general")).strip()
        doc_type = str(rule.get("doc_type", "milestone")).strip()
        default_tags = list(rule.get("default_tags", []))
        if not pattern:
            continue

        matched_paths = sorted(Path(p).resolve() for p in glob.glob(pattern, recursive=True) if Path(p).is_file())
        for src in matched_paths:
            key = str(src)
            try:
                digest = _sha256_file(src)
                prev = file_hashes.get(key)
                if prev and prev.get("sha256") == digest:
                    skipped.append(src)
                    continue

                res = intake_markdown(
                    config=config,
                    source_path=src,
                    project=project,
                    doc_type=doc_type if doc_type in VALID_DOC_TYPES else "milestone",
                    stage="draft",
                    tags=default_tags or None,
                )
                processed.append(res)
                file_hashes[key] = {
                    "sha256": digest,
                    "doc_id": res.doc_id,
                    "pulled_at": datetime.now(timezone.utc).isoformat(),
                }
            except Exception as exc:
                errors.append(f"{src}: {exc}")

    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return BatchDraftReport(processed=processed, skipped_unchanged=skipped, errors=errors)
