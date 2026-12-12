"""Regression tests for the audit findings on synthetic profiles.

Each test pins one failure class that was reproduced against real GitHub data:

1. a low-star RAG repo was silently dropped before scoring;
2. a filler line such as "Built with python." became a fact;
3. a thin demo was credited with an upstream router's features;
4. "embeddings" was missed when it only appeared in requirements.txt, and was
   falsely detected from token/positional embeddings.

The fixtures are small hand-built repos that mirror the real READMEs, so these
run offline and fast.
"""
from __future__ import annotations

from app.extract import heuristic_card
from app.github import Repo
from app.grounding import attribution_conflict
from app.jd import heuristic_requirements
from app.models import ProjectCard, RankedProject, ScoreBreakdown
from app.rank import leave_off_projects, rank_projects, resume_worthy

JD = """AI Engineer (LLM systems) - Intern

Requirements
Worked with RAG pipelines or LLM evals
Embeddings and vector search
Python
Nice to have
Docker
"""

UPSTREAM_README = """# router-demo

A standalone RAG Q&A assistant that consumes the deployed upstream router purely
over HTTP -- the same way any third-party app would. It does **not** import or
depend on the upstream router source repo.

## What it proves

- **Difficulty-based tier routing**: every question is scored and routed to the
  cheapest tier that can handle it (cheap / mid / frontier).
- **Semantic cache**: repeat/near-duplicate questions return free, instantly.
- **Web-search branch**: time-sensitive questions skip the LLM entirely.
- **Forced-tier comparison**: the same question answered on cheap/mid/frontier
  shows what the router saved you.

## Setup

```powershell
python -m venv venv
venv\\Scripts\\python -m pip install -r requirements.txt
```
"""

RAG_README = """# RAG Pipeline Stress-Test Framework

A systematic framework for evaluating and comparing RAG pipeline configurations,
measuring not just accuracy but where and why pipelines fail.

Evaluated 13 pipeline configurations across 500 SQuAD v2.0 queries each. The
framework implements hybrid retrieval, reranking and dense-retrieval baselines,
then reports recall@k, MRR and latency per configuration.
"""


def _card(name: str, readme: str, *, deps: dict[str, str] | None = None,
          stars: int = 0, updated: str = "2026-06-26T00:00:00Z",
          description: str = "", language: str = "Python") -> ProjectCard:
    repo = Repo(
        name=name,
        full_name=f"octocat/{name}",
        url=f"https://github.com/octocat/{name}",
        description=description,
        language=language,
        stars=stars,
        updated_at=updated,
        readme=readme,
        dependency_files=deps or {},
    )
    return heuristic_card(repo)


def test_relevant_rag_repo_is_not_dropped_for_low_stars():
    cards = [
        _card(
            "rag-eval-harness",
            RAG_README,
            deps={
                "requirements.txt": "sentence-transformers\nchromadb\nrank-bm25\npytest\n"
            },
            stars=0,
            updated="2026-06-26T00:00:00Z",
        ),
        _card(
            "streaming-chat-demo",
            "# streaming-chat-demo\n\nA streaming chat UI for a hosted model. "
            "Built with Streamlit and a remote API key.\n",
            deps={"requirements.txt": "streamlit\nopenai\n"},
            stars=120,
            updated="2026-11-01T00:00:00Z",
        ),
        _card(
            "algorithms-practice",
            "# algorithms-practice\n\nSolutions to common data-structures and algorithms problems in Python.\n"
            "Each file contains a short explanation and unit tests so the repo can be\n"
            "used as a study reference. Covers arrays, trees, graphs and dynamic programming.\n",
            description="Data structures and algorithms practice",
            stars=2,
            updated="2025-01-01T00:00:00Z",
        ),
    ]

    req = heuristic_requirements(JD)
    assert "rag" in req.must_have and "llm evals" in req.must_have

    ranked = rank_projects(cards, req)
    by_name = {c.name: c for c in cards}
    shortlist = [p for p in ranked if resume_worthy(by_name[p.name], p)][:14]
    names = [p.name for p in shortlist]

    assert "rag-eval-harness" in names, names
    assert shortlist[0].name == "rag-eval-harness"
    ranked_names = [p.name for p in ranked]
    assert ranked_names.index("rag-eval-harness") < ranked_names.index(
        "algorithms-practice"
    )


def test_no_built_with_python_evidence_fact():
    card = _card(
        "document-loaders-demo",
        "# document-loaders-demo\n\nBuilt with python.\n\n"
        "A small collection of loaders for odd file formats used in a larger RAG demo.\n",
        deps={"requirements.txt": "langchain\npython-dotenv\n"},
        description="Document loaders",
    )
    facts = " ".join(f.fact for f in card.evidence_facts).lower()
    assert "built with python" not in facts
    assert all(not f.fact.lower().startswith("built ") for f in card.evidence_facts)


