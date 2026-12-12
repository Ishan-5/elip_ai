"""The simulated assistant demo must contradict a wrong number and pass the fix."""
from __future__ import annotations

import asyncio
import sys

from app.claims import verify_claim
from app.extract import extract_evidence_facts
from app.models import ClaimMeta, ClaimReport, GithubProfile, ProjectCard
from demo import assistant_sim

README = (
    "Built a retrieval service that cut p95 latency by 62% under load.\n\n"
    "Scaled the pipeline to 10,000 daily users with 99.9% uptime.\n"
)


def _card() -> ProjectCard:
    return ProjectCard(
        name="demo",
        url="https://github.com/example/demo",
        readme=README,
        evidence_facts=extract_evidence_facts(README),
    )


def test_demo_finds_a_wrong_number_that_is_contradicted():
    card = _card()
    found = assistant_sim._candidate([card])
    assert found is not None
    _, wrong, corrected = found
    assert verify_claim(wrong, card).verdict == "contradicted"
    assert verify_claim(corrected, card).verdict == "supported"


def test_demo_end_to_end_prints_both_verdicts(monkeypatch, capsys):
    card = _card()

    async def fake_analyze(github):
        return (
            GithubProfile(username=github, html_url=f"https://github.com/{github}"),
            [card],
        )

    async def fake_verify(github, claims):
        return ClaimReport(
            profile=GithubProfile(
                username=github, html_url=f"https://github.com/{github}"
            ),
            claims=[verify_claim(claim.text, card) for claim in claims],
            meta=ClaimMeta(repos_analyzed=1),
        )

    monkeypatch.setattr(assistant_sim, "analyze_github", fake_analyze)
    monkeypatch.setattr(assistant_sim, "verify_claims_for_profile", fake_verify)
    monkeypatch.setattr(sys, "argv", ["assistant_sim.py", "example"])

    code = asyncio.run(assistant_sim.main())
    output = capsys.readouterr().out
    assert code == 0
    assert "contradicted" in output
    assert "supported" in output
    assert "PASS" in output
    assert "62%" in output
