# Audit findings -> fixes -> regression tests

This file maps each issue found in the audits to the code that fixes it and the test
that keeps it fixed. The reproduction target was the real `Ishan-5` profile (29
usable public repos) and the real Elip JD.

| # | Finding | Fix | Test |
|---|---|---|---|
| 1 | Repos were popularity/recency-truncated **before** scoring, so `rag-stress-tester` (0 stars) was cut at index 14 and never ranked. | `service.py` scores every usable repo, then selects the shortlist. `github.py` returns all usable repos; `max_analyze` is an explicit cap reported in `skipped`. | `test_relevant_rag_repo_is_not_dropped_for_low_stars` |
| 2 | Dropped repos vanished silently. | `fetch_profile_bundle` returns `Skipped` records; `service.py` merges cap overflows and exposes `skipped[]` with a reason. | covered by live check + response contract; leave-off reasons test |
| 3 | No "leave off" guidance. | `rank.py::leave_off_projects` returns excluded projects, scores and reasons; UI/Markdown render them. | `test_leave_off_explains_every_excluded_project` |
| 4 | A filler line like `Built with python.` could become a project fact. | `extract.py` rejects setup prose, filler, imperatives and dangling text before a span becomes an `EvidenceFact`. | `test_no_built_with_python_evidence_fact` |
| 5 | No fallback when evidence is thin. | `ProjectCard.needs_readme` / `weak_evidence`; the extractor returns fewer/no facts; UI says "add a README". | `test_leave_off_explains_every_excluded_project`, live `needs README` entries |
| 6 | Dependencies (`requirements.txt`, `pyproject.toml`, `package.json`) were ignored. | `skills.py::dependency_skills` + `DEPENDENCY_SKILLS`; `github.py::attach_evidence` fetches manifests. | `test_embeddings_from_dependency_file_not_readme` |
| 7 | `embeddings` was both missed (MiniLM in deps) and falsely credited (token/positional embeddings). | Contextual `_embeddings_hit`: retrieval/vector context or real embedding dependency; token/positional context excluded. | `test_embeddings_from_dependency_file_not_readme`, `test_token_embeddings_are_not_retrieval_embeddings` |
| 14 | The embeddings check used a ±120-character window, so a token-embedding sentence next to a retrieval sentence was credited as search embeddings. | `_embeddings_hit` is **sentence-scoped**: it needs an explicit retrieval phrase in the same sentence and rejects token/positional/embedding-layer wording unless the sentence also names a document/text/sentence model. Re-checked after implication closure. | `test_token_embeddings_never_count_as_search_embeddings`, `test_search_embeddings_are_credited` |
| 8 | `routewise-demo` was credited with the upstream router's features. | README attribution checks (`attribution_conflict`), observed-section extraction, evidence facts rejected; "What it proves" lines excluded from both highlights and spans. | `test_upstream_routewise_features_are_not_attributed_to_demo` |
| 9 | Eval claimed `precision@3 = 1.000` on self-authored labels. | `run_eval.py` reports hit@3 (primary), standard precision@3, nDCG@3 and naive baselines; labels marked PROVISIONAL; README reports the hybrid/TF-IDF tie honestly. | `python -m evals.run_eval` |
| 10 | Generated wording could overstate what a project did. | There is no generated wording. The response carries `evidence_facts` only, each with `fact`, `span`, `source`, `start` and `end`; the UI and Markdown export show the same verbatim facts. | `grep` for provider/LLM code + `test_span_offsets_match_the_canonical_readme` |
| 11 | README text is untrusted input. | `app/text.py` strips HTML comments, hidden elements, zero-width characters and control bytes; embedded instructions are never followed. One canonical README per repo, and `canonical_readme[start:end] == span` is enforced. Raw README is `exclude=True` on the wire model. | `test_evidence_facts.py`, response assertion (`readme` not serialised) |
| 12 | Leaked provider key + no abuse controls. | Provider configuration removed from code, `.env.example` and `render.yaml`; `.env` gitignored/`dockerignore`d; `scripts/scan_secrets.py` in CI; per-IP minute/day limits, JD cap and response cache. | secret scan |
| 13 | README promises/TODOs could become facts ("I will submit the actual result soon."). | `grounding.placeholder_text`, `setup_prose`, `dangling_text`; tutorial prose and config lines rejected. | `test_readme_promises_never_become_summary_or_evidence_facts` |
| 15 | Counts did not reconcile: 29 analyzed but 12 displayed + 16 left off = 28. | `leave_off_projects` no longer truncates; `meta` exposes `projects_left_off` and `repos_skipped`; `service.py` records a `COUNT MISMATCH` note if `displayed + left_off != analyzed`. | `test_every_analyzed_repo_is_displayed_or_left_off` |
| 16 | The pitch could read as private-repo access or semantic search. | Docs, UI and `llms.txt` state **public repos only** (a token only lifts the rate limit) and **lexical TF-IDF, no embedding model** (`meta.embeddings_used` is always false). `github.py` also drops any `private`/internal entry defensively. | manual copy check + README table |
| 17 | Resume matching could guess between repos or treat an incomplete list as "missing". | Match by repo hint or exact/near-exact title only (`&` == `and`, hyphen/underscore/camelCase equal). `ResumeMatch.status` is `matched`/`missing`/`ambiguous`/`unmatched`; ambiguous returns candidates; `missing` needs a failed repo hint or `resume_complete=true`. Resume bullet text is never inspected. | `test_ambiguous_mapping_returns_candidates_without_guessing`, `test_complete_resume_list_upgrades_no_match_to_missing`, `test_bullet_prose_cannot_steer_matching` |
| 18 | Resume and claim text are personal, untrusted input. | Requests with resume/claim text bypass the response cache; input is length-capped and returns 422 before GitHub; claim text is never logged, cached or written to disk. | `test_overlong_resume_bullet_is_422_before_github`, `test_overlong_claim_is_422_before_github`, `test_injected_instruction_is_data_not_an_instruction` |
| 19 | Claim checks could hallucinate "false" or support unsourced numbers. | Deterministic extraction and normalisation (`3.86x` == `3.86×`, `~50%` == `50%`, `2,588` == `2588`); 5% relative is supported with a note; `contradicted` only for the same metric with a materially different number or an explicit README negation; every verdict carries verbatim spans. | `tests/test_claims.py` (including the span-substring invariant) |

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
