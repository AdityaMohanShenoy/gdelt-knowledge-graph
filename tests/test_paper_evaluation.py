import json
import zipfile
from pathlib import Path

import pytest

import causal_query
from evaluation import (
    baselines,
    cli,
    grading,
    grounding,
    provider,
    questions,
    retrieval,
    review,
    statistics,
)
from paper import evaluation as ev


def test_metrics_exclude_decoys_and_count_false_negatives():
    rows = [
        {"human": True, "vote": True},
        {"human": True, "vote": False},
        {"human": False, "vote": True},
        {"human": None, "vote": True},
    ]
    assert statistics.metrics(rows, "vote") == [1, 1, 1, 50, 50, 50]
    assert statistics.metrics(rows[1:2], "vote") == [0, 0, 1, None, 0, 0]


def test_blind_packet_and_exact_evidence():
    packet = {
        "effect": {"sentences": ["Strike"]},
        "effect_articles": [
            {"headline": "Strike", "text": "because wages fell", "article_id": "x"}
        ],
        "candidates": [
            {"candidate_id": "a", "sentences": ["wages fell"]},
            {"candidate_id": "b", "sentences": ["workers gathered"]},
        ],
    }
    assert "candidate_id" not in json.dumps(baselines.packet_data(packet))
    assert "article_id" not in json.dumps(baselines.packet_data(packet))
    assert baselines.votes(packet, {"accept": [2]}, False) == {"a": "reject", "b": "pass"}
    output = {"accept": {"1": "because wages fell", "2": "invented"}}
    assert baselines.votes(packet, output, True) == {"a": "pass", "b": "invalid"}
    nested = {"accept": {"1": {"evidence": "wages fell"}}}
    assert baselines.votes(packet, nested, True) == {"a": "pass", "b": "reject"}
    with pytest.raises(ValueError):
        baselines.votes(packet, {"accept": [3]}, False)


@pytest.mark.parametrize("limit,reset", [(None, None), (11, None), (10, "monthly")])
def test_reject_uncapped_or_resetting_key(monkeypatch, limit, reset):
    data = {"limit": limit, "limit_reset": reset, "limit_remaining": 10}
    monkeypatch.setattr(provider, "api", lambda *args: {"data": data})
    with pytest.raises(ValueError):
        provider.balance("fake")


def test_cached_request_avoids_respending(tmp_path, monkeypatch):
    calls = []

    def fake_api(key, method, payload):
        calls.append(json.loads(payload))
        return {
            "choices": [{"message": {"content": '{"accept":[]}'}, "finish_reason": "stop"}],
            "model": provider.GPT,
            "usage": {"cost": 0.01},
        }

    monkeypatch.setattr(provider, "api", fake_api)
    for _ in range(2):
        result = provider.request("unused", tmp_path, provider.GPT, baselines.ONE, {"a": 1}, 32)
        assert result["answer"] == {"accept": []}
    assert len(calls) == 1
    assert calls[0]["provider"]["zdr"]


def test_replay_graph_and_audit():
    data = json.loads(Path("paper/results.json").read_text())
    assert len(data["links"]) == 410
    assert sum(r["human"] is None for r in data["links"]) == 203
    assert statistics.metrics(data["links"], "original") == [148, 0, 28, 100, 84.1, 91.4]
    assert statistics.metrics(data["links"], "one") == [126, 9, 50, 93.3, 71.6, 81.0]
    assert len(data["audit"]) == 100
    assert sum(a["first"] == a["second"] for a in data["audit"]) == 76
    graph = causal_query.Graph.load(Path("out/causal_graph.json"), implied=False)
    assert len(graph.edges) == 1415
    assert len({q["question"] for q in data["qa"]}) == 34
    for q in data["qa"]:
        assert q["question"] == questions.QUESTIONS[q["id"]][q["variant"]]
        answer = causal_query.explain(graph, q["question"])
        assert answer["status"] == q["status"]
        assert " ".join(p["text"] for p in answer.get("paths", [])) == q["answers"]["graph"]
        for judge in ("matches", "check"):
            for name, ids in q[judge].items():
                assert not ids or q["answers"][name]
                assert all(1 <= i <= len(q["causes"]) for i in ids)


