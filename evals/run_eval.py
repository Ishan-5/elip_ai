"""Offline eval: does the ranker put the right projects on top?

This is deliberately *not* a "1.000 precision" showcase. The labels in
``evals/fixtures.py`` were written by the developer who also wrote the ranker,
so they are a sanity check, not ground truth. To make that impossible to miss,
the report:

* uses hit@3 (did the expected project appear at all?) as the primary metric;
* compares against naive baselines (stars, recency, TF-IDF-only, random);
* prints the label source, and says so loudly when labels are provisional;
* supports real human labels via ``evals/labels.json`` without code changes.

Usage:
    python -m evals.run_eval
"""
from __future__ import annotations

import json
import math
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.jd import heuristic_requirements  # noqa: E402
from app.models import ProjectCard  # noqa: E402
from app.rank import (  # noqa: E402
    _card_haystack,
    _cosine,
    _tfidf_docs,
    rank_projects,
)
from evals.fixtures import JDS, PROFILES  # noqa: E402

K = 3
LABELS_FILE = ROOT / "evals" / "labels.json"


def cards() -> list[ProjectCard]:
    return [
        ProjectCard(
            name=p["name"],
            url=f"https://github.com/example/{p['name']}",
            description=p["description"],
            summary=p["summary"],
            stack=p["stack"],
            highlights=p["highlights"],
            metrics=p["metrics"],
            stars=p["stars"],
            readme_chars=p["readme_chars"],
            updated_at=p["updated_at"],
            has_demo=p["has_demo"],
        )
        for p in PROFILES
    ]


def load_labels() -> tuple[dict[str, list[str]], str]:
    """Real human labels override the developer-authored fixtures."""
    if LABELS_FILE.exists():
        try:
            data = json.loads(LABELS_FILE.read_text(encoding="utf-8"))
            labels = {k: v for k, v in (data.get("labels") or {}).items() if v}
            if labels:
                note = data.get("note") or "evals/labels.json"
                return labels, f"human labels ({note})"
        except (json.JSONDecodeError, OSError):
            pass
    return {jd["id"]: jd["expected"] for jd in JDS}, "developer-authored fixtures (PROVISIONAL)"


# --- metrics ----------------------------------------------------------------


def hit_at_k(predicted: list[str], expected: list[str], k: int = K) -> float:
    return 1.0 if set(predicted[:k]) & set(expected) else 0.0


def precision_at_k(predicted: list[str], expected: list[str], k: int = K) -> float:
    # Standard precision@k: relevant hits / k. Dividing by min(k, len(expected))
    # inflates the number when a JD has only one labelled project.
    return len(set(predicted[:k]) & set(expected)) / k


def ndcg_at_k(predicted: list[str], expected: list[str], k: int = K) -> float:
    gains = [1.0 if name in expected else 0.0 for name in predicted[:k]]
    dcg = sum(g / math.log2(i + 2) for i, g in enumerate(gains))
    ideal = sum(1.0 / math.log2(i + 2) for i in range(min(k, len(expected))))
    return dcg / ideal if ideal else 0.0


# --- baselines --------------------------------------------------------------


def by_stars(project_cards: list[ProjectCard], _req) -> list[str]:
    return [c.name for c in sorted(project_cards, key=lambda c: c.stars, reverse=True)]


def by_recency(project_cards: list[ProjectCard], _req) -> list[str]:
    def key(card: ProjectCard) -> float:
        try:
            return datetime.fromisoformat(card.updated_at.replace("Z", "+00:00")).timestamp()
        except (ValueError, AttributeError):
            return 0.0

    return [c.name for c in sorted(project_cards, key=key, reverse=True)]


def by_tfidf(project_cards: list[ProjectCard], req) -> list[str]:
    texts = [_card_haystack(c) for c in project_cards] + [
        " ".join([req.role, *req.must_have, *req.nice_to_have])
    ]
    vectors = _tfidf_docs(texts)
    jd_vec = vectors[-1]
    scored = [
        (card.name, _cosine(vec, jd_vec))
        for card, vec in zip(project_cards, vectors[:-1])
    ]
    return [name for name, _ in sorted(scored, key=lambda kv: kv[1], reverse=True)]


def by_random(project_cards: list[ProjectCard], _req) -> list[str]:
    names = [c.name for c in project_cards]
    random.Random(0).shuffle(names)
    return names


def random_expected_hit(project_cards: list[ProjectCard], expected: list[str]) -> float:
    """Expected hit@3 if ranking were uniformly random (no lucky single shuffle)."""
    n = len(project_cards)
    hits = len([e for e in expected if e in {c.name for c in project_cards}])
    # P(at least one of the k drawn is in the hit set) = 1 - C(n-hits,k)/C(n,k)
    if n == 0 or hits == 0:
        return 0.0
    k = min(K, n)
    miss = 1.0
    for i in range(k):
        miss *= (n - hits - i) / (n - i)
    return 1.0 - miss


