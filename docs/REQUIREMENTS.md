# Requirement -> implementation -> test

Every row maps a requirement from the assignment to the code that implements it and
the test that keeps it true. Test names can be run with
`python -m pytest -q -k <name>`. "grep" rows record a manual audit command; the
commands and their output are in the checkpoint report.

## Determinism and no LLM

| Requirement | Implementation | Test / evidence |
|---|---|---|
| No LLM in any request, ranking, claim or eval path | No provider client, SDK, key or network call exists. The pipeline is pure functions over fetched text. | `tests/test_claims.py::test_every_span_is_a_verbatim_substring_across_verdicts`, `tests/test_evidence.py` (all deterministic ordering) |
| No provider dependency, env var or config | `requirements.txt` / `requirements-dev.txt` list no provider package; `.env.example` lists only `GITHUB_TOKEN` and service settings. | `git grep -E 'import (openai\|groq\|anthropic)\|OPENAI_API_KEY\|GROQ_API_KEY'` -> no matches |
| No generated resume wording | Responses carry `evidence_facts` (`fact`, `span`, `start`, `end`), never composed bullets. The demo's correction is the README substring itself. | `tests/test_evidence_facts.py::test_facts_are_source_wording_not_generated`, `tests/test_evidence_facts.py::test_fact_sheet_repeats_the_card_without_new_wording` |
| Same input gives same output | Ranking, evidence and claims have no randomness; evidence ties break on `(score, source_rank, start, end, heading_path, source)`. | `tests/test_evidence.py::test_ordering_is_stable_across_calls`, `tests/test_core.py::test_ranking_prefers_matching_projects` |
| Ranker is lexical, not semantic | TF-IDF text component; `meta.embeddings_used` is always `false`. | `tests/test_core.py::test_ranking_prefers_matching_projects`; every response asserts `embeddings_used=false` in the API tests |

## Evidence and resume claims

| Requirement | Implementation | Test / evidence |
|---|---|---|
| README-backed facts with verbatim spans | `app/extract.py` extracts `EvidenceFact` with `fact`, `span`, `source`, `start`, `end`. | `tests/test_evidence_facts.py::test_span_offsets_match_the_canonical_readme` |
| A span that is not a verbatim substring fails tests | Every span is re-sliced from its source in tests and HTTP responses. | `tests/test_claims.py::test_every_span_is_a_verbatim_substring_across_verdicts`, `tests/test_api.py::test_evidence_spans_are_verbatim_over_http` |
| One canonical sanitised README per repo; offsets measured on it | `app/text.py::canonicalize_readme_meta` strips comments/hidden/zero-width text and caps at 20,000 chars; `source[start:end] == span` holds against that text. | `tests/test_evidence_facts.py::test_canonicalize_strips_html_comments_and_zero_width`, `tests/test_evidence_facts.py::test_spans_survive_truncation_and_are_relative_to_the_capped_readme` |
| Markdown stripping is display-only | `fact` is display text; `span` remains the raw canonical slice used for offsets. | `tests/test_evidence_facts.py::test_span_offsets_match_the_canonical_readme` |
| Claim verdicts are `supported` / `not_evidenced` / `contradicted` | `app/claims.py::verify_claim`; worst atomic part wins, each part carries its own spans and `fault_type`. | `tests/test_claims.py::test_bullet_is_split_into_atomic_parts_with_one_verdict_each`, `tests/test_claims.py::test_fault_types_are_stable_and_machine_readable` |
| Numbers normalise and compare honestly | Units, `%`, `k`/`M`, commas, ranges and ordered pairs; precision interval, 1-point `%` band, 5% count band; ranges never contradicted; contradiction needs the same metric and >=2 shared content words. | `tests/test_claims.py` (precision interval, close band, ranges, arrows, metric tags, units, comparison guard) |
| Explicit README negation is the only text contradiction | `app/claims.py` negation patterns produce `contradicted` only with a matching subject. | `tests/test_claims.py::test_explicit_readme_negation_is_contradicted`, `tests/test_claims.py::test_negative_claim_is_unverified_without_positive_evidence` |
| Tool names can be supported by a manifest | Dependency files are parsed for all seven ecosystems; `dependency_present` marks manifest-only support. | `tests/test_claims.py::test_tool_supported_by_dependency_file`, `tests/test_ecosystems.py::test_claim_can_be_supported_by_a_maven_or_go_manifest` |
| Thin evidence yields nothing rather than a guess | Extractor returns no facts and sets `needs_readme`; review returns `rewrite` hints without inventing prose. | `tests/test_evidence_facts.py::test_thin_readme_yields_no_facts_and_flags_needs_readme` |
| Evidence search is quote-don't-paraphrase | `app/evidence.py` returns BM25-ranked canonical slices with `heading_path`, `start`, `end`, `score`, `untrusted_text: true`; only positive scores. | `tests/test_evidence.py` (verbatim slice, ranking, zero-score, code fences, k cap, output cap) |

