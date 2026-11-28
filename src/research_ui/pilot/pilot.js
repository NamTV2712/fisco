"use strict";

const byId = (id) => document.getElementById(id);
const node = (tag, text = "") => Object.assign(document.createElement(tag), { textContent: text });
const signed = (value) => value == null ? "Undisclosed" : `${value > 0 ? "+" : ""}${value} bp`;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let base;
let permissions;
let watchlists = [];
let currentExplanation = null;

async function api(path, { body, method = body === undefined ? "GET" : "POST" } = {}) {
  const options = { method, credentials: "same-origin" };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() };
    options.body = JSON.stringify(body);
  }
  const result = await fetch(path, options);
  if (result.status === 204) return null;
  const payload = await result.json();
  if (!result.ok) {
    const error = new Error(payload.error || `Request failed (${result.status}).`);
    error.status = result.status;
    throw error;
  }
  return payload;
}

function status(text) {
  byId("status").textContent = text;
}

function handle(target, event, fn) {
  target.addEventListener(event, async (e) => {
    e.preventDefault();
    const control = target.tagName === "FORM" ? target.querySelector("button[type=submit]") : target;
    control.disabled = true;
    try {
      await fn(e);
    } catch (error) {
      status(error.message);
    } finally {
      control.disabled = false;
    }
  });
}

function has(action) {
  return permissions.has(action);
}

function cutoff() {
  return byId("cutoff").value;
}

function selectedWatch() {
  const id = byId("watchlist").value;
  if (!id) throw new Error("Choose a watchlist first.");
  return `${base}/watchlists/${encodeURIComponent(id)}`;
}

async function runJob(path, payload) {
  status("Queued for the filing worker…");
  const ticket = await api(path, { body: payload });
  for (let n = 0; n < 240; n += 1) {
    const job = await api(`${base}/jobs/${ticket.job_id}`);
    if (job.status === "COMPLETED") {
      status("Ready.");
      return job;
    }
    if (job.status === "FAILED") throw new Error(job.error_text || "The job failed.");
    if (job.status === "RUNNING") status("Processing filing evidence…");
    await wait(1000);
  }
  throw new Error(`Job ${ticket.job_id} is still running. Reload the workspace to check saved results.`);
}

function selectOptions(select, options, valueKey, labelKey) {
  const previous = select.value;
  select.replaceChildren(...options.map((entry) => new Option(entry[labelKey], entry[valueKey])));
  if (options.some((entry) => entry[valueKey] === previous)) select.value = previous;
}

function updateIssuerOptions() {
  currentExplanation = null;
  byId("grid-export").hidden = true;
  byId("grid").replaceChildren();
  byId("explanation").replaceChildren();
  const selected = watchlists.find((wl) => wl.watchlist_id === byId("watchlist").value);
  selectOptions(byId("explain").elements.issuer, selected?.issuers || [], "ticker", "company");
}

async function loadLists() {
  watchlists = await api(`${base}/watchlists`);
  selectOptions(byId("watchlist"), watchlists, "watchlist_id", "name");
  updateIssuerOptions();
}

async function loadBriefs() {
  selectOptions(byId("brief"), await api(`${base}/briefs`), "brief_id", "title");
}

async function loadAlerts() {
  const rows = await api(`${base}/alerts`);
  byId("alerts").replaceChildren(...rows.map((r) => node("li",
    [r.ticker, r.reason, r.accession || r.title].filter(Boolean).join(" · "))));
}

function table(labels) {
  const output = document.createElement("table");
  const header = output.createTHead().insertRow();
  for (const label of labels) header.append(node("th", label));
  return [output, output.createTBody()];
}

