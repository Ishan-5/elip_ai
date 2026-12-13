"""API-boundary tests: personal input is validated before any GitHub call."""
from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from app import main
from app.config import settings
from app.github import GithubError, Repo
from app.text import canonicalize_readme_meta
from app.models import EvidenceChunk, ProjectEvidence

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def _reset_rate_limit(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "")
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
    response = client.post("/v1/rank", json=payload)
    assert response.status_code == 422
    assert "500" in response.text


def test_overlong_resume_title_is_422_before_github(monkeypatch):
    monkeypatch.setattr(main, "rank_for_jd", _no_github)
    payload = {
        "github": "octocat",
        "jd": JD,
        "resume_projects": [{"title": "x" * 201}],
    }
    assert client.post("/v1/rank", json=payload).status_code == 422


def test_too_many_resume_projects_is_422_before_github(monkeypatch):
    monkeypatch.setattr(main, "rank_for_jd", _no_github)
    payload = {
        "github": "octocat",
        "jd": JD,
        "resume_projects": [{"title": f"P{i}"} for i in range(51)],
    }
    assert client.post("/v1/rank", json=payload).status_code == 422


def test_overlong_claim_is_422_before_github(monkeypatch):
    monkeypatch.setattr(main, "verify_claims_for_profile", _no_github)
    payload = {"github": "octocat", "claims": [{"text": "x" * 1001}]}
    response = client.post("/v1/verify-claims", json=payload)
    assert response.status_code == 422
    assert "1000" in response.text


def test_too_many_claims_is_422_before_github(monkeypatch):
    monkeypatch.setattr(main, "verify_claims_for_profile", _no_github)
    payload = {"github": "octocat", "claims": [{"text": f"claim {i}"} for i in range(51)]}
    assert client.post("/v1/verify-claims", json=payload).status_code == 422


def test_empty_claim_list_is_422():
    response = client.post("/v1/verify-claims", json={"github": "octocat", "claims": []})
    assert response.status_code == 422


def test_missing_token_maps_to_a_clear_429(monkeypatch):
    async def missing_token(*args, **kwargs):
        raise GithubError(
            "Without GITHUB_TOKEN the API allows 60 requests/hour; add GITHUB_TOKEN.",
            "github_token_required",
        )

    monkeypatch.setattr(main, "rank_for_jd", missing_token)
    response = client.post("/v1/rank", json={"github": "octocat", "jd": JD})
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
    response = client.post("/v1/rank", json={"github": "octocat", "jd": JD})
    assert response.status_code == 429
    assert response.headers["retry-after"] == "30"
    body = response.json()
    assert body["code"] == "github_rate_limited"
    assert body["retry_after"] == 30
    assert body["retryable"] is True


