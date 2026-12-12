const $ = (sel, root = document) => root.querySelector(sel);

const form = $("#rank-form");
const githubInput = $("#github");
const jdInput = $("#jd");
const resumeInput = $("#resume");
const runBtn = $("#run");
const statusEl = $("#status");
const resultsEl = $("#results");
const exampleBtn = $("#example");
const claimsInput = $("#claims");
const verifyBtn = $("#verify-claims");
const claimsStatus = $("#claims-status");
const claimsResults = $("#claims-results");

let lastData = null;

const EXAMPLE_GITHUB = "karpathy";
const EXAMPLE_JD = `AI Engineer (LLM systems) - Intern / New Grad

You will
- Build and evaluate LLM-powered agents that use tools and remember context
- Work on retrieval and semantic search over large corpora
- Train, fine-tune and serve models efficiently
- Measure quality with evals and regression tests

Requirements
- Strong Python and PyTorch
- Hands-on LLM work: prompting, tool use and structured outputs
- Experience with LLM evals and benchmarking
- Understanding of transformers and model training

Nice to have
- RAG pipelines and vector databases
- Docker and cloud deploys
- A side project live and used by real people`;

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));

function setStatus(text, kind = "") {
  statusEl.textContent = text;
  statusEl.className = "status " + kind;
}

function skeleton() {
  return `
    <div class="panel skeleton">
      <div class="line"></div><div class="line"></div><div class="line"></div>
    </div>
    <div class="panel skeleton">
      <div class="line"></div><div class="line"></div><div class="line"></div>
    </div>`;
}

function comp(label, value, cls) {
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100);
  return `<span class="comp ${cls}">
      <span>${label}</span>
      <span class="track"><i style="width:${pct}%"></i></span>
      <span>${pct}</span>
    </span>`;
}

function chipLine(key, chips, kind) {
  if (!chips || !chips.length) return "";
  return `<div class="chips">
      <span class="k">${esc(key)}</span>
      ${chips.map((c) => `<span class="chip ${kind}">${esc(c)}</span>`).join("")}
    </div>`;
}

function projectCard(p) {
  const reqCount = lastData.requirements.must_have.length || 1;
  const matched = p.matched || [];
  const missing = p.missing || [];
  const score = p.score ?? 0;
  const evidence = p.evidence || [];
  return `
    <article class="panel project">
      <div class="project-top">
        <div class="rank">${p.rank}</div>
        <div>
          <h3 class="p-title">
            <a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.name)}</a>
            ${p.needs_readme ? '<span class="warn">needs README</span>' : ""}
          </h3>
          <p class="p-summary">${esc(p.summary || "")}</p>
          ${p.reason ? `<p class="p-reason"><b>Why:</b> ${esc(p.reason)}</p>` : ""}
        </div>
        <div class="score-wrap">
          <div class="score">${Math.round(score)}<small>/100</small></div>
          <div class="score-bar"><i style="width:${Math.max(3, Math.min(100, score))}%"></i></div>
        </div>
      </div>
      <div class="components">
        ${comp("skills", p.breakdown.skills, "skills")}
        ${comp("relevance", p.breakdown.relevance, "relevance")}
        ${comp("quality", p.breakdown.quality, "quality")}
      </div>
      <div class="project-mid">
        ${chipLine(`must-haves ${matched.length}/${reqCount}`, matched, "hit")}
        ${chipLine("missing", missing, "miss")}
      </div>
      ${evidence.length ? `
        <details class="evidence">
          <summary>Evidence (${evidence.length})</summary>
          <ul>${evidence.map((e) => `<li>${esc(e)}</li>`).join("")}</ul>
        </details>` : ""}
      ${p.evidence_facts && p.evidence_facts.length ? `
        <p class="fact-note">Verbatim README facts - every line is a source span, not generated.</p>
        <ul class="facts">
          ${p.evidence_facts.map((f) => `<li title="README[${f.start}:${f.end}]">${esc(f.fact)}</li>`).join("")}
        </ul>` : `
        <p class="fact-note muted">No evidence facts: the README was too thin to support a claim. Add a README with what you built and how.</p>`}
      <div class="project-foot">
        <div class="links">
          <a href="${esc(p.url)}" target="_blank" rel="noopener">repo ↗</a>
        </div>
        ${p.evidence_facts && p.evidence_facts.length ? `<button class="copy" type="button" data-copy="${p.rank}">copy facts</button>` : ""}
      </div>
    </article>`;
}

