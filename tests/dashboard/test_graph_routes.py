from fastapi.testclient import TestClient

from app import app
from dashboard import graph
from dashboard.evidence import score_event


def test_invalid_event_requires_no_database():
    assert score_event(None, "not-an-id", "IN")["error"] == "no_event"


def test_graph_routes_preserve_direction_and_evidence():
    with TestClient(app) as client:
        stats = client.get("/api/explain/stats").json()
        assert stats["links"] == 1415 and stats["hidden_implied"] == 1
        assert client.get("/api/explain/stats?implied=true").json()["links"] == 1416
        query = "Why did farmers block railway tracks in Punjab on 10 March 2024?"
        result = client.get("/api/explain", params={"q": query, "k": 1}).json()
        assert result["direction"] == "causes" and len(result["paths"]) == 1
        edge = result["paths"][0]["edges"][0]
        assert edge["source_urls"]
        downstream = client.get("/api/consequences", params={"node": edge["source"]}).json()
        assert downstream["direction"] == "effects"
        assert downstream["paths"]
        assert client.get("/demo").status_code == 200
        seed = client.get("/api/causal/seeds").json()["seeds"][0]
        score = client.get("/api/causal/score", params={"event_id": seed["id"]}).json()
        assert score["target"]["id"] == seed["id"] and score["candidates"]
        assert client.get("/api/causal/score").json()["error"] == "no_event"


def test_missing_graph_is_reported_without_cached_results(tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "GRAPH_FILE", tmp_path / "absent.json")
    monkeypatch.setattr(graph, "_graphs", {})
    with TestClient(app) as client:
        for route in ("explain", "explain/stats", "explain/topics", "consequences"):
            assert client.get("/api/" + route).json()["error"] == "no_graph"
