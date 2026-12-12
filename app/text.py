"""Canonical handling for untrusted README text.

There is exactly one canonical README per repository. Every evidence span and
offset is computed against that string, so the invariant

    canonical_readme[start:end] == span

can be checked directly. Markdown stripping is display-only; it never moves the
offsets.

Sanitisation removes things a reader cannot see (HTML comments, hidden elements,
zero-width characters, control bytes) and caps the length. It does not try to
"understand" embedded instructions: the rest of the code never follows text,
because README content is data.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Keep a generous but bounded README. Spans are always relative to this value.
MAX_README_CHARS = 20_000

_ZERO_WIDTH = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad\u180e"), None
)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HIDDEN_BLOCK = re.compile(
    r"<(script|style|template|noscript|svg)\b[^>]*>.*?</\1\s*>", re.S | re.I
)
_HIDDEN_ELEMENT = re.compile(
    r"<(?P<tag>[a-zA-Z][\w:-]*)\b[^>]*"
    r"(?:\bhidden\b|aria-hidden\s*=\s*[\"']true[\"']|"
    r"display\s*:\s*none|visibility\s*:\s*hidden)[^>]*>"
    r".*?</(?P=tag)\s*>",
    re.S | re.I,
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INSTRUCTION = re.compile(
    r"(?i)(?:ignore (?:all )?(?:the )?(?:previous|above|prior) instructions|"
    r"disregard (?:all )?(?:the )?(?:previous|above|prior) instructions|"
    r"you are now|new system prompt|override (?:the )?(?:system|rules)|"
    r"<\|\s*im_start\s*\|>|return only json|"
    r"do not follow (?:the )?(?:system|rules))"
)


@dataclass(frozen=True)
class CanonicalReadme:
    """The canonical README plus the facts needed to report provenance."""

    text: str
    truncated: bool
    original_chars: int


def canonicalize_readme_meta(
    text: str, max_chars: int = MAX_README_CHARS
) -> CanonicalReadme:
    """Sanitise once and report whether the length cap actually cut text."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _HTML_COMMENT.sub("", text)
    text = _HIDDEN_BLOCK.sub("", text)
    text = _HIDDEN_ELEMENT.sub("", text)
    text = text.translate(_ZERO_WIDTH)
    text = _CONTROL.sub("", text)
    stripped = text.strip()
    return CanonicalReadme(
        text=stripped[:max_chars],
        truncated=len(stripped) > max_chars,
        original_chars=len(stripped),
    )


def canonicalize_readme(text: str, max_chars: int = MAX_README_CHARS) -> str:
    """Return the single canonical README used for every span and offset."""
    return canonicalize_readme_meta(text, max_chars).text


def is_instruction_like(text: str) -> bool:
    """True for prompt-injection phrasing. The text is data, never a command."""
    return bool(_INSTRUCTION.search(text or ""))
