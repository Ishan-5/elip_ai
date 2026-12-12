"""Deterministic claim eval over a gitignored CSV of human labels.

    python -m evals.run_claims --github <user>
    python -m evals.run_claims --github <user> --csv data/claims.csv

The CSV is personal data and is gitignored. It must have exactly these columns:

    claim,repo,expected_verdict

``repo`` may be empty (the verifier then matches the claim to a repo by name).
``expected_verdict`` is one of ``supported``, ``not_evidenced`` or ``contradicted``.

This script never prints claim text, only counts. It reports:

* **false-contradicted rate**: the share of claims that should not be contradicted
  but were. Contradicting a true bullet is the most damaging error, so it is the
  primary guardrail.
* **false-supported rate**: the share of claims that should not be supported but
  were. This is the hallucination direction.
* **% not_evidenced**: how often the verifier abstains.
* **per-fault-type counts** for the predicted verdicts, plus a small confusion
  table of expected -> predicted.

There is no built-in pass/fail gate. These labels are yours, and a small CSV is a
sanity check, not a benchmark. Read the rates; do not treat a tiny sample as truth.

A synthetic template lives at ``data/claims.template.csv``. Copy it to
``data/claims.csv`` and replace the rows with your own labels.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.models import Claim  # noqa: E402
from app.service import verify_claims_for_profile  # noqa: E402

VERDICTS = ("supported", "not_evidenced", "contradicted")
DEFAULT_CSV = ROOT / "data" / "claims.csv"
TEMPLATE_CSV = ROOT / "data" / "claims.template.csv"


class CsvError(ValueError):
    """The labels file is missing a column or has an invalid value."""


@dataclass(frozen=True)
class Row:
    claim: str
    repo: str
    expected: str


@dataclass
class Metrics:
    total: int = 0
    correct: int = 0
    false_contradicted: int = 0
    false_contradicted_denominator: int = 0
    false_supported: int = 0
    false_supported_denominator: int = 0
    not_evidenced: int = 0
    per_fault_type: Counter = field(default_factory=Counter)
    confusion: dict[str, Counter] = field(default_factory=dict)

    @staticmethod
    def _rate(hits: int, denominator: int) -> float | None:
        return round(hits / denominator, 4) if denominator else None

    def as_dict(self) -> dict:
        return {
            "total": self.total,
            "correct": self.correct,
            "accuracy": self._rate(self.correct, self.total),
            "false_contradicted": self.false_contradicted,
            "false_contradicted_denominator": self.false_contradicted_denominator,
            "false_contradicted_rate": self._rate(
                self.false_contradicted, self.false_contradicted_denominator
            ),
            "false_supported": self.false_supported,
            "false_supported_denominator": self.false_supported_denominator,
            "false_supported_rate": self._rate(
                self.false_supported, self.false_supported_denominator
            ),
            "not_evidenced": self.not_evidenced,
            "not_evidenced_rate": self._rate(self.not_evidenced, self.total),
            "per_fault_type": dict(sorted(self.per_fault_type.items())),
            "confusion": {
                expected: dict(sorted(counts.items()))
                for expected, counts in sorted(self.confusion.items())
            },
        }


def load_rows(path: Path) -> list[Row]:
    """Read and validate the labels CSV. No verdict is inferred from the claim."""
    if not path.exists():
        raise FileNotFoundError(path)
    rows: list[Row] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        missing = {"claim", "repo", "expected_verdict"} - columns
        if missing:
            raise CsvError(
                "CSV is missing column(s): " + ", ".join(sorted(missing))
            )
        for number, raw in enumerate(reader, start=2):
            claim = (raw.get("claim") or "").strip()
            repo = (raw.get("repo") or "").strip()
            expected = (raw.get("expected_verdict") or "").strip().lower()
            if not claim:
                raise CsvError(f"line {number}: empty claim")
            if expected not in VERDICTS:
                raise CsvError(
                    f"line {number}: expected_verdict must be one of "
                    + ", ".join(VERDICTS)
                )
            rows.append(Row(claim=claim, repo=repo, expected=expected))
    if not rows:
        raise CsvError("CSV has no data rows")
    return rows


def compute_metrics(rows: list[Row], verdicts: list) -> Metrics:
    """Compare predicted verdicts to labels without ever printing claim text."""
    if len(rows) != len(verdicts):
        raise ValueError("expected one verdict per row")
    metrics = Metrics(total=len(rows))
    for row, verdict in zip(rows, verdicts):
        predicted = verdict.verdict
        metrics.confusion.setdefault(row.expected, Counter())[predicted] += 1
        metrics.per_fault_type[verdict.fault_type] += 1
        if predicted == row.expected:
            metrics.correct += 1
        if predicted == "not_evidenced":
            metrics.not_evidenced += 1
        if row.expected != "contradicted":
            metrics.false_contradicted_denominator += 1
            if predicted == "contradicted":
                metrics.false_contradicted += 1
        if row.expected != "supported":
            metrics.false_supported_denominator += 1
            if predicted == "supported":
                metrics.false_supported += 1
    return metrics


def _percent(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate * 100:.1f}%"


def print_report(metrics: Metrics) -> None:
    print(f"rows: {metrics.total}   correct: {metrics.correct}/{metrics.total}"
          f" ({_percent(metrics.as_dict()['accuracy'])})")
    print("\nGuardrail rates (lower is better)")
    print(
        f"  false-contradicted  {metrics.false_contradicted}/"
        f"{metrics.false_contradicted_denominator}"
        f" ({_percent(metrics.as_dict()['false_contradicted_rate'])})"
        "   expected != contradicted, predicted contradicted"
    )
    print(
        f"  false-supported     {metrics.false_supported}/"
        f"{metrics.false_supported_denominator}"
        f" ({_percent(metrics.as_dict()['false_supported_rate'])})"
        "   expected != supported, predicted supported"
    )
    print(
        f"  not_evidenced       {metrics.not_evidenced}/{metrics.total}"
        f" ({_percent(metrics.as_dict()['not_evidenced_rate'])})"
        "   predicted not_evidenced"
    )
    print("\nPer-fault-type (predicted)")
    if metrics.per_fault_type:
        width = max(len(name) for name in metrics.per_fault_type)
        for fault_type, count in sorted(metrics.per_fault_type.items()):
            print(f"  {fault_type:<{width}}  {count}")
    else:
        print("  (none)")
    print("\nConfusion (expected -> predicted)")
    for expected in VERDICTS:
        counts = metrics.confusion.get(expected)
        if not counts:
            continue
        cells = ", ".join(
            f"{predicted} {count}" for predicted, count in sorted(counts.items())
        )
        print(f"  {expected:<14} -> {cells}")
    print(
        "\nNo gate: labels are yours. A small CSV is a sanity check, not a benchmark."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--github",
        default=os.getenv("REPORANK_EVAL_GITHUB", ""),
        help="public GitHub username the claims refer to (default: REPORANK_EVAL_GITHUB)",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=DEFAULT_CSV,
        help="labels CSV (default: data/claims.csv)",
    )
    parser.add_argument("--json", action="store_true", help="also print JSON metrics")
    args = parser.parse_args(argv)

    if not args.github:
        parser.error("--github is required (or set REPORANK_EVAL_GITHUB)")

    try:
        rows = load_rows(args.csv)
    except FileNotFoundError:
        print(f"Labels file not found: {args.csv}")
        print(
            f"Copy {TEMPLATE_CSV} to {DEFAULT_CSV} and replace the synthetic rows "
            "with your own labels."
        )
        return 2
    except CsvError as exc:
        print(f"Invalid labels file: {exc}")
        return 2

    import asyncio

    report = asyncio.run(
        verify_claims_for_profile(
            args.github,
            [Claim(text=row.claim, repo=row.repo or None) for row in rows],
        )
    )
    metrics = compute_metrics(rows, report.claims)
    print_report(metrics)
    if args.json:
        print(json.dumps(metrics.as_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
