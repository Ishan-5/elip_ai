"""Smoke test the three primary tools over REST.

    python scripts/smoke.py
    python scripts/smoke.py --base-url https://reporank-i2pb.onrender.com
    python scripts/smoke.py --api-key "$REPORANK_API_KEY"
    python scripts/smoke.py --claims

Exercises, in order:

1. ``get_github_projects`` -> ``GET /v1/projects``
2. ``get_repo_readme`` -> ``GET /v1/readme`` (the returned text is compared with
   the canonicalised raw README, so a drifted or truncated copy fails the run)
3. ``get_project_evidence`` -> ``POST /v1/evidence`` (query ``forking`` on
   ``octocat/Spoon-Knife``; the returned span is re-checked against the canonical
   README, so a fabricated offset fails the run)
4. ``verify_claims`` -> ``POST /v1/verify-claims`` (optional helper, run with
   ``--claims``)

Prints one PASS/FAIL line per check and exits non-zero if anything fails. It reads
only public data and sends no resume text: the claim is taken from a public README
evidence fact. The README check fetches the public raw file and imports the same
``app.text`` canonicaliser the server uses, so the comparison is against the exact
string spans are defined on.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from urllib.parse import quote

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.text import canonicalize_readme_meta  # noqa: E402

VERDICTS = {"supported", "not_evidenced", "contradicted"}


def _raw_readme_url(github: str, repo: str, project: dict) -> str:
    provenance = project.get("provenance") or {}
    branch = provenance.get("default_branch") or "main"
    path = project.get("readme_path") or "README.md"
    return (
        "https://raw.githubusercontent.com/"
        f"{quote(github, safe='')}/{quote(repo, safe='')}/"
        f"{quote(branch, safe='/')}/{quote(path, safe='/')}"
    )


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
        "--repo",
        default="Spoon-Knife",
        help="public repo used for evidence + claims (default: %(default)s)",
    )
    parser.add_argument(
        "--api-key",
        default=os.getenv("REPORANK_API_KEY", ""),
        help="optional bearer key (default: REPORANK_API_KEY)",
    )
    parser.add_argument(
        "--claims",
        action="store_true",
        help="also check the optional verify_claims helper",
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

            repo = args.repo
            project = next(
                (p for p in projects if p["name"].lower() == repo.lower()), None
            )
            if project is None:
                check(
                    "get_github_projects",
                    False,
                    f"repo {repo!r} was not returned; pass --repo with one of "
                    + ", ".join(p["name"] for p in projects),
                )
                return 1
            repo = project["name"]
            fact_text = ""
            for fact in project.get("evidence_facts", []):
                if fact.get("span"):
                    fact_text = fact["fact"]
                    break

            # Fetch the canonical README once so the full-README and chunk checks
            # compare against the same string the server measures spans on.
            readme = ""
            raw_detail = ""
            raw = client.get(_raw_readme_url(args.github, repo, project))
            if raw.status_code == 200:
                readme = canonicalize_readme_meta(raw.text).text
            else:
                raw_detail = f", raw README HTTP {raw.status_code}"

            # 2. get_repo_readme
            resp = client.get("/v1/readme", params={"github": args.github, "repo": repo})
            body = resp.json() if resp.status_code == 200 else {}
            full_readme = body.get("readme", "")
            detail = f"HTTP {resp.status_code}, {len(full_readme)} chars{raw_detail}"
            canonical_match = bool(readme) and full_readme == readme
            check(
                "get_repo_readme",
                resp.status_code == 200
                and body.get("untrusted_text") is True
                and bool(body.get("readme_path"))
                and bool(full_readme)
                and (canonical_match if readme else True),
                detail + ("; canonical match" if canonical_match else ""),
            )

            # 3. get_project_evidence
            resp = client.post(
                "/v1/evidence",
                json={
                    "github": args.github,
                    "repo": repo,
                    "query": "forking",
                    "k": 3,
                },
            )
            body = resp.json() if resp.status_code == 200 else {}
            chunks = body.get("chunks", [])
            detail = f"HTTP {resp.status_code}, {len(chunks)} chunks"

            spans_ok = all(
                isinstance(chunk.get("span"), str)
                and isinstance(chunk.get("start"), int)
                and isinstance(chunk.get("end"), int)
                for chunk in chunks
            )
            inside_readme = bool(readme) and any(
                chunk.get("source") == "readme"
                and 0 <= chunk["start"] <= chunk["end"] <= len(readme)
                and readme[chunk["start"] : chunk["end"]] == chunk["span"]
                for chunk in chunks
            )
            check(
                "get_project_evidence",
                resp.status_code == 200
                and body.get("untrusted_text") is True
                and len(chunks) >= 1
                and spans_ok
                and inside_readme,
                detail + ("; span verified inside README" if inside_readme else ""),
            )

            # 4. verify_claims (optional helper)
            if args.claims:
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
    suffix = " and the optional helper" if args.claims else ""
    print(f"\nAll primary checks{suffix} passed over REST.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
