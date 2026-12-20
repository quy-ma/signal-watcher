from signal_watcher.citecheck import claim_status, parse, render_check

BRIEF = """# Brief: Test

**Question:** Q?

## Key facts
- Fact one is true [1]
- Fact two needs two sources [1][2]
- Uncited fact

## Data points
- 42% of things, 2025 [3]

## Counter-evidence
- Contrary point [2]

## Open questions
- Not checked [1]

## Sources
[1] Page one: https://example.com/one
[2] Page two: https://example.com/two).
"""


def test_parse_claims_and_sources():
    claims, sources = parse(BRIEF)
    assert [c.refs for c in claims] == [[1], [1, 2], [], [3], [2]]   # open questions not checked
    assert sources == {1: "https://example.com/one", 2: "https://example.com/two"}


def test_render_flags_and_counts():
    claims, _ = parse(BRIEF)
    results = [
        {"claim": claims[0], "url": "u1", "verdict": "supported", "evidence": "q"},
        {"claim": claims[1], "url": "u1", "verdict": "not_found", "evidence": ""},
        {"claim": claims[1], "url": "u2", "verdict": "supported", "evidence": "q"},  # any source supports -> ok
        {"claim": claims[2], "url": None, "verdict": "uncited", "evidence": ""},
        {"claim": claims[3], "url": None, "verdict": "bad_ref", "evidence": "[3] not in Sources"},
        {"claim": claims[4], "url": "u2", "verdict": "partly", "evidence": "q"},
    ]
    assert claim_status(results)[claims[1].line] == "supported"
    out, stats = render_check(BRIEF, results)
    assert stats["claims"] == 5 and stats["supported"] == 2
    assert "- Uncited fact **[❌ no citation]**" in out
    assert "**Citation check:** 2 of 5" in out
