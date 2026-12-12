"""Unit tests for the claim eval: CSV parsing, metrics and the CLI."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from evals import run_claims


def _verdict(verdict: str, fault_type: str = "none"):
    return SimpleNamespace(verdict=verdict, fault_type=fault_type)


def test_metrics_track_false_contradicted_and_false_supported():
    rows = [
        run_claims.Row("a", "r", "supported"),
        run_claims.Row("b", "r", "supported"),
        run_claims.Row("c", "r", "contradicted"),
        run_claims.Row("d", "r", "not_evidenced"),
        run_claims.Row("e", "r", "not_evidenced"),
    ]
    verdicts = [
        _verdict("supported", "none"),
        _verdict("contradicted", "number_mismatch"),
        _verdict("supported", "none"),
        _verdict("not_evidenced", "no_extractable_fact"),
        _verdict("supported", "none"),
    ]
    metrics = run_claims.compute_metrics(rows, verdicts).as_dict()

    assert metrics["total"] == 5
    assert metrics["correct"] == 2
    assert metrics["accuracy"] == 0.4
    # Expected != contradicted: rows a, b, d, e. Only b was contradicted.
    assert metrics["false_contradicted"] == 1
    assert metrics["false_contradicted_denominator"] == 4
    assert metrics["false_contradicted_rate"] == 0.25
    # Expected != supported: rows c, d, e. c and e were supported.
    assert metrics["false_supported"] == 2
    assert metrics["false_supported_denominator"] == 3
    assert metrics["false_supported_rate"] == 0.6667
    assert metrics["not_evidenced"] == 1
    assert metrics["not_evidenced_rate"] == 0.2
    assert metrics["per_fault_type"] == {
        "none": 3,
        "no_extractable_fact": 1,
        "number_mismatch": 1,
    }
    assert metrics["confusion"]["supported"] == {
        "contradicted": 1,
        "supported": 1,
    }


def test_metrics_use_none_for_empty_denominators():
    rows = [run_claims.Row("a", "r", "supported")]
    metrics = run_claims.compute_metrics(rows, [_verdict("supported")]).as_dict()
    assert metrics["false_contradicted_rate"] == 0.0
    assert metrics["false_supported_denominator"] == 0
    assert metrics["false_supported_rate"] is None


def test_load_rows_rejects_unknown_verdict(tmp_path):
    path = tmp_path / "claims.csv"
    path.write_text(
        "claim,repo,expected_verdict\nok,r,maybe\n", encoding="utf-8"
    )
    with pytest.raises(run_claims.CsvError, match="expected_verdict"):
        run_claims.load_rows(path)


def test_load_rows_rejects_missing_columns(tmp_path):
    path = tmp_path / "claims.csv"
    path.write_text("claim,expected_verdict\nok,supported\n", encoding="utf-8")
    with pytest.raises(run_claims.CsvError, match="repo"):
        run_claims.load_rows(path)


def test_committed_template_parses_and_is_synthetic():
    rows = run_claims.load_rows(run_claims.TEMPLATE_CSV)
    assert len(rows) >= 3
    assert {row.expected for row in rows} <= set(run_claims.VERDICTS)
    # The template must not carry a real person's name or repo.
    joined = " ".join(row.claim + " " + row.repo for row in rows).lower()
    for personal in ("ishan", "devansh", "routewise", "autostream", "hbtu"):
        assert personal not in joined


def test_main_prints_rates_without_claim_text(tmp_path, monkeypatch, capsys):
    path = tmp_path / "claims.csv"
    sentinel = "SENTINEL claim that must not be printed"
    path.write_text(
        "claim,repo,expected_verdict\n"
        f"{sentinel},demo,supported\n"
        "second claim,demo,contradicted\n",
        encoding="utf-8",
    )

    async def fake_verify(github, claims):
        assert github == "octocat"
        assert [c.repo for c in claims] == ["demo", "demo"]
        return SimpleNamespace(
            claims=[
                _verdict("supported", "none"),
                _verdict("contradicted", "number_mismatch"),
            ]
        )

    monkeypatch.setattr(run_claims, "verify_claims_for_profile", fake_verify)
    code = run_claims.main(["--github", "octocat", "--csv", str(path)])
    output = capsys.readouterr().out

    assert code == 0
    assert sentinel not in output
    assert "false-contradicted" in output
    assert "false-supported" in output
    assert "not_evidenced" in output
    assert "number_mismatch" in output
    assert "No gate" in output


def test_main_points_at_the_template_when_labels_are_missing(
    tmp_path, capsys
):
    code = run_claims.main(
        ["--github", "octocat", "--csv", str(tmp_path / "missing.csv")]
    )
    output = capsys.readouterr().out
    assert code == 2
    assert "claims.template.csv" in output
