"""Runtime configuration, loaded once from environment / .env.

RepoRank is deterministic. There is no model key, no provider endpoint and no
generation path: GitHub is the only external service.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _csv(name: str, default: str = "") -> list[str]:
    raw = os.getenv(name, default) or ""
    return [part.strip() for part in raw.split(",") if part.strip()]


class Settings:
    github_token: str = (os.getenv("GITHUB_TOKEN") or "").strip()

    # Optional bearer key. Empty means the service is open (demo mode).
    api_key: str = (os.getenv("REPORANK_API_KEY") or "").strip()

    # MCP transport security. Empty means DNS-rebinding protection is off, which is
    # right for a public deployment; set a comma-separated host list to enable it.
    mcp_allowed_hosts: list[str] = _csv("MCP_ALLOWED_HOSTS")

    # Display cap vs analysis cap. We analyse more than we show so the ranker,
    # not recency/stars, decides what is relevant.
    max_repos: int = _int("MAX_REPOS", 14)
    max_analyze: int = _int("MAX_ANALYZE", 30)
    cache_ttl_seconds: int = _int("CACHE_TTL_SECONDS", 900)
    response_cache_ttl_seconds: int = _int("RESPONSE_CACHE_TTL_SECONDS", 600)
    request_timeout_seconds: int = _int("REQUEST_TIMEOUT_SECONDS", 20)
    readme_timeout_seconds: int = _int("README_TIMEOUT_SECONDS", 30)
    readme_concurrency: int = _int("README_CONCURRENCY", 5)

    # Abuse protection. Defaults are intentionally low for a public demo.
    rate_limit_per_min: int = _int("RATE_LIMIT_PER_MIN", 8)
    rate_limit_per_day: int = _int("RATE_LIMIT_PER_DAY", 200)
    trust_proxy: bool = (os.getenv("TRUST_PROXY") or "").lower() in {"1", "true", "yes"}
    allowed_origins: list[str] = _csv("ALLOWED_ORIGINS")

    max_jd_chars: int = _int("MAX_JD_CHARS", 20_000)


settings = Settings()
