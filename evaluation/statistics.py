import random
from pathlib import Path

from causal_query import Graph, ground
from evaluation.provider import NEW_MODELS
from evaluation.retrieval import graph_response


def paired_summary(grades):
    for name in grades[0]["primary"]:
        primary = [g["primary"][name] for g in grades]
        secondary = [g["secondary"][name] for g in grades]
        support = [v for g in grades for v in g["support"].get(name, [])]
        print(
            name,
            "hits",
            sum(bool(p["causes"]) for p in primary),
            "causes",
            sum(len(p["causes"]) for p in primary),
            "links",
            sum(len(p["links"]) for p in primary),
            "supported",
            sum(support),
            "/",
            len(support),
            "second judge hits",
            sum(bool(p["causes"]) for p in secondary),
            "second judge causes",
            sum(len(p["causes"]) for p in secondary),
            "second judge links",
            sum(len(p["links"]) for p in secondary),
        )


def verification_summary(grades):
    for name in grades[0]["scores"]:
        scores = [g["scores"][name] for g in grades]
        support = [s for g in grades for s in g["audit"].get(name, [])]
        print(
            name,
            "hits",
            sum(bool(s["causes"]) for s in scores),
            "causes",
            sum(len(s["causes"]) for s in scores),
            "links",
            sum(len(s["links"]) for s in scores),
            "support",
            sum(support),
            "/",
            len(support),
        )


def sample_summary(sample, labels):
    for name in ("keyword", "cnc", "one", "first", "gate"):
        rated = [r for r in sample if r["id"] in labels]
        tp = sum(r["weight"] for r in rated if labels[r["id"]] and r[name])
        fp = sum(r["weight"] for r in rated if not labels[r["id"]] and r[name])
        fn = sum(r["weight"] for r in rated if labels[r["id"]] and not r[name])
        print(
            name,
            "weighted P R F1",
            [
                round(100 * n / d, 1) if d else None
                for n, d in ((tp, tp + fp), (tp, tp + fn), (2 * tp, 2 * tp + fp + fn))
            ],
        )


def structural_summary(meta):
    graph = Graph.load(Path("out/causal_graph.json"))
    if set(meta) != set(graph.edges):
        raise ValueError("Wrong graph snapshot")
    full = {(e["source"], e["target"]) for e in graph.edges.values()}
    ordered, base = set(), set()
    for e in graph.edges.values():
        pair = (e["source"], e["target"])
        a, b = (graph.nodes[n].get("time_range") for n in pair)
        if not (a and b and a[0] > b[-1]):
            ordered.add(pair)
        if any(not row[2] for row in meta[e["id"]]):
            base.add(pair)
    original = {(s, t) for claims in meta.values() for s, t, _ in claims}
    for name, pairs in [
        ("full", full),
        ("pre-merge endpoints", original),
        ("without recovery-only", base),
        ("strict event ranges", ordered),
    ]:
        targets: dict[str, set[str]] = {}
        for s, t in pairs:
            targets.setdefault(s, set()).add(t)
        paths = {(s, t, u) for s, t in pairs for u in targets.get(t, ()) if s != u}
        print(
            name,
            "pairs",
            len(pairs),
            "nodes",
            len({n for p in pairs for n in p}),
            "two-step paths",
            len(paths),
        )


def intervals(links, replicates=2000):
    clusters: dict[str, list[dict]] = {}
    for r in links:
        if r["human"] is not None:
            clusters.setdefault(r["id"].split(":")[0], []).append(r)
    rng = random.Random(10844)
    keys = sorted(clusters)
    names = ("keyword", "cnc", "one", "first", "original")
    groups = []
    for seed in keys:
        items = clusters[seed]
        groups.append(
            [
                [
                    sum(r[n] and r["human"] for r in items),
                    sum(r[n] for r in items),
                    sum(r["human"] for r in items),
                ]
                for n in names
            ]
        )
    samples: dict[str, list[list[float]]] = {n: [[], [], []] for n in names}
    delta = []
    for _ in range(replicates):
        batch = rng.choices(groups, k=len(keys))
        for i, n in enumerate(names):
            tp, passed, positive = [sum(v) for v in zip(*(g[i] for g in batch))]
            for col, (num, den) in enumerate(
                [(tp, passed), (tp, positive), (2 * tp, passed + positive)]
            ):
                samples[n][col].append(100 * num / den)
        delta.append(samples["original"][2][-1] - samples["cnc"][2][-1])

    def limits(numbers):
        values = sorted(numbers)
        return [round(values[int(q * len(values))], 1) for q in (0.025, 0.975)]

    print("Seed clusters", len(keys), "gate minus CNC F1", limits(delta))
    for name in names:
        print(name, "P/R/F1 intervals", [limits(c) for c in samples[name]])
    for quality in ("explicit", "implicit"):
        print(quality, metrics([r for r in links if r.get("evidence") == quality], "original"))
    for name in ("gpt", "haiku"):
        ungated = [dict(r, relaxed=r[name] or r.get(name + "_invalid", False)) for r in links]
        print(name, "without quote filter", metrics(ungated, "relaxed"))


def lowercase_probe(cases):
    graph = Graph.load(Path("out/causal_graph.json"), implied=False)
    hits = 0
    for case in cases:
        if case["kind"] == "intermediate":
            text = (
                case["question"].replace("Identify", "identify").replace("Antecedent", "antecedent")
            )
            hits += graph_response(graph, dict(case, question=text))["paths"] > 0
    return hits


