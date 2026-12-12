# Audit findings -> fixes -> regression tests

This file maps each issue found in the audits to the code that fixes it and the test
that keeps it fixed. The reproduction target was a real public profile (29
usable public repos) and the real Elip JD.

| # | Finding | Fix | Test |
|---|---|---|---|
| 1 | Repos were popularity/recency-truncated **before** scoring, so a low-star retrieval repo (0 stars) was cut at index 14 and never ranked. | `service.py` scores every usable repo, then selects the shortlist. `github.py` returns all usable repos; `max_analyze` is an explicit cap reported in `skipped`. | `test_relevant_rag_repo_is_not_dropped_for_low_stars` |
| 2 | Dropped repos vanished silently. | `fetch_profile_bundle` returns `Skipped` records; `service.py` merges cap overflows and exposes `skipped[]` with a reason, plus `meta.counts`. | `test_every_returned_repo_lands_in_exactly_one_bucket`, `test_private_repos_are_never_named_or_counted` |
| 3 | No "leave off" guidance. | `rank.py::leave_off_projects` returns excluded projects, scores and reasons; UI/Markdown render them. | `test_leave_off_explains_every_excluded_project` |
| 4 | A filler line like `Built with python.` could become a project fact. | `extract.py` rejects setup prose, filler, imperatives and dangling text before a span becomes an `EvidenceFact`. | `test_no_built_with_python_evidence_fact` |
| 5 | No fallback when evidence is thin. | `ProjectCard.needs_readme` / `weak_evidence`; the extractor returns fewer/no facts; UI says "add a README". | `test_leave_off_explains_every_excluded_project`, live `needs README` entries |
| 6 | Dependencies (`requirements.txt`, `pyproject.toml`, `package.json`) were ignored. | `skills.py::dependency_skills` + `DEPENDENCY_SKILLS`; `github.py::attach_evidence` fetches manifests. | `test_embeddings_from_dependency_file_not_readme` |
| 7 | `embeddings` was both missed (MiniLM in deps) and falsely credited (token/positional embeddings). | Contextual `_embeddings_hit`: retrieval/vector context or real embedding dependency; token/positional context excluded. | `test_embeddings_from_dependency_file_not_readme`, `test_token_embeddings_are_not_retrieval_embeddings` |
| 14 | The embeddings check used a ±120-character window, so a token-embedding sentence next to a retrieval sentence was credited as search embeddings. | `_embeddings_hit` is **sentence-scoped**: it needs an explicit retrieval phrase in the same sentence and rejects token/positional/embedding-layer wording unless the sentence also names a document/text/sentence model. Re-checked after implication closure. | `test_token_embeddings_never_count_as_search_embeddings`, `test_search_embeddings_are_credited` |
| 8 | A thin demo repo was credited with the upstream router's features. | README attribution checks (`attribution_conflict`), observed-section extraction, evidence facts rejected; "What it proves" lines excluded from both highlights and spans. | `test_upstream_features_are_not_attributed_to_demo` |
| 9 | Eval claimed `precision@3 = 1.000` on self-authored labels. | `run_eval.py` reports hit@3 (primary), standard precision@3, nDCG@3 and naive baselines; labels marked PROVISIONAL; README reports the hybrid/TF-IDF tie honestly. | `python -m evals.run_eval` |
| 10 | Generated wording could overstate what a project did. | There is no generated wording. The response carries `evidence_facts` only, each with `fact`, `span`, `source`, `start` and `end`; the UI and Markdown export show the same verbatim facts. | `grep` for provider/LLM code + `test_span_offsets_match_the_canonical_readme` |
| 11 | README text is untrusted input. | `app/text.py` strips HTML comments, hidden elements, zero-width characters and control bytes; embedded instructions are never followed. One canonical README per repo, and `canonical_readme[start:end] == span` is enforced. Raw README is `exclude=True` on the wire model. | `test_evidence_facts.py`, response assertion (`readme` not serialised) |
| 12 | Leaked provider key + no abuse controls. | Provider configuration removed from code, `.env.example` and `render.yaml`; `.env` gitignored/`dockerignore`d; `scripts/scan_secrets.py` in CI; per-IP minute/day limits, JD cap and response cache. | secret scan |
| 13 | README promises/TODOs could become facts ("I will submit the actual result soon."). | `grounding.placeholder_text`, `setup_prose`, `dangling_text`; tutorial prose and config lines rejected. | `test_readme_promises_never_become_summary_or_evidence_facts` |
| 15 | Counts did not reconcile: 29 analyzed but 12 displayed + 16 left off = 28. | `leave_off_projects` no longer truncates; `meta.counts` reports `found = displayed + left_off + skipped`, where `found` is the API-returned repo count. | `test_every_analyzed_repo_is_displayed_or_left_off`, `test_every_returned_repo_lands_in_exactly_one_bucket` |
| 16 | The pitch could read as private-repo access or semantic search. | Docs, UI and `llms.txt` state **public repos only** (a token only lifts the rate limit) and **lexical TF-IDF, no embedding model** (`meta.embeddings_used` is always false). `github.py` also drops any `private`/internal entry defensively. | manual copy check + README table |
| 17 | Resume matching could guess between repos or treat an incomplete list as "missing". | Match by repo hint or exact/near-exact title only (`&` == `and`, hyphen/underscore/camelCase equal). `ResumeMatch.status` is `matched`/`missing`/`ambiguous`/`unmatched`; ambiguous returns candidates; `missing` needs a failed repo hint or `resume_complete=true`. Resume bullet text is never inspected. | `test_ambiguous_mapping_returns_candidates_without_guessing`, `test_complete_resume_list_upgrades_no_match_to_missing`, `test_bullet_prose_cannot_steer_matching` |
| 18 | Resume and claim text are personal, untrusted input. | Requests with resume/claim text bypass the response cache; input is length-capped and returns 422 before GitHub; claim text is never logged, cached or written to disk. | `test_overlong_resume_bullet_is_422_before_github`, `test_overlong_claim_is_422_before_github`, `test_injected_instruction_is_data_not_an_instruction` |
| 19 | Claim checks could hallucinate "false" or support unsourced numbers. | Deterministic extraction and normalisation (`3.86x` == `3.86×`, `~50%` == `50%`, `2,588` == `2588`, `10k` == `10,000`, `2M` == `2,000,000`). A source number is an interval from its own precision (`50%` covers 49.5–50.5): a claim inside is `supported` (with a note when the claim is more precise), outside but within 1.0 point is `not_evidenced` with "close, check rounding", and beyond is `contradicted`. Ranges (`10.4-14.8`, `62-85%`) parse as one range and arrows (`28.9 -> 30.8`) as one ordered pair; they compare range-to-range / pair-to-pair, and a range source never produces `contradicted`. Metric tags (`Recall@5`, `p95`, `top-3`) are masked before scanning, units must match (`MiB` vs `tokens` is unverified), and `n=56`, `p95 2.5 s`, `~16.5 ms` parse. `contradicted` only for the same metric (>=2 shared content words in a six-word window) with a materially different single number/pair or an explicit README negation; every verdict carries verbatim spans, `fault_type`, `conflict_hint`, `unverified_scope` (a warning) and `dependency_present` when only a manifest supports a tool. | `tests/test_claims.py` (precision intervals, close band, ranges, arrows, metric tags, units, comparison guard, scope, dependency-only evidence, span-substring invariant) |
| 20 | README discovery assumed one hardcoded filename, so `readme.rst`, `README.markdown` and nested names were missed. | `github.py::fetch_readme` calls `GET /repos/{owner}/{repo}/readme` and decodes raw or JSON responses. | `test_readme_endpoint_resolves_name_variants`, `test_readme_raw_response_keeps_disposition_filename` |
| 21 | Fetching followed redirects anywhere and allowed plain HTTP. | `validate_url` + `_get` enforce HTTPS and the two-host allowlist on the first request and every redirect hop; credentials and non-443 ports are rejected. | `test_allowlist_rejects_*`, `test_redirect_to_another_host_is_rejected`, `test_redirect_to_http_is_rejected` |
| 22 | Dependency files were fetched from a hardcoded `HEAD` path. | `default_branch` comes from the repo payload; `fetch_dependency_files` uses it for `raw.githubusercontent.com`. | `test_dependency_files_use_the_default_branch`, `test_attach_evidence_records_provenance` |
| 23 | Only the first 100 repos were read. | `_fetch_repo_pages` paginates `per_page=100` until a short page; `profile.repos_returned` counts every public repo object. | `test_pagination_reads_past_one_hundred_repos` |
| 24 | No provenance, languages or citation sheet, so an agent could quote without a revision. | `Provenance` (`fetched_at`, `default_branch`, `head_sha`), `/languages` percentages and a per-project `fact_sheet` that repeats the same verbatim facts. | `test_attach_evidence_records_provenance`, `test_languages_are_percentages_with_other_bucket`, `test_fact_sheet_repeats_the_card_without_new_wording` |
| 25 | The 20k README cap was invisible; spans could be mistaken for raw-file offsets. | `canonicalize_readme_meta` reports `truncated`; `readme_truncated` is on the card and fact sheet; spans stay relative to the capped canonical README. | `test_truncation_is_reported_only_when_the_cap_cuts_text`, `test_spans_survive_truncation_and_are_relative_to_the_capped_readme` |
| 26 | A large profile without a token failed mid-run with a generic GitHub error. | `_check_tokenless_budget` estimates calls and raises `github_token_required`; FastAPI maps it to HTTP 429 with a clear message. | `test_tokenless_large_profile_fails_with_a_clear_code`, `test_tokenless_small_profile_is_allowed`, `test_missing_token_maps_to_a_clear_429` |
| 27 | Counts could drift between the API, displayed and skipped buckets. | `RankCounts` reports `found = displayed + left_off + skipped`; duplicate bucket membership adds a mismatch note. | `test_every_returned_repo_lands_in_exactly_one_bucket` |
| 28 | The GitHub token could leak to `raw.githubusercontent.com` or a redirect target. | `_headers_for` drops `Authorization` on every non-`api.github.com` hop. | `test_authorization_is_sent_only_to_the_api_host`, `test_authorization_is_dropped_on_a_redirect_to_raw` |
| 29 | Owner/repo names were interpolated into URLs without validation. | `validate_owner` / `validate_repo` reject separators, dot names and overlong values before any cache or request. | `test_owner_and_repo_names_are_validated_before_any_url` |
| 30 | An empty repo returns 409 on commits and failed the whole profile. | `fetch_head_sha` raises `empty_repo`; `attach_evidence` marks the repo empty and `service.py` reports it in `skipped` as `empty repo (409 on commits)`. | `test_empty_repo_409_is_skipped_without_failing_the_profile` |
| 31 | Unbounded fan-out and opaque rate-limit failures. | `attach_evidence` caps at a hard semaphore of 5 (requests inside a repo are sequential); `_raise_for_github` parses `Retry-After` / `x-ratelimit-reset` and returns `code`, `retry_after`, `retryable` through REST and MCP. | `test_evidence_fetch_concurrency_is_capped_at_five`, `test_429_retry_after_is_machine_readable`, `test_rate_limit_maps_to_429_with_retry_after` |
| 32 | Repos past `MAX_ANALYZE` had only prose, so callers could not branch on the reason. | `SkippedRepo.code = "over_max_analyze"` while the prose reason stays human-readable. | `test_repos_past_max_analyze_are_skipped_and_counts_stay_balanced` |
| 33 | Agents could not ask "where does this repo support this requirement?" without a generated summary. | `app/evidence.py` chunks the canonical README on headings/paragraphs (code fences never split), ranks with BM25 using the claim tokenizer, and returns verbatim spans with offsets, scores, heading paths and `untrusted_text: true`; optional dependency chunks are labelled by filename. | `tests/test_evidence.py` (span invariant, ranking, hidden text, k bounds, stable order, injection query, empty README), `test_evidence_query_never_reaches_logs_cache_disk_or_output` |
| 34 | Reviewing a whole resume project required one call per bullet and offered no structured advice without inventing wording. | `app/review.py::review_resume_project` returns per-bullet verdicts, README-only `unused_strong_facts` ranked by JD overlap, unsupported/contradicted lists and `rewrite_hints` (`add_metric`/`add_tool`/`fix_number`/`soften_or_remove`) with verbatim spans; it never writes resume prose and never caches bullet text. | `tests/test_review.py`, `test_review_bullets_never_reach_logs_cache_or_disk` |
| 35 | Ranking showed resume matches but did not say what to do with each project. | `RankedProject.resume_status` and `suggested_action` (`add`/`keep`/`rewrite`/`leave_off`/`add_or_check`); `add_or_check` is the safe default for `unmatched`/`ambiguous` with facts, and `add` is reserved for `missing` or a complete resume list. `ResumeSummary.matched_titles`; `missing` requires `resume_complete=true` or a failed repo hint. | `test_rank_marks_matched_projects_keep_and_other_projects_add_or_check`, `test_missing_resume_status_requires_a_complete_list_or_failed_hint` |
| 36 | A bullet with two claims and two numbers got one blended verdict, and a number could drift to the wrong metric. | `claims.py::_split_claim` splits on conjunctions, commas and semicolons while keeping each number with its own words; each atomic part gets a verdict and the bullet verdict is the worst part, with `ClaimVerdict.parts` explaining both. | `test_bullet_is_split_into_atomic_parts_with_one_verdict_each`, `test_atomic_parts_keep_a_number_next_to_its_metric`, `test_atomic_parts_support_each_other_when_the_readme_does` |
| 37 | Rewrite hints repeated the same action per bullet and suggested unrelated tools. | `review.py` deduplicates hints per `(bullet, action)` and only emits `add_tool` when the bullet's skills overlap the unused tool's skills (manifest or README evidence); scope wording never adds a second `soften_or_remove`. | `test_review_returns_per_bullet_verdicts_and_structured_hints`, `test_add_tool_is_only_suggested_for_a_relevant_tool`, `test_add_tool_is_not_suggested_for_an_unrelated_tool` |
| 38 | The pipeline was only exercised on Python/ML repos, so a React app, Java service, Go CLI or data-analysis repo could silently lose its stack. | `skills.py` parses `pom.xml`, `build.gradle`, `go.mod` and `Cargo.toml` in addition to the Python/Node manifests, and adds the ecosystem language as evidence; `github.py::DEPENDENCY_PATHS` fetches all seven. Frontend and backend JDs are in the ranking smoke test. | `tests/test_ecosystems.py`, `test_ranking_prefers_matching_projects` (every JD, not just the ML one), `test_dependency_files_use_the_default_branch` |