def test_grounding_abstention_and_index_validation():
    assert retrieval.selected_paths(None, "", [], 0) == (None, [])
    for invalid in (-1, 2, True):
        with pytest.raises(ValueError):
            retrieval.selected_paths(None, "why", [("node", "event")], invalid)
    with pytest.raises(ValueError):
        grading.validated([0], 2)


def test_grading_anonymises_and_requires_both_endpoints(monkeypatch):
    def fake_request(key, cache, model, prompt, data, limit):
        assert data["answers"] == {"A": "same"}
        return {"answer": {"A": {"causes": [2, 2], "links": [1]}}}

    monkeypatch.setattr(grading, "request", fake_request)
    case = {"event": "strike", "question": "why", "causes": ["loss", "cuts"]}
    results = grading.grade_matches(
        None, None, "", case, {"m1": "same", "m2": "same", "m3": ""}, [[1, 2]]
    )
    assert results["m1"] == results["m2"] == {"causes": [2], "links": []}
    assert results["m3"] == {"causes": [], "links": []}


def test_support_counts_missing_and_invalid_citations(monkeypatch):
    def fake_request(key, cache, model, prompt, data, limit):
        assert len(data["statements"]) == 1
        return {"answer": {"supported": [1]}}

    monkeypatch.setattr(grading, "request", fake_request)
    claims = [{"text": "cuts", "cite": ids} for ids in ([1], [], [2])]
    results = {"m": {"node": None, "answers": {"lookup": ""}, "claims": {"rag": claims}}}
    assert grading.grade_support(None, None, "why", ["cuts"], results, None) == {
        "m/rag": [True, False, False]
    }


def test_replay_paired_study():
    data = json.loads(Path("paper/results.json").read_text())
    graph = causal_query.Graph.load(Path("out/causal_graph.json"), implied=False)
    assert len(data["paired"]) == 34
    assert sum(len(g["links"]) for g in data["paired"]) == 56
    for q, g in zip(data["qa"], data["paired"], strict=True):
        assert g["question"] == q["question"]
        assert set(g["models"]) == set(provider.GENERATORS)
        for model, answers in g["models"].items():
            node = answers["node"]
            paths = causal_query.explain(graph, q["question"], node=node)["paths"] if node else []
            assert answers["answers"]["lookup"] == " ".join(p["text"] for p in paths)
            for method in ("hybrid", "rag"):
                claims = answers["claims"][method]
                assert answers["answers"][method] == " ".join(c["text"] for c in claims)
                assert len(claims) == len(g["support"][model + "/" + method])
            if not node:
                assert answers["claims"]["hybrid"] == answers["claims"]["rag"]
        for judge in ("primary", "secondary"):
            assert len(g[judge]) == 7
            for scores in g[judge].values():
                assert all(1 <= i <= len(q["causes"]) for i in scores["causes"])
                assert all(
                    set(g["links"][i - 1]).issubset(scores["causes"]) for i in scores["links"]
                )


def test_signoff_requires_individual_decisions_and_attestation(capsys):
    data = {
        "sample": [{"id": "x"}, {"id": "y"}],
        "challenge": [{"question": "test", "targets": ["z"], "slots": {"A": "x"}}],
    }
    record = {
        "version": review.review_version(data),
        "signed": True,
        "attested": True,
        "reviewer": "test",
        "ratings": {"x": "unsure"},
    }
    invalid: dict
    for invalid in (
        {"ratings": {}},
        {"ratings": {"z": "accept"}},
        {"signed": False},
        {"attested": False},
        {"version": "other"},
        {"reviewer": "  "},
    ):
        with pytest.raises(ValueError):
            review.signed_summary(data, {**record, **invalid})
    review.signed_summary(data, record)
    report = capsys.readouterr().out
    assert "'unsure': 1" in report
    assert "'accept': 0" in report
    assert "Human comparison" not in report


