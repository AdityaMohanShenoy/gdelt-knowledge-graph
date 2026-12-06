"""Phase 13: answer "why did X happen?" from the compiled causal graph.

    question -> event grounding -> causal subgraph -> path ranking -> explanation

Everything here reads the graph that `pipeline/40_build_graph.py` compiled and
never adds to it. Grounding is lexical (BM25 over each node's own words, its
evidence quotes and its articles' URL slugs), so it runs with the standard
library on the deployed function. The path score orders paths for reading; it
is not a probability, and its weights are fixed and illustrative, as the
Causal Evidence weights were. Prose is filled from edge records, so an
explanation can only state relations the graph holds.
"""

import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path

STOP = frozenset(
    "the a an of in on at to for and or by with from as its their his her this that these those "
    "who which was were is are be been has have had said says did does do why what how when where "
    "after over into against about news article html www com php".split()
)
QUALITY = {"explicit": 1.0, "implicit": 0.7}  # ponytail: fixed weights, ordering only
MAX_DEPTH = 3
CLARIFY_RATIO = 0.8  # a second cluster this close to the best one is ambiguous
CLARIFY_OPTIONS = 5


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [w[:-1] if len(w) > 4 and w.endswith("s") else w
            for w in words if len(w) > 2 and w not in STOP]


MONTHS = frozenset("january february march april may june july august september october "
                   "november december".split())
# Words that look like names but pin nothing down here: the whole graph is about India.
NOT_NAMES = MONTHS | {"india", "indian"}
# Places checked whatever their case or position in the question: Indian states and union
# territories, major cities, and other countries. Capitalised words are checked anyway;
# this list catches "kerala" typed in lower case, or "Kerala" as the first word.
PLACES = frozenset("""
    assam bihar chhattisgarh goa gujarat haryana jharkhand karnataka kerala maharashtra manipur
    meghalaya mizoram nagaland odisha orissa punjab rajasthan sikkim telangana tripura uttarakhand
    delhi jammu kashmir ladakh puducherry pondicherry chandigarh lakshadweep
    mumbai kolkata chennai bengaluru bangalore hyderabad ahmedabad pune jaipur lucknow patna bhopal
    ranchi guwahati imphal srinagar shimla dehradun kochi thiruvananthapuram amritsar ludhiana noida
    gurugram gurgaon nagpur indore surat varanasi kanpur agra raipur bhubaneswar
    pakistan china bangladesh nepal bhutan myanmar afghanistan iran iraq israel palestine russia
    ukraine america usa canada mexico brazil britain england france germany italy spain japan
    australia africa europe""".split())
PLACE_PAIRS = frozenset(tuple(p.split()) for p in (
    "andhra pradesh", "arunachal pradesh", "himachal pradesh", "madhya pradesh", "uttar pradesh",
    "tamil nadu", "west bengal", "new delhi", "sri lanka", "united states", "united kingdom"))


def names(question: str) -> list[tuple[str, str]]:
    """The names, places and figures a question pins down: capitalised words after the first,
    known places in any case or position, and numbers. A story that lacks one of them is not
    what was asked about, however many other words it shares. Months and India are left out.
    Returns (word as asked, index token) pairs, in question order."""
    words = re.findall(r"[A-Za-z0-9]+", question or "")
    low = [w.lower() for w in words]
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(words):
        if i + 1 < len(words) and (low[i], low[i + 1]) in PLACE_PAIRS:
            phrase = f"{words[i]} {words[i + 1]}"
            out += [(phrase, t) for t in tokens(phrase) if (phrase, t) not in out]
            i += 2
            continue
        w = words[i]
        if low[i] not in NOT_NAMES and (w.isdigit() or low[i] in PLACES or (i > 0 and w[0].isupper())):
            out += [(w, t) for t in tokens(w) if (w, t) not in out]
        i += 1
    return out


def years_outside(question: str) -> list[str]:
    """Four-digit years other than 2024: the graph covers 2024 only."""
    return list(dict.fromkeys(y for y in re.findall(r"\b(1[89]\d\d|20\d\d)\b", question or "")
                              if y != "2024"))


