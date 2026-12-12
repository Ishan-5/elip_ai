"""Resume-project review: verdicts, unused facts, structured hints, no wording.

All fixtures are synthetic. Bullet text never touches the network or disk.
"""
from __future__ import annotations

import asyncio

from app import review, service
from app.github import Profile, Repo
from app.models import EvidenceFact, GithubProfile, ProjectCard, ResumeProject

README = (
    "# Demo\n\n"
    "We reduced tail latency by 25% and reached 10,000 downloads.\n\n"
    "Built with FastAPI and pgvector.\n"
)


def _span(text: str) -> EvidenceFact:
    start = README.find(text)
    assert start >= 0
    return EvidenceFact(fact=text, span=text, start=start, end=start + len(text))


def _card() -> ProjectCard:
    return ProjectCard(
        name="demo",
        url="https://github.com/octocat/demo",
        readme=README,
        dependencies=["fastapi", "pgvector"],
        dependency_files={
            "requirements.txt": "fastapi==0.115.0\npgvector==0.2.7\n",
        },
        evidence_facts=[_span("25%"), _span("10,000 downloads")],
        metrics=["25%", "10,000 downloads"],
    )


def _review(card: ProjectCard, project: ResumeProject, jd: str | None = None):
    async def fake_analyze(github):
        return GithubProfile(username="octocat", html_url="https://github.com/octocat"), [card]

    original = review.analyze_github
    review.analyze_github = fake_analyze
    try:
        return asyncio.run(review.review_resume_project("octocat", project, jd))
    finally:
        review.analyze_github = original


def _assert_spans(verdict, project, card):
    bullet_text = "\n".join(project.bullets)
    assert verdict.claim_span.text in bullet_text
    for span in verdict.evidence_spans:
        if span.source == "readme":
            assert span.text in card.readme
        elif span.source in card.dependency_files:
            assert span.text in card.dependency_files[span.source]
        else:
            assert span.source == "claim"


def test_review_returns_per_bullet_verdicts_and_structured_hints():
    project = ResumeProject(
        title="Demo",
        repo="demo",
        bullets=[
            "Reduced tail latency by 25%.",
            "Reduced tail latency by 40%.",
            "Used Kubernetes.",
            "Led the team.",
        ],
    )
    result = _review(
        _card(),
        project,
        jd="latency downloads FastAPI pgvector Kubernetes production",
    )

    assert result.matched is True
    assert result.repo == "demo"
    assert result.jd_used is True
    assert [b.verdict for b in result.bullets] == [
        "supported",
        "contradicted",
        "not_evidenced",
        "not_evidenced",
    ]
    for verdict in result.bullets:
        _assert_spans(verdict, project, _card())

    assert result.contradicted_claims == ["Reduced tail latency by 40%."]
    assert "Used Kubernetes." in result.unsupported_claims
    assert "Led the team." in result.unsupported_claims

    kinds = {fact.kind for fact in result.unused_strong_facts}
    assert {"metric", "tool"} <= kinds
    unused_metrics = [fact for fact in result.unused_strong_facts if fact.kind == "metric"]
    assert any("10,000 downloads" in fact.text for fact in unused_metrics)
    unused_tools = {fact.text for fact in result.unused_strong_facts if fact.kind == "tool"}
    assert {"fastapi", "pgvector"} <= unused_tools
    assert all(fact.span for fact in result.unused_strong_facts)
    for fact in result.unused_strong_facts:
        if fact.kind == "metric":
            assert README[fact.start : fact.end] == fact.span

    actions = {hint.action for hint in result.rewrite_hints}
    assert {"fix_number", "add_metric", "soften_or_remove"} <= actions
    # The only unverified tool is Kubernetes; neither unused tool (fastapi,
    # pgvector) is relevant to it, so no add_tool hint is emitted.
    assert "add_tool" not in actions
    assert all(
        action in {"add_metric", "soften_or_remove", "fix_number", "add_tool"}
        for action in actions
    )
    # One hint per action per bullet: scope wording does not add a second
    # soften_or_remove for the same bullet.
    for index in range(len(result.bullets)):
        per_bullet = [
            hint.action for hint in result.rewrite_hints if hint.bullet_index == index
        ]
        assert len(per_bullet) == len(set(per_bullet))
    # Hints are directives + spans, never rewritten resume wording.
    for hint in result.rewrite_hints:
        assert "Reduced tail latency by 40%." not in hint.detail
        for span in hint.evidence_spans:
            if span.source == "readme":
                assert span.text in README


def test_add_tool_is_only_suggested_for_a_relevant_tool():
    card = ProjectCard(
        name="demo",
        url="https://github.com/octocat/demo",
        readme="A service built on Uvicorn.",
        dependencies=["uvicorn"],
    )
    result = _review(
        card,
        ResumeProject(title="Demo", repo="demo", bullets=["Used FastAPI."]),
    )
    hint = next(
        hint for hint in result.rewrite_hints if hint.action == "add_tool"
    )
    assert hint.bullet_index == 0
    assert "uvicorn" in hint.detail.lower()
    assert hint.evidence_spans[0].text in card.readme


def test_add_tool_is_not_suggested_for_an_unrelated_tool():
    card = ProjectCard(
        name="demo",
        url="https://github.com/octocat/demo",
        readme="A service built on Uvicorn.",
        dependencies=["uvicorn"],
    )
    result = _review(
        card,
        ResumeProject(title="Demo", repo="demo", bullets=["Used Kubernetes."]),
    )
    assert all(hint.action != "add_tool" for hint in result.rewrite_hints)
    assert any(hint.action == "soften_or_remove" for hint in result.rewrite_hints)


