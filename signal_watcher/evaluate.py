"""Small eval: can the brief writer find what Quy actually used in past essays?

prepare: read each essay once and record (a) the research question it answers, phrased
         without its conclusion, and (b) the key facts and data it relied on. Saved to
         evals/cases.json and committed, so the test set is fixed and reviewable.
run:     for each case, write a brief from the question alone (the writer never sees the
         essay), run the citation check, then grade coverage of the essay's facts.

Rubric
- Citation accuracy = claims confirmed on their cited page / all checked claims.
- Coverage = (facts found + 0.5 x facts partly found) / facts the essay used.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from .brief import run_brief
from .fetch import page_text
from .llm import LLM, WRITER_MODEL


class Case(BaseModel):
    question: str = Field(description="The research question the essay answers, neutral, without its conclusion")
    facts: list[str] = Field(description="5-10 key facts or data points the essay relies on, each one sentence")


PREP = """You build an evaluation set. Given an essay, write:
1. question: the factual research question a research assistant would have been asked BEFORE the essay \
was written. Neutral wording. Do not reveal the essay's argument or conclusion. One or two sentences.
2. facts: the 5-10 most important external facts, data points, or studies the essay relies on \
(not its opinions). One sentence each, with numbers and dates as the essay gives them."""


class FactGrade(BaseModel):
    grade: Literal["found", "partly", "missing"]
    note: str


class Grades(BaseModel):
    results: list[FactGrade]


GRADE = """You grade a research brief against a list of facts a writer actually used. For each fact, \
in order: found = the brief states it or equivalent evidence; partly = related evidence but missing \
the key number or specifics; missing = not in the brief. Short note each."""


def prepare(llm: LLM, essays_file: Path, out: Path) -> dict:
    cases = {}
    for e in yaml.safe_load(essays_file.read_text())["essays"]:
        try:
            text = page_text(e["url"])
            c = llm.parse(step="eval-prepare", model=WRITER_MODEL, system=PREP,
                          user=f"ESSAY ({e['url']}):\n{text}", schema=Case, effort="medium")
        except Exception as first:
            # Substack refuses plain scripts (403); Claude's web_fetch tool can read it.
            llm.log.errors.append(f"eval prepare {e['slug']}: {first}; using web_fetch")
            out_text = llm.research(
                step="eval-prepare-fetch", model=WRITER_MODEL,
                system=PREP + '\nOpen the essay URL with web_fetch first. Then answer with ONLY a JSON object: '
                              '{"question": "...", "facts": ["...", "..."]}',
                user=f"ESSAY URL: {e['url']}",
                tools=[{"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 2}],
                effort="medium", max_tokens=16000)
            c = Case.model_validate_json(out_text[out_text.find("{"): out_text.rfind("}") + 1])
        cases[e["slug"]] = {"url": e["url"], "theme": e["theme"], **c.model_dump()}
    out.write_text(json.dumps(cases, indent=2) + "\n")
    return cases


def run(llm: LLM, cases_file: Path, briefs_dir: Path, results_md: Path, only: list[str] | None = None) -> list[dict]:
    cases = json.loads(cases_file.read_text())
    rows = []
    for slug, c in cases.items():
        if only and slug not in only:
            continue
        cost0, t0 = llm.log.cost_usd, time.monotonic()
        try:
            path, stats = run_brief(llm, c["question"], briefs_dir, slug=slug)
            brief = path.read_text()
            facts = "\n".join(f"{i + 1}. {f}" for i, f in enumerate(c["facts"]))
            g = llm.parse(step="eval-grade", model=WRITER_MODEL, system=GRADE,
                          user=f"FACTS:\n{facts}\n\nBRIEF:\n{brief}", schema=Grades, effort="low").results
            found = sum(1 for x in g if x.grade == "found")
            partly = sum(1 for x in g if x.grade == "partly")
            coverage = (found + 0.5 * partly) / len(c["facts"])
            rows.append({"slug": slug, "url": c["url"], "brief": path.name, "claims": stats.get("claims"),
                         "accuracy": stats.get("accuracy"), "facts": len(c["facts"]), "found": found,
                         "partly": partly, "coverage": round(coverage, 3),
                         "cost_usd": round(llm.log.cost_usd - cost0, 4), "minutes": round((time.monotonic() - t0) / 60, 1),
                         "grades": [x.model_dump() for x in g]})
        except Exception as ex:
            llm.log.errors.append(f"eval {slug}: {ex}")
            rows.append({"slug": slug, "url": c["url"], "error": str(ex)[:200]})
    write_results(rows, results_md)
    return rows


def write_results(rows: list[dict], path: Path) -> None:
    ok = [r for r in rows if "error" not in r]
    lines = ["# Eval results", "",
             "Each brief was written from the essay's research question alone; the writer never saw the essay.", "",
             "| Essay | Citation accuracy | Coverage of essay's facts | Cost | Time |", "|---|---|---|---|---|"]
    for r in rows:
        if "error" in r:
            lines.append(f"| [{r['slug']}]({r['url']}) | error: {r['error']} | | | |")
            continue
        acc = f"{r['accuracy']:.0%} of {r['claims']} claims" if r["accuracy"] is not None else "n/a"
        lines.append(f"| [{r['slug']}]({r['url']}) | {acc} | {r['coverage']:.0%} ({r['found']} found, "
                     f"{r['partly']} partly, of {r['facts']}) | ${r['cost_usd']:.2f} | {r['minutes']} min |")
    if ok:
        accs = [r["accuracy"] for r in ok if r["accuracy"] is not None]
        lines.append(f"| **Average** | **{sum(accs) / len(accs):.0%}** | **{sum(r['coverage'] for r in ok) / len(ok):.0%}** | "
                     f"**${sum(r['cost_usd'] for r in ok) / len(ok):.2f}** | **{sum(r['minutes'] for r in ok) / len(ok):.1f} min** |")
    lines += ["", "## Per-fact grades", ""]
    for r in ok:
        lines.append(f"**{r['slug']}**")
        lines += [f"- {g['grade']}: {g['note']}" for g in r["grades"]]
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    (path.with_suffix(".json")).write_text(json.dumps(rows, indent=2) + "\n")
