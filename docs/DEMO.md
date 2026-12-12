# 90-second demo shot list

Record this as the fallback if the live deploy or network misbehaves. One take,
screen + voice, no editing beyond trimming the start/end.

**Pre-flight (before recording)**

```powershell
.\.venv\Scripts\activate
uvicorn app.main:app --port 8000
```

- Browser tab 1: `http://127.0.0.1:8000`
- Browser tab 2: `http://127.0.0.1:8000/docs` (OpenAPI)
- Keep the Elip JD in the clipboard.
- Use a public profile you can talk about honestly (e.g. `octocat` or `karpathy`).
- RepoRank is fully deterministic; there is no key to configure.

| Time | Shot | Say |
|---|---|---|
| 0:00-0:08 | UI landing | "Elip matches people to jobs. The missing piece is the candidate's GitHub. This is RepoRank." |
| 0:08-0:20 | Paste GitHub + Elip JD, click Rank | "Paste a public profile and the actual JD. It reads every usable repo, then ranks them." |
| 0:20-0:35 | Result header + requirement chips | "It parsed the JD into must-haves. Green chips are covered by at least one project; red ones are gaps." |
| 0:35-0:50 | Project #1 breakdown + evidence | "This score is 55% skill coverage, 30% text relevance, 15% quality - and here is the exact README or dependency line that earned each skill." |
| 0:50-1:05 | Leave-off + not-considered panels | "It also tells you what to leave off, and every repo it skipped - forks, empty repos, beyond the analysis cap - with the reason. Nothing disappears silently." |
| 1:05-1:15 | A `needs README` / no-evidence-facts card | "When evidence is thin it refuses to invent a fact and says add a README. Every fact is a verbatim README span." |
| 1:15-1:25 | Copy facts + Export .md | "Copy the source facts, export the markdown, and write the resume bullet yourself." |
| 1:25-1:32 | `/docs` tab | "Same thing over REST: POST /api/rank, OpenAPI here." |
| 1:32-1:40 | README MCP section or `/.well-known/mcp/server-card.json` | "And it ships as an MCP server, so Elip's agent could add it as a tool or call the endpoint the moment a candidate pastes a link." |
| 1:40-1:45 | Eval table in README | "The eval is honest: 3 JDs, 8 fixture projects. A 1.000 is 3 out of 3, and it ties TF-IDF-only. It's a smoke test, not a claim of accuracy." |

Close on the result page, not the README. End with: "That's RepoRank - one endpoint,
one MCP tool, no new data model."

## If asked hard questions

- **"Isn't this just keyword matching?"** The 30% text component is TF-IDF, so yes,
  lexical. The other 55% is structured skill coverage with dependency-file evidence,
  and 15% is quality. There is no embedding model, and I don't call it semantic search.
- **"Did you overfit the eval?"** Probably, on this tiny set. It is 3 JDs over 8
  fixture projects, so 1.000 is 3/3 and ties TF-IDF-only. That's why the labels are
  marked provisional, the baselines are reported, and `evals/labels.json` is the path
  to independent labels.
- **"What did the audit catch?"** Silent pre-truncation dropped a relevant RAG repo;
  the counts didn't reconcile (29 analyzed vs 12 + 16); generated prose could credit
  the wrong project; embeddings fired on token embeddings. Each has a regression test.
- **"Security?"** Read-only, public data only, per-IP rate limits, JD length cap,
  `.env` gitignored, `scripts/scan_secrets.py` in CI, and resume/claim text never
  logged or cached.

## After recording

- Verify the video opens and audio is audible.
- Keep the `.md` export next to the video as a text artifact.
- Do **not** claim the deploy works until `scripts/live_check.py` passes against the
  live URL.
