import csv
import json
import random
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from evaluation.inputs import digest, pilot, rows
from evaluation.provider import CHECKER, GPT, HAIKU, balance, request

CNC_SHA = "6e865e3eb2d25b20ce682f905b325142957ed8e0aa9f20edabaf35359a8f5097"


ONE = """Which numbered candidates caused or motivated the effect according to the news text?
Example: effect: Bus drivers stopped work. Candidate 1: Unpaid wages. Article: Drivers stopped
work because wages were unpaid. Output: {"accept":[1]}
Return only JSON with accept listing all accepted candidate numbers, or [] if none."""


GATE = """Apply the supplied rubric. Reject duplicates, reversed direction and mere co-occurrence.
Return ONLY a JSON object {"accept":{"1":"short exact supporting quotation"}}.
Include only accepted candidate numbers, with one verbatim quote per acceptance from an effect
article or that candidate's sentences. If none qualify return {"accept":{}}.
The output format above overrides the rubric's format. Do not add explanations.\n"""


def packet_data(packet):
    return {
        "effect": packet["effect"],
        "articles": [{k: a[k] for k in ("headline", "text")} for a in packet["effect_articles"]],
        "candidates": {
            str(i): {k: v for k, v in c.items() if k != "candidate_id"}
            for i, c in enumerate(packet["candidates"], 1)
        },
    }


def votes(packet, answer, gated):
    accepted = answer["accept"]
    if not isinstance(accepted, dict if gated else list):
        raise ValueError("Wrong response schema")
    if isinstance(accepted, dict):
        accepted = {k: v for k, v in accepted.items() if k.isdigit()}
    if any(not 1 <= int(i) <= len(packet["candidates"]) for i in accepted):
        raise ValueError("Candidate index out of bounds")
    documents = [a["text"] for a in packet["effect_articles"]]
    out = {}
    for i, candidate in enumerate(packet["candidates"], 1):
        if gated:
            quote = accepted.get(str(i))
            if isinstance(quote, dict):
                quote = quote.get("evidence")
            match = (
                isinstance(quote, str)
                and quote
                and any(quote in t for t in documents + candidate["sentences"])
            )
            vote = "pass" if match else ("invalid" if str(i) in accepted else "reject")
        else:
            vote = "pass" if i in map(int, accepted) else "reject"
        out[candidate["candidate_id"]] = vote
    return out


def run_links(z, key, cache):
    rubric = Path("docs/causal-annotation-rubric-v2.md").read_text()
    gate = GATE + "Each packet" + rubric.split("Each packet")[1].split("Every judgement")[0]
    packets = rows(z, "final/blind-pass.packets.jsonl")
    for name, model, prompt in [("one", GPT, ONE), ("gpt", GPT, gate), ("haiku", HAIKU, gate)]:

        def predict(packet):
            record = request(
                key, cache, model, prompt, packet_data(packet), 256 if name == "one" else 2048
            )
            return votes(packet, record["answer"], name != "one")

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(predict, packets))
        merged = {k: v for r in results for k, v in r.items()}
        (cache / (name + ".votes")).write_text(json.dumps(merged))
        print(name, len(merged), "remaining", balance(key), flush=True)


CUE = re.compile(
    r"\b(because|due to|owing to|in response to|in protest|against|over|following|after|"
    r"led to|sparked|triggered|prompted|caused|resulted in|demand(?:ing|ed|s)?)\b",
    re.I,
)


