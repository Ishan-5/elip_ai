from __future__ import annotations

import asyncio

import pytest

from app import service
from app.config import settings
from app.extract import heuristic_card
from app.github import GithubError, Profile, Repo, Skipped, parse_username
from app.jd import heuristic_requirements
from app.models import ProjectCard
from app.rank import global_gaps, rank_projects
from app.skills import canonicalize, dependency_skills, extract_skills
from app.text import canonicalize_readme
from evals.fixtures import JDS, PROFILES


def test_parse_username_variants():
    assert parse_username("https://github.com/Foo-Bar") == "Foo-Bar"
    assert parse_username("github.com/foo-bar") == "foo-bar"
    assert parse_username("  https://www.github.com/foo?tab=repositories#x  ") == "foo"
    assert parse_username("someone") == "someone"
    with pytest.raises(GithubError):
        parse_username("")
    with pytest.raises(GithubError):
        parse_username("https://gitlab.com/foo")


def test_skill_extraction_and_implications():
    skills = extract_skills("Built with Postgres, PyTorch and pgvector")
    assert "postgresql" in skills
    assert "sql" in skills  # implied by postgresql
    assert "pytorch" in skills
    assert "python" in skills  # implied by pytorch


def test_canonicalize_free_form_requirements():
    got = canonicalize(["Postgres", "LLM evals", "TypeScript"])
    assert "postgresql" in got and "sql" in got
    assert "llm evals" in got
    assert "typescript" in got


def test_jd_sections_split_must_and_nice():
    jd = """Backend Engineer
Requirements
- Strong Python and PostgreSQL
- REST APIs

Nice to have
- Docker
- Kubernetes
"""
    req = heuristic_requirements(jd)
    assert "python" in req.must_have
    assert "postgresql" in req.must_have
    assert "docker" in req.nice_to_have
    assert "docker" not in req.must_have
    assert req.role
    assert "backend engineer" in req.role.lower()


def test_jd_keeps_short_prose_requirement_lines():
    """Regression: real JDs put requirements in prose, not only bullet lists."""
    jd = """AI Engineer
Requirements
Worked with RAG pipelines or LLM evals
Strong communication skills
Python
"""
    req = heuristic_requirements(jd)
    assert "rag" in req.must_have
    assert "llm evals" in req.must_have
    assert "python" in req.must_have
    # "Strong communication skills" is content, not a section header.
    assert "skills" not in req.must_have


def test_hyphenated_repo_names_surface_skills():
    assert "llm evals" in extract_skills("agent-eval", strict=False)
    assert "llm" in extract_skills("llm-router", strict=False)
    assert "rag" in extract_skills("rag-eval-harness", strict=False)


def test_embeddings_requires_retrieval_context():
    # Neural-net internals are not the retrieval skill.
    assert "embeddings" not in extract_skills("Learned positional embeddings and a token embedding table.")
    # A real embedding model / vector use is.
    assert "embeddings" in extract_skills("Uses sentence-transformers MiniLM and a FAISS index.")
    assert "embeddings" in extract_skills("Semantic search over a pgvector store.")


@pytest.mark.parametrize(
    "text",
    [
        # token/positional internals sharing a sentence with a retrieval word
        "Each token is mapped to a token embedding before the transformer blocks; "
        "we report retrieval accuracy.",
        "The model learns positional embeddings. Retrieval metrics are in the paper.",
        "A token embedding table feeds the encoder, and FAISS stores the output.",
        "An embedding layer followed by a retrieval head.",
        # an explicit non-goal
        "This project does not use embeddings or vector search.",
    ],
)
def test_token_embeddings_never_count_as_search_embeddings(text):
    assert "embeddings" not in extract_skills(text)


@pytest.mark.parametrize(
    "text",
    [
        "Semantic search over a pgvector store.",
        "Documents are encoded with sentence-transformers and indexed in FAISS.",
        "Dense embeddings in a vector index.",
        "Token embeddings are averaged into document embeddings and searched with FAISS.",
    ],
)
def test_search_embeddings_are_credited(text):
    assert "embeddings" in extract_skills(text)


def test_dependency_files_prove_skills():
    libraries, skills, evidence = dependency_skills(
        {
            "requirements.txt": "sentence-transformers==2.2.2\nchromadb>=0.4\npydantic>=2\npytest\n",
            "package.json": '{"dependencies": {"react": "^18", "zod": "^3"}}',
        }
    )
    assert "sentence-transformers" in libraries
    assert "embeddings" in skills
    assert "vector database" in skills
    assert "structured outputs" in skills
    assert "testing" in skills
    assert "react" in skills
    assert any("embeddings <- sentence-transformers" in line for line in evidence)


def test_ranking_prefers_matching_projects():
    cards = [
        ProjectCard(
            name=p["name"], url=f"https://github.com/x/{p['name']}", description=p["description"],
            summary=p["summary"], stack=p["stack"], highlights=p["highlights"], metrics=p["metrics"],
            stars=p["stars"], readme_chars=p["readme_chars"], updated_at=p["updated_at"],
            has_demo=p["has_demo"],
        )
        for p in PROFILES
    ]
    # Every JD must put one of its expected projects first, including the
    # frontend and backend JDs: the ranker is not ML-only.
    for jd in JDS:
        ranked = rank_projects(cards, heuristic_requirements(jd["text"]))
        names = [p.name for p in ranked]
        assert names[0] in jd["expected"], (jd["id"], names[:3])
        assert all(p.rank == i + 1 for i, p in enumerate(ranked))
        assert all(0 <= p.score <= 100 for p in ranked)

    ai_jd = next(j for j in JDS if j["id"] == "ai-intern")
    ranked = rank_projects(cards, heuristic_requirements(ai_jd["text"]))
    names = [p.name for p in ranked]
    assert ranked[0].breakdown.skills > 0.5
    assert "todo-cli" in names[-2:]


