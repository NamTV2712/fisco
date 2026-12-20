"use strict";

const byId = (id) => document.getElementById(id);
const node = (tag, text = "") => Object.assign(document.createElement(tag), { textContent: text });
const signed = (value) => value == null ? "Undisclosed" : `${value > 0 ? "+" : ""}${value} bp`;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let base;
let permissions;
let watchlists = [];
let currentExplanation = null;
let lastScenarioInput = null;

const I18N = {
  en: {
    sourcePin: "Optional report ID", reuse: "Ask about this report", feedback: "Rate this answer",
    helpful: "Helpful", wrong_value: "Incorrect value", wrong_source: "Wrong source", incomplete: "Incomplete",
    saved: "Feedback saved", insufficient: "Insufficient evidence. Check the issuer, filing and reporting period.",
    research: "Filing research", question: "Financial question", ask: "Ask", market: "Market", basis: "Reporting basis",
    subtitle: "Peer research",
    language: "Language",
    trendsTitle: "Quarterly peer trends",
    scenarioTitle: "Editable operating-margin scenario",
    issuer: "Issuer",
    revGrowth: "Revenue growth (%)",
    costGrowth: "Operating cost growth (%)",
    runScenario: "Model scenario",
    exportScenario: "Export scenario Excel",
    alertsTitle: "Filing and approval alerts",
    timelineTitle: "Filing-event timeline",
    medianLabel: "Comparable-peer median",
    medianSuppressed: "Peer median suppressed",
    whyThisNumber: "Why this number?",
  },
  vi: {
    sourcePin: "M\u00e3 b\u00e1o c\u00e1o (tu\u1ef3 ch\u1ecdn)", reuse: "H\u1ecfi ti\u1ebfp v\u1ec1 b\u00e1o c\u00e1o n\u00e0y",
    feedback: "\u0110\u00e1nh gi\u00e1 c\u00e2u tr\u1ea3 l\u1eddi", helpful: "H\u1eefu \u00edch", wrong_value: "Sai s\u1ed1 li\u1ec7u",
    wrong_source: "Sai ngu\u1ed3n", incomplete: "Thi\u1ebfu th\u00f4ng tin", saved: "\u0110\u00e3 l\u01b0u ph\u1ea3n h\u1ed3i",
    insufficient: "Ch\u01b0a \u0111\u1ee7 b\u1eb1ng ch\u1ee9ng. Ki\u1ec3m tra doanh nghi\u1ec7p, b\u00e1o c\u00e1o v\u00e0 k\u1ef3.",
    research: "Tra cứu báo cáo", question: "Câu hỏi tài chính", ask: "Tra cứu",
    market: "Thị trường", basis: "Phạm vi báo cáo",
    subtitle: "Phân tích doanh nghiệp cùng ngành",
    language: "Ngôn ngữ",
    trendsTitle: "Xu hướng quý nhóm doanh nghiệp",
    scenarioTitle: "Kịch bản biên lợi nhuận hoạt động",
    issuer: "Doanh nghiệp",
    revGrowth: "Tăng trưởng doanh thu (%)",
    costGrowth: "Tăng trưởng chi phí hoạt động (%)",
    runScenario: "Chạy kịch bản",
    exportScenario: "Xuất Excel kịch bản",
    alertsTitle: "Cảnh báo hồ sơ & phê duyệt",
    timelineTitle: "Dòng thời gian sự kiện công bố",
    medianLabel: "Trung vị nhóm so sánh",
    medianSuppressed: "Ẩn trung vị nhóm",
    whyThisNumber: "Vì sao ra số này?",
  },
};