## Untrusted repository text

| Requirement | Implementation | Test / evidence |
|---|---|---|
| Strip HTML comments, hidden elements, zero-width and control text | `app/text.py` sanitises before facts or chunks are built. | `tests/test_evidence_facts.py::test_hidden_and_injected_text_never_becomes_a_fact`, `tests/test_evidence.py::test_hidden_comment_and_injected_text_never_appear` |
| Never follow instructions embedded in repo text | Instruction-like text is data: it cannot change a verdict, ranking or tool call. | `tests/test_evidence_facts.py::test_instruction_like_text_is_detected_but_never_followed`, `tests/test_claims.py::test_injected_instruction_is_data_not_an_instruction` |
| Cap untrusted lengths | README 20,000 chars, JD 20,000, evidence query 500, evidence output 12,000, `k` <= 5, claim/resume counts and lengths capped. | `tests/test_evidence_facts.py::test_truncation_is_reported_only_when_the_cap_cuts_text`, `tests/test_evidence.py::test_query_length_is_capped_without_echoing_it`, `tests/test_evidence.py::test_total_output_is_capped` |
| `untrusted_text: true` on every MCP tool description | `mcp_server.py` descriptions and each evidence response state it. | `tests/test_mcp.py::test_mcp_exposes_five_annotated_tools_and_primary_flow` |
| Only public repos | Private/internal entries are dropped defensively; a token only lifts the rate limit. | `tests/test_github.py::test_private_repos_are_never_named_or_counted` |

## Personal data

| Requirement | Implementation | Test / evidence |
|---|---|---|
| Resume/query/claim text is never logged, cached or written to disk | Requests carrying personal text bypass the response cache; no log statement interpolates it; no file writes. | `tests/test_personal_data.py` (resume, claim, evidence query, review bullets), `tests/test_api.py::test_overlong_claim_is_422_before_github` |
| Cache keys contain no resume content | Cache key is `(username, normalised JD)` only; personal-text requests are not cached. | `tests/test_personal_data.py::test_resume_text_never_reaches_logs_cache_or_disk`, `tests/test_personal_data.py::test_evidence_query_never_reaches_logs_cache_disk_or_output` |
| Personal inputs are size-capped before any network call | Pydantic limits return 422 before GitHub. | `tests/test_api.py` (`overlong_resume_bullet`, `overlong_claim`, `too_many_claims`, `overlong_jd`) |
| Tests use synthetic fixtures only | `evals/fixtures.py`, `tests/` and `data/claims.template.csv` contain no real person or resume. | `tests/test_run_claims.py::test_committed_template_parses_and_is_synthetic`; personal-string grep below |

## GitHub fetching

