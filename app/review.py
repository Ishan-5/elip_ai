"""Review one resume project against one public repository.

This is verification plus structured advice. It never writes resume wording: every
hint is an action (``add_metric``, ``add_tool``, ``fix_number``,
``soften_or_remove``) attached to a verbatim span. Bullets are personal data and
are never logged, cached or written to disk.
"""
from __future__ import annotations

import re

from .claims import tokenize, verify_claim
from .config import settings
from .extract import _METRIC
from .models import (
    ClaimSpan,
    ClaimVerdict,
    ProjectCard,
    ResumeProject,
    ResumeProjectReview,
    RewriteHint,
    UnusedFact,
)
from .resume import match_resume_projects
from .service import analyze_github

MAX_HINTS = 12
MAX_UNUSED = 8


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _bullet_text(project: ResumeProject) -> str:
    return " \n".join(project.bullets)


def _mentioned(text: str, bullets: str) -> bool:
    key = _key(text)
    if key and key in _key(bullets):
        return True
    tokens = set(tokenize(text))
    return bool(tokens) and tokens <= set(tokenize(bullets))


def _jd_tokens(jd: str | None) -> set[str]:
    return set(tokenize(jd or ""))


def _overlap(text: str, jd_tokens: set[str]) -> int:
    return len(set(tokenize(text)) & jd_tokens)


def _tool_span(card: ProjectCard, tool: str) -> ClaimSpan:
    """A README line for a tool the bullets omit.

    ``unused_strong_facts`` is README-backed by contract, so a tool that only
    appears in a manifest is not offered as a resume bullet ingredient.
    """
    pattern = re.compile(
        r"(?<![\w+#.-])" + re.escape(tool) + r"(?![\w+#-])(?!\.\w)", re.I
    )
    for line in (card.readme or "").splitlines():
        if line.strip() and pattern.search(line):
            return ClaimSpan(source="readme", text=line.strip())
    return ClaimSpan(source="readme", text="")


def _unused_facts(
    card: ProjectCard, project: ResumeProject, jd: str | None
) -> list[UnusedFact]:
    bullets = _bullet_text(project)
    jd_tokens = _jd_tokens(jd)
    facts: list[UnusedFact] = []
    seen: set[str] = set()

    metric_texts: list[tuple[str, str, int, int]] = []
    for fact in card.evidence_facts:
        if _METRIC.search(fact.fact):
            metric_texts.append((fact.fact, fact.span, fact.start, fact.end))
    for metric in card.metrics:
        if not any(_key(metric) == _key(item[0]) for item in metric_texts):
            index = (card.readme or "").find(metric)
            if index >= 0:
                metric_texts.append((metric, metric, index, index + len(metric)))
    for text, span, start, end in metric_texts:
        key = _key(text)
        if not key or key in seen or _mentioned(text, bullets):
            continue
        seen.add(key)
        facts.append(
            UnusedFact(
                kind="metric",
                text=text,
                source="readme",
                span=span,
                start=start,
                end=end,
                jd_overlap=_overlap(text, jd_tokens),
            )
        )

    for tool in card.dependencies:
        key = _key(tool)
        if not key or key in seen or _mentioned(tool, bullets):
            continue
        span = _tool_span(card, tool)
        if not span.text:
            continue
        seen.add(key)
        facts.append(
            UnusedFact(
                kind="tool",
                text=tool,
                source=span.source,
                span=span.text,
                jd_overlap=_overlap(tool, jd_tokens),
            )
        )

    facts.sort(
        key=lambda fact: (
            -fact.jd_overlap,
            0 if fact.kind == "metric" else 1,
            fact.text.lower(),
            fact.span,
        )
    )
    return facts[:MAX_UNUSED]