## Tests removed with the LLM path (v2 Step 1)

These tests covered the deleted generator, judge and judge-eval code. Each line gives
the reason it was removed and the surviving test that keeps whatever behaviour still
matters. Where nothing survives, the whole mechanism (prompt, API key, JSON retry,
cost estimate) was removed by design.

**`tests/test_bullets.py`**

- `test_template_bullets_rejects_meta_commentary` - bullet drafting removed; facts are verbatim spans. Replaced by `test_facts_are_source_wording_not_generated`.
- `test_template_bullets_uses_summary_and_highlight` - no generated composition. Replaced by `test_span_offsets_match_the_canonical_readme`.
- `test_template_bullets_never_emits_filler_or_metric_only` - filler rule moved into fact extraction. Replaced by `test_no_built_with_python_evidence_fact`.
- `test_marketing_prose_is_not_a_bullet` - marketing filter kept in `extract._usable_highlight`. Replaced by `test_marketing_prose_never_becomes_a_fact` (added in Step 2).
- `test_no_evidence_means_no_bullets` - thin evidence now returns no facts and sets `needs_readme`. Replaced by `test_thin_readme_yields_no_facts_and_flags_needs_readme` (added in Step 2).
- `test_filler_is_rejected` - same rule now guards evidence facts. Replaced by `test_no_built_with_python_evidence_fact`.
- `test_llm_bullet_validation` - deleted with `app/llm.py`. Replaced by `test_facts_are_source_wording_not_generated`.
- `test_llm_bullet_rejects_invented_numbers` - facts are spans, so generated numbers cannot exist. Replaced by `test_span_offsets_match_the_canonical_readme`.

