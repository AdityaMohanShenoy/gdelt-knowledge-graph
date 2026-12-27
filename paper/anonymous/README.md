# Anonymous review artifact

This artifact accompanies **Evidence-Grounded Causal Knowledge Graphs
from News: Construction, Verification and Graph-Augmented Question Answering**.
It contains the implemented construction and query system, its
published graph, annotation rubrics, measurement reports and automated tests.
It is a review snapshot, with no Git history, author contact details or links
to the identifying deployment. Reviewer aliases used by the annotation UI and
its tests are replaced consistently with neutral identifiers.

## Requirements and installation

- Python 3.11–3.14 and uv.
- Bun 1.3.14 or newer; Node.js is also used by the browser tests.
- Docker Compose for database integration tests.
- A LaTeX installation is needed only to build the separately supplied manuscript.

Check the unpacked files against the included SHA-256 manifest with
`shasum -a 256 -c MANIFEST.sha256`. Then install from the artifact root.

```bash
uv sync --locked --group pipeline --group ml
bun install --frozen-lockfile
bun x playwright install chromium
docker compose up -d postgres
```

The ML group supplies spaCy and its parser for the existing unit tests. Large
inference checkpoints are not included. The Docker service uses the local
development credentials in `docker-compose.yml` and exposes port 5432.

## Query the published graph

The committed `out/causal_graph.json` contains 1,188 nodes and 1,416 links. Query
execution uses the Python standard library and needs neither a database nor an
LLM API key:

```bash
uv run --no-sync python - <<'PY'
from pathlib import Path
from causal_query import Graph, explain

graph = Graph.load(Path("out/causal_graph.json"), implied=False)
answer = explain(graph, "Why were farmers protesting at the Punjab-Haryana border in February 2024?")
print(answer["status"])
for path in answer.get("paths", []):
    print(path["text"])
PY
```

Graph traversal returns stored reported causal links, rather than newly generated
causal conclusions. Supporting quotations and source URLs accompany each link.
The query's coverage fields describe recorded graph support; they do not measure
recall against all real-world causes. The default view hides unchecked implied
links. Fast-pass human accepts remain visible in review history and must not be
treated as careful human verification; see `docs/measurements/scale_2000.md`.

The snapshot also includes the dashboard's input Parquet and frontend assets:

```bash
uv run --no-sync python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/demo` for the demonstration.

## Tests

```bash
EVIDENCE_DATABASE_URL=postgresql://gdelt:gdelt_local@localhost:5432/gdelt \
  uv run --no-sync python -m pytest -q
uv run --no-sync python test_app.py
uv run --no-sync ruff check pipeline tests evaluation dashboard paper
```

The explicit evidence-store URL makes its integration tests use the Docker
service on 5432 instead of the code's historical default of 5433. Tests create
and remove isolated schemas. Browser tests require Chromium from the installation
step. Skipped tests are not passing integrations.

Run the TypeScript and browser checks from the artifact root.

```bash
bun run lint
bun run typecheck
bun run test
bun run test:e2e
```

Vitest checks Unicode selection and label validation in the article reviewer.
Playwright exercises draft recovery, attestation and signed export with synthetic
inputs in Chromium. The Python suite separately covers the article review API
and browser integration.

## Construction code and annotation instructions

The stages in `pipeline/20_extract_events.py` through `pipeline/40_build_graph.py`
implement extraction, canonicalisation, candidate retrieval, causal annotation,
expansion and compilation. The matching rubrics are under `docs/`. Measurement
reports under `docs/measurements/` describe each original run and its limitations.

Full snapshots, private packets, raw grader files and weights are excluded.
Historical reports refer to the original construction stages. The current
frozen file contains 1,999 records after screening one unsuitable extension
article. Of these, 915 were retained. The published default view filters
only one link because it honours the cursory review flags.

## Recompute the journal comparisons

From the unpacked root, run the following with no API key or database.

```bash
python -m paper.evaluation
python -m pytest -q tests/test_paper_evaluation.py
```

The first command uses only the standard library. The tests require pytest.
The replay reads the versioned `paper/results.json` directly. It contains the 410 blinded decisions
per method, 100 paired audit grades, 300 additional candidate decisions,
the initial 34 questions, both 100-prompt runs, the graph comparison and the hashes, model
identifiers, tokens and charges for cached responses. Costs omit discarded
attempts and availability probes. The graph tests rerun the questions and
compare the exact answers.

