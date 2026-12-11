"""Fail if a live-looking secret is present in the working tree.

    python scripts/scan_secrets.py

This is a guard, not a vault: it catches the common accident (pasting a key into
.env and committing it) and points at the rotation steps. It deliberately skips
.venv, caches and binary files.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules", "dist", "build"}
SKIP_FILES = {".env"}  # checked explicitly, but allowed to contain a *real* key locally
TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg",
    ".js", ".ts", ".html", ".css", ".ps1", ".sh", ".example", ".env",
}
PATTERNS = [
    ("Groq key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}")),
    ("OpenAI key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{20,}")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]


def iter_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name in SKIP_FILES:
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {"Dockerfile"}:
            continue
        yield path


def main() -> int:
    findings: list[tuple[Path, int, str]] = []
    for path in iter_files():
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pattern in PATTERNS:
                if pattern.search(line):
                    findings.append((path, lineno, label))

    env = ROOT / ".env"
    if env.exists():
        for lineno, line in enumerate(env.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
            if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
                continue
            name, _, value = line.partition("=")
            if value.strip() and any(p.search(value) for _, p in PATTERNS):
                findings.append((env, lineno, f"populated secret in {name.strip()}"))

    if not findings:
        print("No live-looking secrets found.")
        return 0

    print("Potential secrets found:\n")
    for path, lineno, label in findings:
        print(f"  {path.relative_to(ROOT)}:{lineno}  {label}")
    print(
        "\nIf a real key was committed or shared:\n"
        "  1. Rotate it in the provider console (old key = dead).\n"
        "  2. Remove it from the working tree and from git history\n"
        "     (git filter-repo or BFG), then force-push.\n"
        "  3. Put the new key only in .env (gitignored) or the host's secret store.\n"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