def test_blank_graph_matches_and_duplicate_answers(monkeypatch):
    def empty(graph, question, *, direction, k):
        assert direction == "effects" and k == 5
        return {"status": "ok", "paths": []}

    monkeypatch.setattr(retrieval, "explain", empty)
    case: dict = {"question": "What followed?", "kind": "consequence", "targets": ["strike"]}
    response = retrieval.graph_response(None, case)
    assert response["answer"] == "" and response["paths"] == 0
    case["responses"] = {
        "graph": response,
        "a": {"answer": "strike"},
        "b": {"answer": "strike"},
    }
    grading.shuffle_answers([case])
    assert len(case["slots"]) == 2

    def all_slots(key, cache, model, prompt, data, limit):
        return {"answer": {"1": list(data[1]["slots"])}}

    monkeypatch.setattr(grading, "request", all_slots)
    grading.grade_panel([case], None, None)
    assert case["score"] == case["second"] == {"graph": False, "a": True, "b": True}


def test_independent_audit_and_question_panel():
    data = json.loads(Path("paper/results.json").read_text())
    assert len({r["id"] for r in data["sample"]}) == 300
    assert sum(r["first"] for r in data["sample"]) == 150
    assert sum(r["ai"] is None for r in data["sample"]) == 13
    assert not any("human" in r for r in data["sample"])
    assert len(data["structure"]) == 1416
    assert sum(map(len, data["structure"].values())) == 1627
    cases = data["challenge"]
    assert len(cases) == len({r["question"] for r in cases}) == 100
    assert len({r["event"] for r in cases if r["event"]}) == 17
    assert [q["question"] for q in cases[:34]] == [q["question"] for q in data["qa"]]
    assert sum(len(q["slots"]) for q in cases) == 399
    graph = causal_query.Graph.load(Path("out/causal_graph.json"), implied=False)
    panel = data["standalone"]
    for initial, row in zip(cases, panel, strict=True):
        assert initial["question"] == row["question"]
        assert initial["targets"] == row["targets"]
        answer = retrieval.graph_response(graph, initial)
        assert row["responses"] == {**initial["responses"], "graph": answer}
        assert row["responses"].keys() == row["score"].keys() == row["second"].keys()
        if not answer["answer"]:
            assert not row["score"]["graph"] and not row["second"]["graph"]
        if initial["kind"] == "intermediate":
            assert "Antecedent" in answer["missing"]
        replay = initial | {"responses": row["responses"]}
        grading.shuffle_answers([replay])
        assert row["slots"] == replay["slots"]
    assert sum(q["responses"]["graph"]["paths"] > 0 for q in panel) == 27
    intermediate = [row for row in panel if row["kind"] == "intermediate"]
    assert len(intermediate) == 25
    assert (
        sum(
            bool(causal_query.ground(graph, row["question"]).get("outside_2024"))
            for row in intermediate
        )
        == 3
    )
    assert statistics.lowercase_probe(panel) == 8
    for small, large in zip(cases, data["seven"], strict=True):
        assert small["question"] == large["question"]
        assert small["targets"] == large["targets"]
        assert small["articles"] == large["articles"][:5]
        assert len(large["articles"]) == 7
        assert small["node"] == large["node"]
        assert len(large["score"]) == len(large["second"]) == 4
    for q in cases:
        assert len(q["articles"]) == 5
        assert set(q["slots"].values()) == {v["answer"] for v in q["responses"].values()}
        assert len(q["responses"]) == 4
        assert q["responses"].keys() == q["score"].keys() == q["second"].keys()
    assert len(data["verification"]) == 34
    for q in data["verification"]:
        for method, mask in q["keep"].items():
            assert q["audit"][method + "_checked"] == [
                x for x, use in zip(q["audit"][method], mask, strict=True) if use
            ]


def test_question_routes_and_constraints():
    assert grounding.parse_question("How did an embargo lead to the march?") == (
        "bridge",
        "the march",
        "an embargo",
    )
    assert grounding.parse_question("What did the embargo lead to?")[0] == "effects"
    assert grounding.parse_question("Give two distinct reasons for the march")[0] == "multiple"
    assert grounding.parse_question("What led to the march?")[0] == "causes"
    assert grounding.ordered({"b": 1.0, "a": 1.0}) == ["a", "b"]
    assert grounding.scale_scores({"a": 0}) == {}
    assert grounding.scale_scores({"a": 1, "b": 2}) == {"a": 0.5, "b": 1}


