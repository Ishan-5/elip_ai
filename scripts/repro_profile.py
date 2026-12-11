"""Reproduce the audit findings against a real profile (deterministic path only).

    python scripts/repro_profile.py Ishan-5

This runs the *same* deterministic pipeline the API uses, but with the LLM
enrichment disabled, so it isolates the matcher/ranker:

  - every public repo GitHub returned and why it was skipped
  - the canonical skill stack per repo (README + dependency evidence)
  - global ranking, the displayed shortlist, and the explicit leave-off list
  - draft bullets, or none when evidence is too thin
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.bullets import template_bullets  # noqa: E402
from app.config import settings  # noqa: E402
from app.extract import build_cards  # noqa: E402
from app.github import attach_evidence, fetch_profile_bundle, parse_username  # noqa: E402
from app.jd import heuristic_requirements  # noqa: E402
from app.rank import global_gaps, leave_off_projects, rank_projects, resume_worthy  # noqa: E402


async def main() -> int:
    username = sys.argv[1] if len(sys.argv) > 1 else "Ishan-5"
    jd_path = Path("D:/elipai.txt")
    jd = jd_path.read_text(encoding="utf-8") if jd_path.exists() else (
        "Requirements\nBuild RAG pipelines, LLM evals, embeddings and vector search in Python.\n"
    )

    username = parse_username(username)
    profile, repos, skipped = await fetch_profile_bundle(username)
    print(f"=== {profile.username}: {profile.public_repos} public repos ===")
    print(f"usable: {len(repos)}   skipped: {len(skipped)}")

    print("\n--- skipped (with reason) ---")
    for item in skipped:
        print(f"  SKIP {item.name:<40} {item.reason}")

    analyzed = repos[: settings.max_analyze]
    overflow = repos[settings.max_analyze :]
    await attach_evidence(username, analyzed)
    cards = build_cards(analyzed)
    print(f"\nanalyzed: {len(cards)}   beyond cap: {len(overflow)}")
    for repo in overflow:
        print(f"  CAP  {repo.name:<40} not scored (raise MAX_ANALYZE)")

    req = heuristic_requirements(jd)
    print(f"\n=== JD requirements (heuristic) ===\nmust: {req.must_have}\nnice: {req.nice_to_have}")

    print(f"\n=== extracted stack per repo ({len(cards)}) ===")
    for card in cards:
        flag = " [needs README]" if card.needs_readme else ""
        print(f"  {card.name:<40}{flag} stack={card.stack}")
        for line in card.evidence[:4]:
            print(f"      evidence: {line}")

    ranked = rank_projects(cards, req)
    by_name = {c.name: c for c in cards}
    shortlist = [p for p in ranked if resume_worthy(by_name[p.name], p)][: settings.max_repos]
    displayed = {p.name for p in shortlist}
    for index, project in enumerate(shortlist, start=1):
        project.rank = index

    print(f"\n=== displayed shortlist ({len(shortlist)}) ===")
    for project in shortlist:
        card = by_name[project.name]
        print(f"\n#{project.rank:<2} {project.name}  score={project.score}  skills={project.breakdown.skills}")
        print(f"    matched: {project.matched}")
        print(f"    missing: {project.missing}")
        bullets = template_bullets(card, project.matched)
        if not bullets:
            print("    bullets: (none - evidence too thin for a draft)")
        for bullet in bullets:
            print(f"      - {bullet}")

    print(f"\n=== leave off ({len(leave_off_projects(ranked, cards, displayed))}) ===")
    for item in leave_off_projects(ranked, cards, displayed):
        print(f"  LEAVE {item.name:<40} score={item.score}  {item.reason}")

    print("\n=== gaps ===")
    for gap in global_gaps(ranked, req):
        print("  -", gap)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
