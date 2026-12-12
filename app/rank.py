"""Hybrid ranking: must-have skill coverage + text relevance + quality signals.

The score is intentionally explainable: every component is reported back so the
UI (and the eval suite) can show *why* a project was ranked where it was. The
ranker only sees deterministic, source-grounded evidence.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime, timezone

from .grounding import outcome_metric
from .models import LeaveOffProject, ProjectCard, RankedProject, Requirements, ScoreBreakdown
from .skills import IMPLIES, canonicalize, mentions_skill

_STOP = {
    "the", "and", "for", "with", "that", "this", "your", "you", "our", "are", "was",
    "were", "will", "can", "have", "has", "had", "not", "but", "all", "any", "from",
    "into", "over", "under", "about", "more", "most", "such", "than", "then", "them",
    "they", "their", "its", "it's", "using", "use", "used", "work", "working", "build",
    "building", "built", "project", "projects", "app", "application", "code",
}
_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.\-]*")


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall((text or "").lower()) if len(t) >= 3 and t not in _STOP]


def _card_haystack(card: ProjectCard) -> str:
    return " ".join(
        [
            card.description,
            card.summary,
            " ".join(card.stack),
            " ".join(card.highlights),
            " ".join(card.metrics),
            " ".join(card.dependencies),
        ]
    ).lower()


def _stack_set(card: ProjectCard) -> set[str]:
    stack = set(canonicalize(card.stack))
    stack.update(canonicalize(_tokens(_card_haystack(card))))
    return stack


def _evidence_for(skill: str, card: ProjectCard) -> str:
    prefix = f"{skill} <-"
    for line in card.evidence:
        if line.startswith(prefix):
            return line
    return f"{skill} <- repo text"


def _quality(card: ProjectCard) -> float:
    stars = min(1.0, math.log1p(card.stars) / math.log1p(100))
    try:
        updated = datetime.fromisoformat(card.updated_at.replace("Z", "+00:00"))
        months = max(0.0, (datetime.now(timezone.utc) - updated).days / 30.4)
        recency = math.exp(-months / 18)
    except (ValueError, AttributeError):
        recency = 0.4
    docs = min(1.0, card.readme_chars / 1500)
    demo = 1.0 if card.has_demo else 0.0
    evidence = 1.0 if card.dependencies else 0.0
    return round(0.30 * stars + 0.22 * recency + 0.23 * docs + 0.15 * demo + 0.10 * evidence, 4)


def _tfidf_docs(texts: list[str]) -> list[Counter]:
    tokenised = [_tokens(t) for t in texts]
    df: Counter = Counter()
    for toks in tokenised:
        df.update(set(toks))
    total = max(1, len(tokenised))
    vectors: list[Counter] = []
    for toks in tokenised:
        vec: Counter = Counter()
        for tok, tf in Counter(toks).items():
            idf = math.log((total + 1) / (df[tok] + 1)) + 1.0
            vec[tok] = (1.0 + math.log(tf)) * idf
        vectors.append(vec)
    return vectors


def _cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0.0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _skill_coverage(card: ProjectCard, req: Requirements) -> tuple[float, list[str], list[str]]:
    stack = _stack_set(card)
    hay = _card_haystack(card)

    def hit(skill: str) -> bool:
        return skill in stack or mentions_skill(hay, skill, strict=True)

    must = req.must_have
    nice = req.nice_to_have
    hits_must = [s for s in must if hit(s)]
    hits_nice = [s for s in nice if hit(s)]
    missing = [s for s in must if s not in hits_must]

    if must:
        coverage = len(hits_must) / len(must)
    elif nice:
        coverage = 0.85 * (len(hits_nice) / len(nice))
    else:
        coverage = 0.0
    if nice and must:
        coverage = min(1.0, coverage + 0.06 * (len(hits_nice) / len(nice)))
    return round(coverage, 4), hits_must, missing


def _reason(card: ProjectCard, matched: list[str], missing: list[str], req: Requirements, rank: int) -> str:
    parts: list[str] = []
    if matched:
        parts.append(
            f"Directly hits {len(matched)}/{len(req.must_have)} must-haves ({', '.join(matched[:4])})"
        )
    elif req.must_have:
        parts.append("No direct must-have hits yet")
    if missing and rank <= 4:
        parts.append(f"missing {', '.join(missing[:3])}")
    if card.needs_readme:
        parts.append("README is thin, so claims are unverified")
    if card.has_demo:
        parts.append("live demo")
    outcome = next((m for m in card.metrics if outcome_metric(m)), "")
    if outcome:
        parts.append(f"quantified: {outcome}")
    if card.stars >= 25:
        parts.append(f"{card.stars} stars")
    sentence = "; ".join(parts[:3])
    return (sentence[0].upper() + sentence[1:] + ".") if sentence else ""


def rank_projects(cards: list[ProjectCard], req: Requirements) -> list[RankedProject]:
    texts = [_card_haystack(c) for c in cards] + [
        " ".join([req.role, *req.must_have, *req.nice_to_have, *req.keywords])
    ]
    vectors = _tfidf_docs(texts)
    jd_vec = vectors[-1]
    ranked: list[RankedProject] = []
    for card, vec in zip(cards, vectors[:-1]):
        skills, matched, missing = _skill_coverage(card, req)
        relevance = round(min(1.0, _cosine(vec, jd_vec) * 2.2), 4)
        quality = _quality(card)
        total = round(0.55 * skills + 0.30 * relevance + 0.15 * quality, 4)
        ranked.append(
            RankedProject(
                rank=0,
                name=card.name,
                url=card.url,
                summary=card.summary,
                score=round(total * 100, 1),
                breakdown=ScoreBreakdown(
                    skills=skills, relevance=relevance, quality=quality, total=total
                ),
                matched=matched,
                missing=missing,
                evidence=list(dict.fromkeys(_evidence_for(s, card) for s in matched))[:8],
                evidence_facts=list(card.evidence_facts),
                fact_sheet=card.fact_sheet,
                provenance=card.provenance,
                languages=dict(card.languages),
                readme_path=card.readme_path,
                readme_truncated=card.readme_truncated,
                needs_readme=card.needs_readme,
                weak_evidence=card.weak_evidence,
            )
        )
    ranked.sort(key=lambda p: p.breakdown.total, reverse=True)
    by_name = {c.name: c for c in cards}
    for i, project in enumerate(ranked):
        card = by_name[project.name]
        project.rank = i + 1
        project.reason = _reason(card, project.matched, project.missing, req, i + 1)
    return ranked


MIN_SKILL_COVERAGE = 0.15
MIN_SCORE = 25.0


def resume_worthy(card: ProjectCard, project: RankedProject) -> bool:
    """Junk repos stay out of the main shortlist and go to the leave-off list."""
    if card.weak_evidence:
        return False
    # Don't pad the shortlist with irrelevant projects just to reach max_repos.
    if project.breakdown.skills < MIN_SKILL_COVERAGE and project.score < MIN_SCORE:
        return False
    if card.needs_readme and not (card.dependencies or card.description):
        return False
    return True


def leave_off_projects(
    ranked: list[RankedProject], cards: list[ProjectCard], displayed_names: set[str]
) -> list[LeaveOffProject]:
    by_name = {c.name: c for c in cards}
    out: list[LeaveOffProject] = []
    for project in ranked:
        card = by_name.get(project.name)
        if not card or project.name in displayed_names:
            continue
        reason = ""
        if card.needs_readme:
            reason = (
                "README is missing or too short to verify claims. Add a description and a "
                "usage section before putting this on a resume."
            )
        elif card.weak_evidence:
            reason = (
                "Thin evidence: no README detail, dependency manifest, or concrete description."
            )
        elif project.breakdown.skills < MIN_SKILL_COVERAGE and project.score < MIN_SCORE:
            reason = (
                "Below the relevance cutoff: it matches at most one of this JD's must-have "
                "skills. Leave it off unless the role changes."
            )
        else:
            reason = (
                f"Outside the displayed shortlist (rank #{project.rank}, score {project.score}). "
                "Leave it off unless you need a filler project."
            )
        if reason:
            out.append(
                LeaveOffProject(
                    name=project.name,
                    url=project.url,
                    score=project.score,
                    reason=reason,
                    needs_readme=card.needs_readme,
                )
            )
    # Most actionable first: needs-README, then lowest score. Do NOT truncate:
    # displayed + leave_off must account for every analyzed repo, otherwise the
    # counts silently disagree (29 analyzed vs 12 + 16).
    out.sort(key=lambda p: (not p.needs_readme, p.score))
    return out


def global_gaps(projects: list[RankedProject], req: Requirements) -> list[str]:
    if not req.must_have:
        return ["No technical requirements detected - paste the full job description for better results."]
    covered = {skill for p in projects for skill in p.matched}
    missing = [skill for skill in req.must_have if skill not in covered]

    # Drop implied duplicates: if 'rag' is missing, don't also report 'llm',
    # 'embeddings' and 'information retrieval' (all implied by rag).
    primary: list[str] = []
    for skill in missing:
        implied_by_other = any(
            skill in IMPLIES.get(other, []) or skill == other
            for other in missing
            if other != skill
        )
        if not implied_by_other:
            primary.append(skill)
    return [
        f"No analyzed project shows {skill!r}. Leave it off the resume unless you have "
        "outside experience with it."
        for skill in primary
    ][:6]
