"""Load sources.yaml and themes.md."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class Source:
    id: str
    name: str
    url: str
    themes: list[str] = field(default_factory=list)
    enabled: bool = True


@dataclass
class Theme:
    id: str
    name: str
    description: str


def load_sources(path: Path, include_disabled: bool = False) -> list[Source]:
    data = yaml.safe_load(path.read_text())
    sources = [Source(**s) for s in data["sources"]]
    return sources if include_disabled else [s for s in sources if s.enabled]


_HEADING = re.compile(r"^## ([a-z0-9-]+): (.+)$", re.MULTILINE)


def load_themes(path: Path) -> list[Theme]:
    text = path.read_text()
    matches = list(_HEADING.finditer(text))
    themes = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        themes.append(Theme(m.group(1), m.group(2).strip(), text[m.end():end].strip()))
    if not themes:
        raise ValueError(f"No '## id: Name' theme headings found in {path}")
    return themes


def themes_as_prompt(themes: list[Theme]) -> str:
    return "\n\n".join(f"[{t.id}] {t.name}\n{t.description}" for t in themes)
