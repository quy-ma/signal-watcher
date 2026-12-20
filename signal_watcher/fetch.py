"""Pull items from RSS feeds."""
from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import datetime, timezone

import urllib.request

import feedparser

from .config import Source

USER_AGENT = "signal-watcher/0.1 (+https://github.com)"
_TAGS = re.compile(r"<[^>]+>")


@dataclass
class Item:
    id: str            # stable hash of the link, used for dedupe
    source_id: str
    title: str
    link: str
    published: datetime
    summary: str


def _clean(text: str, limit: int = 12000) -> str:
    text = html.unescape(_TAGS.sub(" ", text or ""))
    return " ".join(text.split())[:limit]


def _published(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return None


SHORT_TEXT = 800  # feeds that only send a teaser: open the article itself


def page_text(url: str, limit: int = 60_000) -> str:
    """Plain text of a web page. Raises on HTTP errors (a 403 means the site
    doesn't want automated readers; callers fall back instead of working around it)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        ctype = r.headers.get("content-type", "")
        if "pdf" in ctype or url.lower().endswith(".pdf"):
            text = pdf_text(r.read(30_000_000), limit)
            if not text:
                raise ValueError("PDF has no extractable text")
            return text
        if "html" not in ctype and "text" not in ctype and "xml" not in ctype:
            raise ValueError(f"not a web page ({ctype.split(';')[0] or 'unknown type'})")
        raw = r.read(3_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style|noscript|svg|nav|header|footer)[^>]*>.*?</\1>", " ", raw)
    return " ".join(html.unescape(_TAGS.sub(" ", raw)).split())[:limit]


def pdf_text(data: bytes, limit: int) -> str:
    import io
    from pypdf import PdfReader
    out, n = [], 0
    for page in PdfReader(io.BytesIO(data)).pages:
        t = page.extract_text() or ""
        out.append(t)
        n += len(t)
        if n > limit:
            break
    return " ".join(" ".join(out).split())[:limit]


def fetch_source(source: Source, since: datetime, open_articles: bool = True) -> tuple[list[Item], str | None]:
    """Return (items newer than `since`, error message or None).

    A broken feed returns an error instead of raising, so one bad source
    never sinks the weekly run.
    """
    feed = feedparser.parse(source.url, agent=USER_AGENT)
    if feed.bozo and not feed.entries:
        return [], f"{source.id}: {feed.get('bozo_exception', 'unparseable feed')}"
    items = []
    for e in feed.entries:
        link = e.get("link")
        # Some feeds (NBER) carry no dates; treat those as published when first seen.
        pub = _published(e) or datetime.now(timezone.utc)
        if not link or pub < since:
            continue
        # Many feeds put a short teaser in <description> and the full post in
        # <content:encoded>. Take whichever is longer so the scorer sees the substance.
        content = (e.get("content") or [{}])[0].get("value", "")
        body = max(e.get("summary", ""), content, key=len)
        text = _clean(body)
        if open_articles and len(text) < SHORT_TEXT:
            try:
                text = page_text(link, 12000) or text
            except Exception:
                pass  # keep the teaser
        items.append(Item(
            id=hashlib.sha256(link.encode()).hexdigest()[:16],
            source_id=source.id,
            title=_clean(e.get("title", ""), 300),
            link=link,
            published=pub,
            summary=text,
        ))
    return items, None


def check_feed(source: Source) -> dict:
    """Health check for one feed: entry count, newest date, average text length."""
    feed = feedparser.parse(source.url, agent=USER_AGENT)
    status = feed.get("status")
    err = None
    if not feed.entries:
        err = f"HTTP {status}" if status and status >= 400 else str(feed.get("bozo_exception", "no entries"))[:80]
    dates = [d for d in (_published(e) for e in feed.entries) if d]
    lengths = [len(_clean(max(e.get("summary", ""), (e.get("content") or [{}])[0].get("value", ""), key=len)))
               for e in feed.entries]
    return {
        "entries": len(feed.entries),
        "newest": max(dates).strftime("%Y-%m-%d") if dates else None,
        "avg_chars": sum(lengths) // len(lengths) if lengths else 0,
        "error": err,
    }
