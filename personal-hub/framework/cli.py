from __future__ import annotations

import argparse
import sys
from pathlib import Path

from adapters.cli.antigravity import AntigravityAdapter
from adapters.cli.base import BaseCliAdapter
from adapters.cli.codex import CodexAdapter
from adapters.cli.workbuddy import WorkBuddyAdapter
from adapters.sinks.base import BaseSink
from adapters.sinks.feishu_wiki import FeishuWikiSink
from adapters.sinks.local_mirror import LocalMirrorSink
from engine.config import HubConfig, load_config
from engine.doctor import run_doctor
from engine.governance import promote_domain_to_skill, run_governance_audit, set_mistake_status
from engine.indexer import build_indexes
from engine.intake import (
    VALID_DOC_TYPES,
    VALID_STAGES,
    intake_inbox,
    intake_markdown,
    pull_registered_drafts,
)
from engine.kanban import pull_feishu_to_kanban
from engine.scaffold import init_project, init_vault
from engine.search import search_hub
from engine.skill_factory import create_custom_skill, export_custom_skill_to_clis
from engine.syncer import run_sync


CLI_ADAPTERS: dict[str, BaseCliAdapter] = {
    "antigravity": AntigravityAdapter(),
    "codex": CodexAdapter(),
    "workbuddy": WorkBuddyAdapter(),
}


def resolve_sink(config: HubConfig, sink_override: str | None = None) -> BaseSink:
    sink_name = sink_override or config.sink
    if sink_name == "local-mirror":
        return LocalMirrorSink(config.local_mirror_dir)
    if sink_name == "feishu-wiki":
        return FeishuWikiSink(config.env)
    raise ValueError(f"Unsupported sink '{sink_name}'. Available: local-mirror, feishu-wiki")


def cmd_init_project(args: argparse.Namespace, config: HubConfig) -> int:
    res = init_project(config, project_name=args.name, display_name=args.display_name, force=args.force)
    print(f"[INIT-PROJECT] {res.target_dir}")
    for p in res.created_files:
        print(f"  + CREATED {p.name}")
    for p in res.skipped_files:
        print(f"  - SKIPPED {p.name} (already exists)")
    return 0


def cmd_init_vault(args: argparse.Namespace, config: HubConfig) -> int:
    res = init_vault(Path(args.target), owner_name=args.owner, force=args.force)
    print(f"[INIT-VAULT] owner={args.owner} dir={res.target_dir}")
    for p in res.created_files:
        print(f"  + CREATED {p.relative_to(res.target_dir)}")
    for p in res.skipped_files:
        print(f"  - SKIPPED {p.relative_to(res.target_dir)}")
    return 0


def cmd_intake(args: argparse.Namespace, config: HubConfig) -> int:
    tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else None
    sanitized_flag = True if args.sanitized else None
    res = intake_markdown(
        config=config,
        source_path=Path(args.source),
        project=args.project,
        doc_type=args.type,
        stage=args.stage,
        doc_id=args.doc_id,
        title=args.title,
        impact=args.impact or "",
        tags=tags,
        sanitized=sanitized_flag,
        feishu_path=args.feishu_path,
    )
    verb = "UPDATED" if res.updated_existing else "RECEIVED"
    print(f"[{verb}] doc_id={res.doc_id} stage={res.stage}")
    print(f"  source (read-only): {res.source_path}")
    print(f"  vault target      : {res.target_path}")
    return 0


def cmd_intake_inbox(args: argparse.Namespace, config: HubConfig) -> int:
    report = intake_inbox(config, default_project=args.default_project)
    print(f"[INBOX] processed={len(report.processed)} errors={len(report.errors)}")
    for r in report.processed:
        print(f"  + DRAFT {r.doc_id} -> {r.target_path}")
    for err in report.errors:
        print(f"  ! ERROR {err}")
    return 1 if report.errors else 0


def cmd_pull_drafts(args: argparse.Namespace, config: HubConfig) -> int:
    report = pull_registered_drafts(config)
    print(
        f"[PULL-DRAFTS] updated={len(report.processed)} "
        f"unchanged={len(report.skipped_unchanged)} errors={len(report.errors)}"
    )
    for r in report.processed:
        print(f"  + PULLED DRAFT {r.doc_id} <- {r.source_path}")
    for err in report.errors:
        print(f"  ! ERROR {err}")
    return 1 if report.errors else 0