def test_grounded_questions_replay():
    data = json.loads(Path("paper/results.json").read_text())
    graph = causal_query.Graph.load(Path("out/causal_graph.json"), implied=False)
    rows = data["grounding"]
    assert len(rows) == len(set(c["question"] for c in rows)) == 112
    for old, new in zip(data["standalone"], rows[:100], strict=True):
        assert old["question"] == new["question"]
        assert old["targets"] == new["targets"]
        assert all(new["responses"][k] == v for k, v in old["responses"].items())
    excluded = {graph.component[n] for n in graph.seeds if n[3:9] in questions.QUESTIONS}
    for c in rows[100:]:
        assert graph.component[c["event"]] not in excluded
        excluded.add(graph.component[c["event"]])
        assert graph.edges[c["edge"]]["target"] == c["event"]
        assert c["question"] == questions.NEW_QUESTIONS[c["audit"]]
        audit = next(a for a in data["audit"] if a["n"] == c["audit"])
        assert audit["first"] == audit["second"] == "accept"
    for c in rows:
        r = c["improved"]
        assert r["mode"] == grounding.parse_question(c["question"])[0]
        assert c["responses"]["grounded"]["answer"] == r["answer"]
        assert set(c["responses"]) == set(c["score"]) == set(c["second"])
        assert (r["status"] == "ok") == bool(r["paths"])
        if c["kind"] == "outside":
            assert not r["ranks"] and r["status"] == "no_match"
        if r["ranks"]:
            assert set(r["ranks"]["semantic"]) == set(r["ranks"]["reranked"])
            assert len(r["ranks"]["reranked"]) == 5
        for path in r["paths"]:
            chain = [graph.edges[e] for e in path["edges"]]
            assert causal_query.sentence(graph, chain) == path["text"]
            assert all(a["target"] == b["source"] for a, b in zip(chain, chain[1:], strict=False))
            if r["mode"] == "bridge":
                assert len(chain) >= 2
            if r["mode"] == "effects":
                assert chain[0]["source"] == r["node"] and chain[-1]["target"] in graph.seeds
            else:
                assert chain[-1]["target"] == r["node"] and r["node"] in graph.seeds
            if r["mode"] == "multiple":
                assert len({graph.edges[p["edges"][0]]["source"] for p in r["paths"]}) == 2
            assert path["text"] in r["answer"]


def test_grounding_cli_runs_without_paid_calls(monkeypatch, capsys):
    graph = causal_query.Graph.load(Path("out/causal_graph.json"), implied=False)
    node = graph.seeds[0]

    class Matcher(grounding.EventMatcher):
        def __init__(self):
            self.graph = graph

        def rank(self, question, focus, mode):
            return {"reranked": [node]}, {node: 1.0}, {node: 1.0}

    matcher = Matcher()
    monkeypatch.setattr(grounding.EventMatcher, "local", lambda g: matcher)
    monkeypatch.setattr(
        "sys.argv", ["evaluation", "--ground", "Why did farmers assemble in Shambhu in May 2024?"]
    )
    ev.main()
    answer = json.loads(capsys.readouterr().out)
    assert answer["status"] == "ok" and answer["node"] == node
    assert answer["sources"] and all(
        v == graph.edges[k]["source_urls"] for k, v in answer["sources"].items()
    )
    assert matcher.answer("Why did farmers assemble in Shambhu in 2022?")["status"] == "no_match"
    assert matcher.answer("Why did farmers protest?")["status"] == "clarify"
    assert matcher.answer("Why did farmers assemble in Shambhu?")["status"] == "clarify"


def test_reranking_respects_the_candidate_pool_and_limit():
    class Matrix:
        def __init__(self, size):
            self.size = size

        def __matmul__(self, vector):
            return [0.5] * self.size

    class Encoder:
        def encode(self, text, **options):
            return Matrix(len(text)) if isinstance(text, list) else [1]

    class Reranker:
        def predict(self, pairs, **options):
            assert len(pairs) == 5
            return [0, 0, 0, 0, 1]

    graph = causal_query.Graph.load(Path("out/causal_graph.json"), implied=False)
    matcher = grounding.EventMatcher(graph, Encoder(), Reranker())
    for mode, nodes in [("effects", graph.children), ("causes", graph.seeds)]:
        ranks, scores, _ = matcher.rank("unseen-term-xyzw", "unseen-term-xyzw", mode)
        assert set(scores) <= set(nodes)
        assert ranks["reranked"][0] == ranks["semantic"][-1]


