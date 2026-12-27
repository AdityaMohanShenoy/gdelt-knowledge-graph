# Decoding the Domino Effect

Explore reported causes of protests in India during 2024. The pipeline follows
GDELT records to news articles, extracts events and conditions, and builds a
directed graph. Each link carries a quotation and a source URL.

[Project walkthrough](WHAT_IS_DONE.md) · [Dashboard](https://gdelt-knowledge-graph.vercel.app/demo) · [Manuscript](paper/main.pdf) · [Operating guide](docs/techstack.md)

## Start here

| Goal | Starting point |
| --- | --- |
| Understand the evidence | [Research questions](docs/PROJECT_CONTEXT.md) and [worked examples](WHAT_IS_DONE.md) |
| Explore the published data | [Run the dashboard](#run-the-dashboard) |
| Reproduce the paper | [Offline replay](#reproduce-the-journal-comparisons) and [review instructions](paper/anonymous/README.md) |
| Rebuild from raw data | [Pipeline commands](docs/techstack.md#pipeline-layout) and [measurement reports](docs/measurements/) |
| Contribute | [Checks](#development-and-checks), [repository instructions](AGENTS.md) and [GitHub workflow](.agents/gh/SKILL.md) |

## Published graph

The [2,000-article study](docs/measurements/scale_2000.md) retained 915 articles.
The published graph contains 1,188 nodes and 1,416 links. It records a cause
for 358 of 373 protest events. The earlier pilot had 176 human-verified links.

Of the published links, 233 had careful human review. A further 284 carry
only a cursory approval. The default query honours those flags and shows
1,415 links. Two graders independently judged the same 100-link audit
sample and accepted 89 of 99 and 81 of 94 decided links respectively.

Read [how queries work](docs/measurements/query.md) before interpreting
coverage. Each answer traces what a source reported. The graph cannot
establish how many real-world causes the articles missed.

## Run the dashboard

Use Python 3.11–3.14 and [uv](https://docs.astral.sh/uv/). Both runtime
datasets are included in the checkout.

```bash
uv sync --locked
uv run --no-sync python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open [the demo](http://127.0.0.1:8000/demo) or [the API documentation](http://127.0.0.1:8000/docs).
Try “Why were farmers protesting at the Punjab-Haryana border in February 2024?”
The dashboard uses the original graph matcher and needs no database server,
model downloads or API key.

## Reproduce the journal comparisons

From the checkout root, use Python’s standard library to recompute the summaries.

```bash
python -m paper.evaluation
```

The replay reads [saved decisions](paper/results.json) and the published graph.
The [journal study](paper/main.tex) reports conditional F1 of 91.4% for the
original blind gate on 207 human-reviewed first-pass acceptances. End-to-end
extraction recall remains unknown.

On 100 development prompts, the two automated judges credited 34 and 29
original graph answers and 64 and 51 revised answers in the same panel.
Article retrieval still led. The 12 additional graph-derived questions favour
graph lookup. Human review covered the selected links, while QA scores and
the new 300-candidate comparison use automated judgments.

For the experimental query, follow the [checkpoint instructions](paper/anonymous/README.md#event-grounding-experiment)
before running the command below.

```bash
HF_HUB_OFFLINE=1 uv run --no-sync python -m paper.evaluation --ground "Why did farmers block railway tracks in Punjab on 10 March 2024?"
```

The [anonymous archive](paper/anonymous-review.zip) contains the public evidence,
code and blank review template. Keep populated pages, private inputs, API keys
and response caches outside the release. See the [private review workflow](paper/anonymous/README.md#private-review-and-attestation)
and [live rerun requirements](paper/anonymous/README.md#live-reruns-with-private-inputs).

To rebuild the review ZIP from the checkout, run `python -m paper.package_review`.
The builder reads [an explicit file list](paper/anonymous/files.txt), substitutes
the anonymous README and reviewer aliases, checks published data hashes and
the blank template, and writes a SHA-256 manifest. Review each new path for
private or identifying content before adding it. Update the pinned hashes only
when publishing new evidence. Verify the extracted files with
`shasum -a 256 -c MANIFEST.sha256` from the unpacked directory.

## Repository map

| Location | Responsibility |
| --- | --- |
| [app.py](app.py), [dashboard/](dashboard/) and [frontend/](frontend/) | FastAPI routes, event exploration and static interfaces |
| [causal_query.py](causal_query.py) and [scoring/](scoring/) | Graph explanations and separate metadata scores |
| [pipeline/](pipeline/) | Numbered commands and stage-specific libraries |
| [store/](store/) and [annotator/](annotator/) | PostgreSQL evidence and human annotation |
| [evaluation/](evaluation/) | Baselines, retrieval, model calls, grading, review and statistics |
| [paper/](paper/) | Manuscript, bibliography, published results and replay command |
| [out/](out/) | Published graph, dashboard Parquet and selected measurements |
| [docs/](docs/) | [Operating procedures](docs/techstack.md), rubrics, experiments and [historical build plan](docs/BUILD_PLAN.md) |
| [archive/](archive/) | Retired exploration code and data |

## Development and checks

For full integration coverage, use Python 3.13, Docker Compose, Node.js and Bun.
The [operating guide](docs/techstack.md#retrieve-focal-event-evidence-locally)
describes how to prepare the focal-event checkpoints once.

```bash
uv sync --locked --group pipeline --group ml
bun install --frozen-lockfile
bun x playwright install chromium
docker compose up -d postgres
export EVIDENCE_DATABASE_URL=postgresql://gdelt:gdelt_local@localhost:5432/gdelt
uv run --no-sync python -m pytest -q
uv run --no-sync python test_app.py
uv run --no-sync ruff check pipeline tests evaluation dashboard paper
uv run --no-sync mypy --python-version 3.13 pipeline/focal_events.py pipeline/focal_event_evaluation.py pipeline/10_extract_focal_events.py tests/test_focal_events.py
uv run --no-sync mypy --follow-imports=skip evaluation paper/evaluation.py tests/test_paper_evaluation.py
bun run lint
bun run typecheck
bun run test
bun run test:e2e
```

Check the pytest summary for skipped integrations. The article-review browser
tests run under pytest. The private evaluation page has its own Playwright test.

## Build the manuscript

The [LaTeX source](paper/main.tex) and [bibliography](paper/refs.bib) target the
Journal of Intelligent Information Systems. Build a separate copy with Tectonic.

```bash
mkdir -p /tmp/jiis-build
tectonic -X compile paper/main.tex --outdir /tmp/jiis-build --keep-logs --keep-intermediates
```

TeXcount gives 8,563 manuscript units and 1,835 bibliography words. Adding
500 per table and figure gives 14,898 under the KAIS convention. This estimate
does not establish a JIIS submission limit.