Pilot labels come from tiers 1–3 of v4. The last recorded verdict for each
claim includes an adjudicated unsure vote. We joined the 237 distinct claims
through the pilot graph version beginning 7cf84d52e097a387 and required a
one-to-one correspondence between 207 original links and reviewed links. The
remaining 203 candidates have null human labels and contribute only to decoy
counts. Metrics are TP, FP, FN, precision, recall and F1, in that order.
An invalid quotation counts as a rejection. The audit joins graders by sample
number and excludes unsure votes separately for each denominator.

The 17 event references come from the prior external-source study in
`docs/measurements/final_evaluation.md`. The two questions per event share a
cause list. Each row gives the question, answers, retrieved article IDs and
one-based indices into that list. Claude Haiku 4.5 supplies `matches` and
GPT-4.1 mini supplies `check`. The agreement check requires a shared index.
Empty answers receive zero. These automatic matches cannot establish that
every statement in an answer is supported.

## Paired RQ4 follow-up

The `paired` records follow the same order as `qa`. The question is the only
input to retrieval. A lexical search ranks graph protests using their dates,
labels, locations and words from article URLs. Each generator can select
one of the top 20 or abstain. The `lookup` answer gives up to five paths from
the selected node. Each generator also answers from five article passages
alone (`rag`) and with those paths appended (`hybrid`). The prompt and original
passages are held fixed within model. Without a selection the cache returns
the identical article answer. The hybrid can receive more input tokens.

The seven methods include the unchanged graph answers. The judges see each
distinct nonempty answer once per question, in shuffled order. Empty answers
receive zero. Compare the methods within each judge. The primary judge is
Claude Sonnet 5.6 and the secondary judge is Gemini 3.8 Flash. Cause indices
refer to the original reference lists. Link indices refer to the ordered
pairs in `links`. Credit requires both endpoints and a directed connection.
There are 206 cause and 56 link opportunities across the two wordings.

In each generated claim, citations 1–5 identify the retrieved passages and
6–10 identify graph paths in order. The primary judge checked each claim
using its cited passages or the underlying edge quotations, without the
reference labels. The `support` arrays align with the claim lists. Invalid
citations fail. A negative verdict indicates insufficient support and does
not by itself establish a false claim. Regrading against article text needs
the private input ZIP. Different graders, prompts and citation requirements
prevent a controlled comparison with the earlier GPT-4.1 mini results.

## Additional checks and uncertainty

The pilot bootstrap samples 93 packets with replacement 2,000 times using
seed 10844. The same draw is used across methods. The empirical precision
interval for a model with zero observed false positives is degenerate.
It should not be interpreted as certainty about unseen examples.
The quotation sensitivity counts unmatched quotations as acceptance votes
only in the relaxed condition. The graph calculation holds the surviving
claims fixed, maps their original endpoints and counts distinct directed
two-step paths on three different nodes. The strict date filter drops an
event pair if the start of the cause range exceeds the end of the effect
range. These are sensitivity checks, not new end-to-end annotation runs.

The `sample` records cover 150 acceptances and 150 rejections drawn without
replacement from the initial level-one scale-up. We excluded v5 reviewer
claim IDs, required effect evidence in the extension and required excerpts
for both endpoints. Each sampling weight is the stratum size divided by
150. Gemini supplied automated reference decisions, leaving 13 unsure.
The sample has no human decisions in this release. Compare weighted results
only within the sample. The one-shot and Gemini prompts used the first
three excerpts per endpoint, while keyword and CNC used all endpoint sentences.

## Sonnet and Kimi

The `verification` study repeats the 34-question protocol with Claude
Sonnet 5.6 and Kimi K3.1 Pro. Gemini 3.8 Flash flags claims for retention,
while GPT-5.4 mini judges citation support independently on all original
claims. The checked answers contain only retained statements in their
original order. Their support counts use the same independent judgments.
The auditor grades reference matches for the filtered and unfiltered texts.

The `challenge` study uses 100 prompts. The 34 original questions are joined
by 25 intermediate steps, 15 downstream actions, six requests for two causes,
ten ambiguous prompts and ten year controls. Event questions share the
original 17 references. This is a stress test with constructed questions.
The 25 intermediate prompts exclude two repetitive Ladakh demands and one
water-scarcity pair whose stated causal direction is unclear. For each event
with links, the first documented intermediate provides the downstream prompt.
These alternatives need human assessment for validity and uniqueness.

