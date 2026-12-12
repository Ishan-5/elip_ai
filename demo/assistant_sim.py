"""Simulated assistant demo - deterministic, no LLM.

This walks the exact flow an agent would use, in-process:

1. paste a public GitHub profile;
2. list structured project cards;
3. draft a resume bullet with a deliberately wrong number;
4. ``verify_claims`` returns ``contradicted`` with the README quote;
5. the corrected bullet, taken from the evidence fact, passes.

Run from the repo root:

    python demo/assistant_sim.py                 # karpathy
    python demo/assistant_sim.py <github-user>

Only public repositories are read. Nothing is written to GitHub and no text is
generated: the corrected bullet is the README-backed evidence fact itself.
"""
from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.claims import verify_claim  # noqa: E402
from app.github import GithubError  # noqa: E402
from app.models import Claim, ProjectCard  # noqa: E402
from app.service import analyze_github, verify_claims_for_profile  # noqa: E402

_NUMBER = re.compile(r"(?<![\w@])-?\d[\d,]*(?:\.\d+)?")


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


def _quote(verdict) -> str:
    for span in verdict.evidence_spans:
        if span.source == "readme":
            return span.text
    return verdict.evidence_spans[0].text if verdict.evidence_spans else ""


async def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    github = sys.argv[1] if len(sys.argv) > 1 else "karpathy"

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
        print("\nNo README-backed numeric fact was both contradicted when altered and")
        print("supported when quoted verbatim. Try another profile with numeric READMEs.")
        return 2

    card, wrong, corrected = found
    print(f"\n2. Assistant drafts a bullet for {card.name}:")
    print(f'   "{wrong}"')

    report = await verify_claims_for_profile(
        github,
        [
            Claim(text=wrong, repo=card.name),
            Claim(text=corrected, repo=card.name),
        ],
    )
    before, after = report.claims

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
    print("\nPASS: wrong number contradicted, corrected bullet supported." if ok else "\nFAIL: unexpected verdicts.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