function applyLanguage(lang) {
  const dict = I18N[lang] || I18N.en;
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.getAttribute("data-i18n");
    if (dict[key]) el.textContent = dict[key];
  });
}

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
  byId("trends-wrap").hidden = true;
  byId("trends-chart").replaceChildren();
  byId("scenario-output").replaceChildren();
  byId("scenario-export").hidden = true;
  const selected = watchlists.find((wl) => wl.watchlist_id === byId("watchlist").value);
  selectOptions(byId("explain").elements.issuer, selected?.issuers || [], "ticker", "company");
  selectOptions(byId("scenario-form").elements.issuer, selected?.issuers || [], "ticker", "company");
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
  const lang = byId("lang-select")?.value || "en";
  const dict = I18N[lang] || I18N.en;
  const whyBox = node("div");
  whyBox.className = "why-number-panel";
  const showWhy = (rec) => {
    if (!rec) return;
    whyBox.replaceChildren();
    whyBox.append(node("h4", `${dict.whyThisNumber} — ${rec.ticker || ""} ${rec.metric_id || ""} (${rec.fiscal_period || ""})`));
    const defText = lang === "vi" ? (rec.definition_vi || rec.definition_en) : (rec.definition_en || rec.definition_vi);
    if (defText) whyBox.append(node("p", defText));
    const meta = [
      rec.formula_expression ? `Formula: ${rec.formula_expression}` : null,
      rec.formula_version ? `v=${rec.formula_version}` : null,
      rec.formula_variant ? `variant=${rec.formula_variant}` : null,
      rec.filing_date ? `filed=${rec.filing_date}` : null,
      lang === "vi" ? rec.original_vs_revised_vi : rec.original_vs_revised_en,
    ].filter(Boolean).join(" · ");
    if (meta) whyBox.append(node("p", meta));
    if ((rec.operands || []).length) {
      const ul = node("ul");
      for (const op of rec.operands) {
        const li = node("li", `${op.metric_id || ""}: ${op.value || ""} ${op.unit || ""} (${op.period_end || ""}) · ${op.form || ""} ${op.accession || ""} `);
        if (op.url) li.append(openSource(op));
        ul.append(li);
      }
      whyBox.append(ul);
    }
  };
  const whyMap = result.chart_spec?.why_this_number || {};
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
    if (cell.status === "verified" && whyMap[cell.cell_id]) {
      const whyBtn = node("button", dict.whyThisNumber);
      whyBtn.type = "button";
      whyBtn.addEventListener("click", () => showWhy(whyMap[cell.cell_id]));
      actions.append(whyBtn, document.createTextNode(" "));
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
  byId("grid").replaceChildren(out, whyBox);
  byId("grid-export").href = `${selectedWatch()}/grid.xlsx?knowledge_as_of=${encodeURIComponent(cutoff())}`;
  byId("grid-export").hidden = false;
  loadTrends().catch(() => {});
  loadTimeline().catch(() => {});
}

async function loadTrends() {
  const trends = await api(`${selectedWatch()}/trends?knowledge_as_of=${encodeURIComponent(cutoff())}`);
  const wrap = byId("trends-wrap");
  const container = byId("trends-chart");
  container.replaceChildren();
  const periods = trends.periods || [];
  if (!periods.length) {
    wrap.hidden = true;
    return;
  }
  const palette = ["#164e68", "#b45309", "#15803d", "#7c3aed", "#be123c"];
  const lang = byId("lang-select")?.value || "en";
  const dict = I18N[lang] || I18N.en;
  const medianText = dict.medianLabel;
  const specSource = trends.chart_spec?.trends || trends.metrics || {};
  for (const metricId of ["yoy_revenue_growth", "operating_margin"]) {
    const spec = specSource[metricId];
    if (!spec) continue;
    const card = node("div");
    card.className = "trend-card";
    card.append(node("strong", metricId.replaceAll("_", " ")));
    const allVals = [];
    for (const iss of spec.issuers || []) {
      for (const pt of iss.points || []) if (!pt.gap && pt.value != null) allVals.push(pt.value * 100);
    }
    for (const m of spec.comparable_peer_median || []) {
      if (!m.gap && !m.suppressed && m.median != null) allVals.push(m.median * 100);
    }
    if (!allVals.length) {
      card.append(node("p", "No verified observations yet."));
      container.append(card);
      continue;
    }
    const minY = Math.min(...allVals) - 2;
    const maxY = Math.max(...allVals) + 2;
    const spanY = Math.max(1, maxY - minY);
    const W = 420;
    const H = 160;
    const padX = 28;
    const padY = 16;
    const xAt = (idx) => periods.length <= 1 ? W / 2 : padX + (idx * (W - 2 * padX)) / (periods.length - 1);
    const yAt = (pct) => H - padY - ((pct - minY) * (H - 2 * padY)) / spanY;
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("class", "trend-svg");
    // Draw comparable-peer median dashed line (ONLY when NOT gap AND NOT suppressed!)
    let medD = "";
    (spec.comparable_peer_median || []).forEach((m, idx) => {
      if (m.gap || m.suppressed || m.median == null) return;
      const prev = idx > 0 ? spec.comparable_peer_median[idx - 1] : null;
      const prevGap = !prev || prev.gap || prev.suppressed || prev.median == null;
      medD += `${prevGap ? "M" : "L"}${xAt(idx).toFixed(1)},${yAt(m.median * 100).toFixed(1)} `;
    });
    if (medD) {
      const medPath = document.createElementNS(svgNS, "path");
      medPath.setAttribute("d", medD.trim());
      medPath.setAttribute("fill", "none");
      medPath.setAttribute("stroke", "#475569");
      medPath.setAttribute("stroke-width", "1.8");
      medPath.setAttribute("stroke-dasharray", "4 3");
      svg.append(medPath);
    }
    const legend = node("div");
    legend.className = "trend-legend";
    const latestMed = [...(spec.comparable_peer_median || [])].reverse().find((m) => !m.gap && !m.suppressed && m.median != null);
    if (latestMed) {
      legend.append(node("span", `${medianText}: ${latestMed.display_median} (n=${latestMed.comparable_peer_count || latestMed.peer_count})`));
    } else if (spec.median_suppressed_in_some_periods) {
      legend.append(node("span", `${dict.medianSuppressed}: ${(spec.suppression_reasons || []).join(", ")}`));
    }
    (spec.issuers || []).forEach((iss, sIdx) => {
      const color = palette[sIdx % palette.length];
      let d = "";
      (iss.points || []).forEach((pt, idx) => {
        if (pt.gap || pt.value == null) return;
        const prevGap = idx === 0 || iss.points[idx - 1].gap;
        d += `${prevGap ? "M" : "L"}${xAt(idx).toFixed(1)},${yAt(pt.value * 100).toFixed(1)} `;
      });
      if (d) {
        const path = document.createElementNS(svgNS, "path");
        path.setAttribute("d", d.trim());
        path.setAttribute("fill", "none");
        path.setAttribute("stroke", color);
        path.setAttribute("stroke-width", "2.2");
        svg.append(path);
      }
      (iss.points || []).forEach((pt, idx) => {
        if (pt.gap || pt.value == null) return;
        const circle = document.createElementNS(svgNS, "circle");
        circle.setAttribute("cx", xAt(idx).toFixed(1));
        circle.setAttribute("cy", yAt(pt.value * 100).toFixed(1));
        circle.setAttribute("r", "4");
        circle.setAttribute("fill", color);
        circle.setAttribute("class", "trend-point");
        const title = document.createElementNS(svgNS, "title");
        title.textContent = `${iss.ticker} ${pt.fiscal_period}: ${pt.display_value}`;
        circle.append(title);
        if (pt.primary_source?.url) {
          circle.addEventListener("click", () => {
            const link = openSource(pt.primary_source);
            if (link.href) window.open(link.href, "_blank", "noopener,noreferrer");
          });
        }
        svg.append(circle);
      });
      legend.append(node("span", iss.ticker));
    });
    card.append(svg, legend);
    container.append(card);
  }
  wrap.hidden = false;
}

