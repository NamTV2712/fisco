"use strict";

const stages = {
  understanding_question: "Understanding question",
  identifying_requirements: "Identifying required facts",
  checking_sec: "Checking SEC EDGAR",
  acquiring_filing: "Acquiring official SEC filing",
  indexing_filing: "Extracting filing evidence",
  searching_filings: "Searching filings",
  searching_structured_facts: "Searching structured facts",
  inspecting_tables: "Inspecting financial tables",
  additional_retrieval: "Additional retrieval completed",
  checking_coverage: "Checking evidence coverage",
  missing_evidence: "Missing evidence detected",
  calculations_verified: "Calculations verified",
  checking_claims: "Checking claims",
  claim_checks_complete: "Claim checks complete",
  finalizing_answer: "Finalizing answer",
};
const dispositions = {
  VERIFIED: ["Verified answer", "good"],
  PARTIAL: ["Partial answer", "warn"],
  ABSTAIN: ["Insufficient evidence", "warn"],
  UNSUPPORTED: ["Outside supported scope", "warn"],
  REJECTED: ["Answer withheld", "warn"],
};
const meanings = {
  company_not_resolved: "The company could not be identified.",
  metric_not_recognized: "The requested financial metric could not be identified.",
  future_reporting_period_requires_clarification: "The question refers to a future reporting period.",
  operation_missing_required_period_scope: "The requested calculation needs explicit reporting periods.",
  predictive_or_advisory_request_unsupported: "The workspace handles historical filing research.",
  no_period_aligned_numeric_fact: "A numeric value aligned to the requested fiscal period was unavailable.",
  no_aligned_numeric_fact: "A numeric value aligned to the requested metric was unavailable.",
  numerical_value_or_period_alignment_missing: "The evidence did not establish a numeric value for the requested period.",
  numerical_value_missing: "The source did not establish a numeric value.",
  no_candidate_evidence: "No evidence candidates were available for this run.",
  period_mismatch: "The source period did not match the requested fiscal period.",
  all_claims_supported: "All released claims passed verification.",
  numeric_claim_matches_cited_fact: "The value matches the cited financial fact.",
  fallback_answer: "The research workflow withheld the answer because evidence was insufficient.",
};
const byId = (id) => document.getElementById(id);
const form = byId("research-form");
const question = byId("question");
const mode = byId("mode");
const language = byId("language");
const sourceMode = byId("source-mode");
const cutoffWrap = byId("cutoff-wrap");
const knowledgeAsOf = byId("knowledge-as-of");
const marginPolicy = byId("margin-policy");
const challenger = byId("challenger");
const compareBtn = byId("compare-btn");
const explainMarginBtn = byId("explain-margin-btn");
const policyNote = byId("policy-note");
const status = byId("status");
const run = byId("run");
const tabs = [...document.querySelectorAll('[role="tab"]')];
let busy = false;
let availableChallengers = new Set();
let liveSecEnabled = false;

function showLiveControls() {
  const show = liveSecEnabled && sourceMode.value === "live_sec";
  cutoffWrap.hidden = !show;
  byId("margin-policy-wrap").hidden = !show;
  explainMarginBtn.hidden = !show;
}

sourceMode?.addEventListener("change", showLiveControls);

