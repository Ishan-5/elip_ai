"""Fail if a live-looking secret is present in the working tree.

    python scripts/scan_secrets.py

This is a guard, not a vault: it catches the common accident (pasting a key into
.env and committing it) and points at the rotation steps. It deliberately skips
.venv, caches and binary files.
"""
from __future__ import annotations

import re
import subprocess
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


def _history_findings() -> list[tuple[str, str, str]]:
    """Scan every commit diff for live-looking secrets.

    Returns ``(short_commit, path, label)`` tuples. The secret itself is never
    printed, so this output is safe to paste into an issue. ``git log -p`` covers
    added and removed lines, including files that no longer exist.
    """
    try:
        proc = subprocess.run(
            ["git", "log", "--all", "-p", "--no-color", "--format=@@@%H"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
    except OSError as exc:  # pragma: no cover - git is available in CI
        print(f"Could not run git: {exc}")
        return []
    if proc.returncode != 0:
        print(f"git log failed: {proc.stderr.strip()}")
        return []

    findings: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    commit = ""
    path = ""
    for line in proc.stdout.splitlines():
        if line.startswith("@@@"):
            commit = line[3:].strip()
            continue
        if line.startswith("+++ b/"):
            path = line[6:].strip()
            continue
        if line.startswith(("--- a/", "@@", "diff --git", "index ", "new file", "deleted file")):
            continue
        for label, pattern in PATTERNS:
            if pattern.search(line):
                key = (commit[:12], path, label)
                if key not in seen:
                    seen.add(key)
                    findings.append(key)
    return findings


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    history = "--history" in args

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

    historical: list[tuple[str, str, str]] = []
    if history:
        historical = _history_findings()

    if not findings and not historical:
        scope = "working tree and git history" if history else "working tree"
        print(f"No live-looking secrets found in the {scope}.")
        return 0

    if findings:
        print("Potential secrets in the working tree:\n")
        for path, lineno, label in findings:
            print(f"  {path.relative_to(ROOT)}:{lineno}  {label}")

    if historical:
        print("Potential secrets in git history (commit, file, pattern):\n")
        for commit, path, label in historical:
            print(f"  {commit}  {path or '(no path)'}  {label}")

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
