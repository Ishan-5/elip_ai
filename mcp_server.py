"""RepoRank MCP server.

Elip already runs a remote MCP server for Claude/ChatGPT/Cursor. This is the same
idea in miniature: expose project ranking as tools an agent can call when a
candidate drops a GitHub link.

Run (stdio, for Claude Desktop / Cursor / Claude Code):

    python mcp_server.py

Run (Streamable HTTP):

    python mcp_server.py --http        # serves on http://127.0.0.1:8000/mcp
"""
from __future__ import annotations

import json
import sys

from mcp.server.fastmcp import FastMCP

from app.github import GithubError
from app.service import analyze_github, rank_for_jd

mcp = FastMCP("reporank", instructions=(
    "Tools for turning a public GitHub profile into explainable project rankings for a "
    "job description. Use rank_projects_for_jd when a candidate pastes a GitHub link and a "
    "job description. Rankings are deterministic; bullets are drafts to verify."
))


@mcp.tool()
async def rank_projects_for_jd(github: str, jd: str, top_n: int = 5) -> str:
    """Rank a candidate's GitHub projects against a job description.

    Returns JSON with: parsed requirements, ranked projects (score 0-100, matched and
    missing must-have skills, evidence, a plain-language reason, and draft bullets), a
    `leave_off` list with reasons, a `skipped` list with reasons, and global resume gaps.
    Bullets are drafts grounded in README/dependency evidence; some projects may have
    none when evidence is thin. Read-only: it never writes to GitHub.
    """
    try:
        result = await rank_for_jd(github, jd)
    except GithubError as exc:
        return json.dumps({"error": str(exc)})
    data = result.model_dump()
    data["projects"] = data["projects"][: max(1, min(top_n, 20))]
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
async def get_github_projects(github: str, limit: int = 20) -> str:
    """Extract structured project cards (summary, stack, highlights, links) from a
    public GitHub profile. Useful before ranking, or to summarise a candidate."""
    try:
        profile, cards = await analyze_github(github)
    except GithubError as exc:
        return json.dumps({"error": str(exc)})
    return json.dumps(
        {
            "profile": profile.model_dump(),
            "projects": [c.model_dump() for c in cards[: max(1, min(limit, 40))]],
        },
        ensure_ascii=False,
        indent=2,
    )


if __name__ == "__main__":
    transport = "streamable-http" if "--http" in sys.argv else "stdio"
    mcp.run(transport=transport)
