"""Stage 2: pick the top 5 and write the digest (Sonnet, one call per run)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from .config import Theme, themes_as_prompt
from .llm import LLM, WRITER_MODEL

SYSTEM = """You edit a weekly signal digest for a writer. From the scored candidates, pick the \
5 that matter most for the themes below (fewer if fewer are worth reading). Prefer variety \
across themes when scores are close. For each pick, write ONE plain sentence on why it matters \
for its theme: the concrete change or data point, not a summary of the article. \
Do not write essay prose, intros, or conclusions.

Themes:
{themes}"""


class Pick(BaseModel):
    item_id: str
    why_it_matters: str = Field(description="One sentence, under 35 words")


class DigestPicks(BaseModel):
    picks: list[Pick] = Field(max_length=5)


def choose(llm: LLM, themes: list[Theme], candidates) -> list[Pick]:
    lines = [
        f"- id={r['id']} | theme={r['theme']} | score={r['score']} | {r['title']}\n"
        f"  scorer note: {r['reason']}\n  summary: {(r['summary'] or '')[:500]}"
        for r in candidates
    ]
    picks = llm.parse(step="digest", model=WRITER_MODEL,
                      system=SYSTEM.format(themes=themes_as_prompt(themes)),
                      user="Candidates:\n" + "\n".join(lines),
                      schema=DigestPicks, effort="medium", max_tokens=8000).picks
    valid = {r["id"] for r in candidates}
    return [p for p in picks if p.item_id in valid]  # drop any invented ids


def render(name: str, themes: list[Theme], candidates, picks: list[Pick], window: str, run) -> str:
    by_id = {r["id"]: r for r in candidates}
    names = {t.id: t.name for t in themes}
    out = [f"# Signal digest {name}", "", f"_Window: {window}. Run `{run.run_id}`._", ""]
    if not picks:
        out.append("No items cleared the bar this week.")
    for n, p in enumerate(picks, 1):
        r = by_id[p.item_id]
        out += [
            f"## {n}. {r['title']}",
            f"**Theme:** {names.get(r['theme'], r['theme'])} · **Score:** {r['score']}/10 · "
            f"**Source:** {r['source_id']} · **ID:** `{r['id']}`",
            "",
            p.why_it_matters,
            "",
            f"<{r['link']}>",
            "",
        ]
    return "\n".join(out)


def week_name(when: datetime) -> str:
    y, w, _ = when.isocalendar()
    return f"{y}-W{w:02d}"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