def test_gaps_report_uncovered_requirements():
    card = ProjectCard(name="x", url="u", stack=["python"])
    req = heuristic_requirements("Requirements\n- Python\n- Kubernetes")
    gaps = global_gaps(rank_projects([card], req), req)
    assert any("kubernetes" in g.lower() for g in gaps)


def test_heuristic_card_extracts_signals():
    readme = """# Demo

A tiny service that turns notes into answers with citations. It uses a hybrid
retriever and streams responses.

- Achieves 92% recall@5 on a 200-question eval
- Ships with a live demo on Vercel

```bash
pip install demo
```
"""
    repo = Repo(
        name="demo",
        full_name="me/demo",
        url="https://github.com/me/demo",
        description="Notes QA service",
        homepage="https://demo.vercel.app",
        language="Python",
        topics=["fastapi", "rag"],
        stars=5,
        updated_at="2026-11-01T00:00:00Z",
        readme=readme,
    )
    card = heuristic_card(repo)
    assert card.has_demo
    assert "python" in card.stack
    assert card.metrics
    assert len(card.highlights) >= 1
    assert card.summary
    assert card.readme_chars == len(canonicalize_readme(readme))


def test_every_returned_repo_lands_in_exactly_one_bucket(monkeypatch):
    """`found` is the API's repo count; displayed + left off + skipped must match."""
    profile = Profile(
        username="octocat",
        name="Octo Cat",
        bio="",
        avatar_url="",
        public_repos=3,
        followers=0,
        html_url="https://github.com/octocat",
        repos_returned=3,
    )
    strong = Repo(
        name="rag-service",
        full_name="octocat/rag-service",
        url="https://github.com/octocat/rag-service",
        readme=(
            "# RAG service\n\nA retrieval service that answers questions with citations.\n\n"
            "- Hybrid BM25 + pgvector retrieval\n"
        ),
        language="Python",
    )
    weak = Repo(
        name="scratch",
        full_name="octocat/scratch",
        url="https://github.com/octocat/scratch",
        readme="",
    )
    skipped = Skipped(
        name="forked",
        url="https://github.com/octocat/forked",
        reason="fork of another project",
    )

    async def fake_fetch(username):
        return profile, [strong, weak], [skipped]

    async def fake_attach(username, repos):
        return None

    monkeypatch.setattr(service, "fetch_profile_bundle", fake_fetch)
    monkeypatch.setattr(service, "attach_evidence", fake_attach)
    service.clear_response_cache()

    jd = (
        "We are hiring an AI engineer to build RAG pipelines with Python, "
        "embeddings and vector search."
    )
    response = asyncio.run(service.rank_for_jd("octocat-counts", jd))

    counts = response.meta.counts
    assert counts.found == 3
    assert counts.balanced is True
    assert counts.found == counts.displayed + counts.left_off + counts.skipped
    buckets = (
        [p.name for p in response.projects]
        + [p.name for p in response.leave_off]
        + [s.name for s in response.skipped]
    )
    assert sorted(buckets) == ["forked", "rag-service", "scratch"]
    assert len(buckets) == len(set(buckets))


def test_repos_past_max_analyze_are_skipped_and_counts_stay_balanced(monkeypatch):
    profile = Profile(
        username="octocat-cap",
        name="Octo Cat",
        bio="",
        avatar_url="",
        public_repos=4,
        followers=0,
        html_url="https://github.com/octocat-cap",
        repos_returned=4,
    )
    repos = [
        Repo(
            name=f"project-{i}",
            full_name=f"octocat-cap/project-{i}",
            url=f"https://github.com/octocat-cap/project-{i}",
            readme="# project\n\nA retrieval service with citations.\n",
            language="Python",
        )
        for i in range(4)
    ]

    async def fake_fetch(username):
        return profile, list(repos), []

    async def fake_attach(username, batch):
        return None

    monkeypatch.setattr(settings, "max_analyze", 2)
    monkeypatch.setattr(service, "fetch_profile_bundle", fake_fetch)
    monkeypatch.setattr(service, "attach_evidence", fake_attach)
    service.clear_response_cache()

    jd = (
        "We are hiring an AI engineer to build RAG pipelines with Python, "
        "embeddings and vector search."
    )
    response = asyncio.run(service.rank_for_jd("octocat-cap", jd))

    overflow = [s for s in response.skipped if s.code == "over_max_analyze"]
    assert [s.name for s in overflow] == ["project-2", "project-3"]
    found_names = (
        [p.name for p in response.projects]
        + [p.name for p in response.leave_off]
        + [s.name for s in response.skipped]
    )
    assert sorted(found_names) == [f"project-{i}" for i in range(4)]
    counts = response.meta.counts
    assert counts.found == 4
    assert counts.balanced is True
    assert counts.found == counts.displayed + counts.left_off + counts.skipped


def test_heuristic_card_reads_dependency_evidence():
    """README never says 'embeddings'; requirements.txt does."""
    repo = Repo(
        name="rag-eval-harness",
        full_name="me/rag-eval-harness",
        url="https://github.com/me/rag-eval-harness",
        readme="# RAG stress tester\n\nCompares 13 retrieval pipeline configurations on SQuAD.\n",
        dependency_files={
            "requirements.txt": "sentence-transformers\nchromadb\npydantic\npytest\n"
        },
        language="Python",
        updated_at="2026-06-26T00:00:00Z",
    )
    card = heuristic_card(repo)
    assert "embeddings" in card.stack
    assert "vector database" in card.stack
    assert "structured outputs" in card.stack
    assert any("sentence-transformers" in line for line in card.evidence)
