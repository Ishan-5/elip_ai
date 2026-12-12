# Plugging RepoRank into Elip

Elip's product already does the hard part: an agent that reads a resume, remembers a
candidate's preferences and explains every match. RepoRank fills one specific gap -
a candidate has public work on GitHub, but the agent has no structured view of it and
no idea which projects matter for *this* role.

There are three integration levels. Pick whichever fits the next sprint.

## 1. REST call (simplest, works today)

Elip's backend calls RepoRank when a candidate adds a GitHub link or when a resume is
being tailored for a specific job.

```http
POST /v1/rank
Content-Type: application/json

{
  "github": "https://github.com/candidate",
  "jd": "<full job description text Elip already has>"
}
```

Response (trimmed):

```json
{
  "profile": {"username": "candidate", "public_repos": 24},
  "requirements": {
    "role": "software engineer intern",
    "must_have": ["python", "rag", "llm evals", "agents"],
    "nice_to_have": ["docker", "recommender systems"]
  },
  "projects": [
    {
      "rank": 1,
      "name": "rag-notes",
      "url": "https://github.com/candidate/rag-notes",
      "score": 82.4,
      "breakdown": {"skills": 0.83, "relevance": 0.71, "quality": 0.9, "total": 0.824},
      "matched": ["python", "rag", "llm evals"],
      "missing": ["agents"],
      "reason": "Directly hits 3/4 must-haves (python, rag, llm evals); live demo.",
      "evidence": ["README: hybrid BM25 + pgvector retrieval", "requirements.txt: pgvector"],
      "evidence_facts": [
        {
          "fact": "Hybrid BM25 + pgvector retrieval with per-answer citations.",
          "span": "**Hybrid BM25 + pgvector retrieval** with per-answer citations.",
          "source": "readme",
          "start": 214,
          "end": 276
        }
      ],
      "readme_path": "README.md",
      "readme_truncated": false,
      "provenance": {
        "fetched_at": "2026-12-12T10:00:00Z",
        "default_branch": "main",
        "head_sha": "9f2c1ab"
      },
      "languages": {"Python": 91.2, "HTML": 8.8},
      "fact_sheet": {
        "repo": "rag-notes",
        "readme_path": "README.md",
        "readme_chars": 8124,
        "readme_truncated": false,
        "languages": {"Python": 91.2, "HTML": 8.8},
        "facts": ["<the same verbatim evidence_facts>"],
        "dependencies": ["pgvector", "fastapi"],
        "provenance": {
          "fetched_at": "2026-12-12T10:00:00Z",
          "default_branch": "main",
          "head_sha": "9f2c1ab"
        }
      },
      "needs_readme": false
    }
  ],
  "gaps": ["No project shows 'agents' - add one, or leave it off the resume."],
  "leave_off": [
    {"name": "tutorial-follow", "url": "https://github.com/candidate/tutorial-follow",
     "score": 12.0, "reason": "Below the relevance cutoff: it matches at most one must-have."}
  ],
  "skipped": [
    {"name": "old-app", "url": "https://github.com/candidate/old-app",
     "reason": "archived by the owner"}
  ],
  "meta": {
    "embeddings_used": false,
    "repos_found": 24,
    "repos_analyzed": 20,
    "projects_displayed": 12,
    "counts": {"found": 24, "displayed": 12, "left_off": 8, "skipped": 4, "balanced": true},
    "cache_hit": false,
    "elapsed_ms": 7400
  }
}
```

Where Elip can use each field:

| Field | Use in the product |
|---|---|
| `projects[].rank` + `evidence_facts` | Order the "projects" section when tailoring a resume; show each fact with its verbatim source span so nothing is taken on trust |
| `projects[].fact_sheet` | One citation object per project: same facts plus `provenance` (`fetched_at`, `default_branch`, `head_sha`), README path, languages and dependencies |
| `projects[].readme_truncated` | `true` means the 20,000-character cap cut the README; spans are still exact against the sanitised, capped text |
| `projects[].reason` | The "why this fit" line the product already promises on every match |
| `projects[].matched` / `missing` | Concrete evidence and coaching per project |
| `projects[].evidence` | Show *why* a skill was credited (README line or dependency) |
| `projects[].needs_readme` | Prompt the candidate to document the project instead of inventing claims |
| `leave_off[]` | The honest "don't put this on the resume for this role, and here's why" list |
| `skipped[]` | Auditability: forks, archived/empty repos and cap overflows are never silently dropped |
| `meta.counts` | Reconciliation: `found == displayed + left_off + skipped`, where `found` is the repo count GitHub returned |
| `requirements.must_have` | Sanity-check Elip's own JD parse before ranking resumes |

