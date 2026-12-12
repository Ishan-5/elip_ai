"""Synthetic repos from unlike ecosystems prove the pipeline is not ML-only.

Every fixture here is invented. The point is that a React app, a Java service, a
Go CLI and a data-analysis repo all produce a useful, README/Manifest-backed
stack without any model call or repo-specific special case.
"""
from __future__ import annotations

import pytest

from app.claims import verify_claim
from app.extract import heuristic_card
from app.github import Repo
from app.skills import dependency_skills


def _repo(name: str, readme: str, language: str, dependency_files: dict[str, str]) -> Repo:
    return Repo(
        name=name,
        full_name=f"octocat/{name}",
        url=f"https://github.com/octocat/{name}",
        description=readme.splitlines()[0].lstrip("# ").strip(),
        language=language,
        updated_at="2026-01-01T00:00:00Z",
        readme=readme,
        dependency_files=dependency_files,
    )


REACT = _repo(
    "kanban-app",
    "# Kanban app\n\nA kanban board built with React, TypeScript and Tailwind CSS.\n",
    "TypeScript",
    {
        "package.json": (
            '{"dependencies": {"react": "^18", "typescript": "^5",'
            ' "tailwindcss": "^3", "next": "^14"}}'
        )
    },
)

JAVA = _repo(
    "orders-service",
    "# Orders service\n\nA Spring Boot REST API backed by PostgreSQL.\n",
    "Java",
    {
        "pom.xml": (
            "<project><dependencies>"
            "<dependency><groupId>org.springframework.boot</groupId>"
            "<artifactId>spring-boot-starter-web</artifactId></dependency>"
            "<dependency><groupId>org.postgresql</groupId>"
            "<artifactId>postgresql</artifactId></dependency>"
            "</dependencies></project>"
        )
    },
)

GO = _repo(
    "notes-cli",
    "# Notes CLI\n\nA command-line tool written in Go that syncs notes and "
    "exposes a small REST API.\n",
    "Go",
    {
        "go.mod": (
            "module notes\n\ngo 1.22\n\nrequire (\n"
            "  github.com/spf13/cobra v1.8.0\n"
            "  github.com/gin-gonic/gin v1.9.1\n"
            "  github.com/jackc/pgx/v5 v5.5.0\n"
            "  gorm.io/gorm v1.25.0\n"
            ")\n"
        )
    },
)

DATA = _repo(
    "transit-analysis",
    "# Transit analysis\n\nExploratory data analysis of transit ridership with "
    "pandas and SQL.\n",
    "Python",
    {
        "requirements.txt": (
            "pandas==2.2.0\nnumpy==1.26.0\nmatplotlib==3.8.0\nsqlalchemy==2.0.0\n"
        )
    },
)


@pytest.mark.parametrize(
    ("repo", "expected"),
    [
        (REACT, {"react", "typescript", "tailwind css", "javascript", "next.js"}),
        (JAVA, {"java", "spring boot", "rest api", "postgresql", "sql"}),
        (GO, {"go", "rest api", "sql", "postgresql"}),
        (DATA, {"python", "pandas", "numpy", "sql"}),
    ],
)
def test_unlike_ecosystems_produce_a_grounded_stack(repo, expected):
    card = heuristic_card(repo)
    assert expected <= set(card.stack), (repo.name, card.stack)
    assert card.evidence
    assert all(fact.span in card.readme for fact in card.evidence_facts)


def test_non_ml_repos_are_not_credited_with_ml_skills():
    for repo in (REACT, JAVA, GO, DATA):
        stack = set(heuristic_card(repo).stack)
        assert not {"pytorch", "tensorflow", "embeddings", "llm", "computer vision"} & stack


def test_manifest_parsers_read_java_go_and_rust_coordinates():
    _, java_skills, _ = dependency_skills(
        {"pom.xml": "<artifactId>spring-boot-starter-web</artifactId>"}
    )
    _, go_skills, _ = dependency_skills(
        {"go.mod": "module x\n\nrequire github.com/gin-gonic/gin v1.9.1\n"}
    )
    _, rust_skills, _ = dependency_skills(
        {"Cargo.toml": "[dependencies]\naxum = \"0.7\"\nserde_json = \"1\"\n"}
    )
    gradle_libraries, gradle_skills, _ = dependency_skills(
        {
            "build.gradle": (
                "dependencies {\n"
                "  implementation 'org.springframework.boot:spring-boot-starter-web:3.2.0'\n"
                "}\n"
            )
        }
    )
    assert {"java", "spring boot", "rest api"} <= set(java_skills)
    assert {"go", "rest api"} <= set(go_skills)
    assert {"rust", "rest api"} <= set(rust_skills)
    assert "spring-boot-starter-web" in gradle_libraries
    assert {"java", "spring boot"} <= set(gradle_skills)


def test_claim_can_be_supported_by_a_maven_or_go_manifest():
    java_card = heuristic_card(
        _repo(
            "service",
            "# Service\n\nA small service.\n",
            "Java",
            {"pom.xml": "<artifactId>spring-boot-starter-web</artifactId>"},
        )
    )
    go_card = heuristic_card(
        _repo(
            "cli",
            "# CLI\n\nA small tool.\n",
            "Go",
            {"go.mod": "module x\n\nrequire github.com/gin-gonic/gin v1.9.1\n"},
        )
    )
    for card, claim, source in (
        (java_card, "Built with Spring Boot.", "pom.xml"),
        (go_card, "Used Gin.", "go.mod"),
    ):
        verdict = verify_claim(claim, card)
        assert verdict.verdict == "supported", (card.name, verdict.reason)
        assert any(span.source == source for span in verdict.evidence_spans)
        for span in verdict.evidence_spans:
            if span.source in card.dependency_files:
                assert span.text in card.dependency_files[span.source]
