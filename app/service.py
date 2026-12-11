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
from .claim_judge import estimate_cost, verify_claim_with_judge
from .claims import verify_claim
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
    Claim,
    ClaimMeta,
    ClaimReport,
    ClaimSpan,
    ClaimVerdict,
    GithubProfile,
    ProjectCard,
    RankMeta,
    RankResponse,
    Requirements,
    ResumeMatch,
    ResumeProject,
    ResumeSummary,
    SkippedRepo,
)
from .rank import global_gaps, leave_off_projects, rank_projects, resume_worthy
from .resume import match_resume_projects, repo_hint_matches, repos_mentioned_in_text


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


async def rank_for_jd(
    github: str,
    jd: str,
    resume_projects: list[ResumeProject] | None = None,
    resume_complete: bool = False,
) -> RankResponse:
    started = time.perf_counter()
    jd = (jd or "").strip()
    if len(jd) < 40:
        raise GithubError("Paste a fuller job description (at least a few lines).")
    jd = jd[: settings.max_jd_chars]

    username = parse_username(github)
    # Resume projects are personal data. Never read or write the response cache
    # when they are present; the cache key would otherwise cover personal text.
    use_cache = not resume_projects
    cache_key = _cache_key(username, jd)
    if use_cache:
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

    resume_matches: list[ResumeMatch] = []
    resume_summary: ResumeSummary | None = None
    matched_repos: set[str] = set()
    ambiguous_candidates: set[str] = set()
    if resume_projects:
        resume_matches = match_resume_projects(
            resume_projects, cards, resume_complete=resume_complete
        )
        matched_repos = {
            match.repo for match in resume_matches if match.status == "matched" and match.repo
        }
        ambiguous_candidates = {
            candidate
            for match in resume_matches
            if match.status == "ambiguous"
            for candidate in match.candidates
        }
        resume_summary = ResumeSummary(
            matched=sorted(matched_repos),
            missing_resume_projects=[
                match.title for match in resume_matches if match.status == "missing"
            ],
            ambiguous=[match.title for match in resume_matches if match.status == "ambiguous"],
            unmatched_resume_projects=[
                match.title for match in resume_matches if match.status == "unmatched"
            ],
        )
        if resume_complete:
            resume_summary.missing_from_resume = [
                project.name for project in shortlist if project.name not in matched_repos
            ]
        else:
            resume_summary.note = (
                "Resume project list is incomplete, so repos not mentioned are marked "
                "'unmatched', not 'missing'."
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
        if resume_projects:
            if project.name in matched_repos:
                project.resume_status = "matched"
            elif project.name in ambiguous_candidates:
                project.resume_status = "ambiguous"
            elif resume_complete:
                project.resume_status = "missing"
            else:
                project.resume_status = "unmatched"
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
        resume_matches=resume_matches,
        resume_summary=resume_summary,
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
    if use_cache:
        _cache_set(cache_key, response.model_copy(deep=True))
    return response


def _resolve_claim_card(
    claim: Claim, cards: list[ProjectCard]
) -> tuple[ProjectCard | None, str]:
    """Pick one repo for a claim, or explain why we refuse to guess."""
    if claim.repo:
        hits = repo_hint_matches(claim.repo, cards)
        if len(hits) == 1:
            return hits[0], ""
        if len(hits) > 1:
            return None, f"Repo hint matched {len(hits)} projects; add a more specific hint."
        return None, "No analyzed public repo matches the supplied repo hint."

    mentioned = repos_mentioned_in_text(claim.text, cards)
    if len(mentioned) == 1:
        return mentioned[0], ""
    if len(mentioned) > 1:
        return None, "The claim names multiple repos; add a repo hint."

    supported: list[ProjectCard] = []
    contradicted: list[ProjectCard] = []
    for card in cards:
        verdict = verify_claim(claim.text, card)
        if verdict.verdict == "supported":
            supported.append(card)
        elif verdict.verdict == "contradicted":
            contradicted.append(card)
    if len(supported) == 1 and not contradicted:
        return supported[0], ""
    if len(contradicted) == 1 and not supported:
        return contradicted[0], ""
    if len(supported) + len(contradicted) > 1:
        return None, "The claim fits more than one repo; add a repo hint."
    return None, "No analyzed repo has evidence for this claim; add a repo hint."


async def verify_claims_for_profile(github: str, claims: list[Claim]) -> ClaimReport:
    """Verify already-parsed resume claims against a public GitHub profile.

    The deterministic verifier runs first. The optional LLM judge is consulted
    only for claims it leaves as ``not_evidenced``, and a judge span must be an
    exact README substring. Claim text is sent one claim at a time, never as a
    full resume, and the disk cache is keyed by a hash rather than the text.
    """
    started = time.perf_counter()
    profile, cards = await analyze_github(github)
    verdicts: list[ClaimVerdict] = []
    llm_used = False
    llm_calls = 0
    llm_cost = 0.0
    for claim in claims:
        card, reason = _resolve_claim_card(claim, cards)
        if card is None:
            verdicts.append(
                ClaimVerdict(
                    text=claim.text,
                    repo=claim.repo,
                    verdict="not_evidenced",
                    reason=reason,
                    claim_span=ClaimSpan(source="claim", text=claim.text),
                )
            )
            continue
        verdict, outcome = await verify_claim_with_judge(claim.text, card)
        verdict.repo = card.name
        llm_used = llm_used or outcome.used
        llm_calls += outcome.calls
        llm_cost += estimate_cost(outcome.usage)
        verdicts.append(verdict)

    notes: list[str] = []
    if not settings.llm_enabled:
        notes.append("LLM judge disabled (no GROQ_API_KEY): deterministic only.")
    return ClaimReport(
        profile=_profile_model(profile),
        claims=verdicts,
        meta=ClaimMeta(
            llm_used=llm_used,
            llm_calls=llm_calls,
            llm_cost_usd=round(llm_cost, 6),
            embeddings_used=False,
            repos_analyzed=len(cards),
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            notes=notes,
        ),
    )
