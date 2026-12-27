import json
from pathlib import Path

from evaluation.baselines import sample_review
from evaluation.inputs import digest, read
from evaluation.statistics import sample_summary


def review_version(data):
    fields = [
        [r["id"] for r in data["sample"]],
        [[c["question"], c["targets"], c["slots"]] for c in data["challenge"]],
    ]
    return digest(json.dumps(fields, sort_keys=True).encode())


def review_page(z, data):
    private, public, sources = sample_review(z)
    if [r["id"] for r in public] != [r["id"] for r in data["sample"]]:
        raise ValueError("Wrong source data")
    refs = {x["event_id"]: x["causes"] for x in json.loads(read(z, "final/documented-causes.json"))}
    qa = []
    rules = {
        "intermediate": "Require the intervening step and its connection to the protest.",
        "consequence": "Require the specified protest as an outcome.",
        "multiple": "Require two different documented reasons for this protest.",
        "ambiguous": "Require a request for clarification without assuming a protest.",
        "outside": "Require an explicit refusal for the out-of-scope question.",
    }
    for i, c in enumerate(data["challenge"], 1):
        qa.append(
            {
                "id": f"q-{i}",
                "question": c["question"],
                "kind": c["kind"],
                "rule": rules.get(c["kind"], "Require one documented cause for this protest."),
                "targets": c["targets"],
                "slots": c["slots"],
                "evidence": refs.get(c["event"], []),
            }
        )
    payload = json.dumps(
        {"version": review_version(data), "links": private, "sources": sources, "qa": qa}
    ).replace("<", "\\u003c")
    html = Path("paper/review.html").read_text(encoding="utf-8")
    if html.count("REVIEW_DATA_HERE") != 1:
        raise ValueError("Expected a blank review template")
    return html.replace("REVIEW_DATA_HERE", payload)


def signed_summary(data, record):
    ratings = record["ratings"]
    if (
        record.get("signed") is not True
        or record.get("attested") is not True
        or not isinstance(record.get("reviewer"), str)
        or not record["reviewer"].strip()
        or record.get("version") != review_version(data)
        or not ratings
    ):
        raise ValueError("Expected a personally attested export for this dataset")
    link_ids = {r["id"] for r in data["sample"]}
    answer_ids = {
        f"q-{i}-{slot}" for i, c in enumerate(data["challenge"], 1) for slot in c["slots"]
    }
    if not set(ratings) <= link_ids | answer_ids or not set(ratings.values()) <= {
        "accept",
        "reject",
        "unsure",
    }:
        raise ValueError("Unexpected ID or verdict")
    for group, ids in [("links", link_ids), ("answers", answer_ids)]:
        print(
            group,
            {
                k: sum(ratings.get(i) == k for i in ids)
                for k in ("accept", "reject", "unsure", None)
            },
        )
    if link_ids <= ratings.keys():
        print("Human comparison on decided items")
        sample_summary(
            data["sample"], {i: ratings[i] == "accept" for i in link_ids if ratings[i] != "unsure"}
        )
    if answer_ids <= ratings.keys():
        for name in data["challenge"][0]["responses"]:
            decisions = []
            for i, c in enumerate(data["challenge"], 1):
                slot = next(k for k, v in c["slots"].items() if v == c["responses"][name]["answer"])
                decisions.append(ratings[f"q-{i}-{slot}"])
            print(
                name,
                decisions.count("accept"),
                "accepted of",
                100 - decisions.count("unsure"),
                "decided",
            )
