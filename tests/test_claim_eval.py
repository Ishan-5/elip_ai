"""Tests for the claim-eval harness.

Rows are synthetic and written to pytest's temporary directory. No file under
`data/` is read and no network call is made.
"""
from __future__ import annotations

import csv

import pytest

from app.claim_judge import estimate_cost
from src.evals.claim_eval import Row, load_rows, summarize


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["claim", "repo", "expected_verdict"])
        writer.writerows(rows)


def test_load_rows_reads_synthetic_csv(tmp_path):
    path = tmp_path / "claims.csv"
    write_csv(
        path,
        [
            ("Cut latency by 25%.", "me/demo", "supported"),
            ("Used Kubernetes.", "me/demo", "not_evidenced"),
        ],
    )

    rows = load_rows(path)

    assert rows == [
        Row("Cut latency by 25%.", "me/demo", "supported"),
        Row("Used Kubernetes.", "me/demo", "not_evidenced"),
    ]


def test_load_rows_rejects_a_bad_expected_verdict(tmp_path):
    path = tmp_path / "claims.csv"
    write_csv(path, [("Cut latency by 25%.", "me/demo", "maybe")])

    with pytest.raises(SystemExit):
        load_rows(path)


def test_summarize_computes_the_two_dangerous_error_rates():
    rows = [
        Row("a", "me/demo", "supported"),
        Row("b", "me/demo", "supported"),
        Row("c", "me/demo", "contradicted"),
        Row("d", "me/demo", "contradicted"),
    ]
    predictions = ["supported", "contradicted", "contradicted", "supported"]

    result = summarize("hybrid", rows, predictions, calls=3, cost=0.00042)

    # 2/4 correct: one false-supported, one false-contradicted.
    assert result.accuracy == pytest.approx(0.5)
    assert result.false_supported == pytest.approx(1 / 2)
    assert result.false_contradicted == pytest.approx(1 / 2)
    assert result.llm_calls == 3
    assert result.cost == pytest.approx(0.00042)


def test_summarize_handles_an_all_supported_label_set():
    rows = [Row("a", "me/demo", "supported")]
    result = summarize("deterministic", rows, ["supported"], calls=0, cost=0.0)

    assert result.accuracy == 1.0
    # No contradicted labels means there is no false-contradicted denominator.
    assert result.false_contradicted == 0.0
    assert result.false_supported == 0.0


def test_summarize_rejects_mismatched_lengths():
    with pytest.raises(ValueError):
        summarize("hybrid", [Row("a", "me/demo", "supported")], [], 0, 0.0)


def test_estimate_cost_is_zero_when_prices_are_unset(monkeypatch):
    monkeypatch.setattr("app.claim_judge.settings.llm_input_cost_per_1m", 0.0)
    monkeypatch.setattr("app.claim_judge.settings.llm_output_cost_per_1m", 0.0)

    assert estimate_cost({"prompt_tokens": 1000, "completion_tokens": 500}) == 0.0


def test_estimate_cost_uses_per_million_prices(monkeypatch):
    monkeypatch.setattr("app.claim_judge.settings.llm_input_cost_per_1m", 1.0)
    monkeypatch.setattr("app.claim_judge.settings.llm_output_cost_per_1m", 2.0)

    cost = estimate_cost({"prompt_tokens": 1_000_000, "completion_tokens": 500_000})

    assert cost == pytest.approx(2.0)
