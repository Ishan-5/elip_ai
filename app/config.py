"""Runtime configuration, loaded once from environment / .env."""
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


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _csv(name: str, default: str = "") -> list[str]:
    raw = os.getenv(name, default) or ""
    return [part.strip() for part in raw.split(",") if part.strip()]


class Settings:
    groq_api_key: str = (os.getenv("GROQ_API_KEY") or "").strip()
    groq_model: str = (os.getenv("GROQ_MODEL") or "openai/gpt-oss-120b").strip()
    groq_base_url: str = (os.getenv("GROQ_BASE_URL") or "https://api.groq.com/openai/v1").rstrip("/")
    github_token: str = (os.getenv("GITHUB_TOKEN") or "").strip()

    # Display cap vs analysis cap. We analyse more than we show so the ranker,
    # not recency/stars, decides what is relevant.
    max_repos: int = _int("MAX_REPOS", 14)
    max_analyze: int = _int("MAX_ANALYZE", 30)
    cache_ttl_seconds: int = _int("CACHE_TTL_SECONDS", 900)
    response_cache_ttl_seconds: int = _int("RESPONSE_CACHE_TTL_SECONDS", 600)
    request_timeout_seconds: int = _int("REQUEST_TIMEOUT_SECONDS", 20)
    readme_timeout_seconds: int = _int("README_TIMEOUT_SECONDS", 30)
    readme_concurrency: int = _int("README_CONCURRENCY", 8)
    llm_timeout_seconds: int = _int("LLM_TIMEOUT_SECONDS", 45)
    # Optional pricing for the claim-judge eval. Zero means "tokens reported,
    # cost not priced" rather than inventing a vendor price.
    llm_input_cost_per_1m: float = _float("LLM_INPUT_COST_PER_1M", 0.0)
    llm_output_cost_per_1m: float = _float("LLM_OUTPUT_COST_PER_1M", 0.0)
    claim_judge_cache_dir: str = (
        os.getenv("CLAIM_JUDGE_CACHE_DIR") or str(ROOT / ".cache" / "claim_judge")
    )

    # Abuse protection. Defaults are intentionally low for a public demo.
    rate_limit_per_min: int = _int("RATE_LIMIT_PER_MIN", 8)
    rate_limit_per_day: int = _int("RATE_LIMIT_PER_DAY", 200)
    trust_proxy: bool = (os.getenv("TRUST_PROXY") or "").lower() in {"1", "true", "yes"}
    allowed_origins: list[str] = _csv("ALLOWED_ORIGINS")

    max_jd_chars: int = _int("MAX_JD_CHARS", 20_000)

    # Feature switches derived from config.
    @property
    def llm_enabled(self) -> bool:
        return bool(self.groq_api_key)


settings = Settings()