def matched_words(graph: "Graph", question: str, cluster: int) -> list[str]:
    """The question's words, as asked, that the chosen story contains."""
    vocab = graph.vocabulary(cluster)
    return list(dict.fromkeys(w for w in re.findall(r"[A-Za-z0-9]+", question or "")
                              if any(t in vocab for t in tokens(w))))


def without_unchecked_implied(data: dict) -> dict:
    """The default view: drop AI-only links that rest on implied evidence.

    A person's random spot check of AI-only links found every explicit one right
    (69/69) and a third of the implied ones wrong (20/30), and no AI pass could
    tell those apart (docs/measurements/scale_2000.md). Person-checked links stay."""
    keep = [e for e in data["edges"]
            if e.get("human_verified") or e.get("evidence_quality") != "implicit"]
    return {**data, "edges": keep, "hidden_implied": len(data["edges"]) - len(keep)}


def graph_stats(graph: "Graph") -> dict:
    """Live counts for the demo page: links, nodes, protests and the link mix."""
    edges = list(graph.edges.values())

    def tally(values) -> dict:
        return dict(sorted(Counter(values).items()))

    return {
        "version": graph.version,
        "links": len(edges),
        "nodes": len(graph.nodes),
        "protests": len(graph.seeds),
        "person_checked": sum(bool(e.get("human_verified")) for e in edges),
        "by_relation": tally(e["relation"] for e in edges),
        "by_depth": tally(str(e["expansion_level"]) for e in edges),
        "by_evidence": tally(e["evidence_quality"] for e in edges),
    }