def test_upstream_features_are_not_attributed_to_demo():
    card = _card(
        "router-demo",
        UPSTREAM_README,
        deps={"requirements.txt": "httpx\nstreamlit\npython-dotenv\n"},
        description="RAG Q&A demo over a hosted router",
    )
    claimed = "Built difficulty-based tier routing across cheap, mid and frontier models."
    assert attribution_conflict(claimed, card)

    # A "What it proves" line describes observed upstream behaviour, so it must
    # not become a first-person evidence fact either.
    facts = " ".join(f.fact for f in card.evidence_facts).lower()
    assert "tier routing" not in facts
    assert "cheap" not in facts


def test_embeddings_from_dependency_file_not_readme():
    card = _card(
        "llm-router",
        "# llm-router\n\nRoutes requests to the cheapest model tier that can handle them. "
        "Includes a difficulty model, a semantic cache and a small evaluation harness.\n",
        deps={"requirements.txt": "sentence-transformers\nlightgbm\nfastapi\n"},
    )
    assert "embeddings" in card.stack
    assert any("sentence-transformers" in line for line in card.evidence)


def test_token_embeddings_are_not_retrieval_embeddings():
    card = _card(
        "mini-gpt",
        "# mini-gpt\n\nA minimal PyTorch re-implementation of GPT for training and inference. "
        "It uses learned positional embeddings and a token embedding table, plus a causal "
        "self-attention stack.\n",
        deps={"requirements.txt": "torch\nnumpy\n"},
    )
    assert "pytorch" in card.stack
    assert "embeddings" not in card.stack


def test_readme_promises_never_become_summary_or_evidence_facts():
    card = _card(
        "image-captioner",
        "# image-captioner\n\nRecurrent Neural Network captions your images. "
        "This implementation is batched, uses Torch, runs on a GPU, and supports "
        "CNN finetuning on top of a pretrained checkpoint.\n\n"
        "This current code gets ~0.9 CIDEr. I will submit the actual result soon.\n",
        deps={"requirements.txt": "torch\nnumpy\n"},
        description="Efficient Image Captioning code in Torch",
    )
    assert "submit" not in card.summary.lower()
    facts = " ".join(f.fact for f in card.evidence_facts).lower()
    assert "submit" not in facts
    assert all(not f.fact.lower().startswith("i will") for f in card.evidence_facts)


def test_every_analyzed_repo_is_displayed_or_left_off():
    """Regression: leave_off used to be capped at 16, so 29 analyzed showed up as
    12 displayed + 16 left off = 28. The counts must reconcile exactly."""
    cards = [
        ProjectCard(
            name=f"repo-{i}",
            url=f"https://github.com/me/repo-{i}",
            stack=["python"],
            readme_chars=1000,
            updated_at="2026-01-01T00:00:00Z",
        )
        for i in range(21)
    ]
    ranked = [
        RankedProject(
            rank=i + 1,
            name=f"repo-{i}",
            url=f"https://github.com/me/repo-{i}",
            score=10.0 + i,
            breakdown=ScoreBreakdown(skills=0.1, relevance=0.1, quality=0.2, total=0.1),
        )
        for i in range(21)
    ]
    leave_off = leave_off_projects(ranked, cards, {"repo-0"})
    assert len(leave_off) == 20, "leave_off must not silently truncate"
    assert len(leave_off) + 1 == len(cards)
    assert {p.name for p in leave_off} == {f"repo-{i}" for i in range(1, 21)}


def test_leave_off_explains_every_excluded_project():
    needs_readme = ProjectCard(
        name="new_project",
        url="https://github.com/octocat/new_project",
        needs_readme=True,
        readme_chars=12,
    )
    weak = ProjectCard(name="scratch", url="u", weak_evidence=True)
    unrelated = ProjectCard(
        name="portfolio",
        url="u",
        stack=["javascript"],
        readme_chars=1200,
        updated_at="2026-01-01T00:00:00Z",
    )
    ranked = [
        RankedProject(
            rank=1,
            name="scratch",
            url="u",
            score=5.0,
            breakdown=ScoreBreakdown(skills=0, relevance=0.1, quality=0.2, total=0.05),
        ),
        RankedProject(
            rank=2,
            name="portfolio",
            url="u",
            score=8.0,
            breakdown=ScoreBreakdown(skills=0, relevance=0.2, quality=0.3, total=0.08),
        ),
        RankedProject(
            rank=3,
            name="new_project",
            url="u",
            score=12.0,
            breakdown=ScoreBreakdown(skills=0, relevance=0.2, quality=0.3, total=0.12),
        ),
    ]
    leave_off = leave_off_projects(ranked, [needs_readme, weak, unrelated], set())
    by_name = {p.name: p for p in leave_off}
    assert "new_project" in by_name and by_name["new_project"].needs_readme
    assert "README" in by_name["new_project"].reason
    assert "scratch" in by_name and by_name["scratch"].reason
    assert "portfolio" in by_name and by_name["portfolio"].reason
    assert all(p.reason.strip() for p in leave_off)
