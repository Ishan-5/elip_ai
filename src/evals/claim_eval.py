"""Compare deterministic, LLM-only and hybrid claim verification.

Input: ``data/claims.csv`` with columns ``claim,repo,expected_verdict`` where
``repo`` is ``owner/name`` (or a GitHub URL). The script fetches the public
README/dependency files once per repo, then runs:

* deterministic: :func:`app.claims.verify_claim`
* LLM-only: :func:`app.claim_judge.judge_claim`
* hybrid: :func:`app.claim_judge.verify_claim_with_judge`

Reports accuracy plus the two dangerous error rates:

* false-contradicted: predicted contradicted, expected anything else
* false-supported: predicted supported, expected anything else

LLM calls and approximate USD cost are reported. Cost is only priced when
``LLM_INPUT_COST_PER_1M`` / ``LLM_OUTPUT_COST_PER_1M`` are set; otherwise token
counts are shown and cost is marked unpriced. No claim text is written to disk.

Usage:
    python src/evals/claim_eval.py
    python src/evals/claim_eval.py --csv data/claims.csv --limit 20
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.claim_judge import estimate_cost, judge_claim, verify_claim_with_judge  # noqa: E402
from app.claims import verify_claim  # noqa: E402
from app.config import settings  # noqa: E402
from app.github import fetch_dependency_files, fetch_readme  # noqa: E402
from app.models import ProjectCard  # noqa: E402
from app.skills import dependency_skills  # noqa: E402

EXPECTED = {"supported", "not_evidenced", "contradicted"}
STRATEGIES = ("deterministic", "llm-only", "hybrid")


@dataclass
class Row:
    claim: str
    repo: str
    expected: str


@dataclass
class Result:
    name: str
    accuracy: float
    false_contradicted: float
    false_supported: float
    llm_calls: int
    cost: float = 0.0


def load_rows(path: Path) -> list[Row]:
    if not path.exists():
        raise SystemExit(
            f"{path} not found. Create it with columns: claim,repo,expected_verdict"
        )
    rows: list[Row] = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"claim", "repo", "expected_verdict"} - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f"{path} is missing columns: {', '.join(sorted(missing))}")
        for line_no, raw in enumerate(reader, start=2):
            claim = (raw.get("claim") or "").strip()
            repo = (raw.get("repo") or "").strip()
            expected = (raw.get("expected_verdict") or "").strip().lower()
            if not claim and not repo:
                continue
            if expected not in EXPECTED:
                raise SystemExit(
                    f"{path}:{line_no}: expected_verdict must be one of {sorted(EXPECTED)}"
                )
            rows.append(Row(claim=claim, repo=repo, expected=expected))
    if not rows:
        raise SystemExit(f"{path} has no claim rows.")
    return rows


def split_repo(value: str) -> tuple[str, str]:
    text = value.strip()
    text = text.removeprefix("https://github.com/").removeprefix("http://github.com/")
    text = text.removesuffix(".git").strip("/")
    parts = [part for part in text.split("/") if part]
    if len(parts) < 2:
        raise ValueError(f"repo must be owner/name or a GitHub URL, got {value!r}")
    return parts[0], parts[1]


async def load_card(repo: str) -> tuple[str, ProjectCard]:
    owner, name = split_repo(repo)
    readme, files = await asyncio.gather(
        fetch_readme(owner, name),
        fetch_dependency_files(owner, name),
    )
    libraries, _, _ = dependency_skills(files)
    return repo, ProjectCard(
        name=name,
        url=f"https://github.com/{owner}/{name}",
        readme=readme,
        dependency_files=files,
        dependencies=libraries,
    )


def llm_only_verdict(output) -> str:
    if output is None:
        return "not_evidenced"
    return output.verdict


async def run_deterministic(row: Row, card: ProjectCard) -> tuple[str, int, float]:
    return verify_claim(row.claim, card).verdict, 0, 0.0


async def run_llm_only(row: Row, card: ProjectCard, cache: bool) -> tuple[str, int, float]:
    outcome = await judge_claim(row.claim, card, use_cache=cache)
    return (
        llm_only_verdict(outcome.output),
        outcome.calls,
        estimate_cost(outcome.usage),
    )


async def run_hybrid(row: Row, card: ProjectCard, cache: bool) -> tuple[str, int, float]:
    verdict, outcome = await verify_claim_with_judge(row.claim, card, use_cache=cache)
    return verdict.verdict, outcome.calls, estimate_cost(outcome.usage)


RUNNERS = {
    "deterministic": run_deterministic,
    "llm-only": run_llm_only,
    "hybrid": run_hybrid,
}


def summarize(
    name: str,
    rows: list[Row],
    predictions: list[str],
    calls: int,
    cost: float,
) -> Result:
    if len(rows) != len(predictions):
        raise ValueError("rows and predictions must be the same length")
    total = len(rows)
    correct = sum(pred == row.expected for pred, row in zip(predictions, rows))
    not_contradicted = [row for row in rows if row.expected != "contradicted"]
    not_supported = [row for row in rows if row.expected != "supported"]
    false_contradicted = sum(
        pred == "contradicted" and row.expected != "contradicted"
        for pred, row in zip(predictions, rows)
    )
    false_supported = sum(
        pred == "supported" and row.expected != "supported"
        for pred, row in zip(predictions, rows)
    )
    return Result(
        name=name,
        accuracy=correct / total if total else 0.0,
        false_contradicted=(
            false_contradicted / len(not_contradicted) if not_contradicted else 0.0
        ),
        false_supported=false_supported / len(not_supported) if not_supported else 0.0,
        llm_calls=calls,
        cost=round(cost, 6),
    )


async def evaluate(path: Path, limit: int | None, cache: bool) -> list[Result]:
    rows = load_rows(path)
    if limit:
        rows = rows[: max(1, limit)]

    unique_repos = list(dict.fromkeys(row.repo for row in rows))
    cards: dict[str, ProjectCard] = {}
    for repo in unique_repos:
        try:
            key, card = await load_card(repo)
        except Exception as exc:  # noqa: BLE001 - a bad row should not kill the report
            print(f"WARN: could not load {repo}: {exc}")
            continue
        cards[key] = card
    if not cards:
        raise SystemExit("No repos could be loaded; check the repo column or network.")

    usable = [row for row in rows if row.repo in cards]
    if not usable:
        raise SystemExit("No rows matched a loaded repo.")

    results: list[Result] = []
    for name in STRATEGIES:
        runner = RUNNERS[name]
        predictions: list[str] = []
        calls = 0
        cost = 0.0
        for row in usable:
            verdict, row_calls, row_cost = await runner(row, cards[row.repo], cache)
            predictions.append(verdict)
            calls += row_calls
            cost += row_cost
        result = summarize(name, usable, predictions, calls, cost)
        results.append(result)

    print(f"Rows: {len(usable)}   Repos: {len(cards)}   Cache: {'on' if cache else 'off'}")
    if not settings.llm_enabled:
        print("WARNING: no GROQ_API_KEY; LLM-only and hybrid report deterministic fallbacks.")
    if settings.llm_input_cost_per_1m == 0 and settings.llm_output_cost_per_1m == 0:
        print("Cost: unpriced (set LLM_INPUT_COST_PER_1M / LLM_OUTPUT_COST_PER_1M).")
    header = (
        f"{'strategy':<16}{'accuracy':>10}{'false-contra':>15}"
        f"{'false-support':>16}{'llm calls':>11}{'cost USD':>12}"
    )
    print(header)
    print("-" * len(header))
    for result in results:
        print(
            f"{result.name:<16}{result.accuracy:>10.3f}"
            f"{result.false_contradicted:>15.3f}{result.false_supported:>16.3f}"
            f"{result.llm_calls:>11}{result.cost:>12.6f}"
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--csv",
        type=Path,
        default=ROOT / "data" / "claims.csv",
        help="CSV with claim,repo,expected_verdict (default: data/claims.csv)",
    )
    parser.add_argument("--limit", type=int, default=None, help="evaluate only the first N rows")
    parser.add_argument(
        "--cache",
        action="store_true",
        help="use the hashed disk cache (off by default so call counts are real)",
    )
    args = parser.parse_args()
    asyncio.run(evaluate(args.csv, args.limit, args.cache))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
