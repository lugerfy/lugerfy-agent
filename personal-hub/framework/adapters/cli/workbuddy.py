from __future__ import annotations

from pathlib import Path

from engine.config import HubConfig
from .base import BaseCliAdapter, LinkPlanItem, discover_core_skills


class WorkBuddyAdapter(BaseCliAdapter):
    """Maps standard core SKILL.md assets into flat Markdown templates for WorkBuddy."""

    @property
    def cli_name(self) -> str:
        return "workbuddy"

    def build_plan(self, config: HubConfig, target_root: Path) -> list[LinkPlanItem]:
        items: list[LinkPlanItem] = []
        for skill_md in discover_core_skills(config):
            skill_name = skill_md.parent.name
            items.append(
                LinkPlanItem(
                    cli_name=self.cli_name,
                    source_path=skill_md,
                    target_path=target_root / "templates" / f"{skill_name}.md",
                    kind="skill",
                )
            )
        redlines = config.index_dir / "redlines.md"
        if redlines.exists():
            items.append(
                LinkPlanItem(
                    cli_name=self.cli_name,
                    source_path=redlines,
                    target_path=target_root / "templates" / "_redlines.md",
                    kind="redlines",
                )
            )
        return items
