"""Deterministic checks that a sentence is supported by a project's own data.

READMEs are untrusted input. These helpers are the last line of defence against
attributing an upstream router's features to a thin demo:

* numbers and performance claims must appear in the source text;
* a first-person claim that says "implemented X" is rejected when the README
  describes X as an upstream/observed capability ("does not import", "consumes
  ... over HTTP", a "What it proves" section) and the dependencies do not
  support X.
"""
from __future__ import annotations

import re

from .models import ProjectCard

_OUTCOME = re.compile(
    r"(?i)(?:%|\bx\b|accuracy|recall|precision|f1|latency|users|customers|downloads|"
    r"installs|requests|qps|rps|faster|reduced|cheaper|cost|savings|saved|tests?)"
)
_IMPL_VERB = re.compile(
    r"(?i)^\W*(built|implemented|designed|developed|created|engineered|added|integrated|"
    r"trained|evaluated|deployed|shipped|architected|productionized|refactored|rebuilt|"
    r"optimized|scaled|automated|containerized|migrated|benchmarked)\b"
)
_ATTRIBUTION = re.compile(
    r"(?i)(?:\b(?:does not|doesn't|do not|don't)\s+(?:import|depend|include|implement|"
    r"contain|bundle|host|run)\b)|(?:\b(?:consumes?|calls?|wraps?|client for)\b.{0,60}"
    r"\bover\s+http\b)|\bpowered by\b|\bdemo only\b|\bnot implemented\b"
)
_OBSERVED_HEADING = re.compile(
    r"(?i)^\s*(?:#{1,6}\s*)?(what it proves|results|benchmarks?|observations?|findings|"
    r"what the .* (?:does|gives)|why .* is better)\b"
)
# Promises, TODOs, acknowledgements and "update" notes are not project evidence.
# A README sentence like "I will submit the actual result soon." must never become
# a summary or an evidence fact.
_DANGLING = re.compile(
    r"(?i)\b(?:into|with|for|from|to|of|and|or|the|a|an|by|in|on|at|as|using|"
    r"including|that|which|like|such)\s*[.!?]?$"
)
_SETUP_PROSE = re.compile(
    r"(?i)(?:"
    r"\b(?:install(?:ing|ation|ed)?|uninstall|download(?:ing)?|clone|follow(?:ing)?|"
    r"navigate|click|paste|configure|restart|start|stop|execute|launch|"
    r"prerequisites?|dependencies|make\s+sure|"
    r"you(?:'ll|\s+will)\s+need|in\s+your\s+browser|command\s+line|terminal)\b"
    r"|\b(?:ubuntu|windows|macos|linux|localhost)\b"
    r"|https?://"
    r")"
)
_PLACEHOLDER = re.compile(
    r"(?i)(?:"
    r"\b(?:will|shall|plan(?:s|ning)?\s+to|going\s+to|hope\s+to|intend\s+to)\s+"
    r"(?:submit|add|update|publish|release|provide|post|share|write|include|support)\b"
    r"|\bcoming\s+soon\b"
    r"|\b(?:todo|tbd|wip|work\s+in\s+progress|placeholder|lorem\s+ipsum)\b"
    r"|\bto\s+be\s+(?:added|done|determined|announced|updated)\b"
    r"|\bupdate\s*\([^)]{0,40}\):"
    r"|^(?:i|we)(?:'m|\s+am|\s+are|'re)?\s+(?:very\s+)?(?:grateful|sorry|excited|happy)\b"
    r"|\b(?:thanks|thank\s+you)\s+(?:to|for)\b"
    r")"
)
_CONTENT = re.compile(r"[a-z0-9][a-z0-9+#.\-]*")
_STOP = {
    "built", "implemented", "designed", "developed", "created", "engineered", "added",
    "integrated", "trained", "evaluated", "deployed", "shipped", "architected",
    "productionized", "refactored", "rebuilt", "optimized", "scaled", "automated",
    "containerized", "migrated", "benchmarked", "with", "using", "that", "this",
    "from", "into", "over", "under", "and", "for", "the", "a", "an", "to", "of",
    "in", "on", "by", "via", "it", "its",
}


def outcome_metric(metric: str) -> bool:
    return bool(_OUTCOME.search(metric or ""))


def _sections(readme: str) -> list[tuple[str, str]]:
    """Split a README into (heading, body) sections."""
    lines = (readme or "").splitlines()
    sections: list[tuple[str, str]] = []
    heading = ""
    body: list[str] = []
    for line in lines:
        if re.match(r"^\s{0,3}#{1,6}\s+", line):
            if heading or body:
                sections.append((heading, "\n".join(body)))
            heading = re.sub(r"^\s{0,3}#{1,6}\s+", "", line).strip()
            body = []
        else:
            body.append(line)
    if heading or body:
        sections.append((heading, "\n".join(body)))
    return sections


def is_observed_heading(heading: str) -> bool:
    """True for headings that describe observed/upstream behaviour, not the build."""
    return bool(_OBSERVED_HEADING.search(heading or ""))


def observed_text(readme: str) -> str:
    """Text under headings like 'What it proves' / 'Results' / 'Benchmarks'."""
    chunks = [body for heading, body in _sections(readme) if is_observed_heading(heading)]
    return " ".join(chunks)


def _content_terms(text: str) -> list[str]:
    return [
        t.lower() for t in _CONTENT.findall(text or "")
        if len(t) >= 4 and t.lower() not in _STOP
    ]


def _plain_markdown(text: str) -> str:
    """Strip emphasis markers so 'does **not** import' reads as 'does not import'."""
    text = re.sub(r"[*_`~]+", "", text or "")
    return re.sub(r"[ \t]+", " ", text)


def attribution_conflict(text: str, card: ProjectCard) -> bool:
    """True when a first-person claim describes an upstream system's work."""
    readme = _plain_markdown(card.readme or "")
    if not _IMPL_VERB.search(text):
        return False
    if not _ATTRIBUTION.search(readme):
        return False
    terms = _content_terms(text)
    if not terms:
        return False

    # Dependency files are first-party evidence.
    deps = " ".join(card.dependencies or [])
    if all(term in deps for term in terms[:2]):
        return False

    observed = observed_text(readme).lower()
    first_party = []
    for heading, body in _sections(readme):
        if _OBSERVED_HEADING.search(heading):
            continue
        if any(_ATTRIBUTION.search(line) for line in body.splitlines()):
            continue
        first_party.append(body)
    first_party_text = " ".join(first_party).lower()

    in_observed = sum(1 for term in terms if term in observed)
    in_first_party = sum(1 for term in terms if term in first_party_text)
    return in_observed >= 2 and in_first_party == 0


def dangling_text(text: str) -> bool:
    """True when a sentence was cut on a preposition/conjunction ('... comments into.')."""
    return bool(_DANGLING.search((text or "").strip().rstrip()))


def setup_prose(text: str) -> bool:
    """True for instructions on how to install/run the project, not what it does."""
    return bool(_SETUP_PROSE.search(text or ""))


def placeholder_text(text: str) -> bool:
    """True for promises, TODOs, acknowledgements and update notes in a README."""
    return bool(_PLACEHOLDER.search(re.sub(r"\s+", " ", text or "").strip()))
