import json
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from causal_query import Graph, explain
from evaluation.grading import grade_matches, grade_support
from evaluation.inputs import read
from evaluation.provider import (
    AUDITOR,
    CHECKER,
    GENERATORS,
    GPT,
    GRADER,
    HAIKU,
    KIMI,
    NEW_MODELS,
    balance,
    request,
)
from evaluation.questions import QUESTIONS, references
from evaluation.retrieval import indexes, selected_paths

ANSWER = """Answer the question with up to five specific reported causes, including preceding
events if relevant. Use at most 120 words. If unsure return an empty answer. Return only JSON
{"answer":"..."}."""


JUDGE = """For each answer independently, identify which numbered reference causes it conveys as
reasons or antecedents of the specified protest. Accept concrete paraphrases. Require the same
underlying fact and causal direction. Exclude mere topic overlap, a different protest, generic
demands, facts only in the question and unsupported guesses about meaning. A refusal scores no
matches. Return only JSON mapping every answer letter to a list of integers, e.g.
{"A":[1,3],"B":[],"C":[2]}. Do not rank answers."""


def qa_case(key, cache, graph, question, event, causes, top):
    response = explain(graph, question, k=5)
    answers = {"graph": " ".join(p["text"] for p in response.get("paths", []))}
    for method in ("closed", "rag"):
        data = {"question": question}
        prompt = ANSWER
        if method == "rag":
            data["passages"] = [text for _, text in top]
            prompt += " Use only the supplied passages. Abstain if the event is absent."
        answers[method] = request(key, cache, GPT, prompt, data, 512)["answer"]["answer"]
    order = list(answers)
    random.Random(question).shuffle(order)
    slots = dict(zip("ABC", order, strict=True))
    data = {
        "question": question,
        "event": event,
        "causes": dict(enumerate(causes, 1)),
        "answers": {letter: answers[name] for letter, name in slots.items()},
    }

    def judge(model):
        result = request(key, cache, model, JUDGE, data, 512)["answer"]
        if any(answers[name] and letter not in result for letter, name in slots.items()):
            prompt = JUDGE + " Include all three keys A, B and C even if an answer is blank."
            result = request(key, cache, model, prompt, data, 512)["answer"]
        matches = {
            name: sorted(set(result[letter])) if answers[name] else []
            for letter, name in slots.items()
        }
        if any(not 1 <= n <= len(causes) for ids in matches.values() for n in ids):
            raise ValueError("Unknown cause")
        return matches

    primary = judge(HAIKU)
    secondary = judge(GPT)
    return {
        "question": question,
        "event": event,
        "causes": causes,
        "answers": answers,
        "matches": primary,
        "check": secondary,
        "retrieved": [a for a, _ in top],
        "status": response["status"],
    }


def run_qa(z, key, cache):
    events = {
        x["event_id"]: x["event"]
        for i in (1, 2)
        for x in json.loads(read(z, f"final/documented-chain-packets.{i}.json"))
    }
    refs = {
        x["event_id"]: [c["cause"] for c in x["causes"]]
        for x in json.loads(read(z, "final/documented-causes.json"))
    }
    graph = Graph.load(Path("out/causal_graph.json"), implied=False)
    articles, _ = indexes(z, graph)

    def ask(pair):
        eid, variant = pair
        question = QUESTIONS[eid][variant]
        top = articles(question)
        return {
            "id": eid,
            "variant": variant,
            **qa_case(key, cache, graph, question, events[eid], refs[eid], top),
        }

    with ThreadPoolExecutor(2) as pool:
        cases = list(pool.map(ask, [(eid, i) for eid in QUESTIONS for i in (0, 1)]))
    (cache / "questions.results").write_text(json.dumps(cases))
    print("Questions", len(cases), "remaining", balance(key))


LOCATE = """Choose the single numbered protest that best matches the question using the date,
participants, place and event descriptions. The date may refer to a report shortly after the
protest. Do not substitute a related protest from another date or place. If no plausible match
exists, return zero. Output only JSON {"node":1}."""


CITED = """Answer the question from the supplied news evidence only. Return up to five distinct
specific reported causes of the requested protest, including earlier causal steps where supported.
Write one concise claim per item, explicitly stating any link to an intermediate event.
Cite one or two numbered evidence items per claim. Use only item numbers from the input.
For a graph path, rely on the source quotations and check the stated direction. Avoid unrelated
protests and unsupported inferences. At most 120 words total. Abstain with an empty list if
the event is absent. Return only JSON {"claims":[{"text":"...","cite":[1]}]}."""


