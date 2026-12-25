from __future__ import annotations

from pathlib import Path

from engine.config import HubConfig
from .base import BaseCliAdapter, LinkPlanItem, discover_core_skills


class AntigravityAdapter(BaseCliAdapter):
    """Maps standard core SKILL.md assets into an Antigravity skills bundle directory."""

    @property
    def cli_name(self) -> str:
        return "antigravity"

    def build_plan(self, config: HubConfig, target_root: Path) -> list[LinkPlanItem]:
        items: list[LinkPlanItem] = []
        for skill_md in discover_core_skills(config):
            skill_name = skill_md.parent.name
            items.append(
                LinkPlanItem(
                    cli_name=self.cli_name,
                    source_path=skill_md,
                    target_path=target_root / "skills" / skill_name / "SKILL.md",
                    kind="skill",
                )
            )
        if config.core_router_path.exists():
            items.append(
                LinkPlanItem(
                    cli_name=self.cli_name,
                    source_path=config.core_router_path,
                    target_path=target_root / "hub-router.md",
                    kind="router",
                )
            )
        redlines = config.index_dir / "redlines.md"
        if redlines.exists():
            items.append(
                LinkPlanItem(
                    cli_name=self.cli_name,
                    source_path=redlines,
                    target_path=target_root / "hub-redlines.md",
                    kind="redlines",
                )
            )
        return items