Each generator sees the same shuffled batches of four. The five-item
comparison uses five TF–IDF passages or replaces up to two with graph
paths from the top lexical protest. Item counts are equal, lengths can differ.
Both judges grade distinct answers in shuffled order without model names.
Pass criteria differ by task. The `score` field is GPT-5.4 mini and `second`
is Gemini. The paired intervals average within-event differences, then
resample 17 events 2,000 times. The 20 controls are outside those intervals.

The `seven` sensitivity run uses those same prompts with seven items.
The article arm supplies the top seven passages. The hybrid preserves
at least the first five and replaces the last one or two with the same
graph paths used under the five-item limit. Grading is separate for the
two runs.

The `standalone` comparison adds the original graph interface to the four
five-item answers. Both judges regrade this shuffled panel using the same
rubric. Scores can change when the alternatives and their order change.
The interface follows effects for consequence questions and causes otherwise.
It receives the unedited question and no event ID. We concatenate up to five
path texts verbatim, without an LLM or an answer length limit. For clarification
and years outside coverage we use the demo's fixed messages, omitting suggested
stories. Other misses and empty matches receive zero. The graph matched 28
prompts, including one with no downstream path. The 27 nonempty results
include three ambiguous prompts. Three intermediate questions mentioned a year outside 2024 in the antecedent and failed the year check first. The other 22 failed name matching, including the capitalised template label “Antecedent”. Lowercasing “Identify” and “Antecedent” produced paths for
eight of these 25 prompts in a separate diagnostic. We did not grade those
paths or change the benchmark prompts.
This extra grading pass leaves the original private review queue unchanged.

## Event grounding experiment

Use the ML group above. Fetch the two pinned public checkpoints once,
then run the optional local query from the artifact root. The original
dashboard and standard-library matcher remain unchanged.

```bash
uv run --no-sync python - <<'PY'
from huggingface_hub import snapshot_download
from paper.evaluation import EMBEDDER, RERANKER
for model, revision in (EMBEDDER, RERANKER):
    snapshot_download(model, revision=revision,
                      allow_patterns=["*.json", "model.safetensors", "vocab.txt"])
PY
HF_HUB_OFFLINE=1 uv run --no-sync python -m paper.evaluation --ground "Why did farmers block railway tracks in Punjab on 10 March 2024?"
```

The query returns ranked candidate IDs, a decision, path text, edge IDs and
source URLs. Low confidence can yield a clarification with candidate events.
No completion API is involved. The CPU run used sentence-transformers 5.7.0
and torch 2.16.0. Model files are excluded. The existing score replay
requires neither model.

The `grounding` rows preserve all candidate lists and blinded grades. The
100 original prompts informed development of the rules and thresholds.
The query text determines the route. For causes, the candidate set consists
of protest seeds. For effects it consists of nodes with outgoing links.
The original method's target list follows its component and ambiguity filters.
For 61 of the 65 cause-oriented prompts, the pilot event ID matches one
published seed. Four questions about one missing ID are excluded only from
the ID diagnostic. Scores count exact matches at ranks one and one to five,
before the new confidence filters. Misses count as zero.

1. Start with BM25 over the graph index restricted to eligible nodes.
2. Double a matching month score when the focus contains one month. For
   each of actor and location fields multiply by 1 + 0.12 per matched
   token, capped at two tokens per field.
3. Mix maximum-normalised lexical and positive cosine scores in proportions
   0.65 and 0.35. The all-MiniLM-L6-v2 encoder compares the question focus
   with dates, labels, participants, locations, URL terms and quotes.
4. Apply the ms-marco-MiniLM-L6-v2 cross-encoder to the top five and give
   it 30% of the final score. Break ties by node ID. Clarify when the
   runner-up scores at least 94% of the best or the focus has no specific
   term with IDF at least 3.8. Enforce place and year checks and reject
   weak matches. The exact patterns and generic terms are in the code.
5. Traverse up to three links. For intermediate questions match the origin
   to the first source label and quote by cosine (minimum 0.35), retaining
   paths with at least two links. Effects must end at a protest. Two-cause
   requests require distinct source IDs. Answers concatenate stored paths.

The new panel regrades unchanged five-item responses and original graph
answers alongside the new output. Judges can change votes across panels.
Use within-panel comparisons. The event-balanced bootstrap excludes controls,
and cannot account for rule selection on the same prompts.

The last 12 questions were drafted with AI from 12 selected links both
graders had accepted. Each comes from a different graph component outside
the 16 mapped development events. The reference combines the cause label
and a recorded quote. These questions test access to known graph content,
which favours the graph. Human review covered the links only. Kimi received
the same five-item article and hybrid protocols used previously, with the
original lexical selector for hybrid. We score exact audited edge inclusion
separately. All 12 events already rank first using restricted BM25 alone.
The new sample supplies no evidence of incremental neural gains.

