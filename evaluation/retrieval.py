from causal_query import explain
from evaluation.grounding import seed_card
from evaluation.inputs import rows


def passages(z):
    articles = rows(z, "focal_events/protest-2000.weak.v1.annotations.jsonl")
    kept = [a for a in articles if a["review_status"] == "REVIEWED"]
    if len(kept) != 915:
        raise ValueError("Check the frozen article split")
    chunks = []
    for a in kept:
        words = a["article_text"].split()
        for start in range(0, len(words), 160):
            chunks.append(
                (a["article_id"], a["headline"] + " " + " ".join(words[start : start + 200]))
            )
    return chunks


def indexes(z, graph, count=5):
    from sklearn.feature_extraction.text import TfidfVectorizer

    def ranker(records, count):
        vectorizer = TfidfVectorizer(stop_words="english")
        matrix = vectorizer.fit_transform(text for _, text in records)

        def rank(question):
            scores = (matrix @ vectorizer.transform([question]).T).toarray().ravel()
            return [records[i] for i in (-scores).argsort(kind="stable")[:count]]

        return rank

    return ranker(passages(z), count), ranker(
        [(n, seed_card(graph.nodes[n])) for n in graph.seeds], 20
    )


def selected_paths(graph, question, candidates, choice):
    if type(choice) is not int or not 0 <= choice <= len(candidates):
        raise ValueError("Invalid protest index")
    if not choice:
        return None, []
    node = candidates[choice - 1][0]
    return node, explain(graph, question, node=node, k=5)["paths"]


def graph_response(graph, case):
    direction = "effects" if case["kind"] == "consequence" else "causes"
    result = explain(graph, case["question"], direction=direction, k=5)
    paths = result.get("paths", [])
    if paths:
        answer = " ".join(p["text"] for p in paths)
    elif result["status"] == "clarify":
        answer = "That matches several stories. Which one do you mean?"
    elif result.get("outside_2024"):
        years = " or ".join(result["outside_2024"])
        answer = f"The graph covers 2024 only, so it has nothing for {years}."
    else:
        answer = ""
    return {
        "answer": answer,
        "status": result["status"],
        "paths": len(paths),
        "missing": result.get("missing", []),
    }