function responseList(items, renderItem) {
  if (!items || !items.length) return "";
  return `<div class="list-panel">
    <h3>${items.length} item${items.length === 1 ? "" : "s"}</h3>
    <ul class="mini-list">${items.map(renderItem).join("")}</ul>
  </div>`;
}

function render(data) {
  lastData = data;
  const r = data.requirements;
  const must = r.must_have || [];
  const nice = r.nice_to_have || [];
  const covered = new Set();
  data.projects.forEach((p) => (p.matched || []).forEach((m) => covered.add(m)));

  const reqChips = must
    .map((s) => `<span class="chip ${covered.has(s) ? "hit" : "miss"}">${esc(s)}</span>`)
    .join("");
  const niceChips = nice.map((s) => `<span class="chip nice">${esc(s)}</span>`).join("");

  const meta = data.meta || {};
  const badges = [
    `<span class="badge on">deterministic</span>`,
    `<span class="badge">${meta.repos_analyzed} analyzed</span>`,
    `<span class="badge">${meta.projects_displayed ?? data.projects.length} displayed</span>`,
    `<span class="badge">${meta.projects_left_off ?? (data.leave_off || []).length} left off</span>`,
    `<span class="badge">${meta.repos_skipped ?? (data.skipped || []).length} not considered</span>`,
    meta.cache_hit ? `<span class="badge on">cached</span>` : "",
    `<span class="badge">${meta.elapsed_ms} ms</span>`,
  ].filter(Boolean).join("");

  const gaps = data.gaps && data.gaps.length
    ? `<div class="gaps"><strong>Resume gaps to decide on:</strong><ul>${data.gaps
        .map((g) => `<li>${esc(g)}</li>`)
        .join("")}</ul></div>`
    : "";

  const leaveOff = data.leave_off || [];
  const skipped = data.skipped || [];

  const leaveOffHtml = leaveOff.length
    ? `<div class="panel list-panel">
        <h3>Leave off (${leaveOff.length})</h3>
        <p class="list-sub">Projects that should not go on this resume for this JD, and why.</p>
        <ul class="mini-list">
          ${leaveOff.map((p) => `<li>
            <a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.name)}</a>
            <span class="mini-score">${Math.round(p.score)}</span>
            ${p.needs_readme ? '<span class="warn">needs README</span>' : ""}
            <div class="mini-reason">${esc(p.reason)}</div>
          </li>`).join("")}
        </ul>
      </div>`
    : "";

  const skippedHtml = skipped.length
    ? `<div class="panel list-panel">
        <h3>Not considered (${skipped.length})</h3>
        <p class="list-sub">Repos that were never scored, each with the exact reason. Nothing is silently dropped.</p>
        <ul class="mini-list">
          ${skipped.map((p) => `<li>
            ${p.url ? `<a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.name)}</a>` : esc(p.name)}
            <div class="mini-reason">${esc(p.reason)}</div>
          </li>`).join("")}
        </ul>
      </div>`
    : "";

  resultsEl.innerHTML = `
    <div class="panel result-head">
      ${data.profile.avatar_url
        ? `<img class="avatar" src="${esc(data.profile.avatar_url)}" alt="" />`
        : `<div class="avatar"></div>`}
      <div class="who">
        <h2>${esc(data.profile.name || data.profile.username)} <span style="color:var(--dim);font-weight:400">@${esc(data.profile.username)}</span></h2>
        <p>${esc(data.profile.bio || `${data.profile.public_repos} public repos - ranked for ${r.role || "this role"}`)}</p>
      </div>
      <div class="badges">${badges}</div>
    </div>

    <div class="toolbar">
      <h3>Ranked for: ${esc(r.role || "this role")} <span style="color:var(--dim);font-weight:400">· ${esc(r.seniority)}</span></h3>
      <div style="display:flex;gap:8px">
        <button class="btn-sm" id="export-md" type="button">Export .md</button>
      </div>
    </div>

    <div class="panel reqs">
      <div class="req-line"><span class="k">must-have</span>${reqChips || '<span class="chip">none detected</span>'}</div>
      ${niceChips ? `<div class="req-line"><span class="k">nice-to-have</span>${niceChips}</div>` : ""}
      <div class="req-line"><span class="k">notes</span><span class="note-inline">${esc((meta.notes || []).join(" "))}</span></div>
    </div>

    ${gaps}
    ${data.projects.map(projectCard).join("")}
    ${leaveOffHtml}
    ${skippedHtml}
  `;

  resultsEl.hidden = false;
  $("#export-md").addEventListener("click", exportMarkdown);
  resultsEl.querySelectorAll("[data-copy]").forEach((btn) => {
    btn.addEventListener("click", () => copyFacts(btn));
  });
  resultsEl.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function copyFacts(btn) {
  const rank = Number(btn.dataset.copy);
  const p = (lastData?.projects || []).find((x) => x.rank === rank);
  if (!p) return;
  const text = (p.evidence_facts || []).map((f) => "- " + f.fact).join("\n");
  try {
    await navigator.clipboard.writeText(text);
    btn.textContent = "copied ✓";
    btn.classList.add("done");
    setTimeout(() => {
      btn.textContent = "copy facts";
      btn.classList.remove("done");
    }, 1600);
  } catch {
    btn.textContent = "copy failed";
  }
}