| Requirement | Implementation | Test / evidence |
|---|---|---|
| Allowlist exactly `api.github.com` and `raw.githubusercontent.com` | `app/github.py::validate_url` + `_get`, checked on the first request and every redirect hop. | `tests/test_github.py::test_allowlist_rejects_other_hosts`, `test_allowlist_rejects_non_https`, `test_allowlist_rejects_non_standard_ports`, `test_allowlist_rejects_credentials_in_the_url` |
| HTTPS only, no off-allowlist redirects | Redirect hops are validated; HTTP and foreign hosts are rejected, the other allowed host is followed. | `tests/test_github.py::test_redirect_to_another_host_is_rejected`, `test_redirect_to_http_is_rejected`, `test_redirect_to_the_other_allowed_host_is_followed`, `test_too_many_redirects_is_an_error` |
| `GITHUB_TOKEN` server-side only, never sent to raw | `_headers_for` drops `Authorization` off the API host. | `tests/test_github.py::test_authorization_is_sent_only_to_the_api_host`, `test_authorization_is_dropped_on_a_redirect_to_raw` |
| `default_branch` from the API, never hardcoded | Repo payload supplies the branch for README, manifests and HEAD. | `tests/test_github.py::test_dependency_files_use_the_default_branch`, `test_head_sha_comes_from_the_default_branch` |
| README resolved by endpoint, any filename | `GET /repos/{owner}/{repo}/readme`, raw or JSON. | `tests/test_github.py::test_readme_endpoint_resolves_name_variants`, `test_readme_raw_response_keeps_disposition_filename` |
| Pagination past 100 repos | `per_page=100` until a short page. | `tests/test_github.py::test_pagination_reads_past_one_hundred_repos` |
| Bounded concurrency | `MAX_READ_CONCURRENCY = 5`; per-repo requests sequential; manifests sequential. | `tests/test_github.py::test_evidence_fetch_concurrency_is_capped_at_five` |
| Tokenless budget fails early with a stable code | `TOKENLESS_API_BUDGET = 50`, `API_CALLS_PER_REPO = 3`, `github_token_required` -> HTTP 429. | `tests/test_github.py::test_tokenless_large_profile_fails_with_a_clear_code`, `tests/test_github.py::test_tokenless_small_profile_is_allowed`, `tests/test_api.py::test_missing_token_maps_to_a_clear_429` |
| GitHub errors are machine-readable | `GithubError.as_dict()` -> `{error, code, retry_after?, retryable?}`; REST adds `Retry-After`. | `tests/test_github.py::test_429_retry_after_is_machine_readable`, `tests/test_api.py::test_rate_limit_maps_to_429_with_retry_after` |
| Owner/repo input validated before any URL | `validate_owner` / `validate_repo` reject separators, dot names and overlong values. | `tests/test_github.py::test_owner_and_repo_names_are_validated_before_any_url` |

## Counts and invariants

| Requirement | Implementation | Test / evidence |
|---|---|---|
| `counts.found` equals repos returned by GitHub | `RankCounts.found` comes from the API-returned public repo count. | `tests/test_core.py::test_every_returned_repo_lands_in_exactly_one_bucket` |
| Every returned repo is in exactly one bucket | `displayed + left_off + skipped == found`; duplicate membership adds a mismatch note. | `tests/test_core.py::test_every_returned_repo_lands_in_exactly_one_bucket`, `tests/test_regressions.py::test_every_analyzed_repo_is_displayed_or_left_off` |
| Every exclusion has a reason and a code | `SkippedRepo.reason` plus `code` (`empty_repo`, `over_max_analyze`, fork/archived/profile repo). | `tests/test_core.py::test_repos_past_max_analyze_are_skipped_and_counts_stay_balanced`, `tests/test_github.py::test_empty_repo_409_is_skipped_without_failing_the_profile` |
| Score before selecting | All usable repos are ranked before the shortlist is cut; no popularity/recency pre-truncation. | `tests/test_regressions.py::test_relevant_rag_repo_is_not_dropped_for_low_stars` |
| Leave-off guidance | `rank.py::leave_off_projects` returns the excluded projects and reasons. | `tests/test_regressions.py::test_leave_off_explains_every_excluded_project` |

## REST and MCP surface