def live_args(tmp_path, monkeypatch, *options):
    archive = tmp_path / "inputs.zip"
    with zipfile.ZipFile(archive, "w"):
        pass
    monkeypatch.setattr(
        "sys.argv",
        [
            "evaluation",
            "--live",
            "--archive",
            str(archive),
            "--cnc",
            str(tmp_path / "cnc.csv"),
            "--cache",
            str(tmp_path / "cache"),
            *options,
        ],
    )
    monkeypatch.setattr(provider, "api", lambda *a: pytest.fail("Unexpected provider call"))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")


@pytest.mark.parametrize("option", ["missing", "published", "existing"])
def test_live_requires_fresh_results_path(tmp_path, monkeypatch, option):
    monkeypatch.chdir(tmp_path)
    path = Path("paper/results.json") if option == "published" else Path("rerun.results")
    if option == "existing":
        path.write_text("saved")
    live_args(tmp_path, monkeypatch, *([] if option == "missing" else ["--results", str(path)]))
    with pytest.raises(SystemExit) as err:
        ev.main()
    assert err.value.code == 2
    if option == "existing":
        assert path.read_text() == "saved"


def test_preflight_precedes_spending(tmp_path, monkeypatch):
    output = tmp_path / "new.results"
    live_args(tmp_path, monkeypatch, "--results", str(output))
    (tmp_path / "cnc.csv").write_text("incorrect corpus")
    with pytest.raises(ValueError, match="Expected CNC"):
        ev.main()
    monkeypatch.setattr(cli, "train", lambda path: object())
    with pytest.raises(ValueError, match="Missing evaluation inputs"):
        ev.main()
    assert not output.exists()


def test_review_failure_allows_retry(tmp_path, monkeypatch):
    archive = tmp_path / "inputs.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("final/documented-causes.json", "[]")
    path = tmp_path / "new.html"
    monkeypatch.setattr(
        "sys.argv", ["evaluation", "--review", str(path), "--archive", str(archive)]
    )
    monkeypatch.setattr(review, "sample_review", lambda z: ([], [], {}))
    with pytest.raises(ValueError, match="Wrong source data"):
        ev.main()
    assert not path.exists()
    sample = json.loads(Path("paper/results.json").read_text())["sample"]
    monkeypatch.setattr(review, "sample_review", lambda z: ([], sample, {}))
    ev.main()
    assert "REVIEW_DATA_HERE" not in path.read_text()
    with pytest.raises(FileExistsError):
        ev.main()


def test_preflight_requires_cached_models_before_api(tmp_path, monkeypatch):
    live_args(tmp_path, monkeypatch, "--results", str(tmp_path / "new.results"))
    with zipfile.ZipFile(tmp_path / "inputs.zip", "w") as archive:
        for name in cli.REQUIRED_INPUTS:
            archive.writestr(name, "[]")

    def unavailable(graph):
        raise OSError("Checkpoint missing")

    monkeypatch.setattr(cli, "train", lambda path: object())
    monkeypatch.setattr(grounding.EventMatcher, "local", unavailable)
    with pytest.raises(OSError, match="Checkpoint missing"):
        ev.main()


@pytest.mark.parametrize("count", [5, 7])
def test_shared_evidence_preserves_item_budget(monkeypatch, count):
    from evaluation import challenge

    def indexes(z, graph, limit):
        assert limit == count
        return lambda q: list(enumerate("abcdefg"[:limit])), lambda q: [("node", "label")]

    monkeypatch.setattr(challenge, "indexes", indexes)
    monkeypatch.setattr(
        challenge, "explain", lambda *a, **kw: {"paths": [{"text": "p"}, {"text": "q"}]}
    )
    cases = [{"question": "why?"}]
    contexts = challenge.evidence_contexts(None, None, cases, count)
    assert contexts[0]["rag"] == list("abcdefg"[:count])
    assert contexts[0]["hybrid"] == list("abcdefg"[: count - 2]) + ["p", "q"]
    assert cases[0]["articles"] == list(range(count))
