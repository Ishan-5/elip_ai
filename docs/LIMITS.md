# Known limits

RepoRank is deliberately small and deterministic. These are the things it does
**not** do, so nothing is a surprise in production.

## Ecosystems

- **Supported dependency manifests:** `requirements.txt`, `pyproject.toml`,
  `package.json` (Node/React/TypeScript), `pom.xml` (Maven/Java), `build.gradle`
  (Gradle/Java), `go.mod` (Go) and `Cargo.toml` (Rust).
- Libraries map to skills through a fixed vocabulary in `app/skills.py`. An
  ecosystem or library outside that map still contributes README text and its
  detected language, but not fine-grained dependency evidence.
- Other manifest formats (for example `mix.exs`, `*.csproj`, `Gemfile`) are read
  with a generic line parser: libraries are detected but not mapped to skills.
- Detection is lexical, not semantic. "Go" in "go to the docs" is not a language;
  it must appear as a technology token, a repository language, or a manifest
  entry.

## README text

- **English only.** Headings, skill aliases and metric units are English. A
  non-English README can still be ranked by language, topics and dependencies,
  but its prose produces few or no evidence facts.
- **One canonical README per repository**, taken from the GitHub `/readme`
  endpoint, sanitised (HTML comments, hidden elements, zero-width characters and
  control bytes removed) and capped at 20,000 characters.
- **Spans are offsets into the sanitised README**, not the raw file. Comparing a
  span against GitHub's rendered page or the raw bytes can differ by removed
  characters or a trailing newline. `source[start:end] == span` is guaranteed
  against the canonical string and tested.
- **Full README output has the same cap.** `get_repo_readme` and `/v1/readme`
  return the same canonical string, with `readme_truncated: true` and
  `readme_original_chars` when the cap applied.
- README text is untrusted. Instructions inside it are never followed, rendered
  as HTML, or treated as a request. Markdown is stripped for display only, and
  stripping never moves offsets.
- A repository with a thin, boilerplate or image-only README gets few facts. That
  is a correct result, not a parser failure; the response flags it.
- Facts are sentence spans, not summaries. Link-heavy or badly wrapped prose can
  yield a clipped fragment (for example a URL tail). It is still a verbatim span,
  but treat ugly fragments as low signal.

## Repositories and fetching

- **Public repositories only.** No private scopes, no code search, no cloning,
  no commits or diffs. Evidence comes from the README and a handful of manifests.
- Fetching is allowlisted to `api.github.com` and `raw.githubusercontent.com`
  over HTTPS only. Redirects to any other host are refused.
- Forks, archived and empty repositories are skipped and listed with a reason.
  Repositories over `MAX_ANALYZE` are skipped with `code="over_max_analyze"`.
- Unauthenticated GitHub allows 60 requests/hour; a token is effectively required
  on a shared cloud IP. The service refuses a large profile rather than silently
  returning a partial ranking (stable error code, HTTP 429).
- Ranking sees repository metadata, the README and manifests. It cannot see
  whether the code works, how it was reviewed, or what the author personally
  wrote versus forked.

## Search and ranking

- **No semantic search, no embeddings, no LLM.** Retrieval is BM25 over
  heading-aware chunks; ranking is 55% must-have skill coverage, 30% lexical
  TF-IDF and 15% repository quality. `meta.embeddings_used` is always `false`.
- Lexical matching misses synonyms outside the skill vocabulary. Two projects can
  tie; ties break deterministically on name and source order.
- Numbers are compared inside a precision interval (a source `50%` covers
  49.5-50.5). README ranges and before/after pairs are compared as ranges and
  pairs. A different comparison baseline ("vs HF" vs "vs vLLM") yields
  `not_evidenced`, never `contradicted`.
- A claim is split into atomic parts (conjunctions, commas, semicolons); the
  bullet verdict is the worst part. "Supported" means supported by README or
  manifest text, not proof of personal contribution.
- `verify_claims` is an optional helper, not a gate. `not_evidenced` means
  unverified, not false.

## Data handling

- Resume, claim and JD text is personal data. It is never logged, cached or
  written to disk. Cache keys contain only a username and a hash of the JD;
  requests carrying personal text bypass the cache.
- Request bodies are capped (`MAX_JD_CHARS`, resume and claim caps) and rejected
  with a machine-readable error code beyond the cap.
- `data/` is gitignored apart from the synthetic `data/claims.template.csv`; it
  holds only personal fixtures. Tests use synthetic fixtures.

## Auth and hosting

- The only auth is an optional **static bearer key** (`REPORANK_API_KEY`). There
  is no OAuth and no account access, and RepoRank is not a candidate connector.
  An MCP client that only supports OAuth cannot attach that key to `/mcp`; use
  stdio, a client that sends custom headers, a client that handles unauthenticated
  Streamable HTTP, or a REST call.
- Recommended public setup: leave `REPORANK_API_KEY` unset, set a server-side
  `GITHUB_TOKEN`, and keep strict `RATE_LIMIT_PER_MIN` / `RATE_LIMIT_PER_DAY`.
  The token stays on the server and is never returned to a caller.
- Rate limits are in-memory and per instance. A restart resets them and a second
  instance has its own buckets. They damp abuse; they are not a security boundary.
- `TRUST_PROXY=1` trusts the first `X-Forwarded-For` value. Only set it behind a
  proxy that overwrites the header; otherwise any caller can spoof its apparent
  IP.
- Free-tier hosts cold-start in 30-60 seconds after idle. Use a 90-second timeout
  and retry once.

## Not built on purpose

- No OAuth, multi-tenant storage, database, background queue, webhooks or
  distributed rate limiter.
- No human-labelled benchmark in the repository. `evals/run_claims.py` reads a
  gitignored `data/claims.csv`; the committed `data/claims.template.csv` shows
  only the format with synthetic rows.
- No private code access, and no write path to GitHub.
