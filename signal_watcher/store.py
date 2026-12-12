"""SQLite: dedupe items across runs and keep their scores."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .fetch import Item

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    link TEXT NOT NULL,
    published TEXT NOT NULL,
    summary TEXT,
    first_seen TEXT NOT NULL DEFAULT (datetime('now')),
    theme TEXT,
    score INTEGER,
    reason TEXT,
    scored_by TEXT,
    digest TEXT
);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def add_new(self, items: list[Item]) -> int:
        """Insert unseen items and refresh ones whose text grew. Returns rows changed."""
        before = self.db.total_changes
        self.db.executemany(
            "INSERT OR IGNORE INTO items (id, source_id, title, link, published, summary)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            # If the feed now gives a fuller text, keep it and rescore (unless already in a digest).
            " ON CONFLICT(id) DO UPDATE SET summary=excluded.summary, score=NULL, theme=NULL, reason=NULL"
            " WHERE length(excluded.summary) > length(items.summary) AND items.digest IS NULL",
            [(i.id, i.source_id, i.title, i.link, i.published.isoformat(), i.summary) for i in items],
        )
        self.db.commit()
        return self.db.total_changes - before

    def unscored(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM items WHERE score IS NULL ORDER BY published").fetchall()

    def save_score(self, item_id: str, theme: str, score: int, reason: str, model: str) -> None:
        self.db.execute(
            "UPDATE items SET theme=?, score=?, reason=?, scored_by=? WHERE id=?",
            (theme, score, reason, model, item_id),
        )
        self.db.commit()

    def candidates(self, since_iso: str, limit: int, min_score: int = 5) -> list[sqlite3.Row]:
        """Top-scored items in the window that no earlier digest has used."""
        return self.db.execute(
            "SELECT * FROM items WHERE score >= ? AND theme != 'none' AND digest IS NULL AND published >= ?"
            " ORDER BY score DESC, published DESC LIMIT ?",
            (min_score, since_iso, limit),
        ).fetchall()

    def mark_in_digest(self, item_ids: list[str], digest_name: str) -> None:
        self.db.executemany("UPDATE items SET digest=? WHERE id=?", [(digest_name, i) for i in item_ids])
        self.db.commit()
