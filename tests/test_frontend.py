import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML_PATH = ROOT / "frontend" / "viewer.html"


def read_html() -> str:
    return HTML_PATH.read_text()


def inline_script(source: str) -> str:
    match = re.search(r"<script>(.*?)</script>", source, re.DOTALL)
    assert match is not None
    return match.group(1)


def test_frontend_exposes_both_view_modes_and_data_fallback():
    source = read_html()

    assert 'data-mode="cards"' in source
    assert 'data-mode="list"' in source
    assert 'id="root-filter"' in source
    assert 'id="search"' in source
    assert 'id="file-input"' in source
    assert 'const DATA_URL = "../data/working/india-2024/annotation_units.json";' in source
    assert "Annotation JSON not found." in source
    assert "EVENT ID /" in source
    assert "/api/articles/by-url?url=" in source
    assert "/api/articles/fetch" in source
    assert 'method: "POST"' in source
    assert "Fetch article text" in source
    assert "Queued" in source
    assert "memberCount" not in source


def test_inline_javascript_parses():
    result = subprocess.run(
        ["node", "--check"],
        input=inline_script(read_html()),
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stderr == ""


DEMO_PATH = ROOT / "frontend" / "demo.html"


def test_demo_journey_is_key_driven():
    source = DEMO_PATH.read_text()
    for section in ("hero", "journey", "ask"):
        assert f'id="{section}"' in source
    for gone in ("problem", "how", "trust"):
        assert f'id="{gone}"' not in source
    assert 'fetch("/static/demo-journey.json")' in source
    assert source.count("data-stage=") == 10
    for key in ('"ArrowRight"', '"ArrowLeft"', '"PageDown"', '"PageUp"'):
        assert key in source, key
    assert "prefers-reduced-motion" in source
    assert "scale_2000.md" in source


def test_demo_query_handles_every_answer_and_works_offline():
    source = DEMO_PATH.read_text()
    assert "/static/demo-featured.json" in source
    assert "status === 'clarify'" in source and "status === 'no_match'" in source
    assert "implied=true" in source
    assert '<script src="https://cdnjs.cloudflare.com/ajax/libs/d3/7.9.0/d3.min.js"' in source
    assert "saved answer" in source
    assert 'e.key === "/"' in source and '"123".includes(e.key)' in source


def test_demo_review_fixes():
    source = DEMO_PATH.read_text()
    # implied links: the default view's hidden count is shown, and the claim stays honest
    assert "hidden_implied" in source
    assert "hidden until a person checks them" not in source
    # a 200 with {"error": ...} falls back like a failed fetch; stale answers are dropped
    assert "if (d.error) throw" in source and "reqId" in source
    # only http(s) source links are rendered as links
    assert 'p === "https:" || p === "http:"' in source and "webUrl(e.source_urls[0])" in source


def test_demo_survives_a_stalled_network():
    import json
    source = DEMO_PATH.read_text()
    # a hung request gives up and falls back instead of "Searching…" forever
    assert "AbortSignal.timeout(" in source
    # chips are in the markup, so they show even if the saved answers never load
    featured = json.loads((ROOT / "frontend" / "demo-featured.json").read_text())["questions"]
    for f in featured:
        assert f'data-q="{f["q"]}" data-dir="{f["direction"]}"' in source, f["q"]


def test_demo_network_panel_really_hides():
    # `hidden` is an HTML property; on an <svg> assigning it is a no-op, so the panel
    # kept showing the previous answer's network. Use the attribute plus a CSS rule.
    source = DEMO_PATH.read_text()
    assert "net.hidden =" not in source
    assert "#net[hidden] { display: none; }" in source


def test_demo_browse_every_protest_and_follow_any_event():
    source = DEMO_PATH.read_text()
    # browse: the full topic list for the current direction and view, filterable
    assert "/api/explain/topics?direction=" in source
    assert 'id="browse"' in source and 'id="browse-filter"' in source
    # follow: every event card asks about that exact event
    assert 'data-node="${esc(n.id)}"' in source and 'qs.set("node"' in source
    # an event with nothing recorded before/after it offers the other direction
    assert "See what it led to" in source and "See what caused it" in source


def test_demo_back_retraces_the_walk():
    source = DEMO_PATH.read_text()
    # every question asked (not a step back) is remembered, with its direction
    assert 'id="back"' in source and "trail.push({ q, cluster, node, dir })" in source
    # Back re-asks the previous step in its own direction without re-recording it
    assert "if (prev.dir !== direction) setDirection(prev.dir);" in source
    assert "ask(prev.q, prev.cluster, prev.node, true)" in source


def test_demo_journey_review_fixes():
    source = DEMO_PATH.read_text()
    # a 404 or bad journey file is a failed load, not data
    assert "r.ok ? r.json()" in source and "Loading the walkthrough" in source
    # the march's date is not hardcoded (it marched on 13 Feb; 12 Feb is when it was announced)
    assert "12 Feb 2024" not in source
    # leaving step 10 cancels its pending handoff, so the query runs once
    assert "function toAsk() {\n  stopAll();" in source
    # a mouse click on Back or a step button does not capture later Space presses
    assert "currentTarget.blur()" in source


def test_demo_says_what_a_question_names_that_the_graph_lacks():
    source = DEMO_PATH.read_text()
    # names the missing words, offers the closest story, and only shows it when asked
    assert "d.missing" in source and "d.closest" in source
    assert "Show the closest story" in source
    assert "ask(q, d.closest.cluster)" in source


def test_demo_shows_matched_words_and_the_2024_limit():
    source = DEMO_PATH.read_text()
    assert "d.matched" in source and "Matched your words" in source
    assert "d.outside_2024" in source and "covers 2024 only" in source


def test_demo_journey_links_the_real_article():
    source = DEMO_PATH.read_text()
    # steps 1-3 name the India Post article; each mention opens it in a new tab
    assert source.count("articleLink(") >= 4
    assert 'target="_blank" rel="noopener"' in source


def test_demo_can_rank_without_favouring_widely_reported_causes():
    source = DEMO_PATH.read_text()
    assert 'id="evidence-rank"' in source and "rank=evidence" in source
    assert "p.less_reported" in source and "p.outlets" in source
