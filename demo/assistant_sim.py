"""Simulated assistant demo - deterministic, no LLM.

This walks the exact flow an agent would use, in-process:

1. paste a public GitHub profile (or one repo);
2. list structured project cards;
3. draft a resume bullet with a deliberately wrong number;
4. ``verify_claims`` returns ``contradicted`` with the README quote;
5. the corrected bullet, taken from the README-backed fact, passes.

Run from the repo root:

    python demo/assistant_sim.py                          # profile mode (octocat)
    python demo/assistant_sim.py --github karpathy        # profile mode
    python demo/assistant_sim.py --github karpathy --repo nanoGPT   # live repo mode
    python demo/assistant_sim.py --fixture                # offline, no network

``--repo`` fetches one repository and uses the first README number that can be
both contradicted when altered and supported when quoted verbatim. If that repo
has no such number it exits with a clear message instead of pretending.

``--fixture`` uses a built-in README so the demo works offline and in tests.

Only public repositories are read. Nothing is written to GitHub and no text is
generated: the corrected bullet is the README-backed evidence fact itself.
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.claims import verify_claim  # noqa: E402
from app.extract import build_cards, extract_evidence_facts  # noqa: E402
from app.github import (  # noqa: E402
    GithubError,
    fetch_dependency_files,
    fetch_head_sha,
    fetch_languages,
    fetch_readme,
    fetch_repo_meta,
    parse_username,
)
from app.models import Claim, ProjectCard  # noqa: E402
from app.service import analyze_github, verify_claims_for_profile  # noqa: E402

_NUMBER = re.compile(r"(?<![\w@])-?\d[\d,]*(?:\.\d+)?")

FIXTURE_README = """# Demo retrieval service

## Results