async function loadTimeline() {
  const res = await api(`${selectedWatch()}/timeline`);
  const list = byId("timeline");
  list.replaceChildren(
    ...(res.events || []).map((ev) => {
      const forms = (ev.sources || []).map((s) => s.form).filter(Boolean).join(" + ");
      const li = node("li", `${ev.ticker || ""} · ${ev.category} · ${ev.period || ""} (${forms || ev.published_at || ""})`);
      const firstSrc = (ev.sources || []).find((s) => s.official_url);
      if (firstSrc) {
        li.append(" ", openSource(firstSrc));
      }
      return li;
    }),
  );
}

function showScenario(result) {
  const out = byId("scenario-output");
  const cards = node("div");
  cards.className = "scenario-summary";
  const items = [
    ["Base period", `${result.issuer} · ${result.base_period}`],
    ["Base revenue (cited)", result.base_revenue_display],
    ["Base operating margin", result.base_operating_margin_display],
    ["Projected revenue", result.projected_revenue_display],
    ["Projected operating margin", result.projected_operating_margin_display],
    ["Margin delta", `${Number(result.margin_delta_bp) > 0 ? "+" : ""}${result.margin_delta_bp} bp`],
  ];
  for (const [label, val] of items) {
    const box = node("div");
    box.className = "scenario-kpi";
    box.append(node("span", label), node("strong", String(val ?? "")));
    cards.append(box);
  }
  const formulaNote = node("p", `Formula: ${result.formulas?.projected_operating_margin || ""} · ${result.formulas?.margin_delta_bp || ""}`);
  formulaNote.className = "muted";
  out.replaceChildren(cards, formulaNote);
  for (const src of result.cited_starting_sources || []) {
    out.append(openSource(src), " ");
  }
  byId("scenario-export").hidden = false;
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
  byId("research").hidden = !has("grid:run");
  byId("refresh-grid").hidden = !has("grid:run");
  byId("explain").hidden = !has("grid:run");
  byId("create-brief").hidden = !has("brief:create_draft");
  status(`${session.email} · ${session.role}`);
  await Promise.all([loadLists(), loadBriefs(), loadAlerts()]);
}