function exportMarkdown() {
  if (!lastData) return;
  const d = lastData;
  const lines = [
    `# Project ranking - ${d.profile.name || d.profile.username}`,
    ``,
    `Profile: ${d.profile.html_url}`,
    `Role: ${d.requirements.role || "n/a"} (${d.requirements.seniority})`,
    `Ranked with: deterministic evidence ranking (no LLM)`,
    `Analyzed ${d.meta.repos_analyzed} repos: ${d.meta.projects_displayed ?? d.projects.length} displayed, ` +
      `${d.meta.projects_left_off ?? (d.leave_off || []).length} left off, ` +
      `${d.meta.repos_skipped ?? (d.skipped || []).length} not considered.`,
    ``,
    `> Evidence facts are verbatim README spans. No text is generated and no ranking is`,
    `> a substitute for your own judgement.`,
    ``,
    `## Requirements`,
    `- Must-have: ${(d.requirements.must_have || []).join(", ") || "none"}`,
    `- Nice-to-have: ${(d.requirements.nice_to_have || []).join(", ") || "none"}`,
    ``,
    `## Ranked projects`,
  ];
  d.projects.forEach((p) => {
    lines.push(
      ``,
      `### ${p.rank}. ${p.name} - ${Math.round(p.score)}/100`,
      `${p.url}`,
      `Why: ${p.reason}`,
      `Matched: ${(p.matched || []).join(", ") || "none"}`,
      `Missing: ${(p.missing || []).join(", ") || "none"}`,
      ``,
      p.evidence_facts && p.evidence_facts.length
        ? `Verbatim README facts:`
        : `No evidence facts: README too thin.`,
      ...(p.evidence_facts || []).map((f) => `- ${f.fact}`),
    );
  });
  if (d.leave_off?.length) {
    lines.push(``, `## Leave off`, ...d.leave_off.map((p) => `- ${p.name}: ${p.reason}`));
  }
  if (d.skipped?.length) {
    lines.push(``, `## Not considered`, ...d.skipped.map((p) => `- ${p.name}: ${p.reason}`));
  }
  if (d.gaps?.length) {
    lines.push(``, `## Gaps`, ...d.gaps.map((g) => `- ${g}`));
  }
  const blob = new Blob([lines.join("\n")], { type: "text/markdown" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `reporank-${d.profile.username}.md`;
  a.click();
  URL.revokeObjectURL(a.href);
}

function parseResumeProjects(text) {
  // One project per line. "Title | repo-name" optionally pins a repo hint.
  const projects = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const [title, repo] = line.split("|").map((part) => part.trim());
    if (!title) continue;
    projects.push(repo ? { title, repo } : { title });
  }
  return projects.length ? projects : null;
}

async function run() {
  const github = githubInput.value.trim();
  const jd = jdInput.value.trim();
  const resumeProjects = parseResumeProjects(resumeInput.value);
  if (!github || !jd) {
    setStatus("Add both a GitHub profile and a job description.", "error");
    return;
  }
  runBtn.disabled = true;
  exampleBtn.disabled = true;
  setStatus("Fetching repos, reading evidence, ranking...");
  resultsEl.hidden = false;
  resultsEl.innerHTML = skeleton();

  try {
    const payload = { github, jd };
    if (resumeProjects) payload.resume_projects = resumeProjects;
    const resp = await fetch("/v1/rank", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || `Request failed (${resp.status})`);
    render(data);
    const matched = data.resume_matches ? data.resume_matches.filter((m) => m.status === "matched").length : 0;
    const resumeNote = data.resume_matches ? ` · ${matched}/${data.resume_matches.length} resume projects matched` : "";
    setStatus(
      `Done - ${data.projects.length} projects displayed from ${data.meta.repos_analyzed} analyzed ` +
        `in ${data.meta.elapsed_ms} ms (deterministic)${resumeNote}.`,
      "ok",
    );
  } catch (err) {
    resultsEl.hidden = true;
    resultsEl.innerHTML = "";
    setStatus(err.message || "Something went wrong.", "error");
  } finally {
    runBtn.disabled = false;
    exampleBtn.disabled = false;
  }
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  run();
});

