import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from causal_query import (  # noqa: E402
    Graph,
    explain,
    graph_stats,
    ground,
    label,
    without_unchecked_implied,
)


def node(nid, description, kind="event", date="2024-08-17", status="PARENTS_FOUND", actors=()):
    return {"id": nid, "kind": kind, "description": description, "date": date,
            "search_status": status, "actors": list(actors), "locations": []}


def edge(source, target, relation, strength, quote, level=1, quality="explicit", outlets=1):
    return {"id": f"e:{source}>{target}", "source": source, "target": target,
            "relation": relation, "strength": strength, "evidence_quality": quality,
            "corroboration_count": outlets, "temporal_gap_days": 1, "expansion_level": level,
            "evidence": [{"article_id": "1", "start": 0, "end": len(quote), "text": quote}],
            "source_urls": [f"https://example.test/{target[3:]}"],
            "claim_ids": [f"cl:{source}{target}"]}


GRAPH = Graph({
    "nodes": [
        node("ce:boycott", "Doctors boycotted work in protest"),
        node("ce:killing", "rape and murder", date="2024-08-09"),
        node("ce:ima", "IMA call for a one-day boycott"),
        node("cc:violence", "violence against women", kind="condition", date=None,
             status="NO_SUPPORTED_PARENT_FOUND"),
        node("ce:camp", "Farmers camping", status="NOT_YET_REVIEWED", actors=["Farmers"]),
        node("ce:march", "farmers began the march", actors=["farmers"]),
        node("ce:rally", "doctors protest rally in Delhi", date="2024-12-01"),
        node("ce:fees", "fee hike for doctors", date="2024-11-01"),
    ],
    "edges": [
        edge("ce:killing", "ce:boycott", "TRIGGERS", 1.0, "in protest against the rape and murder"),
        edge("ce:ima", "ce:boycott", "MOBILIZES", 1.0, "in response to a call from the IMA"),
        edge("cc:violence", "ce:killing", "MOTIVATES", 2 / 3, "focused on violence against women",
             level=2),
        edge("ce:march", "ce:camp", "TRIGGERS", 1.0, "camping since the march was stopped"),
        edge("ce:fees", "ce:rally", "MOTIVATES", 1.0, "doctors rallied against the fee hike"),
    ],
})


def test_a_question_grounds_to_the_events_it_names():
    g = ground(GRAPH, "Why did doctors boycott work?")
    assert g["status"] == "ok" and g["targets"][0] == "ce:boycott"
    assert ground(GRAPH, "quantum physics")["status"] == "no_match"
    # a place the story never mentions is refused, with the closest story offered
    salem = ground(GRAPH, "Why did doctors in Salem boycott work?")
    assert salem["status"] == "no_match" and salem["missing"] == ["Salem"]


def test_several_matching_clusters_are_asked_back_not_guessed():
    asked = ground(GRAPH, "why did doctors protest")
    assert asked["status"] == "clarify" and len(asked["options"]) == 2
    chosen = ground(GRAPH, "why did doctors protest", cluster=asked["options"][0]["cluster"])
    assert chosen["status"] == "ok"


def test_explanations_cite_only_relations_the_graph_holds():
    r = explain(GRAPH, "Why did doctors boycott work?")
    assert r["status"] == "ok"
    held = {(e["source"], e["target"], e["relation"]) for e in GRAPH.edges.values()}
    for path in r["paths"]:
        for e in path["edges"]:
            assert (e["source"], e["target"], e["relation"]) in held
            assert e["evidence"][0]["text"] in path["text"]  # the quote is the record's own
    # Strong, explicit, direct causes rank above the two-step chain.
    assert [p["nodes"][0]["id"] for p in r["paths"]][:2] == ["ce:ima", "ce:killing"]
    assert r["coverage"]["direct_shown"] == r["coverage"]["direct_total"] == 2
    assert 0 < r["coverage"]["strength_share"] <= 1


def test_coverage_names_what_nobody_searched():
    r = explain(GRAPH, "why are farmers camping", node="ce:camp")
    assert [n["id"] for n in r["coverage"]["not_searched"]] == ["ce:camp"]
    assert explain(GRAPH, "", node="ce:missing")["status"] == "no_match"