def cmd_index(args: argparse.Namespace, config: HubConfig) -> int:
    report = build_indexes(config)
    print(f"[INDEX] active_mistakes={report.active_entries}/{report.total_entries}")
    print(f"  redlines ({report.redlines_line_count}/{config.max_redlines_lines} lines): {report.redlines_path}")
    print(f"  cross-project map ({len(report.cross_project_domains)} domains): {report.cross_map_path}")
    if report.promotion_candidates:
        print("  promotion candidates:")
        for item in report.promotion_candidates:
            print(f"    - {item}")
    return 0


def cmd_govern(args: argparse.Namespace, config: HubConfig) -> int:
    issues = run_governance_audit(config)
    if not issues:
        print("[GOVERN] OK: 全部文档通过 doc_id 唯一性、错题 4 要素与元数据治理校验。")
        return 0
    errors = 0
    for issue in issues:
        print(f"[{issue.severity:<5}] {issue.code} ({issue.file_path.name}): {issue.message}")
        if issue.severity == "ERROR":
            errors += 1
    return 2 if errors else 0


def cmd_promote(args: argparse.Namespace, config: HubConfig) -> int:
    res = promote_domain_to_skill(config, domain_tag=args.domain)
    print(f"[PROMOTE] domain={res.domain} entries={', '.join(res.source_entries)}")
    print(f"  skill draft: {res.output_path}")
    return 0


def cmd_archive_mistake(args: argparse.Namespace, config: HubConfig) -> int:
    path = set_mistake_status(config, project=args.project, entry_id=args.id, new_status=args.status)
    print(f"[ARCHIVE-MISTAKE] {args.project}/{args.id} -> status={args.status} ({path.name})")
    return 0


def cmd_sync(args: argparse.Namespace, config: HubConfig) -> int:
    issues = run_governance_audit(config)
    gov_errors = [i for i in issues if i.severity == "ERROR"]
    if gov_errors:
        print("[ERROR] 数据治理预检发现阻断性错误，已中止同步：")
        for e in gov_errors:
            print(f"  ! {e.code} ({e.file_path.name}): {e.message}")
        return 2

    sink = resolve_sink(config, sink_override=args.sink)
    summary = run_sync(
        config=config,
        sink=sink,
        project_filter=args.project,
        doc_id_filter=args.doc_id,
        dry_run=args.dry_run,
        include_indexes=not args.no_indexes,
    )
    print(f"[SYNC] sink={sink.name} dry_run={args.dry_run}")
    for item in summary.items:
        print(f"  - {item.action:<18} {item.doc_id} ({item.file_path.name})")
        if item.remote_url:
            print(f"      -> {item.remote_url}")
        for v in item.violations:
            print(f"      ! [BLOCKED line {v.line_number}] {v.rule_id}: {v.message} ({v.snippet})")
    if summary.blocked_count > 0:
        print(f"[ERROR] {summary.blocked_count} document(s) blocked by sanitization gate.")
        return 2
    return 0


def cmd_doctor(args: argparse.Namespace, config: HubConfig) -> int:
    sink = resolve_sink(config, sink_override=args.sink)
    checks = run_doctor(config, sink)
    failed = 0
    for chk in checks:
        print(f"[{chk.status:<4}] {chk.name}: {chk.detail}")
        if chk.status == "FAIL":
            failed += 1
    return 1 if failed else 0


def cmd_link(args: argparse.Namespace, config: HubConfig) -> int:
    cli_names = [c.strip() for c in args.cli.split(",") if c.strip()]
    dry_run = not args.apply
    if args.apply and not args.target:
        print("[ERROR] 为防止误改全局配置或业务工作区，使用 --apply 时必须显式指定 --target <输出目录>。")
        return 2

    base_target = Path(args.target).resolve() if args.target else (config.vault_root / ".cli-preview").resolve()
    mode_label = "DRY-RUN PREVIEW (0 writes)" if dry_run else f"APPLIED to {base_target}"
    print(f"[LINK] {mode_label}")
    for name in cli_names:
        adapter = CLI_ADAPTERS.get(name)
        if not adapter:
            print(f"  [ERROR] Unknown CLI adapter: {name}. Available: {', '.join(sorted(CLI_ADAPTERS))}")
            return 2
        plan = adapter.apply(config, base_target / name, dry_run=dry_run)
        print(f"  * {name} ({len(plan)} items):")
        for item in plan:
            print(f"      [{item.kind}] {item.source_path.name} -> {item.target_path}")
    return 0


