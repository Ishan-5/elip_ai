"""GitHub REST ingestion: profile -> repos -> READMEs + dependency manifests.

Every request goes through a two-host allowlist (``api.github.com`` and
``raw.githubusercontent.com``), HTTPS only, with redirects validated hop by hop.
Repo pages are paginated past the 100-item page size, and an unauthenticated
caller gets a clear error before a large profile burns the 60/hour quota.

READMEs are found with ``GET /repos/{owner}/{repo}/readme`` rather than by
guessing a filename, so ``README.md``, ``readme.rst`` and other accepted names
all work. Dependency manifests come from ``raw.githubusercontent.com`` at the
repo's actual default branch. We deliberately return *all* usable repos and let
the ranker decide what matters: an earlier version truncated by recency/stars
first, which silently dropped great-but-old repos.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import email.utils
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import quote, urljoin, urlsplit

import httpx

from .config import settings

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
ALLOWED_HOSTS = frozenset({"api.github.com", "raw.githubusercontent.com"})
DEPENDENCY_PATHS = (
    "requirements.txt",
    "pyproject.toml",
    "package.json",
    "pom.xml",
    "build.gradle",
    "go.mod",
    "Cargo.toml",
)
MAX_REDIRECTS = 3
MAX_REPO_PAGES = 20
# Unauthenticated GitHub allows 60 requests/hour. Leave headroom for profile and
# page calls, plus a retry or two, before refusing a large profile.
TOKENLESS_API_BUDGET = 50
# /readme + /languages + default-branch commit for every analysed repo.
API_CALLS_PER_REPO = 3
# A hard ceiling on concurrent repo ingests, independent of configuration.
MAX_READ_CONCURRENCY = 5


class GithubError(Exception):
    """User-facing GitHub problem with a stable machine-readable code."""

    code = "github_error"
    retry_after: int | None = None

    def __init__(
        self,
        message: str,
        code: str | None = None,
        retry_after: int | None = None,
    ):
        super().__init__(message)
        if code:
            self.code = code
        if retry_after is not None:
            self.retry_after = max(0, int(retry_after))

    def as_dict(self) -> dict:
        """Machine-readable error payload shared by REST and MCP."""
        payload: dict = {"error": str(self), "code": self.code}
        if self.retry_after is not None:
            payload["retry_after"] = self.retry_after
            payload["retryable"] = True
        return payload


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


_OWNER_RE = re.compile(r"[A-Za-z0-9-]{1,39}")
_REPO_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")


def validate_owner(value: str) -> str:
    """Reject anything that is not a plain GitHub owner name before URL building."""
    if not _OWNER_RE.fullmatch(value or ""):
        raise GithubError(
            f"'{value}' is not a valid GitHub owner name (letters, digits, hyphens).",
            "invalid_owner",
        )
    return value


def validate_repo(value: str) -> str:
    """Reject path separators, dot names and overlong repo names before URL building."""
    if not _REPO_RE.fullmatch(value or "") or value in {".", ".."}:
        raise GithubError(
            f"'{value}' is not a valid GitHub repository name.", "invalid_repo"
        )
    return value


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
    if not _OWNER_RE.fullmatch(value):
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
    default_branch: str = ""
    readme: str = ""
    readme_path: str = ""
    readme_truncated: bool = False
    empty: bool = False
    dependency_files: dict[str, str] = field(default_factory=dict)
    dependencies: list[str] = field(default_factory=list)
    languages: dict[str, float] = field(default_factory=dict)
    head_sha: str = ""
    fetched_at: str = ""


@dataclass
class Profile:
    username: str
    name: str
    bio: str
    avatar_url: str
    public_repos: int
    followers: int
    html_url: str
    repos_returned: int = 0
    fetched_at: str = ""


@dataclass
class Skipped:
    name: str
    url: str
    reason: str


_cache: dict[str, tuple[float, object]] = {}

# Tests inject an httpx.MockTransport here. Production leaves it as None.
_transport: httpx.AsyncBaseTransport | None = None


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


def clear_cache() -> None:
    _cache.clear()


def _client(timeout: float | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout or settings.request_timeout_seconds,
        transport=_transport,
    )


def validate_url(url: str) -> str:
    """Reject anything that is not HTTPS on one of the two allowed hosts."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise GithubError(
            f"Refused a non-HTTPS URL ({parts.scheme or 'no scheme'}); only HTTPS is allowed.",
            "insecure_url",
        )
    if parts.username or parts.password:
        raise GithubError("Refused a URL containing credentials.", "host_not_allowed")
    host = (parts.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise GithubError(
            f"Refused to fetch from {host or 'an unknown host'}; only "
            "api.github.com and raw.githubusercontent.com are allowed.",
            "host_not_allowed",
        )
    if parts.port not in (None, 443):
        raise GithubError("Refused a non-standard HTTPS port.", "host_not_allowed")
    return url


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _headers_for(url: str, headers: dict[str, str] | None) -> dict[str, str]:
    """Never send the token to a non-API host, including after a redirect."""
    hop = dict(headers or {})
    if _host(url) != "api.github.com":
        hop.pop("Authorization", None)
    return hop


async def _get(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict | None = None,
) -> httpx.Response:
    """GET with the allowlist applied to the first URL and every redirect hop."""
    current = validate_url(url)
    for _ in range(MAX_REDIRECTS + 1):
        resp = await client.get(
            current,
            headers=_headers_for(current, headers),
            params=params,
            follow_redirects=False,
        )
        params = None
        if resp.is_redirect:
            location = resp.headers.get("location", "")
            if not location:
                raise GithubError(
                    "GitHub returned a redirect without a location.", "bad_redirect"
                )
            target = urljoin(current, location)
            validate_url(target)
            current = target
            continue
        return resp
    raise GithubError("Too many redirects while fetching GitHub data.", "too_many_redirects")


def _headers() -> dict[str, str]:
    headers = {
        "User-Agent": "reporank/2.0 (+https://github.com)",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


def _retry_after_seconds(resp: httpx.Response) -> int | None:
    """Seconds to wait from Retry-After, falling back to x-ratelimit-reset."""
    value = (resp.headers.get("retry-after") or "").strip()
    if value.isdigit():
        return int(value)
    if value:
        try:
            when = email.utils.parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return max(0, int((when - datetime.now(timezone.utc)).total_seconds()))
        except (TypeError, ValueError):
            pass
    reset = (resp.headers.get("x-ratelimit-reset") or "").strip()
    if reset.isdigit():
        return max(0, int(reset) - int(time.time()))
    return None


def _raise_for_github(resp: httpx.Response) -> None:
    if resp.status_code == 401:
        raise GithubError(
            "GitHub rejected GITHUB_TOKEN. Check that the token is valid and has "
            "public read access.",
            "github_auth_failed",
        )
    if resp.status_code == 404:
        raise GithubError(
            "GitHub profile or repo not found (is it public?).", "github_not_found"
        )
    if resp.status_code in (403, 429):
        reset = resp.headers.get("x-ratelimit-reset")
        when = ""
        if reset and reset.isdigit():
            when = datetime.fromtimestamp(int(reset)).strftime(" (resets %H:%M local time)")
        body = (resp.text or "").lower()
        retry_after = _retry_after_seconds(resp)
        # 429, an exhausted hourly quota, a secondary-limit Retry-After, or the
        # explicit rate-limit message all mean "slow down", not "forbidden".
        if (
            resp.status_code == 429
            or resp.headers.get("x-ratelimit-remaining") == "0"
            or resp.headers.get("retry-after")
            or "rate limit" in body
        ):
            wait = (
                f" Retry after {retry_after} seconds."
                if retry_after is not None
                else ""
            )
            raise GithubError(
                "GitHub API rate limit hit. Unauthenticated requests are capped at "
                f"60/hour, so large profiles cannot be ingested without a token. Add "
                f"GITHUB_TOKEN to .env for 5,000/hour{when}.{wait}",
                "github_rate_limited",
                retry_after=retry_after,
            )
        raise GithubError(
            "GitHub refused the request (403). Check the token's public read access.",
            "github_forbidden",
            retry_after=retry_after,
        )
    if resp.status_code >= 400:
        raise GithubError(
            f"GitHub API error {resp.status_code}.", "github_upstream_error"
        )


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


def _repo_params(page: int) -> dict:
    return {
        "per_page": 100,
        "page": page,
        "sort": "pushed",
        "type": "owner",
    }


async def _fetch_repo_pages(client: httpx.AsyncClient, username: str) -> tuple[list[dict], int]:
    """Read every page, not just the first 100 repos."""
    username = validate_owner(username)
    items: list[dict] = []
    pages = 0
    page = 1
    while page <= MAX_REPO_PAGES:
        resp = await _get(
            client,
            f"{API}/users/{username}/repos",
            headers=_headers(),
            params=_repo_params(page),
        )
        _raise_for_github(resp)
        batch = resp.json()
        pages += 1
        if not isinstance(batch, list):
            raise GithubError("GitHub returned an unexpected repo payload.", "github_upstream_error")
        items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return items, pages


async def fetch_profile_bundle(
    username: str,
) -> tuple[Profile, list[Repo], list[Skipped]]:
    """Return every usable repo plus an explicit reason for every skipped one.

    No truncation happens here. The service decides how many repos to analyse and
    the ranker decides what to display, so an old-but-relevant repo is never cut
    before it has been scored.
    """
    username = validate_owner(username)
    cached = _cache_get(f"bundle:{username.lower()}")
    if cached is not None:
        return cached  # type: ignore[return-value]

    fetched_at = _now()
    try:
        async with _client() as client:
            prof_resp = await _get(client, f"{API}/users/{username}", headers=_headers())
            _raise_for_github(prof_resp)
            raw_items, pages = await _fetch_repo_pages(client, username)
    except httpx.HTTPError as exc:
        raise GithubError(
            f"Could not reach GitHub: {exc.__class__.__name__}.", "github_unreachable"
        ) from exc

    u = prof_resp.json()
    # The public listing only returns public repos. Never name or read a private
    # one if a token ever changes that behaviour.
    public_items = [
        r
        for r in raw_items
        if not r.get("private") and r.get("visibility") in (None, "public")
    ]
    profile = Profile(
        username=u.get("login", username),
        name=u.get("name") or "",
        bio=u.get("bio") or "",
        avatar_url=u.get("avatar_url") or "",
        public_repos=u.get("public_repos", 0),
        followers=u.get("followers", 0),
        html_url=u.get("html_url") or f"https://github.com/{username}",
        repos_returned=len(public_items),
        fetched_at=fetched_at,
    )

    repos: list[Repo] = []
    skipped: list[Skipped] = []
    for r in public_items:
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
                default_branch=r.get("default_branch") or "",
                fetched_at=fetched_at,
            )
        )

    _check_tokenless_budget(len(repos), pages)

    repos.sort(key=_sort_key, reverse=True)
    result = (profile, repos, skipped)
    _cache_set(f"bundle:{username.lower()}", result)
    return result


