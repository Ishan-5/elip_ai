# Testing

RepoRank has no model in the request path, so every check is deterministic and
runs offline unless it is explicitly a live check.

## Commands

```bash
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m evals.run_eval
.\.venv\Scripts\python.exe scripts\scan_secrets.py --history
```

On macOS or Linux, replace `.\.venv\Scripts\python.exe` with
`.venv/bin/python`.

Live checks need a running server:

```bash
.\.venv\Scripts\python.exe scripts\smoke.py --base-url https://reporank-i2pb.onrender.com
```

## What the suite covers

| Area | Test file | Checks |
|---|---|---|
| API surface | `tests/test_api.py` | Routes, discovery, server card, six tools, `/v1/readme`, error mapping, rate-limit headers |
| MCP transport | `tests/test_mcp.py` | Official SDK client over Streamable HTTP, tool annotations, primary/helper split, real tool calls |
| GitHub fetching | `tests/test_github.py` | Host allowlist, HTTPS-only, redirect rejection, pagination, skip reasons, token budget |
| Sanitisation | `tests/test_core.py` | HTML comments, hidden elements, zero-width characters and control bytes removed without moving offsets |
| Evidence facts | `tests/test_evidence_facts.py` | Verbatim spans, attribution rejection, `needs_readme`, `fact_sheet` provenance |
| Evidence search | `tests/test_evidence.py` | Heading-aware chunking, BM25 ranking, span invariant, full README, missing README, length cap |
| Claims | `tests/test_claims.py` | Supported / not_evidenced / contradicted, number normalisation, atomic parts |
| Resume matching | `tests/test_resume.py` | Repo hints, near-exact titles, ambiguous candidates, `resume_complete` |
| Review hints | `tests/test_review.py` | Per-bullet verdicts and structured rewrite hints |
| Ranking | `tests/test_regressions.py` | Score ordering, leave-off list, gaps, count reconciliation |
| Data handling | `tests/test_personal_data.py` | Resume, claim and JD text never logged, cached or written to disk |
| Ecosystems | `tests/test_ecosystems.py` | Each supported manifest maps libraries to skills |
| Demo | `tests/test_demo.py` | Offline demo mode needs no network and prints both verdicts |
| Scripts | `tests/test_verify_file.py`, `tests/test_run_claims.py` | Bullet-file claim checks and local claim reports |

The suite also runs the eval fixtures as a regression gate.

## Span invariant

The central invariant is:

```
canonical_readme[start:end] == span
```

for every README evidence fact and chunk. Tests fail if a reported span is not a
substring of its source, so a fabricated or drifted offset cannot ship.

## Eval gate

`python -m evals.run_eval` compares the hybrid ranker against naive baselines
(stars-only, recency-only, TF-IDF-only and random expectation) using hit@3,
precision@3 and nDCG@3 over hand-written fixtures.

The fixtures are small and the labels were written alongside the ranker. Treat the
result as a **regression gate**, not a public benchmark. Real labels belong in
`evals/labels.json`; the eval reads them without code changes.

## Secret scan

`scripts/scan_secrets.py --history` fails on live-looking keys in the working tree
or in Git history. `GITHUB_TOKEN` and `REPORANK_API_KEY` must never appear in a
committed file, the UI, a query string or a client-side config.
