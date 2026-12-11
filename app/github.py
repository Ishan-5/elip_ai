"""GitHub REST ingestion: profile -> repos -> READMEs + dependency manifests.

Only two calls hit the core GitHub API (profile + repo list); READMEs and
dependency files come from ``raw.githubusercontent.com``, which is not part of
that rate limit. We deliberately return *all* usable repos and let the ranker
decide what matters. An earlier version truncated by recency/stars first, which
silently dropped great-but-old repos (the RAG stress-test framework).
"""
from __future__ import annotations

import asyncio
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from .config import settings

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
DEPENDENCY_PATHS = ("requirements.txt", "pyproject.toml", "package.json")


class GithubError(Exception):
    """User-facing GitHub problem (bad user, rate limit, network)."""


def parse_username(raw: str) -> str:
    """Accept a username, a profile URL, or a URL with query/tab noise."""
    if not raw:
        raise GithubError("Paste a GitHub profile URL or username.")
    value = raw.strip()
    value = re.sub(r"^https?://", "", value, flags=re.I)
    value = re.sub(r"^(www\.)?github\.com/", "", value, flags=re.I)
    value = re.split(r"[?#]", value, maxsplit=1)[0]
    value = value.strip("/")
    value = value.split("/")[0]
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", value):
        raise GithubError(f"'{raw}' does not look like a GitHub username.")
    return value


@dataclass
class Repo:
    name: str
    full_name: str
    url: str
    description: str = ""
    homepage: str = ""
    language: str = ""
    topics: list[str] = field(default_factory=list)
    stars: int = 0
    forks: int = 0
    size_kb: int = 0
    fork: bool = False
    archived: bool = False
    updated_at: str = ""
    readme: str = ""
    dependency_files: dict[str, str] = field(default_factory=dict)
    dependencies: list[str] = field(default_factory=list)


@dataclass
class Profile:
    username: str
    name: str
    bio: str
    avatar_url: str
    public_repos: int
    followers: int
    html_url: str


@dataclass
class Skipped:
    name: str
    url: str
    reason: str


_cache: dict[str, tuple[float, object]] = {}


def _cache_get(key: str):
    hit = _cache.get(key)
    if not hit:
        return None
    ts, value = hit
    if time.time() - ts > settings.cache_ttl_seconds:
        _cache.pop(key, None)
        return None
    return value


def _cache_set(key: str, value) -> None:
    _cache[key] = (time.time(), value)
    # Keep the demo process from growing forever.
    if len(_cache) > 1024:
        oldest = sorted(_cache.items(), key=lambda kv: kv[1][0])[:256]
        for k, _ in oldest:
            _cache.pop(k, None)


