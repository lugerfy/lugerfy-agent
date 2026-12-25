from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class SyncManifest:
    """Tracks doc_id -> content_hash & remote sink token for idempotent create/update/skip."""

    def __init__(self, path: Path, data: dict[str, Any]) -> None:
        self.path = path
        self.data = data

    @classmethod
    def load(cls, path: Path) -> "SyncManifest":
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            data = {"schema_version": 1, "folders": {}, "docs": {}}
        data.setdefault("schema_version", 1)
        data.setdefault("folders", {})
        data.setdefault("docs", {})
        return cls(path=path, data=data)

    def get_folder_cache(self, sink_name: str) -> dict[str, str]:
        return self.data["folders"].setdefault(sink_name, {})

    def get(self, doc_id: str) -> dict[str, Any] | None:
        return self.data["docs"].get(doc_id)

    def upsert(
        self,
        doc_id: str,
        source_relpath: str,
        project: str,
        doc_type: str,
        title: str,
        impact: str,
        tags: list[str],
        content_hash: str,
        sink_name: str,
        remote_id: str,
        remote_url: str,
    ) -> None:
        self.data["docs"][doc_id] = {
            "source_relpath": source_relpath,
            "project": project,
            "doc_type": doc_type,
            "title": title,
            "impact": impact,
            "tags": tags,
            "content_hash": content_hash,
            "sink": sink_name,
            "remote_id": remote_id,
            "remote_url": remote_url,
            "last_synced_at": datetime.now(timezone.utc).isoformat(),
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
