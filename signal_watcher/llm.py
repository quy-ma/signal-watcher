"""Thin wrapper around the Claude API: structured calls plus cost/trace logging.

Every model call goes through `LLM.parse`, which records model, tokens,
cost, latency and errors. `RunLog.write` appends one line per run to
runs.jsonl, so cost is visible from the first run.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeVar

import anthropic
from pydantic import BaseModel

SCORER_MODEL = "claude-haiku-5-5"    # cheap, high volume: one call per item
WRITER_MODEL = "claude-sonnet-5-5"   # mid tier: one call per digest

# USD per million tokens (input, output). Haiku 5.5 rate is for prompts under 100K tokens.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
}

T = TypeVar("T", bound=BaseModel)


WEB_SEARCH_USD = 10 / 1000   # $10 per 1,000 searches


class Refused(Exception):
    """The model declined the request (stop_reason == 'refusal')."""


@dataclass
class Call:
    step: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_s: float
    error: str | None = None
    tool_calls: int = 0


@dataclass
class RunLog:
    command: str
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    started: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    calls: list[Call] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def cost_usd(self) -> float:
        return round(sum(c.cost_usd for c in self.calls), 6)

    def write(self, path: Path) -> dict:
        tokens_in = sum(c.input_tokens for c in self.calls)
        tokens_out = sum(c.output_tokens for c in self.calls)
        record = {
            "run_id": self.run_id,
            "command": self.command,
            "started": self.started,
            "model_calls": len(self.calls),
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "cost_usd": self.cost_usd,
            "latency_s": round(sum(c.latency_s for c in self.calls), 2),
            "stats": self.stats,
            "errors": self.errors + [f"{c.step}: {c.error}" for c in self.calls if c.error],
            "calls": [asdict(c) for c in self.calls],
        }
        with path.open("a") as f:
            f.write(json.dumps(record) + "\n")
        return record


def cost(model: str, input_tokens: int, output_tokens: int) -> float:
    pin, pout = PRICES.get(model, (0.0, 0.0))
    return (input_tokens * pin + output_tokens * pout) / 1_000_000


class LLM:
    def __init__(self, log: RunLog, client: anthropic.Anthropic | None = None):
        self.client = client or anthropic.Anthropic()
        self.log = log

    def research(self, *, step: str, model: str, system: str, user: str, tools: list,
                 effort: str = "medium", max_tokens: int = 32000, max_resumes: int = 4) -> str:
        """Run one turn with server-side tools (web search/fetch). Returns the final text.

        The server runs the search loop itself; if it hits its iteration limit it
        returns stop_reason "pause_turn", and we send the conversation back to resume.
        """
        messages = [{"role": "user", "content": user}]
        texts: list[str] = []
        for _ in range(max_resumes + 1):
            t0 = time.monotonic()
            try:
                extra = ({"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
                         if model == WRITER_MODEL else {})
                with self.client.beta.messages.stream(
                    model=model, max_tokens=max_tokens, system=system, messages=messages,
                    tools=tools, output_config={"effort": effort}, **extra,
                ) as stream:
                    resp = stream.get_final_message()
            except anthropic.APIError as e:
                self.log.calls.append(Call(step, model, 0, 0, 0.0, time.monotonic() - t0, f"{type(e).__name__}: {e}"))
                raise
            u = resp.usage
            stu = getattr(u, "server_tool_use", None)
            searches = getattr(stu, "web_search_requests", 0) or 0
            fetches = getattr(stu, "web_fetch_requests", 0) or 0
            served = getattr(resp, "model", model) or model
            self.log.calls.append(Call(
                step, served, u.input_tokens + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0),
                u.output_tokens,
                cost(served, u.input_tokens + (u.cache_creation_input_tokens or 0), u.output_tokens)
                + (u.cache_read_input_tokens or 0) * PRICES.get(served, (0, 0))[0] / 10 / 1_000_000
                + searches * WEB_SEARCH_USD,
                round(time.monotonic() - t0, 2), tool_calls=searches + fetches))
            texts += [b.text for b in resp.content if b.type == "text"]
            if resp.stop_reason == "refusal":
                self.log.calls[-1].error = "refusal"
                raise Refused(step)
            if resp.stop_reason != "pause_turn":
                return "".join(texts)
            messages.append({"role": "assistant", "content": resp.content})
        raise RuntimeError(f"{step}: still paused after {max_resumes} resumes")

    def parse(self, *, step: str, model: str, system: str, user: str, schema: type[T],
              effort: str = "low", max_tokens: int = 4000) -> T:
        kwargs = dict(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=schema,
            output_config={"effort": effort},
        )
        if model == WRITER_MODEL:
            # If Sonnet 5.5 declines, the API retries on a fallback model inside the same call.
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"
        t0 = time.monotonic()
        try:
            resp = self.client.beta.messages.parse(**kwargs)
        except anthropic.APIError as e:
            self.log.calls.append(Call(step, model, 0, 0, 0.0, time.monotonic() - t0, f"{type(e).__name__}: {e}"))
            raise
        served = getattr(resp, "model", model) or model
        u = resp.usage
        call = Call(step, served, u.input_tokens, u.output_tokens,
                    cost(served, u.input_tokens, u.output_tokens), round(time.monotonic() - t0, 2))
        self.log.calls.append(call)
        if resp.stop_reason == "refusal":
            call.error = "refusal"
            raise Refused(step)
        if resp.parsed_output is None:
            call.error = f"no parsed output (stop_reason={resp.stop_reason})"
            raise ValueError(call.error)
        return resp.parsed_output
