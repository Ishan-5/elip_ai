"""Orchestration shared by the REST API and the MCP server.

The important ordering is:

1. fetch every usable repo (no popularity/recency pre-truncation),
2. attach README + dependency evidence to all of them,
3. score and rank all of them against the JD,
4. *then* choose what to display.

Step 4 is where the old version silently dropped a highly relevant but low-star
RAG project. Selection is now rank-driven, and every excluded repo is reported
with a reason instead of vanishing.
"""
from __future__ import annotations

import asyncio
import hashlib
import time

from .bullets import can_write_bullets, llm_bullets, template_bullets
from .config import settings
from .extract import build_cards, enrich_cards_with_llm
from .github import (
    GithubError,
    Skipped,
    attach_evidence,
    fetch_profile_bundle,
    parse_username,
)
from .jd import enrich_requirements_with_llm, heuristic_requirements
from .models import (
    GithubProfile,
    ProjectCard,
    RankMeta,
    RankResponse,
    Requirements,
    SkippedRepo,
)
from .rank import global_gaps, leave_off_projects, rank_projects, resume_worthy


def _project_card_by_name(cards: list[ProjectCard]) -> dict[str, ProjectCard]:
    return {c.name: c for c in cards}


def _profile_model(profile) -> GithubProfile:
    return GithubProfile(
        username=profile.username,
        name=profile.name or None,
        bio=profile.bio or None,
        avatar_url=profile.avatar_url or None,
        public_repos=profile.public_repos,
        followers=profile.followers,
        html_url=profile.html_url,
    )


# --- response cache (identical username + JD text) --------------------------
#
# A pasted JD usually contains whitespace/trailing differences, so we normalise
# it before hashing. The cache stores the serialised model, not the async task,
# which keeps it safe to share across concurrent requests.

_response_cache: dict[str, tuple[float, RankResponse]] = {}


def _cache_key(username: str, jd: str) -> str:
    normalised = " ".join((jd or "").split()).lower()
    digest = hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:16]
    return f"{username.lower()}:{digest}"


def _cache_get(key: str) -> RankResponse | None:
    hit = _response_cache.get(key)
    if not hit:
        return None
    ts, value = hit
    if time.time() - ts > settings.response_cache_ttl_seconds:
        _response_cache.pop(key, None)
        return None
    return value


def _cache_set(key: str, value: RankResponse) -> None:
    _response_cache[key] = (time.time(), value)
    if len(_response_cache) > 256:
        oldest = sorted(_response_cache.items(), key=lambda kv: kv[1][0])[:64]
        for k, _ in oldest:
            _response_cache.pop(k, None)


def clear_response_cache() -> None:
    _response_cache.clear()


# --- public entry points ----------------------------------------------------


async def analyze_github(github: str) -> tuple[GithubProfile, list[ProjectCard]]:
    username = parse_username(github)
    profile, repos, _skipped = await fetch_profile_bundle(username)
    if not repos:
        raise GithubError("No public, non-fork repositories found for this profile.")
    await attach_evidence(username, repos)
    cards = build_cards(repos)
    if settings.llm_enabled:
        await enrich_cards_with_llm(cards)
    return _profile_model(profile), cards


