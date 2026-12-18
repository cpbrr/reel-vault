"""Turn Instagram saves into a searchable Obsidian second brain."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from reel_vault import __version__
from reel_vault.config import Config, load_config
from reel_vault.fetch import session
from reel_vault.network import NetworkDown
from reel_vault.state import State

SECRET_ENV_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "NTFY_TOPIC")


def cmd_status(cfg: Config, args: argparse.Namespace) -> int:
    with State(cfg.paths.state_db) as state:
        counts = state.counts()
        print(f"profile:   {cfg.profile}")
        print(f"state:     {cfg.paths.state_db}")
        for profile in cfg.paths.browser_profiles():
            account = account_label(profile)
            done = "complete" if state.backfill_complete(account) else "not complete"
            print(f"backfill:  {done} ({account or 'first account'})")
        print(f"last fetch: {state.get_meta('last_fetch_at', 'never')}")
        print(f"posts:     {sum(counts.values())}")
        for status, n in sorted(counts.items()):
            print(f"  {status:<12} {n}")
    return 0


def cmd_doctor(cfg: Config, args: argparse.Namespace) -> int:
    ok = True

    def check(label: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        ok &= passed
        print(f"[{'ok' if passed else 'XX'}] {label}{f'  ({detail})' if detail else ''}")

    print(f"profile {cfg.profile}, home {cfg.paths.home}")
    for tool in cfg.required_tools:
        check(f"tool {tool}", shutil.which(tool) is not None)
    for var in SECRET_ENV_VARS:
        # Presence only: never print secret values.
        check(f"env {var}", bool(os.environ.get(var)), "set" if os.environ.get(var) else "missing")
    check("vault dir", cfg.paths.vault_dir.is_dir(), str(cfg.paths.vault_dir))

    if not args.offline and shutil.which("claude"):
        from reel_vault.analyze.claude import ClaudeError, check_auth

        try:
            check("claude login", True, check_auth())
        except ClaudeError as e:
            check("claude login", False, str(e))

    profiles = cfg.paths.browser_profiles()
    if not profiles:
        check("instagram session", False, "missing, run `reel-vault login`")
    for profile in profiles:
        label = f"instagram session {account_label(profile) or '(first account)'}"
        if args.offline:
            check(label, True, "browser profile present, not verified (--offline)")
            continue
        try:
            with session.open_session(profile) as browser:
                check(label, True, f"logged in as {browser.username}")
        except (session.SessionError, session.InstagramError) as e:
            check(label, False, str(e))
    return 0 if ok else 1


def cmd_login(cfg: Config, args: argparse.Namespace) -> int:
    target = cfg.paths.browser_profile
    if args.add:
        target = cfg.paths.secrets_dir / "ig-browser-new"
    username = session.login(target)
    if args.add:  # named after the account, so its posts can be told apart
        named = target.with_name(f"ig-browser-{username}")
        if named.exists():
            shutil.rmtree(target)
            print(f"error: @{username} is already logged in ({named})", file=sys.stderr)
            return 2
        target = target.rename(named)
    print(f"Logged in as @{username}. The browser profile is saved in {target}")
    print("Treat this folder like a password: anyone with it can use the account.")
    return 0


def account_label(profile: Path) -> str:
    """"" for the first account (ig-browser), else the username in ig-browser-<username>."""
    return profile.name.removeprefix("ig-browser").removeprefix("-")


def each_account(cfg: Config):
    """(account label, logged-in browser) for every account, one browser open at a time."""
    profiles = cfg.paths.browser_profiles()
    if not profiles:
        raise session.SessionError("No Instagram login yet. Run `reel-vault login` first.")
    for profile in profiles:
        with session.open_session(profile) as browser:
            print(f"Logged in as @{browser.username}", file=sys.stderr)
            yield account_label(profile), browser


def fetch_saved(cfg: Config, state: State, loader, *, account: str = "", limit: int | None, dry_run: bool) -> int:
    """Walk saves, record new ones as pending. Returns the number of new posts."""
    from reel_vault.fetch.instagram import SavedScan, iter_saved

    # Until one full walk has finished, never stop early (see State.backfill_complete).
    stop_after = cfg.fetch.stop_after_known if state.backfill_complete(account) else 0
    limit = limit if limit is not None else cfg.fetch.max_posts_per_run
    scan = SavedScan(iter_saved(loader), state.is_known, stop_after_known=stop_after, limit=limit)

    seen = new = 0
    for post, is_new in scan:
        seen += 1
        new += is_new
        if is_new and not dry_run:
            state.add_post(post, account)
        caption = " ".join(post.caption.split())[:60]
        print(
            f"{'NEW ' if is_new else '    '} {post.kind:<8} {post.posted_at:%Y-%m-%d} "
            f"@{post.owner:<20} {post.shortcode:<12} {caption}"
        )

    if not dry_run:
        if scan.reached_end:
            state.mark_backfill_complete(account)
        state.set_meta("last_fetch_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))

    stopped = "end of saves" if scan.reached_end else scan.stop_reason
    verb = "would add" if dry_run else "added"
    print(f"{seen} scanned, {new} new ({verb}), stopped: {stopped}", file=sys.stderr)
    return new


def cmd_fetch(cfg: Config, args: argparse.Namespace) -> int:
    with State(cfg.paths.state_db) as state:
        for account, loader in each_account(cfg):
            fetch_saved(cfg, state, loader, account=account, limit=args.limit, dry_run=args.dry_run)
    return 0


def build_pipeline(cfg: Config, state: State, loader, *, analyze: bool = True):
    from reel_vault.analyze.analyzer import ClaudeAnalyzer
    from reel_vault.analyze.enricher import AgentReachEnricher
    from reel_vault.pipeline import Pipeline
    from reel_vault.transcribe.base import make_transcriber

    enricher = None
    if analyze:
        if shutil.which("agent-reach"):
            enricher = AgentReachEnricher(cfg.analyze_model)
        else:
            print("agent-reach not on PATH: mentioned tools won't be looked up", file=sys.stderr)
    return Pipeline(
        cfg,
        state,
        loader,
        make_transcriber(cfg.transcribe_model),
        ClaudeAnalyzer(cfg.analyze_model, cfg.subfolder_categories) if analyze else None,
        enricher=enricher,
    )


def cmd_run(cfg: Config, args: argparse.Namespace) -> int:
    status = 0
    with State(cfg.paths.state_db) as state:
        for account, loader in each_account(cfg):
            if not args.no_fetch:
                fetch_saved(cfg, state, loader, account=account, limit=None, dry_run=False)
            # Media lookups go through the account that saved the post.
            only = [c for c in state.queued_for(account) if not args.only or c in args.only]
            if not only:
                continue
            report = build_pipeline(cfg, state, loader).process(limit=args.limit or 0, only=only)
            status = max(status, print_report(report))
            if report.stopped:
                break
    return status


def cmd_pull(cfg: Config, args: argparse.Namespace) -> int:
    from reel_vault.state import Status

    failed, stopped = [], None
    with State(cfg.paths.state_db) as state:
        for account, loader in each_account(cfg):
            if not args.no_fetch:
                fetch_saved(cfg, state, loader, account=account, limit=None, dry_run=False)
            # Media lookups go through the account that saved the post.
            if not (only := state.queued_for(account)):
                continue
            pipeline = build_pipeline(cfg, state, loader, analyze=False)
            report = pipeline.process(limit=args.limit or 0, only=only, stop_after=Status.TRANSCRIBED)
            failed += report.failed
            if stopped := report.stopped:
                break
        counts = state.counts()
    print(f"\n{len(failed)} failed; ready to analyze: {counts.get(Status.TRANSCRIBED, 0)}, "
          f"still to download: {counts.get(Status.PENDING, 0) + counts.get(Status.MEDIA, 0)}")
    for shortcode, error in failed:
        print(f"  FAILED {shortcode}: {error}")
    if stopped:
        print(f"Stopped early: {stopped}")
    return 1 if stopped or failed else 0


def cmd_analyze(cfg: Config, args: argparse.Namespace) -> int:
    started = time.monotonic()
    with State(cfg.paths.state_db) as state:
        pipeline = build_pipeline(cfg, state, loader=None)
        report = pipeline.analyze_parallel(limit=args.limit or 0, workers=args.workers, follow=args.follow)
    elapsed = time.monotonic() - started
    done = len(report.written) + len(report.failed)
    print(f"\n{done} posts in {elapsed / 60:.1f} min with {args.workers} workers"
          + (f" ({elapsed / done:.1f}s per post)" if done else ""))
    return print_report(report)


def cmd_reanalyze(cfg: Config, args: argparse.Namespace) -> int:
    with State(cfg.paths.state_db) as state:
        shortcodes = state.reset_for_reanalysis(args.shortcodes or None)
        print(f"re-analyzing {len(shortcodes)} written posts", file=sys.stderr)
        if not shortcodes:
            return 0
        # Works from the saved transcript; Instagram isn't contacted.
        report = build_pipeline(cfg, state, loader=None).process(only=shortcodes)
    return print_report(report)


def cmd_rerender(cfg: Config, args: argparse.Namespace) -> int:
    from reel_vault.pipeline import Pipeline

    with State(cfg.paths.state_db) as state:
        n = Pipeline(cfg, state, loader=None, transcriber=None, analyzer=None).rerender()
    print(f"{n} notes rewritten in {cfg.paths.vault_dir}")
    return 0


def print_report(report) -> int:
    print(f"\n{len(report.written)} written, {len(report.failed)} failed")
    for category, title in report.written:
        print(f"  [{category}] {title}")
    for shortcode, error in report.failed:
        print(f"  FAILED {shortcode}: {error}")
    if report.stopped:
        print(f"Stopped early: {report.stopped}")
    if report.usage:
        u = report.usage
        tokens_in = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
        print(f"Claude: {tokens_in / 1000:.0f}k tokens in, {u.get('output_tokens', 0) / 1000:.0f}k out, "
              f"${u.get('cost_usd', 0):.2f} API-equivalent (subscription, not billed)")
    return 1 if report.stopped or report.failed else 0


def cmd_categories_merge(cfg: Config, args: argparse.Namespace) -> int:
    import json

    from reel_vault.categories import Registry
    from reel_vault.pipeline import Pipeline

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    registry = Registry(cfg.categories_file)
    with State(cfg.paths.state_db) as state:
        if state.seeded_count():
            # Their notes can't be re-rendered into new folders, so state and vault would split.
            print("error: categories merge can't move notes added by seed-from-vault", file=sys.stderr)
            return 2
        renames = {old: new for new, spec in plan.items() for old in spec.get("from", [])}
        changed = state.rename_categories(renames)
        registry.merge(plan, state.category_counts())
        registry.save()
        print(f"{changed} posts re-labelled; {len(registry.categories)} categories now")
        # Moves notes into their new folders and rebuilds the index pages; keeps My notes.
        n = Pipeline(cfg, state, loader=None, transcriber=None, analyzer=None, registry=registry).rerender()
    print(f"{n} notes rewritten in {cfg.paths.vault_dir}")
    return 0


def cmd_seed(cfg: Config, args: argparse.Namespace) -> int:
    from reel_vault.categories import Registry
    from reel_vault.vault.seed import seed

    if not cfg.paths.vault_dir.is_dir():
        print(f"error: no vault at {cfg.paths.vault_dir}", file=sys.stderr)
        return 2
    registry = Registry(cfg.categories_file)
    with State(cfg.paths.state_db) as state:
        if state.counts():
            print("error: state already has posts; seed-from-vault only fills an empty state", file=sys.stderr)
            return 2
        n = seed(state, registry, cfg.paths.vault_dir)
        registry.save()
        # Every save up to the last run is now known, so fetch may stop early again.
        state.mark_backfill_complete()
    print(f"{n} notes recorded as written, {len(registry.categories)} categories, from {cfg.paths.vault_dir}")
    return 0


def cmd_prune(cfg: Config, args: argparse.Namespace) -> int:
    from functools import partial

    from reel_vault.categories import Registry
    from reel_vault.pipeline import keeps
    from reel_vault.vault.reshape import prune
    from reel_vault.vault.writer import VaultWriter

    if not cfg.keep_categories:
        print("error: the profile has no [vault] keep list, so every category keeps its notes", file=sys.stderr)
        return 2
    writer = VaultWriter(cfg.paths.vault_dir)
    registry = Registry(cfg.categories_file)
    with State(cfg.paths.state_db) as state:
        converted, has_my_notes = prune(state, writer, partial(keeps, cfg))
        writer.write_indexes(state.written(), {c.name: c.description for c in registry.categories})
    print(f"{converted} notes replaced by index lines; full notes kept for: {', '.join(cfg.keep_categories)}")
    for path in has_my_notes:
        print(f"  left as a note (you wrote under My notes): {path}")
    return 0


def cmd_sort_subfolders(cfg: Config, args: argparse.Namespace) -> int:
    from reel_vault.categories import Registry
    from reel_vault.vault.reshape import sort_subfolders
    from reel_vault.vault.writer import VaultWriter

    registry = Registry(cfg.categories_file)
    with State(cfg.paths.state_db) as state:
        for category in cfg.subfolder_categories:
            moved = sort_subfolders(state, registry, cfg.paths.vault_dir, category, cfg.analyze_model)
            found = registry.find(category)
            print(f"{category}: {moved} notes moved into {', '.join(found.subfolders) if found else 'no subfolders'}")
        VaultWriter(cfg.paths.vault_dir).write_indexes(
            state.written(), {c.name: c.description for c in registry.categories}
        )
    return 0


def cmd_skip(cfg: Config, args: argparse.Namespace) -> int:
    with State(cfg.paths.state_db) as state:
        if args.undo:
            print(f"{state.unskip()} skipped posts back to pending")
        else:
            print(f"{state.skip_after(args.after)} saves after #{args.after} skipped")
    return 0


def cmd_retry(cfg: Config, args: argparse.Namespace) -> int:
    with State(cfg.paths.state_db) as state:
        print(f"{state.retry_failed()} failed posts reset to pending")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="reel-vault", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("-p", "--profile", help="profile name or path to .toml (default: $REEL_VAULT_PROFILE or local)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show pipeline state").set_defaults(func=cmd_status)

    doctor = sub.add_parser("doctor", help="check tools, secrets, vault and IG session")
    doctor.add_argument("--offline", action="store_true", help="don't contact Instagram")
    doctor.set_defaults(func=cmd_doctor)

    login = sub.add_parser("login", help="log in to Instagram in a browser window (saved for later runs)")
    login.add_argument("--add", action="store_true", help="log in to one more account; pull and run cover all of them")
    login.set_defaults(func=cmd_login)

    fetch = sub.add_parser("fetch", help="record new saved posts as pending")
    fetch.add_argument("--dry-run", action="store_true", help="list only, don't record")
    fetch.add_argument("--limit", type=int, help="stop after N posts (overrides profile)")
    fetch.set_defaults(func=cmd_fetch)

    run = sub.add_parser("run", help="fetch new saves, then transcribe, analyze and write notes")
    run.add_argument("--limit", type=int, help="process at most N posts this run")
    run.add_argument("--no-fetch", action="store_true", help="only process posts already recorded")
    run.add_argument("--only", nargs="+", metavar="SHORTCODE", help="process just these recorded posts")
    run.set_defaults(func=cmd_run)

    pull = sub.add_parser("pull", help="fetch saves, download and transcribe them; analyze later with run")
    pull.add_argument("--limit", type=int, help="download at most N posts this run")
    pull.add_argument("--no-fetch", action="store_true", help="only download posts already recorded")
    pull.set_defaults(func=cmd_pull)

    analyze = sub.add_parser("analyze", help="Claude stages only, several posts at a time (no Instagram)")
    analyze.add_argument("--limit", type=int, help="analyze at most N posts")
    analyze.add_argument("--workers", type=int, default=4, help="parallel claude processes (default 4)")
    analyze.add_argument("--follow", action="store_true", help="wait for a running pull to make more posts ready")
    analyze.set_defaults(func=cmd_analyze)

    reanalyze = sub.add_parser("reanalyze", help="re-run Claude on written posts and rewrite their notes")
    reanalyze.add_argument("shortcodes", nargs="*", metavar="SHORTCODE", help="default: all written posts")
    reanalyze.set_defaults(func=cmd_reanalyze)

    sub.add_parser(
        "rerender", help="rewrite all notes from saved data (new naming/template); keeps My notes"
    ).set_defaults(func=cmd_rerender)

    categories = sub.add_parser("categories", help="manage the emergent categories")
    categories_sub = categories.add_subparsers(dest="categories_command", required=True)
    merge = categories_sub.add_parser(
        "merge", help='apply a merge plan JSON {"New": {"description": "...", "from": ["Old", ...]}}'
    )
    merge.add_argument("plan", help="path to the merge plan JSON")
    merge.set_defaults(func=cmd_categories_merge)

    sub.add_parser(
        "prune", help="replace full notes outside the profile's [vault] keep list with index lines"
    ).set_defaults(func=cmd_prune)
    sub.add_parser(
        "sort-subfolders", help="sort existing notes of the [vault] subfolders categories into subfolders"
    ).set_defaults(func=cmd_sort_subfolders)
    sub.add_parser(
        "seed-from-vault", help="rebuild an empty state from the notes already in the vault"
    ).set_defaults(func=cmd_seed)

    skip = sub.add_parser("skip", help="leave old saves out: skip unprocessed saves after position N")
    how_skip = skip.add_mutually_exclusive_group(required=True)
    how_skip.add_argument("--after", type=int, metavar="N", help="keep saves #1..N (newest first), skip the rest")
    how_skip.add_argument("--undo", action="store_true", help="put all skipped posts back to pending")
    skip.set_defaults(func=cmd_skip)

    sub.add_parser("retry", help="reset failed posts to pending").set_defaults(func=cmd_retry)

    return parser


def main(argv: list[str] | None = None) -> int:
    # Captions are full of emoji; don't crash on a non-UTF-8 console or pipe.
    # Line buffering keeps stdout/stderr in order when piped (e.g. journald).
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

    args = build_parser().parse_args(argv)
    cfg = load_config(args.profile)
    try:
        return args.func(cfg, args)
    except session.SessionError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except NetworkDown as e:
        print(f"error: no connection ({e}). Nothing is lost; run the same command again.", file=sys.stderr)
        return 2
    except session.InstagramError as e:
        # Mid-walk failures (rate limit, session revoked). Posts seen so far are already saved.
        print(f"error: Instagram: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
