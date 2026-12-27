import csv
import hashlib
import io
import json
from pathlib import Path

from causal_query import Graph


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(z, name):
    return z.read(name).decode("utf-8-sig")


def rows(z, name):
    return [json.loads(line) for line in read(z, name).splitlines() if line.strip()]


def structural(z):
    universe = {}
    for i in (1, 2, 3):
        for row in rows(z, f"events/protest-2000.L{i}.edges.jsonl"):
            universe[row["claim_id"]] = (row["source_event_id"], row["target_event_id"])
    recovered = {
        r["claim_id"]
        for tag in ("r2", "r3", "r4", "r5", "stated", "stated2")
        for r in rows(z, f"events/protest-2000.edges.{tag}.jsonl")
    }
    graph = Graph.load(Path("out/causal_graph.json"))
    return {
        edge["id"]: [[*universe[c], c in recovered] for c in edge["claim_ids"]]
        for edge in graph.edges.values()
    }


def pilot(z):
    verdicts = {
        r["claim_id"]: r
        for r in rows(z, "graph/human-edge-review.v4.jsonl")
        if r["tier"] in (1, 2, 3)
    }
    graph = json.loads(read(z, "graph/causal-graph.7cf84d52e097a387.json"))
    edges = {e["id"]: e for e in graph["edges"]}
    key = json.loads(read(z, "final/blind-pass.key.json"))
    original = {
        c["candidate_id"]: c["decision"] == "accept"
        for p in rows(z, "final/blind-pass.judgements.jsonl")
        for c in p["candidates"]
    }
    records = {}
    seen = set()
    for cid, item in key.items():
        row = {"id": cid, "original": original[cid], "human": None}
        if item["arm"] == "edge":
            edge = edges[item["ref"]]
            labels = {(verdicts[k]["edge_id"], verdicts[k]["verdict"]) for k in edge["claim_ids"]}
            ((edge_id, label),) = labels
            if edge_id in seen or label not in {"accept", "reject"}:
                raise ValueError("Ambiguous human review")
            seen.add(edge_id)
            row.update(human=label == "accept", evidence=edge["evidence_quality"], first=True)
        records[cid] = row
    if len(seen) != 207 or len(records) != 410:
        raise ValueError("Incomplete pilot")
    return records


def audit(z):
    first = json.loads(read(z, "graph/second-grader-key.json"))["items"]
    second = {
        int(r[0]): r[1]
        for r in csv.reader(io.StringIO(read(z, "graph/second-grader-verdicts.csv")))
        if r and r[0].isdigit()
    }
    if set(second) != set(range(1, 101)) or len(first) != len(second):
        raise ValueError("Incomplete audit")
    return [
        {
            "n": i["n"],
            "quality": i["evidence_quality"],
            "first": i["first_verdict"],
            "second": {"Correct": "accept", "Incorrect": "reject", "Unsure": "unsure"}[
                second[i["n"]]
            ],
        }
        for i in first
    ]
