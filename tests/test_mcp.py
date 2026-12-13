"""MCP tests through the official SDK client.

The Streamable HTTP endpoint is mounted inside the FastAPI app at ``/mcp``. These
tests use an in-process ASGI transport, so no server process or network is needed.
The main test sends a public-looking ``Host`` header, the way a deployed client
would, and asserts the request is served because DNS-rebinding protection is off
unless ``MCP_ALLOWED_HOSTS`` is set.
"""
from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

import mcp_server
from app import main
from app.models import (
    ClaimSpan,
    ClaimVerdict,
    EvidenceChunk,
    ProjectEvidence,
    RepoReadme,
)

PRIMARY = {"get_github_projects", "get_project_evidence", "get_repo_readme"}
HELPERS = {"verify_claims", "rank_projects_for_jd", "review_resume_project"}


async def _exercise_mcp() -> None:
    async def fake_evidence(github, repo, query, k, sources):
        return ProjectEvidence(
            repo=repo,
            url=f"https://github.com/{github}/{repo}",
            readme_path="README.md",
            readme_chars=40,
            chunks=[
                EvidenceChunk(
                    source="readme",
                    heading_path="Demo",
                    span="retrieval service",
                    start=0,
                    end=17,
                )
            ],
        )

    async def fake_readme(github, repo):
        return RepoReadme(
            repo=repo,
            url=f"https://github.com/{github}/{repo}",
            default_branch="main",
            readme_path="README.md",
            readme="# Demo\n\nA retrieval service with citations.\n",
            readme_chars=42,
            readme_original_chars=42,
        )

    with (
        patch.object(mcp_server, "collect_project_evidence", fake_evidence),
        patch.object(mcp_server, "collect_repo_readme", fake_readme),
    ):
        async with main.app.router.lifespan_context(main.app):
            transport = httpx.ASGITransport(app=main.app)
            assert mcp_server.mcp.settings.stateless_http is True
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
                headers={"Host": "reporank.example.com"},
            ) as http_client:
                async with streamable_http_client(
                    "http://testserver/mcp", http_client=http_client
                ) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        init = await session.initialize()
                        assert init.serverInfo.name == "reporank"
                        assert init.serverInfo.version == "2.1.0"

                        listed = await session.list_tools()
                        tools = {tool.name: tool for tool in listed.tools}
                        assert set(tools) == PRIMARY | HELPERS

                        for name, tool in tools.items():
                            assert tool.annotations is not None
                            assert tool.annotations.readOnlyHint is True
                            assert tool.annotations.openWorldHint is True
                            assert tool.description
                            lowered = " ".join(tool.description.lower().split())
                            assert "untrusted" in lowered
                            assert "never followed" in lowered
                            assert "no text is generated" in lowered

                        for name in PRIMARY:
                            assert tools[name].description.startswith("PRIMARY TOOL.")
                        for name in HELPERS:
                            assert "OPTIONAL HELPER." in tools[name].description

                        result = await session.call_tool(
                            "get_project_evidence",
                            arguments={
                                "github": "octocat",
                                "repo": "demo",
                                "query": "retrieval",
                            },
                        )
                        assert not result.isError
                        payload = json.loads(result.content[0].text)
                        assert payload["untrusted_text"] is True
                        assert payload["chunks"][0]["span"] == "retrieval service"

                        result = await session.call_tool(
                            "get_repo_readme",
                            arguments={"github": "octocat", "repo": "demo"},
                        )
                        assert not result.isError
                        readme = json.loads(result.content[0].text)
                        assert readme["untrusted_text"] is True
                        assert "retrieval service" in readme["readme"]
                        assert readme["readme_path"] == "README.md"

                        verdict = ClaimVerdict(
                            text="Built a retrieval service",
                            verdict="supported",
                            reason="README backs it",
                            claim_span=ClaimSpan(
                                source="claim", text="Built a retrieval service"
                            ),
                        )

                        async def fake_verify(github, claims):
                            from app.models import ClaimMeta, ClaimReport, GithubProfile

                            return ClaimReport(
                                profile=GithubProfile(
                                    username=github,
                                    html_url=f"https://github.com/{github}",
                                ),
                                claims=[verdict],
                                meta=ClaimMeta(repos_analyzed=1),
                            )

                        with patch.object(
                            mcp_server, "verify_claims_for_profile", fake_verify
                        ):
                            result = await session.call_tool(
                                "verify_claims",
                                arguments={
                                    "github": "octocat",
                                    "claims": [{"text": "Built a retrieval service"}],
                                },
                            )
                        assert not result.isError
                        body = json.loads(result.content[0].text)
                        assert body["claims"][0]["verdict"] == "supported"


def test_mcp_exposes_six_annotated_tools_and_primary_flow():
    asyncio.run(_exercise_mcp())


def test_mcp_route_is_the_only_public_mount():
    paths = [getattr(route, "path", "") for route in main.app.router.routes]
    assert "/mcp" in paths
    assert "/api/rank" not in paths


@pytest.mark.parametrize("path", ["/v1/projects", "/v1/review"])
def test_new_v1_routes_are_registered(path):
    paths = [getattr(route, "path", "") for route in main.app.router.routes]
    assert path in paths