exampleBtn.addEventListener("click", () => {
  githubInput.value = EXAMPLE_GITHUB;
  jdInput.value = EXAMPLE_JD;
  run();
});

verifyBtn.addEventListener("click", verifyClaims);

// --- claim verification -----------------------------------------------------

function parseClaims(text) {
  const claims = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const [claim, repo] = line.split("|").map((part) => part.trim());
    if (!claim) continue;
    claims.push(repo ? { text: claim, repo } : { text: claim });
  }
  return claims;
}

function claimVerdict(v) {
  const kind = ["supported", "not_evidenced", "contradicted"].includes(v)
    ? v
    : "not_evidenced";
  return `<span class="verdict ${kind}">${esc(v)}</span>`;
}

function claimParts(parts) {
  if (!parts || parts.length < 2) return "";
  return `<details class="claim-parts">
      <summary>${parts.length} atomic parts</summary>
      <ul>${parts
        .map(
          (p) => `<li>${claimVerdict(p.verdict)} <span>${esc(p.text)}</span>
            ${p.reason ? `<div class="mini-reason">${esc(p.reason)}</div>` : ""}</li>`,
        )
        .join("")}</ul>
    </details>`;
}

function claimSpans(spans) {
  if (!spans || !spans.length) return "";
  return `<div class="spans">${spans
    .map(
      (s) => `<blockquote>
        <span class="span-source">${esc(s.source)}</span>
        <span>${esc(s.text)}</span>
      </blockquote>`,
    )
    .join("")}</div>`;
}

function renderClaims(data) {
  const claims = data.claims || [];
  claimsResults.innerHTML = `
    <div class="claims-meta">
      <span>@${esc(data.profile?.username || "")}</span>
      <span>${claims.length} claim${claims.length === 1 ? "" : "s"}</span>
      <span>${data.meta?.repos_analyzed ?? 0} repos analyzed</span>
      <span>deterministic · no LLM</span>
    </div>
    ${claims
      .map(
        (c) => `<article class="claim ${esc(c.verdict)}">
          <div class="claim-top">
            ${claimVerdict(c.verdict)}
            ${c.repo ? `<span class="claim-repo">${esc(c.repo)}</span>` : ""}
          </div>
          <p class="claim-text">${esc(c.text)}</p>
          ${c.reason ? `<p class="claim-reason">${esc(c.reason)}</p>` : ""}
          ${c.note ? `<p class="claim-note">${esc(c.note)}</p>` : ""}
          ${claimSpans(c.evidence_spans)}
          ${claimParts(c.parts)}
        </article>`,
      )
      .join("")}`;
  claimsResults.hidden = false;
}

async function verifyClaims() {
  const github = githubInput.value.trim();
  const claims = parseClaims(claimsInput.value);
  if (!github) {
    setClaimsStatus("Add a GitHub profile above first.", "error");
    return;
  }
  if (!claims.length) {
    setClaimsStatus("Add at least one claim, one per line.", "error");
    return;
  }
  verifyBtn.disabled = true;
  claimsResults.hidden = false;
  claimsResults.innerHTML = skeleton();
  setClaimsStatus("Checking claims against README spans...");
  try {
    const resp = await fetch("/v1/verify-claims", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ github, claims }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || `Request failed (${resp.status})`);
    renderClaims(data);
    const contradicted = (data.claims || []).filter((c) => c.verdict === "contradicted").length;
    setClaimsStatus(
      `Done - ${data.claims.length} claims checked${contradicted ? `, ${contradicted} contradicted` : ""} in ${data.meta.elapsed_ms} ms.`,
      contradicted ? "error" : "ok",
    );
  } catch (err) {
    claimsResults.hidden = true;
    claimsResults.innerHTML = "";
    setClaimsStatus(err.message || "Something went wrong.", "error");
  } finally {
    verifyBtn.disabled = false;
  }
}

function setClaimsStatus(text, kind = "") {
  claimsStatus.textContent = text;
  claimsStatus.className = "status " + kind;
}
