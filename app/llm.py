"""Async Groq client (OpenAI-compatible) with strict JSON + a hard failure mode.

Every LLM feature in this project is *optional*: if the call fails, times out or
the key is missing, callers fall back to deterministic heuristics. That keeps the
demo alive on a bad network and makes the eval suite reproducible.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .config import settings

log = logging.getLogger("reporank.llm")


class LLMResult:
    def __init__(
        self,
        data: dict[str, Any] | None,
        used: bool,
        error: str | None = None,
        *,
        usage: dict[str, int] | None = None,
        model: str | None = None,
    ):
        self.data = data
        self.used = used and data is not None
        self.error = error
        self.usage = usage or {}
        self.model = model


def _extract_json(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    if not text:
        return None
    # Models occasionally wrap JSON in fences or prose despite instructions.
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    if not text.startswith("{"):
        brace = text.find("{")
        end = text.rfind("}")
        if brace == -1 or end <= brace:
            return None
        text = text[brace : end + 1]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


async def chat_json(
    system: str,
    user: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 3000,
    reasoning_effort: str = "low",
    timeout: float | None = None,
) -> LLMResult:
    """Ask the model for a single JSON object. Never raises."""
    if not settings.llm_enabled:
        return LLMResult(None, used=False, error="no_api_key")

    payload = {
        "model": settings.groq_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        # gpt-oss burns completion tokens on hidden reasoning; keep it short so the
        # JSON document actually fits inside max_tokens.
        "reasoning_effort": reasoning_effort,
    }
    headers = {
        "Authorization": f"Bearer {settings.groq_api_key}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout or settings.request_timeout_seconds) as client:
            resp = await client.post(
                f"{settings.groq_base_url}/chat/completions", json=payload, headers=headers
            )
        if resp.status_code != 200:
            log.warning("Groq HTTP %s: %s", resp.status_code, resp.text[:300])
            return LLMResult(None, used=False, error=f"http_{resp.status_code}")
        body = resp.json()
        content = body["choices"][0]["message"].get("content") or ""
        data = _extract_json(content)
        if data is None:
            return LLMResult(
                None,
                used=False,
                error="unparseable_json",
                usage=body.get("usage") or {},
                model=body.get("model") or settings.groq_model,
            )
        return LLMResult(
            data,
            used=True,
            usage=body.get("usage") or {},
            model=body.get("model") or settings.groq_model,
        )
    except Exception as exc:  # noqa: BLE001 - optional feature, never break the request
        log.warning("Groq call failed: %s", exc)
        return LLMResult(None, used=False, error=type(exc).__name__)