def cmd_pull_feishu(args: argparse.Namespace, config: HubConfig) -> int:
    res = pull_feishu_to_kanban(config)
    print(
        f"[PULL-FEISHU] pulled={res['pulled']} updated={res['updated']} "
        f"skipped_hub_managed={res['skipped_hub_managed']} total_kanban_cards={res['total_cards']}"
    )
    return 0


def cmd_search(args: argparse.Namespace, config: HubConfig) -> int:
    res = search_hub(
        config,
        query=args.query,
        project_filter=args.project,
        include_feishu_live=args.include_feishu,
        limit=args.limit,
    )
    print(f"[SEARCH] query={res['query']!r} hits={len(res['hits'])}")
    if res.get("feishu_warning"):
        print(f"  [WARN] Feishu live search skipped: {res['feishu_warning']}")
    for idx, hit in enumerate(res["hits"], start=1):
        print(f"  {idx}. [{hit['source']}] {hit['title']} (project={hit['project']}, score={hit['score']})")
        print(f"     location: {hit['location']}")
        if hit["url"]:
            print(f"     feishu  : {hit['url']}")
        print(f"     snippet : {hit['snippet']}")
    if not res["hits"]:
        print("  (未命中匹配条目，可换更短关键词或先执行 pull-feishu 拉取最新飞书文档)")
    return 0


def cmd_create_skill(args: argparse.Namespace, config: HubConfig) -> int:
    res = create_custom_skill(
        config=config,
        name=args.name,
        description=args.desc or "",
        project=args.project or "",
        target_level=args.level,
        include_feishu_search=not args.no_feishu,
        auto_frame=not args.no_auto_frame,
        extra_instructions=args.extra or "",
    )
    print(f"[CREATE-SKILL] name={res.name}")
    print(f"  file: {res.skill_path}")
    return 0


def cmd_install_skill(args: argparse.Namespace, config: HubConfig) -> int:
    targets = [t.strip() for t in args.cli.split(",") if t.strip()]
    plan = export_custom_skill_to_clis(config, skill_name=args.name, targets=targets, dry_run=not args.apply)
    mode = "APPLIED" if args.apply else "DRY-RUN PREVIEW (add --apply to write)"
    print(f"[INSTALL-SKILL] {args.name} ({mode})")
    for item in plan:
        print(f"  - [{item['cli']}] -> {item['target']}")
    return 0


