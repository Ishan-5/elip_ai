"""API-boundary tests: personal input is validated before any GitHub call."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import main
from app.github import GithubError

client = TestClient(main.app)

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
