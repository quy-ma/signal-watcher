# signal-watcher

A research agent for a weekly newsletter. Every Monday it reads 11 free sources, scores each new item
against five themes, and writes a top-5 digest. On request it turns any digest item, or any question,
into a research brief with sources. Then it opens every cited page and checks the claim is actually
there. Claims it can't confirm are flagged in the brief, not quietly kept.

Python and the Claude API directly. No agent framework.

## Before / after

| | Before (by hand) | After |
|---|---|---|
| Weekly scan of the sources | ~30 minutes a week (author's estimate) | One scheduled run: 64 items scored, 5 picked, **$0.04**, under 2 minutes |
| Research for essays | 2 to 6 hours a week (author's estimate) | One brief in **~2 minutes** for **$0.12 to $0.70**, with every citation checked |
| Knowing which claims to trust | Re-read every source | The citation check marks each claim confirmed, partly supported, not found, or unopenable |

Costs come from `runs.jsonl`, which logs tokens, dollars, latency and errors for every run.

## Does it work? A small eval

The test set is five past essays from [The Marketplace](https://quyma.substack.com), one per theme.
For each essay, the model first writes down the research question the essay answers, without its
conclusion, plus the 10 to 12 external facts the essay actually used (`evals/cases.json`). The brief
writer then gets **only the question**, never the essay. Two scores:

- **Citation accuracy:** claims confirmed on the page they cite, divided by all claims.
- **Coverage:** the essay's facts the brief also found. A full find counts 1, a partial one counts 0.5.

| Essay | Citation accuracy | Coverage | Cost | Time |
|---|---|---|---|---|
| Market River Theory | 44% of 25 claims | 5% | $0.69 | 1.6 min |
| Robots Are the New Peasants | 27% of 30 | 10% | $0.47 | 2.1 min |
| Why Doesn't GDP Count What You Do Yourself? | 24% of 33 | 4% | $0.66 | 2.1 min |
| Who Gets to Hold the Fire? | 50% of 42 | 23% | $0.58 | 2.0 min |
| America's Wealth Is Standing Water | 38% of 37 | 17% | $0.67 | 2.0 min |
| **Average** | **37%** | **12%** | **$0.61** | **2.0 min** |

Full per-claim and per-fact grades are in [`evals/results.md`](evals/results.md) and `evals/briefs/`.

**What the numbers say:**
- **Where the 167 claims landed:** 37% were confirmed, 14% partly supported, 19% not found on the
  cited page, and 29% couldn't be checked. Most of the unchecked ones were PDFs or sites that refuse
  scripts. Leaving out the claims that couldn't be opened, 52% were fully confirmed and 72% at least
  partly.
- **The check is the point.** About one claim in five cited a page that doesn't say it. Without
  the check, those would have gone into a draft looking just as solid as the rest.
- **Low coverage is real, and partly by design.** The essays lean on the writer's own choice of
  examples, such as Mamluk slave-soldiers, a 1927 levee dynamiting, and beavers in Devon. A neutral
  research question doesn't lead there. The agent finds evidence; it doesn't replace the writer's
  taste in what to look for.
- **Fixed after this run:** PDFs are now read directly, and the fallback fetcher gets 3 attempts
  instead of 1. The table above is from before that fix and hasn't been rerun yet.

## How it works

```
sources.yaml ─fetch─▶ SQLite (dedupe) ─score: Haiku, 1 call/item─▶ items scoring 5+
themes.md ──────────────────────────────────────────────────────────────┤
                                           pick 5 + why: Sonnet, 1 call ▼
                                                         digests/YYYY-Www.md

digest item ID or question ─▶ research: Sonnet + web search + web fetch ─▶ draft brief
   ─▶ citation check: open each cited page (Python; Claude web_fetch as fallback),
      Haiku judges each claim ─▶ briefs/DATE-slug.md (flags inline + check table)

every run ─▶ runs.jsonl (model calls, tokens, cost, latency, errors)
```

## Design choices

- **No framework.** The pipeline is short, so a framework would hide more than it saves. The research
  loop is about 40 lines, including resuming when the server pauses a long search.
- **The cheap model does the volume, the mid model does the judgment.** Haiku scores items and checks
  citations. Sonnet picks the digest and writes briefs.
- **Code owns structure, the model owns judgment.** Dedupe, date windows, the score cutoff, digest
  layout, parsing claims and fetching pages are all plain Python. The model only scores, picks,
  researches and judges. If it returns an item ID that doesn't exist, the code drops it.
- **Fail loudly, degrade softly.** One broken feed or failed call is logged and skipped. A run where
  every call fails exits non-zero, which shows as red in Actions, instead of committing an empty digest.
- **Respect the sources.** Three planned sources (FTC, BLS, one Substack) refuse automated readers with
  HTTP 403, so they're switched off, not worked around. See `sources-status.md`.
- **Cost visible from day one.** `runs.jsonl` is committed with every run.

## Run it

GitHub → **Actions** tab:
- **weekly digest** runs every Monday by itself. "Run workflow" runs it now. Set days to 28 for a backfill.
- **research brief**: "Run workflow", then paste a digest item ID or type a question.
- **eval**: `prepare` reads the essays once; `run` writes and grades the five briefs (about $3).
- **check sources**: tests every feed and rewrites `sources-status.md`.

Locally:

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...                     # or: ant auth login
python -m signal_watcher watch --since-days 28   # digest, 4-week backfill
python -m signal_watcher brief "What happened to BNPL late fees in 2026?"
python -m signal_watcher brief db36d8f609332614  # brief from a digest item
python -m signal_watcher watch --dry-run         # no API calls
python -m pytest -q
```

## Configure

- `themes.md`: the five themes. Each `## id: Name` heading and its paragraph is the scoring rubric.
- `sources.yaml`: the sources. Set `enabled: true` or `false`.

## v2 ideas (parked, not the backlog)

- Score each story inside a newsletter roundup separately, instead of one score per issue.
- Cap picks per source, so one prolific feed (NBER) can't fill the digest.
- Email the digest.
