from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .completeness import parse_absorption_map
from .config import HubConfig


_GAP_TASKS_LOCK = threading.RLock()
ACTIVE_TASK_STATUSES = {"open"}
REQUIRED_RECORD_STR_FIELDS = ("task_id", "project", "module_no", "status")


class GapTasksStoreError(RuntimeError):
    """Raised when vault/state/gap-tasks.json is corrupted or unreadable (original file preserved)."""

    def __init__(self, path: Path, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(f"待办存储文件损坏或不可读（{path.name}）：{reason}")


class AmbiguousTaskIdError(ValueError):
    """Raised when a legacy lookup by bare task_id matches multiple distinct projects."""


def gap_tasks_state_path(config: HubConfig) -> Path:
    return config.vault_root / "state" / "gap-tasks.json"


def normalize_module_no(module_no: str) -> str:
    cleaned = str(module_no or "").strip()
    if cleaned.isdigit() and len(cleaned) == 1:
        return cleaned.zfill(2)
    return cleaned


def resolve_canonical_project(config: HubConfig, project: str, must_exist: bool = False) -> str:
    """
    Resolve a project identifier to its actual canonical directory name under vault/projects/.
    Handles Windows case-insensitive filesystem aliases (e.g. 'ITALY' -> 'italy') while keeping
    distinct sibling directories (e.g. 'demo-a' vs 'demo_a') completely separate.
    """
    raw = str(project or "").strip()
    if not raw or raw in {".", ".."} or "/" in raw or "\\" in raw:
        raise ValueError("非法的项目标识。")

    projects_dir = config.projects_dir
    if projects_dir.exists():
        # 1. Exact case-sensitive match wins immediately
        exact = projects_dir / raw
        for child in projects_dir.iterdir():
            if child.is_dir() and child.name == raw:
                return child.name

        # 2. Filesystem-equivalent directory match (handles Windows case-insensitive aliases)
        if exact.exists() and exact.is_dir():
            for child in projects_dir.iterdir():
                if child.is_dir():
                    try:
                        if os.path.samefile(child, exact):
                            return child.name
                    except OSError:
                        continue

        # 3. Fallback case-insensitive match when exact path doesn't resolve directly
        lowered = raw.lower()
        for child in sorted(projects_dir.iterdir(), key=lambda p: p.name):
            if child.is_dir() and child.name.lower() == lowered:
                return child.name

    if must_exist:
        raise FileNotFoundError(f"未找到项目 `{raw}` 目录（projects/{raw}）。")
    return raw


def make_gap_key(project: str, module_no: str) -> str:
    proj = str(project or "").strip()
    mod = normalize_module_no(module_no)
    if not proj or not mod:
        raise ValueError("项目标识和模块编号不能为空。")
    return f"{proj}::{mod}"


def _make_task_id(canonical_project: str, module_no: str) -> str:
    """
    Generate a deterministic, human-readable, collision-free task_id.
    Includes a 6-char SHA-256 fingerprint of the canonical project name so projects like
    'demo-a' and 'demo_a' never collide even after alphanumeric sanitization.
    """
    proj_token = re.sub(r"[^A-Z0-9]+", "-", canonical_project.upper()).strip("-") or "PROJ"
    fingerprint = hashlib.sha256(canonical_project.encode("utf-8")).hexdigest().upper()[:6]
    return f"GT-{proj_token}-{fingerprint}-{normalize_module_no(module_no)}"


def _validate_store_structure(path: Path, data: Any) -> dict[str, Any]:
    """
    Validate top-level store schema and every persisted task record's required structure.
    Compatible with both legacy valid records and current records, while rejecting null/corrupt
    entries so callers never silently skip or overwrite damaged files.
    """
    if not isinstance(data, dict) or "tasks" not in data or not isinstance(data["tasks"], dict):
        raise GapTasksStoreError(path, "JSON 根对象或 tasks 字段结构无效")

    for rec_key, rec_val in data["tasks"].items():
        if not isinstance(rec_key, str) or not rec_key.strip():
            raise GapTasksStoreError(path, "存在无效的空任务键名")
        if not isinstance(rec_val, dict):
            raise GapTasksStoreError(path, f"任务记录 `{rec_key}` 不是有效对象（当前类型：{type(rec_val).__name__}）")
        for field in REQUIRED_RECORD_STR_FIELDS:
            val = rec_val.get(field)
            if not isinstance(val, str) or not val.strip():
                raise GapTasksStoreError(path, f"任务记录 `{rec_key}` 缺少必填字符串字段 `{field}`")
        if "gap_key" in rec_val and (not isinstance(rec_val["gap_key"], str) or not rec_val["gap_key"].strip()):
            raise GapTasksStoreError(path, f"任务记录 `{rec_key}` 的 `gap_key` 字段无效")
        if "source_file" in rec_val and not isinstance(rec_val["source_file"], str):
            raise GapTasksStoreError(path, f"任务记录 `{rec_key}` 的 `source_file` 字段无效")
        for ts_field in ("created_at", "updated_at"):
            if ts_field in rec_val and not isinstance(rec_val[ts_field], str):
                raise GapTasksStoreError(
                    path,
                    f"任务记录 `{rec_key}` 的 `{ts_field}` 字段必须为字符串（当前类型：{type(rec_val[ts_field]).__name__}）",
                )

    data.setdefault("schema_version", 1)
    return data


def load_gap_tasks_store(config: HubConfig) -> dict[str, Any]:
    """
    Read-only load of vault/state/gap-tasks.json (never creates or overwrites file on read).
    Raises GapTasksStoreError if file cannot be read/decoded or fails structural validation.
    """
    path = gap_tasks_state_path(config)
    if not path.exists():
        return {"schema_version": 1, "tasks": {}}
    try:
        raw_text = path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GapTasksStoreError(path, str(exc)) from exc

    return _validate_store_structure(path, data)


def _save_gap_tasks_store_atomic(config: HubConfig, data: dict[str, Any]) -> None:
    """Atomic JSON persistence: write temp file in same directory, fsync, then os.replace."""
    path = gap_tasks_state_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        fd, raw_tmp = tempfile.mkstemp(prefix=".gap-tasks-", suffix=".tmp", dir=str(path.parent))
        tmp_path = Path(raw_tmp)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp_path), str(path))
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def list_gap_tasks(config: HubConfig, project: str | None = None) -> list[dict[str, Any]]:
    """Return persisted gap tasks sorted by created_at desc (read-only)."""
    with _GAP_TASKS_LOCK:
        store = load_gap_tasks_store(config)
        items = [dict(v) for v in store.get("tasks", {}).values() if isinstance(v, dict)]
    if project:
        target_proj = resolve_canonical_project(config, project, must_exist=False)
        items = [t for t in items if t.get("project") == target_proj]
    items.sort(key=lambda t: (str(t.get("created_at") or ""), str(t.get("task_id") or "")), reverse=True)
    return items