def sample_review(z):
    excluded = {r["claim_id"] for r in rows(z, "graph/human-edge-review.v5.jsonl")}
    articles = {
        r["article_id"]: r for r in rows(z, "focal_events/protest-2000.weak.v1.annotations.jsonl")
    }
    nodes = {}
    for stem, field in [
        ("canonical", "canonical_event_id"),
        ("canonical-conditions", "canonical_condition_id"),
    ]:
        for node in rows(z, f"events/protest-2000.{stem}.jsonl"):
            nodes[node[field]] = node
    first = {
        r["claim_id"]: r["review_status"] == "ACCEPTED"
        for r in rows(z, "events/protest-2000.edges.l1.jsonl")
    }
    second = {
        r["claim_id"]: r["review_status"] == "ACCEPTED"
        for r in rows(z, "events/protest-2000.edges.blind.jsonl")
    }
    groups: dict[bool, list[dict]] = {True: [], False: []}
    for claim in rows(z, "events/protest-2000.claims.l1.new.jsonl"):
        cid = claim["claim_id"]
        if cid in excluded or not claim["evidence"]["effect"] or not claim["evidence"]["cause"]:
            continue
        if any(
            articles[r["article_id"]]["split"] != "extension" for r in claim["evidence"]["effect"]
        ):
            continue
        groups[first[cid]].append(claim)
    rng = random.Random(10844)
    sample = [c for group in groups.values() for c in rng.sample(group, 150)]
    rng.shuffle(sample)
    private, public, sources = [], [], {}
    for c in sample:
        cid = c["claim_id"]
        item = {"id": digest(cid.encode())[:16]}
        for side in ("cause", "effect"):
            node = nodes[c[side + "_event_id"]]
            item[side] = {
                "label": node["description"],
                "date": node.get("best_time"),
                "places": node.get("locations", []),
                "evidence": [[r["article_id"], r["sentence"]] for r in c["evidence"][side]],
            }
            for aid, _ in item[side]["evidence"]:
                a = articles[aid]
                sources[aid] = [a["headline"], a["article_text"]]
        private.append(item)
        public.append(
            {
                "id": item["id"],
                "first": first[cid],
                "gate": first[cid] and second[cid],
                "weight": len(groups[first[cid]]) / 150,
                "event": c["effect_event_id"],
            }
        )
    return private, public, sources


def compare_review(z, key, cache, model):
    private, public, _ = sample_review(z)
    prompt = """Judge each proposed cause of an event using only the supplied excerpts.
Accept if text states or clearly implies the proposed causal direction, including a grievance,
organising call, escalation or response. Reject wrong events, mere chronology, duplicates and
co-occurrence. Use unsure for genuine ambiguity. Return JSON with each item number as key
and accept, reject or unsure as value. Do not explain."""
    one = """Classify each proposed cause of an effect from news. Example: unpaid wages caused
a strike when drivers said they stopped work because wages were unpaid. Output {"1":"accept"}.
For the actual items return JSON mapping every number to accept or reject only."""

    def batch(start):
        data: dict[int, dict] = {}
        for i, item in enumerate(private[start : start + 5], 1):
            data[i] = {}
            texts = []
            for side in ("cause", "effect"):
                obj = item[side]
                evidence = [s for _, s in obj["evidence"]]
                texts.extend(evidence)
                data[i][side] = [obj["label"], obj["date"], evidence[:3]]
            row = public[start + i - 1]
            row["keyword"] = any(CUE.search(s) for s in texts)
            row["cnc"] = bool(max(model.predict_proba(texts)[:, 1]) >= 0.5)
        for name, engine, instruction in [("one", GPT, one), ("ai", CHECKER, prompt)]:
            result = request(key, cache, engine, instruction, data, 1000)["answer"]
            for i in data:
                decision = result[str(i)].strip().lower()
                if decision not in ("accept", "reject", "unsure"):
                    raise ValueError("Unknown vote")
                public[start + i - 1][name] = decision == "accept" if decision != "unsure" else None

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(batch, range(0, len(private), 5)))
    (cache / "sample.results").write_text(json.dumps(public))
    print("Independent AI sample", len(public), balance(key))


def train(path):
    if digest(path.read_bytes()) != CNC_SHA:
        raise ValueError("Expected CNC V2 train_subtask1.csv")
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    with path.open(encoding="utf-8-sig", newline="") as source:
        records = list(csv.DictReader(source))
    classifier = make_pipeline(TfidfVectorizer(ngram_range=(1, 2)), LogisticRegression())
    return classifier.fit([r["text"] for r in records], [int(r["label"]) for r in records])


def baselines(z, model):
    records = pilot(z)
    for packet in rows(z, "final/blind-pass.packets.jsonl"):
        for candidate in packet["candidates"]:
            sentences = candidate["sentences"] + packet["effect"]["sentences"]
            records[candidate["candidate_id"]].update(
                keyword=any(CUE.search(s) for s in sentences),
                cnc=bool(max(model.predict_proba(sentences)[:, 1]) >= 0.5),
            )
    return records
