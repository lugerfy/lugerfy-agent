from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from adapters.sinks.feishu_wiki import FeishuWikiSink
from .config import HubConfig
from .frontmatter import parse_markdown
from .manifest import SyncManifest


@dataclass(frozen=True)
class SearchHit:
    source: str  # vault-project | feishu-intake | skill | feishu-live
    title: str
    doc_id: str
    project: str
    score: int
    snippet: str
    location: str
    url: str = ""


def _tokenize(query: str) -> list[str]:
    raw_terms = [t.strip().lower() for t in re.split(r"[\s,，、/|;；]+", query) if t.strip()]
    terms: list[str] = []
    for t in raw_terms:
        terms.append(t)
        # Also extract 2-char CJK windows for flexible Chinese phrase search
        cjk = re.findall(r"[\u4e00-\u9fff]+", t)
        for seg in cjk:
            if len(seg) >= 3:
                for i in range(len(seg) - 1):
                    terms.append(seg[i : i + 2])
    # Deduplicate while preserving order
    seen: set[str] = set()
    uniq: list[str] = []
    for t in terms:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def _score_and_snippet(title: str, body: str, terms: list[str]) -> tuple[int, str]:
    title_l = title.lower()
    body_l = body.lower()
    score = 0
    first_pos = -1

    for t in terms:
        if t in title_l:
            score += 5
        count = body_l.count(t)
        if count > 0:
            score += min(count, 4) * 2
            pos = body_l.find(t)
            if first_pos == -1 or pos < first_pos:
                first_pos = pos

    if score == 0:
        return 0, ""

    clean_body = re.sub(r"\s+", " ", body).strip()
    if first_pos >= 0:
        start = max(0, first_pos - 45)
        snippet = clean_body[start : start + 190]
        if start > 0:
            snippet = "..." + snippet
        if start + 190 < len(clean_body):
            snippet = snippet + "..."
    else:
        snippet = clean_body[:190]
    return score, snippet


def search_hub(
    config: HubConfig,
    query: str,
    project_filter: str | None = None,
    include_feishu_live: bool = False,
    limit: int = 12,
) -> dict[str, Any]:
    """
    Unified search across:
    1. Local vault projects (absorption maps, mistakes, ADR decisions, milestones, modules)
    2. Feishu-pulled intake docs (vault/feishu-intake/)
    3. Core & custom SKILL.md templates
    4. Optional live Feishu Wiki search via OpenAPI
    """
    terms = _tokenize(query)
    if not terms:
        return {"query": query, "hits": [], "redlines_excerpt": ""}

    manifest = SyncManifest.load(config.manifest_path)
    hits: list[SearchHit] = []

    # 1. Search vault/projects/
    if config.projects_dir.exists():
        for md in sorted(config.projects_dir.rglob("*.md")):
            parsed = parse_markdown(md.read_text(encoding="utf-8"))
            proj = str(parsed.meta.get("project") or md.parent.name)
            if project_filter and proj != project_filter:
                continue
            doc_id = str(parsed.meta.get("doc_id") or md.stem)
            title = str(parsed.meta.get("title") or md.stem)
            score, snippet = _score_and_snippet(title, parsed.body, terms)
            if score > 0:
                synced = manifest.get(doc_id) or {}
                hits.append(
                    SearchHit(
                        source="vault-project",
                        title=title,
                        doc_id=doc_id,
                        project=proj,
                        score=score,
                        snippet=snippet,
                        location=str(md),
                        url=str(synced.get("remote_url") or ""),
                    )
                )

    # 2. Search vault/feishu-intake/
    intake_dir = config.vault_root / "feishu-intake"
    if intake_dir.exists():
        for md in sorted(intake_dir.rglob("*.md")):
            parsed = parse_markdown(md.read_text(encoding="utf-8"))
            proj = str(parsed.meta.get("project") or "feishu")
            if project_filter and proj != project_filter:
                continue
            title = str(parsed.meta.get("title") or md.stem)
            score, snippet = _score_and_snippet(title, parsed.body, terms)
            if score > 0:
                hits.append(
                    SearchHit(
                        source="feishu-intake",
                        title=title,
                        doc_id=str(parsed.meta.get("doc_id") or md.stem),
                        project=proj,
                        score=score,
                        snippet=snippet,
                        location=str(md),
                        url=str(parsed.meta.get("feishu_url") or ""),
                    )
                )

    # 3. Search core & custom skills
    if config.core_skills_dir.exists() and not project_filter:
        for skill_md in sorted(config.core_skills_dir.rglob("SKILL.md")):
            parsed = parse_markdown(skill_md.read_text(encoding="utf-8"))
            name = str(parsed.meta.get("name") or skill_md.parent.name)
            desc = str(parsed.meta.get("description") or "")
            score, snippet = _score_and_snippet(f"{name} {desc}", parsed.body, terms)
            if score > 0:
                hits.append(
                    SearchHit(
                        source="skill",
                        title=f"Skill: {name}",
                        doc_id=name,
                        project="_skills",
                        score=score,
                        snippet=snippet or desc[:180],
                        location=str(skill_md),
                    )
                )

    # 4. Optional live Feishu Wiki search
    feishu_warning = ""
    if include_feishu_live:
        feishu_sink = FeishuWikiSink(config.env)
        try:
            known_urls = {h.url for h in hits if h.url}
            for node in feishu_sink.list_all_nodes():
                if node["url"] in known_urls or node["obj_type"] != "docx":
                    continue
                content = ""
                title_hit = any(t in node["title"].lower() for t in terms)
                if title_hit or node["has_child"] == "false":
                    try:
                        content = feishu_sink.read_document_raw_content(node["obj_token"])
                    except Exception:
                        content = ""
                score, snippet = _score_and_snippet(node["title"], content, terms)
                if score > 0:
                    hits.append(
                        SearchHit(
                            source="feishu-live",
                            title=node["title"],
                            doc_id=node["node_token"],
                            project="feishu-wiki",
                            score=score,
                            snippet=snippet or f"飞书知识库路径：{node['path']}",
                            location=node["path"],
                            url=node["url"],
                        )
                    )
        except Exception as exc:
            feishu_warning = str(exc)

    hits.sort(key=lambda h: (-h.score, h.title))
    top_hits = hits[:limit]

    redlines_path = config.index_dir / "redlines.md"
    redlines_text = ""
    if redlines_path.exists():
        redlines_text = parse_markdown(redlines_path.read_text(encoding="utf-8")).body.strip()

    return {
        "query": query,
        "terms": terms,
        "feishu_warning": feishu_warning,
        "hits": [
            {
                "source": h.source,
                "title": h.title,
                "doc_id": h.doc_id,
                "project": h.project,
                "score": h.score,
                "snippet": h.snippet,
                "location": h.location,
                "url": h.url,
            }
            for h in top_hits
        ],
        "redlines_excerpt": redlines_text,
    }
