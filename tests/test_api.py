"""API-boundary tests: personal input is validated before any GitHub call."""
from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from app import main
from app.github import GithubError, Repo
from app.text import canonicalize_readme_meta
from app.models import EvidenceChunk, ProjectEvidence

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def _reset_rate_limit():
    main._hits.clear()
    main._day_hits.clear()
    yield
    main._hits.clear()
    main._day_hits.clear()

JD = (
    "We are hiring a backend engineer to build retrieval services with Python, "
    "FastAPI and PostgreSQL. You will own evaluation and latency work."
)


def _no_github(*args, **kwargs):
    raise AssertionError("request validation must reject input before GitHub is called")


def test_overlong_resume_bullet_is_422_before_github(monkeypatch):
    monkeypatch.setattr(main, "rank_for_jd", _no_github)
    payload = {
        "github": "octocat",
        "jd": JD,
        "resume_projects": [{"title": "Demo", "bullets": ["x" * 501]}],
    }
    response = client.post("/api/rank", json=payload)
    assert response.status_code == 422
    assert "500" in response.text


def test_overlong_resume_title_is_422_before_github(monkeypatch):
    monkeypatch.setattr(main, "rank_for_jd", _no_github)
    payload = {
        "github": "octocat",
        "jd": JD,
        "resume_projects": [{"title": "x" * 201}],
    }
    assert client.post("/api/rank", json=payload).status_code == 422


def test_too_many_resume_projects_is_422_before_github(monkeypatch):
    monkeypatch.setattr(main, "rank_for_jd", _no_github)
    payload = {
        "github": "octocat",
        "jd": JD,
        "resume_projects": [{"title": f"P{i}"} for i in range(51)],
    }
    assert client.post("/api/rank", json=payload).status_code == 422


def test_overlong_claim_is_422_before_github(monkeypatch):
    monkeypatch.setattr(main, "verify_claims_for_profile", _no_github)
    payload = {"github": "octocat", "claims": [{"text": "x" * 1001}]}
    response = client.post("/api/verify-claims", json=payload)
    assert response.status_code == 422
    assert "1000" in response.text


def test_too_many_claims_is_422_before_github(monkeypatch):
    monkeypatch.setattr(main, "verify_claims_for_profile", _no_github)
    payload = {"github": "octocat", "claims": [{"text": f"claim {i}"} for i in range(51)]}
    assert client.post("/api/verify-claims", json=payload).status_code == 422


def test_empty_claim_list_is_422():
    response = client.post("/api/verify-claims", json={"github": "octocat", "claims": []})
    assert response.status_code == 422


def test_missing_token_maps_to_a_clear_429(monkeypatch):
    async def missing_token(*args, **kwargs):
        raise GithubError(
            "Without GITHUB_TOKEN the API allows 60 requests/hour; add GITHUB_TOKEN.",
            "github_token_required",
        )

    monkeypatch.setattr(main, "rank_for_jd", missing_token)
    response = client.post("/api/rank", json={"github": "octocat", "jd": JD})
    assert response.status_code == 429
    body = response.json()
    assert body["code"] == "github_token_required"
    assert "GITHUB_TOKEN" in body["detail"]


def test_rate_limit_maps_to_429_with_retry_after(monkeypatch):
    async def rate_limited(*args, **kwargs):
        raise GithubError(
            "GitHub API rate limit hit.",
            "github_rate_limited",
            retry_after=30,
        )

    monkeypatch.setattr(main, "rank_for_jd", rate_limited)
    response = client.post("/api/rank", json={"github": "octocat", "jd": JD})
    assert response.status_code == 429
    assert response.headers["retry-after"] == "30"
    body = response.json()
    assert body["code"] == "github_rate_limited"
    assert body["retry_after"] == 30
    assert body["retryable"] is True


def test_evidence_endpoint_is_available_on_v1_and_api(monkeypatch):
    async def fake_evidence(github, repo, query, k, sources):
        return ProjectEvidence(
            repo=repo,
            url=f"https://github.com/{github}/{repo}",
            readme_path="README.md",
            readme_chars=40,
            chunks=[
                EvidenceChunk(
                    source="readme",
                    heading_path="Demo",
                    span="retrieval service",
                    start=2,
                    end=19,
                )
            ],
        )

    monkeypatch.setattr(main, "get_project_evidence", fake_evidence)
    payload = {"github": "octocat", "repo": "demo", "query": "retrieval"}
    for path in ("/v1/evidence", "/api/evidence"):
        response = client.post(path, json=payload)
        assert response.status_code == 200
        body = response.json()
        assert body["chunks"][0]["span"] == "retrieval service"
        assert body["untrusted_text"] is True


def test_missing_repo_maps_to_404(monkeypatch):
    async def missing(*args, **kwargs):
        raise GithubError("Repository not found.", "repo_not_found")

    monkeypatch.setattr(main, "get_project_evidence", missing)
    response = client.post(
        "/v1/evidence",
        json={"github": "octocat", "repo": "gone", "query": "x"},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "repo_not_found"


def test_evidence_spans_are_verbatim_over_http(monkeypatch):
    from app import evidence

    readme = "# Demo\n\nRetrieval\twith  tabs and\nnewlines.\n\n- decision logs\n"

    async def fake_meta(owner, repo):
        return Repo(
            name=repo,
            full_name=f"{owner}/{repo}",
            url=f"https://github.com/{owner}/{repo}",
            default_branch="main",
        )

    async def fake_readme(owner, repo, branch):
        return readme, "README.md"

    monkeypatch.setattr(evidence, "fetch_repo_meta", fake_meta)
    monkeypatch.setattr(evidence, "fetch_readme", fake_readme)

    async def real_evidence(github, repo, query, k, sources):
        return await evidence.get_project_evidence(github, repo, query, k, sources)

    monkeypatch.setattr(main, "get_project_evidence", real_evidence)
    response = client.post(
        "/v1/evidence",
        json={
            "github": "octocat",
            "repo": "demo",
            "query": "retrieval tabs newlines",
        },
    )
    assert response.status_code == 200
    canonical = canonicalize_readme_meta(readme).text
    chunks = response.json()["chunks"]
    assert chunks
    for chunk in chunks:
        assert canonical[chunk["start"] : chunk["end"]] == chunk["span"]
    assert any("\t" in chunk["span"] or "\n" in chunk["span"] for chunk in chunks)