byId("watchlist").addEventListener("change", updateIssuerOptions);
byId("cutoff").addEventListener("change", updateIssuerOptions);
byId("lang-select").addEventListener("change", (e) => applyLanguage(e.target.value));
const themeBtn = byId("theme-toggle");
if (themeBtn) {
  const savedTheme = localStorage.getItem("fisco_pilot_theme") || "light";
  document.documentElement.setAttribute("data-theme", savedTheme);
  themeBtn.textContent = savedTheme === "dark" ? "Light" : "Dark";
  themeBtn.addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("fisco_pilot_theme", next);
    themeBtn.textContent = next === "dark" ? "Light" : "Dark";
  });
}
handle(byId("scenario-form"), "submit", async () => {
  const data = Object.fromEntries(new FormData(byId("scenario-form")));
  const body = {
    issuer: data.issuer,
    revenue_growth_assumption: Number(data.revenue_growth_pct) / 100,
    operating_cost_growth_assumption: Number(data.operating_cost_growth_pct) / 100,
    knowledge_as_of: cutoff(),
  };
  lastScenarioInput = body;
  const result = await api(`${selectedWatch()}/scenarios`, { body });
  showScenario(result);
});
handle(byId("scenario-export"), "click", async () => {
  if (!lastScenarioInput) return;
  const resp = await fetch(`${selectedWatch()}/scenarios.xlsx`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify(lastScenarioInput),
  });
  if (!resp.ok) throw new Error(`Scenario export failed (${resp.status}).`);
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), { href: url, download: "scenario.xlsx" });
  a.click();
  URL.revokeObjectURL(url);
});
const researchForm = byId("research-form");
researchForm.elements.market.addEventListener("change", () => {
  const vn = researchForm.elements.market.value === "VN_HOSE";
  byId("basis-field").hidden = !vn;
  researchForm.elements.selected_source_id.value = "";
  byId("research-result").replaceChildren();
});
handle(researchForm, "submit", async () => {
  const output = byId("research-result");
  output.replaceChildren();
  const { market, question, scope, selected_source_id } = Object.fromEntries(new FormData(researchForm));
  const job = await runJob(`${base}/research/query`, {
    market, question, language: byId("lang-select").value, knowledge_as_of: cutoff(),
    scope: market === "VN_HOSE" && scope ? scope : null,
    selected_source_id: selected_source_id.trim() || null,
  });
  const result = job.result_json;
  if (market !== researchForm.elements.market.value) return;
  const copy = I18N[byId("lang-select").value] || I18N.en;
  output.append(node("strong", result.status), node("p", result.answer || result.reason || copy.insufficient));
  const rating = node("fieldset");
  rating.append(node("legend", copy.feedback));
  for (const category of ["helpful", "wrong_value", "wrong_source", "incomplete"]) {
    const button = node("button", copy[category]);
    button.type = "button";
    button.dataset.feedback = category;
    handle(button, "click", async () => {
      rating.disabled = true;
      try {
        await api(`${base}/research/${job.job_id}/feedback`, { body: { category } });
        rating.replaceChildren(node("span", copy.saved));
      } finally {
        rating.disabled = false;
      }
    });
    rating.append(button);
  }
  output.append(rating);
  const sourcePanels = new Map();
  for (const calc of result.calculations || []) {
    if (calc.status !== "VERIFIED" || !calc.formula) continue;
    const calculation = node("section");
    calculation.append(node("p", [calc.period, calc.formula, "=", calc.result, calc.unit].filter(Boolean).join(" ")));
    for (const operand of calc.inputs || []) {
      if (!operand.source_id) continue;
      const idx = result.sources?.findIndex(s => (s.id || s.source_id) === operand.source_id);
      if (!(idx >= 0)) continue;
      const jump = node("button", `[${idx + 1}] ${operand.value}`);
      jump.type = "button";
      jump.addEventListener("click", () => {
        const destination = sourcePanels.get(idx);
        destination.open = true;
        destination.querySelector("summary").focus();
      });
      calculation.append(jump);
    }
    output.append(calculation);
  }
  for (const [i, source] of (result.sources || []).entries()) {
    const panel = node("details");
    sourcePanels.set(i, panel);
    panel.append(node("summary", [i + 1, source.document || source.source_id || source.accession,
      source.page, source.period].filter(Boolean).join(" / ")));
    panel.addEventListener("toggle", async () => {
      if (!panel.open || panel.childElementCount > 1) return;
      try {
        const evidence = await api(`${base}/research/${job.job_id}/evidence/${i + 1}`);
        const row = evidence.source;
        const pin = market === "VN_HOSE" ? row.source_id : row.accession;
        if (pin) {
          const reuse = node("button", copy.reuse);
          reuse.type = "button";
          reuse.addEventListener("click", () => {
            researchForm.elements.selected_source_id.value = pin;
            researchForm.elements.question.select();
          });
          panel.append(reuse);
        }
        panel.append(node("p", [row.row_label, row.quoted_span || row.value, row.unit, row.scope]
          .filter(v => v != null).join(" ")), openSource(row));
      } catch (error) {
        status(error.message);
      }
    });
    output.append(panel);
  }
});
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