def test_answers_are_deterministic_and_labels_drop_repeated_actors():
    q = "Why did doctors boycott work?"
    assert explain(GRAPH, q) == explain(GRAPH, q)
    assert label({"kind": "event", "actors": ["the ED", "ED"],
                  "description": "the ED, ED arrested"}) == "ED arrested"


def test_effects_read_the_same_graph_downstream():
    asked = explain(GRAPH, "what did the violence against women lead to", direction="effects")
    assert asked["status"] == "ok" and asked["scope_note"]
    r = explain(GRAPH, "", node="cc:violence", direction="effects")
    assert r["direction"] == "effects"
    # violence -> killing -> boycott: the chain is reported cause first, ending downstream.
    chains = [[n["id"] for n in p["nodes"]] for p in r["paths"]]
    assert ["cc:violence", "ce:killing", "ce:boycott"] in chains
    held = {(e["source"], e["target"]) for e in GRAPH.edges.values()}
    assert all((e["source"], e["target"]) in held for p in r["paths"] for e in p["edges"])
    assert r["coverage"]["not_searched"] == []  # search status is about causes only
    assert explain(GRAPH, "", node="ce:boycott", direction="effects")["paths"] == []



def test_default_view_hides_only_unchecked_implied_links():
    data = {"nodes": [node("ce:a", "a"), node("ce:b", "b"), node("ce:c", "c"), node("ce:d", "d")],
            "edges": [edge("ce:a", "ce:b", "TRIGGERS", 1.0, "q"),
                      edge("ce:c", "ce:b", "MOTIVATES", 1 / 3, "q", quality="implicit"),
                      {**edge("ce:d", "ce:b", "MOTIVATES", 1 / 3, "q", quality="implicit"),
                       "human_verified": True}]}
    view = without_unchecked_implied(data)
    assert [e["source"] for e in view["edges"]] == ["ce:a", "ce:d"]
    assert view["hidden_implied"] == 1
    assert len(data["edges"]) == 3  # the published graph itself is untouched


def test_graph_stats_counts_the_graph():
    st = graph_stats(GRAPH)
    assert st["links"] == 5 and st["nodes"] == 8
    assert st["by_relation"] == {"MOBILIZES": 1, "MOTIVATES": 2, "TRIGGERS": 2}
    assert st["by_depth"] == {"1": 4, "2": 1}
    assert st["by_evidence"] == {"explicit": 5}
    assert st["protests"] == len(GRAPH.seeds)
    assert st["person_checked"] == 0


def test_featured_snapshot_matches_published_graph():
    import hashlib
    import json
    snap = json.loads((ROOT / "frontend" / "demo-featured.json").read_text())
    published = hashlib.sha256((ROOT / "out" / "causal_graph.json").read_bytes()).hexdigest()
    assert snap["graph_version"] == published
    assert len(snap["questions"]) == 4
    assert all(q["answer"]["status"] == "ok" and q["answer"]["paths"] for q in snap["questions"])


def test_journey_snapshot_is_grounded():
    import hashlib
    import json
    snap = json.loads((ROOT / "frontend" / "demo-journey.json").read_text())
    raw = (ROOT / "out" / "causal_graph.json").read_bytes()
    assert snap["graph_version"] == hashlib.sha256(raw).hexdigest()
    article = snap["article"]
    for span in article["spans"]:
        assert article["text"][span["start"]:span["start"] + len(span["text"])] == span["text"]
    published = json.loads(raw)
    assert len(snap["graph"]["nodes"]) == len(published["nodes"])
    assert len(snap["graph"]["edges"]) == len(published["edges"])
    edge_ids = {e["id"] for e in published["edges"]}
    assert len(snap["story"]["causes"]) == 3
    march = next(n for n in published["nodes"] if n["id"] == snap["story"]["event"])
    assert snap["story"]["records"] == len(march["merged_from"]) + 1  # the survivor counts too
    assert all(c["edge_id"] in edge_ids for c in snap["story"]["causes"])


PUBLISHED = None


def published():
    global PUBLISHED
    if PUBLISHED is None:
        PUBLISHED = Graph.load(ROOT / "out" / "causal_graph.json", implied=False)
    return PUBLISHED


