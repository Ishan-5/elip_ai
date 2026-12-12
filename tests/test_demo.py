"""The simulated assistant demo must contradict a wrong number and pass the fix."""
from __future__ import annotations

import sys

from app.claims import verify_claim
from app.extract import extract_evidence_facts
from app.models import ClaimMeta, ClaimReport, GithubProfile, ProjectCard
from demo import assistant_sim

README = (
    "Built a retrieval service that cut p95 latency by 62% under load.\n\n"
    "Scaled the pipeline to 10,000 daily users with 99.9% uptime.\n"
)

# nanochat-style setup prose: the only sentence with a number is an instruction
# ("~1.5 hours to run"), not something the project achieved.
SETUP_README = """# nanochat

## Setup

Clone the repo and install the dependencies.

```bash
uv sync
```

You may wish to do so in a screen session as this will take ~1.5 hours to run.
Once it's done, you can talk to your model over the CLI.
Make sure again that your local uv virtual environment is active.
"""


def _card(name: str = "demo") -> ProjectCard:
    return ProjectCard(
        name=name,
        url=f"https://github.com/example/{name}",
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


def test_demo_rejects_setup_prose_that_contains_a_number():
    card = ProjectCard(
        name="nanochat-style",
        url="https://github.com/example/nanochat-style",
        readme=SETUP_README,
        evidence_facts=extract_evidence_facts(SETUP_README),
    )
    assert list(assistant_sim._sentences(card.readme)) == []
    assert assistant_sim._candidate([card]) is None


def test_demo_accepts_a_complete_metric_sentence():
    card = _card()
    found = assistant_sim._candidate([card])
    assert found is not None
    _, wrong, corrected = found
    assert corrected == "Built a retrieval service that cut p95 latency by 62% under load."
    assert corrected.endswith(".")
    assert len(corrected) <= 140
    assert verify_claim(wrong, card).verdict == "contradicted"
    assert verify_claim(corrected, card).verdict == "supported"


def test_demo_never_emits_a_truncated_sentence():
    long_sentence = (
        "Built a retrieval service that cut p95 latency by 62% under load across "
        "ten thousand daily users and every region while keeping the index warm "
        "and the rollout gradual"
    )
    card = ProjectCard(
        name="long",
        url="https://github.com/example/long",
        readme=long_sentence,
        evidence_facts=extract_evidence_facts(long_sentence),
    )
    assert len(long_sentence) > 140
    assert assistant_sim._candidate([card]) is None


def test_demo_profile_mode_prints_both_verdicts(monkeypatch, capsys):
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

    code = assistant_sim.main()
    output = capsys.readouterr().out
    assert code == 0
    assert "contradicted" in output
    assert "supported" in output
    assert "PASS" in output
    assert "62%" in output


def test_demo_fixture_mode_needs_no_network(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["assistant_sim.py", "--fixture"])
    code = assistant_sim.main()
    output = capsys.readouterr().out
    assert code == 0
    assert "built-in fixture" in output
    assert "contradicted" in output
    assert "supported" in output
    assert "PASS" in output


def test_demo_repo_mode_uses_the_requested_repo(monkeypatch, capsys):
    card = _card("nanoGPT")

    async def fake_card_for_repo(github, repo):
        assert (github, repo) == ("karpathy", "nanoGPT")
        return card

    monkeypatch.setattr(assistant_sim, "_card_for_repo", fake_card_for_repo)
    monkeypatch.setattr(
        sys,
        "argv",
        ["assistant_sim.py", "--github", "karpathy", "--repo", "nanoGPT"],
    )

    code = assistant_sim.main()
    output = capsys.readouterr().out
    assert code == 0
    assert "karpathy/nanoGPT" in output
    assert "contradicted" in output
    assert "supported" in output
    assert "PASS" in output


def test_demo_repo_mode_fails_clearly_without_a_numeric_fact(
    monkeypatch, capsys
):
    card = ProjectCard(
        name="docs-only",
        url="https://github.com/example/docs-only",
        readme="# Docs only\n\nThis repository contains documentation.\n",
        evidence_facts=[],
    )

    async def fake_card_for_repo(github, repo):
        return card

    monkeypatch.setattr(assistant_sim, "_card_for_repo", fake_card_for_repo)
    monkeypatch.setattr(
        sys,
        "argv",
        ["assistant_sim.py", "--github", "example", "--repo", "docs-only"],
    )

    code = assistant_sim.main()
    output = capsys.readouterr().out
    assert code == 2
    assert "No README-backed number" in output
    assert "--fixture" in output