def list_gap_tasks_safe(config: HubConfig, project: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """
    Degraded-mode safe loader for UI state snapshot:
    Never throws on corrupted gap-tasks.json and never overwrites the original file.
    Returns (tasks, error_dict_or_none).
    """
    try:
        return list_gap_tasks(config, project=project), None
    except GapTasksStoreError as exc:
        rel_path = "state/gap-tasks.json"
        try:
            rel_path = str(exc.path.resolve().relative_to(config.vault_root.resolve())).replace("\\", "/")
        except ValueError:
            pass
        return [], {
            "code": "GAP_TASKS_STORE_CORRUPT",
            "file": rel_path,
            "message": str(exc),
            "recovery_hint": (
                f"已保护原始损坏文件（{rel_path}）未被覆盖。请人工修复该文件 JSON 格式，"
                "或从备份恢复后刷新页面重试。"
            ),
        }


def _enrich_source_exists(config: HubConfig, record: dict[str, Any]) -> dict[str, Any]:
    out = dict(record)
    src_rel = str(out.get("source_file") or "")
    src_path = (config.vault_root / src_rel).resolve() if src_rel else None
    out["source_exists"] = bool(src_path and src_path.exists())
    return out


def get_gap_task(
    config: HubConfig,
    task_id_or_key: str = "",
    *,
    gap_key: str | None = None,
    project: str | None = None,
    module_no: str | None = None,
) -> dict[str, Any] | None:
    """
    Unambiguous lookup for a persisted gap task.
    Priority:
      1. Explicit `gap_key` (or `project` + `module_no`) -> canonical project-scoped exact key lookup.
      2. Exact key match in store (`tasks[key]`).
      3. `task_id` lookup (filtered by `project` if provided); raises AmbiguousTaskIdError if a
         legacy store contains colliding task_ids across distinct projects without disambiguation.
    """
    with _GAP_TASKS_LOCK:
        store = load_gap_tasks_store(config)
        tasks: dict[str, Any] = store.get("tasks", {})

        # 1. Explicit gap_key or (project + module_no)
        resolved_gap_key: str | None = None
        if gap_key and "::" in gap_key:
            p_raw, m_raw = gap_key.split("::", 1)
            p_canon = resolve_canonical_project(config, p_raw, must_exist=False)
            resolved_gap_key = make_gap_key(p_canon, m_raw)
        elif project and module_no:
            p_canon = resolve_canonical_project(config, project, must_exist=False)
            resolved_gap_key = make_gap_key(p_canon, module_no)

        if resolved_gap_key:
            found = tasks.get(resolved_gap_key)
            if found:
                return _enrich_source_exists(config, found)
            # Legacy compatibility: scan if an older store saved a non-canonical case key
            if "::" in resolved_gap_key:
                want_proj, want_mod = resolved_gap_key.split("::", 1)
                for item in tasks.values():
                    if not isinstance(item, dict):
                        continue
                    item_proj = resolve_canonical_project(config, str(item.get("project", "")), must_exist=False)
                    if item_proj == want_proj and normalize_module_no(str(item.get("module_no", ""))) == want_mod:
                        return _enrich_source_exists(config, item)
            return None

        # 2. Direct key or task_id lookup
        key = str(task_id_or_key or "").strip()
        if not key:
            return None
        if "::" in key:
            return get_gap_task(config, gap_key=key)

        scoped_proj = resolve_canonical_project(config, project, must_exist=False) if project else None
        matches: list[dict[str, Any]] = []
        for item in tasks.values():
            if not isinstance(item, dict):
                continue
            if item.get("task_id") != key:
                continue
            if scoped_proj:
                item_proj = resolve_canonical_project(config, str(item.get("project", "")), must_exist=False)
                if item_proj != scoped_proj:
                    continue
            matches.append(item)

        if len(matches) > 1:
            projs = ", ".join(sorted({str(m.get("project", "")) for m in matches}))
            raise AmbiguousTaskIdError(
                f"任务编号 `{key}` 在旧数据中匹配到多个项目（{projs}），请使用 gap_key 或指定 project 查询。"
            )
        if len(matches) == 1:
            return _enrich_source_exists(config, matches[0])
        return None


def _find_existing_active_task(
    config: HubConfig,
    tasks: dict[str, Any],
    canonical_project: str,
    mod_no: str,
    map_path: Path,
) -> dict[str, Any] | None:
    """
    Find an active task for the same canonical project + module_no, including any legacy
    entries stored under a filesystem-equivalent alias (e.g. 'ITALY' vs 'italy' on Windows).
    """
    gap_key = make_gap_key(canonical_project, mod_no)
    direct = tasks.get(gap_key)
    if isinstance(direct, dict) and direct.get("status") in ACTIVE_TASK_STATUSES:
        return direct

    for item in tasks.values():
        if not isinstance(item, dict) or item.get("status") not in ACTIVE_TASK_STATUSES:
            continue
        if normalize_module_no(str(item.get("module_no", ""))) != mod_no:
            continue
        item_proj = str(item.get("project", "")).strip()
        if item_proj == canonical_project:
            return item
        # Check physical file equivalence on case-insensitive filesystems
        src_rel = str(item.get("source_file", "")).strip()
        if src_rel:
            candidate_path = config.vault_root / src_rel
            try:
                if candidate_path.exists() and os.path.samefile(candidate_path, map_path):
                    return item
            except OSError:
                pass
    return None


def create_or_get_gap_task(
    config: HubConfig,
    project: str,
    module_no: str,
) -> tuple[dict[str, Any], bool]:
    """
    Idempotently create (or return existing active) persistent todo for a project diagnostic gap.
    - Resolves canonical project identifier on disk (Windows 'ITALY' -> 'italy').
    - Strictly read-only on projects/<project>/absorption-map.md (never modifies source archive or scoring).
    - Guarantees only one active task per (canonical_project, module_no) even under concurrent requests.
    - Never overwrites a corrupted gap-tasks.json (raises GapTasksStoreError before writing).
    """
    canonical_proj = resolve_canonical_project(config, project, must_exist=True)
    mod_no = normalize_module_no(module_no)
    gap_key = make_gap_key(canonical_proj, mod_no)

    map_path = config.projects_dir / canonical_proj / "absorption-map.md"
    if not map_path.exists():
        raise FileNotFoundError(f"未找到项目 `{canonical_proj}` 的吸收总图（projects/{canonical_proj}/absorption-map.md）。")

    parsed = parse_absorption_map(map_path, canonical_proj)
    target_mod = next((m for m in parsed.modules if m.no == mod_no), None)
    if target_mod is None:
        raise LookupError(f"项目 `{canonical_proj}` 吸收总图中不存在模块 `{mod_no}`。")
    if target_mod.status == "已有":
        raise ValueError(f"模块 `{mod_no} {target_mod.name}` 当前状态为「已有」，无需转为缺口待办。")

    rel_source = str(map_path.resolve().relative_to(config.vault_root.resolve())).replace("\\", "/")

    with _GAP_TASKS_LOCK:
        # Raises GapTasksStoreError if existing file is corrupt -> protects original file
        store = load_gap_tasks_store(config)
        tasks: dict[str, Any] = store.setdefault("tasks", {})
        existing = _find_existing_active_task(config, tasks, canonical_proj, mod_no, map_path)
        if existing is not None:
            return dict(existing), False

        now = datetime.now(timezone.utc).isoformat()
        record: dict[str, Any] = {
            "task_id": _make_task_id(canonical_proj, mod_no),
            "gap_key": gap_key,
            "project": canonical_proj,
            "project_title": parsed.title,
            "target_level": parsed.target_level,
            "module_no": target_mod.no,
            "module_name": target_mod.name,
            "priority": target_mod.priority,
            "gap_status_at_creation": target_mod.status,
            "status": "open",
            "source_file": rel_source,
            "source_line": target_mod.source_line,
            "evidence_summary": target_mod.note[:300],
            "created_at": now,
            "updated_at": now,
        }
        tasks[gap_key] = record
        _save_gap_tasks_store_atomic(config, store)
        return dict(record), True


def backup_gap_tasks_state(config: HubConfig, backup_path: Path) -> bool:
    """Copy gap-tasks.json to backup_path if it exists; returns True if backed up."""
    src = gap_tasks_state_path(config)
    if not src.exists():
        return False
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(src), str(backup_path))
    return True


def restore_gap_tasks_state(config: HubConfig, backup_path: Path) -> None:
    """Restore gap-tasks.json atomically from a validated JSON backup file."""
    try:
        raw = backup_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GapTasksStoreError(backup_path, str(exc)) from exc
    validated = _validate_store_structure(backup_path, data)
    with _GAP_TASKS_LOCK:
        _save_gap_tasks_store_atomic(config, validated)