**`tests/test_claim_judge.py`**

- `test_supported_llm_verdict_requires_an_exact_readme_span` - judge removed; deterministic spans come from the README. Replaced by `test_tool_supported_by_readme`, `test_every_span_is_a_verbatim_substring_across_verdicts`.
- `test_fabricated_span_is_rejected_and_stays_not_evidenced` - no generator can fabricate a span. Replaced by `test_every_span_is_a_verbatim_substring_across_verdicts`.
- `test_llm_contradicted_with_a_fabricated_span_is_rejected` - same span invariant. Replaced by `test_every_span_is_a_verbatim_substring_across_verdicts`.
- `test_llm_contradicted_with_a_valid_readme_span_is_accepted` - deterministic contradiction path remains. Replaced by `test_explicit_readme_negation_is_contradicted`.
- `test_llm_never_overrides_a_deterministic_contradiction` - the deterministic verdict is now the only verdict. Replaced by `test_same_metric_with_materially_different_number_is_contradicted`.
- `test_llm_is_not_called_for_a_deterministic_support` - there is no judge to call. Replaced by `test_tool_supported_by_readme`.
- `test_bad_json_is_retried_once` - JSON parsing/retry existed only for the judge; no equivalent remains.
- `test_disk_cache_avoids_a_second_call_and_never_stores_the_claim` - no judge cache exists; personal-data rule remains. Replaced by `test_claim_text_never_reaches_logs_or_disk`.
- `test_no_api_key_skips_the_judge` - no provider key path exists. Replaced by `scripts/scan_secrets.py` and `test_missing_token_maps_to_a_clear_429` (GitHub token only).
- `test_chunks_are_delimited_untrusted_data_in_the_prompt` - prompts removed; untrusted-text handling remains. Replaced by `test_hidden_and_injected_text_never_becomes_a_fact`.
- `test_retrieval_returns_at_most_three_chunks_with_the_relevant_one_first` - chunk selection only existed to build judge prompts; no equivalent remains.
- `test_prompt_uses_xml_escaping_for_injected_delimiters` - prompt construction removed; instruction detection remains. Replaced by `test_instruction_like_text_is_detected_but_never_followed`.
- `test_outcome_is_a_plain_dataclass` - judge outcome type removed; `ClaimVerdict` is the response model. Replaced by `tests/test_claims.py`.

