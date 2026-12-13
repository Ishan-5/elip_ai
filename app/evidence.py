"""Query-ranked evidence chunks for one public repository.

There is no generation and no model here. A README is sanitised exactly once
(:mod:`app.text`) and split into heading-aware blocks; a deterministic BM25 score
using the same tokenizer as claim verification orders the blocks. Every returned
span is a verbatim slice of the canonical source, so callers can quote it without
inventing anything.

The caller's query is resume-derived personal data. It is used only to score
chunks in memory: it is never echoed in the response, logged, cached or written to
disk. Repo metadata and README text are cached by owner/repo only.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from .claims import tokenize
from .github import (
    fetch_dependency_files,
    fetch_readme,
    fetch_repo_meta,
    parse_username,
)
from .models import EvidenceChunk, ProjectEvidence, RepoReadme
from .text import canonicalize_readme_meta, is_instruction_like

MAX_CHUNK_CHARS = 800
MIN_CHUNK_CHARS = 400
MAX_QUERY_CHARS = 500
MAX_K = 5
MAX_EVIDENCE_CHARS = 12_000
MAX_DEP_FILE_CHARS = 2_000
VALID_SOURCES = frozenset({"readme", "dependencies"})

_FENCE = re.compile(r"^\s{0,3}(?P<fence>```+|~~~+)")
_HEADING = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<title>.*?)\s*#*\s*$")
_HTML_TAG = re.compile(r"<[^>]+>")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


@dataclass(frozen=True)
class _Block:
    source: str
    heading_path: str
    start: int
    end: int
    atomic: bool = False


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _plain_heading(title: str) -> str:
    title = _LINK.sub(r"\1", title or "")
    title = _HTML_TAG.sub("", title)
    title = title.replace("**", "").replace("__", "").replace("`", "")
    return re.sub(r"\s+", " ", title).strip()[:120]


def _split_prose(text: str, start: int, end: int, heading: str) -> list[_Block]:
    """Split a long prose block at paragraph/sentence/word boundaries."""
    pieces: list[_Block] = []
    pos = start
    while end - pos > MAX_CHUNK_CHARS:
        window = pos + MAX_CHUNK_CHARS
        cut = -1
        for marker in ("\n\n", "\n", ". ", "! ", "? ", " "):
            idx = text.rfind(marker, pos + MIN_CHUNK_CHARS, window)
            if idx != -1:
                cut = idx + len(marker)
                break
        if cut <= pos:
            cut = window
        left, right = _trim(text, pos, cut)
        if left < right and not is_instruction_like(text[left:right]):
            pieces.append(_Block("readme", heading, left, right))
        pos = cut
    left, right = _trim(text, pos, end)
    if left < right and not is_instruction_like(text[left:right]):
        pieces.append(_Block("readme", heading, left, right))
    return pieces


def _readme_blocks(readme: str) -> list[_Block]:
    """Heading- and paragraph-aware blocks; fenced code is atomic."""
    blocks: list[_Block] = []
    stack: list[str] = []
    lines = readme.splitlines(keepends=True)
    pos = 0
    index = 0
    para_start: int | None = None
    para_end = 0
    para_heading = ""

    def flush_paragraph() -> None:
        nonlocal para_start, para_end, para_heading
        if para_start is not None:
            start, end = _trim(readme, para_start, para_end)
            if start < end and not is_instruction_like(readme[start:end]):
                blocks.extend(_split_prose(readme, start, end, para_heading))
            para_start = None

    while index < len(lines):
        line = lines[index]
        line_start = pos
        pos += len(line)
        stripped = line.strip()
        fence = _FENCE.match(line)
        if fence:
            flush_paragraph()
            marker = fence.group("fence")
            fence_start = line_start
            fence_end = pos
            heading = " > ".join(stack)
            index += 1
            closing = re.compile(
                rf"\s{{0,3}}{re.escape(marker[0])}{{{len(marker)},}}\s*"
            )
            while index < len(lines):
                inner = lines[index]
                pos += len(inner)
                fence_end = pos
                if closing.fullmatch(inner):
                    index += 1
                    break
                index += 1
            start, end = _trim(readme, fence_start, fence_end)
            if start < end:
                blocks.append(_Block("readme", heading, start, end, atomic=True))
            continue
        heading = _HEADING.match(line)
        if heading:
            flush_paragraph()
            level = len(heading.group("hashes"))
            title = _plain_heading(heading.group("title"))
            stack = stack[: level - 1]
            if title:
                stack.append(title)
            index += 1
            continue
        if not stripped:
            flush_paragraph()
            index += 1
            continue
        if para_start is None:
            para_start = line_start
            para_heading = " > ".join(stack)
        para_end = pos
        index += 1
    flush_paragraph()
    return blocks


def _group_blocks(blocks: list[_Block]) -> list[_Block]:
    """Merge adjacent short paragraphs up to MAX_CHUNK_CHARS; keep fences whole."""
    grouped: list[_Block] = []
    current: _Block | None = None
    for block in blocks:
        if block.atomic:
            if current is not None:
                grouped.append(current)
                current = None
            grouped.append(block)
            continue
        if current is None:
            current = block
        elif (
            current.heading_path == block.heading_path
            and block.end - current.start <= MAX_CHUNK_CHARS
        ):
            current = _Block(
                current.source, current.heading_path, current.start, block.end
            )
        else:
            grouped.append(current)
            current = block
    if current is not None:
        grouped.append(current)
    return grouped


def chunk_readme(readme: str, truncated: bool = False) -> list[EvidenceChunk]:
    """Return heading-aware chunks whose offsets index ``readme`` directly."""
    chunks: list[EvidenceChunk] = []
    for block in _group_blocks(_readme_blocks(readme)):
        span = readme[block.start : block.end]
        if not span.strip():
            continue
        chunks.append(
            EvidenceChunk(
                source="readme",
                heading_path=block.heading_path,
                span=span,
                start=block.start,
                end=block.end,
                readme_truncated=truncated,
            )
        )
    return chunks


def chunk_dependencies(files: dict[str, str]) -> list[EvidenceChunk]:
    """One labelled chunk per manifest, sanitised and length-capped."""
    chunks: list[EvidenceChunk] = []
    for name in sorted(files):
        canonical = canonicalize_readme_meta(files[name] or "")
        text = canonical.text[:MAX_DEP_FILE_CHARS]
        start, end = _trim(text, 0, len(text))
        if start >= end:
            continue
        chunks.append(
            EvidenceChunk(
                source=name,
                heading_path=name,
                span=text[start:end],
                start=start,
                end=end,
            )
        )
    return chunks


def _bm25_scores(chunks: list[EvidenceChunk], query: str) -> list[float]:
    """BM25 with k1=1.5, b=0.75 over the shared claim tokenizer."""
    documents = [tokenize(chunk.span) for chunk in chunks]
    total = len(documents)
    if total == 0:
        return []
    average = sum(len(doc) for doc in documents) / total or 1.0
    terms = list(dict.fromkeys(tokenize(query)))
    document_frequency: Counter[str] = Counter()
    for document in documents:
        document_frequency.update(set(document))
    scores: list[float] = []
    k1, b = 1.5, 0.75
    for document in documents:
        frequencies = Counter(document)
        length = len(document)
        score = 0.0
        for term in terms:
            freq = frequencies.get(term, 0)
            if not freq:
                continue
            df = document_frequency[term]
            idf = math.log(1.0 + (total - df + 0.5) / (df + 0.5))
            score += idf * (freq * (k1 + 1)) / (
                freq + k1 * (1 - b + b * length / average)
            )
        scores.append(round(score, 6))
    return scores


def rank_chunks(
    chunks: list[EvidenceChunk], query: str, k: int = 3
) -> tuple[list[EvidenceChunk], bool]:
    """Order chunks deterministically and cap the total returned text."""
    limit = max(1, min(int(k), MAX_K))
    scores = _bm25_scores(chunks, query)
    # A zero BM25 score means the chunk shares no query token. Returning it as
    # "evidence" would be noise, so only positive-scoring chunks are eligible.
    ordered = sorted(
        (
            (chunk, score)
            for chunk, score in zip(chunks, scores)
            if score > 0.0
        ),
        key=lambda pair: (
            -pair[1],
            0 if pair[0].source == "readme" else 1,
            pair[0].start,
            pair[0].end,
            pair[0].heading_path,
            pair[0].source,
        ),
    )
    selected: list[EvidenceChunk] = []
    used = 0
    output_truncated = False
    for chunk, score in ordered:
        if len(selected) >= limit:
            break
        if used + len(chunk.span) > MAX_EVIDENCE_CHARS:
            output_truncated = True
            break
        selected.append(chunk.model_copy(update={"score": score}))
        used += len(chunk.span)
    return selected, output_truncated


def _normalise_sources(sources: list[str] | None) -> set[str]:
    return {source for source in (sources or ["readme"]) if source in VALID_SOURCES}


async def get_repo_readme(github: str, repo: str) -> RepoReadme:
    """Return the full canonical README for one public repository.

    The text is the same sanitised, 20,000-character-capped README that every
    evidence span is measured against, so callers can search or quote it with
    offsets that match. README content is untrusted data: it is returned as
    text, never rendered or executed. A missing README is an empty result with
    ``reason: "readme_missing"``, not an error.
    """
    owner = parse_username(github)
    meta = await fetch_repo_meta(owner, repo)
    raw_readme, readme_path = await fetch_readme(owner, repo, meta.default_branch)
    canonical = canonicalize_readme_meta(raw_readme)
    result = RepoReadme(
        repo=meta.name,
        url=meta.url,
        default_branch=meta.default_branch,
        readme_path=readme_path,
        readme=canonical.text,
        readme_chars=len(canonical.text),
        readme_original_chars=canonical.original_chars,
        readme_truncated=canonical.truncated,
    )
    if not canonical.text:
        result.reason = "readme_missing"
    return result


async def get_project_evidence(
    github: str,
    repo: str,
    query: str,
    k: int = 3,
    sources: list[str] | None = None,
) -> ProjectEvidence:
    """Return up to ``k`` verbatim chunks for one public repo.

    Raises :class:`~app.github.GithubError` with ``repo_not_found`` for a missing
    or private repo. A missing README is an empty result with ``readme_missing``,
    not an exception. ``query`` is never stored or echoed.
    """
    owner = parse_username(github)
    meta = await fetch_repo_meta(owner, repo)
    raw_readme, readme_path = await fetch_readme(owner, repo, meta.default_branch)
    canonical = canonicalize_readme_meta(raw_readme)
    wanted = _normalise_sources(sources)
    if not wanted:
        wanted = {"readme"}

    capped_query = (query or "")[:MAX_QUERY_CHARS]
    query_truncated = len(query or "") > MAX_QUERY_CHARS
    result = ProjectEvidence(
        repo=meta.name,
        url=meta.url,
        readme_path=readme_path,
        readme_chars=len(canonical.text),
        readme_truncated=canonical.truncated,
        query_truncated=query_truncated,
    )
    if not canonical.text:
        result.reason = "readme_missing"
        return result
    if not capped_query.strip():
        result.reason = "empty_query"
        return result

    chunks: list[EvidenceChunk] = []
    if "readme" in wanted:
        chunks.extend(chunk_readme(canonical.text, canonical.truncated))
    if "dependencies" in wanted:
        files = await fetch_dependency_files(owner, repo, meta.default_branch)
        chunks.extend(chunk_dependencies(files))

    selected, output_truncated = rank_chunks(chunks, capped_query, k)
    result.chunks = selected
    result.output_truncated = output_truncated
    if not selected:
        result.reason = "no_matching_chunks"
    return result
