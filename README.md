# signal-watcher

A weekly research agent that reads a fixed list of free sources, scores every new item against
five themes, and writes a top-5 digest with one line on why each item matters. A second stage
(weekend 2) turns any digest item into a cited research brief.

Built with Python and the Claude API directly: no agent framework. Status: **weekend 1 of 2**
(watcher end to end on one source).

## Before / after

| | Before | After |
|---|---|---|
| Weekly scan of 14 sources | _TBD: hours by hand_ | One cron run, digest lands in `digests/` |
| Cost per weekly run | n/a | _TBD from `runs.jsonl`_ |
| Research brief per essay question | _TBD_ | _Weekend 2_ |

The numbers get filled in from real runs, not estimates.

## How it works

```
sources.yaml ──fetch──▶ SQLite (dedupe) ──score (Haiku, 1 call/item)──▶ top 15
                                                                         │
themes.md ───────────────────────────────────────────────────────────────┤
                                                                         ▼
                                          pick 5 + "why it matters" (Sonnet, 1 call/run)
                                                                         │
                                                  digests/YYYY-Www.md ◀──┘   runs.jsonl (cost, tokens, errors)
```

1. **Fetch.** `feedparser` pulls each enabled feed. Items are keyed by a hash of their link, so a
   re-run never scores the same item twice. A broken feed logs an error and the run continues.
2. **Score.** Claude Haiku 5.5 gives each new item one theme, a 0-10 score, and a one-sentence
   reason, returned as validated JSON (structured outputs). The prompt tells it most items
   should score below 5.
3. **Digest.** Items scoring 5+ go to Claude Sonnet 5.5, which picks up to 5 and writes one
   sentence each. Any item ID the model invents is dropped. The Markdown layout is rendered in
   code, not by the model, so the format never drifts.
4. **Log.** Every run appends one line to `runs.jsonl`: model calls, tokens, cost in USD,
   latency, and every error.

## Design choices

- **No framework.** The pipeline is short enough that a framework would hide more than it saves.
- **Two model tiers.** Scoring is high-volume and simple, so it uses the cheapest model. Choosing
  and explaining the top 5 needs judgment, so it uses a mid-tier model once per run.
- **Code owns structure, the model owns judgment.** Dedupe, date windows, thresholds and the
  digest layout are deterministic Python. The model only scores and picks.
- **Fail soft.** A bad feed, a refused or failed model call: logged, skipped, retried next run.
  Sonnet calls use server-side fallback so a refusal reroutes instead of failing.
- **Cost visible from day one.** `runs.jsonl` is committed with each digest.

## Run it

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...            # or: ant auth login
python -m signal_watcher watch --since-days 28   # 4-week backfill
python -m signal_watcher watch --dry-run         # no API calls, fake scores
python -m pytest -q
```

GitHub Actions runs it every Monday (`.github/workflows/weekly.yml`) and commits the digest.
Add `ANTHROPIC_API_KEY` as a repository secret. Use "Run workflow" for a manual or backfill run.

## Configure

- `themes.md`: the five themes. Each `## id: Name` heading plus its paragraph is the scoring rubric.
- `sources.yaml`: 14 sources; set `enabled: true` to turn one on.

## v2 ideas (parked, not the backlog)

- (empty so far; new ideas go here, not into the build)
