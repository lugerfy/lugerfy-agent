from __future__ import annotations

from pathlib import Path

from engine.config import HubConfig
from .base import BaseCliAdapter, LinkPlanItem, discover_core_skills


class CodexAdapter(BaseCliAdapter):
    """
    Maps standard core SKILL.md assets into a Codex-compatible directory.
    Writes a separate AGENTS.hub.md reference snippet (never overwrites an existing AGENTS.md).
    """

    @property
    def cli_name(self) -> str:
        return "codex"

    def build_plan(self, config: HubConfig, target_root: Path) -> list[LinkPlanItem]:
        items: list[LinkPlanItem] = []
        for skill_md in discover_core_skills(config):
            skill_name = skill_md.parent.name
            items.append(
                LinkPlanItem(
                    cli_name=self.cli_name,
                    source_path=skill_md,
                    target_path=target_root / ".agents" / "skills" / skill_name / "SKILL.md",
                    kind="skill",
                )
            )
        items.append(
            LinkPlanItem(
                cli_name=self.cli_name,
                source_path=config.core_router_path,
                target_path=target_root / "AGENTS.hub.md",
                kind="snippet",
            )
        )
        return items
