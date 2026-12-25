from __future__ import annotations

import json
import re
from pathlib import Path

from .base import BaseSink, SinkResult, SyncPayload


def _safe_segment(text: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", text.strip())
    return cleaned or "default"


class LocalMirrorSink(BaseSink):
    """
    Offline/local mirror sink that simulates Feishu Wiki directory & idempotent one-doc-one-mapping.
    Ideal for zero-credential verification, offline usage, or sharing with non-Feishu users.
    """

    def __init__(self, mirror_dir: Path) -> None:
        self.mirror_dir = mirror_dir.resolve()
        self._id_map_path = self.mirror_dir / "_remote_index.json"

    @property
    def name(self) -> str:
        return "local-mirror"

    def verify(self) -> tuple[bool, str]:
        return True, f"本地镜像 Sink 就绪（离线演练模式）：{self.mirror_dir}"

    def _load_map(self) -> dict[str, str]:
        if self._id_map_path.exists():
            return json.loads(self._id_map_path.read_text(encoding="utf-8"))
        return {}

    def _save_map(self, mapping: dict[str, str]) -> None:
        self._id_map_path.parent.mkdir(parents=True, exist_ok=True)
        self._id_map_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def _target_for(self, payload: SyncPayload) -> Path:
        parts = [_safe_segment(p) for p in payload.feishu_path.replace("\\", "/").split("/") if p.strip()]
        folder = self.mirror_dir.joinpath(*parts) if parts else self.mirror_dir
        return folder / f"{_safe_segment(payload.doc_id)}.md"

    def create(self, payload: SyncPayload, parent_node_override: str | None = None) -> SinkResult:
        target = self._target_for(payload)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload.full_markdown, encoding="utf-8")

        remote_id = f"local://{payload.doc_id}"
        mapping = self._load_map()
        mapping[remote_id] = str(target)
        self._save_map(mapping)
        return SinkResult(remote_id=remote_id, remote_url=target.as_uri())

    def update(self, remote_id: str, payload: SyncPayload) -> SinkResult:
        mapping = self._load_map()
        existing_str = mapping.get(remote_id)
        target = Path(existing_str) if existing_str else self._target_for(payload)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload.full_markdown, encoding="utf-8")
        mapping[remote_id] = str(target)
        self._save_map(mapping)
        return SinkResult(remote_id=remote_id, remote_url=target.as_uri())