def cmd_serve(args: argparse.Namespace, config: HubConfig) -> int:
    from web_server import run_server

    run_server(host=args.host, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hub",
        description="Personal Knowledge & Capability Hub CLI (Passive Intake + Governance + Feishu Tree Sync)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init_proj = sub.add_parser("init-project", help="Initialize a new project structure inside vault/projects/")
    p_init_proj.add_argument("name", help="Project slug, e.g. france")
    p_init_proj.add_argument("--display-name", default=None)
    p_init_proj.add_argument("--force", action="store_true")

    p_init_vault = sub.add_parser("init-vault", help="Initialize a clean private vault for another person/owner")
    p_init_vault.add_argument("--target", required=True, help="Target directory for new private vault")
    p_init_vault.add_argument("--owner", required=True, help="Owner name")
    p_init_vault.add_argument("--force", action="store_true")

    p_intake = sub.add_parser("intake", help="Read-only passive intake of external business markdown into vault")
    p_intake.add_argument("--source", required=True, help="Path to external markdown file (read-only)")
    p_intake.add_argument("--project", required=True, help="Project name, e.g. italy")
    p_intake.add_argument("--type", default="milestone", choices=sorted(VALID_DOC_TYPES))
    p_intake.add_argument("--stage", default="draft", choices=sorted(VALID_STAGES))
    p_intake.add_argument("--doc-id", default=None)
    p_intake.add_argument("--title", default=None)
    p_intake.add_argument("--impact", default="")
    p_intake.add_argument("--tags", default="")
    p_intake.add_argument("--sanitized", action="store_true", help="Mark incoming doc as already sanitized")
    p_intake.add_argument("--feishu-path", default=None)

    p_inbox = sub.add_parser("intake-inbox", help="Batch-ingest markdown files dropped in vault/inbox/ as drafts")
    p_inbox.add_argument("--default-project", default="general")

    sub.add_parser("pull-drafts", help="Read-only pull of changed drafts from vault/config/watch-sources.json")
    sub.add_parser("pull-feishu", help="Pull newly uploaded Feishu Wiki docs into Kanban 'to_absorb' column")

    p_search = sub.add_parser("search", help="Unified search across local hub, skills, and personal Feishu Wiki")
    p_search.add_argument("query", help="Search keywords (Chinese or English)")
    p_search.add_argument("--project", default=None)
    p_search.add_argument("--include-feishu", action="store_true", help="Also live-search Feishu Wiki via OpenAPI")
    p_search.add_argument("--limit", type=int, default=10)

    p_cskill = sub.add_parser("create-skill", help="Create a custom named Skill bound to hub+Feishu search and auto-framing")
    p_cskill.add_argument("name", help="Custom skill name, e.g. italy-copilot or my-hub-mentor")
    p_cskill.add_argument("--desc", default="")
    p_cskill.add_argument("--project", default="")
    p_cskill.add_argument("--level", default="L2", choices=["L1", "L2", "L3"])
    p_cskill.add_argument("--no-feishu", action="store_true")
    p_cskill.add_argument("--no-auto-frame", action="store_true")
    p_cskill.add_argument("--extra", default="")

    p_iskill = sub.add_parser("install-skill", help="Install a named Skill to global Antigravity / Codex skill dirs")
    p_iskill.add_argument("name", help="Skill name to install")
    p_iskill.add_argument("--cli", default="antigravity,codex")
    p_iskill.add_argument("--apply", action="store_true", help="Actually write to global CLI skill directories")

    sub.add_parser("index", help="Rebuild thin redlines index and cross-project mistake highlight map")
    sub.add_parser("govern", help="Run cross-project data governance audit")

    p_promote = sub.add_parser("promote", help="Promote a recurring mistake domain into a SKILL.md draft")
    p_promote.add_argument("domain", help="Domain tag, e.g. boundary-null-guard")

    p_archive = sub.add_parser("archive-mistake", help="Update mistake entry status (deprecated/promoted/active)")
    p_archive.add_argument("--project", required=True)
    p_archive.add_argument("--id", required=True, help="Mistake entry ID, e.g. M-ITALY-001")
    p_archive.add_argument("--status", default="deprecated", choices=["deprecated", "promoted", "active"])

    p_sync = sub.add_parser("sync", help="Milestone-gated sanitized idempotent sync to configured sink")
    p_sync.add_argument("--project", default=None)
    p_sync.add_argument("--doc-id", default=None)
    p_sync.add_argument("--sink", default=None, choices=["local-mirror", "feishu-wiki"])
    p_sync.add_argument("--dry-run", action="store_true")
    p_sync.add_argument("--no-indexes", action="store_true", help="Skip syncing redlines & cross-project summary docs")

    p_doc = sub.add_parser("doctor", help="Run hub health checks")
    p_doc.add_argument("--sink", default=None, choices=["local-mirror", "feishu-wiki"])

    p_link = sub.add_parser("link", help="Preview or opt-in export skills for Antigravity / Codex / WorkBuddy")
    p_link.add_argument("--cli", default="antigravity,codex,workbuddy")
    p_link.add_argument("--target", default=None, help="Explicit output directory (required when --apply is set)")
    p_link.add_argument("--apply", action="store_true", help="Actually write mapped files into --target")

    p_serve = sub.add_parser("serve", help="Start local Personal Hub Web Dashboard")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)

    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config()

    handlers = {
        "init-project": cmd_init_project,
        "init-vault": cmd_init_vault,
        "intake": cmd_intake,
        "intake-inbox": cmd_intake_inbox,
        "pull-drafts": cmd_pull_drafts,
        "pull-feishu": cmd_pull_feishu,
        "search": cmd_search,
        "create-skill": cmd_create_skill,
        "install-skill": cmd_install_skill,
        "index": cmd_index,
        "govern": cmd_govern,
        "promote": cmd_promote,
        "archive-mistake": cmd_archive_mistake,
        "sync": cmd_sync,
        "doctor": cmd_doctor,
        "link": cmd_link,
        "serve": cmd_serve,
    }
    return handlers[args.command](args, config)


if __name__ == "__main__":
    raise SystemExit(main())