## Private review and attestation

With the private input archive, generate the offline page outside the
release directory. Do not distribute this populated page with the paper.
It includes private article texts. The packaged `paper/review.html` is
the renderer template and does not contain these articles.

```bash
python -m paper.evaluation --archive "$EVALUATION_ZIP" --review "$REVIEW_PAGE"
python -m paper.evaluation --signed "$SIGNED_JSON"
```

The renderer validates the input before creating the page. A failed validation leaves the destination available for a retry. Existing pages are never overwritten.

The two queues cover the 300 additional links and 100 five-item prompts.
They hide model identities and existing ratings. Answer grading
compares the response with the supplied references. It does not ask the
reviewer to certify every generated citation. Identical answers share
one decision per question. Save draft downloads an unsigned copy. Review
and sign off requires a reviewer code and personal attestation, applies
only to entered decisions and exports a local JSON file. It is a self-report,
not authentication of the reviewer. No file is automatically uploaded.
The importer rejects drafts and wrong dataset IDs. It reports partial counts
and only computes comparisons for a completed queue, excluding unsure votes.
Reviewers should work separately and keep exports and codes private.

## Live reruns with private inputs

Supply a new output filename with `--results` for each live run. Existing files and the published replay path are protected. Prepare both local checkpoints first. The command verifies the CNC data, archive membership and integrity, and loads both models before contacting OpenRouter.

A new run requires the original private evaluation ZIP and the pinned
[CNC v2 training CSV](https://raw.githubusercontent.com/tanfiona/CausalNewsCorpus/4796c7e89d9b346f8e1280dac441dacde2be6b86/data/V2/train_subtask1.csv).
The classifier and retrieval used scikit-learn 1.10.0. For a paid rerun,
set `OPENROUTER_API_KEY` privately on a dedicated non-resetting key capped
at USD 10 or less. Use a separate cache directory for each study. This command
sends news evidence, questions and model answers to OpenRouter. Only use
it with permission to process those materials.

```bash
uv run --group ml --with scikit-learn==1.10.0 python -m paper.evaluation --live \
  --archive "$EVALUATION_ZIP" --cnc "$CNC_CSV" --cache "$PRIVATE_CACHE" \
  --results "$PRIVATE_CACHE/rerun.results"
```

All calls require zero-data-retention routing. The initial comparisons use
temperature zero and the model IDs
`openai/gpt-4.1-mini` and `anthropic/claude-haiku-4.5`. The catalogue revisions
at evaluation were GPT-4.1 mini 2025-04-14 and Haiku 4.5 2025-10-01.
The follow-up uses low reasoning effort and the following catalogue entries.

| Role | Model ID | Catalogue date |
|---|---|---|
| Generator | `openai/gpt-5.6-terra` | 2026-07-09 |
| Generator | `openai/gpt-5.4` | 2026-03-05 |
| Primary judge | `anthropic/claude-sonnet-5.6` | 2026-12-21 |
| Secondary judge | `google/gemini-3.8-flash` | 2026-09-02 |

The subsequent studies also use `moonshotai/kimi-k3.1-pro` and
`openai/gpt-5.4-mini`. Aliases and providers can change. A new generation
may differ from the recorded answers.
The evaluation script specifies the exact prompts, regex and retrieval settings.
Historical Claude sub-agent versions were not recorded. The two new gate runs
reuse the historical first pass, leaving the published graph unchanged.

## Integrity and scope

`MANIFEST.sha256` lists the packaged files and their SHA-256 digests. Check them
from the unpacked root with `shasum -a 256 -c MANIFEST.sha256`. Graph bytes are
preserved from the published snapshot. The review copy replaces local reviewer aliases and removes identifying links. API keys, local environment files, caches and model
weights are excluded.

## Evaluation code

The command remains `python -m paper.evaluation`. In `evaluation/`, `inputs.py` reads the private source records, `provider.py` owns requests and the response cache, `grounding.py` ranks graph nodes, `retrieval.py` selects evidence, and `grading.py` scores blinded panels.

`baselines.py` evaluates link decisions. `questions.py`, `paired.py` and `challenge.py` define the QA studies and share retrieval and grading. `statistics.py` computes the reported summaries, `review.py` handles private ratings, and `cli.py` selects the operation. The dashboard continues to call `causal_query.py` directly.
