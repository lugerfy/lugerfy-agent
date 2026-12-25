from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from .base import BaseSink, SinkResult, SyncPayload


FEISHU_API_BASE = "https://open.feishu.cn/open-apis"


def _markdown_to_feishu_blocks(markdown_body: str) -> list[dict[str, Any]]:
    """
    Lightweight Markdown -> Feishu Docx blocks converter (pure stdlib).
    Note: If you later want comment-preserving block-level diffing or complex tables,
    swap this method or delegate directly to samuelyhy/feishu-wiki-sync or JackLee992/feishu-repo.
    """
    blocks: list[dict[str, Any]] = []
    for raw_line in markdown_body.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue

        if line.startswith("### "):
            blocks.append(_text_block(block_type=5, field="heading3", content=line[4:].strip()))
        elif line.startswith("## "):
            content = line[3:].strip()
            blocks.append(_text_block(block_type=4, field="heading2", content=content))
        elif line.startswith("# "):
            blocks.append(_text_block(block_type=3, field="heading1", content=line[2:].strip()))
        elif line.startswith("- ") or line.startswith("* "):
            blocks.append(_text_block(block_type=12, field="bullet", content=line[2:].strip()))
        else:
            blocks.append(_text_block(block_type=2, field="text", content=line.strip()))
    return blocks


def _text_block(block_type: int, field: str, content: str) -> dict[str, Any]:
    return {
        "block_type": block_type,
        field: {
            "elements": [
                {
                    "text_run": {
                        "content": content[:1800],
                    }
                }
            ]
        },
    }


