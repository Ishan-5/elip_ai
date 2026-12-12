"""Resume and claim text is personal data.

It must never reach the logs, the response cache or the filesystem. These tests
use a synthetic sentinel string instead of a real resume fixture.
"""
from __future__ import annotations

import asyncio
import builtins
import logging
import pathlib

from app import service
from app.extract import heuristic_card
from app.github import Profile, Repo
from app.models import Claim, ResumeProject

SENTINEL = "ZXQ-PERSONAL-7f3a-STOP"

README = """# demo-service

A small retrieval service that answers questions over a private corpus and
returns a citation for every answer.

- Hybrid retrieval over dense and sparse indexes
- Streaming answers with per-sentence citations
"""


def _repo() -> Repo:
    return Repo(
        name="demo-service",
        full_name="octocat/demo-service",
        url="https://github.com/octocat/demo-service",
        description="Retrieval service with citations",
        readme=README,
        dependency_files={"requirements.txt": "fastapi\n"},
    )


def _profile() -> Profile:
    return Profile(
        username="octocat",
        name="Octo Cat",
        bio="",
        avatar_url="",
        public_repos=1,
        followers=0,
        html_url="https://github.com/octocat",
    )


def _guard_disk_writes(monkeypatch) -> list[str]:
    """Record writes so a personal request cannot silently touch the disk."""
    writes: list[str] = []
    real_open = builtins.open

    def guarded_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in ("w", "a", "x", "+")):
            writes.append(str(file))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)

    real_write_text = pathlib.Path.write_text

    def guarded_write_text(self, *args, **kwargs):
        writes.append(str(self))
        return real_write_text(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "write_text", guarded_write_text)
    return writes


def test_resume_text_never_reaches_logs_cache_or_disk(monkeypatch, caplog):
    async def fake_fetch(username):
        return _profile(), [_repo()], []

    async def fake_attach(username, repos):
        return None

    monkeypatch.setattr(service, "fetch_profile_bundle", fake_fetch)
    monkeypatch.setattr(service, "attach_evidence", fake_attach)
    writes = _guard_disk_writes(monkeypatch)
    service.clear_response_cache()
    caplog.set_level(logging.DEBUG)

    resume = [
        ResumeProject(
            title=SENTINEL,
            repo=SENTINEL,
            bullets=[f"Built a retrieval service. {SENTINEL}"],
        )
    ]
    asyncio.run(
        service.rank_for_jd(
            "octocat",
            "We are hiring a Python engineer to own retrieval, evaluation and "
            "latency work on a production service.",
            resume_projects=resume,
        )
    )

    assert service._response_cache == {}, "personal requests must bypass the cache"
    assert SENTINEL not in caplog.text
    assert writes == []
    # Cache keys cover only the username and a hash of the JD.
    key = service._cache_key("octocat", f"some jd text {SENTINEL}")
    assert SENTINEL not in key
    assert "octocat" in key


def test_claim_text_never_reaches_logs_or_disk(monkeypatch, caplog):
    async def fake_analyze(github):
        return service._profile_model(_profile()), [heuristic_card(_repo())]

    monkeypatch.setattr(service, "analyze_github", fake_analyze)
    writes = _guard_disk_writes(monkeypatch)
    caplog.set_level(logging.DEBUG)

    report = asyncio.run(
        service.verify_claims_for_profile(
            "octocat",
            [Claim(text=SENTINEL, repo="demo-service")],
        )
    )

    assert report.claims[0].text == SENTINEL
    assert SENTINEL not in caplog.text
    assert writes == []
