"""Stage 1: score each new item against the themes (Haiku, one call per item)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .config import Theme, themes_as_prompt
from .llm import LLM, SCORER_MODEL, Refused

SYSTEM = """You score news items for a writer who tracks five themes about how markets and \
systems shape people's lives. Score how strongly the item is a SIGNAL for one theme: \
new evidence, a rule change, data, or a decision, not commentary that merely mentions the topic.

Scale: 0-2 unrelated, 3-4 loosely related, 5-6 relevant, 7-8 strong signal, 9-10 rare, \
must-read evidence. Most items should score below 5. Use "none" if no theme fits.

Themes:
{themes}"""


class Score(BaseModel):
    theme: str = Field(description="Theme id from the list, or 'none'")
    score: int = Field(ge=0, le=10)
    reason: str = Field(description="One sentence: what the signal is and why it fits the theme")


def make_schema(themes: list[Theme]) -> type[BaseModel]:
    ids = tuple(t.id for t in themes) + ("none",)

    class ThemeScore(Score):
        theme: Literal[ids]  # type: ignore[valid-type]

    return ThemeScore


def score_item(llm: LLM, themes: list[Theme], schema, title: str, source: str, summary: str) -> Score:
    user = f"Source: {source}\nTitle: {title}\n\nSummary:\n{summary or '(no summary in feed)'}"
    return llm.parse(step="score", model=SCORER_MODEL,
                     system=SYSTEM.format(themes=themes_as_prompt(themes)),
                     user=user, schema=schema, effort="low", max_tokens=2000)


def score_unscored(llm: LLM, store, themes: list[Theme]) -> dict:
    schema = make_schema(themes)
    done = skipped = 0
    for row in store.unscored():
        try:
            s = score_item(llm, themes, schema, row["title"], row["source_id"], row["summary"])
        except Refused:
            llm.log.errors.append(f"score refused: {row['link']}")
            skipped += 1
            continue
        except Exception as e:  # keep going; the item stays unscored and is retried next run
            llm.log.errors.append(f"score failed for {row['link']}: {e}")
            skipped += 1
            continue
        store.save_score(row["id"], s.theme, s.score, s.reason, SCORER_MODEL)
        done += 1
    return {"scored": done, "score_failed": skipped}