Latency: ~2-8s cold (network + README ingestion), <1s warm from the response cache.
The endpoint is read-only and safe to retry (per-IP rate limited).

Ingestion only contacts `api.github.com` and `raw.githubusercontent.com` over HTTPS;
redirects to any other host are rejected. READMEs come from
`GET /repos/{owner}/{repo}/readme` (so any accepted filename works) and dependency
manifests come from raw at the repo's actual `default_branch`. A profile that would
exceed the unauthenticated API budget returns HTTP 429 with `code:
"github_token_required"`; set `GITHUB_TOKEN` server-side to ingest large profiles.

## 2. MCP tool (the "drop-in agent" story)

Elip already exposes `https://mcp.tryelip.ai/mcp` to Claude/ChatGPT/Cursor. The same
pattern works in the other direction: register RepoRank as an MCP server and the
agent can call it mid-conversation.

Two transports, same five tools:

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

For a deployed instance, use Streamable HTTP at the same URL as the REST API:

```json
{
  "mcpServers": {
    "reporank": {
      "type": "streamable-http",
      "url": "https://your-reporank.example.com/mcp",
      "headers": {"Authorization": "Bearer <REPORANK_API_KEY>"}
    }
  }
}
```

Tools exposed - three primary, two optional helpers:

- **Primary** `get_github_projects(github, limit)` - structured project cards with evidence facts
- **Primary** `get_project_evidence(github, repo, query, k=3, sources=["readme"])` - BM25-ranked verbatim README/dependency chunks for one project
- **Primary** `verify_claims(github, claims)` - deterministic supported / not_evidenced / contradicted per claim
- **Optional helper** `rank_projects_for_jd(github, jd, top_n)` - full ranked shortlist + reasons + verbatim evidence facts + gaps
- **Optional helper** `review_resume_project(github, resume_project, jd?)` - one project's per-bullet verdicts and structured hints

Every tool is annotated `readOnlyHint: true` and `openWorldHint: true`, and every
description says README/repo text is untrusted data whose embedded instructions are
never followed.

### Test `/mcp` with MCP Inspector

With the server running (`uvicorn app.main:app --port 8000`):

```bash
npx @modelcontextprotocol/inspector
```

In the Inspector UI choose **Streamable HTTP**, set the URL to
`http://127.0.0.1:8000/mcp`, and add `Authorization: Bearer <key>` under headers if
`REPORANK_API_KEY` is set. Click **Connect**, open **Tools**, then call
`get_project_evidence` with `{"github":"octocat","repo":"Spoon-Knife","query":"fork"}`.
The result is JSON with `untrusted_text: true` and verbatim chunks. For stdio, choose
**STDIO** with command `python` and argument `mcp_server.py`.

The Streamable HTTP transport runs **stateless**: no session state is kept between
requests, so a restart or a second instance can serve the next call. It is served from
the same FastAPI app as REST, behind the same optional bearer key and rate limits.
The test suite drives it through the official SDK client with a non-localhost
`Host: reporank.example.com`; that passes because DNS-rebinding protection is disabled
unless the operator sets `MCP_ALLOWED_HOSTS`. On Render, leave `MCP_ALLOWED_HOSTS`
unset and set `TRUST_PROXY=1`.

Example agent turn:

> Candidate: "I'm applying to this AI intern role - here's my GitHub: github.com/me"
>
> Agent: calls `get_github_projects("github.com/me")`, then `verify_claims(...)` for the
> draft bullets. For a full shortlist it may call the optional helper
> `rank_projects_for_jd("github.com/me", <jd text>)`
> -> "Your three strongest projects for this role are A, B, C. A covers retrieval and
> evals; C is your only project showing Docker. I'd leave D off - it doesn't show any
> of the must-haves. I can rewrite the resume section in that order - want me to?"

No new UI, no new data model, no OAuth: the tool returns plain JSON the agent can
speak. The server card lives at `/.well-known/mcp/server-card.json`, and `llms.txt`
describes the service for machine readers - the same conventions Elip uses.