def test_a_name_the_story_lacks_is_refused_not_answered():
    q = "Why were farmers protesting at the Kerala-Pakistan border in February 20258?"
    r = explain(published(), q)
    assert r["status"] == "no_match"
    assert r["missing"] == ["Kerala", "Pakistan", "20258"]
    assert "farmer" in r["closest"]["label"].lower()  # the nearest story is offered, not shown
    # choosing that story explicitly still answers it
    assert explain(published(), q, cluster=r["closest"]["cluster"])["status"] == "ok"


def test_unknown_names_are_refused_before_offering_a_menu():
    r = explain(published(), "Why did aliens protest on Mars?")
    assert r["status"] == "no_match" and r["missing"] == ["Mars"]


def test_questions_that_name_real_things_still_answer():
    answers = {
        "Why were farmers protesting at the Punjab-Haryana border in February 2024?": "ok",
        "Why did doctors in Kolkata go on hunger strike?": "ok",
        "Why did Atishi go on a hunger strike over water?": "ok",
        "Why did AAP workers protest after Kejriwal's arrest?": "ok",
        "Why did BPSC aspirants protest in Patna?": "ok",
        "Why did people protest after the Shivaji statue collapsed?": "ok",
        "Why did students protest against NEET?": "ok",
        "Why did students hold the Nabanna Abhiyan march?": "ok",
        "Why did the junior doctors in Kolkata stop work?": "ok",
        "Why did women protest in Sandeshkhali?": "ok",
        "Why did Sonam Wangchuk go on a hunger strike?": "clarify",
        "Why did teachers protest in West Bengal?": "clarify",
    }
    for q, status in answers.items():
        assert explain(published(), q)["status"] == status, q
    for q in ("What did the killing of the trainee doctor in Kolkata lead to?",
              "What did Kejriwal's arrest lead to?", "What did the NEET paper leak lead to?",
              "What did the Sandeshkhali allegations lead to?"):
        assert explain(published(), q, direction="effects")["status"] == "ok", q


def test_place_names_count_in_any_case_and_position():
    r = explain(published(), "why were farmers protesting at the kerala pakistan border")
    assert r["status"] == "no_match" and r["missing"] == ["kerala", "pakistan"]
    r = explain(published(), "Kerala farmers protested at the Pakistan border, why?")
    # "Kerala" as the first word now counts; the best story is a Kerala one, which lacks Pakistan
    assert r["status"] == "no_match" and r["missing"] == ["Pakistan"]


def test_years_outside_2024_are_refused():
    r = explain(published(), "Why did farmers protest in 2019?")
    assert r["status"] == "no_match" and r["outside_2024"] == ["2019"]
    assert r["closest"]  # the 2024 story is still offered


def test_answers_say_which_words_they_matched():
    r = explain(
        published(), "Why were farmers protesting at the Punjab-Haryana border in February 2024?"
    )
    assert r["matched"] == [
        "farmers",
        "protesting",
        "Punjab",
        "Haryana",
        "border",
        "February",
        "2024",
    ]


def test_ranking_by_evidence_drops_the_outlet_bonus():
    q = "Why were farmers protesting at the Punjab-Haryana border in February 2024?"
    by_coverage = explain(published(), q)
    by_evidence = explain(published(), q, rank="evidence")
    assert by_coverage["rank"] == "coverage" and by_evidence["rank"] == "evidence"
    for p in by_evidence["paths"]:
        bare = 1.0
        for e in p["edges"]:
            bare *= e["strength"] * {"explicit": 1.0, "implicit": 0.7}[e["evidence_quality"]]
        assert p["score"] <= round(bare, 6) + 1e-9  # relevance factor only lowers it
    scores = [p["score"] for p in by_evidence["paths"]]
    assert scores == sorted(scores, reverse=True)
    try:
        explain(published(), q, rank="votes")
        raise AssertionError("an unknown rank must be refused")
    except ValueError:
        pass


def test_chains_report_their_outlets_and_flag_the_less_reported():
    r = explain(
        published(), "Why were farmers protesting at the Punjab-Haryana border in February 2024?"
    )
    most = max(p["outlets"] for p in r["paths"])
    for p in r["paths"]:
        assert p["outlets"] == min(e["corroboration_count"] for e in p["edges"])
        assert p["less_reported"] == (most > 1 and p["outlets"] * 2 <= most)