Built a retrieval service that cut p95 latency by 62% under load.
"""


def _format_like(raw: str, value: float) -> str:
    if "." in raw:
        decimals = len(raw.split(".")[1])
        text = f"{value:.{decimals}f}"
    else:
        text = str(int(round(value)))
    if "," in raw:
        whole, _, fraction = text.partition(".")
        text = f"{int(whole):,}" + (f".{fraction}" if fraction else "")
    return text


def _wrong_variants(raw: str) -> list[str]:
    value = float(raw.replace(",", ""))
    candidates = [
        value * 2 + 7,
        value + 10,
        value * 3,
        value + 100,
        max(1.0, value - 5),
    ]
    seen: list[str] = []
    for candidate in candidates:
        text = _format_like(raw, candidate)
        if text != raw and text not in seen:
            seen.append(text)
    return seen


def _drafts(text: str) -> list[tuple[str, str]]:
    """Return ``(wrong_bullet, corrected_bullet)`` variants for a numeric fact."""
    match = _NUMBER.search(text)
    if not match:
        return []
    # Keep enough surrounding words for the verifier's metric/word overlap.
    start = max(0, match.start() - 110)
    end = min(len(text), match.end() + 110)
    corrected = text[start:end].strip()
    local = _NUMBER.search(corrected)
    if local is None:
        return []
    drafts: list[tuple[str, str]] = []
    for wrong in _wrong_variants(local.group(0)):
        bullet = corrected[: local.start()] + wrong + corrected[local.end() :]
        drafts.append((bullet, corrected))
    return drafts


def _numeric_texts(card: ProjectCard):
    """Yield README-backed numeric sentences: facts first, then raw lines."""
    seen: set[str] = set()
    for fact in card.evidence_facts:
        if fact.fact not in seen:
            seen.add(fact.fact)
            yield fact.fact
    for raw in card.readme.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "```", "~~~", "|", "![", "http")):
            continue
        line = re.sub(r"^[-*+\d.)\s]+", "", line)
        line = re.sub(r"[*_`>\[\]()]", " ", line)
        line = " ".join(line.split())
        line = re.sub(r"\s+([,.;:!?])", r"\1", line)
        if not (24 <= len(line) <= 240) or not _NUMBER.search(line):
            continue
        if any(marker in line.lower() for marker in ("pip install", "npm install", "git clone")):
            continue
        if line not in seen:
            seen.add(line)
            yield line


def _candidate(cards: list[ProjectCard]) -> tuple[ProjectCard, str, str] | None:
    for card in cards:
        for text in _numeric_texts(card):
            for wrong, corrected in _drafts(text):
                if verify_claim(wrong, card).verdict != "contradicted":
                    continue
                if verify_claim(corrected, card).verdict != "supported":
                    continue
                return card, wrong, corrected
    return None


def _fixture_card() -> ProjectCard:
    return ProjectCard(
        name="demo-service",
        url="https://github.com/example/demo-service",
        readme=FIXTURE_README,
        evidence_facts=extract_evidence_facts(FIXTURE_README),
    )


async def _card_for_repo(github: str, repo: str) -> ProjectCard:
    """Fetch exactly one public repo and turn it into the same card the API uses."""
    owner = parse_username(github)
    meta = await fetch_repo_meta(owner, repo)
    if meta.fork or meta.archived or meta.empty:
        raise GithubError(
            f"{meta.name} is skipped by the main flow (fork, archived or empty repo).",
            "repo_skipped",
        )
    readme, path = await fetch_readme(owner, repo, meta.default_branch)
    meta.readme = readme
    meta.readme_path = path
    meta.dependency_files = await fetch_dependency_files(
        owner, repo, meta.default_branch
    )
    meta.languages = await fetch_languages(owner, repo)
    meta.head_sha = await fetch_head_sha(owner, repo, meta.default_branch)
    cards = build_cards([meta])
    return cards[0]


def _quote(verdict) -> str:
    for span in verdict.evidence_spans:
        if span.source == "readme":
            return span.text
    return verdict.evidence_spans[0].text if verdict.evidence_spans else ""


def _report(
    card: ProjectCard, wrong: str, corrected: str, before, after
) -> int:
    print(f"\n2. Assistant drafts a bullet for {card.name}:")
    print(f'   "{wrong}"')

    print("\n3. verify_claims on the draft:")
    print(f"   verdict: {before.verdict}")
    print(f"   reason:  {before.reason}")
    quote = _quote(before)
    if quote:
        print(f'   README:  "{quote}"')

    print("\n4. Assistant replaces the number with the README-backed fact:")
    print(f'   "{corrected}"')

    print("\n5. verify_claims on the corrected bullet:")
    print(f"   verdict: {after.verdict}")
    print(f"   reason:  {after.reason}")
    quote = _quote(after)
    if quote:
        print(f'   README:  "{quote}"')

    ok = before.verdict == "contradicted" and after.verdict == "supported"
    print(
        "\nPASS: wrong number contradicted, corrected bullet supported."
        if ok
        else "\nFAIL: unexpected verdicts."
    )
    return 0 if ok else 1


def _no_numeric_fact(where: str) -> int:
    print(
        f"\nNo README-backed number in {where} could be both contradicted when altered\n"
        "and supported when quoted verbatim, so there is nothing honest to show.\n"
        "Try a repo whose README states a metric, or run with --fixture."
    )
    return 2


async def _run_fixture() -> int:
    print("Simulated assistant - deterministic, no LLM")
    print("Input: built-in fixture (no network)\n")
    card = _fixture_card()
    print(f"1. get_github_projects -> {card.name}, 1 project card")
    for fact in card.evidence_facts:
        print(f"   - evidence fact: {fact.fact}")
    found = _candidate([card])
    if found is None:
        return _no_numeric_fact("the fixture")
    card, wrong, corrected = found
    before = verify_claim(wrong, card)
    after = verify_claim(corrected, card)
    return _report(card, wrong, corrected, before, after)


async def _run_repo(github: str, repo: str) -> int:
    print("Simulated assistant - deterministic, no LLM")
    print(f"Input: {github}/{repo} (live repo mode)\n")
    try:
        card = await _card_for_repo(github, repo)
    except GithubError as exc:
        print(f"GitHub error ({exc.code}): {exc}")
        return 1
    if not card.readme.strip():
        print(f"\n{repo} has no README, so there is nothing to quote.")
        return 2

    print(f"1. get_github_projects -> {github}/{card.name}, 1 project card")
    print(f"   - README: {card.readme_path or 'unknown'} ({len(card.readme)} chars)")
    print(f"   - {len(card.evidence_facts)} evidence facts")
    found = _candidate([card])
    if found is None:
        return _no_numeric_fact(f"{github}/{card.name}")
    card, wrong, corrected = found
    before = verify_claim(wrong, card)
    after = verify_claim(corrected, card)
    return _report(card, wrong, corrected, before, after)


async def _run_profile(github: str) -> int:
    print("Simulated assistant - deterministic, no LLM")
    print(f"Input: {github}\n")
    try:
        profile, cards = await analyze_github(github)
    except GithubError as exc:
        print(f"GitHub error ({exc.code}): {exc}")
        return 1

    print(f"1. get_github_projects -> @{profile.username}, {len(cards)} project cards")
    for card in cards[:5]:
        facts = len(card.evidence_facts)
        print(f"   - {card.name:<28} {facts} evidence fact{'s' if facts != 1 else ''}")

    found = _candidate(cards)
    if found is None:
        return _no_numeric_fact(f"@{profile.username}")

    card, wrong, corrected = found
    report = await verify_claims_for_profile(
        github,
        [
            Claim(text=wrong, repo=card.name),
            Claim(text=corrected, repo=card.name),
        ],
    )
    before, after = report.claims
    return _report(card, wrong, corrected, before, after)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("github_positional", nargs="?", help="GitHub user")
    parser.add_argument("--github", help="GitHub user (overrides positional)")
    parser.add_argument("--repo", help="one public repo: live repo mode")
    parser.add_argument(
        "--fixture",
        action="store_true",
        help="offline demo with a built-in README (no network)",
    )
    args = parser.parse_args(argv)

    if args.fixture and args.repo:
        parser.error("--fixture and --repo cannot be combined")
    if args.fixture:
        return asyncio.run(_run_fixture())

    github = args.github or args.github_positional or "octocat"
    if args.repo:
        return asyncio.run(_run_repo(github, args.repo))
    return asyncio.run(_run_profile(github))


if __name__ == "__main__":
    raise SystemExit(main())
