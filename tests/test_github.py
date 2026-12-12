"""Ingestion tests: README discovery, branch pinning, allowlist, pagination, counts.

All requests are served by an httpx.MockTransport. Nothing here touches GitHub.
"""
from __future__ import annotations

import asyncio
import base64

import httpx
import pytest

from app import github, service
from app.config import settings
from app.github import GithubError, Repo


def _run(coro):
    return asyncio.run(coro)


def _use_transport(monkeypatch, handler):
    github.clear_cache()
    monkeypatch.setattr(github, "_transport", httpx.MockTransport(handler))


def _repo_item(name: str, **overrides) -> dict:
    item = {
        "name": name,
        "full_name": f"octocat/{name}",
        "html_url": f"https://github.com/octocat/{name}",
        "description": "",
        "homepage": "",
        "language": "Python",
        "topics": [],
        "stargazers_count": 1,
        "forks_count": 0,
        "size": 10,
        "fork": False,
        "archived": False,
        "pushed_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
        "default_branch": "main",
    }
    item.update(overrides)
    return item


def _profile_json() -> dict:
    return {
        "login": "octocat",
        "name": "Octo Cat",
        "bio": "",
        "avatar_url": "",
        "public_repos": 1,
        "followers": 0,
        "html_url": "https://github.com/octocat",
    }


def test_readme_endpoint_resolves_name_variants(monkeypatch):
    """The API, not a hardcoded filename, decides which README exists."""

    def run(name: str, path: str) -> None:
        body = f"# body from {name}\n"
        encoded = base64.b64encode(body.encode("utf-8")).decode("ascii")

        async def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.host == "api.github.com"
            assert request.url.path == "/repos/octocat/demo/readme"
            assert request.url.params.get("ref") == "main"
            return httpx.Response(
                200,
                json={"name": name.rsplit("/", 1)[-1], "path": path, "content": encoded},
            )

        _use_transport(monkeypatch, handler)
        text, found = _run(github.fetch_readme("octocat", "demo", "main"))
        assert text == body
        assert found == name.rsplit("/", 1)[-1]
        github.clear_cache()

    for name, path in [
        ("README.md", "README.md"),
        ("readme.rst", "readme.rst"),
        ("README.markdown", "README.markdown"),
        ("docs/readme.rst", "docs/readme.rst"),
    ]:
        run(name, path)


