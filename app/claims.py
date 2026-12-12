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
from dataclasses import dataclass, field

from .models import ClaimSpan, ClaimVerdict, ProjectCard
from .skills import DEPENDENCY_SKILLS, SKILLS, aliases_for, dependency_skills, mentions_skill

_ALLOWED_SOURCES = {"requirements.txt", "pyproject.toml", "package.json"}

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
    "×": "x", "x": "x", "times": "x",
    "ms": "ms", "millisecond": "ms", "milliseconds": "ms",
    "s": "s", "sec": "s", "secs": "s", "second": "s", "seconds": "s",
    "min": "min", "mins": "min", "minute": "min", "minutes": "min",
    "h": "h", "hr": "h", "hrs": "h", "hour": "h", "hours": "h",
    "d": "d", "day": "d", "days": "d",
    "user": "users", "users": "users",
    "request": "requests", "requests": "requests",
    "download": "downloads", "downloads": "downloads",
    "install": "installs", "installs": "installs",
    "token": "tokens", "tokens": "tokens",
    "param": "params", "params": "params",
    "gb": "gb", "mb": "mb", "kb": "kb", "fps": "fps",
    "qps": "qps", "rps": "rps",
}

# A tool name may end a sentence ("Built with FastAPI."), but a bare prefix must
# not match the first half of a dotted name ("node" inside "node.js").
_TOKEN_PREFIX = r"(?<![\w+#.-])"
_TOKEN_SUFFIX = r"(?![\w+#-])(?!\.\w)"

_NUM_RE = re.compile(
    r"(?<![\w+#.\-])"
    r"(?P<raw>\d{1,3}(?:[,_]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:(?P<mag>[kKmM])(?!\w))?"
    r"(?P<suffix>\s*(?:%|×|x|ms|milliseconds?|s|sec(?:onds?)?|minutes?|hours?|days?|"
    r"users?|customers?|requests?|downloads?|installs?|qps|rps|tokens?|params?|gb|mb|kb|fps))?"
    r"(?![\w+#\-]|\.\d)",
    re.I,
)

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
    kind: str  # "number" | "term"
    span: str
    start: int
    end: int
    value: float | None = None
    unit: str = ""
    words: frozenset[str] = frozenset()
    alias: str = ""
    canonical: str = ""
    negated: bool = False


@dataclass
class _FactResult:
    verdict: str
    reason: str
    note: str = ""
    evidence: list[ClaimSpan] = field(default_factory=list)
    fault_type: str = "none"
    dependency_present: bool = False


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


def _match_value(match: re.Match[str]) -> float:
    """Number including k/M magnitude: ``10k`` -> 10000, ``2.5M`` -> 2500000."""
    magnitude = _MAGNITUDE.get((match.groupdict().get("mag") or "").lower(), 1)
    return _number(match.group("raw")) * magnitude


def _unit(raw: str) -> str:
    key = re.sub(r"\s+", "", (raw or "").lower())
    return _UNIT_ALIASES.get(key, key)


def _units_compatible(left: str, right: str) -> bool:
    if not left or not right:
        return True
    return left == right


def _within_five_percent(a: float, b: float) -> bool:
    denom = max(abs(a), abs(b), 1e-9)
    return abs(a - b) / denom <= 0.05


def _within_tolerance(a: float, b: float, unit: str) -> bool:
    """Percentages use 0.5 absolute points; everything else 5% relative."""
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


def _number_facts(text: str) -> list[_Fact]:
    facts: list[_Fact] = []
    for match in _NUM_RE.finditer(text):
        facts.append(
            _Fact(
                kind="number",
                span=match.group(0),
                start=match.start(),
                end=match.end(),
                value=_match_value(match),
                unit=_unit(match.group("suffix") or ""),
                words=frozenset(_window_words(text, match.start(), match.end())),
            )
        )
    return facts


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
        lower = line.lower()
        if alias_key and re.search(
            _TOKEN_PREFIX + re.escape(alias_key) + _TOKEN_SUFFIX,
            _norm_lib(lower),
        ):
            return ClaimSpan(source=path, text=line)
    if fact.canonical:
        for lib in card.dependencies:
            if fact.canonical in DEPENDENCY_SKILLS.get(_norm_lib(lib), []):
                for path, line in _dep_lines(card):
                    if re.search(
                        _TOKEN_PREFIX + re.escape(_norm_lib(lib)) + _TOKEN_SUFFIX,
                        _norm_lib(line),
                    ):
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
        )
    if negation:
        return _FactResult(
            verdict="contradicted",
            reason=f"The README explicitly negates the claim about {fact.span!r}.",
            evidence=[negation],
            fault_type="tool_negated",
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
    )


def _fmt_value(value: float, unit: str) -> str:
    if not unit:
        return f"{value:g}"
    if unit in {"%", "x"}:
        return f"{value:g}{unit}"
    return f"{value:g} {unit}"


