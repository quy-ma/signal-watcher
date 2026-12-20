"""Command line entry point.

    python -m signal_watcher watch                  # weekly run: fetch, score, digest
    python -m signal_watcher watch --since-days 28  # backfill the last 4 weeks
    python -m signal_watcher watch --dry-run        # no API calls (fake scores), for testing
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import digest
from .config import load_sources, load_themes
from .fetch import fetch_source
from .llm import LLM, RunLog
from .score import score_unscored
from .store import Store

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="signal_watcher")
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch", help="fetch, score, and write this week's digest")
    w.add_argument("--since-days", type=int, default=7)
    w.add_argument("--sources", type=Path, default=ROOT / "sources.yaml")
    w.add_argument("--themes", type=Path, default=ROOT / "themes.md")
    w.add_argument("--db", type=Path, default=ROOT / "data" / "watcher.db")
    w.add_argument("--out", type=Path, default=ROOT / "digests")
    w.add_argument("--runs", type=Path, default=ROOT / "runs.jsonl")
    w.add_argument("--candidates", type=int, default=15, help="top-scored items sent to the writer")
    w.add_argument("--min-score", type=int, default=5, help="items below this never reach the digest")
    w.add_argument("--dry-run", action="store_true", help="use fake scores instead of the API")
    b = sub.add_parser("brief", help="research a digest item or a question into a cited brief")
    b.add_argument("ask", help="a digest item ID (16 hex chars) or a free-text question")
    b.add_argument("--db", type=Path, default=ROOT / "data" / "watcher.db")
    b.add_argument("--out", type=Path, default=ROOT / "briefs")
    b.add_argument("--runs", type=Path, default=ROOT / "runs.jsonl")
    b.add_argument("--no-check", action="store_true", help="skip the citation check")
    ev = sub.add_parser("eval", help="prepare or run the essay eval")
    ev.add_argument("step", choices=["prepare", "run"])
    ev.add_argument("--only", nargs="*", help="run only these case slugs")
    ev.add_argument("--runs", type=Path, default=ROOT / "runs.jsonl")
    c = sub.add_parser("check-sources", help="try every feed in sources.yaml and write sources-status.md")
    c.add_argument("--sources", type=Path, default=ROOT / "sources.yaml")
    c.add_argument("--out", type=Path, default=ROOT / "sources-status.md")
    args = p.parse_args(argv)
    if args.cmd == "brief":
        return run_brief_cmd(args, argv)
    if args.cmd == "eval":
        from . import evaluate
        log = RunLog(command=" ".join(argv if argv is not None else sys.argv[1:]))
        llm = LLM(log)
        code = 0
        try:
            if args.step == "prepare":
                evaluate.prepare(llm, ROOT / "evals" / "essays.yaml", ROOT / "evals" / "cases.json")
            else:
                rows = evaluate.run(llm, ROOT / "evals" / "cases.json", ROOT / "evals" / "briefs",
                                    ROOT / "evals" / "results.md", args.only)
                log.stats.update(cases=len(rows), failed=sum(1 for r in rows if "error" in r))
        except Exception as e:
            log.errors.append(f"eval {args.step} failed: {e}")
            code = 1
        rec = log.write(args.runs)
        print(f"eval {args.step}: {rec['model_calls']} model calls, ${rec['cost_usd']:.4f}; errors: {rec['errors']}")
        return code
    if args.cmd == "check-sources":
        from .config import load_sources as _ls
        from .fetch import check_feed
        rows = ["# Source status", "", f"_Checked {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC._", "",
                "| Source | On | Items in feed | Newest | Full text? | Problem |", "|---|---|---|---|---|---|"]
        for s in _ls(args.sources, include_disabled=True):
            r = check_feed(s)
            rows.append(f"| {s.id} | {'yes' if s.enabled else 'no'} | {r['entries']} | {r['newest'] or ''} | "
                        f"{r['avg_chars']} chars | {r['error'] or ''} |")
        args.out.write_text("\n".join(rows) + "\n")
        print(args.out.read_text())
        return 0

    now = datetime.now(timezone.utc)
    since = now - timedelta(days=args.since_days)
    log = RunLog(command=" ".join(argv if argv is not None else sys.argv[1:]))
    themes = load_themes(args.themes)
    store = Store(args.db)

    # 1. Fetch + dedupe
    fetched = new = 0
    for src in load_sources(args.sources):
        items, err = fetch_source(src, since, open_articles=not args.dry_run)
        if err:
            log.errors.append(err)
        fetched += len(items)
        new += store.add_new(items)
    log.stats.update(fetched=fetched, new=new)

    if args.dry_run:
        from .fake import FakeLLM
        llm = FakeLLM(log)
    else:
        llm = LLM(log)

    # 2. Score
    log.stats.update(score_unscored(llm, store, themes))
    if log.stats["score_failed"] and not log.stats["scored"]:
        # Every call failed: almost always a missing key or an outage. Fail loudly
        # (red X in Actions) instead of committing an empty digest. Items stay
        # unscored and are retried on the next run.
        rec = log.write(args.runs)
        print(f"error: all {log.stats['score_failed']} scoring calls failed; no digest written", file=sys.stderr)
        for e in rec["errors"][:3]:
            print(f"  {e}", file=sys.stderr)
        return 1

    # 3. Digest
    candidates = store.candidates(since.isoformat(), args.candidates, args.min_score)
    picks = digest.choose(llm, themes, candidates) if candidates else []
    name = digest.week_name(now) + ("-dryrun" if args.dry_run else "")
    window = f"{since:%b %d} to {now:%b %d, %Y}"
    path = args.out / f"{name}.md"
    digest.write(path, digest.render(name, themes, candidates, picks, window, log))
    if not args.dry_run:
        store.mark_in_digest([pk.item_id for pk in picks], name)
    log.stats.update(candidates=len(candidates), picked=len(picks), digest=str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path))

    rec = log.write(args.runs)
    print(f"digest: {path}")
    print(f"fetched {fetched}, new {new}, scored {log.stats['scored']}, picked {len(picks)}; "
          f"{rec['model_calls']} model calls, ${rec['cost_usd']:.4f}, {rec['latency_s']}s")
    for e in rec["errors"]:
        print(f"warning: {e}", file=sys.stderr)
    return 0


def run_brief_cmd(args, argv) -> int:
    import re
    from .brief import question_from_item, run_brief
    log = RunLog(command=" ".join(argv if argv is not None else sys.argv[1:]))
    ask = args.ask.strip()
    if re.fullmatch(r"[0-9a-f]{16}", ask):
        row = Store(args.db).db.execute("SELECT * FROM items WHERE id=?", (ask,)).fetchone()
        if row is None:
            print(f"error: no digest item with ID {ask}", file=sys.stderr)
            return 2
        question, slug = question_from_item(row), None
    else:
        question, slug = ask, None
    try:
        path, stats = run_brief(LLM(log), question, args.out, slug, check=not args.no_check)
    except Exception as e:
        log.errors.append(f"brief failed: {e}")
        rec = log.write(args.runs)
        print(f"error: {e} (${rec['cost_usd']:.4f} spent)", file=sys.stderr)
        return 1
    log.stats.update(stats, brief=str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path))
    rec = log.write(args.runs)
    print(f"brief: {path}")
    print(f"citations: {stats.get('supported')} of {stats.get('claims')} confirmed; "
          f"{rec['model_calls']} model calls, ${rec['cost_usd']:.4f}, {rec['latency_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
