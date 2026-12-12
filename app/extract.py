"""Turn canonical repos + READMEs + dependency manifests into project cards.

Extraction is deterministic and source-grounded. Every fact is a verbatim span
of the canonical README; markdown is stripped only for display.
"""
from __future__ import annotations

import re

from .github import Repo
from .grounding import (
    dangling_text,
    is_observed_heading,
    observed_text,
    placeholder_text,
    setup_prose,
)
from .models import EvidenceFact, FactSheet, ProjectCard, Provenance
from .skills import dependency_skills, extract_skills, is_hypothetical
from .text import canonicalize_readme_meta, is_instruction_like

_BADGE = re.compile(r"!\[[^\]]*\]\([^)]*\)|\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_BARE_URL = re.compile(r"https?://[^\s)<>\"]+")
_HTML = re.compile(r"<[^>]+>")
_HEADING = re.compile(r"(?m)^\s{0,3}#{1,6}\s*")
_INLINE_HEADING = re.compile(r"\s#{2,6}\s+")
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
_METRIC = re.compile(
    r"(?i)"
    r"\b\d[\d,.]*\s*%"  # 92%, 1.5%
    r"|\b\d[\d,.]*\s*x\b"  # 3x
    r"|\b\d[\d,.]*\s*(?:k|m|ms|s|sec|seconds|minutes|users|customers|stars|"
    r"downloads|installs|requests|qps|rps|tokens|params|gb|mb)\b"  # 200 users, 1.2s
    r"|\b(?:f1|accuracy|precision|recall|mrr|ndcg)\b[^\n]{0,14}?\d[\d.]*\s*%?"  # accuracy 0.91
)
_DEMO_HOSTS = (
    "vercel.app", "netlify.app", "streamlit.app", "huggingface.co/spaces",
    "hf.space", "onrender.com", "railway.app", "fly.dev", "github.io",
)
_INSTRUCTIONAL = (
    "pip install", "npm install", "yarn add", "pnpm add", "git clone", "cd ",
    "python -m", "python3 -m", "source venv", "copy .env", "cp .env", "set your",
    "create a meta developer app", "open http", "visit http", "read the docs",
    "see the docs", "documentation", "license", "contributing", "table of contents",
    "quick start", "quickstart", "installation", "setup", "run the", "to run",
    "install ", "usage", "clone the repo", "add your", "build a ", "build an ",
    "build the ", "create a ", "create an ", "run ", "use ", "add a ", "add an ",
    "set up", "configure", "start the", "open the", "copy the", "project settings",
    "api key", "service_role",
)
_META_STARTS = (
    "it's", "it is", "this repository", "this repo", "this is a", "the goal",
    "here", "note:", "disclaimer", "the problem", "overview", "update ",
    "you can", "you'll", "you will", "if you", "there's", "there is",
    "warning", "see ", "check ", "visit ", "running ", "now ", "finally,",
    "once we", "the last thing", "no problem", "phew", "great,",
)
# Tutorial narration ("this is telling the script to...", "for example, we can
# run...") is documentation, not a description of what the project does.
_TUTORIAL_START = re.compile(
    r"(?i)^(?:this\s+(?:is\s+)?(?:telling|tells|means|shows)|"
    r"for\s+example|we\s+(?:can|need|will|are|have)|let'?s|"
    r"you(?:'ll|\s+will|\s+can|\s+should|\s+need)|in\s+this\s+case|"
    r"to\s+do\s+(?:this|that)|the\s+(?:script|command|following|notebook)|"
    r"as\s+follows|here'?s|below|above|see\s+the|read\s+the|note\s+that|"
    r"keep\s+in\s+mind|at\s+this\s+point|next[,]|then[,]|first[,]|second[,]|"
    r"once\s|after\s|before\s|okay[,]|alright[,]|phew[,]|warning[,]|"
    r"tip[:]|hint[:]|troubleshoot|faq\b)"
)
_INSTRUCTIONAL_HEADING = re.compile(
    r"(?i)(quick ?start|getting started|setup|set up|install|usage|how to|run(?:ning)?\b|"
    r"configur|deploy|try it|next steps|roadmap|development)"
)
_IMPERATIVE = re.compile(
    r"(?i)^(?:for each|register|open|create|add|run|use|set|install|configure|build|"
    r"paste|start|launch|try|follow|navigate|go to|click|select|enter|copy|clone|"
    r"download|make sure|ensure)\b"
)
# Marketing framing is not evidence about what the project actually does.
_MARKETING = re.compile(
    r"(?i)\b(?:revolutionary|best[- ]in[- ]class|world[- ]class|cutting[- ]edge|"
    r"game[- ]chang(?:er|ing)|state[- ]of[- ]the[- ]art|next[- ]generation|"
    r"seamless(?:ly)?|effortless(?:ly)?|empower(?:s|ing)?|unlock(?:s|ing)?|"
    r"transform(?:s|ing)?|supercharge(?:s|d)?|the future of)\b"
)



def _clean_md(text: str) -> str:
    text = _BADGE.sub("", text)
    text = _LINK.sub(lambda m: f"{m.group(1)} ({m.group(2)})", text)
    text = _HEADING.sub("", text)
    text = _INLINE_HEADING.sub(" ", text)
    text = _HTML.sub("", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    return re.sub(r"\s+", " ", text).strip()


def _heading_block(block: str) -> bool:
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    return bool(lines) and all(line.startswith("#") for line in lines)


def _command_block(block: str) -> bool:
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    if not lines:
        return False
    command_starts = ("git ", "pip ", "python ", "python3 ", "cd ", "cp ", "source ", "npm ", "yarn ", "pnpm ")
    return sum(line.startswith(command_starts) for line in lines) / len(lines) >= 0.5


def _readme_paragraphs(readme: str) -> list[str]:
    readme = re.sub(r"```.*?```", " ", readme or "", flags=re.S)
    blocks = re.split(r"\n\s*\n", readme)
    out: list[str] = []
    for block in blocks:
        block = block.strip()
        if not block or _heading_block(block) or _command_block(block):
            continue
        cleaned = _clean_md(block)
        if len(cleaned) >= 50 and not cleaned.lower().startswith("table of contents"):
            out.append(cleaned)
    return out


def _sentence_or_trim(text: str, limit: int = 240) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= limit:
        return text
    cut = re.split(r"(?<=[.!?])\s+", text)[0]
    if len(cut) <= limit and cut != text:
        return cut
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:")


def _clean_summary(text: str) -> str:
    """Drop non-goal / upstream sentences ("does not import", "consumes over HTTP")."""
    text = re.sub(r"\s+", " ", (text or "").strip())
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    kept = [
        s for s in sentences
        if not is_hypothetical(s)
        and not placeholder_text(s)
        and not setup_prose(s)
        and not s.lower().startswith(_META_STARTS)
        and not _TUTORIAL_START.search(s)
    ]
    cleaned = " ".join(kept[:2]) or ""
    cleaned = _sentence_or_trim(re.sub(r"[:;,]\s*$", "", cleaned), 300)
    return "" if dangling_text(cleaned) else cleaned


def _usable_summary(text: str) -> bool:
    text = (text or "").strip()
    low = text.lower()
    if not (40 <= len(text) <= 320):
        return False
    if low.startswith(_META_STARTS) or _TUTORIAL_START.search(text):
        return False
    if placeholder_text(text) or dangling_text(text):
        return False
    if setup_prose(text):
        return False
    if text.endswith("?") or low.startswith(("how ", "why ", "what ")):
        return False
    if any(marker in low for marker in _INSTRUCTIONAL[:8]):
        return False
    if not re.search(r"[a-z]{3,}", low):
        return False
    return True


def _usable_highlight(text: str) -> bool:
    text = (text or "").strip()
    low = text.lower()
    if not (24 <= len(text) <= 200):
        return False
    if low.startswith(_META_STARTS) or _TUTORIAL_START.search(text):
        return False
    if placeholder_text(text) or dangling_text(text):
        return False
    if setup_prose(text) or _MARKETING.search(text):
        return False
    if _IMPERATIVE.match(text):
        return False
    if text.endswith("?") or low.startswith(("how ", "why ", "what ")):
        return False
    if text.startswith(("-", "`")) or " --" in text:
        return False
    if any(low.startswith(marker) or marker in low[:40] for marker in _INSTRUCTIONAL):
        return False
    if "![" in text or "](" in text:
        return False
    if not re.search(r"[a-z]{3,}", low):
        return False
    return True


def _evidence_text(readme: str) -> str:
    """README text with code, hypotheticals and upstream/non-goals removed."""
    readme = re.sub(r"```.*?```", " ", readme or "", flags=re.S)
    sentences: list[str] = []
    for block in re.split(r"\n\s*\n", readme):
        for sentence in re.split(r"(?<=[.!?])\s+", block):
            sentence = _clean_md(sentence)
            if not sentence or is_hypothetical(sentence):
                continue
            sentences.append(sentence)
    return " ".join(sentences)


_BULLET_MULTILINE = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+", re.M)
_HEADING_LINE = re.compile(r"^\s{0,3}#{1,6}\s+(.+)$")


def _trimmed(readme: str, start: int, end: int) -> tuple[int, int]:
    while start < end and readme[start].isspace():
        start += 1
    while end > start and readme[end - 1].isspace():
        end -= 1
    return start, end


def _blocks(readme: str):
    """Yield (start, end) for paragraphs outside fenced code blocks."""
    start: int | None = None
    offset = 0
    in_fence = False
    for line in readme.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            if start is not None:
                yield start, offset
                start = None
            in_fence = not in_fence
        elif in_fence:
            pass
        elif not stripped:
            if start is not None:
                yield start, offset
                start = None
        elif start is None:
            start = offset
        offset += len(line)
    if start is not None:
        yield start, offset


def _fact_from_span(
    readme: str,
    start: int,
    end: int,
    *,
    declared_outcomes: str = "",
) -> EvidenceFact | None:
    start, end = _trimmed(readme, start, end)
    if start >= end:
        return None
    span = readme[start:end]
    if is_instruction_like(span):
        return None
    fact = _clean_md(span)
    if not fact or is_instruction_like(fact):
        return None
    # Observed/upstream results ("what it proves", benchmarks) are not
    # first-person facts, even when they appear as indented prose.
    if declared_outcomes and fact.lower() in declared_outcomes:
        return None
    if not _usable_highlight(fact) or is_hypothetical(fact):
        return None
    return EvidenceFact(
        fact=fact,
        span=span,
        source="readme",
        start=start,
        end=end,
    )


def extract_evidence_facts(readme: str, limit: int = 4) -> list[EvidenceFact]:
    """Return short, verbatim README facts with offsets into ``readme``.

    List items are preferred; prose sentences are a fallback for READMEs that do
    not use lists. Sentences may wrap across lines; the span keeps the original
    newlines, while ``fact`` is display text with whitespace collapsed. Nothing
    is generated: ``fact`` is README wording with markdown characters removed.
    """
    declared_outcomes = _clean_md(observed_text(readme)).lower()
    facts: list[EvidenceFact] = []
    seen: set[str] = set()
    heading = ""

    def add(start: int, end: int) -> None:
        if len(facts) >= limit:
            return
        item = _fact_from_span(readme, start, end, declared_outcomes=declared_outcomes)
        if item and item.fact.lower() not in seen:
            seen.add(item.fact.lower())
            facts.append(item)

    for block_start, block_end in _blocks(readme):
        block = readme[block_start:block_end]
        lines = block.splitlines(keepends=True)
        if not lines:
            continue

        # A block may start with a heading; the rest is its body.
        body_start = block_start
        first = lines[0].rstrip("\r\n")
        heading_match = _HEADING_LINE.match(first)
        if heading_match:
            heading = heading_match.group(1).strip()
            body_start += len(lines[0])
            lines = lines[1:]
        if not lines:
            continue

        body = readme[body_start:block_end]
        if not body.strip():
            continue
        skip_section = bool(
            _INSTRUCTIONAL_HEADING.search(heading) or is_observed_heading(heading)
        )

        # Lists: one bullet per item, including wrapped continuation lines.
        if _BULLET.match(body):
            if skip_section:
                continue
            matches = list(_BULLET_MULTILINE.finditer(body))
            for index, match in enumerate(matches):
                end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
                add(body_start + match.end(), body_start + end)
                if len(facts) >= limit:
                    return facts
            continue

        # Prose: sentences may wrap across lines.
        if skip_section:
            continue
        for sentence in re.finditer(r"[^.!?]+(?:[.!?]+|$)", body):
            add(body_start + sentence.start(), body_start + sentence.end())
            if len(facts) >= limit:
                return facts

    return facts[:limit]


def heuristic_card(repo: Repo) -> ProjectCard:
    canonical = canonicalize_readme_meta(repo.readme or "")
    readme = canonical.text
    paragraphs = _readme_paragraphs(readme)
    readme_summary = next((p for p in paragraphs if _usable_summary(p)), "")
    # A concise GitHub description is usually a better one-line summary than the
    # first usable README paragraph (which is often setup/tutorial narration).
    if _usable_summary(repo.description or ""):
        summary = _clean_summary(repo.description)
    else:
        summary = _clean_summary(readme_summary) or _clean_summary(repo.description or "")

    highlights: list[str] = []
    declared_outcomes = _clean_md(observed_text(readme)).lower()
    heading = ""
    for line in re.sub(r"```.*?```", " ", readme, flags=re.S).splitlines():
        heading_match = re.match(r"^\s{0,3}#{1,6}\s+(.+)$", line)
        if heading_match:
            heading = heading_match.group(1).strip()
            continue
        if _BULLET.match(line):
            if _INSTRUCTIONAL_HEADING.search(heading):
                continue
            cleaned = _clean_md(_BULLET.sub("", line))
            # Bullets under "What it proves" / "Results" describe observed or
            # upstream behaviour, so they must not become first-person highlights.
            if _clean_md(cleaned).lower() in declared_outcomes:
                continue
            if _usable_highlight(cleaned) and not is_hypothetical(cleaned):
                highlights.append(cleaned)
        if len(highlights) >= 6:
            break

    evidence_facts = extract_evidence_facts(readme)
    metrics = list(dict.fromkeys(m.strip() for m in _METRIC.findall(readme)))[:5]
    if not metrics:
        metrics = [b for b in highlights if _METRIC.search(b)][:3]

    libraries, dep_skills, dep_evidence = dependency_skills(repo.dependency_files)
    metadata_text = " ".join([repo.language, *repo.topics, repo.description])
    evidence_text = _evidence_text(readme)
    metadata_skills = extract_skills(metadata_text, strict=False)
    readme_skills = extract_skills(" ".join([*highlights[:5], evidence_text]), strict=True)
    stack = sorted(set(metadata_skills) | set(readme_skills) | set(dep_skills))
    if not stack and repo.language:
        stack = [repo.language.lower()]

    evidence = list(dep_evidence)
    evidence += [f"{s} <- repo metadata" for s in metadata_skills if s not in dep_skills]
    evidence += [
        f"{s} <- README" for s in readme_skills if s not in dep_skills and s not in metadata_skills
    ]

    links = [u.rstrip(".,") for u in _BARE_URL.findall(readme)]
    links = [u for u in dict.fromkeys(links) if "github.com" not in u][:5]
    has_demo = bool(repo.homepage) or any(h in " ".join(links).lower() for h in _DEMO_HOSTS)
    if repo.homepage:
        links.insert(0, repo.homepage)

    readme_chars = len(readme)
    needs_readme = readme_chars < 300
    has_concrete = bool(
        repo.description.strip() or highlights or libraries or summary or repo.homepage
    )
    weak_evidence = needs_readme and not has_concrete
    unique_evidence = list(dict.fromkeys(evidence))[:20]
    dependencies = libraries[:30]
    fact_metrics = metrics[:4]
    provenance = Provenance(
        fetched_at=repo.fetched_at,
        default_branch=repo.default_branch,
        head_sha=repo.head_sha,
    )
    fact_sheet = FactSheet(
        repo=repo.name,
        url=repo.url,
        provenance=provenance,
        readme_path=repo.readme_path,
        readme_chars=readme_chars,
        readme_truncated=canonical.truncated,
        languages=dict(repo.languages),
        facts=evidence_facts,
        dependencies=dependencies,
        evidence=unique_evidence,
        metrics=fact_metrics,
    )

    return ProjectCard(
        name=repo.name,
        url=repo.url,
        description=repo.description,
        summary=summary,
        stack=stack,
        highlights=highlights[:4],
        evidence_facts=evidence_facts,
        metrics=fact_metrics,
        links=list(dict.fromkeys(links))[:5],
        dependencies=dependencies,
        evidence=unique_evidence,
        stars=repo.stars,
        forks=repo.forks,
        readme_chars=readme_chars,
        readme_truncated=canonical.truncated,
        readme_path=repo.readme_path,
        languages=dict(repo.languages),
        provenance=provenance,
        fact_sheet=fact_sheet,
        updated_at=repo.updated_at,
        has_demo=has_demo,
        needs_readme=needs_readme,
        weak_evidence=weak_evidence,
        readme=readme,
        dependency_files=dict(repo.dependency_files),
    )


def build_cards(repos: list[Repo]) -> list[ProjectCard]:
    return [heuristic_card(r) for r in repos]
