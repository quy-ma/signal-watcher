"""Citation check: open every cited page and confirm each claim is actually there.

Deterministic parts (parsing claims, fetching pages) are plain Python. The model
(Haiku, cheap) only judges whether the page text supports each claim. Anything it
can't confirm is flagged in the brief, never silently kept.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from .fetch import page_text
from .llm import LLM, SCORER_MODEL, Refused

CITE = re.compile(r"\[(\d+)\]")
SOURCE_LINE = re.compile(r"^\[(\d+)\]\s*(.*?)(https?://\S+)\s*$")
CHECKED_SECTIONS = ("## Key facts", "## Data points", "## Counter-evidence")
PAGE_LIMIT = 60_000  # characters of page text sent to the judge


@dataclass
class Claim:
    line: str        # the bullet exactly as written
    text: str        # bullet without markers
    refs: list[int]


class Verdict(BaseModel):
    verdict: Literal["supported", "partly", "not_found"]
    evidence: str  # short quote from the page, or why not found


class Verdicts(BaseModel):
    results: list[Verdict]


def parse(brief: str) -> tuple[list[Claim], dict[int, str]]:
    sources, claims, section = {}, [], None
    for line in brief.splitlines():
        if line.startswith("## "):
            section = line.strip()
            continue
        m = SOURCE_LINE.match(line.strip())
        if section == "## Sources" and m:
            sources[int(m.group(1))] = m.group(3).rstrip(").,")
        elif section in CHECKED_SECTIONS and line.lstrip().startswith("- "):
            refs = [int(r) for r in CITE.findall(line)]
            claims.append(Claim(line, CITE.sub("", line.lstrip()[2:]).strip(), refs))
    return claims, sources




JUDGE = """You check citations. For each numbered claim, decide whether the PAGE TEXT supports it.
supported = the page states it (numbers and dates must match).
partly = the page supports part of it, or the numbers/dates differ.
not_found = the page does not say it.
Give a short exact quote as evidence when supported or partly. Return one result per claim, in order."""


FETCH_JUDGE = JUDGE + """
Open the URL with web_fetch first. Then answer with ONLY a JSON object, no other text:
{"results": [{"verdict": "supported|partly|not_found", "evidence": "..."}]}
If the page cannot be opened, answer {"error": "<why>"}."""


def judge_via_web_fetch(llm: LLM, url: str, numbered: str) -> list[Verdict]:
    """Fallback for pages plain Python can't read (PDFs, some sites): Claude's own
    web_fetch tool opens the page, then the model judges."""
    text = llm.research(step="citecheck-fetch", model=SCORER_MODEL, system=FETCH_JUDGE,
                        user=f"URL: {url}\n\nCLAIMS:\n{numbered}",
                        tools=[{"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 3,
                                "max_content_tokens": 30000}],
                        effort="low", max_tokens=8000)
    blob = text[text.find("{"): text.rfind("}") + 1]
    data = json.loads(blob)
    if "error" in data:
        raise ValueError(data["error"])
    return Verdicts.model_validate(data).results


def check_citations(llm: LLM, brief: str) -> list[dict]:
    claims, sources = parse(brief)
    results = []
    by_url: dict[str, list[Claim]] = {}
    for c in claims:
        if not c.refs:
            results.append({"claim": c, "url": None, "verdict": "uncited", "evidence": ""})
        for r in c.refs:
            url = sources.get(r)
            if url is None:
                results.append({"claim": c, "url": None, "verdict": "bad_ref", "evidence": f"[{r}] not in Sources"})
            else:
                by_url.setdefault(url, []).append(c)
    for url, cs in by_url.items():
        numbered = "\n".join(f"{i + 1}. {c.text}" for i, c in enumerate(cs))
        try:
            text = page_text(url)
        except Exception as first:
            try:
                v = judge_via_web_fetch(llm, url, numbered)
            except Exception as e:
                why = f"{first}; web_fetch: {e}"[:160]
                results += [{"claim": c, "url": url, "verdict": "unreachable", "evidence": why} for c in cs]
                continue
        else:
            try:
                v = llm.parse(step="citecheck", model=SCORER_MODEL, system=JUDGE,
                              user=f"CLAIMS:\n{numbered}\n\nPAGE TEXT ({url}):\n{text}",
                              schema=Verdicts, effort="low", max_tokens=4000).results
            except (Refused, Exception) as e:
                results += [{"claim": c, "url": url, "verdict": "unchecked", "evidence": str(e)[:120]} for c in cs]
                continue
        if len(v) != len(cs):
            llm.log.errors.append(f"citecheck {url}: {len(v)} verdicts for {len(cs)} claims")
        for c, verdict in zip(cs, v):
            results.append({"claim": c, "url": url, "verdict": verdict.verdict, "evidence": verdict.evidence})
    return results


def claim_status(results: list[dict]) -> dict[str, str]:
    """A claim counts as supported if ANY of its cited pages supports it."""
    rank = {"supported": 0, "partly": 1, "not_found": 2, "unreachable": 3, "unchecked": 3, "bad_ref": 4, "uncited": 5}
    best: dict[str, str] = {}
    for r in results:
        line = r["claim"].line
        if line not in best or rank[r["verdict"]] < rank[best[line]]:
            best[line] = r["verdict"]
    return best


FLAGS = {"partly": "⚠️ partly supported", "not_found": "❌ not found on cited page",
         "unreachable": "❔ source could not be opened", "unchecked": "❔ not checked",
         "bad_ref": "❌ cites a missing source", "uncited": "❌ no citation"}


def render_check(brief: str, results: list[dict]) -> tuple[str, dict]:
    status = claim_status(results)
    lines = []
    for line in brief.splitlines():
        flag = FLAGS.get(status.get(line, "supported"))
        lines.append(f"{line} **[{flag}]**" if flag else line)
    counts: dict[str, int] = {}
    for v in status.values():
        counts[v] = counts.get(v, 0) + 1
    total = len(status)
    ok = counts.get("supported", 0)
    summary = (f"**Citation check:** {ok} of {total} claims confirmed on the cited page"
               + "".join(f", {n} {FLAGS[k].split(' ', 1)[1]}" for k, n in counts.items() if k != "supported")
               + ". Flagged claims are marked inline.")
    out = "\n".join(lines)
    head, _, rest = out.partition("\n")
    table = ["", "## Citation check", "", "| Claim | Source | Result | Evidence |", "|---|---|---|---|"]
    for r in results:
        ev = r["evidence"].replace("|", "/").replace("\n", " ")[:160]
        table.append(f"| {r['claim'].text[:90]} | {r['url'] or ''} | {r['verdict']} | {ev} |")
    stats = {"claims": total, "supported": ok, "accuracy": round(ok / total, 3) if total else None, **counts}
    return head + "\n\n" + summary + "\n" + rest + "\n" + "\n".join(table), stats
