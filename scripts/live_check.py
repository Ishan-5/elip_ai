"""Live smoke test against a running RepoRank server.

    python scripts/live_check.py [github_username]

Verifies the full path: GitHub -> READMEs -> cards -> JD parse -> rank -> evidence
facts, and writes the raw response to .e2e.json (UTF-8) for inspection.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

JD = """AI Engineer (LLM systems) - Intern / New Grad

You will
- Build and evaluate LLM-powered agents that use tools and remember context
- Work on retrieval and semantic search over large corpora
- Train, fine-tune and serve models efficiently
- Measure quality with evals and regression tests

Requirements
- Strong Python and PyTorch
- Hands-on LLM work: prompting, tool use and structured outputs
- Experience with LLM evals and benchmarking
- Understanding of transformers and model training

Nice to have
- RAG pipelines and vector databases
- Docker and cloud deploys
- A side project live and used by real people
"""


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    username = sys.argv[1] if len(sys.argv) > 1 else "karpathy"
    started = time.time()
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=300) as client:
        print("health:", client.get("/api/health").json())
        resp = client.post("/api/rank", json={"github": username, "jd": JD})
        print("status:", resp.status_code, "charset:", resp.headers.get("content-type"))
        resp.raise_for_status()
        data = resp.json()
    wall = round(time.time() - started, 1)
    meta = data["meta"]
    print(f"wall={wall}s embeddings={meta['embeddings_used']} cache={meta['cache_hit']}")
    print(
        f"repos: found={meta['repos_found']} analyzed={meta['repos_analyzed']} "
        f"displayed={meta['projects_displayed']}"
    )
    print(f"\nrole={data['requirements']['role']} ({data['requirements']['seniority']})")
    print("must-have:", ", ".join(data["requirements"]["must_have"]))
    print("\nranked:")
    for p in data["projects"][:6]:
        flag = " [needs README]" if p.get("needs_readme") else ""
        print(f"  {p['rank']}. {p['name']:<24} {p['score']:>5}  hits={','.join(p['matched'][:4])}{flag}")
    print("\nevidence facts for #1 (verbatim README spans):")
    top = data["projects"][0]
    if top["evidence_facts"]:
        for fact in top["evidence_facts"]:
            print(f"  - {fact['fact']}  [readme {fact['start']}:{fact['end']}]")
    else:
        print("  (none - evidence too thin)")
    print(f"\nleave off ({len(data.get('leave_off', []))}):")
    for p in data.get("leave_off", []):
        print(f"  - {p['name']}: {p['reason']}")
    print(f"\nnot considered ({len(data.get('skipped', []))}):")
    for p in data.get("skipped", []):
        print(f"  - {p['name']}: {p['reason']}")
    print("\ngaps:")
    for g in data["gaps"]:
        print("  -", g)
    Path(".e2e.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
