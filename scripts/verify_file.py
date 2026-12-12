"""Verify a file of resume bullets against one public GitHub repo.

    python scripts/verify_file.py --github octocat --repo demo-service bullets.txt
    python scripts/verify_file.py --github karpathy --repo nanochat bullets.txt

The file has one bullet per line; blank lines and lines starting with ``#`` are
ignored. Verification runs in-process with the same deterministic code the REST
and MCP tools use, and prints one line per bullet:

    verdict=<supported|not_evidenced|contradicted> fault_type=<type> parts=<n> span=<json>

The bullet text is personal data: it is read from the supplied file, used only
in memory, and never printed, logged, cached or written back to disk. The
printed span is a verbatim README quote, which is public.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.claims import verify_claim  # noqa: E402
from app.github import GithubError  # noqa: E402
from app.service import analyze_repo  # noqa: E402


def _read_bullets(path: Path) -> list[str]:
    """Read bullet lines in memory. Never prints or stores them elsewhere."""
    bullets: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        bullets.append(line)
    return bullets


def _readme_span(verdict) -> str:
    for span in verdict.evidence_spans:
        if span.source == "readme":
            return span.text
    return ""


def _line(index: int, verdict) -> str:
    span = json.dumps(_readme_span(verdict), ensure_ascii=False)
    return (
        f"{index}. verdict={verdict.verdict} "
        f"fault_type={verdict.fault_type} "
        f"parts={len(verdict.parts)} span={span}"
    )


async def _run(github: str, repo: str, bullets_path: Path) -> int:
    try:
        bullets = _read_bullets(bullets_path)
    except OSError as exc:
        print(f"Could not read {bullets_path}: {exc.__class__.__name__}.")
        return 2
    if not bullets:
        print(f"No bullets found in {bullets_path}.")
        return 2

    print(f"Verifying {len(bullets)} bullet(s) against {github}/{repo}")
    try:
        card = await analyze_repo(github, repo)
    except GithubError as exc:
        print(f"GitHub error ({exc.code}): {exc}")
        return 1
    if not card.readme.strip():
        print(f"{github}/{repo} has no README, so there is nothing to quote.")
        return 2

    for index, bullet in enumerate(bullets, 1):
        print(_line(index, verify_claim(bullet, card)))
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github", required=True, help="public GitHub user")
    parser.add_argument("--repo", required=True, help="one public repo")
    parser.add_argument(
        "bullets",
        type=Path,
        help="text file with one resume bullet per line",
    )
    args = parser.parse_args(argv)
    return asyncio.run(_run(args.github, args.repo, args.bullets))


if __name__ == "__main__":
    raise SystemExit(main())