function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined && text !== null) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function label(value) {
  const cleaned = String(value || "").replaceAll("_", " ").toLowerCase();
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

function reason(value) {
  return meanings[value] || label(value);
}

function badge(text, tone = "") {
  return node("span", text, `pill ${tone}`.trim());
}

function externalLink(url, name) {
  if (!url) return null;
  try {
    const target = new URL(url);
    if (!["http:", "https:"].includes(target.protocol) || target.username || target.password) return null;
    const link = node("a", name);
    link.href = target.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  } catch {
    return null;
  }
}

function localFilingLink(url, name) {
  if (!url) return null;
  try {
    const target = new URL(url, window.location.origin);
    if (target.origin !== window.location.origin || !/^\/api\/filings\/[A-Za-z0-9_.%-]+\.pdf$/.test(target.pathname)) return null;
    const link = node("a", name);
    link.href = target.href;
    link.target = "_blank";
    link.rel = "noopener";
    return link;
  } catch {
    return null;
  }
}

function selectTab(id, focus = false) {
  for (const tab of tabs) {
    const active = tab.id === `tab-${id}`;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    byId(tab.getAttribute("aria-controls")).hidden = !active;
    if (active && focus) tab.focus();
  }
}

tabs.forEach((tab, index) => {
  tab.addEventListener("click", () => selectTab(tab.getAttribute("aria-controls")));
  tab.addEventListener("keydown", (event) => {
    const next = {
      ArrowLeft: (index + tabs.length - 1) % tabs.length,
      ArrowRight: (index + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    selectTab(tabs[next].getAttribute("aria-controls"), true);
  });
});

function linkButton(text, action) {
  const button = node("button", text, "link-button");
  button.type = "button";
  button.addEventListener("click", action);
  return button;
}

function reference(source, text) {
  return linkButton(text || (source.citation ? `Source ${source.citation}` : (source.company || "Source evidence")), () => {
    selectTab("sources");
    const target = byId(`source-${source.id}`);
    target?.closest("details")?.setAttribute("open", "");
    target?.focus();
    target?.scrollIntoView({ block: "nearest" });
  });
}

function references(ids, sources) {
  const row = node("div", null, "reference-row");
  for (const id of ids) {
    if (sources.has(id)) row.append(reference(sources.get(id)));
  }
  return row;
}

function reasonList(reasons) {
  const list = node("ul");
  for (const code of new Set(reasons)) list.append(node("li", reason(code)));
  return list;
}

function renderAnswer(result, sources) {
  const panel = byId("answer");
  const answer = node("p", null, "answer-text");
  const byNumber = new Map(result.sources.filter((source) => source.citation).map((source) => [source.citation, source]));
  for (const part of result.answer.split(/(\[Source \d+\])/gi)) {
    const citation = /^\[Source (\d+)\]$/i.exec(part);
    const source = citation && byNumber.get(Number(citation[1]));
    answer.append(source ? reference(source, part) : document.createTextNode(part));
  }
  panel.append(answer);
  if (result.source_mode === "live_sec") {
    const liveMeta = [
      "Live SEC EDGAR",
      result.knowledge_as_of ? `Cutoff ${result.knowledge_as_of}` : null,
      result.freshness_outcome ? label(result.freshness_outcome) : null,
      result.selected_accession ? `Accession ${result.selected_accession}` : null,
      result.checked_at ? `Checked ${result.checked_at}` : null,
    ].filter(Boolean);
    if (liveMeta.length) panel.append(node("p", liveMeta.join(" · "), "meta"));
  }
  const supported = result.verification?.claims.filter((claim) => claim.statement) || [];
  if (supported.length) {
    const why = node("details");
    why.append(node("summary", "Why this answer?"));
    const list = node("div", null, "entry-list");
    for (const claim of supported) {
      const entry = node("article", null, "entry");
      entry.append(node("p", claim.statement));
      if (claim.reason_codes.length) entry.append(node("p", claim.reason_codes.map(reason).join(" "), "meta"));
      if (claim.source_ids.length) entry.append(references(claim.source_ids, sources));
      if (claim.calculation_id) {
        entry.append(linkButton("Inspect calculation", () => {
          selectTab("calculations");
          byId(`calculation-${claim.calculation_id}`)?.focus();
        }));
      }
      list.append(entry);
    }
    why.append(list);
    panel.append(why);
  }
  const withheld = ["ABSTAIN", "UNSUPPORTED", "REJECTED", "PARTIAL"].includes(result.status);
  if (withheld) {
    const missing = result.coverage.filter((item) => item.status !== "found");
    const reasons = [...result.coverage_issues, ...(result.verification?.reason_codes || [])];
    panel.append(node("h3", missing.length || result.coverage_issues.length ? "Evidence gaps" : "Release checks"));
    if (missing.length) {
      const list = node("ul");
      for (const item of missing) {
        const requirement = [item.company, item.metric, item.period].filter(Boolean).join(" · ");
        list.append(node("li", item.reason ? `${requirement} — ${reason(item.reason)}` : `${requirement} — ${label(item.status)}`));
      }
      panel.append(list);
    }
    if (reasons.length) panel.append(reasonList(reasons));
    const issues = [...new Set(result.attempts.flatMap((attempt) => attempt.issues))];
    if (issues.length) {
      const list = node("ul");
      for (const issue of issues) list.append(node("li", issue));
      panel.append(list);
    }
    panel.append(node("p", result.attempts.length
      ? `${result.usage.retrieval_calls} retrieval calls and ${result.usage.tool_calls} total tool calls.`
      : "No source searches ran for this question.", "meta"));
    panel.append(linkButton("Inspect search attempts", () => selectTab("trace", true)));
  }
}

function renderSources(result) {
  const panel = byId("sources");
  if (!result.sources.length) {
    panel.append(node("p", "No primary sources were recorded for this question.", "muted"));
    return;
  }
  const used = new Set(result.verification?.claims.filter((claim) => claim.statement).flatMap((claim) => claim.source_ids) || []);
  const related = node("div", null, "source-list");
  const candidates = node("div", null, "source-list");
  for (const source of result.sources) {
    const supported = used.has(source.id);
    const item = node("article", null, "source-card");
    item.id = `source-${source.id}`;
    item.tabIndex = -1;
    const title = source.company || source.document || "Filing source";
    item.append(node("h3", supported && source.citation ? `Source ${source.citation} · ${title}` : title));
    const sectionPath = source.section_path?.replace(/\s\/\s/g, " → ") || source.section;
    const location = [label(source.type), source.form, source.period, source.page == null ? null : `Page ${source.page}`, sectionPath].filter(Boolean);
    item.append(node("p", location.join(" · "), "meta"));
    if (source.document && source.document !== source.company) item.append(node("p", source.document, "meta"));
    if (source.value) item.append(node("p", [source.metric, source.value, source.unit].filter(Boolean).join(" · ")));
    if (source.table_title) item.append(node("p", source.table_title, "meta"));
    const cell = [source.row_group, source.row_label && `Row ${source.row_label}`,
      source.table_column == null ? null : `Column ${source.table_column + 1}`].filter(Boolean);
    if (cell.length) item.append(node("p", cell.join(" · "), "meta"));
    if (source.original_scale) item.append(node("p", `Reported in ${source.original_scale} ${source.unit || ""}`.trim(), "meta"));
    for (const bound of source.bounds || []) {
      const relations = {"<=": "≤", "<": "<", ">": ">", ">=": "≥", "=": "=", "~": "approximately"};
      item.append(node("p", [bound.scope, `${relations[bound.relation] || bound.relation} ${bound.value}%`, bound.basis, bound.period].filter(Boolean).join(" · ")));
    }
    if (source.excerpt) item.append(node("pre", source.excerpt, "source-excerpt"));
    if (source.quoted_span && source.quoted_span !== source.excerpt) {
      item.append(node("pre", source.quoted_span, "source-excerpt"));
    }
    if (source.accession) {
      const revision = source.revision_policy ? ` · Requested basis ${label(source.revision_policy)}` : "";
      const revisionName = source.revision ? ` · ${label(source.revision)}` : "";
      item.append(node("p", `Accession ${source.accession}${revisionName}${revision}`, "meta"));
      item.append(node("p", [source.tag, source.start, source.end, source.filed && `Filed ${source.filed}`].filter(Boolean).join(" · "), "meta"));
    }
    const links = node("div", null, "reference-row");
    for (const link of [localFilingLink(source.local_url, "Open cited PDF page"),
      localFilingLink(source.unit_source_url, `Units declaration · page ${source.unit_source_page}`)]) {
      if (link) links.append(link);
    }
    for (const link of [externalLink(source.url, "Open source filing"), externalLink(source.facts_url, "Open SEC Company Facts")]) {
      if (link) links.append(link);
    }
    if (links.childElementCount) item.append(links);
    (supported ? related : candidates).append(item);
  }
  if (related.childElementCount) panel.append(related);
  if (candidates.childElementCount) {
    const details = node("details");
    details.append(node("summary", `Other evidence records (${candidates.childElementCount})`), candidates);
    details.open = !related.childElementCount;
    panel.append(details);
  }
}

function renderCoverage(result, sources) {
  const panel = byId("coverage");
  if (result.coverage.length) {
    const found = result.coverage.filter((item) => item.status === "found").length;
    panel.append(node("p", `${found} of ${result.coverage.length} required facts found.`, "meta"));
    const wrap = node("div", null, "table-wrap");
    const table = node("table");
    const header = table.createTHead().insertRow();
    for (const title of ["Required fact", "Fiscal period", "Evidence"]) {
      const heading = node("th", title);
      heading.scope = "col";
      header.append(heading);
    }
    const body = table.createTBody();
    for (const item of result.coverage) {
      const row = body.insertRow();
      row.insertCell().textContent = [item.company, item.metric].filter(Boolean).join(" · ");
      row.insertCell().textContent = item.period || "Unspecified";
      const evidence = row.insertCell();
      evidence.append(badge(label(item.status), item.status === "found" ? "good" : "warn"));
      if (item.reason) evidence.append(node("p", reason(item.reason), "meta"));
      if (item.source_ids.length) evidence.append(references(item.source_ids, sources));
    }
    wrap.append(table);
    panel.append(wrap);
  } else {
    panel.append(node("p", "No financial fact requirements were resolved.", "muted"));
  }
  if (result.coverage_issues.length) panel.append(reasonList(result.coverage_issues));
}

function renderCalculations(result, sources) {
  const panel = byId("calculations");
  if (!result.calculations.length) {
    panel.append(node("p", "This run produced no calculations.", "muted"));
    return;
  }
  for (const calculation of result.calculations) {
    const item = node("article", null, "entry");
    item.id = `calculation-${calculation.id}`;
    item.tabIndex = -1;
    item.append(node("h3", [label(calculation.operation), calculation.period].filter(Boolean).join(" · ")));
    item.append(badge(label(calculation.status), calculation.status === "verified" ? "good" : "warn"));
    const suffix = calculation.unit === "%" ? "%" : calculation.unit ? ` ${calculation.unit}` : "";
    item.append(node("p", `${calculation.formula} = ${calculation.result}${suffix}`));
    item.append(node("p", calculation.rounding, "meta"));
    const inputs = node("ul");
    for (const [index, input] of calculation.inputs.entries()) {
      const role = calculation.operation === "percentage" ? ["Numerator", "Denominator"][index] : null;
      const source = sources.get(input.source_id);
      const [whole, fraction] = input.value.split(".");
      const value = whole.replace(/\B(?=(\d{3})+$)/g, ",") + (fraction == null ? "" : `.${fraction}`);
      const row = node("li", [role, role && source?.metric, [source?.unit, value].filter(Boolean).join(" ")].filter(Boolean).join(" · "));
      if (source) row.append(" · ", reference(source));
      inputs.append(row);
    }
    item.append(inputs);
    panel.append(item);
  }
}

function renderVerification(result, sources) {
  const panel = byId("verification");
  if (!result.verification) {
    panel.append(node("p", "No claims reached verification.", "muted"));
    return;
  }
  panel.append(node("p", `Release decision · ${label(result.verification.disposition)}`, "meta"));
  if (result.verification.reason_codes.length) panel.append(reasonList(result.verification.reason_codes));
  for (const claim of result.verification.claims) {
    const item = node("article", null, "entry");
    item.append(badge(label(claim.status), claim.status === "SUPPORTED" ? "good" : "warn"));
    if (claim.statement) item.append(node("p", claim.statement));
    item.append(node("p", `Citation check · ${label(claim.citation_status)}`, "meta"));
    if (claim.reason_codes.length) item.append(reasonList(claim.reason_codes));
    if (claim.source_ids.length) item.append(references(claim.source_ids, sources));
    panel.append(item);
  }
}

function renderTrace(result, progress) {
  const panel = byId("trace");
  panel.append(node("p", `${label(result.route)} route · ${result.usage.retrieval_calls} retrieval calls · ${result.usage.llm_calls} LLM calls · ${(result.usage.wall_time_ms / 1000).toFixed(2)} s`, "meta"));
  const timeline = node("ol", null, "timeline");
  for (const stage of progress) timeline.append(node("li", stage));
  panel.append(timeline, node("h3", "Search attempts"));
  if (!result.attempts.length) panel.append(node("p", "No search workers ran.", "muted"));
  for (const attempt of result.attempts) {
    const item = node("article", null, "entry");
    item.append(node("h3", attempt.stage), badge(label(attempt.status)));
    item.append(node("p", `${attempt.searches} retrieval calls · ${attempt.tools} tool calls · ${attempt.candidates} candidate chunks`, "meta"));
    if (attempt.issues.length) {
      const issues = node("ul");
      for (const issue of attempt.issues) issues.append(node("li", issue));
      item.append(issues);
    }
    panel.append(item);
  }
  if (result.scopes.length) {
    const scope = node("details");
    scope.append(node("summary", "Planned source scope"));
    const items = node("ul");
    for (const item of result.scopes) {
      items.append(node("li", [item.company, item.metric, item.period, label(item.availability), `${item.documents} scoped filing documents`].filter(Boolean).join(" · ")));
    }
    scope.append(items);
    panel.append(scope);
  }
}

function render(result, progress) {
  const sources = new Map(result.sources.map((source) => [source.id, source]));
  for (const tab of tabs) byId(tab.getAttribute("aria-controls")).replaceChildren();
  byId("result-status").replaceChildren(badge(...dispositions[result.status]));
  renderAnswer(result, sources);
  renderSources(result);
  renderCoverage(result, sources);
  renderCalculations(result, sources);
  renderVerification(result, sources);
  renderTrace(result, progress);
  byId("results").hidden = false;
  selectTab("answer");
  byId("result-title").focus({ preventScroll: true });
}

async function readResearch(response, progress) {
  if (!response.ok) throw new Error((await response.json()).message);
  if (!response.body) throw new Error("The response stream is unavailable.");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  let result = null;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += value;
      const lines = pending.split("\n");
      pending = lines.pop();
      for (const line of lines) {
        if (!line) continue;
        const event = JSON.parse(line);
        if (event.type === "error") throw new Error(event.message);
        if (event.type === "result") result = event.result;
        if (event.type === "progress" && Object.hasOwn(stages, event.stage)) {
          const text = stages[event.stage];
          progress.push(text);
          byId("activity-list").append(node("li", text));
          status.textContent = text;
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
  if (pending.trim() || !result) throw new Error("The research stream ended before a result arrived. Retry the question.");
  return result;
}

byId("example-questions").addEventListener("click", (event) => {
  const example = event.target.closest("[data-example]");
  if (!example) return;
  question.value = example.dataset.example;
  question.setCustomValidity("");
  mode.value = example.dataset.mode;
  question.focus();
});

byId("compare-examples").addEventListener("click", (event) => {
  const example = event.target.closest("[data-compare-example]");
  if (!example) return;
  question.value = example.dataset.compareExample;
  question.setCustomValidity("");
  mode.value = example.dataset.mode || "research";
  if (example.dataset.challenger && availableChallengers.has(example.dataset.challenger)) {
    challenger.value = example.dataset.challenger;
  }
  runComparison();
});

function renderCompareArm(arm, titlePrefix) {
  const col = node("article", null, "compare-col");
  const head = node("div", null, "compare-col-head");
  head.append(node("h3", `${titlePrefix}: ${arm.label}`));
  const disp = dispositions[arm.result.status] || [label(arm.result.status), ""];
  head.append(badge(disp[0], disp[1]));
  col.append(head);

  const metrics = node("div", null, "compare-metrics");
  metrics.append(
    badge(`${arm.route} · ${arm.source_capability}`),
    badge(arm.retrieval_invoked ? `${arm.retrieval_calls} retrieval call(s)` : "Retrieval skipped"),
    badge(`Isolated retrieval: ${arm.isolated_retrieval_ms.toFixed(1)} ms`),
    badge(`Request: ${arm.request_wall_ms.toFixed(1)} ms`),
  );
  col.append(metrics);

  const stageSummary = [];
  for (const call of arm.calls || []) {
    if (call.method !== "retrieve") continue;
    const parts = Object.entries(call.stages_ms || {})
      .filter(([, val]) => typeof val === "number" && val > 0)
      .map(([k, val]) => `${k.replace("_ms", "").replaceAll("_", " ")}: ${val.toFixed(1)} ms`);
    if (parts.length) stageSummary.push(`${call.branch} (${parts.join(" · ")})`);
  }
  if (stageSummary.length) {
    col.append(node("p", `Stages: ${stageSummary.join(" | ")}`, "meta"));
  }

  col.append(node("p", arm.result.answer || "No answer released.", "answer-text"));

  if (arm.top_pages?.length) {
    col.append(node("h4", "Top retrieved pages"));
    const list = node("ol", null, "rank-list");
    for (const item of arm.top_pages.slice(0, 6)) {
      const score = item.score == null ? "" : ` (${item.score})`;
      const method = item.method ? ` · ${item.method}` : "";
      list.append(node("li", `${item.document} · p.${item.page}${method}${score}`));
    }
    col.append(list);
  } else {
    col.append(node("p", "No dense/FTS5 retrieval calls were executed for this arm.", "meta"));
  }

  const cited = (arm.result.sources || []).filter((s) => s.citation);
  if (cited.length) {
    const links = node("div", null, "reference-row");
    for (const src of cited) {
      const link = localFilingLink(src.local_url, `Source ${src.citation}: ${src.document} p.${src.page ?? "?"}`);
      if (link) links.append(link);
    }
    if (links.childElementCount) col.append(links);
  }
  return col;
}

function renderComparison(data) {
  const summary = byId("compare-summary");
  summary.replaceChildren(
    badge(data.diff.same_status ? "Same disposition" : "Different disposition", data.diff.same_status ? "good" : "warn"),
    badge(data.diff.same_answer ? "Same answer" : "Different answer", data.diff.same_answer ? "good" : "warn"),
    badge(
      data.diff.retrieval_skipped
        ? "Direct lookup (retrieval skipped)"
        : data.diff.top_pages_changed
          ? "Page rankings changed"
          : "Identical page rankings",
      data.diff.top_pages_changed ? "warn" : "good",
    ),
  );
  const body = byId("compare-body");
  body.replaceChildren();
  const grid = node("div", null, "compare-grid");
  grid.append(
    renderCompareArm(data.baseline, "Baseline"),
    renderCompareArm(data.challenger, "Challenger"),
  );
  body.append(grid);
  if (data.diff.page_rank_deltas?.length) {
    const details = node("details");
    details.open = true;
    details.append(node("summary", `Page rank differences (${data.diff.page_rank_deltas.length})`));
    const list = node("ul");
    for (const delta of data.diff.page_rank_deltas.slice(0, 10)) {
      const b = delta.baseline_rank == null ? "outside top-10" : `#${delta.baseline_rank}`;
      const c = delta.challenger_rank == null ? "outside top-10" : `#${delta.challenger_rank}`;
      list.append(node("li", `${delta.document} p.${delta.page}: statement ${b} → ${data.challenger.policy} ${c}`, "rank-delta"));
    }
    details.append(list);
    body.append(details);
  }
  byId("comparison").hidden = false;
  byId("compare-title").focus({ preventScroll: true });
}

async function runComparison() {
  if (busy) return;
  if (!question.value.trim()) {
    question.setCustomValidity("Enter a financial research question.");
    question.reportValidity();
    return;
  }
  if (!availableChallengers.has(challenger.value)) {
    byId("error").textContent = "Selected challenger policy is unavailable in this session. Launch with .\\demo.ps1 -ResearchLab.";
    byId("error").hidden = false;
    return;
  }
  busy = true;
  run.disabled = true;
  compareBtn.disabled = true;
  question.readOnly = true;
  mode.disabled = true;
  language.disabled = true;
  challenger.disabled = true;
  byId("welcome").hidden = true;
  byId("results").hidden = true;
  byId("comparison").hidden = true;
  byId("error").hidden = true;
  byId("activity-empty").hidden = true;
  byId("activity-list").replaceChildren(
    node("li", "Running statement baseline…"),
    node("li", `Running ${challenger.value} challenger…`),
  );
  status.textContent = `Comparing statement vs ${challenger.value}…`;
  status.classList.remove("visually-hidden");
  try {
    const response = await fetch("/api/research/compare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question: question.value,
        mode: mode.value,
        language: language.value,
        challenger: challenger.value,
      }),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.message || "Comparison failed.");
    byId("activity-list").append(node("li", "Comparison complete"));
    renderComparison(payload);
    status.textContent = "Comparison complete";
    status.classList.add("visually-hidden");
  } catch (error) {
    status.textContent = "";
    byId("error").textContent = error instanceof Error ? error.message : "Comparison could not finish.";
    byId("error").hidden = false;
  } finally {
    busy = false;
    run.disabled = false;
    compareBtn.disabled = availableChallengers.size === 0;
    question.readOnly = false;
    mode.disabled = false;
    language.disabled = false;
    challenger.disabled = availableChallengers.size === 0;
  }
}

compareBtn.addEventListener("click", runComparison);

function renderMarginBridge(payload) {
  const section = byId("margin-bridge");
  section.querySelector(".margin-workbook-download")?.remove();
  const badges = byId("bridge-badges");
  const body = byId("bridge-body");
  badges.replaceChildren();
  body.replaceChildren();
  const [statusLabel, statusTone] = dispositions[payload.status] || [payload.status, "warn"];
  badges.append(badge(statusLabel, statusTone));
  if (payload.net_change_bp !== null && payload.net_change_bp !== undefined) {
    const sign = payload.net_change_bp > 0 ? "+" : "";
    badges.append(badge(`Net ${sign}${payload.net_change_bp} bp`, payload.net_change_bp >= 0 ? "good" : "warn"));
  }
  badges.append(badge(label(payload.reconciliation_status || "unverified")));
  if (payload.retrieval_trace?.actual_model_ran) {
    badges.append(badge(`Retrieval: ${payload.retrieval_trace.actual_model_ran}`));
  }

  const drivers = payload.drivers || [];
  if (drivers.some((driver) => driver.impact_bp != null)) {
    const story = node("details");
    story.append(node("summary", "Read the verified explanation"), node("p", payload.summary));
    body.append(story);
  } else {
    body.append(node("p", payload.summary, "answer-text"));
  }
  const metaParts = [
    payload.company || payload.issuer,
    `${label(payload.segment_scope)} ${label(payload.metric_id)}`,
    `${payload.prior_period} → ${payload.current_period}`,
    payload.start_margin_pct && payload.end_margin_pct ? `${payload.start_margin_pct}% → ${payload.end_margin_pct}%` : null,
    payload.selected_filing?.accession ? `Form ${payload.selected_filing.form} · ${payload.selected_filing.accession}` : null,
  ].filter(Boolean);
  body.append(node("p", metaParts.join(" · "), "meta"));

  if (drivers.length) {
    const grid = node("div", null, "bridge-grid");
    const chartWrap = node("div", null, "waterfall-chart");
    chartWrap.setAttribute("role", "list");
    let total = 0;
    const steps = drivers.map((d) => {
      const start = total;
      total += d.impact_bp ?? 0;
      return [start, total];
    });
    const positions = [0, payload.net_change_bp ?? 0, ...steps.flat()];
    const lower = Math.min(...positions);
    const range = Math.max(1, Math.max(...positions) - lower);
    const at = (value) => `${100 * (value - lower) / range}%`;

    const tableWrap = node("div", null, "table-wrap");
    const tbl = node("table");
    const thead = node("thead");
    const hr = node("tr");
    for (const h of ["Driver", "Impact (bp)", "Locator & Filing Evidence"]) hr.append(node("th", h));
    thead.append(hr);
    const tbody = node("tbody");
    tbl.append(thead, tbody);
    tableWrap.append(tbl);

    const rowRefs = [];
    const barRefs = [];
    const highlightDriver = (idx) => {
      rowRefs.forEach((r, i) => r.classList.toggle("active", i === idx));
      barRefs.forEach((b, i) => b.classList.toggle("active", i === idx));
      rowRefs[idx]?.scrollIntoView({ block: "nearest" });
    };

    drivers.forEach((d, idx) => {
      const btn = node("button", null, "wf-row");
      btn.type = "button";
      btn.append(node("span", d.driver, "wf-label"));
      const track = node("span", null, "wf-track");
      const bar = node("span", null, "wf-bar");
      if (d.impact_bp == null) {
        bar.classList.add("qual");
        bar.style.left = "35%";
        bar.style.width = "30%";
      } else {
        const [start, end] = steps[idx];
        bar.classList.add(d.impact_bp < 0 ? "neg" : "pos");
        bar.style.left = at(Math.min(start, end));
        bar.style.width = `${Math.max(1, 100 * Math.abs(end - start) / range)}%`;
      }
      track.append(bar);
      btn.append(track);
      const valTxt = d.impact_bp === null || d.impact_bp === undefined
        ? "Unquant."
        : `${d.impact_bp > 0 ? "+" : ""}${d.impact_bp} bp`;
      const valCls = d.impact_bp === null || d.impact_bp === undefined ? "wf-val" : (d.impact_bp >= 0 ? "wf-val pos" : "wf-val neg");
      btn.append(node("span", valTxt, valCls));
      btn.addEventListener("click", () => highlightDriver(idx));
      barRefs.push(btn);
      chartWrap.append(btn);

      const tr = node("tr", null, "bridge-ev-row");
      tr.append(node("td", `${d.driver} (${label(d.kind)})`));
      tr.append(node("td", valTxt));
      const evCell = node("td");
      evCell.append(node("div", d.locator, "meta"));
      evCell.append(node("div", d.quoted_span, "source-excerpt"));
      if (d.footnote) {
        const footnote = node("details", null, "meta");
        footnote.append(node("summary", "Filing footnote"), node("p", d.footnote));
        evCell.append(footnote);
      }
      let reference = d.official_url;
      if (reference && !reference.includes("#") && d.quoted_span) {
        const quote = (d.quoted_span.split("|")[0] || "").trim().slice(0, 120);
        if (quote) reference += "#:~:text=" + encodeURIComponent(quote).replaceAll("-", "%2D");
      }
      const link = externalLink(reference, `Open SEC filing (${d.accession})`);
      if (link) evCell.append(link);
      tr.append(evCell);
      tr.addEventListener("click", () => highlightDriver(idx));
      rowRefs.push(tr);
      tbody.append(tr);
    });

    grid.append(chartWrap, tableWrap);
    body.append(grid);
  }

  const primary = payload.primary_evidence;
  if (primary) {
    const source = externalLink(primary.official_url, `Source for the ${payload.net_change_bp} bp change`);
    if (source) body.append(source);
  }

  if (payload.excluded_out_of_scope?.length) {
    const det = node("details");
    det.append(node("summary", `Excluded out-of-scope disclosures (${payload.excluded_out_of_scope.length})`));
    const ul = node("ul");
    for (const ex of payload.excluded_out_of_scope) {
      ul.append(node("li", `${ex.reason} — ${ex.section_path}: ${ex.quoted_span}`));
    }
    det.append(ul);
    body.append(det);
  }

  section.hidden = false;
  byId("bridge-title").focus();
}

async function runExplainMarginChange() {
  if (busy) return;
  if (!question.value.trim()) {
    question.value = "Why did Cisco product gross margin change in Q1 FY2027?";
  }
  busy = true;
  run.disabled = true;
  if (explainMarginBtn) explainMarginBtn.disabled = true;
  byId("welcome").hidden = true;
  byId("results").hidden = true;
  byId("comparison").hidden = true;
  byId("margin-bridge").hidden = true;
  byId("error").hidden = true;
  byId("activity-empty").hidden = true;
  byId("activity-list").replaceChildren(
    node("li", "Indexing SEC MD&A structure (tables, bullets, footnotes)…"),
    node("li", "Retrieving the relevant filing evidence…"),
    node("li", "Verifying basis-point attribution and reconciliation…"),
  );
  status.textContent = "Explaining margin change from SEC filing…";
  status.classList.remove("visually-hidden");
  try {
    const body = {
      question: question.value,
      language: language.value,
      policy: marginPolicy.value,
    };
    if (knowledgeAsOf && knowledgeAsOf.value) body.knowledge_as_of = knowledgeAsOf.value;
    const response = await fetch("/api/v1/explain-margin-change", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.message || "Margin explanation failed.");
    byId("activity-list").append(node("li", payload.status === "VERIFIED" ? "Margin explanation verified" : "Evidence reviewed"));
    renderMarginBridge(payload);
    if (payload.status === "VERIFIED") {
      const download = node("button", "Download workbook");
      download.type = "button";
      download.addEventListener("click", async () => {
        download.disabled = true;
        try {
          const replay = await fetch("/api/v1/explain-margin-change.xlsx", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({
              ...body, accession: payload.selected_filing?.accession, knowledge_as_of: payload.knowledge_as_of,
              evidence_fingerprint: payload.evidence_fingerprint,
            }),
          });
          if (!replay.ok) throw new Error("The workbook could not be exported.");
          const url = URL.createObjectURL(await replay.blob());
          const link = document.createElement("a");
          link.href = url;
          link.download = "margin-bridge.xlsx";
          link.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (error) {
          byId("error").textContent = error.message;
          byId("error").hidden = false;
        } finally {
          download.disabled = false;
        }
      });
      byId("margin-bridge").append(download);
      download.className = "secondary margin-workbook-download";
    }
    status.textContent = payload.status === "VERIFIED" ? "Margin explanation verified" : "Evidence reviewed";
    status.classList.add("visually-hidden");
  } catch (error) {
    status.textContent = "";
    byId("error").textContent = error instanceof Error ? error.message : "Margin explanation failed.";
    byId("error").hidden = false;
  } finally {
    busy = false;
    run.disabled = false;
    if (explainMarginBtn) explainMarginBtn.disabled = false;
  }
}

explainMarginBtn?.addEventListener("click", runExplainMarginChange);

async function loadWorkspace() {
  try {
    const response = await fetch("/api/workspace");
    if (!response.ok) throw new Error("Source inventory could not be loaded.");
    const workspace = await response.json();
    const avail = (workspace.available_policies || []).filter((p) => p.policy !== "statement");
    const unavail = (workspace.unavailable_policies || []).filter((p) => p.policy !== "statement");
    liveSecEnabled = Boolean(workspace.live_sec_enabled);
    if (sourceMode) {
      const liveOpt = sourceMode.querySelector('option[value="live_sec"]');
      if (liveOpt) {
        liveOpt.disabled = !liveSecEnabled;
        liveOpt.textContent = liveSecEnabled ? "Live SEC EDGAR" : "Live SEC EDGAR (start with -LiveSEC)";
      }
      if (!liveSecEnabled) sourceMode.value = "frozen";
      showLiveControls();
    }
    availableChallengers = new Set(avail.map((p) => p.policy));
    challenger.replaceChildren();
    for (const item of avail) {
      const opt = node("option", item.label);
      opt.value = item.policy;
      challenger.append(opt);
    }
    for (const item of unavail) {
      const opt = node("option", `${item.label} (unavailable)`);
      opt.value = item.policy;
      opt.disabled = true;
      challenger.append(opt);
    }
    if (avail.length) {
      challenger.value = avail[avail.length - 1].policy;
      compareBtn.disabled = false;
      challenger.disabled = false;
    } else {
      compareBtn.disabled = true;
      challenger.disabled = true;
    }
    if (unavail.length) {
      policyNote.textContent = unavail.map((item) => `${item.policy}: ${item.reason}`).join(" · ");
      policyNote.hidden = false;
    }
    if (!workspace.bundle) return;
    const policyNames = {
      statement: "statement-aware dense",
      dense: "dense",
      statement_rerank: "statement-aware dense + Cross-Encoder",
      hybrid_statement: "FTS5 hybrid + statement ranking",
      hybrid_statement_rerank: "FTS5 hybrid + statement ranking + Cross-Encoder",
    };
    const model = workspace.answer_model === "openai/gpt-oss-120b"
      ? "Groq GPT-OSS-120B handles narrative writing"
      : workspace.answer_model ? `${workspace.answer_model} handles narrative writing` : null;
    const translation = workspace.translation_model
      ? `${workspace.translation_model} handles VI↔EN translation` : null;
    const details = [
      `${workspace.documents} filing PDFs covering ${workspace.companies.join(", ")}, filed through ${workspace.cutoff}`,
      `Retrieval: ${policyNames[workspace.retrieval_policy] || workspace.retrieval_policy}`,
      model,
      translation,
      "Numeric lookups, calculations, citations, and verification run in code",
    ].filter(Boolean);
    byId("scope-description").textContent = details.join(" · ");
    if (workspace.examples?.length) {
      byId("example-questions").replaceChildren(...workspace.examples.map((example) => {
        const button = node("button", example.question);
        button.type = "button";
        button.dataset.example = example.question;
        button.dataset.mode = example.mode;
        return button;
      }));
      question.placeholder = `e.g. ${workspace.examples[0].question}`;
    }
    if (workspace.comparison_examples?.length && avail.length) {
      byId("compare-examples").replaceChildren(...workspace.comparison_examples.map((example) => {
        const button = node("button", `${example.label}: ${example.question}`);
        button.type = "button";
        button.dataset.compareExample = example.question;
        button.dataset.mode = example.mode || "research";
        button.dataset.challenger = example.challenger || avail[avail.length - 1].policy;
        return button;
      }));
      byId("compare-examples-wrap").hidden = false;
    }
  } catch {
    byId("scope-description").textContent = "Source inventory could not be loaded. Reload the workspace to check available filings.";
  }
}
loadWorkspace();

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy) return;
  if (!question.value.trim()) {
    question.setCustomValidity("Enter a financial research question.");
    question.reportValidity();
    return;
  }
  busy = true;
  run.disabled = true;
  const payload = { question: question.value, mode: mode.value, language: language.value };
  if (sourceMode && sourceMode.value === "live_sec") {
    payload.source_mode = "live_sec";
    if (knowledgeAsOf && knowledgeAsOf.value) payload.knowledge_as_of = knowledgeAsOf.value;
  }
  question.readOnly = true;
  mode.disabled = true;
  language.disabled = true;
  byId("welcome").hidden = true;
  byId("results").hidden = true;
  byId("comparison").hidden = true;
  byId("error").hidden = true;
  byId("activity-empty").hidden = true;
  byId("activity-list").replaceChildren();
  status.textContent = "Starting research…";
  status.classList.remove("visually-hidden");
  const progress = [];
  try {
    const response = await fetch("/api/research", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await readResearch(response, progress);
    render(result, progress);
    status.textContent = dispositions[result.status][0];
    status.classList.add("visually-hidden");
  } catch (error) {
    status.textContent = "";
    byId("error").textContent = error instanceof SyntaxError || error instanceof TypeError
      ? "The workspace could not read the research result. Check the local server and retry."
      : error.message;
    byId("error").hidden = false;
  } finally {
    busy = false;
    run.disabled = false;
    question.readOnly = false;
    mode.disabled = false;
    language.disabled = false;
  }
});
question.addEventListener("input", () => question.setCustomValidity(""));
