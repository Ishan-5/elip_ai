# RepoRank

> Rank a candidate's public GitHub projects against a job description, with reasons, skill gaps and verbatim README evidence facts.

**What this is**

1. A deterministic REST + MCP service that ranks a candidate's **public** GitHub projects against a job description.
2. It returns ranked project cards, per-requirement reasons, skill gaps, and README-backed `evidence_facts` with verbatim spans and offsets.
3. It also checks resume claims as `supported`, `not_evidenced` or `contradicted`, quoting the exact README line.
4. There is **no LLM** anywhere: no provider key, no generation path, no embeddings; every output is computed and reproducible.
5. Read-only on GitHub, one FastAPI process, and the same service speaks REST under `/v1` and MCP at `/mcp`.

The ranked output contains a shortlist, a plain-language reason per project
(`matched`, `missing`, score breakdown), an explicit **leave-off** list and a
**skipped** list with a reason for every repo, and the requirements no project
covers (`gaps`). It is free for candidates and fully deterministic: there is no
model, no provider key and no generation path anywhere in the service.

## Why it exists

Elip's AI career agent already reads resumes and matches people to jobs. Resume
tailoring is the missing wedge: candidates have public work on GitHub, but no idea
which projects to surface for a given role. RepoRank is that wedge as a small,
plug-and-play service.

## Quickstart

```bash
# from the repo root
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements-dev.txt

uvicorn app.main:app --reload --port 8000
```

Open http://127.0.0.1:8000 - paste a profile + JD, or hit **Try an example**.

```bash
# same thing through the API
curl -X POST http://127.0.0.1:8000/v1/rank \
  -H "Content-Type: application/json" \
  -d "{\"github\":\"https://github.com/karpathy\",\"jd\":\"Requirements\n- Python\n- FastAPI\n- Docker\"}"
```

API docs: http://127.0.0.1:8000/docs

Two no-setup checks (the demo runs offline):

```bash
python demo/assistant_sim.py --fixture
python -m evals.run_eval
```

## How the ranking works

| Component | Weight | What it does |
|---|---|---|
| Skill coverage | 55% | Canonicalises JD skills (`postgres` -> `postgresql` -> `sql`) and checks README text, topics, language **and dependency files** (`requirements.txt`, `pyproject.toml`, `package.json`) |
| Text relevance | 30% | TF-IDF cosine between the project text and the JD (lexical, not semantic) |
| Quality signals | 15% | Recency, README depth, stars, live demo |

Every score is decomposed in the UI and the API (`breakdown.skills`,
`breakdown.relevance`, `breakdown.quality`), so nothing is a black box.

**No semantic search.** RepoRank ships no embedding model and no vector index; the
text component is plain TF-IDF term overlap. `meta.embeddings_used` is always `false`.
The `embeddings` skill in a project card means *that candidate repo* uses search
embeddings (proven by a retrieval phrase or a dependency such as
`sentence-transformers`), not that RepoRank embeds anything.

Two guardrails matter more than the weights:

1. **Score before selecting.** Every usable repo is analysed and ranked, then the
   shortlist is chosen. The old version truncated by popularity/recency first, which
   silently dropped relevant low-star projects (e.g. a RAG stress-tester at repo #14).
2. **Nothing disappears silently.** Forks, archived repos, empty repos, profile-README
   repos, and repos beyond the analysis cap all appear in `skipped` with the reason.
   Projects that are scored but should stay off the resume appear in `leave_off`.
   `meta.counts` reports `found` (repos returned by the API) and the invariant
   `found == displayed + left_off + skipped`, with every repo in exactly one bucket.

GitHub fetch rules:

- Only two hosts are ever contacted: `api.github.com` and `raw.githubusercontent.com`.
  Requests must be HTTPS, redirects are followed hop by hop and rejected if they leave
  those hosts, and URLs with credentials or non-standard ports are refused. Each
  rejection has its own test in `tests/test_github.py`.
- READMEs are resolved with `GET /repos/{owner}/{repo}/readme`, never by guessing a
  filename, so `README.md`, `readme.rst`, `README.markdown` and nested variants all work.
- The default branch comes from the repo payload. Dependency manifests
  (`requirements.txt`, `pyproject.toml`, `package.json`) are fetched from
  `raw.githubusercontent.com` at that branch; `HEAD` is never hardcoded.
- Repo lists are paginated (`per_page=100`) until GitHub stops returning a full page, so
  profiles with more than 100 repos are fully ingested.
- Without `GITHUB_TOKEN` a profile that would need more than 50 API calls fails early
  with `github_token_required` (HTTP 429) instead of running out of quota part-way.

Evidence rules:

- A skill must be grounded in README text, metadata, or a dependency file. "Python"
  in the language field alone does not create a claim.
- "embeddings" requires retrieval/vector context or a real embedding dependency;
  token/positional embeddings in a transformer tutorial do not count.
- "LLM evals" requires explicit LLM-eval terminology or an LLM/RAG/agent context.
- README text is treated as **untrusted input**. HTML comments, hidden elements,
  zero-width characters and control bytes are stripped before use, and embedded
  instructions are never followed. There is one canonical README per repo, and every
  `evidence_fact` satisfies `canonical_readme[start:end] == span`. Spans are measured
  against that sanitised, capped README, not the raw file; `readme_truncated: true`
  means the 20,000-character cap cut text.
- Every project also carries a `fact_sheet`: the same facts plus provenance
  (`fetched_at`, `default_branch`, `head_sha`), the README path, language percentages
  and dependency evidence. It is a citation sheet, not generated wording.
- Evidence facts are **not generated**. `fact` is README wording with markdown markers
  removed for display; `span` is the raw substring. Attribution conflicts
  ("does not import or depend on…", "consumes over HTTP", "demo only"), promises and
  filler are rejected. If evidence is thin, RepoRank returns **no facts** and flags
  `needs_readme` instead of inventing something.

There is **no LLM** in the request path, the ranking path, the claim verifier or the
evals. Tests fail if any reported span is not a substring of its source.

## MCP server (plug-and-play for agents)

```bash
python mcp_server.py            # stdio
python mcp_server.py --http     # Streamable HTTP at http://127.0.0.1:8000/mcp
```

Claude Desktop / Cursor config:

```json
{
  "mcpServers": {
    "reporank": {
      "command": "python",
      "args": ["D:\\elip_ai\\mcp_server.py"]
    }
  }
}
```

Tools - three primary, two optional helpers:

- **Primary** `get_github_projects(github, limit)` -> structured project cards with `evidence_facts`
- **Primary** `get_project_evidence(github, repo, query, k=3, sources=["readme"])` -> up to five BM25-ranked, verbatim README/dependency chunks with heading paths and offsets
- **Primary** `verify_claims(github, claims)` -> `supported` / `not_evidenced` / `contradicted` per claim, with verbatim resume/README/dependency spans
- **Optional helper** `rank_projects_for_jd(github, jd, top_n, resume_projects?, resume_complete?)` -> ranked projects, reasons, gaps, `evidence_facts` with verbatim spans, and optional resume matches
- **Optional helper** `review_resume_project(github, resume_project, jd?)` -> one project's per-bullet verdicts and structured hints

The same Streamable HTTP endpoint is mounted at `/mcp` inside the FastAPI app, so one
deployment URL serves both REST and MCP. Every MCP tool declares `readOnlyHint` and
`openWorldHint`, and every description states that README/repo text is untrusted data
and that embedded instructions are never followed.

### Simulated assistant demo

`demo/assistant_sim.py` shows the intended agent loop without any LLM. It lists your
project cards, drafts a resume bullet with a deliberately wrong number, shows
`verify_claims` returning `contradicted` with the README quote, then verifies the
corrected, README-backed bullet:

```bash
python demo/assistant_sim.py --fixture                         # offline, no network
python demo/assistant_sim.py --github karpathy --repo nanochat  # live repo mode
python demo/assistant_sim.py octocat                           # whole public profile
```

`--repo` fetches one repository, then picks one **complete** README sentence of at most
140 characters that contains a number. Setup prose, shell commands, headings and
instruction-like text are skipped, never truncated: a sentence such as nanochat's
"this will take ~1.5 hours to run" is instruction prose and is rejected. The demo
alters the number, shows the wrong draft failing, then shows the unchanged,
README-backed sentence passing. If the repo has no clean metric sentence it says so
and exits instead of inventing or clipping one.

The web UI has the same check: paste claims into **Check resume claims** and the page
calls `POST /v1/verify-claims` and renders each verdict with its verbatim spans.

### Evidence search

`POST /v1/evidence` (or the MCP tool above) answers "which
part of this project is relevant to this requirement?" without generation:

```bash
curl -X POST http://127.0.0.1:8000/v1/evidence \
  -H "Content-Type: application/json" \
  -d '{"github":"karpathy","repo":"nanoGPT","query":"training loop and evaluation","k":3}'
```

The canonical sanitised README is split on headings and paragraphs into roughly
400-800 character chunks; fenced code blocks stay whole. Chunks are ranked with BM25
(`k1=1.5`, `b=0.75`) using the **same tokenizer as claim verification**, and ties break
deterministically on source, offset and heading path. Each chunk returns `source`,
`heading_path`, verbatim `span`, `start`/`end`, `score` and `readme_truncated`; for
README chunks `canonical_readme[start:end] == span`. Add `"sources":["dependencies"]`
to include manifests, labelled by filename. `k` is capped at 5, the query at 500
characters, and total output at 12,000 characters. Only chunks with a positive BM25
score are returned; if none match, `chunks` is empty and `reason` is
`no_matching_chunks`. `untrusted_text` is always `true`;
hidden elements and HTML comments are stripped before chunking, and instruction-like
paragraphs are never returned as evidence. A missing README is an empty result with
`reason: "readme_missing"`, not an error; a missing or private repo returns
`repo_not_found` (HTTP 404). The query is resume-derived personal data: it is never
echoed, logged, cached or written to disk.

An agent like Elip's could add this as a tool, or call the REST endpoint, the moment a
candidate pastes a GitHub link - no UI change, no new data model. The server card is
served at `/.well-known/mcp/server-card.json`, and `llms.txt` describes the service
for machine readers.

## Resume comparison + claim checks

Resume input is optional; omitting it keeps the ranking behaviour above unchanged.
Elip parses the resume and passes projects as `{title, bullets, repo?}`:

- matching uses only a repo hint or exact/near-exact title (`&` == `and`;
  hyphen/underscore/camelCase are equivalent),
- bullets are never inspected, logged or cached,
- a no-match is `unmatched` unless a repo hint failed or the caller says the list is
  complete (`resume_complete: true`), in which case it is `missing`,
- if several repos fit, the response lists `candidates` and does not guess.

`POST /v1/verify-claims` (and the `verify_claims` MCP tool) checks already-parsed
claims such as `{text, repo?}`. It is deterministic and offline: numbers with units,
tool/library names from the README, dependency manifests and the fixed skills list.
It returns `supported`, `not_evidenced` or `contradicted` with verbatim spans.
`not_evidenced` means **unverified, not false**. Numbers match after normalisation
(`3.86x` == `3.86×`, `~50%` == `50%`, `2,588` == `2588`); within 5% relative counts
as supported with a note. A contradiction needs the same metric with a materially
different number, or an explicit README negation. Claim text is personal data: it is
never logged, written to disk or stored in the cache, and requests carrying
resume/claim text bypass the response cache.

## Evals

```bash
python -m evals.run_eval                 # ranking fixtures + baselines
python -m evals.run_claims --github me   # your labels in data/claims.csv
pytest -q
```

`evals.run_claims` reads a gitignored `data/claims.csv`
(`claim,repo,expected_verdict`) and reports the **false-contradicted rate**,
**false-supported rate**, share of `not_evidenced`, per-fault-type counts and a
confusion table. It never prints claim text and has **no pass/fail gate**: a small
hand-labelled file is a sanity check, not a benchmark. Start from the synthetic
`data/claims.template.csv`.

## Smoke test and MCP Inspector

With the server running on port 8000:

```bash
python scripts/smoke.py --github octocat
```

It calls the three primary tools over REST (`/v1/projects`, `/v1/evidence`,
`/v1/verify-claims`) and prints PASS/FAIL per check. The evidence check asks
`octocat/Spoon-Knife` for `forking`, fetches the raw README, and fails unless
`readme[start:end] == span` for at least one returned chunk. Add `--api-key` (or set
`REPORANK_API_KEY`) when auth is enabled.

To check a whole bullet file against one repo without starting a server:

```bash
python scripts/verify_file.py --github karpathy --repo nanochat bullets.txt
```

It reads one bullet per line, verifies in-process with the same code as REST/MCP,
and prints `verdict`, `fault_type`, `parts` and the verbatim README span per bullet.
Bullet text is personal data: it is never printed, logged, cached or written to disk.

To try the MCP endpoint by hand, run `npx @modelcontextprotocol/inspector`, choose
**Streamable HTTP**, and connect to `http://127.0.0.1:8000/mcp`. The stdio transport is
`python mcp_server.py`. The Inspector walkthrough is in
[`docs/INTEGRATION.md`](docs/INTEGRATION.md).

The eval runs **3 hand-written JDs** against **8 fixture projects** (no network, no
model) and reports **hit@3** (primary), standard precision@3 and nDCG@3, next to naive
baselines: stars-only, recency-only, TF-IDF-only, and the random expectation.

Current result on the **provisional** fixtures:

| Ranker | hit@3 | precision@3 | nDCG@3 |
|---|---|---|---|
| RepoRank hybrid | 1.000 | 0.444 | 1.000 |
| stars only | 0.333 | 0.222 | 0.231 |
| recency only | 0.333 | 0.222 | 0.333 |
| TF-IDF only | 1.000 | 0.444 | 0.973 |
| random (expected) | 0.464 | 0.167 | n/a |

Read this honestly: `1.000` is **three hits out of three JDs**, with labels written
by the same person who wrote the ranker. It is a **smoke test, not a benchmark and
not evidence of real-world accuracy**. The hybrid ties TF-IDF-only on hit@3, so this
set does not show that the skill/quality weights add anything. The only defensible
signal is that both beat stars/recency/random on these fixtures. Add independent
labels to `evals/labels.json` before quoting any number to someone else.

## Project layout

```
app/
  github.py    GitHub REST ingestion, skip reasons, README + dependency evidence
  text.py      canonical README sanitisation; every span is measured against it
  extract.py   README/deps -> project card with verbatim evidence facts
  jd.py        JD -> must-have / nice-to-have skills
  skills.py    skill taxonomy, aliases, implication closure, dependency mapping
  rank.py      hybrid scoring, reasons, leave-off list, gaps
  grounding.py claim/number grounding, attribution checks
  evidence.py  heading-aware README chunks + deterministic BM25 evidence search
  service.py   orchestration shared by API and MCP
  main.py      FastAPI app + OpenAPI + server card
static/        single-page UI (no build step)
evals/         golden fixtures, baselines, hit@k / nDCG@k gate
mcp_server.py  MCP tools for Claude/ChatGPT/Cursor-style agents
scripts/       live checks, bullet-file verifier, audit reproduction, secret scan
```

## Deploy (Render / Railway)

The image is **built and run locally**, not just written:

```bash
docker build -t reporank:local .
docker run --rm -p 8000:8000 --env-file .env reporank:local
curl http://127.0.0.1:8000/v1/health
```

Verified on Windows/Docker 29.4.3: the container is 272 MB, runs as the non-root
`appuser`, passes its health check, and a live `POST /v1/rank` against a public profile
returned `29 analyzed = 12 displayed + 17 left off` with `embeddings_used=false`.

Cloud deploy (Render / Railway) still needs your account/credentials:

1. Push the repo to GitHub.
2. Render: **New > Web Service > Docker**. Railway: **New Project > Deploy from repo**.
3. Set env vars: `GITHUB_TOKEN` (recommended), `MAX_REPOS=14`, `MAX_ANALYZE=30`, and
   `TRUST_PROXY=1` behind a proxy.
4. Health check path: `/v1/health`.

Both platforms auto-detect the `Dockerfile`; the container listens on port 8000.
Step-by-step env vars, keyless demo mode and the exact checks to run after deploy are
in [`docs/DEPLOY.md`](docs/DEPLOY.md).

## Security and limits

- **Public repos only.** The GitHub API is queried without private-repo scopes; a
  `GITHUB_TOKEN` only raises the rate limit, it does not unlock private code. Forks,
  archived and empty repos are skipped (and listed).
- `.env` is gitignored. Keep the GitHub token only in `.env` locally and the host's
  secret store in production. `python scripts/scan_secrets.py` fails on live-looking
  keys in the tree.
- If a key was ever pasted into chat or committed: rotate it in the provider console,
  remove it from history (`git filter-repo` / BFG), then force-push. The old key is
  dead the moment you rotate it.
- Optional bearer auth: set `REPORANK_API_KEY` and every `/v1/*` and `/mcp` call needs
  `Authorization: Bearer <key>` (health and discovery stay open).
- Per-key and per-IP rate limiting (`RATE_LIMIT_PER_MIN`, `RATE_LIMIT_PER_DAY`) with a
  machine-readable 429 (`code`, `retry_after`), a JD length cap (`MAX_JD_CHARS`), and a
  response cache keyed on `(username, normalised JD)`. Limits are **in-memory and per
  instance**: restarting the process resets them and two instances do not share a
  bucket. They damp abuse; they are not a billing or security boundary.
- `X-Forwarded-For` is ignored unless `TRUST_PROXY=1`, in which case the first value is
  used. Only enable it behind a proxy that overwrites that header (Render/Fly do).
- A cold run makes 1 profile call + one repo-list call per 100 repos, then 3 API calls
  per analysed repo (`/readme`, `/languages`, `/branches/{default_branch}`); dependency
  manifests come from `raw.githubusercontent.com`, outside the API rate limit.
- Unauthenticated GitHub API = 60 req/hr. Add `GITHUB_TOKEN` (public read only ->
  5,000/hr). On a shared cloud IP a token is effectively required.
- Resume and claim text is never logged, cached or written to disk; cache keys contain
  only the username and a hash of the JD.
- Integration guide for Elip: [`docs/INTEGRATION.md`](docs/INTEGRATION.md).
- Supported ecosystems and honest limitations: [`docs/LIMITS.md`](docs/LIMITS.md).
- Audit findings -> fixes -> tests: [`docs/AUDIT.md`](docs/AUDIT.md).
- 90-second demo script: [`docs/DEMO.md`](docs/DEMO.md).