**`tests/test_claim_eval.py`**

- `test_load_rows_reads_synthetic_csv` - judge-eval CSV loader removed; there is no judge to evaluate.
- `test_load_rows_rejects_a_bad_expected_verdict` - same removed loader; no judge verdict labels remain.
- `test_summarize_computes_the_two_dangerous_error_rates` - judge error-rate summary removed. Verdict semantics covered by `test_every_span_is_a_verbatim_substring_across_verdicts`.
- `test_summarize_handles_an_all_supported_label_set` - same removed summary; no judge label sets remain.
- `test_summarize_rejects_mismatched_lengths` - same removed summary; no judge label sets remain.
- `test_estimate_cost_is_zero_when_prices_are_unset` - provider pricing removed with the LLM path.
- `test_estimate_cost_uses_per_million_prices` - provider pricing removed with the LLM path.

## Honest limitations

- Eval labels are provisional and tiny: **3 JDs, 8 projects**. A hit@3 of 1.000 is
  3/3. The hybrid ties TF-IDF-only; both beat stars/recency/random. This is a smoke
  test/regression gate, not a real-world accuracy claim. Add independent labels to
  `evals/labels.json`.
- **Public repos only.** A `GITHUB_TOKEN` raises the rate limit; it does not grant
  private-repo access. The ranker is **lexical TF-IDF**, with no embedding model and
  no vector index, so it is not semantic search.
- Cloud deploy is pending account access. The Docker image is built and run locally
  (see the deploy section of the README).
- A provider key pasted into chat in an earlier version must be revoked in that
  provider's console; removing it from the tree does not revoke it.