def _check_tokenless_budget(repo_count: int, pages: int) -> None:
    """Fail loudly before a large profile exhausts the 60/hour limit."""
    if settings.github_token:
        return
    analyzed = min(repo_count, settings.max_analyze)
    needed = 1 + pages + analyzed * API_CALLS_PER_REPO
    if needed > TOKENLESS_API_BUDGET:
        raise GithubError(
            f"This profile needs about {needed} GitHub API calls ({pages} repo page(s) + "
            f"README, languages and default-branch commit for {analyzed} repos). Without "
            "GITHUB_TOKEN the API allows 60 requests/hour, so a profile this large would "
            "fail part-way through. Add GITHUB_TOKEN to .env (public read only) or lower "
            "MAX_ANALYZE.",
            "github_token_required",
        )


async def fetch_profile_and_repos(username: str) -> tuple[Profile, list[Repo]]:
    """Compatibility wrapper. Returns all usable repos (never pre-truncated)."""
    profile, repos, _ = await fetch_profile_bundle(username)
    return profile, repos


def _filename_from_disposition(value: str) -> str:
    match = re.search(r"filename\*?=(?:UTF-8''|\")?([^\";]+)", value or "", re.I)
    return match.group(1).strip() if match else ""


def _json_body(resp: httpx.Response) -> dict:
    """JSON metadata only; ``application/vnd.github.raw+json`` is raw content."""
    ctype = (resp.headers.get("content-type") or "").lower()
    if "json" not in ctype or "raw" in ctype:
        return {}
    try:
        data = resp.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _decode_readme(resp: httpx.Response) -> tuple[str, str]:
    """Return (text, path) for either raw content or JSON metadata."""
    data = _json_body(resp)
    if data:
        path = data.get("name") or data.get("path") or ""
        encoded = data.get("content") or ""
        if encoded:
            try:
                return base64.b64decode(encoded).decode("utf-8", "replace"), path
            except (binascii.Error, ValueError):
                return "", path
        return "", path
    return resp.text, _filename_from_disposition(resp.headers.get("content-disposition", ""))


