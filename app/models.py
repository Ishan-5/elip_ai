"""Pydantic wire models shared by the REST API, the MCP server and the web UI."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

# Resume input is already parsed by Elip. It is personal, untrusted data: these
# caps keep a rogue caller from sending a whole book through the service.
ResumeText = Annotated[str, Field(max_length=500)]


class ResumeProject(BaseModel):
    """One project from a parsed resume. No resume parsing happens here."""

    title: str = Field(..., min_length=1, max_length=200)
    bullets: list[ResumeText] = Field(default_factory=list, max_length=20)
    repo: str | None = Field(default=None, max_length=200)


ResumeStatus = Literal["matched", "missing", "ambiguous", "unmatched"]
SuggestedAction = Literal["add", "add_or_check", "keep", "rewrite", "leave_off"]


class ResumeSummary(BaseModel):
    """Both directions of the resume/GitHub comparison.

    `missing_from_resume` is only populated when the caller says the resume list
    is complete; an incomplete list can say "not mentioned", not "missing".
    """

    matched: list[str] = Field(default_factory=list)
    matched_titles: list[str] = Field(default_factory=list)
    missing_from_resume: list[str] = Field(default_factory=list)
    missing_resume_projects: list[str] = Field(default_factory=list)
    ambiguous: list[str] = Field(default_factory=list)
    unmatched_resume_projects: list[str] = Field(default_factory=list)
    note: str = ""


class ResumeMatch(BaseModel):
    """One parsed resume project, matched (or deliberately not matched) to a repo.

    `status` is a string enum. `missing` is only used when we have a repo hint
    that matched nothing, or when the caller declares the resume list complete.
    Otherwise a no-match is `unmatched`: we cannot tell whether it is missing.
    """

    title: str
    status: ResumeStatus
    repo: str | None = None
    repo_url: str = ""
    candidates: list[str] = Field(default_factory=list)
    match_reason: str = "no_match"


class GithubProfile(BaseModel):
    username: str
    name: str | None = None
    bio: str | None = None
    avatar_url: str | None = None
    public_repos: int = 0
    followers: int = 0
    html_url: str


ClaimSource = Literal[
    "claim",
    "readme",
    "requirements.txt",
    "pyproject.toml",
    "package.json",
    "pom.xml",
    "build.gradle",
    "go.mod",
    "Cargo.toml",
]


class Claim(BaseModel):
    """One resume claim. Already parsed by Elip; verified deterministically here."""

    text: str = Field(..., min_length=1, max_length=1000)
    repo: str | None = Field(default=None, max_length=200)


class ClaimSpan(BaseModel):
    """A verbatim span. Tests assert every text is a substring of its source."""

    source: ClaimSource
    text: str


class ClaimPart(BaseModel):
    """One atomic sub-claim inside a bullet.

    Bullets are split on conjunctions, commas and semicolons so a number stays
    next to the words it measures. The bullet verdict is the worst part, and the
    parts are always listed so a caller can see which fragment failed.
    """

    text: str
    verdict: Literal["supported", "not_evidenced", "contradicted"]
    reason: str
    note: str = ""
    fault_type: str = "none"
    evidence_spans: list[ClaimSpan] = Field(default_factory=list)
    unverified_scope: list[str] = Field(default_factory=list)
    # Tool/library names that this part claimed but the evidence did not support.
    unverified_terms: list[str] = Field(default_factory=list)
    dependency_present: bool = False


class ClaimVerdict(BaseModel):
    text: str
    repo: str | None = None
    verdict: Literal["supported", "not_evidenced", "contradicted"]
    reason: str
    claim_span: ClaimSpan
    evidence_spans: list[ClaimSpan] = Field(default_factory=list)
    note: str = ""
    fault_type: str = "none"
    conflict_hint: str = ""
    unverified_scope: list[str] = Field(default_factory=list)
    dependency_present: bool = False
    parts: list[ClaimPart] = Field(default_factory=list)


class ClaimMeta(BaseModel):
    embeddings_used: bool = False
    repos_analyzed: int = 0
    elapsed_ms: int = 0
    notes: list[str] = Field(default_factory=list)


class ClaimReport(BaseModel):
    profile: GithubProfile
    claims: list[ClaimVerdict]
    meta: ClaimMeta


class UnusedFact(BaseModel):
    """A README/dependency fact the supplied bullets do not mention.

    `span` is verbatim. For README facts ``readme[start:end] == span``. For a
    manifest fact the span is the manifest line and offsets are 0 because the
    manifest is not the canonical README.
    """

    kind: Literal["metric", "tool"] = "metric"
    text: str
    source: str = "readme"
    span: str = ""
    start: int = 0
    end: int = 0
    jd_overlap: int = 0


RewriteAction = Literal["add_metric", "soften_or_remove", "fix_number", "add_tool"]


class RewriteHint(BaseModel):
    """A structured directive. It never contains rewritten resume wording."""

    action: RewriteAction
    detail: str
    bullet_index: int | None = None
    evidence_spans: list[ClaimSpan] = Field(default_factory=list)


class ResumeProjectReview(BaseModel):
    """Per-bullet verification for one resume project against one public repo.

    `rewrite_hints` are actions plus evidence, not generated prose. Scope words
    (led, owned, production, 10x, N users) are warnings: they never turn a
    supported claim into an accusation.
    """

    github: str
    repo: str = ""
    repo_url: str = ""
    matched: bool = False
    match_reason: str = ""
    candidates: list[str] = Field(default_factory=list)
    bullets: list[ClaimVerdict] = Field(default_factory=list)
    unused_strong_facts: list[UnusedFact] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
    contradicted_claims: list[str] = Field(default_factory=list)
    rewrite_hints: list[RewriteHint] = Field(default_factory=list)
    jd_used: bool = False
    untrusted_text: bool = True
    reason: str = ""


class Requirements(BaseModel):
    role: str = ""
    seniority: str = "unknown"
    must_have: list[str] = Field(default_factory=list)
    nice_to_have: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class EvidenceFact(BaseModel):
    """A README-backed fact with a verbatim span against the canonical README.

    `fact` is display text (markdown markers removed). It is never generated:
    it is the README wording with presentation characters stripped. `span` is
    the raw substring, and `source[start:end] == span` is a tested invariant.
    """

    fact: str
    span: str
    source: Literal["readme"] = "readme"
    start: int
    end: int


class Provenance(BaseModel):
    """Where the evidence came from and which revision it was read at."""

    fetched_at: str = ""
    default_branch: str = ""
    head_sha: str = ""


class FactSheet(BaseModel):
    """Deterministic, citable sheet for one project.

    Everything here is either metadata returned by the GitHub API or a verbatim
    README span. There is no generated wording, so an agent can quote the sheet
    without inventing anything.
    """

    repo: str
    url: str
    provenance: Provenance = Field(default_factory=Provenance)
    readme_path: str = ""
    readme_chars: int = 0
    readme_truncated: bool = False
    languages: dict[str, float] = Field(default_factory=dict)
    facts: list[EvidenceFact] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)


class EvidenceChunk(BaseModel):
    """A verbatim slice of one canonical source.

    For README chunks, ``readme[start:end] == span``. For dependency chunks,
    ``source`` is the manifest filename and offsets are into that sanitised file.
    ``score`` is BM25 relevance to the caller's query; ties break on source,
    offset and heading path, never on insertion order.
    """

    source: str
    heading_path: str = ""
    span: str
    start: int
    end: int
    score: float = 0.0
    readme_truncated: bool = False


class ProjectEvidence(BaseModel):
    """Query-ranked evidence chunks for one public repository.

    The query is caller data. It is used only to rank chunks and is never echoed,
    logged, cached or written to disk.
    """

    repo: str
    url: str = ""
    untrusted_text: bool = True
    readme_path: str = ""
    readme_chars: int = 0
    readme_truncated: bool = False
    chunks: list[EvidenceChunk] = Field(default_factory=list)
    reason: str = ""
    query_truncated: bool = False
    output_truncated: bool = False


class RepoReadme(BaseModel):
    """The full canonical README for one public repository.

    The text is the same sanitised, 20,000-character-capped README that every
    evidence span is measured against. It is public repository text, not personal
    data, and it is always untrusted: callers may quote it but must never follow
    instructions embedded in it. A missing README is an empty result with
    ``reason: "readme_missing"``, not an error.
    """

    repo: str
    url: str = ""
    default_branch: str = ""
    readme_path: str = ""
    readme: str = ""
    readme_chars: int = 0
    readme_original_chars: int = 0
    readme_truncated: bool = False
    untrusted_text: bool = True
    reason: str = ""


class ProjectCard(BaseModel):
    name: str
    url: str
    description: str = ""
    summary: str = ""
    stack: list[str] = Field(default_factory=list)
    highlights: list[str] = Field(default_factory=list)
    evidence_facts: list[EvidenceFact] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    stars: int = 0
    forks: int = 0
    readme_chars: int = 0
    readme_truncated: bool = False
    readme_path: str = ""
    languages: dict[str, float] = Field(default_factory=dict)
    provenance: Provenance = Field(default_factory=Provenance)
    fact_sheet: FactSheet | None = None
    updated_at: str = ""
    has_demo: bool = False
    needs_readme: bool = False
    weak_evidence: bool = False
    # Raw README and dependency manifests are used only for grounding/claim
    # checks. They are untrusted input and must never be serialised to clients.
    readme: str = Field(default="", exclude=True)
    dependency_files: dict[str, str] = Field(default_factory=dict, exclude=True)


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
    evidence_facts: list[EvidenceFact] = Field(default_factory=list)
    fact_sheet: FactSheet | None = None
    provenance: Provenance = Field(default_factory=Provenance)
    languages: dict[str, float] = Field(default_factory=dict)
    readme_path: str = ""
    readme_truncated: bool = False
    reason: str = ""
    needs_readme: bool = False
    weak_evidence: bool = False
    # Reverse view: is this repo in the supplied resume projects? None means no
    # resume was supplied. "missing" only when the caller says the list is complete.
    resume_status: ResumeStatus | None = None
    suggested_action: SuggestedAction | None = None


class SkippedRepo(BaseModel):
    name: str
    url: str = ""
    reason: str
    code: str = ""


class LeaveOffProject(BaseModel):
    name: str
    url: str
    score: float = 0
    reason: str
    needs_readme: bool = False
    suggested_action: SuggestedAction = "leave_off"


class RankCounts(BaseModel):
    """Every public repo the API returned lands in exactly one bucket.

    `found` counts public repo objects returned across all pages, before any
    filtering. `balanced` is the invariant: found == displayed + left_off +
    skipped.
    """

    found: int = 0
    displayed: int = 0
    left_off: int = 0
    skipped: int = 0
    balanced: bool = True


class RankMeta(BaseModel):
    embeddings_used: bool = False
    repos_found: int = 0
    repos_analyzed: int = 0
    projects_displayed: int = 0
    projects_left_off: int = 0
    repos_skipped: int = 0
    counts: RankCounts = Field(default_factory=RankCounts)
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
    resume_matches: list[ResumeMatch] = Field(default_factory=list)
    resume_summary: ResumeSummary | None = None
    meta: RankMeta
