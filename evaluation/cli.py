import argparse
import json
import os
import zipfile
from pathlib import Path

from causal_query import Graph
from evaluation.baselines import baselines, compare_review, run_links, train
from evaluation.challenge import challenge_answers, grounding_study, score_challenge, score_graph
from evaluation.grounding import EventMatcher
from evaluation.inputs import audit, structural
from evaluation.paired import assess, collect, run_qa, verified_study
from evaluation.provider import NEW_MODELS, balance
from evaluation.review import review_page, signed_summary
from evaluation.statistics import summarize


def export(z, model, cache, output):
    records = baselines(z, model)
    for name in ("one", "gpt", "haiku"):
        responses = json.loads((cache / (name + ".votes")).read_text())
        if responses.keys() != records.keys():
            raise ValueError("Mismatched packet IDs")
        for cid, vote in responses.items():
            records[cid][name] = vote == "pass"
            if vote == "invalid":
                records[cid][name + "_invalid"] = True
    calls = []
    for path in sorted(cache.glob("*.json")):
        call = json.loads(path.read_text())
        calls.append(
            {
                **{k: call[k] for k in ("model", "hash")},
                "request_hash": call.get("request_hash", call["hash"]),
                **{k: call["usage"][k] for k in ("prompt_tokens", "completion_tokens", "cost")},
            }
        )
    data = {
        "structure": structural(z),
        "sample": json.loads((cache / "sample.results").read_text()),
        "challenge": json.loads((cache / "challenge.results").read_text()),
        "seven": json.loads((cache / "seven.results").read_text()),
        "standalone": json.loads((cache / "standalone.results").read_text()),
        "grounding": json.loads((cache / "grounding.results").read_text()),
        "verification": json.loads((cache / "verification.results").read_text()),
        "paired": json.loads((cache / "paired.results").read_text()),
        "links": list(records.values()),
        "audit": audit(z),
        "calls": calls,
        "qa": json.loads((cache / "questions.results").read_text()),
    }
    write_new(output, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    summarize(data)


PUBLISHED_RESULTS = Path("paper/results.json")


def write_new(path, content):
    with path.open("x", encoding="utf-8") as out:
        out.write(content)


REQUIRED_INPUTS = {
    "final/documented-chain-packets.1.json",
    "final/documented-chain-packets.2.json",
    "final/documented-causes.json",
    "final/blind-pass.packets.jsonl",
    "final/blind-pass.key.json",
    "final/blind-pass.judgements.jsonl",
    "focal_events/protest-2000.weak.v1.annotations.jsonl",
    "graph/causal-graph.7cf84d52e097a387.json",
    "graph/human-edge-review.v4.jsonl",
    "graph/human-edge-review.v5.jsonl",
    "graph/second-grader-key.json",
    "graph/second-grader-verdicts.csv",
    *[
        f"events/protest-2000.{name}.jsonl"
        for name in (
            "canonical",
            "canonical-conditions",
            "claims.l1.new",
            "edges.l1",
            "edges.blind",
            "L1.edges",
            "L2.edges",
            "L3.edges",
        )
    ],
    *[
        f"events/protest-2000.edges.{tag}.jsonl"
        for tag in (
            "r2",
            "r3",
            "r4",
            "r5",
            "stated",
            "stated2",
        )
    ],
}


def preflight(z, cnc):
    model = train(cnc)
    missing = REQUIRED_INPUTS.difference(z.namelist())
    if missing:
        raise ValueError(f"Missing evaluation inputs: {sorted(missing)}")
    if corrupt := z.testzip():
        raise ValueError(f"Corrupt evaluation input: {corrupt}")
    graph = Graph.load(Path("out/causal_graph.json"), implied=False)
    return model, EventMatcher.local(graph)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path)
    mode = parser.add_mutually_exclusive_group()
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--cnc", type=Path)
    parser.add_argument("--cache", type=Path)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--review", type=Path)
    mode.add_argument("--signed", type=Path)
    mode.add_argument("--ground", metavar="QUESTION")
    args = parser.parse_args()
    if args.ground is not None:
        if not args.ground.strip():
            parser.error("Use --ground with a nonempty question on its own")
        graph = Graph.load(Path("out/causal_graph.json"), implied=False)
        answer = EventMatcher.local(graph).answer(args.ground)
        answer["sources"] = {
            eid: graph.edges[eid]["source_urls"]
            for path in answer["paths"]
            for eid in path["edges"]
        }
        print(json.dumps(answer, indent=2, ensure_ascii=False))
        return
    if not args.live:
        data = json.loads((args.results or PUBLISHED_RESULTS).read_text(encoding="utf-8"))
        if args.review:
            if not args.archive:
                parser.error("Private review requires --archive")
            with zipfile.ZipFile(args.archive) as z:
                write_new(args.review, review_page(z, data))
        elif args.signed:
            signed_summary(data, json.loads(args.signed.read_text()))
        else:
            summarize(data)
        return
    if not all([args.archive, args.cnc, args.cache, args.results]):
        parser.error("Live runs need --archive, --cnc, --cache and a new --results file")
    if args.results.resolve() == PUBLISHED_RESULTS.resolve() or args.results.exists():
        parser.error("Use a new --results path separate from the published results")
    args.cache.mkdir(parents=True, exist_ok=True)
    if not args.results.parent.is_dir() or args.results.resolve() == args.cache.resolve():
        parser.error("Choose a file in an existing output directory")
    with zipfile.ZipFile(args.archive) as z:
        model, matcher = preflight(z, args.cnc)
        key = os.environ["OPENROUTER_API_KEY"]
        print("Starting balance", balance(key))
        run_qa(z, key, args.cache)
        collect(z, key, args.cache)
        assess(z, key, args.cache)
        run_links(z, key, args.cache)
        collect(z, key, args.cache, NEW_MODELS)
        verified_study(z, key, args.cache)
        compare_review(z, key, args.cache, model)
        for count in (5, 7):
            for generator in NEW_MODELS:
                challenge_answers(z, key, args.cache, generator, count)
            score_challenge(z, key, args.cache, count)
        score_graph(key, args.cache)
        grounding_study(z, key, args.cache, matcher)
        export(z, model, args.cache, args.results)