def test_evidence_endpoint_is_available_on_v1(monkeypatch):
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
    response = client.post("/v1/evidence", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["chunks"][0]["span"] == "retrieval service"
    assert body["untrusted_text"] is True


def test_readme_endpoint_returns_the_full_canonical_readme(monkeypatch):
    from app.models import RepoReadme

    async def fake_readme(github, repo):
        return RepoReadme(
            repo=repo,
            url=f"https://github.com/{github}/{repo}",
            default_branch="main",
            readme_path="README.md",
            readme="# Demo\n\nRetrieval with citations.\n",
            readme_chars=32,
            readme_original_chars=32,
        )

    monkeypatch.setattr(main, "get_repo_readme", fake_readme)
    response = client.get("/v1/readme", params={"github": "octocat", "repo": "demo"})
    assert response.status_code == 200
    body = response.json()
    assert body["readme"].startswith("# Demo")
    assert body["readme_path"] == "README.md"
    assert body["default_branch"] == "main"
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


def test_legacy_api_alias_routes_are_gone():
    assert client.get("/api/health").status_code == 404
    assert client.post("/api/rank", json={"github": "octocat", "jd": JD}).status_code == 404
    assert client.post("/api/evidence", json={"github": "octocat", "repo": "x", "query": "y"}).status_code == 404


def test_projects_endpoint_returns_cards(monkeypatch):
    from app.models import GithubProfile, ProjectCard

    async def fake_analyze(github):
        return (
            GithubProfile(
                username=github,
                html_url=f"https://github.com/{github}",
                public_repos=1,
            ),
            [
                ProjectCard(name="demo", url=f"https://github.com/{github}/demo"),
                ProjectCard(name="extra", url=f"https://github.com/{github}/extra"),
            ],
        )

    monkeypatch.setattr(main, "analyze_github", fake_analyze)
    response = client.get("/v1/projects", params={"github": "octocat", "limit": 1})
    assert response.status_code == 200
    body = response.json()
    assert body["profile"]["username"] == "octocat"
    assert [p["name"] for p in body["projects"]] == ["demo"]


def test_review_endpoint_returns_one_project_review(monkeypatch):
    from app.models import ResumeProjectReview

    seen = {}

    async def fake_review(github, project, jd=None):
        seen["github"] = github
        seen["title"] = project.title
        seen["jd"] = jd
        return ResumeProjectReview(
            github=github,
            repo="demo",
            matched=True,
            bullets=[],
            reason="ok",
        )

    monkeypatch.setattr(main, "review_resume_project", fake_review)
    response = client.post(
        "/v1/review",
        json={
            "github": "octocat",
            "resume_project": {"title": "Demo", "bullets": ["Built a retrieval service"]},
            "jd": "Python and retrieval",
        },
    )
    assert response.status_code == 200
    assert response.json()["repo"] == "demo"
    assert seen == {"github": "octocat", "title": "Demo", "jd": "Python and retrieval"}


def test_review_rejects_overlong_bullet_before_github(monkeypatch):
    monkeypatch.setattr(main, "review_resume_project", _no_github)
    response = client.post(
        "/v1/review",
        json={
            "github": "octocat",
            "resume_project": {"title": "Demo", "bullets": ["x" * 501]},
        },
    )
    assert response.status_code == 422
    assert "500" in response.text


def test_review_rejects_overlong_jd(monkeypatch):
    monkeypatch.setattr(main, "review_resume_project", _no_github)
    response = client.post(
        "/v1/review",
        json={
            "github": "octocat",
            "resume_project": {"title": "Demo", "bullets": []},
            "jd": "x" * 20_001,
        },
    )
    assert response.status_code == 413


def _fake_projects(github):
    from app.models import GithubProfile, ProjectCard

    async def fake_analyze(username):
        return (
            GithubProfile(
                username=username,
                html_url=f"https://github.com/{username}",
            ),
            [ProjectCard(name="demo", url=f"https://github.com/{username}/demo")],
        )

    return fake_analyze


def test_api_key_is_optional_but_enforced_when_configured(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "s3cret")
    monkeypatch.setattr(main, "analyze_github", _fake_projects("octocat"))

    response = client.get("/v1/projects", params={"github": "octocat"})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["code"] == "unauthorized"

    response = client.get(
        "/v1/projects",
        params={"github": "octocat"},
        headers={"Authorization": "Bearer wrong"},
    )
    assert response.status_code == 401

    response = client.get(
        "/v1/projects",
        params={"github": "octocat"},
        headers={"Authorization": "Bearer s3cret"},
    )
    assert response.status_code == 200
    assert response.json()["projects"][0]["name"] == "demo"

    response = client.get(
        "/v1/projects",
        params={"github": "octocat"},
        headers={"X-API-Key": "s3cret"},
    )
    assert response.status_code == 200


def test_health_and_discovery_stay_open_when_api_key_is_configured(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "s3cret")
    assert client.get("/v1/health").status_code == 200
    assert client.get("/llms.txt").status_code == 200


def test_mcp_requires_the_same_api_key(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "s3cret")
    response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


def test_per_ip_rate_limit_returns_machine_readable_json(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_min", 1)
    monkeypatch.setattr(settings, "rate_limit_per_day", 100)
    monkeypatch.setattr(main, "analyze_github", _fake_projects("octocat"))

    assert client.get("/v1/projects", params={"github": "octocat"}).status_code == 200
    response = client.get("/v1/projects", params={"github": "octocat"})
    assert response.status_code == 429
    body = response.json()
    assert body["code"] == "rate_limited"
    assert body["retry_after"] == int(response.headers["retry-after"])
    assert body["retry_after"] >= 1
    assert body["retryable"] is True


def test_per_key_rate_limit_applies_across_ips(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "s3cret")
    monkeypatch.setattr(settings, "trust_proxy", True)
    monkeypatch.setattr(settings, "rate_limit_per_min", 1)
    monkeypatch.setattr(settings, "rate_limit_per_day", 100)
    monkeypatch.setattr(main, "analyze_github", _fake_projects("octocat"))

    headers = {"Authorization": "Bearer s3cret", "X-Forwarded-For": "203.0.113.10"}
    assert client.get("/v1/projects", params={"github": "octocat"}, headers=headers).status_code == 200

    # Different IP, same key: the per-key bucket still applies.
    headers["X-Forwarded-For"] = "203.0.113.11"
    response = client.get("/v1/projects", params={"github": "octocat"}, headers=headers)
    assert response.status_code == 429
    assert response.json()["code"] == "rate_limited"


def test_discovery_lists_six_tools_with_three_primary():
    names = [
        "get_github_projects",
        "get_project_evidence",
        "get_repo_readme",
        "verify_claims",
        "rank_projects_for_jd",
        "review_resume_project",
    ]
    card = client.get("/.well-known/mcp/server-card.json").json()
    assert [tool["name"] for tool in card["tools"]] == names
    primary = {tool["name"] for tool in card["tools"] if tool["primary"]}
    assert primary == {
        "get_github_projects",
        "get_project_evidence",
        "get_repo_readme",
    }
    assert card["transport"]["url"] == "/mcp"

    body = client.get("/llms.txt").text
    for name in names:
        assert name in body
    assert "Three primary tools" in body
    assert "Three optional helpers" in body


def test_forwarded_for_is_trusted_only_when_trust_proxy_is_on(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_per_min", 1)
    monkeypatch.setattr(settings, "rate_limit_per_day", 100)
    monkeypatch.setattr(main, "analyze_github", _fake_projects("octocat"))
    params = {"github": "octocat"}

    # Off: X-Forwarded-For is ignored, so both requests use the socket address.
    monkeypatch.setattr(settings, "trust_proxy", False)
    first = client.get("/v1/projects", params=params, headers={"X-Forwarded-For": "203.0.113.10"})
    second = client.get("/v1/projects", params=params, headers={"X-Forwarded-For": "203.0.113.11"})
    assert first.status_code == 200
    assert second.status_code == 429

    # On: each forwarded client address gets its own bucket.
    main._hits.clear()
    main._day_hits.clear()
    monkeypatch.setattr(settings, "trust_proxy", True)
    first = client.get("/v1/projects", params=params, headers={"X-Forwarded-For": "203.0.113.10"})
    second = client.get("/v1/projects", params=params, headers={"X-Forwarded-For": "203.0.113.11"})
    assert first.status_code == 200
    assert second.status_code == 200
