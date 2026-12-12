"""Parse a job description into structured requirements.

The parser is deliberately permissive about layout: real postings put
requirements in short prose lines, not only bullet lists ("Embeddings", "SQL and
APIs", "Worked with RAG pipelines or LLM evals").
"""
from __future__ import annotations

import re

from .models import Requirements
from .skills import canonicalize, extract_skills

_MUST_HEADER = re.compile(
    r"(requirements?|must[- ]haves?|qualifications?|what you'?ll need|what we'?re looking for|"
    r"you have|you bring|skills?|about you|who you are|responsibilit|they'?ll screen for|"
    r"what you'?d do)",
    re.I,
)
_NICE_HEADER = re.compile(r"(nice[- ]to[- ]haves?|bonus|preferred|good to have|pluses|plus points)", re.I)

# Section headings are matched exactly (after normalising punctuation) so that a
# requirement such as "Strong communication skills" is kept as content instead of
# being mistaken for a "Skills" header.
_MUST_HEADINGS = {
    "requirement", "requirements", "must have", "must haves", "must-have", "must-haves",
    "qualification", "qualifications", "required qualifications", "preferred qualifications",
    "minimum qualifications", "basic qualifications", "what you'll need", "what you will need",
    "what we're looking for", "what we are looking for", "what they're looking for",
    "you have", "you bring", "skills", "skills they want", "skills we want", "skills required",
    "required skills", "technical skills", "core skills", "must have skills", "must-have skills",
    "about you", "who you are", "responsibility", "responsibilities", "what you'll do",
    "what you'd do", "what you will do", "they'll screen for", "the role", "job requirements",
    "what we need", "what you need",
}
_NICE_HEADINGS = {
    "nice to have", "nice to haves", "nice-to-have", "nice-to-haves", "bonus",
    "bonus points", "preferred", "preferred skills", "good to have", "pluses", "plus points",
}


def _normalise_heading(line: str) -> str:
    text = line.strip().rstrip(":").strip().lower()
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    return re.sub(r"\s+", " ", text)


def _heading_kind(line: str) -> str:
    """Return 'must', 'nice' or '' for a heading-looking line."""
    text = _normalise_heading(line)
    if text in _NICE_HEADINGS or _NICE_HEADER.search(text):
        return "nice"
    if text in _MUST_HEADINGS:
        return "must"
    # A short line ending in a colon is a conventional section heading.
    if line.strip().endswith(":") and len(text) <= 40 and _MUST_HEADER.search(text):
        return "must"
    return ""
_TITLES = re.compile(
    r"(software engineer|backend engineer|frontend engineer|full[- ]stack engineer|"
    r"machine learning engineer|ml engineer|ai engineer|data engineer|data scientist|"
    r"research engineer|devops engineer|platform engineer|product engineer|"
    r"software development engineer|sde|intern)",
    re.I,
)
_SENIORITY = [
    ("intern", re.compile(r"\bintern(ship)?\b", re.I)),
    ("junior", re.compile(r"\b(junior|fresher|entry[- ]level|graduate)\b", re.I)),
    ("senior", re.compile(r"\b(senior|sr\.?)\b", re.I)),
    ("staff+", re.compile(r"\b(staff|principal|lead|architect|head of)\b", re.I)),
]


def _sections(text: str) -> tuple[str, str]:
    must_lines: list[str] = []
    nice_lines: list[str] = []
    mode = "must"
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        kind = _heading_kind(line)
        if kind:
            mode = kind
            continue
        if line.startswith(("-", "*", "•")) or re.match(r"^\d+[.)]", line):
            line = re.sub(r"^(?:[-*+•]|\d+[.)])\s*", "", line)
        # Keep short prose lines too: "Embeddings" is a requirement, not a header.
        (nice_lines if mode == "nice" else must_lines).append(line)
    return "\n".join(must_lines), "\n".join(nice_lines)


def _role(text: str) -> str:
    m = _TITLES.search(text)
    if not m:
        return ""
    start = max(0, m.start() - 40)
    snippet = re.sub(r"\s+", " ", text[start : m.end() + 40]).strip()
    return snippet[:100]


def _seniority(text: str) -> str:
    for label, pattern in _SENIORITY:
        if pattern.search(text):
            return label
    return "unknown"


def heuristic_requirements(text: str) -> Requirements:
    text = text[:20_000]
    must_text, nice_text = _sections(text)
    must = canonicalize(extract_skills(must_text, strict=False))
    nice = [
        s for s in canonicalize(extract_skills(nice_text, strict=False)) if s not in must
    ]
    all_skills = canonicalize(extract_skills(text, strict=False))
    if not must:
        must = all_skills[:12]
    nice = [s for s in nice if s not in must][:10]
    return Requirements(
        role=_role(text),
        seniority=_seniority(text),
        must_have=must[:12],
        nice_to_have=nice,
        keywords=[],
    )