def challenge_summary(cases):
    if "graph" in cases[0]["responses"]:
        statuses: dict[str, int] = {}
        for case in cases:
            response = case["responses"]["graph"]
            status = response["status"]
            if status == "ok":
                status = "paths" if response["paths"] else "empty"
            statuses[status] = statuses.get(status, 0) + 1
        print("Graph routing", statuses)
        print("Intermediate questions with paths after lowercasing", lowercase_probe(cases))
    for method in cases[0]["responses"]:
        for judge in ("score", "second"):
            print(
                method,
                judge,
                sum(c[judge][method] for c in cases),
                {
                    k: sum(c[judge][method] for c in cases if c["kind"] == k)
                    for k in sorted({x["kind"] for x in cases})
                },
            )
    for model in NEW_MODELS:
        for judge in ("score", "second"):
            paired_interval(cases, judge, model + "/hybrid", model + "/rag")


def paired_interval(cases, judge, method, baseline):
    clusters: dict[str, list[int]] = {}
    for row in cases:
        if row["event"]:
            clusters.setdefault(row["event"], []).append(row[judge][method] - row[judge][baseline])
    rng = random.Random(10844)
    means = [sum(v) / len(v) for v in clusters.values()]
    deltas = sorted(100 * sum(rng.choices(means, k=len(means))) / len(means) for _ in range(2000))
    print(
        method + " minus " + baseline,
        judge,
        "event-balanced difference",
        round(100 * sum(means) / len(means), 1),
        "95% interval",
        round(deltas[50], 1),
        round(deltas[1950], 1),
    )


def metrics(records, name):
    rated = [r for r in records if r["human"] is not None]
    tp = sum(r[name] and r["human"] for r in rated)
    fp = sum(r[name] and not r["human"] for r in rated)
    fn = sum(r["human"] for r in rated) - tp
    return [
        tp,
        fp,
        fn,
        *[
            round(100 * n / d, 1) if d else None
            for n, d in [(tp, tp + fp), (tp, tp + fn), (2 * tp, 2 * tp + fp + fn)]
        ],
    ]


def grounding_summary(cases):
    graph = Graph.load(Path("out/causal_graph.json"), implied=False)
    for group in (False, True):
        panel = [c for c in cases if ("audit" in c) == group]
        print("Additional audit questions" if group else "Development questions", len(panel))
        for method in panel[0]["responses"]:
            print(
                method,
                "passes",
                *[sum(c[judge][method] for c in panel) for judge in ("score", "second")],
            )
            if method in ("graph", "grounded"):
                for kind in sorted({c["kind"] for c in panel}):
                    subset = [c for c in panel if c["kind"] == kind]
                    print(
                        kind,
                        len(subset),
                        *[sum(c[judge][method] for c in subset) for judge in ("score", "second")],
                    )
        if not group:
            for judge in ("score", "second"):
                paired_interval(panel, judge, "grounded", "graph")
        ranks = []
        for c in panel:
            if not c["event"] or c["kind"] == "consequence":
                continue
            matches = [n for n in graph.seeds if n == c["event"] or n[3:9] == c["event"]]
            if len(matches) != 1:
                continue
            original = ground(graph, c["question"]).get("targets", [])[:5]
            ranks.append((matches[0], {"original": original, **c["improved"]["ranks"]}))
        print("Event ID matches in first and first five of", len(ranks))
        for name in ["original", "lexical", "metadata", "semantic", "reranked"]:
            print(name, *[sum(n in r.get(name, [])[:k] for n, r in ranks) for k in (1, 5)])
        print("Returned paths", sum(bool(c["improved"]["paths"]) for c in panel))
        if group:
            print(
                "Audit edges returned",
                sum(any(c["edge"] in p["edges"] for p in c["improved"]["paths"]) for c in panel),
            )


def summarize(data):
    if "grounding" in data:
        grounding_summary(data["grounding"])
    if "challenge" in data:
        print("Five items")
        challenge_summary(data["challenge"])
        if "seven" in data:
            print("Seven items")
            challenge_summary(data["seven"])
        if "standalone" in data:
            print("Standalone graph and five-item answers regraded together")
            challenge_summary(data["standalone"])
        verification_summary(data["verification"])
        print("AI reference only")
        sample_summary(
            data["sample"], {r["id"]: r["ai"] for r in data["sample"] if r["ai"] is not None}
        )
        structural_summary(data["structure"])
        intervals(data["links"])
    if "paired" in data:
        paired_summary(data["paired"])
    links = data["links"]
    for name in ("keyword", "cnc", "one", "first", "original", "gpt", "haiku"):
        decoys = [r for r in links if r["human"] is None]
        print(
            name,
            metrics(links, name),
            "decoys",
            sum(r[name] for r in decoys) if name != "first" else "n/a",
            "unmatched quotes",
            sum(r.get(name + "_invalid", False) for r in links),
        )
    for name in ("first", "second"):
        decided = [a for a in data["audit"] if a[name] != "unsure"]
        print(name, sum(a[name] == "accept" for a in decided), len(decided))
    joint = [a for a in data["audit"] if "unsure" not in (a["first"], a["second"])]
    print("agreement", sum(a["first"] == a["second"] for a in joint), len(joint))
    for name in ("graph", "closed", "rag"):
        cases = data["qa"]
        hits = [sum(bool(q["matches"][name]) for q in cases if q["variant"] == v) for v in (0, 1)]
        both = [set(q["matches"][name]) & set(q["check"][name]) for q in cases]
        print("shared hits", sum(map(bool, both)), "shared causes", sum(map(len, both)))
        print(
            name,
            hits,
            sum(hits),
            "matched causes",
            sum(len(q["matches"][name]) for q in cases),
            "nonempty",
            sum(bool(q["answers"][name]) for q in cases),
        )
