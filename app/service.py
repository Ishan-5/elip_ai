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

import hashlib
import time

from .claims import verify_claim
from .config import settings
from .extract import build_cards
from .github import (
    GithubError,
    Skipped,
    attach_evidence,
    fetch_dependency_files,
    fetch_head_sha,
    fetch_languages,
    fetch_profile_bundle,
    fetch_readme,
    fetch_repo_meta,
    parse_username,
)
from .jd import heuristic_requirements
from .models import (
    Claim,
    ClaimMeta,
    ClaimReport,
    ClaimSpan,
    ClaimVerdict,
    GithubProfile,
    ProjectCard,
    RankCounts,
    RankMeta,
    RankResponse,
    Requirements,
    ResumeMatch,
    ResumeProject,
    ResumeProjectReview,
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
    analyzed = repos[: settings.max_analyze]
    await attach_evidence(username, analyzed)
    cards = build_cards([r for r in analyzed if not r.empty])
    return _profile_model(profile), cards


async def analyze_repo(github: str, repo: str) -> ProjectCard:
    """Fetch and analyse exactly one public repo, in the same shape as a card.

    Used by the demo's live repo mode and by ``scripts/verify_file.py``. Forks,
    archived repos and empty repos are rejected with the same reasons as the
    profile flow, and the default branch comes from the API.
    """
    owner = parse_username(github)
    meta = await fetch_repo_meta(owner, repo)
    if meta.fork or meta.archived or meta.empty:
        raise GithubError(
            f"{meta.name} is skipped by the main flow (fork, archived or empty repo).",
            "repo_skipped",
        )
    readme, path = await fetch_readme(owner, repo, meta.default_branch)
    meta.readme = readme
    meta.readme_path = path
    meta.dependency_files = await fetch_dependency_files(
        owner, repo, meta.default_branch
    )
    meta.languages = await fetch_languages(owner, repo)
    meta.head_sha = await fetch_head_sha(owner, repo, meta.default_branch)
    return build_cards([meta])[0]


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
    # A repo with no commits returns 409 from the branches endpoint. It is data
    # ("empty"), not a request failure, so it becomes a skipped entry.
    empty = [r for r in analyzed if r.empty]
    cards = build_cards([r for r in analyzed if not r.empty])

    req: Requirements = heuristic_requirements(jd)
    notes: list[str] = []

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
            matched_titles=[
                match.title for match in resume_matches if match.status == "matched"
            ],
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

    for index, project in enumerate(shortlist, start=1):
        project.rank = index
        card = by_name.get(project.name)
        if card:
            project.evidence_facts = list(card.evidence_facts)
            project.fact_sheet = card.fact_sheet
            project.provenance = card.provenance
            project.languages = dict(card.languages)
            project.readme_path = card.readme_path
            project.readme_truncated = card.readme_truncated
        else:
            project.evidence_facts = []
        if resume_projects:
            if project.name in matched_repos:
                project.resume_status = "matched"
            elif project.name in ambiguous_candidates:
                project.resume_status = "ambiguous"
            elif resume_complete:
                project.resume_status = "missing"
            else:
                project.resume_status = "unmatched"
        if project.resume_status == "matched":
            project.suggested_action = (
                "rewrite"
                if card and (card.needs_readme or not card.evidence_facts)
                else "keep"
            )
        elif project.resume_status == "missing":
            # Only a complete resume list proves a repo is actually missing.
            project.suggested_action = "add"
        else:
            # An incomplete list cannot distinguish "missing" from "not listed";
            # ask the user to add it or check the resume rather than asserting.
            project.suggested_action = (
                "add_or_check" if project.evidence_facts else "rewrite"
            )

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
                code="over_max_analyze",
            )
        )
    for repo in empty:
        skipped_models.append(
            SkippedRepo(
                name=repo.name,
                url=repo.url,
                reason="empty repo (409 on commits)",
                code="empty_repo",
            )
        )

    thin = sum(1 for project in shortlist if not project.evidence_facts)
    if thin:
        notes.append(
            f"{thin} shortlisted project(s) have no verbatim evidence facts because the "
            "README evidence was too thin."
        )
    notes.append(
        f"Analyzed {len(cards)} repos: {len(shortlist)} displayed, "
        f"{len(leave_off)} left off; {len(skipped_models)} not considered (see skipped)."
    )

    # Every public repo the API returned must be in exactly one bucket. Found
    # counts repo objects returned across all pages, before filtering; analyzed
    # repos split into displayed + left off, and skipped carries a reason each.
    found = profile.repos_returned or (len(repos) + len(skipped))
    displayed = len(shortlist)
    left_off_count = len(leave_off)
    skipped_count = len(skipped_models)
    balanced = found == displayed + left_off_count + skipped_count
    if not balanced:
        notes.append(
            f"COUNT MISMATCH: {found} repos returned, but {displayed} displayed + "
            f"{left_off_count} left off + {skipped_count} skipped = "
            f"{displayed + left_off_count + skipped_count}."
        )
    bucket_names = (
        [p.name for p in shortlist]
        + [p.name for p in leave_off]
        + [s.name for s in skipped_models]
    )
    if len(bucket_names) != len(set(bucket_names)):
        notes.append("COUNT MISMATCH: a repo appears in more than one bucket.")
    counts = RankCounts(
        found=found,
        displayed=displayed,
        left_off=left_off_count,
        skipped=skipped_count,
        balanced=balanced,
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
            embeddings_used=False,
            repos_found=found,
            repos_analyzed=len(cards),
            projects_displayed=displayed,
            projects_left_off=left_off_count,
            repos_skipped=skipped_count,
            counts=counts,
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


async def review_resume_project(
    github: str,
    resume_project: ResumeProject,
    jd: str | None = None,
) -> ResumeProjectReview:
    """Review one parsed resume project against its matched public repo.

    The implementation lives in ``app.review``; the import is local so the two
    orchestration modules never import each other at module load time.
    """
    from .review import review_resume_project as _review

    return await _review(github, resume_project, jd)


async def verify_claims_for_profile(github: str, claims: list[Claim]) -> ClaimReport:
    """Verify already-parsed resume claims against a public GitHub profile.

    Verification is deterministic: every verdict is backed by a verbatim span of
    the claim, the canonical README, or a dependency manifest. Claim text is
    personal data; it is never logged, cached or written to disk.
    """
    started = time.perf_counter()
    profile, cards = await analyze_github(github)
    verdicts: list[ClaimVerdict] = []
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
        verdict = verify_claim(claim.text, card)
        verdict.repo = card.name
        verdicts.append(verdict)

    return ClaimReport(
        profile=_profile_model(profile),
        claims=verdicts,
        meta=ClaimMeta(
            embeddings_used=False,
            repos_analyzed=len(cards),
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        ),
    )
