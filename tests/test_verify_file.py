"""scripts/verify_file.py verifies bullets in memory and never prints them."""
from __future__ import annotations

import logging

from app import github, service
from app.extract import extract_evidence_facts
from app.github import GithubError
from app.models import ProjectCard
from scripts import verify_file

SENTINEL = "ZXQ-PERSONAL-7f3a-STOP"
README = "Built a retrieval service that cut p95 latency by 62% under load.\n"
SPAN = "Built a retrieval service that cut p95 latency by 62% under load"


def _card() -> ProjectCard:
    return ProjectCard(
        name="demo-service",
        url="https://github.com/example/demo-service",
        readme=README,
        evidence_facts=extract_evidence_facts(README),
    )


def _patch_card(monkeypatch) -> None:
    async def fake_analyze_repo(github_user, repo):
        assert (github_user, repo) == ("example", "demo-service")
        return _card()

    monkeypatch.setattr(verify_file, "analyze_repo", fake_analyze_repo)


def _write_bullets(tmp_path, text: str):
    path = tmp_path / "bullets.txt"
    path.write_text(text, encoding="utf-8")
    return path


def test_verify_file_prints_one_line_per_bullet(tmp_path, monkeypatch, capsys):
    _patch_card(monkeypatch)
    bullets = _write_bullets(
        tmp_path,
        "Built a retrieval service that cut p95 latency by 62% under load.\n"
        "\n"
        "# a comment is skipped\n"
        "Built a retrieval service that cut p95 latency by 131% under load.\n",
    )

    code = verify_file.main(
        ["--github", "example", "--repo", "demo-service", str(bullets)]
    )
    output = capsys.readouterr().out

    assert code == 0
    lines = [line for line in output.splitlines() if line[:1].isdigit()]
    assert len(lines) == 2
    assert lines[0].startswith("1. verdict=supported")
    assert "fault_type=" in lines[0]
    assert "parts=1" in lines[0]
    assert lines[1].startswith("2. verdict=contradicted")
    assert f'span="{SPAN}"' in lines[0]


def test_verify_file_never_prints_or_stores_bullet_text(
    tmp_path, monkeypatch, capsys, caplog
):
    _patch_card(monkeypatch)
    bullets = _write_bullets(
        tmp_path,
        f"{SENTINEL} cut p95 latency by 131% under load.\n",
    )
    before = sorted(path.name for path in tmp_path.iterdir())

    with caplog.at_level(logging.DEBUG):
        code = verify_file.main(
            ["--github", "example", "--repo", "demo-service", str(bullets)]
        )
    output = capsys.readouterr().out

    assert code == 0
    assert SENTINEL not in output
    assert SENTINEL not in caplog.text
    assert SENTINEL not in repr(github._cache)
    assert SENTINEL not in repr(service._response_cache)
    assert sorted(path.name for path in tmp_path.iterdir()) == before


def test_verify_file_reports_a_github_error(tmp_path, monkeypatch, capsys):
    async def fake_analyze_repo(github_user, repo):
        raise GithubError("Repository not found.", "repo_not_found")

    monkeypatch.setattr(verify_file, "analyze_repo", fake_analyze_repo)
    bullets = _write_bullets(tmp_path, "Some bullet with a number 42.\n")

    code = verify_file.main(
        ["--github", "example", "--repo", "missing", str(bullets)]
    )
    output = capsys.readouterr().out

    assert code == 1
    assert "GitHub error (repo_not_found)" in output


def test_verify_file_rejects_an_empty_file(tmp_path, capsys):
    bullets = _write_bullets(tmp_path, "\n# only a comment\n\n")

    code = verify_file.main(
        ["--github", "example", "--repo", "demo-service", str(bullets)]
    )
    output = capsys.readouterr().out

    assert code == 2
    assert "No bullets found" in output