def generate(key, cache, model, graph, question, candidates, texts):
    select = {"question": question, "events": dict(enumerate((s for _, s in candidates), 1))}
    decision = request(key, cache, model, LOCATE, select, 2048 if model == KIMI else 768)
    node, paths = selected_paths(graph, question, candidates, decision["answer"]["node"])
    answers = {"lookup": " ".join(p["text"] for p in paths)}
    claims = {}
    for method, sources in [("rag", texts), ("hybrid", texts + [p["text"] for p in paths])]:
        data = {"question": question, "evidence": dict(enumerate(sources, 1))}
        response = request(key, cache, model, CITED, data, 3072 if model == KIMI else 1600)[
            "answer"
        ]
        raw = [] if response.get("answerable") == "unanswerable" else response["claims"]
        if not isinstance(raw, list) or any(
            not isinstance(c["text"], str) or not isinstance(c["cite"], list) for c in raw
        ):
            raise ValueError("Invalid claims")
        claims[method] = raw
        answers[method] = " ".join(c["text"] for c in raw)
    return {"node": node, "answers": answers, "claims": claims}


def collect(z, key, cache, models=GENERATORS):
    graph = Graph.load(Path("out/causal_graph.json"), implied=False)
    articles, seeds = indexes(z, graph)
    cases = json.loads((cache / "questions.results").read_text())

    def ask(case):
        question = case["question"]
        top = articles(question)
        if case["retrieved"] != [a for a, _ in top]:
            raise ValueError("Retrieval drift")
        candidates = seeds(question)
        return generate(key, cache, model, graph, question, candidates, [t for _, t in top])

    for model in models:
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(ask, cases))
        (cache / (model.split("/")[1] + ".answers")).write_text(json.dumps(results))
        print(model, len(results), "remaining", balance(key), flush=True)


def assess(z, key, cache):
    graph = Graph.load(Path("out/causal_graph.json"), implied=False)
    articles, _ = indexes(z, graph)
    cases = json.loads((cache / "questions.results").read_text())
    answers = {
        m: json.loads((cache / (m.split("/")[1] + ".answers")).read_text()) for m in GENERATORS
    }
    pairs = references(z)

    def score(i):
        case = cases[i]
        results = {m: rows[i] for m, rows in answers.items()}
        texts = [t for _, t in articles(case["question"])]
        links = pairs[case["id"]]
        responses = {"graph": case["answers"]["graph"]}
        for m, item in results.items():
            responses.update({m + "/" + k: v for k, v in item["answers"].items()})
        return {
            "question": case["question"],
            "links": links,
            "models": results,
            "primary": grade_matches(key, cache, GRADER, case, responses, links),
            "secondary": grade_matches(key, cache, CHECKER, case, responses, links),
            "support": grade_support(key, cache, case["question"], texts, results, graph),
        }

    with ThreadPoolExecutor(3) as pool:
        grades = list(pool.map(score, range(len(cases))))
    (cache / "paired.results").write_text(json.dumps(grades))
    return grades


def verified_study(z, key, cache):
    cases = json.loads((cache / "questions.results").read_text())
    graph = Graph.load(Path("out/causal_graph.json"), implied=False)
    articles, _ = indexes(z, graph)
    answers = {
        m: json.loads((cache / (m.split("/")[1] + ".answers")).read_text()) for m in NEW_MODELS
    }
    pairs = references(z)

    def evaluate(i):
        case = cases[i]
        q = case["question"]
        texts = [s for _, s in articles(q)]
        results = {m: answers[m][i] for m in NEW_MODELS}
        keep = grade_support(key, cache, q, texts, results, graph, CHECKER)
        independent = grade_support(key, cache, q, texts, results, graph, AUDITOR)
        responses = {"graph": case["answers"]["graph"]}
        for m, result in results.items():
            responses.update({m + "/" + k: v for k, v in result["answers"].items()})
            for method in ("hybrid", "rag"):
                name = m + "/" + method
                mask = keep[name]
                responses[name + "_checked"] = " ".join(
                    c["text"] for c, use in zip(result["claims"][method], mask, strict=True) if use
                )
                independent[name + "_checked"] = [
                    v for v, use in zip(independent[name], mask, strict=True) if use
                ]
        scores = grade_matches(key, cache, AUDITOR, case, responses, pairs[case["id"]])
        return {
            "question": q,
            "models": results,
            "keep": keep,
            "audit": independent,
            "scores": scores,
        }

    with ThreadPoolExecutor(3) as pool:
        grades = list(pool.map(evaluate, range(len(cases))))
    (cache / "verification.results").write_text(json.dumps(grades))
    print("Verification", len(grades), balance(key))
