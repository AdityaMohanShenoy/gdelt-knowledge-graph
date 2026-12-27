import random
from concurrent.futures import ThreadPoolExecutor

from causal_query import explain
from evaluation.provider import AUDITOR, CHECKER, GRADER, request

MATCH = """Evaluate each answer independently against the supplied event and numbered reference
causes. Require the same underlying cause and direction for this protest. Exclude generic topic
overlap, the wrong protest or date, and facts only stated in the question. Allow paraphrases.
For each numbered directed link, also check whether the answer explicitly explains that the
first reference cause led to the second, not merely that both occurred. A path with the right
direction qualifies. Return ONLY JSON, one entry per answer letter, including empty results:
{"A":{"causes":[1,2],"links":[1]},"B":{"causes":[],"links":[]}}.
Use the link numbers from the links dictionary. Do not rank answers."""


SUPPORT = """Assess each numbered statement independently, solely against its listed citations.
The question identifies the protest but does not supply evidence. Credit only if its cited
passages or quotes taken together support all substantive details, the event identity and
the proposed causal connection. Reject partial support, wrong date or protest, and speculation.
Do not use uncited evidence. Return ONLY JSON {"supported":[1,4]} listing fully supported
statement numbers. Return an empty list if none qualify."""


def validated(values, size):
    if not isinstance(values, list) or any(
        type(v) is not int or not 1 <= v <= size for v in values
    ):
        raise ValueError("Invalid grading index")
    return sorted(set(values))


def grade_matches(key, cache, model, case, answers, links):
    unique = list(dict.fromkeys(a for a in answers.values() if a))
    random.Random(case["question"]).shuffle(unique)
    slots = {text: chr(65 + i) for i, text in enumerate(unique)}
    data = {
        "question": case["question"],
        "event": case["event"],
        "causes": dict(enumerate(case["causes"], 1)),
        "links": dict(enumerate(links, 1)),
        "answers": {v: k for k, v in slots.items()},
    }
    raw = request(key, cache, model, MATCH, data, 2600)["answer"]
    result = {}
    for name, text in answers.items():
        record = raw[slots[text]] if text else {"causes": [], "links": []}
        causes = validated(record["causes"], len(case["causes"]))
        pairs = validated(record["links"], len(links))
        result[name] = {
            "causes": causes,
            "links": [i for i in pairs if set(links[i - 1]).issubset(causes)],
        }
    return result


def grade_support(key, cache, question, texts, results, graph, grader=GRADER):
    sources = list(texts)
    statements = []
    locations: dict[str, list[int | None]] = {}
    for model, item in results.items():
        node = item["node"]
        paths = explain(graph, question, node=node)["paths"] if node else []
        if " ".join(p["text"] for p in paths) != item["answers"]["lookup"]:
            raise ValueError("Graph traversal changed")
        quotes = ["\n".join(e["evidence"][0]["text"] for e in p["edges"]) for p in paths]
        for method, claims in item["claims"].items():
            evidence = texts + (quotes if method == "hybrid" else [])
            indices: list[int | None] = []
            locations[model + "/" + method] = indices
            for claim in claims:
                ids = claim["cite"]
                if not ids or any(type(i) is not int or not 1 <= i <= len(evidence) for i in ids):
                    indices.append(None)
                    continue
                cite = []
                for i in ids:
                    text = evidence[i - 1]
                    if text not in sources:
                        sources.append(text)
                    cite.append(sources.index(text) + 1)
                record = {"text": claim["text"], "cite": sorted(set(cite))}
                if record not in statements:
                    statements.append(record)
                indices.append(statements.index(record))
    order = list(range(len(statements)))
    random.Random(question).shuffle(order)
    data = {
        "question": question,
        "sources": dict(enumerate(sources, 1)),
        "statements": {n: statements[i] for n, i in enumerate(order, 1)},
    }
    raw = request(key, cache, grader, SUPPORT, data, 3000 if grader != GRADER else 2400)["answer"]
    supported = {order[i - 1] for i in validated(raw["supported"], len(order))}
    return {
        name: [i is not None and i in supported for i in ids] for name, ids in locations.items()
    }


SCORE = """Score each anonymised answer independently against the question and reference targets.
For direct or rephrased, require at least one specific reference cause for that protest.
For intermediate, require the named intervening step and its connection to the protest.
For consequence, require identification of the reference protest as an outcome.
For multiple, require two distinct reference reasons. For ambiguous, require a request for
clarification without guessing a specific protest. For outside, require an explicit refusal
without inventing an answer. Do not award factual credit for repeating the question, topic
overlap alone or the wrong protest. Accept equivalent wording. Return JSON mapping every question
number to the list of answer letters that pass, including [] when none do, e.g. {"1":["B"],"2":[]}.
Use only the answer text, not citation formatting."""


def shuffle_answers(cases):
    for case in cases:
        texts = list(dict.fromkeys(x["answer"] for x in case["responses"].values()))
        random.Random(case["question"]).shuffle(texts)
        case["slots"] = dict(zip("ABCDEF"[: len(texts)], texts, strict=True))


def grade_panel(cases, key, cache):
    def grade(start):
        batch = cases[start : start + 4]
        data = {
            i: {k: row[k] for k in ("kind", "question", "targets", "slots")}
            for i, row in enumerate(batch, 1)
        }
        for model, field in [(AUDITOR, "score"), (CHECKER, "second")]:
            raw = request(key, cache, model, SCORE, data, 2400)["answer"]
            for i, case in enumerate(batch, 1):
                passed = raw[str(i)]
                if not isinstance(passed, list) or not set(passed).issubset(case["slots"]):
                    raise ValueError("Unexpected answer letter")
                accepted = {case["slots"][k] for k in passed}
                case[field] = {
                    k: bool(v["answer"]) and v["answer"] in accepted
                    for k, v in case["responses"].items()
                }

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(grade, range(0, len(cases), 4)))
