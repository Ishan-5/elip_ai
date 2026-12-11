"""Deterministic resume-project matching against analysed GitHub repos.

Elip already parses resumes, so this module receives ``{title, bullets, repo?}``
records and does no parsing of its own. It also never reads bullet text: bullets
are untrusted prose and must not be able to steer matching.

The matching rules are deliberately narrow:

1. an explicit repo hint (URL, ``owner/name``, or repo name), otherwise
2. an exact title match after normalisation, otherwise
3. a near-exact title match where only punctuation/generic suffixes differ.

If more than one repo fits, the answer is ``"ambiguous"`` plus the candidate
names. We never pick one, because a wrong resume/repo pairing is worse than an
honest "I need you to disambiguate".
"""
from __future__ import annotations

import re

from .models import ProjectCard, ResumeMatch, ResumeProject

# Generic words that distinguish a repo from its title but not the underlying
# project: "LLM Router" and "llm-router-demo" are the same project.
_GENERIC = {
    "a", "an", "the", "project", "projects", "app", "application", "repo",
    "repository", "demo", "service", "api", "tool", "platform", "system",
}


def _plain(text: str) -> str:
    """Normalise symbols that mean the same thing: 'R&D' == 'R and D'."""
    return re.sub(r"\s+", " ", (text or "").replace("&", " and ")).strip()


def _key(text: str) -> str:
    """Case/punctuation-insensitive key: 'LLM Router' -> 'llmrouter'."""
    return re.sub(r"[^a-z0-9]+", "", _plain(text).lower())


def _title_tokens(text: str) -> set[str]:
    # Split camelCase before folding case, so "SmartMeal" and "smart-meal"
    # produce the same words for the near-exact comparison.
    expanded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text or "")
    words = re.split(r"[^a-z0-9]+", _plain(expanded).lower())
    return {w for w in words if w and w not in _GENERIC}


def _repo_name_from_hint(hint: str) -> str:
    """Last path segment of a URL, owner/name, or bare repo name."""
    value = (hint or "").strip()
    value = re.sub(r"^https?://", "", value, flags=re.I)
    value = re.sub(r"^(www\.)?github\.com/", "", value, flags=re.I)
    value = re.split(r"[?#]", value, maxsplit=1)[0].strip("/")
    value = re.sub(r"\.git$", "", value, flags=re.I)
    parts = [p for p in value.split("/") if p]
    return parts[-1] if parts else ""


def _hint_matches(hint: str, card: ProjectCard) -> bool:
    repo = _repo_name_from_hint(hint)
    if not repo:
        return False
    card_repo = _repo_name_from_hint(card.url)
    return _key(repo) in {_key(card.name), _key(card_repo)}


def _near_exact(title: str, name: str) -> bool:
    """Same words after dropping punctuation and generic suffixes."""
    a = _title_tokens(title)
    b = _title_tokens(name)
    return bool(a) and a == b


def repo_hint_matches(hint: str, cards: list[ProjectCard]) -> list[ProjectCard]:
    """Public helper for claim -> repo resolution (same hint rules as resumes)."""
    return [c for c in cards if _hint_matches(hint, c)]


def repos_mentioned_in_text(text: str, cards: list[ProjectCard]) -> list[ProjectCard]:
    """Repos whose name appears as a word-ish substring of the claim.

    Short names (<=4 normalised chars) are ignored: matching "api" inside
    "capacity" would be a false attribution.
    """
    haystack = _key(text)
    return [c for c in cards if len(_key(c.name)) >= 5 and _key(c.name) in haystack]


def _matched(project: ResumeProject, card: ProjectCard, reason: str) -> ResumeMatch:
    return ResumeMatch(
        title=project.title,
        status="matched",
        repo=card.name,
        repo_url=card.url,
        match_reason=reason,
    )


def _ambiguous(project: ResumeProject, cards: list[ProjectCard], reason: str) -> ResumeMatch:
    return ResumeMatch(
        title=project.title,
        status="ambiguous",
        candidates=[c.name for c in cards],
        match_reason=reason,
    )


def _unmatched(
    project: ResumeProject, reason: str = "no_match", *, resume_complete: bool = False
) -> ResumeMatch:
    # Without a hint we cannot tell whether the repo exists but was not matched,
    # or the project genuinely is not on GitHub. Only a complete list upgrades
    # "unmatched" to "missing".
    status = "missing" if resume_complete else "unmatched"
    return ResumeMatch(title=project.title, status=status, match_reason=reason)


def match_resume_projects(
    resume_projects: list[ResumeProject],
    cards: list[ProjectCard],
    *,
    resume_complete: bool = False,
) -> list[ResumeMatch]:
    """Match each parsed resume project to at most one analysed repo.

    The result order mirrors the input order. ``status`` is one of matched,
    missing, ambiguous, unmatched. A no-match is only "missing" when we have an
    explicit repo hint that failed, or when the caller declares the resume list
    complete; otherwise it stays "unmatched" (cannot tell).
    """
    matches: list[ResumeMatch] = []
    for project in resume_projects:
        if project.repo:
            hits = [c for c in cards if _hint_matches(project.repo, c)]
            if len(hits) == 1:
                matches.append(_matched(project, hits[0], "repo_hint"))
            elif len(hits) > 1:
                matches.append(_ambiguous(project, hits, "ambiguous_repo_hint"))
            else:
                # An explicit hint that matches nothing is not permission to
                # fall back to title matching. It is genuinely missing.
                matches.append(
                    _unmatched(project, "repo_hint_not_found", resume_complete=True)
                )
            continue

        exact = [c for c in cards if _key(project.title) == _key(c.name)]
        if len(exact) == 1:
            matches.append(_matched(project, exact[0], "exact_title"))
            continue
        if len(exact) > 1:
            matches.append(_ambiguous(project, exact, "ambiguous_title"))
            continue

        near = [c for c in cards if _near_exact(project.title, c.name)]
        if len(near) == 1:
            matches.append(_matched(project, near[0], "near_exact_title"))
        elif len(near) > 1:
            matches.append(_ambiguous(project, near, "ambiguous_title"))
        else:
            matches.append(_unmatched(project, resume_complete=resume_complete))
    return matches