class FeishuWikiSink(BaseSink):
    """
    Personal Feishu Wiki OpenAPI Sink (pure stdlib urllib, zero third-party deps).
    Uses tenant_access_token + Wiki v2 node creation + Docx v1 in-place block replacement.
    """

    def __init__(self, env: dict[str, str]) -> None:
        self.app_id = env.get("FEISHU_APP_ID", "").strip()
        self.app_secret = env.get("FEISHU_APP_SECRET", "").strip()
        self.space_id = env.get("FEISHU_WIKI_SPACE_ID", "").strip()
        raw_parent = env.get("FEISHU_WIKI_PARENT_NODE_TOKEN", "").strip()
        if "/wiki/" in raw_parent:
            raw_parent = raw_parent.split("/wiki/", 1)[1].split("?", 1)[0].split("#", 1)[0].strip("/")
        self.parent_node_token = raw_parent
        self.bitable_app_token = env.get("FEISHU_BITABLE_APP_TOKEN", "").strip()
        self.bitable_table_id = env.get("FEISHU_BITABLE_TABLE_ID", "").strip()
        self._token_cache: str | None = None

    @property
    def name(self) -> str:
        return "feishu-wiki"

    def _has_credentials(self) -> bool:
        invalid = ("", "cli_xxxxxxxxxxxxxxxx", "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx", "7xxxxxxxxxxxxxxxxxx")
        has_target = (self.space_id not in invalid) or bool(self.parent_node_token)
        return (
            self.app_id not in invalid
            and self.app_secret not in invalid
            and has_target
        )

    def _resolve_space_id(self) -> str:
        invalid = ("", "7xxxxxxxxxxxxxxxxxx")
        if self.space_id not in invalid:
            return self.space_id
        if not self.parent_node_token:
            raise RuntimeError("未配置 FEISHU_WIKI_SPACE_ID 或 FEISHU_WIKI_PARENT_NODE_TOKEN。")
        res = self._request("GET", f"/wiki/v2/spaces/get_node?token={self.parent_node_token}")
        node = res.get("data", {}).get("node", {})
        resolved = str(node.get("space_id", "")).strip()
        if not resolved:
            raise RuntimeError(f"无法从节点 {self.parent_node_token} 解析出 space_id。")
        self.space_id = resolved
        return self.space_id

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None, auth: bool = True) -> dict[str, Any]:
        url = f"{FEISHU_API_BASE}{path}"
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if auth:
            headers["Authorization"] = f"Bearer {self._get_tenant_token()}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Feishu HTTP {exc.code} on {path}: {detail}") from exc
        if parsed.get("code", 0) != 0:
            raise RuntimeError(f"Feishu API error {parsed.get('code')} on {path}: {parsed.get('msg')}")
        return parsed

    def _get_tenant_token(self) -> str:
        if self._token_cache:
            return self._token_cache
        res = self._request(
            "POST",
            "/auth/v3/tenant_access_token/internal",
            body={"app_id": self.app_id, "app_secret": self.app_secret},
            auth=False,
        )
        self._token_cache = str(res["tenant_access_token"])
        return self._token_cache

    def verify(self) -> tuple[bool, str]:
        if not self._has_credentials():
            return False, "未配置真实个人飞书凭据（请在 framework/.env 填入 FEISHU_APP_ID / FEISHU_APP_SECRET 及知识库 SPACE_ID 或父节点 TOKEN）"
        try:
            self._get_tenant_token()
            space_id = self._resolve_space_id()
            return True, f"个人飞书 OpenAPI 鉴权与知识库节点解析成功（space_id={space_id}）"
        except Exception as exc:
            return False, f"飞书连通检查未通过：{exc}"

    def _replace_document_body(self, obj_token: str, markdown_body: str) -> None:
        # 1. Inspect existing root children and delete them for clean idempotent replacement
        children_res = self._request("GET", f"/docx/v1/documents/{obj_token}/blocks/{obj_token}/children")
        existing_items = children_res.get("data", {}).get("items", [])
        if existing_items:
            self._request(
                "DELETE",
                f"/docx/v1/documents/{obj_token}/blocks/{obj_token}/children/batch_delete",
                body={"start_index": 0, "end_index": len(existing_items)},
            )

        # 2. Insert new blocks in batches of 40 (Feishu limit is 50 per call)
        blocks = _markdown_to_feishu_blocks(markdown_body)
        for idx in range(0, len(blocks), 40):
            chunk = blocks[idx : idx + 40]
            self._request(
                "POST",
                f"/docx/v1/documents/{obj_token}/blocks/{obj_token}/children",
                body={"children": chunk, "index": -1},
            )

    def _find_child_node_by_title(self, space_id: str, parent_token: str, title: str) -> str | None:
        query = f"?page_size=50&parent_node_token={parent_token}" if parent_token else "?page_size=50"
        res = self._request("GET", f"/wiki/v2/spaces/{space_id}/nodes{query}")
        for item in res.get("data", {}).get("items", []):
            if str(item.get("title", "")).strip() == title.strip():
                return str(item.get("node_token", "")).strip() or None
        return None

    def ensure_folder_path(self, feishu_path: str, folder_cache: dict[str, str]) -> str | None:
        """
        Ensure hierarchical Wiki parent nodes exist for `feishu_path` (e.g. '项目沉淀/Italy').
        Reuses cached or existing same-title child nodes so folders are never duplicated.
        """
        segments = [seg.strip() for seg in feishu_path.replace("\\", "/").split("/") if seg.strip()]
        if not segments:
            return self.parent_node_token or None

        space_id = self._resolve_space_id()
        current_parent = self.parent_node_token
        accumulated: list[str] = []

        for seg in segments:
            accumulated.append(seg)
            path_key = "/".join(accumulated)
            cached = folder_cache.get(path_key)
            if cached:
                current_parent = cached
                continue

            existing = self._find_child_node_by_title(space_id, current_parent, seg)
            if existing:
                folder_cache[path_key] = existing
                current_parent = existing
                continue

            body: dict[str, Any] = {
                "obj_type": "docx",
                "node_type": "origin",
                "title": seg,
            }
            if current_parent:
                body["parent_node_token"] = current_parent
            res = self._request("POST", f"/wiki/v2/spaces/{space_id}/nodes", body=body)
            node_token = str(res["data"]["node"]["node_token"])
            folder_cache[path_key] = node_token
            current_parent = node_token

        return current_parent or None

    def list_all_nodes(self, max_depth: int = 4) -> list[dict[str, str]]:
        """Recursively list Wiki nodes under configured parent_node_token (or space root)."""
        space_id = self._resolve_space_id()
        collected: list[dict[str, str]] = []
        visited: set[str] = set()

        def walk(parent_token: str, path_prefix: list[str], depth: int) -> None:
            if depth > max_depth:
                return
            page_token = ""
            while True:
                params = ["page_size=50"]
                if parent_token:
                    params.append(f"parent_node_token={parent_token}")
                if page_token:
                    params.append(f"page_token={page_token}")
                res = self._request("GET", f"/wiki/v2/spaces/{space_id}/nodes?{'&'.join(params)}")
                data = res.get("data", {})
                for item in data.get("items", []):
                    node_token = str(item.get("node_token", "")).strip()
                    if not node_token or node_token in visited:
                        continue
                    visited.add(node_token)
                    title = str(item.get("title", "")).strip() or node_token
                    obj_token = str(item.get("obj_token", "")).strip()
                    obj_type = str(item.get("obj_type", "")).strip()
                    has_child = bool(item.get("has_child", False))
                    cur_path = "/".join(path_prefix + [title])
                    collected.append(
                        {
                            "node_token": node_token,
                            "obj_token": obj_token,
                            "obj_type": obj_type,
                            "title": title,
                            "path": cur_path,
                            "has_child": "true" if has_child else "false",
                            "url": f"https://feishu.cn/wiki/{node_token}",
                        }
                    )
                    if has_child:
                        walk(node_token, path_prefix + [title], depth + 1)
                if not data.get("has_more"):
                    break
                page_token = str(data.get("page_token", "")).strip()
                if not page_token:
                    break

        walk(self.parent_node_token, [], 0)
        return collected

    def read_document_raw_content(self, obj_token: str) -> str:
        """Read plain text / markdown content of a Feishu Docx document."""
        res = self._request("GET", f"/docx/v1/documents/{obj_token}/raw_content")
        return str(res.get("data", {}).get("content", "")).strip()

    def create(self, payload: SyncPayload, parent_node_override: str | None = None) -> SinkResult:
        if not self._has_credentials():
            raise RuntimeError("请先在 framework/.env 中配置个人飞书凭据，或将 hub.config.json 的 sink 切换为 local-mirror。")

        body: dict[str, Any] = {
            "obj_type": "docx",
            "node_type": "origin",
            "title": payload.title,
        }
        effective_parent = parent_node_override or self.parent_node_token
        if effective_parent:
            body["parent_node_token"] = effective_parent

        space_id = self._resolve_space_id()
        res = self._request("POST", f"/wiki/v2/spaces/{space_id}/nodes", body=body)
        node = res["data"]["node"]
        node_token = str(node["node_token"])
        obj_token = str(node["obj_token"])

        self._replace_document_body(obj_token, payload.markdown_body)
        remote_id = f"{node_token}:{obj_token}"
        remote_url = f"https://feishu.cn/wiki/{node_token}"
        return SinkResult(remote_id=remote_id, remote_url=remote_url)

    def update(self, remote_id: str, payload: SyncPayload) -> SinkResult:
        if not self._has_credentials():
            raise RuntimeError("请先在 framework/.env 中配置个人飞书凭据。")

        if ":" in remote_id:
            node_token, obj_token = remote_id.split(":", 1)
        else:
            node_token, obj_token = remote_id, remote_id

        self._replace_document_body(obj_token, payload.markdown_body)
        return SinkResult(remote_id=remote_id, remote_url=f"https://feishu.cn/wiki/{node_token}")

    def record_metadata(self, payload: SyncPayload, result: SinkResult) -> None:
        if not (self.bitable_app_token and self.bitable_table_id and self._has_credentials()):
            return
        fields = {
            "DocID": payload.doc_id,
            "Title": payload.title,
            "Project": payload.project,
            "Type": payload.doc_type,
            "Impact": payload.impact,
            "Tags": ", ".join(payload.tags),
            "URL": result.remote_url,
        }
        self._request(
            "POST",
            f"/bitable/v1/apps/{self.bitable_app_token}/tables/{self.bitable_table_id}/records",
            body={"fields": fields},
        )
