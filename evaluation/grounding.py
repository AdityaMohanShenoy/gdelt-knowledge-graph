import calendar
import datetime
import re

from causal_query import (
    PLACES,
    label,
    node_date,
    path_score,
    paths_to,
    sentence,
    tokens,
    years_outside,
)


def seed_card(node):
    url_words = [
        u.split("?")[0].rstrip("/").split("/")[-1].replace("-", " ")
        for u in node.get("source_urls", [])[:2]
    ]
    return " ".join(
        [(node.get("date") or "")[:10], label(node), *node.get("locations", []), *url_words]
    )[:340]


EMBEDDER = ("sentence-transformers/all-MiniLM-L6-v2", "1110a243fdf4706b3f48f1d95db1a4f5529b4d41")


RERANKER = ("cross-encoder/ms-marco-MiniLM-L6-v2", "233902d25c440f23af6f7d6e94d2946bac0bee0a")


def parse_question(question):
    text = question.strip()
    bridge = re.search(
        r"\bhow (?:did|does) (.+?) (?:lead|contribute|relate) to (.+?)(?:\?|$)", text, re.I
    )
    if bridge:
        destination = bridge[2]
        origin = (
            re.split(r"\bantecedent:\s*", text, flags=re.I)[-1]
            if re.search(r"\bantecedent:", text, re.I)
            else bridge[1]
        )
        return "bridge", destination, origin
    if re.search(
        r"\b(?:followed|led to what|consequences? of|effects? of|lead to what|resulted from)\b"
        r"|^what (?:did|does) .+ lead to",
        text,
        re.I,
    ):
        return "effects", text, ""
    if re.search(
        r"\b(?:two|both|multiple|several|distinct|different)\b.{0,30}\b(?:reasons|causes|factors)\b",
        text,
        re.I,
    ):
        return "multiple", text, ""
    return "causes", text, ""


def event_text(graph, node):
    entry = graph.nodes[node]
    day = node_date(entry)
    when = datetime.date.fromisoformat(day[:10]).strftime("%d %B %Y") if day else ""
    fields = [when, label(entry), *entry.get("actors", []), *entry.get("locations", [])]
    quotes = [e["evidence"][0]["text"] for e in graph.parents.get(node, []) if e["evidence"]]
    return " ".join([*fields, seed_card(entry), *quotes])[:760]


def ordered(scores):
    return sorted(scores, key=lambda n: (-scores[n], n))


def scale_scores(scores):
    scale = max(scores.values(), default=0)
    return {n: s / scale for n, s in scores.items()} if scale > 0 else {}