# --- report -----------------------------------------------------------------


def evaluate(name: str, ranker, project_cards, jd_rows, labels) -> dict[str, float]:
    hits, precs, ndcgs = [], [], []
    for jd in jd_rows:
        req = heuristic_requirements(jd["text"])
        predicted = ranker(project_cards, req)
        expected = labels[jd["id"]]
        hits.append(hit_at_k(predicted, expected))
        precs.append(precision_at_k(predicted, expected))
        ndcgs.append(ndcg_at_k(predicted, expected))
    return {
        "hit@3": sum(hits) / len(hits),
        "precision@3": sum(precs) / len(precs),
        "nDCG@3": sum(ndcgs) / len(ndcgs),
    }


def main() -> int:
    project_cards = cards()
    labels, label_source = load_labels()
    jd_rows = [jd for jd in JDS if jd["id"] in labels]

    rankers = {
        "RepoRank hybrid": lambda cs, req: [p.name for p in rank_projects(cs, req)],
        "stars": by_stars,
        "recency": by_recency,
        "tf-idf only": by_tfidf,
    }
    results = {
        name: evaluate(name, fn, project_cards, jd_rows, labels)
        for name, fn in rankers.items()
    }

    random_expectation = sum(
        random_expected_hit(project_cards, labels[jd["id"]]) for jd in jd_rows
    ) / len(jd_rows)
    names = {c.name for c in project_cards}
    random_precision = sum(
        len([e for e in labels[jd["id"]] if e in names]) / max(1, len(project_cards))
        for jd in jd_rows
    ) / len(jd_rows)
    results["random (expected)"] = {
        "hit@3": random_expectation,
        "precision@3": random_precision,
        "nDCG@3": float("nan"),
    }

    print(f"Label source: {label_source}")
    print(f"Jobs: {len(jd_rows)}   Projects: {len(project_cards)}   K={K}\n")

    # Per-JD detail for the hybrid model only.
    for jd in jd_rows:
        req = heuristic_requirements(jd["text"])
        predicted = [p.name for p in rank_projects(project_cards, req)]
        expected = labels[jd["id"]]
        print(f"[{jd['id']}] {jd['role']}")
        print(f"  must-have: {', '.join(req.must_have) or '(none)'}")
        print(f"  top-{K}:    {', '.join(predicted[:K])}")
        print(f"  expected: {', '.join(expected)}")
        print(
            f"  hit@{K}={hit_at_k(predicted, expected):.0f}  "
            f"precision@{K}={precision_at_k(predicted, expected):.2f}  "
            f"nDCG@{K}={ndcg_at_k(predicted, expected):.2f}\n"
        )

    header = f"{'ranker':<20}{'hit@3':>8}{'precision@3':>14}{'nDCG@3':>10}"
    print(header)
    print("-" * len(header))
    for name, row in results.items():
        ndcg = row["nDCG@3"]
        ndcg_text = "n/a" if math.isnan(ndcg) else f"{ndcg:.3f}"
        print(f"{name:<20}{row['hit@3']:>8.3f}{row['precision@3']:>14.3f}{ndcg_text:>10}")

    print(
        "\nNote: hit@3 is the honest primary metric. precision@3 is relevant hits / 3, "
        "so it looks low when a JD has only one or two labelled projects; compare it "
        "against the baselines rather than in isolation."
    )
    if "PROVISIONAL" in label_source:
        print(
            "\nWARNING: labels were authored by the same person who wrote the ranker. "
            "Treat this as a regression test, not evidence of real-world accuracy. "
            "Add independent labels to evals/labels.json to make the numbers meaningful."
        )
    if len(jd_rows) < 5:
        print(
            f"\nWARNING: only {len(jd_rows)} labelled JDs. A 1.000 hit@3 here means "
            f"{len(jd_rows)} hits out of {len(jd_rows)} - a smoke test, not a benchmark."
        )

    hybrid = results["RepoRank hybrid"]
    best_naive = max(
        (row["hit@3"] for name, row in results.items() if name in {"stars", "recency", "tf-idf only"}),
        default=0.0,
    )
    # A meaningful, honest gate: the hybrid must not be worse than the best naive
    # baseline on hit@3, and must beat chance comfortably.
    passed = hybrid["hit@3"] >= best_naive and hybrid["hit@3"] > random_expectation
    print(
        f"\nGate: hybrid hit@3 ({hybrid['hit@3']:.3f}) >= best naive "
        f"({best_naive:.3f}) and > random ({random_expectation:.3f})."
    )
    if abs(hybrid["hit@3"] - best_naive) < 1e-9:
        print(
            "NOTE: the hybrid only ties the best naive baseline on hit@3. This eval "
            "does not show that the skill/quality weights add anything."
        )
    print("\nEVAL PASSED (smoke/regression gate)" if passed else "\nEVAL FAILED (ranking regressed)")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
