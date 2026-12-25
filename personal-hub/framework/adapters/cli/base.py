from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from engine.config import HubConfig


@dataclass(frozen=True)
class LinkPlanItem:
    cli_name: str
    source_path: Path
    target_path: Path
    kind: str  # skill | router | redlines | snippet


def discover_core_skills(config: HubConfig) -> list[Path]:
    if not config.core_skills_dir.exists():
        return []
    return sorted(config.core_skills_dir.rglob("SKILL.md"))


class BaseCliAdapter(ABC):
    """
    Decoupled CLI adapter.
    IMPORTANT: Strictly opt-in. Defaults to dry-run preview and only writes into an explicit
    user-supplied target directory when apply=True. Never mutates active business workspaces.
    """

    @property
    @abstractmethod
    def cli_name(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def build_plan(self, config: HubConfig, target_root: Path) -> list[LinkPlanItem]:
        raise NotImplementedError

    def apply(self, config: HubConfig, target_root: Path, dry_run: bool = True) -> list[LinkPlanItem]:
        plan = self.build_plan(config, target_root.resolve())
        if dry_run:
            return plan

        for item in plan:
            item.target_path.parent.mkdir(parents=True, exist_ok=True)
            if item.kind == "snippet":
                item.target_path.write_text(self._render_snippet(config), encoding="utf-8")
            else:
                item.target_path.write_text(item.source_path.read_text(encoding="utf-8"), encoding="utf-8")
        return plan

    def _render_snippet(self, config: HubConfig) -> str:
        return (
            "# Personal Hub Reference Snippet\n\n"
            f"- Skill Router: `{config.core_router_path}`\n"
            f"- Thin Redlines Index: `{config.index_dir / 'redlines.md'}`\n"
        )
