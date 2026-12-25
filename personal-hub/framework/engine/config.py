from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def parse_env_file(env_path: Path) -> dict[str, str]:
    """Minimal .env parser using Python stdlib only."""
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


@dataclass(frozen=True)
class HubConfig:
    framework_root: Path
    vault_root: Path
    mode: str
    sink: str
    local_mirror_dir: Path
    enabled_clis: list[str]
    sync_stages: list[str]
    max_redlines_lines: int
    draft_stale_days: int
    min_recurrence: int
    min_projects: int
    future_hooks: dict[str, Any]
    env: dict[str, str]

    @property
    def manifest_path(self) -> Path:
        return self.vault_root / "state" / "sync-manifest.json"

    @property
    def index_dir(self) -> Path:
        return self.vault_root / "index"

    @property
    def projects_dir(self) -> Path:
        return self.vault_root / "projects"

    @property
    def core_skills_dir(self) -> Path:
        return self.framework_root / "core" / "skills"

    @property
    def core_router_path(self) -> Path:
        return self.framework_root / "core" / "router.md"

    @property
    def framework_sanitize_rules_path(self) -> Path:
        return self.framework_root / "config" / "sanitize.rules.json"

    @property
    def private_sanitize_rules_path(self) -> Path:
        return self.vault_root / "config" / "private-sanitize.rules.json"


def load_config(framework_root: Path | None = None, config_override: dict[str, Any] | None = None) -> HubConfig:
    root = (framework_root or Path(__file__).resolve().parent.parent).resolve()
    cfg_path = root / "config" / "hub.config.json"
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    if config_override:
        raw.update(config_override)

    file_env = parse_env_file(root / ".env")
    merged_env = {**file_env, **os.environ}

    override_vault = config_override.get("vault_path") if config_override else None
    vault_spec = override_vault or merged_env.get("HUB_VAULT_PATH") or raw.get("vault_path", "../vault")
    vault_root = Path(vault_spec)
    if not vault_root.is_absolute():
        vault_root = (root / vault_root).resolve()

    mirror_spec = raw.get("local_mirror_dir", "../vault/.local-feishu-mirror")
    mirror_dir = Path(mirror_spec)
    if not mirror_dir.is_absolute():
        mirror_dir = (root / mirror_dir).resolve()

    promo = raw.get("promotion_threshold", {})
    return HubConfig(
        framework_root=root,
        vault_root=vault_root,
        mode=str(raw.get("mode", "passive-intake")),
        sink=str(raw.get("sink", "local-mirror")),
        local_mirror_dir=mirror_dir,
        enabled_clis=list(raw.get("enabled_clis", ["antigravity", "codex", "workbuddy"])),
        sync_stages=list(raw.get("sync_stages", ["milestone", "active"])),
        max_redlines_lines=int(raw.get("max_redlines_lines", 80)),
        draft_stale_days=int(raw.get("draft_stale_days", 14)),
        min_recurrence=int(promo.get("min_recurrence", 2)),
        min_projects=int(promo.get("min_projects", 2)),
        future_hooks=dict(raw.get("future_hooks", {})),
        env=merged_env,
    )