def _rewrite_hints(
    bullets: list[ClaimVerdict],
    unused: list[UnusedFact],
) -> list[RewriteHint]:
    hints: list[RewriteHint] = []
    unused_metrics = [fact for fact in unused if fact.kind == "metric"]
    unused_tools = [fact for fact in unused if fact.kind == "tool"]

    for index, verdict in enumerate(bullets):
        if verdict.verdict == "contradicted":
            action = "fix_number" if verdict.fault_type == "number_mismatch" else "soften_or_remove"
            detail = (
                "The README reports a materially different number for this metric; "
                "correct the number or remove the claim."
                if action == "fix_number"
                else "The README explicitly negates this tool or behaviour; remove or "
                "correct the claim."
            )
            hints.append(
                RewriteHint(
                    action=action,
                    detail=detail,
                    bullet_index=index,
                    evidence_spans=list(verdict.evidence_spans),
                )
            )
        elif verdict.verdict == "not_evidenced":
            if verdict.fault_type == "unverified_tool" and unused_tools:
                tool = unused_tools[0]
                hints.append(
                    RewriteHint(
                        action="add_tool",
                        detail=(
                            f"The bullet's tool is unverified. The repo's evidence does "
                            f"show {tool.text!r}; add it only if the bullet is about that "
                            "work."
                        ),
                        bullet_index=index,
                        evidence_spans=[ClaimSpan(source=tool.source, text=tool.span)],
                    )
                )
            else:
                hints.append(
                    RewriteHint(
                        action="soften_or_remove",
                        detail=(
                            "No README or dependency evidence supports this specific "
                            "claim; soften it to what the project shows or remove it."
                        ),
                        bullet_index=index,
                        evidence_spans=list(verdict.evidence_spans),
                    )
                )
        if verdict.unverified_scope:
            hints.append(
                RewriteHint(
                    action="soften_or_remove",
                    detail=(
                        "The README does not support this scope wording ("
                        + ", ".join(repr(term) for term in verdict.unverified_scope)
                        + "); soften or remove it. This is a warning, not an accusation."
                    ),
                    bullet_index=index,
                    evidence_spans=list(verdict.evidence_spans),
                )
            )
        if len(hints) >= MAX_HINTS:
            return hints[:MAX_HINTS]

    for fact in unused_metrics[:2]:
        hints.append(
            RewriteHint(
                action="add_metric",
                detail=(
                    "This README metric is not in the bullets; consider adding it with "
                    "the supplied source span."
                ),
                evidence_spans=[ClaimSpan(source="readme", text=fact.span)],
            )
        )
        if len(hints) >= MAX_HINTS:
            break
    return hints[:MAX_HINTS]


async def review_resume_project(
    github: str,
    resume_project: ResumeProject,
    jd: str | None = None,
) -> ResumeProjectReview:
    """Review one parsed resume project against its matched public repo.

    A missing or ambiguous repo match returns ``matched=False`` with a reason and
    candidates rather than guessing. Bullet text is never echoed anywhere except
    back to the caller in this response.
    """
    profile, cards = await analyze_github(github)
    jd_text = (jd or "").strip()[: settings.max_jd_chars]
    match = match_resume_projects([resume_project], cards)[0]
    result = ResumeProjectReview(
        github=profile.username,
        matched=match.status == "matched",
        match_reason=match.match_reason,
        candidates=list(match.candidates),
        jd_used=bool(jd_text),
        reason="" if match.status == "matched" else match.match_reason,
    )
    if not match.repo:
        return result

    card = next((card for card in cards if card.name == match.repo), None)
    if card is None:
        result.reason = "repo_not_in_analyzed_profile"
        return result

    result.repo = card.name
    result.repo_url = card.url
    bullets = [verify_claim(text, card) for text in resume_project.bullets]
    for verdict in bullets:
        verdict.repo = card.name
    unused = _unused_facts(card, resume_project, jd_text)
    result.bullets = bullets
    result.unused_strong_facts = unused
    result.unsupported_claims = [
        verdict.text for verdict in bullets if verdict.verdict == "not_evidenced"
    ]
    result.contradicted_claims = [
        verdict.text for verdict in bullets if verdict.verdict == "contradicted"
    ]
    result.rewrite_hints = _rewrite_hints(bullets, unused)
    return result
