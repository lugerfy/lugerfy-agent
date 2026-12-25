from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from adapters.sinks.base import BaseSink, SyncPayload
from .config import HubConfig
from .frontmatter import parse_markdown
from .indexer import IndexReport, build_indexes
from .manifest import SyncManifest
from .sanitizer import SanitizerGate, SanitizeViolation


@dataclass
class DocSyncItem:
    doc_id: str
    file_path: Path
    action: str  # CREATED | UPDATED | SKIPPED_DRAFT | SKIPPED_UNCHANGED | BLOCKED
    remote_id: str = ""
    remote_url: str = ""
    violations: list[SanitizeViolation] = field(default_factory=list)


@dataclass
class SyncSummary:
    items: list[DocSyncItem]
    index_report: IndexReport
    blocked_count: int


def discover_project_docs(config: HubConfig, project_filter: str | None = None) -> list[Path]:
    if not config.projects_dir.exists():
        return []
    if project_filter:
        root = config.projects_dir / project_filter
        if not root.exists():
            return []
        return sorted(root.rglob("*.md"))
    return sorted(config.projects_dir.rglob("*.md"))


def discover_syncable_index_docs(config: HubConfig) -> list[Path]:
    candidates = [
        config.index_dir / "redlines.md",
        config.index_dir / "cross-project-map.md",
    ]
    return [p for p in candidates if p.exists()]


def run_sync(
    config: HubConfig,
    sink: BaseSink,
    project_filter: str | None = None,
    doc_id_filter: str | None = None,
    dry_run: bool = False,
    include_indexes: bool = True,
) -> SyncSummary:
    index_report = build_indexes(config)
    sanitizer = SanitizerGate.from_config(config)
    manifest = SyncManifest.load(config.manifest_path)
    folder_cache = manifest.get_folder_cache(sink.name)

    doc_paths = discover_project_docs(config, project_filter=project_filter)
    if include_indexes and not project_filter:
        doc_paths.extend(discover_syncable_index_docs(config))
    items: list[DocSyncItem] = []
    blocked = 0

    for path in doc_paths:
        raw = path.read_text(encoding="utf-8")
        doc = parse_markdown(raw)
        doc_id = str(doc.meta.get("doc_id") or path.stem)
        if doc_id_filter and doc_id != doc_id_filter:
            continue

        stage = str(doc.meta.get("stage", "draft"))
        if stage not in config.sync_stages:
            items.append(DocSyncItem(doc_id=doc_id, file_path=path, action="SKIPPED_DRAFT"))
            continue

        violations = sanitizer.check_document(path, doc)
        if violations:
            blocked += 1
            items.append(
                DocSyncItem(
                    doc_id=doc_id,
                    file_path=path,
                    action="BLOCKED",
                    violations=violations,
                )
            )
            continue

        content_hash = doc.content_hash()
        existing = manifest.get(doc_id)
        if existing and existing.get("sink") == sink.name and existing.get("content_hash") == content_hash:
            items.append(
                DocSyncItem(
                    doc_id=doc_id,
                    file_path=path,
                    action="SKIPPED_UNCHANGED",
                    remote_id=str(existing.get("remote_id", "")),
                    remote_url=str(existing.get("remote_url", "")),
                )
            )
            continue

        payload = SyncPayload(
            doc_id=doc_id,
            title=str(doc.meta.get("title") or path.stem),
            project=str(doc.meta.get("project") or path.parent.name),
            doc_type=str(doc.meta.get("doc_type") or "milestone"),
            impact=str(doc.meta.get("impact") or ""),
            tags=list(doc.meta.get("tags", [])),
            feishu_path=str(doc.meta.get("feishu_path") or f"项目沉淀/{doc.meta.get('project', 'general')}"),
            markdown_body=doc.body,
            full_markdown=raw,
        )

        if dry_run:
            action = "UPDATED" if (existing and existing.get("sink") == sink.name) else "CREATED"
            items.append(DocSyncItem(doc_id=doc_id, file_path=path, action=f"DRY_RUN_{action}"))
            continue

        if existing and existing.get("sink") == sink.name and existing.get("remote_id"):
            res = sink.update(str(existing["remote_id"]), payload)
            action = "UPDATED"
        else:
            parent_override = sink.ensure_folder_path(payload.feishu_path, folder_cache)
            res = sink.create(payload, parent_node_override=parent_override)
            action = "CREATED"

        if config.future_hooks.get("bitable_ledger_enabled"):
            sink.record_metadata(payload, res)

        try:
            relpath = str(path.resolve().relative_to(config.vault_root.resolve())).replace("\\", "/")
        except ValueError:
            relpath = str(path)

        manifest.upsert(
            doc_id=doc_id,
            source_relpath=relpath,
            project=payload.project,
            doc_type=payload.doc_type,
            title=payload.title,
            impact=payload.impact,
            tags=payload.tags,
            content_hash=content_hash,
            sink_name=sink.name,
            remote_id=res.remote_id,
            remote_url=res.remote_url,
        )
        items.append(
            DocSyncItem(
                doc_id=doc_id,
                file_path=path,
                action=action,
                remote_id=res.remote_id,
                remote_url=res.remote_url,
            )
        )

    if not dry_run:
        manifest.save()

    return SyncSummary(items=items, index_report=index_report, blocked_count=blocked)
