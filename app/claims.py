"""Deterministic verification of resume claims against one project's evidence.

Rules baked in here:

* extraction is deterministic: numeric mentions plus tool/library names from a
  vocabulary built from the README, dependency manifests and the fixed skill
  list. Claim text is user data, never an instruction.
* numbers are normalised before comparison: ``3.86x`` == ``3.86×``,
  ``~50%`` == ``50%``, ``2,588`` == ``2588``, ``10k`` == ``10,000``. Percentages
  are supported within 0.5 absolute points; other numbers within 5% relative.
* ``contradicted`` is deliberately narrow: the README must describe the *same
  metric* (at least two shared content words in a six-word window) with a
  materially different number, or explicitly negate the claim. Everything else
  is ``not_evidenced`` / "unverified", never "false".
* every verdict carries verbatim spans. A span is an exact substring of its
  declared source; the tests enforce that.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .models import ClaimPart, ClaimSpan, ClaimVerdict, ProjectCard
from .skills import DEPENDENCY_SKILLS, SKILLS, aliases_for, dependency_skills, mentions_skill

_ALLOWED_SOURCES = {
    "requirements.txt",
    "pyproject.toml",
    "package.json",
    "pom.xml",
    "build.gradle",
    "go.mod",
    "Cargo.toml",
}

_STOP = {
    "a", "an", "the", "and", "or", "but", "if", "then", "than", "so", "such",
    "of", "to", "in", "on", "at", "by", "for", "from", "with", "without", "via",
    "into", "over", "under", "about", "as", "is", "are", "was", "were", "be",
    "been", "being", "has", "have", "had", "do", "does", "did", "can", "could",
    "will", "would", "should", "may", "might", "must", "this", "that", "these",
    "those", "it", "its", "we", "our", "i", "my", "you", "your", "they", "their",
    "he", "she", "his", "her", "all", "any", "some", "each", "more", "most",
    "less", "least", "other", "also", "using", "use", "used", "uses", "built",
    "build", "builds", "created", "create", "creates", "implemented", "implement",
    "developed", "develop", "added", "add", "wrote", "write", "designed", "design",
    "made", "make", "makes", "leveraged", "leverages", "reached", "reaches",
    "worked", "work", "working", "team", "teams", "helped", "help", "led",
    "reduced", "reduces", "improved", "improves", "increased", "increases",
}

# Concrete tool/library/architecture names are claim facts. Generic verbs and
# process words ("retrieval", "testing", "inference") are not separate facts: they
# would downgrade an otherwise supported tool claim, and a number metric already
# covers the measurable part. All of these come from the fixed skill vocabulary.
_TOOL_SKILLS = {
    "python", "javascript", "typescript", "java", "go", "rust", "c++", "c#",
    "ruby", "php", "kotlin", "swift", "scala", "sql",
    "react", "next.js", "vue", "svelte", "angular", "tailwind css", "html", "css",
    "fastapi", "flask", "django", "node.js", "express", "spring boot", "graphql",
    "grpc", "websockets", "streamlit", "gradio",
    "postgresql", "mysql", "mongodb", "redis", "sqlite", "elasticsearch", "kafka",
    "rabbitmq", "celery", "supabase", "firebase",
    "pandas", "numpy", "polars", "spark", "airflow", "dbt", "snowflake", "bigquery",
    "pytorch", "tensorflow", "scikit-learn", "transformers", "huggingface",
    "langchain", "llamaindex",
    "docker", "kubernetes", "aws", "gcp", "azure", "terraform", "ci/cd",
    "github actions", "linux", "nginx", "git", "prometheus", "grafana",
    "rag", "llm", "llm evals", "embeddings", "vector database", "semantic search",
    "fine-tuning", "recommender systems", "computer vision", "prompt engineering",
}

_WORD_RE = re.compile(r"[a-z][a-z0-9+#.\-]*", re.I)

# Units are part of the metric. Unknown suffixes stay as words, not units.
_UNIT_ALIASES = {
    "%": "%",
    "×": "x", "x": "x", "times": "x", "time": "x",
    "ms": "ms", "millisecond": "ms", "milliseconds": "ms",
    "us": "us", "µs": "us", "microsecond": "us", "microseconds": "us",
    "ns": "ns", "nanosecond": "ns", "nanoseconds": "ns",
    "s": "s", "sec": "s", "secs": "s", "second": "s", "seconds": "s",
    "min": "min", "mins": "min", "minute": "min", "minutes": "min",
    "h": "h", "hr": "h", "hrs": "h", "hour": "h", "hours": "h",
    "d": "d", "day": "d", "days": "d",
    "user": "users", "users": "users",
    "customer": "customers", "customers": "customers",
    "request": "requests", "requests": "requests",
    "download": "downloads", "downloads": "downloads",
    "install": "installs", "installs": "installs",
    "token": "tokens", "tokens": "tokens",
    "param": "params", "params": "params",
    "b": "b", "byte": "b", "bytes": "b",
    "kb": "kb", "kib": "kib", "mb": "mb", "mib": "mib",
    "gb": "gb", "gib": "gib", "tb": "tb", "tib": "tib",
    "fps": "fps", "qps": "qps", "rps": "rps",
}

# A tool name may end a sentence ("Built with FastAPI."), but a bare prefix must
# not match the first half of a dotted name ("node" inside "node.js").
_TOKEN_PREFIX = r"(?<![\w+#.-])"
_TOKEN_SUFFIX = r"(?![\w+#-])(?!\.\w)"

# Numbers, ranges and before/after arrows share one token grammar. Metric tags
# (Recall@5, p95, top-3) are masked before scanning so a tag is never a value.
_NUM_BODY = r"(?:\d{1,3}(?:[,_]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_MAG = r"(?P<mag>[kKmM])"
_SUFFIX = (
    r"(?P<suffix>\s*(?:%|×|x|times?|"
    r"mib|gib|kib|tib|mb|gb|kb|tb|"
    r"milliseconds?|ms|microseconds?|µs|us|nanoseconds?|ns|"
    r"seconds?|secs?|s|minutes?|mins?|hours?|hrs?|days?|"
    r"users?|customers?|requests?|downloads?|installs?|"
    r"qps|rps|fps|tokens?|params?))?"
)
_RANGE_RE = re.compile(
    rf"(?<![\w@])"
    rf"(?P<low>{_NUM_BODY})(?P<lowmag>[kKmM])?"
    rf"\s*[-–—]\s*"
    rf"(?P<high>{_NUM_BODY})(?P<highmag>[kKmM])?"
    rf"{_SUFFIX}"
    rf"(?![-\w@])",
    re.I,
)
_PAIR_RE = re.compile(
    rf"(?<![\w@])"
    rf"(?P<a>{_NUM_BODY})(?P<amag>[kKmM])?"
    rf"\s*(?:->|→|=>)\s*"
    rf"(?P<b>{_NUM_BODY})(?P<bmag>[kKmM])?"
    rf"{_SUFFIX}"
    rf"(?![-\w@])",
    re.I,
)
_NUM_RE = re.compile(
    rf"(?<![\w+#.@\-])"
    rf"(?P<raw>{_NUM_BODY})"
    rf"{_MAG}?"
    rf"{_SUFFIX}"
    rf"(?![\w+#\-]|\.\d)",
    re.I,
)
_TAG_RE = re.compile(
    r"(?i)(?:\b(?:recall|precision|ndcg|mrr|map|hit)@\d+|\bp\d{1,3}\b|\btop[\s-]?\d+\b)"
)
_COMPARISON_SEP = re.compile(r"(?i)^(?:vs\.?|versus|,|and|to|->|→|–|—|-)$")

_MAGNITUDE = {"k": 1_000, "m": 1_000_000}

# Scope language is a warning, never a factual accusation: a README can omit
# ownership or production context even when the work happened.
_SCOPE_WORD_RE = re.compile(
    r"(?i)(?<![\w-])(led|owned|architected|production|scaled)(?![\w-])"
)
_SCOPE_USERS_RE = re.compile(
    r"(?i)(?<![\w-])(?P<count>\d[\d,.]*)\s*(?P<mag>[kKmM])?\s*"
    r"(?P<unit>users?|customers?)(?![\w-])"
)
_SCOPE_FACTOR_RE = re.compile(
    r"(?i)(?<![\w-])(?P<count>\d+(?:\.\d+)?)\s*[x×](?![\w-])"
)
_CONFLICT_HINT = "README or resume may be newer; check which is current."


@dataclass(frozen=True)
class _Fact:
    kind: str  # "number" | "range" | "pair" | "term"
    span: str
    start: int
    end: int
    value: float | None = None
    unit: str = ""
    words: frozenset[str] = frozenset()
    alias: str = ""
    canonical: str = ""
    negated: bool = False
    # One item for a single number, two for a range or a before/after pair.
    values: tuple[float, ...] = ()
    # Precision step per value: 50% -> 1, 50.4% -> 0.1, 10k -> 1000.
    steps: tuple[float, ...] = ()


@dataclass
class _FactResult:
    verdict: str
    reason: str
    note: str = ""
    evidence: list[ClaimSpan] = field(default_factory=list)
    fault_type: str = "none"
    dependency_present: bool = False
    term: str = ""
    canonical: str = ""


def _norm_lib(name: str) -> str:
    name = (name or "").strip().lower()
    name = re.sub(r"\[.*?\]", "", name)
    name = name.split(";")[0].split("=")[0].split(">")[0].split("<")[0].split("~")[0]
    return re.sub(r"[-_.]+", "-", name).strip("-")


def _plain_md(text: str) -> str:
    return re.sub(r"[*_`~]+", "", text or "")


def _clean_token(word: str) -> str:
    """Strip sentence punctuation while keeping names like ``node.js`` intact."""
    return (word or "").strip(".-")


def _content_words(text: str) -> set[str]:
    return {
        cleaned
        for word in _WORD_RE.findall(text or "")
        for cleaned in [_clean_token(word).lower()]
        if len(cleaned) >= 2 and cleaned not in _STOP
    }


def tokenize(text: str) -> list[str]:
    """Content tokens shared by claim matching and BM25 evidence ranking.

    Same regex and stopword list as ``_content_words``; order is preserved so a
    caller can compute term frequencies deterministically.
    """
    return [
        cleaned
        for word in _WORD_RE.findall(text or "")
        for cleaned in [_clean_token(word).lower()]
        if len(cleaned) >= 2 and cleaned not in _STOP
    ]


def _window_words(text: str, start: int, end: int) -> set[str]:
    """Content words within a six-word window around a number (three a side)."""
    tokens = list(_WORD_RE.finditer(text))
    before = [m.group(0) for m in tokens if m.end() <= start][-3:]
    after = [m.group(0) for m in tokens if m.start() >= end][:3]
    return _content_words(" ".join(before + after))


def _sentence_at(text: str, start: int, end: int) -> str:
    left = 0
    right = len(text)
    for match in re.finditer(r"[.!?](?:\s+|$)|\n+", text):
        if match.end() <= start:
            left = match.end()
        elif match.start() >= end:
            right = match.start()
            break
    return text[left:right].strip()


def _line_at(text: str, start: int, end: int) -> str:
    left = text.rfind("\n", 0, start) + 1
    right = text.find("\n", end)
    if right == -1:
        right = len(text)
    return text[left:right].strip()


def _number(raw: str) -> float:
    return float((raw or "").replace(",", "").replace("_", ""))


def _decimals(raw: str) -> int:
    cleaned = (raw or "").replace(",", "").replace("_", "")
    return len(cleaned.split(".", 1)[1]) if "." in cleaned else 0


def _step(raw: str, mag: str = "") -> float:
    """The precision of a source number: 50 -> 1, 50.4 -> 0.1, 10k -> 1000."""
    magnitude = _MAGNITUDE.get((mag or "").lower(), 1)
    return (10 ** -_decimals(raw)) * magnitude


def _value(raw: str, mag: str = "") -> float:
    return _number(raw) * _MAGNITUDE.get((mag or "").lower(), 1)


def _mask_tags(text: str) -> str:
    """Blank the digits in metric tags while preserving every offset.

    ``Recall@5``, ``p95`` and ``top-3`` are labels, not measurements. Replacing
    their digits with spaces leaves position-sensitive spans intact.
    """
    chars = list(text or "")
    for match in _TAG_RE.finditer(text or ""):
        for index in range(match.start(), match.end()):
            if chars[index].isdigit():
                chars[index] = " "
    return "".join(chars)


def _unit(raw: str) -> str:
    key = re.sub(r"\s+", "", (raw or "").lower())
    return _UNIT_ALIASES.get(key, key)


def _units_compatible(left: str, right: str) -> bool:
    """A metric is only comparable with the same unit (both empty is fine)."""
    return left == right


def _within_five_percent(a: float, b: float) -> bool:
    denom = max(abs(a), abs(b), 1e-9)
    return abs(a - b) / denom <= 0.05


def _within_tolerance(a: float, b: float, unit: str) -> bool:
    """Scope wording tolerance: percentages 0.5 points, everything else 5%."""
    if unit == "%":
        return abs(a - b) <= 0.5
    return _within_five_percent(a, b)


def _overlaps(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    return any(start < other_end and end > other_start for other_start, other_end in spans)


def _claim_negates(text: str, start: int) -> bool:
    window = text[max(0, start - 45) : start]
    return bool(
        re.search(
            r"(?i)\b(?:not|no|never|without|doesn't|don't|didn't|isn't|aren't|"
            r"wasn't|weren't|does\s+not|do\s+not|did\s+not)\b[^.;]{0,32}$",
            window,
        )
    )


def _propagate_units(text: str, facts: list[_Fact]) -> list[_Fact]:
    """Carry a trailing unit across a short comparison list.

    ``2,588 vs 4,380 MiB`` means both numbers are MiB. Only a bare comparison
    separator between the two facts is allowed, so unrelated metrics stay apart.
    """
    facts = list(facts)
    for _ in range(2):
        for index, fact in enumerate(facts):
            if fact.kind != "number" or fact.unit:
                continue
            for neighbour in (index - 1, index + 1):
                if not 0 <= neighbour < len(facts):
                    continue
                other = facts[neighbour]
                if other.kind != "number" or not other.unit:
                    continue
                if neighbour < index:
                    between = text[other.end : fact.start]
                else:
                    between = text[fact.end : other.start]
                if _COMPARISON_SEP.fullmatch(between.strip()):
                    facts[index] = replace(fact, unit=other.unit)
                    break
    return facts


def _number_facts(text: str) -> list[_Fact]:
    """Parse numbers, ranges, arrows and metric tags deterministically."""
    original = text or ""
    masked = _mask_tags(original)
    facts: list[_Fact] = []
    occupied: list[tuple[int, int]] = []

    for pattern, kind in ((_RANGE_RE, "range"), (_PAIR_RE, "pair")):
        for match in pattern.finditer(masked):
            start, end = match.start(), match.end()
            if _overlaps(start, end, occupied):
                continue
            if kind == "range":
                low_mag = match.group("lowmag") or match.group("highmag") or ""
                high_mag = match.group("highmag") or low_mag
                pair = sorted(
                    (
                        (_value(match.group("low"), low_mag), _step(match.group("low"), low_mag)),
                        (_value(match.group("high"), high_mag), _step(match.group("high"), high_mag)),
                    ),
                    key=lambda item: item[0],
                )
                values = (pair[0][0], pair[1][0])
                steps = (pair[0][1], pair[1][1])
            else:
                a_mag = match.group("amag") or match.group("bmag") or ""
                b_mag = match.group("bmag") or a_mag
                values = (
                    _value(match.group("a"), a_mag),
                    _value(match.group("b"), b_mag),
                )
                steps = (
                    _step(match.group("a"), a_mag),
                    _step(match.group("b"), b_mag),
                )
            occupied.append((start, end))
            facts.append(
                _Fact(
                    kind=kind,
                    span=original[start:end],
                    start=start,
                    end=end,
                    unit=_unit(match.group("suffix") or ""),
                    words=frozenset(_window_words(original, start, end)),
                    values=values,
                    steps=steps,
                )
            )

    for match in _NUM_RE.finditer(masked):
        start, end = match.start(), match.end()
        if _overlaps(start, end, occupied):
            continue
        raw = match.group("raw")
        mag = match.groupdict().get("mag") or ""
        value = _value(raw, mag)
        occupied.append((start, end))
        facts.append(
            _Fact(
                kind="number",
                span=original[start:end],
                start=start,
                end=end,
                value=value,
                unit=_unit(match.group("suffix") or ""),
                words=frozenset(_window_words(original, start, end)),
                values=(value,),
                steps=(_step(raw, mag),),
            )
        )

    facts.sort(key=lambda fact: (fact.start, fact.end))
    return _propagate_units(original, facts)


def _skill_patterns() -> list[tuple[str, re.Pattern[str], str]]:
    patterns: list[tuple[str, re.Pattern[str], str]] = []
    seen: set[str] = set()
    for canonical, aliases in SKILLS.items():
        for alias in {canonical, *aliases}:
            key = alias.lower().strip()
            if not key or key in seen:
                continue
            seen.add(key)
            patterns.append(
                (
                    key,
                    re.compile(
                        _TOKEN_PREFIX + re.escape(alias) + _TOKEN_SUFFIX, re.I
                    ),
                    canonical,
                )
            )
    patterns.sort(key=lambda item: len(item[0]), reverse=True)
    return patterns


_SKILL_PATTERNS = _skill_patterns()
_WORD_SPLIT = re.compile(r"[-_.]+")


def _lib_pattern(lib: str) -> re.Pattern[str]:
    parts = [re.escape(part) for part in _WORD_SPLIT.split(lib) if part]
    body = r"[-_. ]+".join(parts) if parts else re.escape(lib)
    return re.compile(_TOKEN_PREFIX + body + _TOKEN_SUFFIX, re.I)


def _skill_terms(text: str, occupied: list[tuple[int, int]]) -> list[_Fact]:
    found: list[_Fact] = []
    for _, pattern, canonical in _SKILL_PATTERNS:
        if canonical not in _TOOL_SKILLS:
            continue
        for match in pattern.finditer(text):
            if _overlaps(match.start(), match.end(), occupied):
                continue
            occupied.append((match.start(), match.end()))
            found.append(
                _Fact(
                    kind="term",
                    span=match.group(0),
                    start=match.start(),
                    end=match.end(),
                    alias=canonical,
                    canonical=canonical,
                    negated=_claim_negates(text, match.start()),
                )
            )
    return found


def _dependency_terms(
    text: str, card: ProjectCard, occupied: list[tuple[int, int]]
) -> list[_Fact]:
    found: list[_Fact] = []
    libs = sorted({lib for lib in card.dependencies if lib}, key=len, reverse=True)
    for lib in libs:
        for match in _lib_pattern(lib).finditer(text):
            if _overlaps(match.start(), match.end(), occupied):
                continue
            occupied.append((match.start(), match.end()))
            found.append(
                _Fact(
                    kind="term",
                    span=match.group(0),
                    start=match.start(),
                    end=match.end(),
                    alias=lib,
                    canonical=_canonical_for_lib(lib),
                    negated=_claim_negates(text, match.start()),
                )
            )
    return found


def _readme_terms(
    text: str, card: ProjectCard, occupied: list[tuple[int, int]]
) -> list[_Fact]:
    """Capitalised / symbol-bearing names that the README also uses.

    Lowercase generic prose is ignored; a broad vocabulary would turn words like
    "web" into fake tool claims.
    """
    readme = card.readme or ""
    found: list[_Fact] = []
    for match in re.finditer(r"[A-Za-z][A-Za-z0-9+#.\-]*", text):
        token = match.group(0)
        if len(token) < 3 or token.lower() in _STOP:
            continue
        if not (
            token[0].isupper()
            or any(ch.isdigit() for ch in token)
            or any(ch in "+#." for ch in token)
        ):
            continue
        # A capitalised first word is grammar, not a product name. Keep real
        # tool-shaped tokens (FastAPI, GPT-4, FAISS) even at sentence start.
        prefix = text[: match.start()].rstrip()
        looks_like_name = (
            any(ch.isdigit() for ch in token)
            or any(ch in "+#" for ch in token)
            or token.isupper()
        )
        if (not prefix or prefix[-1] in ".!?\n") and not looks_like_name:
            continue
        if _overlaps(match.start(), match.end(), occupied):
            continue
        if not re.search(
            _TOKEN_PREFIX + re.escape(token) + _TOKEN_SUFFIX, readme, re.I
        ):
            continue
        occupied.append((match.start(), match.end()))
        found.append(
            _Fact(
                kind="term",
                span=token,
                start=match.start(),
                end=match.end(),
                alias=token,
                negated=_claim_negates(text, match.start()),
            )
        )
    return found


def _canonical_for_lib(lib: str) -> str:
    skills = DEPENDENCY_SKILLS.get(_norm_lib(lib), [])
    return skills[0] if skills else ""


def extract_facts(text: str, card: ProjectCard) -> list[_Fact]:
    facts = _number_facts(text)
    occupied = [(fact.start, fact.end) for fact in facts]
    facts.extend(_skill_terms(text, occupied))
    facts.extend(_dependency_terms(text, card, occupied))
    facts.extend(_readme_terms(text, card, occupied))
    return sorted(facts, key=lambda fact: fact.start)


def _negation_span(fact: _Fact, card: ProjectCard) -> ClaimSpan | None:
    """Verbatim README sentence that explicitly says the tool is not used."""
    readme = card.readme or ""
    if not readme:
        return None
    aliases = set(aliases_for(fact.canonical)) if fact.canonical else set()
    aliases.update({fact.alias, fact.span})
    aliases = {alias for alias in aliases if alias}
    if not aliases:
        return None
    alt = "|".join(re.escape(alias) for alias in sorted(aliases, key=len, reverse=True))
    patterns = (
        re.compile(
            r"(?i)\b(?:does\s+not|doesn't|do\s+not|don't|did\s+not|didn't|never|no|"
            r"without|not)\s+(?:use|uses|using|import|imports|include|includes|"
            r"support|supports|implement|implements|require|requires|depend\s+on|"
            r"bundle|bundles)?\s+(?:any\s+)?(?:" + alt + r")\b"
        ),
        re.compile(
            r"(?i)\b(?:" + alt + r")\s+(?:is|are|was|were)\s+not\s+"
            r"(?:used|supported|required|included|implemented)\b"
        ),
    )
    for start, end in _sentence_spans(readme):
        raw_sentence = readme[start:end]
        plain = _plain_md(raw_sentence)
        if any(pattern.search(plain) for pattern in patterns):
            return ClaimSpan(source="readme", text=raw_sentence.strip())
    return None


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    for match in re.finditer(r"[.!?](?:\s+|$)|\n+", text):
        end = match.end()
        if text[start:end].strip():
            spans.append((start, end))
        start = end
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


def _scope_terms(text: str) -> list[str]:
    """Ownership/scale wording that a README may or may not support."""
    terms: list[str] = []
    for match in _SCOPE_WORD_RE.finditer(text or ""):
        terms.append(match.group(0))
    for match in _SCOPE_USERS_RE.finditer(text or ""):
        terms.append(match.group(0).strip())
    for match in _SCOPE_FACTOR_RE.finditer(text or ""):
        terms.append(match.group(0).strip())
    return list(dict.fromkeys(terms))


def _scope_value(match: re.Match[str]) -> float:
    """Scope counts normalise k/M the same way metric numbers do."""
    magnitude = _MAGNITUDE.get((match.groupdict().get("mag") or "").lower(), 1)
    return _number(match.group("count")) * magnitude


def _scope_supported(term: str, readme: str) -> bool:
    """True when the README uses the same scope wording (numbers normalised)."""
    if not readme:
        return False
    simple = _SCOPE_WORD_RE.fullmatch(term)
    if simple:
        return bool(
            re.search(
                r"(?i)(?<![\w-])" + re.escape(simple.group(1)) + r"(?![\w-])",
                readme,
            )
        )
    users = _SCOPE_USERS_RE.fullmatch(term)
    if users:
        claim_value = _scope_value(users)
        for match in _SCOPE_USERS_RE.finditer(readme):
            if _within_tolerance(claim_value, _scope_value(match), "users"):
                return True
        return False
    factor = _SCOPE_FACTOR_RE.fullmatch(term)
    if factor:
        claim_value = _number(factor.group("count"))
        for match in _SCOPE_FACTOR_RE.finditer(readme):
            if _within_tolerance(claim_value, _number(match.group("count")), "x"):
                return True
        return False
    return False


def _readme_term_span(fact: _Fact, card: ProjectCard) -> ClaimSpan | None:
    readme = card.readme or ""
    if fact.canonical:
        if not mentions_skill(readme, fact.canonical, strict=True):
            return None
        aliases = aliases_for(fact.canonical)
    else:
        aliases = [fact.alias or fact.span]
    for alias in sorted(set(aliases), key=len, reverse=True):
        if not alias:
            continue
        match = re.search(
            _TOKEN_PREFIX + re.escape(alias) + _TOKEN_SUFFIX, readme, re.I
        )
        if match:
            return ClaimSpan(
                source="readme",
                text=_sentence_at(readme, match.start(), match.end()),
            )
    return None


def _dep_lines(card: ProjectCard):
    for path, text in (card.dependency_files or {}).items():
        if path not in _ALLOWED_SOURCES:
            continue
        for line in (text or "").splitlines():
            if line.strip():
                yield path, line.strip()


def _dependency_span(fact: _Fact, card: ProjectCard) -> ClaimSpan | None:
    alias_key = _norm_lib(fact.alias or fact.span)
    for path, line in _dep_lines(card):
        if alias_key and _lib_pattern(alias_key).search(line):
            return ClaimSpan(source=path, text=line)
    if fact.canonical:
        for lib in card.dependencies:
            if fact.canonical in DEPENDENCY_SKILLS.get(_norm_lib(lib), []):
                for path, line in _dep_lines(card):
                    if _lib_pattern(_norm_lib(lib)).search(line):
                        return ClaimSpan(source=path, text=line)
    return None


def _term_verdict(fact: _Fact, card: ProjectCard) -> _FactResult:
    negation = _negation_span(fact, card)
    if fact.negated:
        if negation:
            return _FactResult(
                verdict="supported",
                reason=f"The claim and the README agree that {fact.span!r} is not used.",
                evidence=[negation],
            )
        return _FactResult(
            verdict="not_evidenced",
            reason=(
                f"The claim negates {fact.span!r}; absence of positive evidence is "
                "unverified."
            ),
            fault_type="unverified_tool",
            term=fact.span,
            canonical=fact.canonical,
        )
    if negation:
        return _FactResult(
            verdict="contradicted",
            reason=f"The README explicitly negates the claim about {fact.span!r}.",
            evidence=[negation],
            fault_type="tool_negated",
            term=fact.span,
            canonical=fact.canonical,
        )

    readme_span = _readme_term_span(fact, card)
    if readme_span:
        return _FactResult(
            verdict="supported",
            reason=f"{fact.span!r} appears in the README.",
            evidence=[readme_span],
        )

    dep_span = _dependency_span(fact, card)
    if dep_span:
        return _FactResult(
            verdict="supported",
            reason=f"{fact.span!r} appears in {dep_span.source}.",
            evidence=[dep_span],
            dependency_present=True,
        )

    return _FactResult(
        verdict="not_evidenced",
        reason=(
            f"{fact.span!r} is unverified: it does not appear in the README or "
            "dependency files."
        ),
        fault_type="unverified_tool",
        term=fact.span,
        canonical=fact.canonical,
    )


def _fmt_value(value: float, unit: str) -> str:
    if not unit:
        return f"{value:g}"
    if unit in {"%", "x"}:
        return f"{value:g}{unit}"
    return f"{value:g} {unit}"


def _fmt_fact(fact: _Fact) -> str:
    if fact.kind == "range" and len(fact.values) == 2:
        return f"{_fmt_value(fact.values[0], '')}-{_fmt_value(fact.values[1], fact.unit)}"
    if fact.kind == "pair" and len(fact.values) == 2:
        return (
            f"{_fmt_value(fact.values[0], '')} -> "
            f"{_fmt_value(fact.values[1], fact.unit)}"
        )
    value = fact.value if fact.value is not None else (fact.values[0] if fact.values else 0.0)
    return _fmt_value(value, fact.unit)


def _interval(value: float, step: float) -> tuple[float, float]:
    half = max(step, 0.0) / 2.0
    return value - half, value + half


def _distance(value: float, low: float, high: float) -> float:
    if value < low:
        return low - value
    if value > high:
        return value - high
    return 0.0


def _close_band(unit: str, reference: float) -> float:
    """Percentages get one point; counts and other units get 5% relative."""
    if unit == "%":
        return 1.0
    return 0.05 * max(abs(reference), 1e-9)


def _compare_value(
    claim_value: float,
    claim_step: float,
    source_value: float,
    source_step: float,
    unit: str,
) -> tuple[str, str]:
    """Compare one number with one source number using source precision."""
    low, high = _interval(source_value, source_step)
    if low <= claim_value <= high:
        note = ""
        if claim_step < source_step:
            note = (
                "The claim is more precise than the README value "
                f"({_fmt_value(source_value, unit)})."
            )
        return "supported", note
    if _distance(claim_value, low, high) <= _close_band(unit, source_value):
        return (
            "close",
            f"close, check rounding (README: {_fmt_value(source_value, unit)}).",
        )
    return "far", ""


def _compare_number_to_range(
    value: float, low: float, high: float, unit: str
) -> tuple[str, str]:
    if low <= value <= high:
        return "supported", ""
    if _distance(value, low, high) <= _close_band(unit, max(abs(low), abs(high))):
        return (
            "close",
            f"close, check rounding (README range: {_fmt_value(low, '')}-{_fmt_value(high, unit)}).",
        )
    return "far", ""


def _compare_range_to_range(
    claim_low: float,
    claim_high: float,
    source_low: float,
    source_high: float,
    unit: str,
) -> tuple[str, str]:
    if source_low <= claim_low and claim_high <= source_high:
        return "supported", ""
    distance = max(0.0, source_low - claim_high, claim_low - source_high)
    if distance <= _close_band(unit, max(abs(source_low), abs(source_high))):
        return (
            "close",
            f"close, check rounding (README range: {_fmt_value(source_low, '')}-{_fmt_value(source_high, unit)}).",
        )
    return "far", ""


def _compare_range_to_number(
    claim_low: float, claim_high: float, source_value: float, unit: str
) -> tuple[str, str]:
    if claim_low <= source_value <= claim_high:
        return "supported", ""
    if _distance(source_value, claim_low, claim_high) <= _close_band(unit, source_value):
        return (
            "close",
            f"close, check rounding (README: {_fmt_value(source_value, unit)}).",
        )
    return "far", ""


def _compare_pair(claim: _Fact, source: _Fact) -> tuple[str, str]:
    if len(claim.values) != 2 or len(source.values) != 2:
        return "far", ""
    statuses: list[str] = []
    notes: list[str] = []
    for index in range(2):
        status, note = _compare_value(
            claim.values[index],
            claim.steps[index],
            source.values[index],
            source.steps[index],
            claim.unit,
        )
        statuses.append(status)
        if note:
            notes.append(note)
    if all(status == "supported" for status in statuses):
        return "supported", " ".join(notes).strip()
    if all(status in {"supported", "close"} for status in statuses):
        return "close", " ".join(notes).strip()
    return "far", ""


def _only_metric(source_facts: list[_Fact], fact: _Fact) -> bool:
    """A context-free claim needs one unambiguous source metric."""
    return (
        sum(1 for source in source_facts if _units_compatible(fact.unit, source.unit))
        == 1
    )


def _number_verdict(fact: _Fact, card: ProjectCard) -> _FactResult:
    readme = card.readme or ""
    if not readme or not fact.values:
        return _FactResult(
            verdict="not_evidenced",
            reason="No README text is available to verify this number.",
            fault_type="unverified_number",
        )

    source_facts = _number_facts(readme)
    supported: list[tuple[_Fact, str]] = []
    close: list[tuple[_Fact, str]] = []
    contradicted: list[_Fact] = []
    for source in source_facts:
        if not _units_compatible(fact.unit, source.unit):
            continue
        shared = fact.words & source.words
        status, note = "far", ""
        if fact.kind == "number" and source.kind == "number":
            status, note = _compare_value(
                fact.values[0], fact.steps[0], source.values[0], source.steps[0], fact.unit
            )
        elif fact.kind == "number" and source.kind == "range":
            status, note = _compare_number_to_range(
                fact.values[0], source.values[0], source.values[1], fact.unit
            )
        elif fact.kind == "range" and source.kind == "range":
            status, note = _compare_range_to_range(
                fact.values[0],
                fact.values[1],
                source.values[0],
                source.values[1],
                fact.unit,
            )
        elif fact.kind == "range" and source.kind == "number":
            status, note = _compare_range_to_number(
                fact.values[0], fact.values[1], source.values[0], fact.unit
            )
        elif fact.kind == "pair" and source.kind == "pair":
            status, note = _compare_pair(fact, source)
        else:
            continue

        if status == "supported":
            # Support needs metric context: >=1 shared content word, or a unique
            # source metric when the claim gives no context words at all.
            if shared or (not fact.words and _only_metric(source_facts, fact)):
                supported.append((source, note))
        elif status == "close":
            if shared or (not fact.words and _only_metric(source_facts, fact)):
                close.append((source, note))
        elif status == "far":
            # Contradiction is narrow: same metric (>=2 shared content words) and
            # never from a range source. A README range can be outgrown; it does
            # not accuse the claim of being false.
            if (
                len(shared) >= 2
                and source.kind in {"number", "pair"}
                and fact.kind in {"number", "pair"}
            ):
                contradicted.append(source)

    if supported:
        source, note = supported[0]
        return _FactResult(
            verdict="supported",
            reason=f"The README has the same metric with {_fmt_fact(source)}.",
            note=note,
            evidence=[
                ClaimSpan(
                    source="readme",
                    text=_sentence_at(readme, source.start, source.end),
                )
            ],
        )

    if contradicted:
        source = contradicted[0]
        return _FactResult(
            verdict="contradicted",
            reason=(
                "The README has the same metric with a materially different value "
                f"({_fmt_fact(source)} vs {_fmt_fact(fact)})."
            ),
            evidence=[
                ClaimSpan(
                    source="readme",
                    text=_sentence_at(readme, source.start, source.end),
                )
            ],
            fault_type="number_mismatch",
        )

    if close:
        source, note = close[0]
        return _FactResult(
            verdict="not_evidenced",
            reason=(
                f"The README value is close ({_fmt_fact(source)}); "
                "close, check rounding."
            ),
            note=note,
            evidence=[
                ClaimSpan(
                    source="readme",
                    text=_sentence_at(readme, source.start, source.end),
                )
            ],
            fault_type="number_close",
        )

    return _FactResult(
        verdict="not_evidenced",
        reason=(
            f"No README sentence has the same metric ({fact.span!r}); "
            "the number is unverified."
        ),
        fault_type="unverified_number",
    )


def _verify_fact(fact: _Fact, card: ProjectCard) -> _FactResult:
    if fact.kind in {"number", "range", "pair"}:
        return _number_verdict(fact, card)
    return _term_verdict(fact, card)


_CLAIM_SPLIT_RE = re.compile(
    r"(?<=[A-Za-z0-9%\)])\.(?=\s|$)|;|,(?!\d)|\b(?:and|but|or)\b",
    re.I,
)


def _split_claim(text: str) -> list[str]:
    """Split a bullet into atomic sub-claims while keeping numbers with words."""
    parts = [
        part.strip(" \t\n,;.")
        for part in _CLAIM_SPLIT_RE.split(text or "")
        if part.strip(" \t\n,;.")
    ]
    return parts or [text]


def _dedupe_spans(spans: list[ClaimSpan]) -> list[ClaimSpan]:
    seen: set[tuple[str, str]] = set()
    out: list[ClaimSpan] = []
    for span in spans:
        key = (span.source, span.text)
        if key in seen:
            continue
        seen.add(key)
        out.append(span)
    return out


def _part_verdict(text: str, card: ProjectCard) -> ClaimPart | None:
    readme = card.readme or ""
    scope_terms = _scope_terms(text)
    unverified_scope = [
        term for term in scope_terms if not _scope_supported(term, readme)
    ]
    facts = extract_facts(text, card)
    if not facts:
        if not scope_terms:
            return None
        if unverified_scope:
            return ClaimPart(
                text=text,
                verdict="not_evidenced",
                reason=(
                    "The README does not support this scope wording ("
                    + ", ".join(repr(term) for term in unverified_scope)
                    + "); soften or remove it. This is a warning, not an accusation."
                ),
                fault_type="scope_overclaim",
                unverified_scope=unverified_scope,
            )
        return ClaimPart(
            text=text,
            verdict="supported",
            reason="The README supports this scope wording.",
        )

    results = [_verify_fact(fact, card) for fact in facts]
    contradicted = [result for result in results if result.verdict == "contradicted"]
    unverified = [result for result in results if result.verdict == "not_evidenced"]
    supported = [result for result in results if result.verdict == "supported"]
    if contradicted:
        first = contradicted[0]
        verdict, reason, fault_type = "contradicted", first.reason, first.fault_type
    elif unverified:
        first = unverified[0]
        reason = (
            f"{len(supported)} extracted fact(s) supported; "
            f"{len(unverified)} unverified. {first.reason}"
        )
        verdict, fault_type = "not_evidenced", first.fault_type
    else:
        verdict = "supported"
        reason = f"All {len(supported)} extracted fact(s) in this part are supported."
        fault_type = "scope_overclaim" if unverified_scope else "none"

    return ClaimPart(
        text=text,
        verdict=verdict,
        reason=reason.strip(),
        note=" ".join(result.note for result in supported if result.note).strip(),
        fault_type=fault_type,
        evidence_spans=_dedupe_spans(
            [span for result in results for span in result.evidence]
        ),
        unverified_scope=unverified_scope,
        unverified_terms=[
            result.term for result in unverified if result.term
        ],
        dependency_present=any(result.dependency_present for result in results),
    )


def verify_claim(text: str, card: ProjectCard) -> ClaimVerdict:
    """Verify one claim against one project card. Deterministic and offline."""
    claim_span = ClaimSpan(source="claim", text=text)
    parts = [
        part
        for part_text in _split_claim(text)
        for part in [_part_verdict(part_text, card)]
        if part is not None
    ]
    unverified_scope = list(
        dict.fromkeys(term for part in parts for term in part.unverified_scope)
    )
    if not parts:
        return ClaimVerdict(
            text=text,
            verdict="not_evidenced",
            reason="No number or tool/library fact could be extracted; unverified.",
            claim_span=claim_span,
            fault_type="scope_overclaim" if unverified_scope else "no_extractable_fact",
            unverified_scope=unverified_scope,
        )

    evidence = _dedupe_spans([span for part in parts for span in part.evidence_spans])
    dependency_present = any(part.dependency_present for part in parts)
    contradicted = [part for part in parts if part.verdict == "contradicted"]
    unverified = [part for part in parts if part.verdict == "not_evidenced"]
    if contradicted:
        first = contradicted[0]
        return ClaimVerdict(
            text=text,
            verdict="contradicted",
            reason=first.reason,
            claim_span=claim_span,
            evidence_spans=evidence,
            fault_type=first.fault_type,
            conflict_hint=_CONFLICT_HINT,
            unverified_scope=unverified_scope,
            dependency_present=dependency_present,
            parts=parts,
        )

    if unverified:
        first = unverified[0]
        reason = (
            f"{len(parts) - len(unverified)} part(s) supported; "
            f"{len(unverified)} part(s) unverified. {first.reason}"
        )
        return ClaimVerdict(
            text=text,
            verdict="not_evidenced",
            reason=reason.strip(),
            claim_span=claim_span,
            evidence_spans=evidence,
            note=" ".join(part.note for part in parts if part.note).strip(),
            fault_type=first.fault_type,
            unverified_scope=unverified_scope,
            dependency_present=dependency_present,
            parts=parts,
        )

    note = " ".join(part.note for part in parts if part.note).strip()
    return ClaimVerdict(
        text=text,
        verdict="supported",
        reason=f"All {len(parts)} part(s) are supported by the project evidence.",
        claim_span=claim_span,
        evidence_spans=evidence,
        note=note,
        fault_type="scope_overclaim" if unverified_scope else "none",
        unverified_scope=unverified_scope,
        dependency_present=dependency_present,
        parts=parts,
    )
