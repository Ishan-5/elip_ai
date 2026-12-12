"""Smoke test the three primary tools over REST.

    python scripts/smoke.py
    python scripts/smoke.py --base-url http://127.0.0.1:8000 --github octocat
    python scripts/smoke.py --api-key "$REPORANK_API_KEY"

Exercises, in order:

1. ``get_github_projects`` -> ``GET /v1/projects``
2. ``get_project_evidence`` -> ``POST /v1/evidence``
3. ``verify_claims`` -> ``POST /v1/verify-claims``

Prints one PASS/FAIL line per check and exits non-zero if anything fails. It reads
only public data and sends no resume text: the claim is taken from a public README
evidence fact.
"""
from __future__ import annotations

import argparse
import os
import sys

import httpx

VERDICTS = {"supported", "not_evidenced", "contradicted"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.getenv("REPORANK_BASE_URL", "http://127.0.0.1:8000"),
        help="server root (default: %(default)s)",
    )
    parser.add_argument(
        "--github",
        default="octocat",
        help="public GitHub username used for the smoke run (default: %(default)s)",
    )
    parser.add_argument(
        "--api-key",
        default=os.getenv("REPORANK_API_KEY", ""),
        help="optional bearer key (default: REPORANK_API_KEY)",
    )
    parser.add_argument("--timeout", type=float, default=300.0)
    args = parser.parse_args(argv)

    headers = {"Authorization": f"Bearer {args.api_key}"} if args.api_key else {}
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    try:
        with httpx.Client(
            base_url=args.base_url.rstrip("/"),
            headers=headers,
            timeout=args.timeout,
        ) as client:
            health = client.get("/v1/health")
            check(
                "health",
                health.status_code == 200 and health.json().get("status") == "ok",
                f"HTTP {health.status_code}",
            )

            # 1. get_github_projects
            resp = client.get("/v1/projects", params={"github": args.github, "limit": 5})
            ok = resp.status_code == 200
            projects = resp.json().get("projects", []) if ok else []
            check(
                "get_github_projects",
                ok and bool(projects),
                f"HTTP {resp.status_code}, {len(projects)} projects",
            )
            if not projects:
                print("\nSmoke run cannot continue without a project.")
                return 1

            project = projects[0]
            repo = project["name"]
            fact_text = ""
            for fact in project.get("evidence_facts", []):
                if fact.get("span"):
                    fact_text = fact["fact"]
                    break

            # 2. get_project_evidence
            resp = client.post(
                "/v1/evidence",
                json={
                    "github": args.github,
                    "repo": repo,
                    "query": "overview and results",
                    "k": 3,
                },
            )
            body = resp.json() if resp.status_code == 200 else {}
            chunks = body.get("chunks", [])
            spans_ok = all(
                isinstance(chunk.get("span"), str)
                and isinstance(chunk.get("start"), int)
                and isinstance(chunk.get("end"), int)
                for chunk in chunks
            )
            check(
                "get_project_evidence",
                resp.status_code == 200
                and body.get("untrusted_text") is True
                and spans_ok,
                f"HTTP {resp.status_code}, {len(chunks)} chunks",
            )

            # 3. verify_claims
            claim = fact_text[:300] if fact_text else f"Worked on {repo}"
            resp = client.post(
                "/v1/verify-claims",
                json={
                    "github": args.github,
                    "claims": [{"text": claim, "repo": repo}],
                },
            )
            body = resp.json() if resp.status_code == 200 else {}
            verdicts = body.get("claims", [])
            verdict = verdicts[0].get("verdict") if verdicts else None
            check(
                "verify_claims",
                resp.status_code == 200 and verdict in VERDICTS,
                f"HTTP {resp.status_code}, verdict={verdict}",
            )
    except httpx.HTTPError as exc:
        print(f"[FAIL] transport - {exc}")
        return 1

    if failures:
        print(f"\n{len(failures)} check(s) failed: {', '.join(failures)}")
        return 1
    print("\nAll three primary tools passed over REST.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
