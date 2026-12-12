"""Offline stand-in for LLM, used by --dry-run and tests. Makes no API calls."""
from __future__ import annotations

import hashlib

from .digest import DigestPicks, Pick
from .llm import Call, RunLog


class FakeLLM:
    def __init__(self, log: RunLog):
        self.log = log

    def parse(self, *, step, model, system, user, schema, **_):
        self.log.calls.append(Call(step, f"fake:{model}", 0, 0, 0.0, 0.0))
        if schema is DigestPicks:
            ids = [line.split("id=")[1].split(" ")[0] for line in user.splitlines() if "id=" in line]
            return DigestPicks(picks=[Pick(item_id=i, why_it_matters="(dry run: no model call)") for i in ids[:5]])
        # deterministic pseudo-score from the title
        h = int(hashlib.sha256(user.encode()).hexdigest(), 16)
        theme = schema.model_fields["theme"].annotation.__args__[h % 5]
        return schema(theme=theme, score=h % 11, reason="(dry run: no model call)")
