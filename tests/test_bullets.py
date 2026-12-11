from __future__ import annotations

from app.bullets import _usable_llm_bullet, can_write_bullets, template_bullets
from app.grounding import filler_bullet
from app.models import ProjectCard


def test_template_bullets_rejects_meta_commentary():
    card = ProjectCard(
        name="docs-archive",
        url="https://github.com/me/docs-archive",
        description="Old documentation archive",
        summary="It's kept around mainly for historical.",
        highlights=["Replicability, use the same files as when developing locally."],
        stack=["python", "docker"],
    )
    bullets = template_bullets(card, ["python"])
    assert "It's kept around mainly for historical." not in bullets
    assert bullets and all(b[0].isupper() and b.endswith(".") for b in bullets)


def test_template_bullets_uses_summary_and_highlight():
    card = ProjectCard(
        name="rag-notes",
        url="https://github.com/me/rag-notes",
        summary="Answers questions over personal notes with citations from source chunks.",
        highlights=["Hybrid BM25 + pgvector retrieval"],
        metrics=["94% recall@5"],
        stack=["python", "rag"],
    )
    bullets = template_bullets(card, ["python", "rag"])
    joined = " ".join(bullets).lower()
    assert "citations" in joined
    assert "hybrid bm25 + pgvector retrieval" in joined
    assert len(bullets) == 2


def test_template_bullets_never_emits_filler_or_metric_only():
    card = ProjectCard(
        name="minGPT",
        url="https://github.com/me/minGPT",
        summary="Minimal PyTorch re-implementation of GPT for training and inference.",
        metrics=["124M"],
        stack=["python", "pytorch"],
    )
    bullets = template_bullets(card, ["python", "pytorch"])
    joined = " ".join(bullets).lower()
    # One good sentence is better than padding with "Built with python." or a
    # bare "Measured impact" line.
    assert len(bullets) == 1
    assert "built with" not in joined
    assert "measured impact" not in joined
    assert "124m" not in joined


def test_marketing_prose_is_not_a_bullet():
    card = ProjectCard(
        name="smartmeal",
        url="https://github.com/me/smartmeal",
        summary=(
            "Most meal planners begin with an empty kitchen and a full shopping budget. "
            "SmartMeal begins with the food already in your fridge."
        ),
        highlights=["Session tokens are random 256-bit values and stored as SHA-256 digests."],
        stack=["python"],
    )
    bullets = template_bullets(card, ["python"])
    assert not any(b.lower().startswith("most ") for b in bullets)
    assert bullets  # the concrete security detail is still usable


def test_no_evidence_means_no_bullets():
    thin = ProjectCard(name="empty", url="u", weak_evidence=True)
    assert not can_write_bullets(thin)
    assert template_bullets(thin, []) == []

    # README missing AND no dependency manifest -> cannot verify anything.
    no_readme = ProjectCard(name="x", url="u", needs_readme=True)
    assert not can_write_bullets(no_readme)
    assert template_bullets(no_readme, ["python"]) == []


def test_filler_is_rejected():
    for text in ("Built with python.", "Built demo with python.", "Developed the app with JavaScript."):
        assert filler_bullet(text), text
    assert not filler_bullet("Built a hybrid retrieval pipeline that cites source chunks.")


def test_llm_bullet_validation():
    card = ProjectCard(name="x", url="u", stack=["fastapi", "python"])
    assert _usable_llm_bullet("Built a FastAPI service that streams answers to users.", card)
    assert not _usable_llm_bullet("It's kept around mainly for historical reasons.", card)
    assert not _usable_llm_bullet("This repository is a fork of something old and stale.", card)
    assert not _usable_llm_bullet("Built with python.", card)


def test_llm_bullet_rejects_invented_numbers():
    card = ProjectCard(
        name="nanoGPT",
        url="u",
        summary="Trains a small GPT on Shakespeare.",
        stack=["python", "pytorch"],
        metrics=["1.2s per step"],
    )
    assert _usable_llm_bullet("Trained a GPT model at 1.2s per step using PyTorch.", card)
    assert not _usable_llm_bullet("Achieved 100% accuracy over 16K examples.", card)
    assert not _usable_llm_bullet("Improved throughput by 40% with 8 GPUs.", card)
    assert not _usable_llm_bullet("Trained the model with 99% accuracy in Python.", card)