When the agent has a specific requirement in hand ("show me where this project does
evaluation"), it can call `get_project_evidence` (REST: `POST /v1/evidence`) instead
of asking for a full profile ranking. The service splits the canonical README into
heading-aware chunks and ranks them with deterministic BM25. Every chunk is a verbatim
slice with `source`, `heading_path`, `start`, `end` and `score`, and README offsets
satisfy `canonical_readme[start:end] == span`. This is the "quote, don't paraphrase"
path: the agent can drop a chunk into a resume bullet or an interview note without
inventing wording. The query is resume-derived personal data, so it is never echoed,
logged, cached or written to disk. If the repo has no README, the response is empty
with `reason: "readme_missing"` rather than an error.

## 3. Library (if they want it in-process)

The ranking core has no web dependency:

```python
from app.extract import build_cards
from app.jd import heuristic_requirements
from app.rank import rank_projects, global_gaps, leave_off_projects

cards = build_cards(repos)                 # repos already fetched by Elip
req = heuristic_requirements(jd_text)
ranked = rank_projects(cards, req)         # deterministic, explainable
```

Determinism means Elip's evals can assert on exact output with no model calls.

## A 5-minute integration test

No account, no key, no code change:

```bash
# 1. start it (or point at a deployed host)
uvicorn app.main:app --port 8000

# 2. REST: does a real public profile come back with balanced counts?
curl "http://127.0.0.1:8000/v1/projects?github=octocat&limit=3"

# 3. REST: is a quoted README line supported, and an invented one contradicted?
curl -X POST http://127.0.0.1:8000/v1/verify-claims \
  -H "Content-Type: application/json" \
  -d '{"github":"octocat","claims":[{"text":"forking","repo":"Spoon-Knife"}]}'

# 4. all three primary tools over REST, with span verification
python scripts/smoke.py --github octocat

# 5. the same service over MCP
python mcp_server.py            # stdio
python mcp_server.py --http     # or connect to /mcp with the Inspector
```

Pass criteria: step 2 returns `meta.counts.balanced == true`; step 3 returns a
verdict with a verbatim span; step 4 prints four PASS lines; step 5 lists the five
tools. If a check fails, add `--api-key` when `REPORANK_API_KEY` is set, and check
`/v1/health` first.

## Why this is a good fit (mapped to the JD)

- **Agents with tools + memory** -> MCP server that returns verbatim evidence the agent can cite, rather than prose it has to trust.
- **Retrieval, ranking, personalisation** -> hybrid skill-coverage + TF-IDF ranker, per-project explanations.
- **Search over a changing corpus** -> GitHub ingestion with TTL + response cache and a canonicalised skill taxonomy. The ranker is lexical TF-IDF, *not* semantic search; do not claim embeddings it does not have.
- **Evaluate quality** -> `evals/` with hit@3 plus naive baselines, and span-invariant tests that reject any fact not found verbatim in its source.
- **Ship backend features to production** -> FastAPI + OpenAPI + Docker + health checks + CI + rate limiting.

## Honesty notes (say these out loud in an interview)

- The eval fixtures are **provisional and tiny**: 3 JDs, 8 projects. A hit@3 of 1.000
  is 3/3. On this set the hybrid ties TF-IDF-only; both beat stars/recency/random. It
  is a smoke/regression gate, not proof of real-world accuracy. `evals/labels.json` is
  the path to independent labels.
- Evidence facts are **verbatim README spans**, not generated prose. RepoRank rejects
  unsupported claims and returns no facts when evidence is thin.
- The repo **reports** what it skipped and why. Silent truncation was the original bug.
- **Public data only** (a token only raises the rate limit) and **no embedding model**:
  text relevance is TF-IDF, so this is not semantic search. If Elip needs semantic
  retrieval, add an embedding index deliberately rather than relabelling this ranker.

## A 90-second interview demo

1. Open the UI, paste **your** GitHub and the **actual Elip JD**, click Rank.
2. Point at the score breakdown: "55% skill coverage, 30% relevance, 15% quality -
   and every project lists the evidence behind each matched skill."
3. Show the leave-off and skipped panels: "it tells you what to leave off, and every
   repo it didn't consider has a reason."
4. Show a project with no evidence facts: "when evidence is thin it says 'add a README'
   instead of inventing a claim."
5. Open a fact's span, then hit Export .md.
6. Close with: "the same thing is available as an MCP tool or a REST endpoint, so your
   agent could add it as a tool and call it the moment a candidate pastes a GitHub link."

Full shot list: [`DEMO.md`](DEMO.md).