def test_readme_raw_response_keeps_disposition_filename(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/octocat/demo/readme"
        return httpx.Response(
            200,
            text="# raw body\n",
            headers={
                "content-type": "text/plain; charset=utf-8",
                "content-disposition": 'attachment; filename="readme.rst"',
            },
        )

    _use_transport(monkeypatch, handler)
    text, path = _run(github.fetch_readme("octocat", "demo", "trunk"))
    assert text == "# raw body\n"
    assert path == "readme.rst"


def test_readme_raw_media_type_is_not_parsed_as_json(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="# raw media\n",
            headers={"content-type": "application/vnd.github.raw+json; charset=utf-8"},
        )

    _use_transport(monkeypatch, handler)
    text, path = _run(github.fetch_readme("octocat", "demo", "main"))
    assert text == "# raw media\n"
    assert path == ""


def test_readme_without_inline_content_falls_back_to_download_url(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(
                200,
                json={
                    "name": "README.md",
                    "path": "README.md",
                    "content": "",
                    "download_url": "https://raw.githubusercontent.com/octocat/demo/main/README.md",
                },
            )
        assert request.url.host == "raw.githubusercontent.com"
        return httpx.Response(200, text="# from raw\n")

    _use_transport(monkeypatch, handler)
    text, path = _run(github.fetch_readme("octocat", "demo", "main"))
    assert text == "# from raw\n"
    assert path == "README.md"


def test_missing_readme_is_empty_not_an_error(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Not Found"})

    _use_transport(monkeypatch, handler)
    text, path = _run(github.fetch_readme("octocat", "demo", "main"))
    assert (text, path) == ("", "")


def test_dependency_files_use_the_default_branch(monkeypatch):
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "raw.githubusercontent.com"
        seen.append(request.url.path)
        if request.url.path == "/octocat/demo/trunk/requirements.txt":
            return httpx.Response(200, text="fastapi\nhttpx\n")
        return httpx.Response(404, text="")

    _use_transport(monkeypatch, handler)
    files = _run(github.fetch_dependency_files("octocat", "demo", "trunk"))
    assert files == {"requirements.txt": "fastapi\nhttpx\n"}
    assert all("/trunk/" in path for path in seen), seen
    assert {path.split("/trunk/", 1)[1] for path in seen} == set(github.DEPENDENCY_PATHS)


def test_languages_are_percentages_with_other_bucket(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/octocat/demo/languages"
        return httpx.Response(
            200,
            json={
                "Python": 800,
                "HTML": 100,
                "CSS": 50,
                "Shell": 30,
                "Dockerfile": 20,
                "Makefile": 10,
                "JavaScript": 9,
                "TypeScript": 8,
                "Ruby": 7,
                "Go": 6,
            },
        )

    _use_transport(monkeypatch, handler)
    langs = _run(github.fetch_languages("octocat", "demo"))
    assert langs["Python"] == 76.9
    assert langs["HTML"] == 9.6
    assert langs["Other"] == round(13 * 100 / 1040, 1)
    assert len(langs) == 9


def test_attach_evidence_records_provenance(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/octocat/demo/readme":
            assert request.url.params.get("ref") == "trunk"
            return httpx.Response(
                200,
                text="# demo\n\nA retrieval service with citations.\n",
                headers={
                    "content-type": "text/plain; charset=utf-8",
                    "content-disposition": 'attachment; filename="README.md"',
                },
            )
        if path == "/repos/octocat/demo/languages":
            return httpx.Response(200, json={"Python": 100})
        if path == "/repos/octocat/demo/branches/trunk":
            return httpx.Response(200, json={"commit": {"sha": "deadbeef"}})
        if path == "/octocat/demo/trunk/requirements.txt":
            return httpx.Response(200, text="fastapi\nhttpx\n")
        if path.startswith("/octocat/demo/trunk/"):
            return httpx.Response(404, text="")
        raise AssertionError(request.url)

    _use_transport(monkeypatch, handler)
    repo = Repo(
        name="demo",
        full_name="octocat/demo",
        url="https://github.com/octocat/demo",
        default_branch="trunk",
    )
    _run(github.attach_evidence("octocat", [repo]))
    assert repo.readme_path == "README.md"
    assert "retrieval service" in repo.readme
    assert repo.dependency_files == {"requirements.txt": "fastapi\nhttpx\n"}
    assert repo.languages == {"Python": 100.0}
    assert repo.head_sha == "deadbeef"
    assert repo.fetched_at.endswith("Z")


def test_head_sha_comes_from_the_default_branch(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/octocat/demo/branches/trunk"
        return httpx.Response(200, json={"commit": {"sha": "abc123"}})

    _use_transport(monkeypatch, handler)
    assert _run(github.fetch_head_sha("octocat", "demo", "trunk")) == "abc123"


def test_pagination_reads_past_one_hundred_repos(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/users/octocat":
            return httpx.Response(200, json=_profile_json())
        if request.url.path == "/users/octocat/repos":
            page = int(request.url.params["page"])
            if page == 1:
                return httpx.Response(200, json=[_repo_item(f"repo-{i}") for i in range(100)])
            if page == 2:
                return httpx.Response(200, json=[_repo_item(f"repo-{i}") for i in range(100, 103)])
            return httpx.Response(200, json=[])
        raise AssertionError(request.url)

    _use_transport(monkeypatch, handler)
    monkeypatch.setattr(settings, "github_token", "test-token")
    profile, repos, skipped = _run(github.fetch_profile_bundle("octocat"))
    assert profile.repos_returned == 103
    assert len(repos) == 103
    assert skipped == []
    assert repos[0].default_branch == "main"
    assert len(repos) == profile.repos_returned


def test_tokenless_large_profile_fails_with_a_clear_code(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/users/octocat":
            return httpx.Response(200, json=_profile_json())
        if request.url.path == "/users/octocat/repos":
            return httpx.Response(200, json=[_repo_item(f"repo-{i}") for i in range(20)])
        raise AssertionError(request.url)

    _use_transport(monkeypatch, handler)
    monkeypatch.setattr(settings, "github_token", "")
    with pytest.raises(GithubError) as exc:
        _run(github.fetch_profile_bundle("octocat"))
    assert exc.value.code == "github_token_required"
    assert "GITHUB_TOKEN" in str(exc.value)
    assert "60 requests/hour" in str(exc.value)


def test_tokenless_small_profile_is_allowed(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/users/octocat":
            return httpx.Response(200, json=_profile_json())
        if request.url.path == "/users/octocat/repos":
            return httpx.Response(200, json=[_repo_item(f"repo-{i}") for i in range(3)])
        raise AssertionError(request.url)

    _use_transport(monkeypatch, handler)
    monkeypatch.setattr(settings, "github_token", "")
    profile, repos, _ = _run(github.fetch_profile_bundle("octocat"))
    assert profile.repos_returned == 3
    assert len(repos) == 3


def test_rate_limit_has_its_own_code(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            text='{"message": "API rate limit exceeded"}',
            headers={"x-ratelimit-remaining": "0"},
        )

    _use_transport(monkeypatch, handler)
    with pytest.raises(GithubError) as exc:
        _run(github.fetch_profile_bundle("octocat"))
    assert exc.value.code == "github_rate_limited"
    assert "GITHUB_TOKEN" in str(exc.value)


def test_forbidden_without_a_rate_limit_is_not_mislabelled(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text='{"message": "forbidden"}')

    _use_transport(monkeypatch, handler)
    with pytest.raises(GithubError) as exc:
        _run(github.fetch_profile_bundle("octocat"))
    assert exc.value.code == "github_forbidden"


def test_429_retry_after_is_machine_readable(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429, text='{"message": "slow down"}', headers={"retry-after": "42"}
        )

    _use_transport(monkeypatch, handler)
    with pytest.raises(GithubError) as exc:
        _run(github.fetch_profile_bundle("octocat"))
    assert exc.value.code == "github_rate_limited"
    assert exc.value.retry_after == 42
    payload = exc.value.as_dict()
    assert payload["retry_after"] == 42
    assert payload["retryable"] is True


def test_secondary_limit_403_with_retry_after_is_a_rate_limit(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            text='{"message": "You have exceeded a secondary rate limit"}',
            headers={"retry-after": "7", "x-ratelimit-remaining": "4999"},
        )

    _use_transport(monkeypatch, handler)
    with pytest.raises(GithubError) as exc:
        _run(github.fetch_profile_bundle("octocat"))
    assert exc.value.code == "github_rate_limited"
    assert exc.value.retry_after == 7


def test_exhausted_quota_derives_retry_after_from_reset(monkeypatch):
    reset = int(__import__("time").time()) + 60

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            text='{"message": "API rate limit exceeded"}',
            headers={
                "x-ratelimit-remaining": "0",
                "x-ratelimit-reset": str(reset),
            },
        )

    _use_transport(monkeypatch, handler)
    with pytest.raises(GithubError) as exc:
        _run(github.fetch_profile_bundle("octocat"))
    assert exc.value.code == "github_rate_limited"
    assert exc.value.retry_after is not None
    assert 0 <= exc.value.retry_after <= 60


def test_evidence_fetch_concurrency_is_capped_at_five(monkeypatch):
    active = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.002)
            path = request.url.path
            if path.endswith("/readme"):
                return httpx.Response(404, json={"message": "Not Found"})
            if path.endswith("/languages"):
                return httpx.Response(200, json={})
            if "/branches/" in path:
                return httpx.Response(200, json={"commit": {"sha": "abc123"}})
            return httpx.Response(404, text="")
        finally:
            active -= 1

    _use_transport(monkeypatch, handler)
    monkeypatch.setattr(settings, "readme_concurrency", 50)
    repos = [
        Repo(
            name=f"repo-{i}",
            full_name=f"octocat/repo-{i}",
            url=f"https://github.com/octocat/repo-{i}",
            default_branch="main",
        )
        for i in range(20)
    ]
    _run(github.attach_evidence("octocat", repos))
    assert github.MAX_READ_CONCURRENCY == 5
    assert 1 < peak <= 5


def _get_with(
    handler, url: str, headers: dict[str, str] | None = None
) -> httpx.Response:
    async def go() -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await github._get(client, url, headers=headers)

    return _run(go())


def test_owner_and_repo_names_are_validated_before_any_url(monkeypatch):
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text="ok")

    _use_transport(monkeypatch, handler)
    for bad in ("../etc", "a/b", "", "x" * 40, "bad name"):
        with pytest.raises(GithubError) as exc:
            _run(github.fetch_readme(bad, "demo", "main"))
        assert exc.value.code == "invalid_owner"
    for bad in ("../etc", "a/b", "", ".", "..", "x" * 101):
        with pytest.raises(GithubError) as exc:
            _run(github.fetch_readme("octocat", bad, "main"))
        assert exc.value.code == "invalid_repo"
    for bad in ("../etc", "a/b"):
        with pytest.raises(GithubError) as exc:
            _run(github.fetch_languages("octocat", bad))
        assert exc.value.code == "invalid_repo"
    assert calls == []


def test_authorization_is_sent_only_to_the_api_host(monkeypatch):
    monkeypatch.setattr(settings, "github_token", "test-token")
    seen: dict[str, str | None] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen[request.url.host] = request.headers.get("authorization")
        return httpx.Response(200, text="ok")

    _get_with(handler, "https://api.github.com/users/octocat", headers=github._headers())
    _get_with(
        handler,
        "https://raw.githubusercontent.com/o/r/main/requirements.txt",
        headers=github._headers(),
    )
    assert seen["api.github.com"] == "Bearer test-token"
    assert seen["raw.githubusercontent.com"] is None


def test_authorization_is_dropped_on_a_redirect_to_raw(monkeypatch):
    monkeypatch.setattr(settings, "github_token", "test-token")
    seen: list[tuple[str, str | None]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.url.host == "api.github.com":
            return httpx.Response(
                302, headers={"location": "https://raw.githubusercontent.com/o/r/main/README.md"}
            )
        return httpx.Response(200, text="# ok\n")

    _get_with(
        handler,
        "https://api.github.com/repos/o/r/readme",
        headers=github._headers(),
    )
    assert seen == [
        ("api.github.com", "Bearer test-token"),
        ("raw.githubusercontent.com", None),
    ]


def test_allowlist_rejects_non_https():
    with pytest.raises(GithubError) as exc:
        github.validate_url("http://api.github.com/users/octocat")
    assert exc.value.code == "insecure_url"


def test_allowlist_rejects_other_hosts():
    with pytest.raises(GithubError) as exc:
        github.validate_url("https://evil.example/users/octocat")
    assert exc.value.code == "host_not_allowed"


def test_allowlist_rejects_non_standard_ports():
    with pytest.raises(GithubError) as exc:
        github.validate_url("https://api.github.com:8443/users/octocat")
    assert exc.value.code == "host_not_allowed"


def test_allowlist_rejects_credentials_in_the_url():
    with pytest.raises(GithubError) as exc:
        github.validate_url("https://user:pass@api.github.com/users/octocat")
    assert exc.value.code == "host_not_allowed"


def test_redirect_to_another_host_is_rejected():
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://evil.example/steal"})

    with pytest.raises(GithubError) as exc:
        _get_with(handler, "https://api.github.com/users/octocat")
    assert exc.value.code == "host_not_allowed"
    assert calls == ["https://api.github.com/users/octocat"]


def test_redirect_to_http_is_rejected():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://api.github.com/users/octocat"})

    with pytest.raises(GithubError) as exc:
        _get_with(handler, "https://api.github.com/users/octocat")
    assert exc.value.code == "insecure_url"


def test_redirect_to_the_other_allowed_host_is_followed():
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host == "api.github.com":
            return httpx.Response(
                302, headers={"location": "https://raw.githubusercontent.com/o/r/main/README.md"}
            )
        return httpx.Response(200, text="# ok\n")

    resp = _get_with(handler, "https://api.github.com/repos/o/r/readme")
    assert resp.status_code == 200
    assert resp.text == "# ok\n"
    assert seen == [
        "https://api.github.com/repos/o/r/readme",
        "https://raw.githubusercontent.com/o/r/main/README.md",
    ]


def test_too_many_redirects_is_an_error():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://api.github.com/again"})

    with pytest.raises(GithubError) as exc:
        _get_with(handler, "https://api.github.com/again")
    assert exc.value.code == "too_many_redirects"


def test_empty_repo_409_is_skipped_without_failing_the_profile(monkeypatch):
    readme = "# rag-service\n\nA retrieval service that answers questions with citations.\n"
    encoded = base64.b64encode(readme.encode("utf-8")).decode("ascii")

    async def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        path = request.url.path
        if host == "raw.githubusercontent.com":
            return httpx.Response(404, text="")
        if path == "/users/octocat":
            return httpx.Response(200, json={**_profile_json(), "public_repos": 2})
        if path == "/users/octocat/repos":
            return httpx.Response(
                200,
                json=[_repo_item("rag-service"), _repo_item("empty-one")],
            )
        if path == "/repos/octocat/rag-service/readme":
            return httpx.Response(
                200, json={"name": "README.md", "content": encoded}
            )
        if path == "/repos/octocat/rag-service/languages":
            return httpx.Response(200, json={})
        if path == "/repos/octocat/rag-service/branches/main":
            return httpx.Response(200, json={"commit": {"sha": "abc123"}})
        if path == "/repos/octocat/empty-one/readme":
            return httpx.Response(404, json={"message": "Not Found"})
        if path == "/repos/octocat/empty-one/languages":
            return httpx.Response(200, json={})
        if path == "/repos/octocat/empty-one/branches/main":
            return httpx.Response(409, json={"message": "Git Repository is empty."})
        raise AssertionError(request.url)

    _use_transport(monkeypatch, handler)
    monkeypatch.setattr(settings, "github_token", "test-token")
    service.clear_response_cache()

    response = _run(
        service.rank_for_jd(
            "octocat",
            "We are hiring an AI engineer to build RAG pipelines with Python and "
            "vector search.",
        )
    )

    skipped = {s.name: s.reason for s in response.skipped}
    assert skipped["empty-one"] == "empty repo (409 on commits)"
    counts = response.meta.counts
    assert counts.found == 2
    assert counts.balanced is True
    assert counts.displayed + counts.left_off == 1


def test_private_repos_are_never_named_or_counted(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/users/octocat":
            return httpx.Response(200, json=_profile_json())
        if request.url.path == "/users/octocat/repos":
            return httpx.Response(
                200,
                json=[
                    _repo_item("public-one"),
                    _repo_item("secret", private=True, visibility="private"),
                ],
            )
        raise AssertionError(request.url)

    _use_transport(monkeypatch, handler)
    monkeypatch.setattr(settings, "github_token", "test-token")
    profile, repos, skipped = _run(github.fetch_profile_bundle("octocat"))
    assert profile.repos_returned == 1
    assert [r.name for r in repos] == ["public-one"]
    assert skipped == []
    assert all("secret" not in r.name for r in repos)