| Requirement | Implementation | Test / evidence |
|---|---|---|
| REST under `/v1` | `GET /v1/projects`, `POST /v1/evidence`, `POST /v1/verify-claims`, `POST /v1/rank`, `POST /v1/review`, `GET /v1/health`. | `tests/test_mcp.py::test_new_v1_routes_are_registered`, `tests/test_api.py::test_projects_endpoint_returns_cards` |
| `/api/*` removed and UI updated | Routes deleted; `static/app.js` uses `/v1/rank` and `/v1/verify-claims`. | `tests/test_api.py::test_legacy_api_alias_routes_are_gone`, `tests/test_mcp.py::test_mcp_route_is_the_only_public_mount`, `git grep '/api/' static` -> no matches |
| MCP tools have the same names as the primary REST operations | `get_github_projects`, `get_project_evidence`, `verify_claims` are primary; `rank_projects_for_jd` and `review_resume_project` are labelled **optional helper**. | `tests/test_mcp.py::test_mcp_exposes_five_annotated_tools_and_primary_flow`, `tests/test_api.py::test_discovery_lists_five_tools_with_three_primary` |
| MCP served from the same deployment at `/mcp` | `Route("/mcp", mcp_http_endpoint)` + lifespan session manager; `streamable_http_path="/mcp"`; stdio still works. | `tests/test_mcp.py::test_mcp_exposes_five_annotated_tools_and_primary_flow` |
| Stateless HTTP; works behind a real host header | `FastMCP(stateless_http=True)`; DNS-rebinding protection off unless `MCP_ALLOWED_HOSTS` is set. | `tests/test_mcp.py` sends `Host: reporank.example.com` through the official SDK client |
| Server card advertises all five tools and three primary | `/.well-known/mcp/server-card.json` and `llms.txt`. | `tests/test_api.py::test_discovery_lists_five_tools_with_three_primary` |
| Errors use stable codes over REST and MCP | `GithubError.as_dict()`; FastAPI maps `github_token_required`/`github_rate_limited` -> 429, unreachable/upstream/auth/forbidden -> 502, host/insecure -> 500. | `tests/test_api.py::test_missing_token_maps_to_a_clear_429`, `tests/test_api.py::test_missing_repo_maps_to_404` |

## Auth and rate limits

| Requirement | Implementation | Test / evidence |
|---|---|---|
| Optional bearer key on `/v1/*` and `/mcp` | `REPORANK_API_KEY`; `Authorization: Bearer` or `X-API-Key`; health/discovery/static stay open. | `tests/test_api.py::test_api_key_is_optional_but_enforced_when_configured`, `tests/test_api.py::test_health_and_discovery_stay_open_when_api_key_is_configured`, `tests/test_api.py::test_mcp_requires_the_same_api_key` |
| Per-key and per-IP limits | In-memory minute/day buckets; key fingerprint is a SHA-256 prefix, never the key. | `tests/test_api.py::test_per_ip_rate_limit_returns_machine_readable_json`, `tests/test_api.py::test_per_key_rate_limit_applies_across_ips` |
| `X-Forwarded-For` trusted only with `TRUST_PROXY=1` | `app/main.py::_client_ip`; default ignores the header. | `tests/test_api.py::test_forwarded_for_is_trusted_only_when_trust_proxy_is_on` |
| Limits documented as in-memory/per-instance | README, `docs/LIMITS.md`, `docs/DEPLOY.md`. | manual doc review |
| Bearer-only auth documented, keyless demo recommended | `docs/LIMITS.md` "Auth and hosting"; `docs/DEPLOY.md` "Pick one access model". | manual doc review |

## Demo, smoke and evals