def _number_verdict(fact: _Fact, card: ProjectCard) -> _FactResult:
    readme = card.readme or ""
    if not readme or fact.value is None:
        return _FactResult(
            verdict="not_evidenced",
            reason="No README text is available to verify this number.",
            fault_type="unverified_number",
        )

    source_numbers = list(_NUM_RE.finditer(readme))
    supported: list[tuple[int, int, float, str]] = []
    contradicted: list[tuple[int, int, float, str]] = []
    for match in source_numbers:
        source_value = _match_value(match)
        source_unit = _unit(match.group("suffix") or "")
        if not _units_compatible(fact.unit, source_unit):
            continue
        shared = fact.words & _window_words(readme, match.start(), match.end())
        tolerance_unit = fact.unit or source_unit
        if _within_tolerance(fact.value, source_value, tolerance_unit):
            unique = (
                sum(
                    1
                    for other in source_numbers
                    if _within_tolerance(_match_value(other), source_value, source_unit)
                    and _units_compatible(source_unit, _unit(other.group("suffix") or ""))
                )
                == 1
            )
            # Support needs some metric context: >=1 shared content word, or a
            # unique number when the claim gives no context words at all.
            if shared or (not fact.words and unique):
                supported.append((match.start(), match.end(), source_value, source_unit))
        # Contradiction is narrower: same metric means >=2 shared content words in
        # the 6-word window, so "3.86x vs HF" does not contradict "1.70x vs vLLM".
        elif len(shared) >= 2:
            contradicted.append((match.start(), match.end(), source_value, source_unit))

    if supported:
        start, end, source_value, source_unit = supported[0]
        span = ClaimSpan(source="readme", text=_sentence_at(readme, start, end))
        note = ""
        if source_value != fact.value:
            tolerance = (
                "within 0.5 percentage points of"
                if (fact.unit or source_unit) == "%"
                else "within 5% of"
            )
            note = (
                f"{tolerance} the README value "
                f"({_fmt_value(source_value, source_unit)})."
            )
        return _FactResult(
            verdict="supported",
            reason=f"The README has the same metric with {_fmt_value(source_value, source_unit)}.",
            note=note,
            evidence=[span],
        )

    if contradicted:
        start, end, source_value, source_unit = contradicted[0]
        span = ClaimSpan(source="readme", text=_sentence_at(readme, start, end))
        return _FactResult(
            verdict="contradicted",
            reason=(
                "The README has the same metric with a materially different value "
                f"({_fmt_value(source_value, source_unit)} vs "
                f"{_fmt_value(fact.value, fact.unit)})."
            ),
            evidence=[span],
            fault_type="number_mismatch",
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
    if fact.kind == "number":
        return _number_verdict(fact, card)
    return _term_verdict(fact, card)


def verify_claim(text: str, card: ProjectCard) -> ClaimVerdict:
    """Verify one claim against one project card. Deterministic and offline."""
    claim_span = ClaimSpan(source="claim", text=text)
    unverified_scope = [
        term for term in _scope_terms(text) if not _scope_supported(term, card.readme or "")
    ]
    facts = extract_facts(text, card)
    if not facts:
        return ClaimVerdict(
            text=text,
            verdict="not_evidenced",
            reason="No number or tool/library fact could be extracted; unverified.",
            claim_span=claim_span,
            fault_type="scope_overclaim" if unverified_scope else "no_extractable_fact",
            unverified_scope=unverified_scope,
        )

    results = [_verify_fact(fact, card) for fact in facts]
    contradictions = [result for result in results if result.verdict == "contradicted"]
    if contradictions:
        result = contradictions[0]
        return ClaimVerdict(
            text=text,
            verdict="contradicted",
            reason=result.reason,
            claim_span=claim_span,
            evidence_spans=result.evidence,
            fault_type=result.fault_type,
            conflict_hint=_CONFLICT_HINT,
            unverified_scope=unverified_scope,
        )

    supported = [result for result in results if result.verdict == "supported"]
    unverified = [result for result in results if result.verdict == "not_evidenced"]
    dependency_present = any(result.dependency_present for result in supported)
    if unverified:
        reason = (
            f"{len(supported)} extracted fact(s) supported; "
            f"{len(unverified)} unverified. {unverified[0].reason}"
        )
        return ClaimVerdict(
            text=text,
            verdict="not_evidenced",
            reason=reason.strip(),
            claim_span=claim_span,
            evidence_spans=[
                span for result in supported for span in result.evidence
            ],
            fault_type=unverified[0].fault_type,
            unverified_scope=unverified_scope,
            dependency_present=dependency_present,
        )

    note = " ".join(result.note for result in supported if result.note).strip()
    return ClaimVerdict(
        text=text,
        verdict="supported",
        reason=f"All {len(supported)} extracted fact(s) are supported by the project evidence.",
        claim_span=claim_span,
        evidence_spans=[span for result in supported for span in result.evidence],
        note=note,
        fault_type="scope_overclaim" if unverified_scope else "none",
        unverified_scope=unverified_scope,
        dependency_present=dependency_present,
    )
