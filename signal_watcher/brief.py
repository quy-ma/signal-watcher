"""Stage 3: research brief writer (Sonnet + web search/fetch), then a citation check.

    question or digest item -> research loop -> brief markdown -> citation check -> briefs/<slug>.md
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from .citecheck import check_citations, render_check
from .llm import LLM, WRITER_MODEL

MARKER = "# Brief:"

SYSTEM = """You are a research assistant for a writer. You do the research; the writer does the writing. \
Never write essay prose, intros, or conclusions. Output a research brief only.

Process: search the web, open the most relevant primary sources (official data, papers, \
regulators, filings) with web_fetch, and look for evidence that cuts AGAINST the obvious answer too. \
Prefer primary sources over news coverage. Only cite pages you actually opened or that search returned.

Citation rules (strict, they are checked automatically afterwards):
- Every factual bullet ends with one or more markers like [1] or [2][5].
- Each bullet makes ONE claim that a reader could verify on the cited page.
- Numbers must match the source exactly, with the date or period they refer to.
- If you could not find support for something, put it under Open questions, not under facts.

When done, output the brief in exactly this Markdown format and nothing after it:

# Brief: <short title>

**Question:** <the question, restated precisely>

## Key facts
- <claim> [n]

## Data points
- <number, unit, period, what it measures> [n]

## Counter-evidence
- <evidence that complicates or contradicts the obvious answer> [n]

## Open questions
- <what the evidence does not settle, and what would settle it>

## Sources
[1] <title>: <full URL>
[2] ...
"""

TOOLS = [
    {"type": "web_search_20260318", "name": "web_search", "max_uses": 8},
    {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 8, "max_content_tokens": 20000},
]


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "brief"


def question_from_item(row) -> str:
    return (f"Research this signal for the writer: \"{row['title']}\" ({row['link']}). "
            f"Why it was flagged: {row['reason']} What is actually new here, what does the "
            f"underlying evidence show, and what cuts against it?")


def write_brief(llm: LLM, question: str) -> str:
    raw = llm.research(step="brief", model=WRITER_MODEL, system=SYSTEM, user=question,
                       tools=TOOLS, effort="medium")
    i = raw.rfind(MARKER)
    if i < 0:
        raise ValueError("model did not return a brief in the expected format")
    return raw[i:].strip()


def run_brief(llm: LLM, question: str, out_dir: Path, slug: str | None = None,
              check: bool = True) -> tuple[Path, dict]:
    brief = write_brief(llm, question)
    stats: dict = {}
    if check:
        results = check_citations(llm, brief)
        brief, stats = render_check(brief, results)
    title = brief.splitlines()[0].removeprefix(MARKER).strip()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    path = out_dir / f"{stamp}-{slug or slugify(title)}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(brief + "\n")
    return path, stats
