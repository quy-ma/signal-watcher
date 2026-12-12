"""End-to-end test on a local fixture feed, with no API calls."""
import json
from pathlib import Path

from signal_watcher.__main__ import main
from signal_watcher.config import load_sources, load_themes

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"


def run(tmp_path, *extra):
    return main(["watch", "--dry-run", "--min-score", "0",
                 "--sources", str(FIX / "sources.yaml"),
                 "--db", str(tmp_path / "w.db"),
                 "--out", str(tmp_path / "digests"),
                 "--runs", str(tmp_path / "runs.jsonl"), *extra])


def test_config_files_parse():
    assert [t.id for t in load_themes(ROOT / "themes.md")] == [
        "coordination", "market-river", "blast-radius", "velocity", "life-currencies"]
    assert len(load_sources(ROOT / "sources.yaml", include_disabled=True)) == 14
    assert len(load_sources(ROOT / "sources.yaml")) == 1  # weekend 1: one source on


def test_end_to_end_writes_digest_and_run_log(tmp_path):
    assert run(tmp_path) == 0
    digest = next((tmp_path / "digests").glob("*.md")).read_text()
    assert digest.count("\n## ") == 5            # top 5
    assert "Old item outside the window" not in digest
    rec = json.loads((tmp_path / "runs.jsonl").read_text().splitlines()[-1])
    assert rec["stats"]["fetched"] == 5 and rec["stats"]["new"] == 5
    assert rec["model_calls"] == 6               # 5 scores + 1 digest


def test_second_run_dedupes(tmp_path):
    run(tmp_path)
    run(tmp_path)
    rec = json.loads((tmp_path / "runs.jsonl").read_text().splitlines()[-1])
    assert rec["stats"]["new"] == 0 and rec["stats"]["scored"] == 0


def test_broken_feed_does_not_crash(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("sources:\n  - {id: bad, name: Bad, url: /nonexistent/feed.xml, enabled: true}\n")
    assert main(["watch", "--dry-run", "--sources", str(bad), "--db", str(tmp_path / "w.db"),
                 "--out", str(tmp_path / "d"), "--runs", str(tmp_path / "r.jsonl")]) == 0
    rec = json.loads((tmp_path / "r.jsonl").read_text())
    assert rec["errors"]


def test_all_scores_failing_exits_nonzero(tmp_path, monkeypatch):
    import signal_watcher.fake as fake
    def boom(self, **kw):
        raise RuntimeError("no key")
    monkeypatch.setattr(fake.FakeLLM, "parse", boom)
    assert run(tmp_path) == 1
    assert not (tmp_path / "digests").exists()
