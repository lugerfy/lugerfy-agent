from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adapters.sinks.feishu_wiki import FeishuWikiSink
from .config import HubConfig
from .frontmatter import parse_markdown, render_markdown
from .manifest import SyncManifest


VALID_COLUMNS = ("to_absorb", "governing", "absorbed")


def _state_path(config: HubConfig) -> Path:
    return config.vault_root / "state" / "kanban-state.json"


def load_kanban(config: HubConfig) -> dict[str, Any]:
    path = _state_path(config)
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {"schema_version": 1, "cards": {}}
    data.setdefault("cards", {})
    return data


def save_kanban(config: HubConfig, data: dict[str, Any]) -> None:
    path = _state_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def pull_feishu_to_kanban(config: HubConfig, sink: FeishuWikiSink | None = None) -> dict[str, Any]:
    """
    Pull newly uploaded / manually governed documents from Personal Feishu Wiki into
    vault/feishu-intake/ and register them on the 'to_absorb' Kanban column.
    Skips folder container nodes and documents already managed/uploaded by the Hub itself.
    """
    feishu = sink or FeishuWikiSink(config.env)
    manifest = SyncManifest.load(config.manifest_path)
    kanban = load_kanban(config)
    cards: dict[str, Any] = kanban["cards"]

    known_folder_tokens = set(manifest.get_folder_cache("feishu-wiki").values())
    known_doc_node_tokens = {
        str(meta.get("remote_id", "")).split(":", 1)[0]
        for meta in manifest.data.get("docs", {}).values()
        if meta.get("sink") == "feishu-wiki"
    }

    intake_dir = config.vault_root / "feishu-intake"
    intake_dir.mkdir(parents=True, exist_ok=True)

    pulled = 0
    updated = 0
    skipped_hub_managed = 0

    for node in feishu.list_all_nodes():
        nt = node["node_token"]
        if nt in known_folder_tokens or nt in known_doc_node_tokens:
            skipped_hub_managed += 1
            continue
        if node["obj_type"] != "docx":
            continue

        raw_body = feishu.read_document_raw_content(node["obj_token"])
        # Skip empty container nodes
        if not raw_body.strip() and node["has_child"] == "true":
            continue

        safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", nt).strip("-")
        local_file = intake_dir / f"{safe_slug}.md"
        meta = {
            "doc_id": f"feishu-{safe_slug}",
            "title": node["title"],
            "project": "feishu-inbox",
            "doc_type": "feishu-intake",
            "stage": "draft",
            "sanitized": True,
            "feishu_path": node["path"],
            "feishu_url": node["url"],
            "feishu_node_token": nt,
        }
        rendered = render_markdown(meta, raw_body or f"# {node['title']}\n\n（飞书文档正文为空）\n")
        existed = local_file.exists()
        old_text = local_file.read_text(encoding="utf-8") if existed else ""
        if not existed or old_text != rendered:
            local_file.write_text(rendered, encoding="utf-8")
            if existed:
                updated += 1
            else:
                pulled += 1

        card_id = f"feishu:{nt}"
        if card_id not in cards:
            cards[card_id] = {
                "id": card_id,
                "source": "feishu",
                "title": node["title"],
                "project": "未归类",
                "column": "to_absorb",
                "feishu_path": node["path"],
                "url": node["url"],
                "local_file": str(local_file.relative_to(config.vault_root)).replace("\\", "/"),
                "preview": re.sub(r"\s+", " ", raw_body)[:160],
                "notes": "",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        else:
            cards[card_id]["title"] = node["title"]
            cards[card_id]["feishu_path"] = node["path"]
            cards[card_id]["preview"] = re.sub(r"\s+", " ", raw_body)[:160]
            cards[card_id]["updated_at"] = datetime.now(timezone.utc).isoformat()

    save_kanban(config, kanban)
    return {
        "pulled": pulled,
        "updated": updated,
        "skipped_hub_managed": skipped_hub_managed,
        "total_cards": len(cards),
    }


def list_kanban_cards(config: HubConfig) -> list[dict[str, Any]]:
    """
    Returns unified Kanban cards combining:
    - Persisted Feishu-pulled cards (kanban-state.json)
    - Local draft documents in vault/projects/ (so local drafts & Feishu uploads appear on one board)
    """
    kanban = load_kanban(config)
    cards: dict[str, dict[str, Any]] = dict(kanban.get("cards", {}))

    if config.projects_dir.exists():
        for md in sorted(config.projects_dir.rglob("*.md")):
            parsed = parse_markdown(md.read_text(encoding="utf-8"))
            stage = str(parsed.meta.get("stage", "draft"))
            doc_id = str(parsed.meta.get("doc_id") or md.stem)
            card_id = f"vault:{doc_id}"
            rel = str(md.relative_to(config.vault_root)).replace("\\", "/")
            default_col = "absorbed" if stage in config.sync_stages else "governing"
            if card_id not in cards:
                cards[card_id] = {
                    "id": card_id,
                    "source": "vault",
                    "title": str(parsed.meta.get("title") or md.stem),
                    "project": str(parsed.meta.get("project") or md.parent.name),
                    "column": default_col,
                    "feishu_path": str(parsed.meta.get("feishu_path") or ""),
                    "url": "",
                    "local_file": rel,
                    "preview": re.sub(r"\s+", " ", parsed.body)[:160],
                    "notes": str(parsed.meta.get("impact") or ""),
                    "updated_at": datetime.fromtimestamp(md.stat().st_mtime, tz=timezone.utc).isoformat(),
                }
            else:
                cards[card_id]["title"] = str(parsed.meta.get("title") or md.stem)
                cards[card_id]["local_file"] = rel

    # Attach body content for drawer preview
    result: list[dict[str, Any]] = []
    for card in sorted(cards.values(), key=lambda c: c.get("updated_at", ""), reverse=True):
        enriched = dict(card)
        lf = config.vault_root / str(card.get("local_file", ""))
        if lf.exists() and lf.is_file():
            enriched["body"] = parse_markdown(lf.read_text(encoding="utf-8")).body.strip()
        else:
            enriched["body"] = card.get("preview", "")
        result.append(enriched)
    return result


def move_kanban_card(
    config: HubConfig,
    card_id: str,
    column: str,
    project: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    if column not in VALID_COLUMNS:
        raise ValueError(f"Invalid column '{column}'. Expected one of {VALID_COLUMNS}")
    kanban = load_kanban(config)
    cards = kanban["cards"]

    if card_id not in cards:
        # Materialize from current unified view if it was a virtual vault card
        existing = next((c for c in list_kanban_cards(config) if c["id"] == card_id), None)
        if not existing:
            raise KeyError(f"Kanban card not found: {card_id}")
        existing.pop("body", None)
        cards[card_id] = existing

    cards[card_id]["column"] = column
    if project is not None and project.strip():
        cards[card_id]["project"] = project.strip()
    if notes is not None:
        cards[card_id]["notes"] = notes.strip()
    cards[card_id]["updated_at"] = datetime.now(timezone.utc).isoformat()
    save_kanban(config, kanban)
    return cards[card_id]
