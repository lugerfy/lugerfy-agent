from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class SyncPayload:
    doc_id: str
    title: str
    project: str
    doc_type: str
    impact: str
    tags: list[str]
    feishu_path: str
    markdown_body: str
    full_markdown: str


@dataclass(frozen=True)
class SinkResult:
    remote_id: str
    remote_url: str


class BaseSink(ABC):
    """Abstract storage sink interface so Feishu can be swapped with local/Notion/Obsidian."""

    @property
    @abstractmethod
    def name(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def verify(self) -> tuple[bool, str]:
        raise NotImplementedError

    @abstractmethod
    def create(self, payload: SyncPayload, parent_node_override: str | None = None) -> SinkResult:
        raise NotImplementedError

    @abstractmethod
    def update(self, remote_id: str, payload: SyncPayload) -> SinkResult:
        raise NotImplementedError

    def ensure_folder_path(self, feishu_path: str, folder_cache: dict[str, str]) -> str | None:
        """Optional hierarchical folder resolver; returns parent node token if supported."""
        return None

    def record_metadata(self, payload: SyncPayload, result: SinkResult) -> None:
        """Optional hook for writing metadata into Feishu Bitable or an external ledger."""
        return None