async def fetch_repo_meta(owner: str, repo: str) -> Repo:
    """Fetch one repo's metadata, including its real default branch.

    A 404 is ``repo_not_found`` (private repos are indistinguishable from missing
    ones, which is the correct public-only behaviour). No query text is involved,
    so this result is safe to cache by owner/repo.
    """
    owner = validate_owner(owner)
    repo = validate_repo(repo)
    key = f"repo-meta:{owner.lower()}/{repo.lower()}"
    cached = _cache_get(key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    url = f"{API}/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
    try:
        async with _client() as client:
            resp = await _get(client, url, headers=_headers())
    except httpx.HTTPError as exc:
        raise GithubError(
            f"Could not reach GitHub: {exc.__class__.__name__}.", "github_unreachable"
        ) from exc
    if resp.status_code == 404:
        raise GithubError(
            "Repository not found (is it public and spelled correctly?).",
            "repo_not_found",
        )
    _raise_for_github(resp)
    r = resp.json()
    meta = Repo(
        name=r.get("name") or repo,
        full_name=r.get("full_name") or f"{owner}/{repo}",
        url=r.get("html_url") or f"https://github.com/{owner}/{repo}",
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
        default_branch=r.get("default_branch") or "",
        fetched_at=_now(),
    )
    _cache_set(key, meta)
    return meta


async def fetch_readme(owner: str, repo: str, branch: str = "") -> tuple[str, str]:
    """Find the README with the API endpoint, never a hardcoded filename.

    ``GET /repos/{owner}/{repo}/readme`` resolves ``README.md``, ``readme.rst``
    and every other accepted name. Returns ``(text, path)``; 404 is "no README".
    """
    owner = validate_owner(owner)
    repo = validate_repo(repo)
    key = f"readme:{owner.lower()}/{repo.lower()}:{branch}"
    cached = _cache_get(key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    text = ""
    path = ""
    url = f"{API}/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/readme"
    try:
        async with _client(settings.readme_timeout_seconds) as client:
            resp = await _get(
                client,
                url,
                headers=_headers(),
                params={"ref": branch} if branch else None,
            )
            if resp.status_code == 404:
                text, path = "", ""
            else:
                _raise_for_github(resp)
                text, path = _decode_readme(resp)
                if not text:
                    # Metadata can omit inline content for very large files; the
                    # download_url is still on the raw host and passes the allowlist.
                    download = _json_body(resp).get("download_url", "")
                    if download:
                        dl = await _get(client, download, headers=_headers())
                        if dl.status_code != 404:
                            _raise_for_github(dl)
                            text = dl.text
    except httpx.HTTPError:
        text, path = "", ""
    _cache_set(key, (text, path))
    return text, path


async def fetch_dependency_files(owner: str, repo: str, branch: str = "") -> dict[str, str]:
    """Fetch small dependency manifests from raw.githubusercontent.com."""
    owner = validate_owner(owner)
    repo = validate_repo(repo)
    key = f"deps:{owner.lower()}/{repo.lower()}:{branch}"
    cached = _cache_get(key)
    if cached is not None:
        return cached  # type: ignore[return-value]
    if not branch:
        return {}

    files: dict[str, str] = {}
    try:
        async with _client(settings.readme_timeout_seconds) as client:
            for path in DEPENDENCY_PATHS:
                resp = await _get(
                    client,
                    f"{RAW}/{quote(owner, safe='')}/{quote(repo, safe='')}/"
                    f"{quote(branch, safe='/')}/{quote(path)}",
                    headers=_headers(),
                )
                if resp.status_code == 200 and resp.text.strip():
                    files[path] = resp.text[:20_000]
                elif resp.status_code >= 400 and resp.status_code != 404:
                    _raise_for_github(resp)
    except httpx.HTTPError:
        files = {}
    _cache_set(key, files)
    return files


async def fetch_languages(owner: str, repo: str) -> dict[str, float]:
    """Language byte counts -> percentages, top 8 plus an aggregated Other."""
    owner = validate_owner(owner)
    repo = validate_repo(repo)
    key = f"languages:{owner.lower()}/{repo.lower()}"
    cached = _cache_get(key)
    if cached is not None:
        return cached  # type: ignore[return-value]
    url = f"{API}/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/languages"
    try:
        async with _client() as client:
            resp = await _get(client, url, headers=_headers())
        if resp.status_code == 404:
            _cache_set(key, {})
            return {}
        _raise_for_github(resp)
        data = resp.json()
    except httpx.HTTPError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    values = {str(k): float(v) for k, v in data.items() if isinstance(v, (int, float)) and v > 0}
    total = sum(values.values())
    out: dict[str, float] = {}
    if total:
        ordered = sorted(values.items(), key=lambda kv: (-kv[1], kv[0]))
        top = ordered[:8]
        for name, value in top:
            out[name] = round(value * 100.0 / total, 1)
        rest = sum(value for _, value in ordered[8:])
        if rest:
            out["Other"] = round(rest * 100.0 / total, 1)
    _cache_set(key, out)
    return out


async def fetch_head_sha(owner: str, repo: str, branch: str) -> str:
    """Commit SHA at the tip of the default branch (provenance, not content)."""
    owner = validate_owner(owner)
    repo = validate_repo(repo)
    if not branch:
        return ""
    key = f"sha:{owner.lower()}/{repo.lower()}:{branch}"
    cached = _cache_get(key)
    if cached is not None:
        return cached  # type: ignore[return-value]
    url = (
        f"{API}/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/"
        f"branches/{quote(branch, safe='')}"
    )
    try:
        async with _client() as client:
            resp = await _get(client, url, headers=_headers())
        if resp.status_code == 404:
            _cache_set(key, "")
            return ""
        if resp.status_code == 409:
            raise GithubError(
                "Empty repository: GitHub returns 409 on commits for a repo with no files.",
                "empty_repo",
            )
        _raise_for_github(resp)
        sha = (resp.json().get("commit") or {}).get("sha") or ""
    except httpx.HTTPError:
        sha = ""
    _cache_set(key, sha)
    return sha


async def attach_evidence(username: str, repos: list[Repo]) -> None:
    """Fetch README + dependency manifests + languages + head SHA concurrently.

    Concurrency is capped at ``MAX_READ_CONCURRENCY`` (5) regardless of config so a
    large profile cannot open dozens of sockets at once.
    """
    sem = asyncio.Semaphore(min(settings.readme_concurrency, MAX_READ_CONCURRENCY))

    async def one(repo: Repo) -> None:
        async with sem:
            # Requests inside one repo are sequential, so the semaphore really does
            # bound network concurrency at five rather than five times the fan-out.
            readme, path = await fetch_readme(
                username, repo.name, repo.default_branch
            )
            try:
                deps = await fetch_dependency_files(
                    username, repo.name, repo.default_branch
                )
                languages = await fetch_languages(username, repo.name)
                sha = await fetch_head_sha(
                    username, repo.name, repo.default_branch
                )
            except GithubError as exc:
                if exc.code != "empty_repo":
                    raise
                repo.empty = True
                repo.readme = readme
                repo.readme_path = path
                repo.fetched_at = _now()
                return
            repo.readme = readme
            repo.readme_path = path
            repo.dependency_files = deps
            repo.languages = languages
            repo.head_sha = sha
            repo.fetched_at = _now()

    await asyncio.gather(*(one(r) for r in repos))


# Backwards-compatible name used by older call sites.
attach_readmes = attach_evidence
