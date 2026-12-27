from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

import causal_query

ROOT = Path(__file__).resolve().parents[1]
router = APIRouter()

# ── Compiled causal graph (Phase 13) ────────────────────────────────────────
# The one runtime input besides the parquet: the graph pipeline/40_build_graph.py
# compiled and published. Small (~300KB), read once, only by /api/explain*.
GRAPH_FILE = ROOT / "out" / "causal_graph.json"
_graphs = {}


def get_graph(implied: bool = False):
    # Default view hides AI-only links on implied evidence; implied=True shows all.
    if implied not in _graphs and GRAPH_FILE.exists():
        _graphs[implied] = causal_query.Graph.load(GRAPH_FILE, implied=implied)
    return _graphs.get(implied)


# ── Causal questions over the compiled graph (Phase 13) ─────────────────────
@router.get("/api/explain/topics")
async def explain_topics(direction: str = "causes", implied: bool = False):
    """Starting points: for causes, the protests the graph explains, newest first;
    for effects, the causes that led to the most, most first."""
    g = get_graph(implied)
    if g is None:
        return {"error": "no_graph", "topics": []}
    if direction == "effects":
        reach = {n: len(causal_query.ancestors(g, [n], direction="effects")[1]) for n in g.children}
        topics = [
            {**causal_query.node_card(g, n, {}), "downstream_links": reach[n]}
            for n in sorted(reach, key=lambda n: (-reach[n], n))
        ]
    else:
        topics = [causal_query.node_card(g, n, {}) for n in g.seeds]
        topics.sort(key=lambda t: (t["date"] or "", t["id"]), reverse=True)
    return {
        "graph_version": g.version,
        "topics": topics,
        "direction": direction,
        "nodes": len(g.nodes),
        "edges": len(g.edges),
        "hidden_implied": g.data.get("hidden_implied", 0),
    }


@router.get("/api/explain/stats")
async def explain_stats(implied: bool = False):
    """Live counts for the demo page, from the same graph view the explain API uses."""
    g = get_graph(implied)
    if g is None:
        return {"error": "no_graph"}
    return {**causal_query.graph_stats(g), "hidden_implied": g.data.get("hidden_implied", 0)}


@router.get("/demo")
async def demo():
    return FileResponse(ROOT / "frontend" / "demo.html")


@router.get("/api/explain")
async def explain_question(
    q: str = "",
    cluster: int | None = None,
    k: int = 5,
    node: str | None = None,
    implied: bool = False,
    rank: str = "coverage",
):
    """Why did this happen? Ground the question, rank cause chains, explain from
    graph records only. Several matching clusters come back as a clarification."""
    g = get_graph(implied)
    if g is None:
        return {"status": "error", "error": "no_graph"}
    return _ask(g, q, cluster, k, node, "causes", rank)


def _ask(g, q: str, cluster, k: int, node, direction: str, rank: str = "coverage"):
    """rank="evidence" orders chains without favouring causes that more outlets reported."""
    q = q[:300]
    k = max(1, min(k, 10))
    if rank not in causal_query.RANKS:
        return {"status": "error", "error": "rank must be coverage or evidence"}
    if node:
        return causal_query.explain(g, q.strip(), k=k, node=node, direction=direction, rank=rank)
    if not q.strip():
        return {"status": "no_match", "question": q, "query_terms": [], "direction": direction}
    return causal_query.explain(g, q.strip(), cluster=cluster, k=k, direction=direction, rank=rank)


@router.get("/api/consequences")
async def consequences_question(
    q: str = "",
    cluster: int | None = None,
    k: int = 5,
    node: str | None = None,
    implied: bool = False,
    rank: str = "coverage",
):
    """What did this lead to? The same grounding and ranking as /api/explain, read
    downstream. Effects are only those the graph records: it was built by tracing
    the causes of protests, so it holds protests and the steps toward them."""
    g = get_graph(implied)
    if g is None:
        return {"status": "error", "error": "no_graph"}
    return _ask(g, q, cluster, k, node, "effects", rank)