class Graph:
    def __init__(self, data: dict):
        self.data = data
        self.version = data.get("version")
        self.nodes = {n["id"]: n for n in data["nodes"]}
        self.edges = {e["id"]: e for e in data["edges"]}
        self.parents: dict[str, list[dict]] = {}
        self.children: dict[str, list[dict]] = {}
        for e in data["edges"]:
            self.parents.setdefault(e["target"], []).append(e)
            self.children.setdefault(e["source"], []).append(e)
        self.seeds = sorted({e["target"] for e in data["edges"] if e["expansion_level"] == 1})
        self.component = self._components()
        self._index()

    @classmethod
    def load(cls, path: Path, implied: bool = True) -> "Graph":
        raw = path.read_bytes()
        data = {**json.loads(raw), "version": hashlib.sha256(raw).hexdigest()}
        return cls(data if implied else without_unchecked_implied(data))

    def _components(self) -> dict[str, int]:
        """Weakly connected clusters, numbered by their smallest node id."""
        seen: dict[str, int] = {}
        for start in sorted(self.nodes):
            if start in seen:
                continue
            stack, members = [start], set()
            while stack:
                n = stack.pop()
                if n in members:
                    continue
                members.add(n)
                stack += [e["source"] for e in self.parents.get(n, [])]
                stack += [e["target"] for e in self.children.get(n, [])]
            label = len(set(seen.values()))
            seen |= {m: label for m in members}
        return seen

    def _index(self) -> None:
        self.docs: dict[str, Counter] = {}
        for nid, n in self.nodes.items():
            text = [n["description"], *n.get("actors", []), *n.get("holders", []),
                    *n.get("locations", [])]
            urls = list(n.get("source_urls") or [])
            for e in self.parents.get(nid, []):
                text += [s["text"] for s in e["evidence"]]
                urls += e["source_urls"]
            text += [re.sub(r"[-_/]", " ", u.split("/", 3)[-1]) for u in urls]
            self.docs[nid] = Counter(tokens(" ".join(text)))
        self.avg_len = sum(sum(d.values()) for d in self.docs.values()) / max(len(self.docs), 1)
        df = Counter(t for d in self.docs.values() for t in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def vocabulary(self, cluster: int) -> set[str]:
        """Every index token of a story (a weakly connected component)."""
        if not hasattr(self, "_vocab"):
            self._vocab: dict[int, set[str]] = {}
        if cluster not in self._vocab:
            self._vocab[cluster] = {t for n, c in self.component.items() if c == cluster
                                    for t in self.docs[n]}
        return self._vocab[cluster]

    def relevance(self, question: str) -> dict[str, float]:
        """BM25 score of every node for the question; zero scores are left out."""
        query = set(tokens(question))
        scores = {}
        for nid, doc in self.docs.items():
            length = sum(doc.values())
            score = sum(
                self.idf[t] * doc[t] * 2.2 / (doc[t] + 1.2 * (0.25 + 0.75 * length / self.avg_len))
                for t in query if t in doc)
            if score > 0:
                scores[nid] = round(score, 6)
        return scores


def ground(graph: Graph, question: str, cluster: int | None = None) -> dict:
    """The events a question is about: the best-matching nodes of one cluster.
    Several clusters matching about equally well is a question to ask back."""
    scores = graph.relevance(question)
    if not scores:
        return {"status": "no_match", "query_terms": sorted(set(tokens(question)))}
    best: dict[int, float] = {}
    for nid, s in scores.items():
        c = graph.component[nid]
        best[c] = max(best.get(c, 0.0), s)
    ranked = sorted(best, key=lambda c: (-best[c], c))
    # A story that lacks a name or figure from the question is not the one asked about.
    # When no matching story has them all, say what is missing and offer the closest
    # story rather than answer it as if it were asked. Choosing a cluster skips this.
    need = names(question) if cluster is None else []
    outside = years_outside(question) if cluster is None else []
    if outside:
        vocab = graph.vocabulary(ranked[0])
        missing = list(dict.fromkeys(outside + [w for w, t in need if t not in vocab and w not in outside]))
        return {"status": "no_match", "query_terms": sorted(set(tokens(question))), "missing": missing,
                "outside_2024": outside, "closest": cluster_card(graph, ranked[0], scores)}
    if need:
        fits = [c for c in ranked if all(t in graph.vocabulary(c) for _, t in need)]
        if not fits:
            vocab = graph.vocabulary(ranked[0])
            missing = list(dict.fromkeys(w for w, t in need if t not in vocab))
            return {"status": "no_match", "query_terms": sorted(set(tokens(question))),
                    "missing": missing, "closest": cluster_card(graph, ranked[0], scores)}
        ranked = fits
    options = [c for c in ranked if best[c] >= CLARIFY_RATIO * best[ranked[0]]]
    if cluster is None and len(options) > 1:
        return {"status": "clarify", "matching_clusters": len(options),
                "options": [cluster_card(graph, c, scores) for c in options[:CLARIFY_OPTIONS]]}
    chosen = ranked[0] if cluster is None else cluster
    if chosen not in best:
        return {"status": "no_match", "query_terms": sorted(set(tokens(question)))}
    top = best[chosen]
    targets = sorted((n for n, s in scores.items()
                      if graph.component[n] == chosen and s >= 0.5 * top),
                     key=lambda n: (-scores[n], n))
    return {"status": "ok", "cluster": chosen, "targets": targets, "scores": scores,
            "matched": matched_words(graph, question, chosen)}


def cluster_card(graph: Graph, cluster: int, scores: dict) -> dict:
    members = [n for n, c in graph.component.items() if c == cluster]
    lead = max((n for n in members if n in scores), key=lambda n: (scores[n], n))
    dates = sorted(d for n in members if (d := node_date(graph.nodes[n])))
    return {"cluster": cluster, "label": label(graph.nodes[lead]),
            "lead_node": lead, "nodes": len(members), "score": round(scores[lead], 4),
            "date_range": [dates[0][:10], dates[-1][:10]] if dates else None}


def label(node: dict) -> str:
    """A readable name for display. Phase 8 describes an event as all its reports'
    actors followed by the action ("ED, the ED, the Enforcement Directorate (ED)
    arrested"); one actor reads better. The record itself is unchanged."""
    actors = node.get("actors") or []
    lead = ", ".join(actors)
    if node["kind"] == "event" and actors and node["description"].startswith(lead):
        action = node["description"][len(lead):].strip()
        return f"{min(actors, key=lambda a: (len(a), a))} {action}".strip()
    return node["description"]


def node_date(node: dict) -> str | None:
    return node.get("date") or (node.get("valid_from") if node.get("valid_from_stated") else None)


def paths_to(graph: Graph, target: str, depth: int = MAX_DEPTH,
             direction: str = "causes") -> list[list[dict]]:
    """Every chain ending at `target` (causes) or starting from it (effects), up to
    `depth` edges, as edge lists ordered cause -> effect. The graph is acyclic,
    so this terminates."""
    found = []
    upstream = direction == "causes"

    def walk(node: str, chain: list[dict]) -> None:
        links = graph.parents if upstream else graph.children
        for e in sorted(links.get(node, []), key=lambda e: e["id"]):
            path = [e, *chain] if upstream else [*chain, e]
            found.append(path)
            if len(path) < depth:
                walk(e["source"] if upstream else e["target"], path)

    walk(target, [])
    return found


RANKS = ("coverage", "evidence")


def path_score(path: list[dict], relevance: dict[str, float], top: float,
               by_outlets: bool = True) -> float:
    """Orders paths: weaker, implicit links and distance from the question lower it;
    with by_outlets, so do single-source links. Not a probability. by_outlets=False
    stops a widely reported cause outranking a rarely reported one on coverage alone."""
    score = 1.0
    for e in path:
        score *= (e["strength"] or 0) * QUALITY.get(e["evidence_quality"], 0.5)
        if by_outlets:
            score *= 1 + 0.1 * max(0, e["corroboration_count"] - 1)
    nodes = {path[0]["source"], *(e["target"] for e in path)}
    fit = max(relevance.get(n, 0.0) for n in nodes) / top if top else 0.0
    return round(score * (0.5 + 0.5 * fit), 6)


def ancestors(graph: Graph, targets: list[str], depth: int = MAX_DEPTH,
              direction: str = "causes") -> tuple[set, set]:
    """Nodes and edges within `depth` causal steps above the targets (causes) or
    below them (effects)."""
    upstream = direction == "causes"
    nodes, edges, level = set(targets), set(), set(targets)
    for _ in range(depth):
        nxt = set()
        for n in level:
            for e in (graph.parents if upstream else graph.children).get(n, []):
                edges.add(e["id"])
                other = e["source"] if upstream else e["target"]
                if other not in nodes:
                    nxt.add(other)
        nodes |= nxt
        level = nxt
    return nodes, edges


EFFECTS_SCOPE = ("The graph was built by tracing the causes of protests, so the effects it "
                 "records are protests and the steps that led to them, not every consequence.")


def explain(graph: Graph, question: str, cluster: int | None = None, k: int = 5,
            node: str | None = None, direction: str = "causes", rank: str = "coverage") -> dict:
    """Why did X happen (direction="causes"), or what did X lead to ("effects").
    `node` skips grounding: the caller already picked the event (a topic list)."""
    if direction not in ("causes", "effects"):
        raise ValueError(f"direction must be causes or effects, not {direction!r}")
    if rank not in RANKS:
        raise ValueError(f"rank must be coverage or evidence, not {rank!r}")
    by_outlets = rank == "coverage"
    upstream = direction == "causes"
    if node is not None:
        if node not in graph.nodes:
            return {"status": "no_match", "question": question, "graph_version": graph.version}
        question = question or (f"Why did this happen: {label(graph.nodes[node])}?" if upstream
                                else f"What did this lead to: {label(graph.nodes[node])}?")
        grounding: dict = {"status": "ok", "cluster": graph.component[node], "targets": [node],
                     "scores": {**graph.relevance(label(graph.nodes[node])), node: 1.0}}
    else:
        grounding = ground(graph, question, cluster)
    if grounding["status"] != "ok":
        return {**grounding, "question": question, "graph_version": graph.version,
                "direction": direction}
    scores, targets = grounding["scores"], grounding["targets"]
    top = max(scores[t] for t in targets)
    candidates = [p for t in targets for p in paths_to(graph, t, direction=direction)]
    ranked = sorted(candidates, key=lambda p: (-path_score(p, scores, top, by_outlets),
                                              [e["id"] for e in p]))
    # Keep the best chain per far end (root cause, or final effect), so one does
    # not fill every slot.
    chosen, ends = [], set()
    for p in ranked:
        end = p[0]["source"] if upstream else p[-1]["target"]
        if end in ends:
            continue
        ends.add(end)
        chosen.append(p)
        if len(chosen) == k:
            break
    # A chain is as widely reported as its least reported link.
    outlets = [min(e["corroboration_count"] for e in p) for p in chosen]
    most = max(outlets, default=0)
    sub_nodes, sub_edges = ancestors(graph, targets, direction=direction)
    covered = {e["id"] for p in chosen for e in p}
    total = sum(graph.edges[e]["strength"] or 0 for e in sub_edges)
    links = graph.parents if upstream else graph.children
    direct = {e["id"] for t in targets for e in links.get(t, [])}
    # Search status says whether anyone looked for a node's causes; it has no
    # meaning downstream.
    unexplored = sorted(n for n in sub_nodes
                        if upstream and graph.nodes[n]["search_status"] not in
                        ("PARENTS_FOUND", "NO_SUPPORTED_PARENT_FOUND"))
    return {
        "status": "ok",
        "direction": direction,
        "rank": rank,
        "question": question,
        "graph_version": graph.version,
        "cluster": grounding["cluster"],
        "matched": grounding.get("matched", []),
        "targets": [node_card(graph, t, scores) for t in targets],
        "paths": [{"score": path_score(p, scores, top, by_outlets),
                   "outlets": n,
                   # Reported by at most half as many outlets as the best-covered chain shown.
                   "less_reported": most > 1 and n * 2 <= most,
                   "nodes": [node_card(graph, n, scores)
                             for n in [p[0]["source"], *(e["target"] for e in p)]],
                   "edges": [edge_card(e) for e in p],
                   "text": sentence(graph, p)} for p, n in zip(chosen, outlets)],
        "coverage": {
            # Share of the recorded links above (or below) the targets, by edge
            # strength, that the returned paths account for.
            "strength_share": round(
                sum(graph.edges[e]["strength"] or 0 for e in covered & sub_edges) / total, 4)
            if total else 0.0,
            "direct_shown": len(covered & direct),
            "direct_total": len(direct),
            "edges_in_subgraph": len(sub_edges),
            "nodes_in_subgraph": len(sub_nodes),
            "not_searched": [node_card(graph, n, scores) for n in unexplored],
        },
        "subgraph": {"nodes": sorted(sub_nodes), "edges": sorted(sub_edges)},
        "scope_note": None if upstream else EFFECTS_SCOPE,
        "labels": {"edges": len(graph.edges),
                   "human_verified": sum(bool(e.get("human_verified"))
                                         for e in graph.edges.values())},
    }


def node_card(graph: Graph, nid: str, scores: dict) -> dict:
    n = graph.nodes[nid]
    return {"id": nid, "kind": n["kind"], "label": label(n), "description": n["description"],
            "date": (node_date(n) or "")[:10] or None, "search_status": n["search_status"],
            "relevance": scores.get(nid, 0.0), "merged_from": n.get("merged_from", [])}


def edge_card(e: dict) -> dict:
    return {**{k: e[k] for k in ("id", "source", "target", "relation", "strength",
                                 "evidence_quality", "corroboration_count", "temporal_gap_days",
                                 "evidence", "source_urls", "claim_ids")},
            "human_verified": bool(e.get("human_verified"))}


VERB = {"TRIGGERS": "triggered", "MOTIVATES": "motivated", "MOBILIZES": "mobilised",
        "ESCALATES": "escalated into", "PROMPTS_RESPONSE": "prompted"}


def sentence(graph: Graph, path: list[dict]) -> str:
    """One sentence per path, filled only from the path's own records."""
    parts = []
    for e in path:
        s, t = graph.nodes[e["source"]], graph.nodes[e["target"]]
        date = node_date(t)
        when = f" ({date[:10]})" if date else ""
        quote = e["evidence"][0]["text"]
        parts.append(
            f"“{label(s)}” {VERB.get(e['relation'], e['relation'].lower())} "
            f"“{label(t)}”{when} [{e['relation']}, strength "
            f"{round((e['strength'] or 0) * 3)}/3, {e['evidence_quality']}, "
            f"{e['corroboration_count']} outlet{'s' if e['corroboration_count'] != 1 else ''}; "
            f"evidence: “{quote}”]")
    return " Then ".join(parts) + "."