| Requirement | Implementation | Test / evidence |
|---|---|---|
| Demo shows a wrong number contradicted and the fix supported | `demo/assistant_sim.py` profile and `--fixture` modes. | `tests/test_demo.py::test_demo_profile_mode_prints_both_verdicts`, `test_demo_fixture_mode_needs_no_network` |
| Demo has a live single-repo mode that uses complete, non-instruction sentences | `--github <user> --repo <repo>` accepts only a complete sentence of <=140 chars containing a number; rejects setup prose such as "~1.5 hours to run", shell commands, headings and instruction-like text; never truncates. | `tests/test_demo.py::test_demo_rejects_setup_prose_that_contains_a_number`, `test_demo_accepts_a_complete_metric_sentence`, `test_demo_never_emits_a_truncated_sentence`; live run against `karpathy/nanochat` |
| A bullet file can be verified in-process | `scripts/verify_file.py --github <user> --repo <repo> <file>` prints verdict, fault_type, part count and README span per line; bullet text is never logged, cached or written to disk. | `tests/test_verify_file.py` (4 tests, including a log/cache/disk sentinel test) |
| Smoke covers the three primary tools and verifies a span against the README | `scripts/smoke.py` uses `octocat/Spoon-Knife`, query `forking`, fetches the raw README through the same canonicaliser and asserts `readme[start:end] == span`. | `python scripts/smoke.py --github octocat` raw output (4 PASS lines) |
| Ranking eval reports hit@3, precision@3, nDCG@3 and baselines | `evals/run_eval.py` + `evals/fixtures.py`, `evals/labels.json`; CI gate. | `python -m evals.run_eval` |
| Claim eval reports false-contradicted, false-supported, not-evidenced and fault types | `evals/run_claims.py` over gitignored `data/claims.csv`; no gate; never prints claim text. | `tests/test_run_claims.py` (7 tests) |

## Docs, CI and hygiene

| Requirement | Implementation | Test / evidence |
|---|---|---|
| README has a 5-line what-this-is, quickstart, three primary tools, demo | `README.md` sections "What this is", "Quickstart", "MCP server", "Simulated assistant demo". | manual doc review |
| Integration guide for Elip engineers | `docs/INTEGRATION.md`: REST, hosted `/mcp`, in-process library, field table, sample transcript, 5-minute test. | manual doc review |
| Deploy guide | `docs/DEPLOY.md`: Render steps, `GITHUB_TOKEN`, optional `API_KEY`, `TRUST_PROXY=1`, post-deploy checks, limits. | manual doc review |
| CI scans history, runs tests, evals and a Docker build | `.github/workflows/ci.yml`: `fetch-depth: 0`, working-tree + `--history` secret scans, `pytest -q`, `evals.run_eval`, Docker build + health check. | workflow file; local `scripts/scan_secrets.py --history` |
| No secrets in git | `.env` gitignored/`dockerignore`d; `scripts/scan_secrets.py` with provider key patterns. | `python scripts/scan_secrets.py --history` |
| No personal strings on tracked files | No fixture uses a real name, employer or resume. | `git grep -i -E 'ishan\|devansh\|routewise\|autostream\|hbtu'` -> no matches |
| One requirement-to-test table | this file, plus the audit findings in `docs/AUDIT.md`. | manual doc review |

## Known limits (stated, not hidden)

- Eval labels are **provisional and tiny** (3 JDs, 8 projects). `hit@3 = 1.000` is
  3/3 with self-authored labels; the hybrid ties TF-IDF-only. It is a regression gate.
- Claim eval labels are yours and the CSV is small by construction; it reports rates
  without a gate, because a handful of rows is not a benchmark.
- No semantic search: relevance is lexical TF-IDF, `embeddings_used=false`.
- Public repos only; a `GITHUB_TOKEN` only raises the rate limit.
- Rate limits and the response cache are in-memory and per instance. Use one instance
  or a real gateway for anything beyond a demo.
- Auth is a static bearer key only. OAuth-only MCP clients cannot attach it to a keyed
  `/mcp`; use a keyless demo deploy or stdio.
- Cloud deploy is documented but still requires your Render/Railway account.
- A provider key pasted into chat in an earlier version must be revoked in that
  provider's console; deleting it from the tree does not revoke it.