function openSource(row) {
  const locator = row.locator || row.row_label || row.section_path || row.section || "Filing evidence";
  const link = node("a", locator);
  const raw = row.official_url || row.url;
  if (raw) {
    const url = new URL(raw);
    if (url.protocol === "https:" && ["www.sec.gov", "data.sec.gov"].includes(url.hostname)) {
      if (!url.hash && row.quoted_span) url.hash = `:~:text=${encodeURIComponent(row.quoted_span.slice(0, 100))}`;
      link.href = url.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
  }
  return link;
}

function showGrid(result) {
  const [out, body] = table(["Issuer", "Fiscal period", "KPI", "Result", "Evidence"]);
  const sources = new Map(result.sources.map((s) => [s.id, s]));
  for (const cell of result.cells) {
    const row = body.insertRow();
    [
      cell.ticker || cell.issuer_query,
      cell.fiscal_period || "Unavailable",
      cell.metric_id.replaceAll("_", " "),
      cell.display_value || cell.reason || cell.status,
    ].forEach((text) => row.insertCell().textContent = text);
    const actions = row.insertCell();
    for (const id of cell.source_ids || []) {
      if (sources.has(id)) actions.append(openSource(sources.get(id)), document.createElement("br"));
    }
    if (has("grid:run") && cell.status === "verified" && ["gross_margin", "operating_margin"].includes(cell.metric_id)) {
      const shortcut = node("button", "Explain change");
      shortcut.type = "button";
      handle(shortcut, "click", async () => {
        const form = byId("explain");
        form.elements.issuer.value = cell.ticker;
        form.elements.metric_id.value = cell.metric_id;
        form.elements.segment_scope.value = "consolidated";
        form.elements.period_label.value = cell.fiscal_period;
        form.scrollIntoView({ block: "center" });
        form.requestSubmit();
      });
      actions.append(shortcut);
    }
  }
  byId("grid").replaceChildren(out);
  byId("grid-export").href = `${selectedWatch()}/grid.xlsx?knowledge_as_of=${encodeURIComponent(cutoff())}`;
  byId("grid-export").hidden = false;
}

function showExplanation(result) {
  const target = byId("explanation");
  const statement = node("p", result.summary || result.reason || result.status);
  target.replaceChildren(statement);
  if (result.net_change_bp == null) return;
  const chart = node("div");
  chart.className = "waterfall";
  chart.setAttribute("aria-label", "Signed contributions to the margin change");
  const [out, body] = table(["Management driver", "Contribution", "Filing evidence"]);
  let at = 0;
  const steps = result.drivers.filter((d) => d.impact_bp != null).map((d) => {
    const from = at;
    at += d.impact_bp;
    return { name: d.driver, from, to: at, impact: d.impact_bp, source: d };
  });
  if (result.residual_bp && steps.length) {
    steps.push({ name: "Unexplained residual", from: at, to: at + result.residual_bp, impact: result.residual_bp });
  }
  const min = Math.min(0, result.net_change_bp, ...steps.flatMap((step) => [step.from, step.to]));
  const span = Math.max(1, Math.max(0, result.net_change_bp, ...steps.flatMap((step) => [step.from, step.to])) - min);
  for (const step of steps) {
    const row = node("div");
    row.className = "waterfall-row";
    const track = node("span");
    track.className = "bar-track";
    const bar = step.source ? openSource(step.source) : node("span");
    bar.textContent = "";
    bar.className = `bar${step.impact < 0 ? " adverse" : ""}`;
    bar.setAttribute("aria-label", `${step.name}: ${signed(step.impact)}`);
    bar.style.left = `${100 * (Math.min(step.from, step.to) - min) / span}%`;
    bar.style.width = `${Math.max(1, 100 * Math.abs(step.impact) / span)}%`;
    track.append(bar);
    row.append(node("span", step.name), track, node("strong", signed(step.impact)));
    chart.append(row);
  }
  for (const d of result.drivers) {
    const row = body.insertRow();
    row.insertCell().textContent = d.driver;
    row.insertCell().textContent = signed(d.impact_bp);
    row.insertCell().append(openSource(d));
  }
  if (result.primary_evidence) target.append(openSource(result.primary_evidence));
  const layout = node("div");
  layout.className = "bridge";
  layout.append(chart, out);
  target.append(layout);
}

async function showBrief() {
  const id = byId("brief").value;
  if (!id) throw new Error("Choose a brief first.");
  const path = `${base}/briefs/${encodeURIComponent(id)}`;
  const brief = await api(path);
  const rev = brief.active_revision;
  const panel = byId("brief-content");
  panel.replaceChildren(node("h3", brief.title), node("p", `${rev.status} · Revision ${rev.revision_number}`));
  if (brief.approved_revision_id) {
    for (const [kind, label] of [["xlsx", "Download approved workbook"], ["html", "Print approved brief"]]) {
      const link = node("a", label);
      link.href = `${path}/export/${kind}?revision=approved`;
      panel.append(link, document.createElement("br"));
    }
  }
  if (has("brief:approve") && rev.status === "DRAFT" && rev.recheck.passed) {
    const approve = node("button", "Approve revision");
    handle(approve, "click", async () => {
      await api(`${path}/revisions/${encodeURIComponent(rev.revision_id)}/approve`, {
        body: { evidence_fingerprint: rev.evidence_fingerprint },
      });
      await showBrief();
      await loadAlerts();
    });
    panel.append(approve);
  }
  for (const item of rev.sentences) {
    const paragraph = node("p", item.text);
    for (const id of item.evidence_links || []) {
      const check = node("button", "Open source");
      handle(check, "click", async () => {
        const result = await api(`${path}/evidence/${encodeURIComponent(id)}`);
        check.replaceWith(...result.sources.map(openSource));
      });
      paragraph.append(" ", check);
    }
    if (has("brief:edit_draft")) {
      const edit = node("button", "Edit sentence");
      edit.type = "button";
      handle(edit, "click", async () => {
        const value = node("textarea");
        value.setAttribute("aria-label", "Edited sentence");
        value.value = item.text;
        const save = node("button", "Save revision");
        handle(save, "click", async () => {
          const result = await api(`${path}/revisions`, {
            body: { base_revision: rev.revision_id, edits: [{ sentence_id: item.sentence_id, text: value.value }] },
          });
          await showBrief();
          if (!result.recheck.passed) status("The edited claim did not pass evidence verification.");
        });
        paragraph.replaceChildren(value, save);
        value.focus();
      });
      paragraph.append(" ", edit);
    }
    panel.append(paragraph);
  }
}

async function start() {
  const session = await api("/api/v1/session");
  base = `/api/v1/workspaces/${encodeURIComponent(session.workspace)}`;
  permissions = new Set(session.permissions);
  byId("sign-in").hidden = true;
  byId("sign-out").hidden = false;
  byId("workspace").hidden = false;
  byId("cutoff").value = session.knowledge_as_of;
  byId("create-watchlist").hidden = !has("watchlist:write");
  byId("poll").hidden = !has("watchlist:write");
  byId("refresh-grid").hidden = !has("grid:run");
  byId("explain").hidden = !has("grid:run");
  byId("create-brief").hidden = !has("brief:create_draft");
  status(`${session.email} · ${session.role}`);
  await Promise.all([loadLists(), loadBriefs(), loadAlerts()]);
}

byId("watchlist").addEventListener("change", updateIssuerOptions);
byId("cutoff").addEventListener("change", updateIssuerOptions);
handle(byId("sign-out"), "click", async () => {
  await api("/auth/logout", { method: "POST" });
  location.reload();
});
handle(byId("create-watchlist"), "submit", async () => {
  const data = Object.fromEntries(new FormData(byId("create-watchlist")));
  const result = await runJob(`${base}/watchlists`, { name: data.name, issuers: data.issuers.split(",").map((v) => v.trim()).filter(Boolean) });
  await loadLists();
  byId("watchlist").value = result.result_json.watchlist_id;
  updateIssuerOptions();
});
handle(byId("load-grid"), "click", async () => showGrid(await api(`${selectedWatch()}/grid?knowledge_as_of=${cutoff()}`)));
handle(byId("refresh-grid"), "click", async () => {
  const job = await runJob(`${selectedWatch()}/grid`, { knowledge_as_of: cutoff() });
  showGrid(job.result_json);
});
handle(byId("poll"), "click", async () => {
  await runJob(`${base}/poll`, { knowledge_as_of: cutoff() });
  await loadAlerts();
});
handle(byId("explain"), "submit", async () => {
  const data = Object.fromEntries(new FormData(byId("explain")));
  const job = await runJob(`${selectedWatch()}/explanations`, {
    ...data, period_label: data.period_label.trim() || null, knowledge_as_of: cutoff(),
  });
  currentExplanation = job.result_json.status === "VERIFIED" ? job.job_id : null;
  showExplanation(job.result_json);
});
handle(byId("create-brief"), "submit", async () => {
  const title = byId("create-brief").elements.title.value;
  const result = await runJob(`${selectedWatch()}/briefs`, {
    title, knowledge_as_of: cutoff(), explanation_job_id: currentExplanation,
  });
  await loadBriefs();
  byId("brief").value = result.result_json.brief_id;
  await showBrief();
});
handle(byId("open-brief"), "click", showBrief);
start().catch((error) => status(error.status === 401 ? "Sign in with your workspace account." : error.message));