async def rank_for_jd(github: str, jd: str) -> RankResponse:
    started = time.perf_counter()
    jd = (jd or "").strip()
    if len(jd) < 40:
        raise GithubError("Paste a fuller job description (at least a few lines).")
    jd = jd[: settings.max_jd_chars]

    username = parse_username(github)
    cache_key = _cache_key(username, jd)
    cached = _cache_get(cache_key)
    if cached is not None:
        # Return a shallow copy so callers cannot mutate the cached object.
        warmed = cached.model_copy(deep=True)
        warmed.meta.cache_hit = True
        warmed.meta.elapsed_ms = int((time.perf_counter() - started) * 1000)
        return warmed

    profile, repos, skipped = await fetch_profile_bundle(username)
    if not repos:
        raise GithubError("No public, non-fork repositories found for this profile.")

    # Analysing every repo is cheap (raw.githubusercontent.com is not the API
    # rate limit) and it removes an entire class of silent false negatives.
    analyzed = repos[: settings.max_analyze]
    overflow = repos[settings.max_analyze :]
    await attach_evidence(username, analyzed)
    cards = build_cards(analyzed)
    if not cards:
        raise GithubError("Could not build project cards from this profile.")

    req: Requirements = heuristic_requirements(jd)
    llm_used = False
    notes: list[str] = []

    if settings.llm_enabled:
        extract_ok, jd_ok = await asyncio.gather(
            enrich_cards_with_llm(cards),
            enrich_requirements_with_llm(req, jd),
        )
        llm_used = bool(extract_ok or jd_ok)
        if not llm_used:
            notes.append("LLM call failed; used deterministic heuristics.")
    else:
        notes.append("LLM disabled (no GROQ_API_KEY): heuristic mode.")

    ranked = rank_projects(cards, req)
    gaps = global_gaps(ranked, req)

    by_name = _project_card_by_name(cards)
    shortlist = [
        p for p in ranked if resume_worthy(by_name[p.name], p)
    ][: settings.max_repos]
    displayed_names = {p.name for p in shortlist}
    # Compute leave-off while `rank` still reflects the global ordering.
    leave_off = leave_off_projects(ranked, cards, displayed_names)
    # Invariant: every analyzed repo is either displayed or explained in leave_off.
    # A silent cap here was the original "29 analyzed but 12 + 16" counting bug.
    accounted = len(shortlist) + len(leave_off)
    if accounted != len(cards):
        notes.append(
            f"COUNT MISMATCH: {len(cards)} analyzed, but {len(shortlist)} displayed + "
            f"{len(leave_off)} left off = {accounted}."
        )

    bullets_map: dict[str, list[str]] = {}
    if settings.llm_enabled:
        try:
            bullets_map = await llm_bullets(cards, shortlist, req.role, req.must_have)
        except Exception:  # noqa: BLE001 - bullets are cosmetic, never fail the request
            bullets_map = {}

    no_bullets = 0
    for index, project in enumerate(shortlist, start=1):
        project.rank = index
        card = by_name.get(project.name)
        project.bullets = (
            bullets_map.get(project.name)
            or (template_bullets(card, project.matched) if card else [])
        )
        if not project.bullets:
            no_bullets += 1

    # Repos beyond the analysis cap and repos GitHub told us to skip both go in
    # one honest "not considered" bucket.
    skipped_models = [
        SkippedRepo(name=s.name, url=s.url, reason=s.reason) for s in skipped
    ]
    for repo in overflow:
        skipped_models.append(
            SkippedRepo(
                name=repo.name,
                url=repo.url,
                reason=(
                    f"beyond the {settings.max_analyze}-repo analysis cap; not scored. "
                    "Raise MAX_ANALYZE to include it."
                ),
            )
        )

    if no_bullets:
        notes.append(
            f"{no_bullets} shortlisted project(s) have no bullets because the evidence was too thin."
        )
    notes.append(
        f"Analyzed {len(cards)} repos: {len(shortlist)} displayed, "
        f"{len(leave_off)} left off; {len(skipped_models)} not considered (see skipped)."
    )

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    response = RankResponse(
        profile=_profile_model(profile),
        requirements=req,
        projects=shortlist,
        gaps=gaps,
        skipped=skipped_models,
        leave_off=leave_off,
        meta=RankMeta(
            llm_used=llm_used,
            embeddings_used=False,
            repos_found=profile.public_repos,
            repos_analyzed=len(cards),
            projects_displayed=len(shortlist),
            projects_left_off=len(leave_off),
            repos_skipped=len(skipped_models),
            elapsed_ms=elapsed_ms,
            cache_hit=False,
            notes=notes,
        ),
    )
    _cache_set(cache_key, response.model_copy(deep=True))
    return response
