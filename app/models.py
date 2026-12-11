"""Pydantic wire models shared by the REST API, the MCP server and the web UI."""
from __future__ import annotations

from pydantic import BaseModel, Field


class GithubProfile(BaseModel):
    username: str
    name: str | None = None
    bio: str | None = None
    avatar_url: str | None = None
    public_repos: int = 0
    followers: int = 0
    html_url: str


class Requirements(BaseModel):
    role: str = ""
    seniority: str = "unknown"
    must_have: list[str] = Field(default_factory=list)
    nice_to_have: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class ProjectCard(BaseModel):
    name: str
    url: str
    description: str = ""
    summary: str = ""
    stack: list[str] = Field(default_factory=list)
    highlights: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    stars: int = 0
    forks: int = 0
    readme_chars: int = 0
    updated_at: str = ""
    has_demo: bool = False
    needs_readme: bool = False
    weak_evidence: bool = False
    # Raw README is used only for grounding/attribution checks. It is untrusted
    # input and must never be serialised to clients or sent back to the model.
    readme: str = Field(default="", exclude=True)


class ScoreBreakdown(BaseModel):
    skills: float
    relevance: float
    quality: float
    total: float


class RankedProject(BaseModel):
    rank: int
    name: str
    url: str
    summary: str = ""
    score: float
    breakdown: ScoreBreakdown
    matched: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    reason: str = ""
    bullets: list[str] = Field(default_factory=list)
    bullets_are_drafts: bool = True
    needs_readme: bool = False
    weak_evidence: bool = False


class SkippedRepo(BaseModel):
    name: str
    url: str = ""
    reason: str


class LeaveOffProject(BaseModel):
    name: str
    url: str
    score: float = 0
    reason: str
    needs_readme: bool = False


class RankMeta(BaseModel):
    llm_used: bool = False
    embeddings_used: bool = False
    repos_found: int = 0
    repos_analyzed: int = 0
    projects_displayed: int = 0
    projects_left_off: int = 0
    repos_skipped: int = 0
    elapsed_ms: int = 0
    cache_hit: bool = False
    notes: list[str] = Field(default_factory=list)


class RankResponse(BaseModel):
    profile: GithubProfile
    requirements: Requirements
    projects: list[RankedProject]
    gaps: list[str] = Field(default_factory=list)
    skipped: list[SkippedRepo] = Field(default_factory=list)
    leave_off: list[LeaveOffProject] = Field(default_factory=list)
    meta: RankMeta