class EventMatcher:
    def __init__(self, graph, encoder, reranker):
        self.graph = graph
        self.encoder = encoder
        self.reranker = reranker
        self.nodes = sorted(set(graph.seeds) | set(graph.children))
        self.cards = {n: event_text(graph, n) for n in self.nodes}
        self.vectors = encoder.encode(
            list(self.cards.values()), normalize_embeddings=True, show_progress_bar=False
        )

    @classmethod
    def local(cls, graph):
        import torch
        from sentence_transformers import CrossEncoder, SentenceTransformer

        torch.set_num_threads(min(4, torch.get_num_threads()))

        def load(factory, spec):
            return factory(spec[0], revision=spec[1], device="cpu", local_files_only=True)

        return cls(graph, load(SentenceTransformer, EMBEDDER), load(CrossEncoder, RERANKER))

    def rank(self, question, focus, mode):
        graph = self.graph
        pool = set(graph.children if mode == "effects" else graph.seeds)
        lexical = {n: v for n, v in graph.relevance(question).items() if n in pool}
        months = {
            i
            for i, name in enumerate(calendar.month_name)
            if i and re.search(r"\b" + name + r"\b", focus, re.I)
        }
        terms = set(tokens(focus))
        adjusted = {}
        for n in pool:
            entry = graph.nodes[n]
            day = node_date(entry)
            boost = 2.0 if day and len(months) == 1 and int(day[5:7]) in months else 1.0
            for field in ["actors", "locations"]:
                matched = terms.intersection(tokens(" ".join(entry.get(field, []))))
                boost *= 1 + 0.12 * min(2, len(matched))
            adjusted[n] = lexical.get(n, 0) * boost
        vec = self.encoder.encode(focus, normalize_embeddings=True, show_progress_bar=False)
        semantic = {
            n: max(0, float(v))
            for n, v in zip(self.nodes, self.vectors @ vec, strict=True)
            if n in pool
        }
        bm = scale_scores(adjusted)
        dense = scale_scores(semantic)
        blended = {n: 0.65 * bm.get(n, 0) + 0.35 * dense.get(n, 0) for n in pool}
        five = ordered(blended)[:5]
        scores = self.reranker.predict(
            [(focus, self.cards[n]) for n in five], show_progress_bar=False
        )
        final = {n: 0.7 * blended[n] + 0.3 * float(s) for n, s in zip(five, scores, strict=True)}
        return (
            dict(
                lexical=ordered(lexical)[:5],
                metadata=ordered(adjusted)[:5],
                semantic=five,
                reranked=ordered(final),
            ),
            final,
            semantic,
        )

    def answer(self, question):
        mode, focus, origin = parse_question(question)
        graph = self.graph
        result: dict = dict(mode=mode, answer="", paths=[], node=None, status="no_match", ranks={})
        if years_outside(focus) and "2024" not in focus:
            return dict(
                result, answer="I cannot answer this question because the archive only covers 2024."
            )
        ranks, scores, dense = self.rank(question, focus, mode)
        result["ranks"] = ranks
        candidates = ranks["reranked"]
        best = candidates[0]
        terms = set(tokens(focus))
        overlap = terms.intersection(graph.docs[best]) - {"2024"}
        locations = terms.intersection(PLACES)
        if not overlap and dense[best] < 0.45:
            return result
        if locations and not locations.issubset(graph.vocabulary(graph.component[best])):
            return result
        close = len(candidates) > 1 and scores[candidates[1]] >= 0.94 * scores[best]
        broad = not any(graph.idf.get(t, 0) >= 3.8 for t in terms - GENERIC)
        if close or broad:
            return dict(
                result,
                status="clarify",
                options=[seed_card(graph.nodes[n]) for n in candidates],
                answer="Which protest do you mean? Please specify a group, location or date.",
            )
        result["node"] = best
        chains = paths_to(graph, best, direction="effects" if mode == "effects" else "causes")
        if mode == "bridge":
            chains = [p for p in chains if len(p) >= 2]
            if not chains:
                return result
            descriptions = [
                label(graph.nodes[p[0]["source"]]) + " " + p[0]["evidence"][0]["text"]
                for p in chains
            ]
            embeddings = self.encoder.encode(
                [origin, *descriptions], normalize_embeddings=True, show_progress_bar=False
            )
            similarity = embeddings[1:] @ embeddings[0]
            chains = [
                chains[i] for i in (-similarity).argsort(kind="stable") if similarity[i] >= 0.35
            ]
        else:
            if mode == "effects":
                chains = [p for p in chains if p[-1]["target"] in graph.seeds]
            chains.sort(key=lambda p: -path_score(p, {}, 0))
        seen = set()
        for chain in chains:
            endpoint = chain[-1]["target"] if mode == "effects" else chain[0]["source"]
            if endpoint in seen:
                continue
            seen.add(endpoint)
            result["paths"].append(
                dict(text=sentence(graph, chain), edges=[e["id"] for e in chain])
            )
            if len(seen) == (2 if mode == "multiple" else 5):
                break
        if len(seen) < (2 if mode == "multiple" else 1):
            return dict(result, paths=[])
        return dict(result, status="ok", answer=" ".join(p["text"] for p in result["paths"]))


GENERIC = set(
    tokens(
        "why did what caused prompted protest demonstration demonstrating strike march "
        "walkout rally road block people protesters India Indian led happen held call stage reason"
    )
)