def test_scope_word_warning_does_not_turn_a_claim_into_an_accusation():
    project = ResumeProject(
        title="Demo",
        repo="demo",
        bullets=["Led the migration to 10,000 users."],
    )
    result = _review(_card(), project)
    bullet = result.bullets[0]
    assert bullet.verdict != "contradicted"
    assert any("led" in term.lower() for term in bullet.unverified_scope)
    assert any(hint.action == "soften_or_remove" for hint in result.rewrite_hints)


def test_ambiguous_repo_match_returns_candidates_instead_of_guessing():
    cards = [
        ProjectCard(name="llm-router", url="https://github.com/octocat/llm-router"),
        ProjectCard(name="llmrouter", url="https://github.com/octocat/llmrouter"),
    ]

    async def fake_analyze(github):
        return GithubProfile(username="octocat", html_url="https://github.com/octocat"), cards

    original = review.analyze_github
    review.analyze_github = fake_analyze
    try:
        result = asyncio.run(
            review.review_resume_project(
                "octocat", ResumeProject(title="LLM Router", bullets=["Built it."])
            )
        )
    finally:
        review.analyze_github = original

    assert result.matched is False
    assert sorted(result.candidates) == ["llm-router", "llmrouter"]
    assert result.reason == "ambiguous_title"


def test_failed_repo_hint_is_missing_not_guessed():
    result = _review(
        _card(),
        ResumeProject(title="Demo", repo="not-in-profile", bullets=["Built it."]),
    )
    assert result.matched is False
    assert result.reason == "repo_hint_not_found"
    assert result.bullets == []


def test_review_without_bullets_still_suggests_unused_metrics():
    result = _review(
        _card(),
        ResumeProject(title="Demo", repo="demo", bullets=[]),
        jd="downloads latency",
    )
    assert result.matched is True
    assert result.bullets == []
    assert result.unused_strong_facts
    assert any(hint.action == "add_metric" for hint in result.rewrite_hints)


def test_unused_facts_are_readme_backed_only():
    card = ProjectCard(
        name="demo",
        url="https://github.com/octocat/demo",
        readme="A FastAPI service.",
        dependencies=["fastapi", "redis"],
        dependency_files={"requirements.txt": "fastapi==0.115.0\nredis==5.0.0\n"},
    )
    result = _review(card, ResumeProject(title="Demo", repo="demo", bullets=[]))
    assert [fact.text for fact in result.unused_strong_facts] == ["fastapi"]
    assert all(fact.source == "readme" for fact in result.unused_strong_facts)
    assert all(fact.text != "redis" for fact in result.unused_strong_facts)


def _profile(name: str, returned: int) -> Profile:
    return Profile(
        username=name,
        name="Octo Cat",
        bio="",
        avatar_url="",
        public_repos=returned,
        followers=0,
        html_url=f"https://github.com/{name}",
        repos_returned=returned,
    )


def _repo(name: str) -> Repo:
    return Repo(
        name=name,
        full_name=f"octocat/{name}",
        url=f"https://github.com/octocat/{name}",
        readme=(
            "# RAG service\n\nA retrieval service that answers questions with citations.\n\n"
            "- Hybrid BM25 + pgvector retrieval\n- Reduced tail latency by 25%\n"
        ),
        language="Python",
        dependency_files={"requirements.txt": "fastapi==0.115.0\npgvector==0.2.7\n"},
    )


def _rank(monkeypatch, resume_projects, resume_complete):
    repos = [_repo("rag-service"), _repo("other-service")]

    async def fake_fetch(username):
        return _profile("octocat-actions", len(repos)), repos, []

    async def fake_attach(username, batch):
        return None

    monkeypatch.setattr(service, "fetch_profile_bundle", fake_fetch)
    monkeypatch.setattr(service, "attach_evidence", fake_attach)
    service.clear_response_cache()
    return asyncio.run(
        service.rank_for_jd(
            "octocat-actions",
            "AI engineer building RAG pipelines with Python, embeddings and vector search.",
            resume_projects=resume_projects,
            resume_complete=resume_complete,
        )
    )


def test_rank_marks_matched_projects_keep_and_other_projects_add_or_check(monkeypatch):
    response = _rank(
        monkeypatch,
        [ResumeProject(title="RAG service", repo="rag-service", bullets=["Built it."])],
        resume_complete=False,
    )
    by_name = {project.name: project for project in response.projects}
    assert by_name["rag-service"].resume_status == "matched"
    assert by_name["rag-service"].suggested_action in {"keep", "rewrite"}
    assert by_name["other-service"].resume_status == "unmatched"
    assert by_name["other-service"].suggested_action == "add_or_check"
    assert response.resume_summary is not None
    assert response.resume_summary.matched_titles == ["RAG service"]


def test_missing_resume_status_requires_a_complete_list_or_failed_hint(monkeypatch):
    incomplete = _rank(monkeypatch, [], resume_complete=False)
    assert incomplete.projects
    assert all(
        project.resume_status is None for project in incomplete.projects
    )

    complete = _rank(
        monkeypatch,
        [ResumeProject(title="Missing project", repo="not-in-profile", bullets=["Built it."])],
        resume_complete=True,
    )
    assert complete.projects
    assert all(project.resume_status == "missing" for project in complete.projects)
    assert all(project.suggested_action == "add" for project in complete.projects)
    assert complete.resume_summary is not None
    assert complete.resume_summary.missing_resume_projects == ["Missing project"]
    assert sorted(complete.resume_summary.missing_from_resume) == sorted(
        project.name for project in complete.projects
    )
    assert all(
        project.suggested_action == "leave_off" for project in complete.leave_off
    )
