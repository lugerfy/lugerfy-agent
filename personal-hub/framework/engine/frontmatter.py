from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any


FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)


@dataclass
class MarkdownDocument:
    meta: dict[str, Any]
    body: str
    raw: str

    def content_hash(self) -> str:
        """Stable SHA-256 hash of normalized frontmatter + body for idempotent upsert."""
        payload = {
            "meta": {k: v for k, v in sorted(self.meta.items()) if k not in {"last_synced_at"}},
            "body": self.body.replace("\r\n", "\n").strip(),
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_scalar(value: str) -> Any:
    val = value.strip()
    if not val:
        return ""
    if val.lower() == "true":
        return True
    if val.lower() == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            inner = val[1:-1].strip()
            if not inner:
                return []
            return [item.strip().strip('"').strip("'") for item in inner.split(",") if item.strip()]
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    return val


def _dump_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def parse_markdown(raw_text: str) -> MarkdownDocument:
    match = FRONTMATTER_RE.match(raw_text)
    if not match:
        return MarkdownDocument(meta={}, body=raw_text, raw=raw_text)

    meta: dict[str, Any] = {}
    fm_block = match.group(1)
    for line in fm_block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, raw_val = stripped.split(":", 1)
        meta[key.strip()] = _parse_scalar(raw_val)

    body = raw_text[match.end() :]
    return MarkdownDocument(meta=meta, body=body, raw=raw_text)


def render_markdown(meta: dict[str, Any], body: str) -> str:
    preferred_order = [
        "doc_id",
        "title",
        "project",
        "doc_type",
        "stage",
        "sanitized",
        "impact",
        "tags",
        "feishu_path",
    ]
    lines = ["---"]
    emitted: set[str] = set()
    for key in preferred_order:
        if key in meta:
            lines.append(f"{key}: {_dump_scalar(meta[key])}")
            emitted.add(key)
    for key in sorted(meta.keys()):
        if key not in emitted:
            lines.append(f"{key}: {_dump_scalar(meta[key])}")
    lines.append("---")
    clean_body = body.lstrip("\r\n")
    return "\n".join(lines) + "\n\n" + clean_body
