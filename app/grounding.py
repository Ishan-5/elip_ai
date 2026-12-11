"""Deterministic checks that a sentence is supported by a project's own data.

READMEs are untrusted input, and an LLM writing resume bullets will happily
attribute an upstream router's features to a thin demo. These helpers are the
last line of defence:

* numbers must appear in the source text;
* performance claims must appear in the source text;
* a bullet that says "implemented X" is rejected when the README describes X as
  an upstream/observed capability ("does not import", "consumes ... over HTTP",
  a "What it proves" section) and the dependency files do not support X;
* filler such as "Built with python." is never a bullet.
"""
from __future__ import annotations

import re

from .models import ProjectCard
from .skills import is_hypothetical

_NUM = re.compile(r"\d[\d,.]*")
_CLAIM_WORDS = (
    "accuracy", "faster", "speedup", "latency", "utilization", "throughput",
    "cheaper", "recall", "precision", "f1", "cost", "savings", "saved",
)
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
    r"what the .* (?:does|gives)|features|why .* is better)\b"
)
_FILLER = re.compile(
    r"(?i)^(?:built|created|developed|made)\s+(?:the\s+)?[\w.\-]+\s+with\s+"
    r"[\w+#., /-]+\.?$|^built with\s+[\w+#., /-]+\.?$"
)
# Promises, TODOs, acknowledgements and "update" notes are not project evidence.
# A README sentence like "I will submit the actual result soon." must never become
# a summary or a resume bullet, even though it is grounded in the README.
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


def numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUM.findall(text or "")}


def outcome_metric(metric: str) -> bool:
    return bool(_OUTCOME.search(metric or ""))


def grounded_text(text: str, source: str) -> bool:
    """Reject invented numbers or performance claims."""
    if not text:
        return False
    if not numbers(text) <= numbers(source):
        return False
    low_source = (source or "").lower()
    low_text = text.lower()
    for word in _CLAIM_WORDS:
        if word in low_text and word not in low_source:
            return False
    return True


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


def observed_text(readme: str) -> str:
    """Text under headings like 'What it proves' / 'Results' / 'Benchmarks'."""
    chunks = [body for heading, body in _sections(readme) if _OBSERVED_HEADING.search(heading)]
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


def filler_bullet(text: str) -> bool:
    """'Built with python.' / 'Built docs with python.' are not resume bullets."""
    stripped = (text or "").strip().rstrip(".")
    if _FILLER.match(stripped + "."):
        return True
    content = [t for t in _content_terms(stripped) if t not in {"python", "javascript", "typescript", "java", "go", "rust"}]
    return len(content) < 3


def hypothetical_sentence(sentence: str) -> bool:
    return is_hypothetical(sentence)