def _headers(raw: bool = False) -> dict[str, str]:
    headers = {
        "User-Agent": "reporank/1.1 (+https://github.com)",
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


def _raise_for_github(resp: httpx.Response) -> None:
    if resp.status_code == 404:
        raise GithubError("GitHub profile or repo not found (is it public?).")
    if resp.status_code in (403, 429):
        reset = resp.headers.get("x-ratelimit-reset")
        when = ""
        if reset and reset.isdigit():
            when = datetime.fromtimestamp(int(reset)).strftime(" (resets %H:%M local time)")
        raise GithubError(
            "GitHub API rate limit hit - it is 60 requests/hour without a token. "
            f"Add GITHUB_TOKEN to .env to get 5,000/hour{when}."
        )
    if resp.status_code >= 400:
        raise GithubError(f"GitHub API error {resp.status_code}.")


def _sort_key(r: Repo) -> float:
    """Blend popularity with recency for a stable, human-sensible order."""
    try:
        updated = datetime.fromisoformat(r.updated_at.replace("Z", "+00:00"))
        months = max(0.0, (datetime.now(timezone.utc) - updated).days / 30.4)
        recency = math.exp(-months / 24)
    except (ValueError, AttributeError):
        recency = 0.3
    popularity = math.log1p(r.stars) / math.log1p(500)
    return 0.6 * popularity + 0.4 * recency


async def fetch_profile_bundle(
    username: str,
) -> tuple[Profile, list[Repo], list[Skipped]]:
    """Return every usable repo plus an explicit reason for every skipped one.

    No truncation happens here. The service decides how many repos to analyse and
    the ranker decides what to display, so an old-but-relevant repo is never cut
    before it has been scored.
    """
    cached = _cache_get(f"bundle:{username.lower()}")
    if cached is not None:
        return cached  # type: ignore[return-value]

    try:
        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            prof_resp, repos_resp = await asyncio.gather(
                client.get(f"{API}/users/{username}", headers=_headers()),
                client.get(
                    f"{API}/users/{username}/repos",
                    headers=_headers(),
                    params={"per_page": 100, "sort": "pushed", "type": "owner"},
                ),
            )
    except httpx.HTTPError as exc:
        raise GithubError(f"Could not reach GitHub: {exc.__class__.__name__}.") from exc

    _raise_for_github(prof_resp)
    _raise_for_github(repos_resp)

    u = prof_resp.json()
    profile = Profile(
        username=u.get("login", username),
        name=u.get("name") or "",
        bio=u.get("bio") or "",
        avatar_url=u.get("avatar_url") or "",
        public_repos=u.get("public_repos", 0),
        followers=u.get("followers", 0),
        html_url=u.get("html_url") or f"https://github.com/{username}",
    )

    repos: list[Repo] = []
    skipped: list[Skipped] = []
    for r in repos_resp.json():
        # Defense in depth: /users/{username}/repos is the public listing, but never
        # read or even name a private repo if a token ever changes that behaviour.
        if r.get("private") or r.get("visibility") not in (None, "public"):
            continue
        name = r.get("name", "")
        url = r.get("html_url", "")
        reason = ""
        if r.get("fork"):
            reason = "fork of another project"
        elif r.get("archived"):
            reason = "archived"
        elif r.get("size", 0) == 0:
            reason = "empty repo (no files pushed)"
        elif name.lower() == username.lower():
            reason = "profile README repo (not a project)"
        if reason:
            skipped.append(Skipped(name=name, url=url, reason=reason))
            continue
        repos.append(
            Repo(
                name=name,
                full_name=r.get("full_name", ""),
                url=url,
                description=r.get("description") or "",
                homepage=r.get("homepage") or "",
                language=r.get("language") or "",
                topics=r.get("topics") or [],
                stars=r.get("stargazers_count", 0),
                forks=r.get("forks_count", 0),
                size_kb=r.get("size", 0),
                fork=bool(r.get("fork")),
                archived=bool(r.get("archived")),
                updated_at=r.get("pushed_at") or r.get("updated_at") or "",
            )
        )

    repos.sort(key=_sort_key, reverse=True)
    result = (profile, repos, skipped)
    _cache_set(f"bundle:{username.lower()}", result)
    return result


async def fetch_profile_and_repos(username: str) -> tuple[Profile, list[Repo]]:
    """Compatibility wrapper. Returns all usable repos (never pre-truncated)."""
    profile, repos, _ = await fetch_profile_bundle(username)
    return profile, repos


async def fetch_readme(owner: str, repo: str) -> str:
    """READMEs come from raw.githubusercontent.com, which is not part of the
    core API rate limit (the API allows only 60/hr unauthenticated)."""
    key = f"readme:{owner.lower()}/{repo.lower()}"
    cached = _cache_get(key)
    if cached is not None:
        return cached  # type: ignore[return-value]
    text = ""
    try:
        async with httpx.AsyncClient(
            timeout=settings.readme_timeout_seconds, follow_redirects=True
        ) as client:
            for filename in ("README.md", "readme.md", "README.MD", "Readme.md"):
                resp = await client.get(f"{RAW}/{owner}/{repo}/HEAD/{filename}")
                if resp.status_code == 200 and resp.text.strip():
                    text = resp.text
                    break
    except httpx.HTTPError:
        text = ""
    if len(text) > 20_000:
        text = text[:20_000]
    _cache_set(key, text)
    return text


async def fetch_dependency_files(owner: str, repo: str) -> dict[str, str]:
    """Fetch small dependency manifests from raw.githubusercontent.com."""
    key = f"deps:{owner.lower()}/{repo.lower()}"
    cached = _cache_get(key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    files: dict[str, str] = {}
    try:
        async with httpx.AsyncClient(
            timeout=settings.readme_timeout_seconds, follow_redirects=True
        ) as client:
            responses = await asyncio.gather(
                *(client.get(f"{RAW}/{owner}/{repo}/HEAD/{path}") for path in DEPENDENCY_PATHS),
                return_exceptions=True,
            )
        for path, resp in zip(DEPENDENCY_PATHS, responses):
            if isinstance(resp, httpx.Response) and resp.status_code == 200 and resp.text.strip():
                files[path] = resp.text[:20_000]
    except httpx.HTTPError:
        files = {}
    _cache_set(key, files)
    return files


async def attach_evidence(username: str, repos: list[Repo]) -> None:
    """Fetch README + dependency manifests for every repo, concurrently."""
    sem = asyncio.Semaphore(settings.readme_concurrency)

    async def one(repo: Repo) -> None:
        async with sem:
            readme, deps = await asyncio.gather(
                fetch_readme(username, repo.name),
                fetch_dependency_files(username, repo.name),
            )
            repo.readme = readme
            repo.dependency_files = deps

    await asyncio.gather(*(one(r) for r in repos))


# Backwards-compatible name used by older call sites.
attach_readmes = attach_evidence
