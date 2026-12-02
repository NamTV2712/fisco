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
const vnReportWrap = byId("vn-report-wrap");
const vnReportSelect = byId("vn-report");
const vnUploadWrap = byId("vn-upload-wrap");
const vnPdfUpload = byId("vn-pdf-upload");
const cutoffWrap = byId("cutoff-wrap");
const knowledgeAsOf = byId("knowledge-as-of");
const marginPolicy = byId("margin-policy");
const challenger = byId("challenger");
const compareBtn = byId("compare-btn");
const explainMarginBtn = byId("explain-margin-btn");
const peerWorkbench = byId("peer-workbench");
const peerIssuersInput = byId("peer-issuers");
const peerKpisSelect = byId("peer-kpis");
const peerChartBtn = byId("peer-chart-btn");
const peerXlsxBtn = byId("peer-xlsx-btn");
const policyNote = byId("policy-note");
const status = byId("status");
const run = byId("run");
const tabs = [...document.querySelectorAll('[role="tab"]')];
let busy = false;
let availableChallengers = new Set();
let liveSecEnabled = false;
const CHART_PALETTE = ["#1f5c3f", "#1d5b82", "#b45309", "#6d28d9", "#9f1239"];
const HISTORY_KEY = "fisco_session_history_v1";
let lastResult = null;
let lastQuestion = "";
let lastPeerGrid = null;
let lastMarginBridge = null;
let lastScenario = null;
let lastResearchContext = null;
let alertRules = [
  { ticker: "*", metric_id: "operating_margin", operator: "<", threshold: 20, threshold_unit: "percent" },
  { ticker: "*", metric_id: "yoy_revenue_growth", operator: "<", threshold: 5, threshold_unit: "percent" },
];

let vnTop50Loaded = false;

async function ensureVnTop50Options() {
  if (vnTop50Loaded || !vnReportSelect) return;
  vnTop50Loaded = true;
  try {
    const resp = await fetch("/api/vn/top50");
    if (!resp.ok) return;
    const data = await resp.json();
    const companies = Array.isArray(data.companies) ? data.companies : [];
    if (!companies.length) return;
    const existingVals = new Set([...vnReportSelect.options].map((o) => o.value));
    const group = document.createElement("optgroup");
    group.label = "Top 50 Việt Nam — BCTC Kiểm toán HOSE (tải theo yêu cầu)";
    for (const co of companies) {
      const filings = Array.isArray(co.filings) ? co.filings : [];
      const preferred = filings.find((f) => f.fiscal_year === 2024) || filings[0];
      if (!preferred || existingVals.has(preferred.source_id)) continue;
      const badge = preferred.cached_locally ? " [đã tải]" : " [HOSE]";
      const opt = node("option", `${co.ticker} · ${co.name} · BCTC ${preferred.fiscal_year}${badge}`);
      opt.value = preferred.source_id;
      group.append(opt);
      existingVals.add(preferred.source_id);
    }
    if (group.children.length > 0) vnReportSelect.append(group);
  } catch (_) {
    vnTop50Loaded = false;
  }
}

function showLiveControls() {
  const isSec = liveSecEnabled && sourceMode.value === "live_sec";
  const isVn = sourceMode.value === "vn_filings";
  cutoffWrap.hidden = !(isSec || isVn);
  byId("margin-policy-wrap").hidden = !isSec;
  explainMarginBtn.hidden = !isSec;
  if (peerWorkbench) peerWorkbench.hidden = !isSec;
  if (vnReportWrap) vnReportWrap.hidden = !isVn;
  if (vnUploadWrap) vnUploadWrap.hidden = !isVn;
  if (isVn) void ensureVnTop50Options();
}

vnPdfUpload?.addEventListener("change", async () => {
  const file = vnPdfUpload.files?.[0];
  if (!file) return;
  try {
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let binary = "";
    for (let i = 0; i < bytes.length; i += 8192) {
      binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
    }
    const stem = file.name.replace(/\.pdf$/i, "").replace(/[^A-Za-z0-9]/g, "").slice(0, 8).toUpperCase() || "UPLOAD";
    const resp = await fetch("/api/vn/upload", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        filename: file.name,
        pdf_base64: btoa(binary),
        issuer: stem,
        period_end: "2024-12-31",
        scope: "consolidated",
      }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.message || "PDF upload failed");
    if (vnReportSelect && data.version?.source_id) {
      const opt = node("option", `${data.version.issuer} · ${file.name} (Uploaded)`);
      opt.value = data.version.source_id;
      vnReportSelect.append(opt);
      vnReportSelect.value = data.version.source_id;
    }
  } catch (err) {
    byId("error").textContent = err instanceof Error ? err.message : "Upload failed.";
    byId("error").hidden = false;
  }
});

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

function renderHighlightedText(container, fullText, needle) {
  const text = String(fullText || "");
  const quote = String(needle || "").trim();
  if (!quote || quote.length < 4) {
    container.textContent = text;
    return;
  }
  const idx = text.toLowerCase().indexOf(quote.toLowerCase());
  if (idx === -1) {
    container.textContent = text;
    return;
  }
  container.replaceChildren(
    document.createTextNode(text.slice(0, idx)),
    node("mark", text.slice(idx, idx + quote.length)),
    document.createTextNode(text.slice(idx + quote.length)),
  );
}

function closeEvidenceDrawer() {
  const drawer = byId("evidence-drawer");
  const backdrop = byId("drawer-backdrop");
  if (drawer) drawer.hidden = true;
  if (backdrop) backdrop.hidden = true;
}

byId("drawer-close")?.addEventListener("click", closeEvidenceDrawer);
byId("drawer-backdrop")?.addEventListener("click", closeEvidenceDrawer);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && byId("evidence-drawer") && !byId("evidence-drawer").hidden) {
    closeEvidenceDrawer();
  }
});

async function openEvidenceDrawer(source) {
  const drawer = byId("evidence-drawer");
  const backdrop = byId("drawer-backdrop");
  const titleEl = byId("drawer-title");
  const bodyEl = byId("drawer-body");
  if (!drawer || !bodyEl || !source) return;
  titleEl.textContent = [source.company || source.ticker || "Filing evidence", source.form, source.period].filter(Boolean).join(" · ");
  bodyEl.replaceChildren();

  const metaParts = [
    source.accession ? `Accession ${source.accession}` : null,
    source.section_path || source.section || null,
    source.page != null ? `Page ${source.page}` : null,
    source.filed ? `Filed ${source.filed}` : null,
    source.content_sha256 ? `SHA-256 ${String(source.content_sha256).slice(0, 18)}…` : null,
  ].filter(Boolean);
  if (metaParts.length) bodyEl.append(node("p", metaParts.join(" · "), "meta"));
  if (source.value) bodyEl.append(node("p", [source.metric || source.metric_id, source.value, source.unit].filter(Boolean).join(" · ")));

  const linkRow = node("div", null, "reference-row");
  const isVn = source.market === "VN" || Boolean(source.crop_image_url || source.local_pdf_url);
  const ext = externalLink(source.official_url || source.url, isVn ? "Mở hồ sơ gốc chính thức ↗" : "Open official SEC filing ↗");
  const pdf = localFilingLink(source.local_pdf_url || source.local_url, isVn ? "Mở trang PDF đầy đủ ↗" : "Open cited PDF page ↗");
  const facts = externalLink(source.facts_url, "Open SEC Company Facts ↗");
  if (ext) linkRow.append(ext);
  if (pdf) linkRow.append(pdf);
  if (facts) linkRow.append(facts);
  if (linkRow.childElementCount) bodyEl.append(linkRow);

  if (source.crop_image_url) {
    const cropWrap = node("div", null, "vn-cell-crop-wrap");
    const img = document.createElement("img");
    img.src = source.crop_image_url;
    img.alt = `Ô nguồn trang ${source.page || ""}`;
    img.style.maxWidth = "100%";
    img.style.border = "1px solid var(--border, #d1d5db)";
    img.style.borderRadius = "6px";
    img.loading = "lazy";
    cropWrap.append(img);
    const caption = [
      source.row_label || null,
      source.column_header ? `Cột: ${source.column_header}` : null,
      source.extraction_method ? `Phương pháp: ${source.extraction_method}` : null,
      Array.isArray(source.bbox) ? `bbox=[${source.bbox.join(", ")}]` : null,
    ].filter(Boolean).join(" · ");
    bodyEl.append(node("h3", "Ảnh cắt ô nguồn trong PDF gốc"), cropWrap);
    if (caption) bodyEl.append(node("p", caption, "meta"));
  }

  const primaryText = source.excerpt || source.quoted_span || "";
  if (primaryText) {
    const pre = node("pre", null, "source-excerpt");
    renderHighlightedText(pre, primaryText, source.quoted_span || source.value || "");
    bodyEl.append(node("h3", "Cited passage"), pre);
  }

  drawer.hidden = false;
  if (backdrop) backdrop.hidden = false;
  byId("drawer-close")?.focus();

  const issuerKey = source.cik || source.ticker || source.company;
  if (liveSecEnabled && source.accession && issuerKey) {
    const liveWrap = node("div", null, "entry-list");
    const loadingMsg = node("p", "Loading surrounding filing blocks from SEC cache…", "meta");
    liveWrap.append(loadingMsg);
    bodyEl.append(node("h3", "Filing context (SEC HTML)"), liveWrap);
    try {
      const resp = await fetch("/api/evidence/read", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          issuer: String(issuerKey),
          accession: String(source.accession),
          query: source.quoted_span || source.metric || source.section || "",
          max_blocks: 6,
          knowledge_as_of: knowledgeAsOf?.value || undefined,
        }),
      });
      if (!resp.ok) throw new Error("Unable to load surrounding SEC blocks.");
      const data = await resp.json();
      liveWrap.replaceChildren();
      const blocks = data.blocks || [];
      if (!blocks.length) {
        liveWrap.append(node("p", "No additional HTML blocks matched this locator.", "muted"));
      } else {
        for (const blk of blocks) {
          const card = node("article", null, "entry");
          if (blk.section_heading) card.append(node("p", blk.section_heading, "meta"));
          const pre = node("pre", null, "source-excerpt");
          renderHighlightedText(pre, blk.text || blk.excerpt || "", source.quoted_span || "");
          card.append(pre);
          liveWrap.append(card);
        }
      }
    } catch {
      loadingMsg.textContent = "Surrounding filing blocks unavailable offline (showing cited excerpt above).";
    }
  }
}

function loadHistory() {
  try {
    const raw = localStorage.getItem(HISTORY_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function writeHistory(items) {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, 25)));
  } catch {
    // ignore storage quota errors
  }
}

function saveHistoryEntry(questionText, result) {
  if (!questionText || !result) return;
  const items = loadHistory();
  const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  const entry = {
    id,
    question: questionText.trim(),
    status: result.status || "VERIFIED",
    answer: String(result.answer || "").slice(0, 2000),
    pinned: false,
    savedAt: new Date().toISOString(),
    result,
  };
  const deduped = items.filter((it) => it.pinned || it.question !== entry.question);
  deduped.unshift(entry);
  writeHistory(deduped);
  renderHistory();
}

function renderHistory() {
  const list = byId("history-list");
  const empty = byId("history-empty");
  if (!list || !empty) return;
  const items = loadHistory();
  items.sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)));
  list.replaceChildren();
  empty.hidden = items.length > 0;
  for (const item of items.slice(0, 12)) {
    const li = node("li", null, `history-item${item.pinned ? " pinned" : ""}`);
    const openBtn = node("button", null, "history-item-btn");
    openBtn.type = "button";
    const qShort = item.question.length > 68 ? `${item.question.slice(0, 65)}…` : item.question;
    openBtn.append(
      node("strong", qShort),
      node("span", `${label(item.status)} · ${new Date(item.savedAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`, "meta"),
    );
    openBtn.addEventListener("click", () => {
      question.value = item.question;
      lastQuestion = item.question;
      if (item.result) {
        byId("welcome").hidden = true;
        byId("comparison").hidden = true;
        render(item.result, []);
      }
    });
    const pinBtn = node("button", item.pinned ? "★" : "☆", `pin-btn${item.pinned ? " active" : ""}`);
    pinBtn.type = "button";
    pinBtn.title = item.pinned ? "Unpin item" : "Pin item";
    pinBtn.setAttribute("aria-label", pinBtn.title);
    pinBtn.addEventListener("click", () => {
      const updated = loadHistory().map((x) => (x.id === item.id ? { ...x, pinned: !x.pinned } : x));
      writeHistory(updated);
      renderHistory();
    });
    li.append(openBtn, pinBtn);
    list.append(li);
  }
}

byId("clear-history-btn")?.addEventListener("click", () => {
  const pinnedOnly = loadHistory().filter((x) => x.pinned);
  writeHistory(pinnedOnly);
  renderHistory();
});

function extractResearchContext(questionText, result) {
  const isVi = language?.value === "vi" || /[àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]/i.test(questionText || "");
  const cells = result?.cells || [];
  let issuer = "";
  let period = "";
  for (const c of cells) {
    if (!issuer && (c.ticker || c.company || c.issuer_query)) issuer = c.ticker || c.company || c.issuer_query;
    if (!period && c.fiscal_period) period = c.fiscal_period;
  }
  if (!issuer) {
    for (const s of result?.sources || []) {
      if (s.ticker || s.company) {
        issuer = s.ticker || s.company;
        if (!period && s.period) period = s.period;
        break;
      }
    }
  }
  if (!issuer) {
    for (const sc of result?.scopes || []) {
      if (sc.company) {
        issuer = sc.company;
        if (!period && sc.period) period = sc.period;
        break;
      }
    }
  }
  return issuer ? { issuer, period, isVi } : null;
}

function buildAnswerMarkdown(result) {
  const lines = [];
  if (lastQuestion) lines.push(`### ${lastQuestion}`, "");
  lines.push(result.answer || "", "");
  const cited = (result.sources || []).filter((s) => s.citation);
  if (cited.length) {
    lines.push("#### Cited Sources");
    for (const s of cited) {
      const desc = [s.company || s.ticker, s.form, s.period, s.accession, s.section || s.metric].filter(Boolean).join(" · ");
      const url = s.official_url || s.url || "";
      lines.push(`- [Source ${s.citation}] ${desc}${url ? ` (${url})` : ""}`);
    }
  }
  return lines.join("\n");
}

function downloadCsvFile(filename, headers, rows) {
  const esc = (v) => {
    const s = String(v ?? "");
    return /[",\n\r]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
  };
  const csv = "\uFEFF" + [headers.map(esc).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\r\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function exportExecutiveOnePager() {
  const hist = loadHistory();
  const pinned = hist.filter((h) => h.pinned);
  const picked = pinned.length ? pinned : hist.slice(0, 3);
  const summaryItems = picked.map((h) => ({ question: h.question, answer: h.answer, status: h.status }));
  if (!summaryItems.length && lastResult) {
    summaryItems.push({ question: lastQuestion || "Research result", answer: lastResult.answer || "", status: lastResult.status || "" });
  }
  const sources = [];
  if (lastResult?.sources) sources.push(...lastResult.sources);
  const lang = language?.value === "vi" || lastResearchContext?.isVi ? "vi" : "en";
  try {
    const resp = await fetch("/api/export/one-pager", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: lastResearchContext?.issuer
          ? `FiSco Brief — ${lastResearchContext.issuer}`
          : "FiSco Executive Research Brief",
        language: lang,
        summary_items: summaryItems,
        peer_grid: lastPeerGrid,
        margin_bridge: lastMarginBridge,
        scenario: lastScenario,
        sources,
      }),
    });
    if (!resp.ok) throw new Error("Unable to generate Executive One-Pager.");
    const htmlDoc = await resp.text();
    const blob = new Blob([htmlDoc], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    window.open(url, "_blank", "noopener");
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (err) {
    byId("error").textContent = err instanceof Error ? err.message : "Export failed.";
    byId("error").hidden = false;
  }
}

byId("export-one-pager-btn")?.addEventListener("click", exportExecutiveOnePager);

let suggestTimer = null;
async function updateTickerSuggestions(rawInput, renderPeerChips = false) {
  const token = String(rawInput || "").split(",").pop().trim();
  const datalist = byId("ticker-suggestions");
  const chipsWrap = byId("peer-suggest-chips");
  if (!token && !renderPeerChips) return;
  try {
    const resp = await fetch(`/api/issuers/suggest?q=${encodeURIComponent(token)}&limit=8`);
    if (!resp.ok) return;
    const data = await resp.json();
    const items = data.suggestions || [];
    if (datalist) {
      datalist.replaceChildren(
        ...items.map((it) => {
          const opt = document.createElement("option");
          opt.value = it.ticker;
          opt.label = `${it.ticker} — ${it.title}`;
          return opt;
        }),
      );
    }
    if (renderPeerChips && chipsWrap) {
      chipsWrap.replaceChildren();
      if (token.length >= 1) {
        for (const it of items.slice(0, 6)) {
          const chip = node("button", `+ ${it.ticker} (${it.title.slice(0, 22)})`, "chip-btn");
          chip.type = "button";
          chip.addEventListener("click", () => {
            const parts = (peerIssuersInput.value || "").split(",").map((s) => s.trim()).filter(Boolean);
            parts.pop();
            if (!parts.map((p) => p.toUpperCase()).includes(it.ticker)) parts.push(it.ticker);
            peerIssuersInput.value = parts.join(", ");
            chipsWrap.replaceChildren();
            peerIssuersInput.focus();
          });
          chipsWrap.append(chip);
        }
      }
    }
  } catch {
    // ignore suggestion network hiccups
  }
}

function wireAutocompleteInput(inputEl, isMulti = false) {
  if (!inputEl) return;
  inputEl.addEventListener("input", () => {
    clearTimeout(suggestTimer);
    suggestTimer = setTimeout(() => updateTickerSuggestions(inputEl.value, isMulti), 180);
  });
}

wireAutocompleteInput(peerIssuersInput, true);
wireAutocompleteInput(byId("scenario-issuer"), false);
wireAutocompleteInput(byId("forecast-issuer"), false);
wireAutocompleteInput(byId("diff-issuer"), false);

byId("prompt-templates")?.addEventListener("click", (event) => {
  const btn = event.target.closest("[data-template]");
  if (!btn) return;
  question.value = btn.dataset.template;
  question.setCustomValidity("");
  if (btn.dataset.lang && language) language.value = btn.dataset.lang;
  if (btn.dataset.live === "1" && liveSecEnabled && sourceMode) {
    sourceMode.value = "live_sec";
    showLiveControls();
  }
  if (btn.dataset.action === "margin" && liveSecEnabled) {
    runExplainMarginChange();
  } else {
    question.focus();
  }
});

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

  // Verified Decision-Support Brief for Advisory / Open-Ended UNSUPPORTED questions
  if (result.decision_support && result.decision_support.historical_table && (result.decision_support.historical_table.rows || []).length) {
    const ds = result.decision_support;
    const box = node("div", null, "decision-support-panel");
    const isViUi = /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i.test(result.answer || "");
    const disclaimer = node("p", isViUi ? ds.disclaimer_vi : ds.disclaimer_en, "decision-support-disclaimer");
    box.append(disclaimer);

    const tbl = node("table", null, "decision-support-table");
    const thead = node("thead");
    const hrow = node("tr");
    for (const col of ds.historical_table.columns || []) {
      hrow.append(node("th", col));
    }
    thead.append(hrow);
    tbl.append(thead);

    const tbody = node("tbody");
    for (const r of ds.historical_table.rows || []) {
      const tr = node("tr");
      tr.append(node("td", r.ticker || ""));
      tr.append(node("td", r.fiscal_period || ""));
      tr.append(node("td", r.revenue_display || "—"));
      tr.append(node("td", r.operating_margin_display || "—"));
      tr.append(node("td", r.net_income_display || "—"));
      tr.append(node("td", r.free_cash_flow_display || "—"));
      const filingTd = node("td");
      if (r.url) {
        const a = node("a", `${r.form || "10-K"} (${r.filing_date || ""})`);
        a.href = r.url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        filingTd.append(a);
      } else {
        filingTd.textContent = `${r.form || "10-K"} (${r.filing_date || ""})`;
      }
      tr.append(filingTd);
      tbody.append(tr);
    }
    tbl.append(tbody);
    box.append(tbl);

    if ((ds.suggested_questions || []).length) {
      const srow = node("div", null, "followup-row");
      srow.append(node("span", isViUi ? "Gợi ý hỏi tiếp:" : "Suggested next questions:", "followup-label"));
      for (const s of ds.suggested_questions) {
        const chip = node("button", s.label || s.question, "chip-btn");
        chip.type = "button";
        chip.addEventListener("click", () => {
          question.value = s.question;
          form.requestSubmit();
        });
        srow.append(chip);
      }
      box.append(srow);
    }
    panel.append(box);
  }

  // Group 1 Answer Toolbar: Copy Markdown, Download CSV, Executive One-Pager
  const toolbar = node("div", null, "answer-toolbar");
  const copyBtn = node("button", "Copy Markdown", "chip-btn");
  copyBtn.type = "button";
  copyBtn.addEventListener("click", async () => {
    const md = buildAnswerMarkdown(result);
    try {
      await navigator.clipboard.writeText(md);
      copyBtn.textContent = "Copied!";
      setTimeout(() => { copyBtn.textContent = "Copy Markdown"; }, 1600);
    } catch {
      copyBtn.textContent = "Clipboard unavailable";
    }
  });
  toolbar.append(copyBtn);

  const exportableCells = (result.cells || []).filter((c) => c && c.value != null);
  if (exportableCells.length || (result.calculations || []).length) {
    const csvBtn = node("button", "Download CSV", "chip-btn");
    csvBtn.type = "button";
    csvBtn.addEventListener("click", () => {
      if (exportableCells.length) {
        downloadCsvFile(
          "fisco-research-facts.csv",
          ["Issuer", "Metric", "Period", "Value", "Display", "Unit", "Status"],
          exportableCells.map((c) => [c.ticker || c.company || c.issuer_query, c.metric_id, c.fiscal_period, c.value, c.display_value, c.unit, c.status]),
        );
      } else {
        downloadCsvFile(
          "fisco-calculations.csv",
          ["Operation", "Period", "Formula", "Result", "Unit", "Status"],
          (result.calculations || []).map((c) => [c.operation, c.period, c.formula, c.result, c.unit, c.status]),
        );
      }
    });
    toolbar.append(csvBtn);
  }

  const briefBtn = node("button", "Executive One-Pager", "chip-btn");
  briefBtn.type = "button";
  briefBtn.addEventListener("click", exportExecutiveOnePager);
  toolbar.append(briefBtn);
  panel.append(toolbar);

  // Contextual follow-up chips
  if (lastResearchContext?.issuer) {
    const { issuer, period, isVi } = lastResearchContext;
    const pSuffix = period ? (isVi ? ` kỳ ${period}` : ` in ${period}`) : "";
    const followups = isVi
      ? [
          { label: `Biên lợi nhuận hoạt động (${issuer})?`, q: `Biên lợi nhuận hoạt động của ${issuer}${pSuffix} là bao nhiêu?` },
          { label: `Biên lợi nhuận gộp (${issuer})?`, q: `Biên lợi nhuận gộp của ${issuer}${pSuffix} là bao nhiêu?` },
          { label: `Dòng tiền tự do (FCF)?`, q: `Dòng tiền tự do (free cash flow) của ${issuer}${pSuffix} là bao nhiêu?` },
          { label: `Giải trình biên lợi nhuận`, q: `Tại sao biên lợi nhuận của ${issuer}${pSuffix} thay đổi?`, margin: true },
        ]
      : [
          { label: `Operating margin (${issuer})?`, q: `What was ${issuer}'s operating margin${pSuffix}?` },
          { label: `Gross margin (${issuer})?`, q: `What was ${issuer}'s gross margin${pSuffix}?` },
          { label: `Free cash flow?`, q: `What was ${issuer}'s free cash flow${pSuffix}?` },
          { label: `Explain margin change`, q: `Why did ${issuer} operating margin change${pSuffix}?`, margin: true },
        ];
    const row = node("div", null, "followup-row");
    row.append(node("span", isVi ? "Hỏi tiếp:" : "Follow up:", "followup-label"));
    for (const f of followups) {
      const chip = node("button", f.label, "chip-btn");
      chip.type = "button";
      chip.addEventListener("click", () => {
        question.value = f.q;
        if (f.margin && liveSecEnabled && sourceMode?.value === "live_sec") {
          runExplainMarginChange();
        } else {
          form.requestSubmit();
        }
      });
      row.append(chip);
    }
    panel.append(row);
  }

  renderAnswerCharts(result, sources, panel);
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

function renderMetricBarChartCard({ title, unitLabel, rows, comparabilityNote }) {
  const card = node("article", null, "comp-chart-card");
  const head = node("div", null, "comp-chart-head");
  head.append(node("h3", title));
  if (unitLabel) head.append(node("span", unitLabel, "meta"));
  card.append(head);
  if (comparabilityNote) card.append(node("p", comparabilityNote, "meta"));

  const nums = rows.map((r) => r.numValue);
  const minVal = Math.min(0, ...nums);
  const maxVal = Math.max(0, ...nums);
  const span = Math.max(1e-9, maxVal - minVal);
  const zeroPct = ((0 - minVal) / span) * 100;

  const list = node("div", null, "comp-bar-list");
  rows.forEach((item, idx) => {
    const btn = node("button", null, "comp-bar-row");
    btn.type = "button";
    btn.title = item.tooltip || `${item.label}: ${item.displayValue}`;
    const meta = node("div", null, "comp-bar-meta");
    meta.append(node("span", item.label), node("strong", item.displayValue));
    const track = node("div", null, "comp-bar-track");
    if (minVal < 0 && maxVal > 0) {
      const axis = node("span", null, "comp-zero-axis");
      axis.style.left = `${zeroPct}%`;
      track.append(axis);
    }
    const fill = node("span", null, `comp-bar-fill${item.numValue < 0 ? " negative" : ""}`);
    const valPct = ((item.numValue - minVal) / span) * 100;
    const leftPct = Math.min(zeroPct, valPct);
    const widthPct = Math.max(1.5, Math.abs(valPct - zeroPct));
    fill.style.left = `${leftPct}%`;
    fill.style.width = `${widthPct}%`;
    if (item.numValue >= 0) fill.style.background = item.color || CHART_PALETTE[idx % CHART_PALETTE.length];
    track.append(fill);
    btn.append(meta, track);
    if (item.onClick) btn.addEventListener("click", item.onClick);
    list.append(btn);
  });
  card.append(list);
  return card;
}

function renderAnswerCharts(result, sources, panel) {
  const verifiedCells = (result.cells || []).filter(
    (c) => c && c.status === "verified" && c.value != null && Number.isFinite(Number(c.value)),
  );
  const groups = new Map();
  if (verifiedCells.length >= 2) {
    for (const cell of verifiedCells) {
      const unit = String(cell.unit || "");
      const key = `${cell.metric_id}|${unit}`;
      if (!groups.has(key)) groups.set(key, { metricId: cell.metric_id, unit, items: [] });
      const rawNum = Number(cell.value);
      const isMonetary = !["percent", "pp", "ratio"].includes(unit);
      const numValue = unit === "percent" ? rawNum * 100 : (isMonetary ? rawNum / 1e6 : rawNum);
      const sids = cell.source_ids || [];
      const firstSource = sids.length ? sources.get(sids[0]) : null;
      const ticker = cell.ticker || cell.issuer_query || cell.company || "";
      const periodPart = cell.fiscal_period ? `${cell.fiscal_period}${cell.duration_days ? ` (${cell.duration_days}d)` : ""}` : "";
      groups.get(key).items.push({
        label: [ticker, periodPart].filter(Boolean).join(" · "),
        numValue,
        displayValue: cell.display_value || String(cell.value),
        tooltip: firstSource ? `Click to inspect source: ${firstSource.document || firstSource.accession || ""}` : "",
        onClick: firstSource
          ? () => {
              selectTab("sources");
              const target = byId(`source-${firstSource.id}`);
              target?.focus();
              target?.scrollIntoView({ block: "nearest" });
            }
          : null,
      });
    }
  } else if (Array.isArray(result.calculations)) {
    for (const calc of result.calculations) {
      const inputs = (calc.inputs || []).filter((inp) => inp && Number.isFinite(Number(inp.value)));
      if (inputs.length < 2) continue;
      const units = new Set(inputs.map((inp) => sources.get(inp.source_id)?.unit || ""));
      if (units.size !== 1) continue;
      const unit = [...units][0];
      const key = `calc:${calc.id}`;
      groups.set(key, {
        metricId: `${label(calc.operation)}${calc.period ? ` (${calc.period})` : ""}`,
        unit,
        items: inputs.map((inp, idx) => {
          const src = sources.get(inp.source_id);
          const lbl = [src?.company || `Input ${idx + 1}`, src?.period].filter(Boolean).join(" · ");
          return {
            label: lbl,
            numValue: Number(inp.value),
            displayValue: [unit, Number(inp.value).toLocaleString()].filter(Boolean).join(" "),
            onClick: src
              ? () => {
                  selectTab("sources");
                  const target = byId(`source-${src.id}`);
                  target?.focus();
                  target?.scrollIntoView({ block: "nearest" });
                }
              : null,
          };
        }),
      });
    }
  }

  const eligible = [...groups.values()].filter((g) => g.items.length >= 2);
  if (!eligible.length) return;

  const section = node("div", null, "comp-charts-wrap");
  if (result.comparability_flags?.length) {
    const warnRow = node("div", null, "reference-row");
    for (const fl of result.comparability_flags) warnRow.append(badge(label(fl), "warn"));
    if (result.ranking_suppressed) warnRow.append(badge("Ranking suppressed (non-comparable calendar/basis)", "warn"));
    section.append(warnRow);
  }
  const grid = node("div", null, "comp-charts");
  for (const g of eligible) {
    const unitLabel = g.unit === "percent" ? "%" : (g.unit === "ratio" ? "x" : (g.unit ? `${g.unit} millions` : ""));
    grid.append(
      renderMetricBarChartCard({
        title: label(g.metricId),
        unitLabel,
        rows: g.items,
        comparabilityNote: "Click any bar to jump to its verified filing citation.",
      }),
    );
  }
  section.append(grid);
  panel.append(section);
}

function renderWhyThisNumberPanel(container, records, sourcesById, lang = "en") {
  const isVi = String(lang || "").toLowerCase().startsWith("vi");
  container.replaceChildren();
  const valid = (records || []).filter(Boolean);
  if (!valid.length) {
    container.hidden = true;
    return;
  }
  const panel = node("article", null, "comp-chart-card");
  panel.style.marginTop = "12px";
  const head = node("div", null, "comp-chart-head");
  const titleText = isVi ? "Vì sao ra số này?" : "Why this number?";
  head.append(node("h3", titleText));
  const closeBtn = node("button", isVi ? "Đóng" : "Close", "chip-btn");
  closeBtn.type = "button";
  closeBtn.addEventListener("click", () => {
    container.hidden = true;
    container.replaceChildren();
  });
  head.append(closeBtn);
  panel.append(head);

  for (const rec of valid) {
    const block = node("div", null, "stacked-row");
    block.style.padding = "8px 0";
    block.style.borderTop = "1px solid #e2eae4";
    const periodSpan = rec.period_start && rec.period_end
      ? `${rec.period_start} → ${rec.period_end}`
      : (rec.period_end || "");
    block.append(
      node(
        "p",
        `${rec.ticker || rec.company || ""} · ${label(rec.metric_id || "")} · ${rec.fiscal_period || ""} (${periodSpan}) = ${rec.display_value || rec.value || ""}`,
      ),
    );
    const defText = isVi ? (rec.definition_vi || rec.definition_en) : (rec.definition_en || rec.definition_vi);
    const metaParts = [];
    if (rec.formula_expression) metaParts.push(`${isVi ? "Công thức" : "Formula"}: ${rec.formula_expression}`);
    if (rec.formula_version) metaParts.push(`v=${rec.formula_version}`);
    if (rec.formula_variant) metaParts.push(`${isVi ? "Biến thể" : "Variant"}: ${rec.formula_variant}`);
    if (rec.filing_date) metaParts.push(`${isVi ? "Ngày nộp" : "Filed"}: ${rec.filing_date}`);
    metaParts.push(isVi ? (rec.original_vs_revised_vi || "") : (rec.original_vs_revised_en || ""));
    if (defText) block.append(node("p", defText, "meta"));
    if (metaParts.filter(Boolean).length) block.append(node("p", metaParts.filter(Boolean).join(" · "), "meta"));

    if ((rec.operands || []).length) {
      const list = node("ul", null, "meta");
      list.style.margin = "6px 0 0 18px";
      for (const op of rec.operands) {
        const li = node("li");
        const desc = `${label(op.metric_id || "")}: ${op.value || ""} ${op.unit || ""} (${op.period_start ? `${op.period_start}..` : ""}${op.period_end || ""}) · ${op.form || ""} ${op.accession || ""}${op.filing_date ? ` (${op.filing_date})` : ""}${op.xbrl_concept ? ` [${op.xbrl_concept}]` : ""}`;
        li.append(document.createTextNode(desc + " "));
        const src = sourcesById.get(op.source_id);
        if (src) {
          const btn = node("button", isVi ? "Mở hồ sơ gốc" : "Open filing source", "chip-btn");
          btn.type = "button";
          btn.addEventListener("click", () => openEvidenceDrawer(src));
          li.append(btn);
        }
        list.append(li);
      }
      block.append(list);
    }
    panel.append(block);
  }
  container.append(panel);
  container.hidden = false;
}

function renderPeerGridCharts(gridPayload) {
  lastPeerGrid = gridPayload;
  const section = byId("peer-charts");
  const badges = byId("peer-charts-badges");
  const body = byId("peer-charts-body");
  badges.replaceChildren();
  body.replaceChildren();

  const chartSpec = gridPayload.chart_spec || null;
  const uiLang = (byId("language")?.value || chartSpec?.language || "en");
  const isVi = String(uiLang).toLowerCase().startsWith("vi");

  badges.append(
    badge(label(gridPayload.status || "VERIFIED"), gridPayload.status === "VERIFIED" ? "good" : "warn"),
    badge(`Cutoff ${gridPayload.knowledge_as_of || ""}`),
  );
  if (gridPayload.snapshot_revision) badges.append(badge(`Rev ${gridPayload.snapshot_revision}`));
  for (const fl of gridPayload.comparability_flags || []) badges.append(badge(label(fl), "warn"));
  if (gridPayload.ranking_suppressed) badges.append(badge("Ranking suppressed", "warn"));
  const briefBtn = node("button", "Executive One-Pager", "chip-btn");
  briefBtn.type = "button";
  briefBtn.addEventListener("click", exportExecutiveOnePager);
  badges.append(briefBtn);

  const sourcesById = new Map((gridPayload.sources || []).map((s) => [s.id, s]));
  const whyMap = (chartSpec && chartSpec.why_this_number) || {};
  const whySlot = node("div", null, "why-number-slot");
  whySlot.hidden = true;

  const inspectCells = (cellIds, fallbackSource = null) => {
    const recs = (cellIds || []).map((cid) => whyMap[cid]).filter(Boolean);
    if (recs.length) {
      renderWhyThisNumberPanel(whySlot, recs, sourcesById, uiLang);
      whySlot.scrollIntoView({ behavior: "smooth", block: "nearest" });
      return;
    }
    if (fallbackSource) openEvidenceDrawer(fallbackSource);
  };

  // 1. Multi-quarter SVG trend charts (driven by backend chart_spec: multi-line for 1-5 peers, small-multiples for 6-10)
  const trendEntries = chartSpec && chartSpec.trends
    ? Object.entries(chartSpec.trends).filter(([m]) => ["yoy_revenue_growth", "operating_margin", "gross_margin", "free_cash_flow", "quick_ratio"].includes(m))
    : Object.entries((gridPayload.trends && gridPayload.trends.metrics) || {});

  if (trendEntries.length) {
    const trendGrid = node("div", null, "comp-charts");
    const svgNS = "http://www.w3.org/2000/svg";

    for (const [metricId, spec] of trendEntries) {
      const periods = (spec.periods || gridPayload.trends?.periods || []).map((p) => (typeof p === "string" ? p : p.fiscal_period));
      if (!periods.length) continue;
      const isPercent = spec.unit === "percent" || ["yoy_revenue_growth", "operating_margin", "gross_margin"].includes(metricId);
      const isMonetary = !isPercent && spec.unit !== "ratio" && spec.unit !== "pp";
      const scaleVal = (v) => (isPercent ? v * 100 : (isMonetary ? v / 1e6 : v));
      const unitSuffix = isPercent ? "%" : (spec.unit === "ratio" ? "x" : (isMonetary ? "M" : ""));

      const card = node("article", null, "comp-chart-card");
      const head = node("div", null, "comp-chart-head");
      const layoutTag = spec.layout === "small_multiples" ? "small multiples · same scale" : "quarterly trend";
      head.append(node("h3", `${label(metricId)} (${layoutTag})`), node("span", unitSuffix || (spec.unit || ""), "meta"));
      card.append(head);

      const allVals = [];
      for (const iss of spec.issuers || []) {
        for (const pt of iss.points || []) if (!pt.gap && pt.value != null) allVals.push(scaleVal(pt.value));
      }
      for (const m of spec.comparable_peer_median || []) {
        if (!m.gap && !m.suppressed && m.median != null) allVals.push(scaleVal(m.median));
      }
      if (!allVals.length) {
        card.append(node("p", "No verified quarterly observations for this KPI.", "muted"));
        trendGrid.append(card);
        continue;
      }
      const padMargin = isPercent ? 2 : Math.max(0.1, (Math.max(...allVals) - Math.min(...allVals)) * 0.1);
      const minY = Math.min(...allVals) - padMargin;
      const maxY = Math.max(...allVals) + padMargin;
      const spanY = Math.max(1e-6, maxY - minY);

      if (spec.layout === "small_multiples") {
        // 6-10 issuers: same-scale small-multiples facets + company filter
        const facetWrap = node("div", null, "comp-charts");
        (spec.issuers || []).forEach((iss, sIdx) => {
          const color = CHART_PALETTE[sIdx % CHART_PALETTE.length];
          const fCard = node("div", null, "stacked-row");
          fCard.append(node("strong", `${iss.ticker} · ${iss.company || ""}`));
          const W = 220;
          const H = 100;
          const padX = 24;
          const padY = 12;
          const xAt = (idx) => periods.length <= 1 ? W / 2 : padX + (idx * (W - 2 * padX)) / (periods.length - 1);
          const yAt = (v) => H - padY - ((v - minY) * (H - 2 * padY)) / spanY;
          const svg = document.createElementNS(svgNS, "svg");
          svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
          svg.setAttribute("class", "trend-svg");
          let d = "";
          (iss.points || []).forEach((pt, idx) => {
            if (pt.gap || pt.value == null) return;
            const prevGap = idx === 0 || iss.points[idx - 1].gap;
            d += `${prevGap ? "M" : "L"}${xAt(idx).toFixed(1)},${yAt(scaleVal(pt.value)).toFixed(1)} `;
          });
          if (d) {
            const p = document.createElementNS(svgNS, "path");
            p.setAttribute("d", d.trim());
            p.setAttribute("fill", "none");
            p.setAttribute("stroke", color);
            p.setAttribute("stroke-width", "2");
            svg.append(p);
          }
          (iss.points || []).forEach((pt, idx) => {
            if (pt.gap || pt.value == null) return;
            const circle = document.createElementNS(svgNS, "circle");
            circle.setAttribute("cx", xAt(idx).toFixed(1));
            circle.setAttribute("cy", yAt(scaleVal(pt.value)).toFixed(1));
            circle.setAttribute("r", "3.6");
            circle.setAttribute("fill", color);
            circle.setAttribute("class", "trend-point");
            const tip = document.createElementNS(svgNS, "title");
            tip.textContent = `${iss.ticker} · ${pt.fiscal_period} (${pt.period_end || ""}): ${pt.display_value}`;
            circle.append(tip);
            circle.addEventListener("click", () => inspectCells([pt.cell_id], pt.primary_source || sourcesById.get((pt.source_ids || [])[0])));
            svg.append(circle);
          });
          fCard.append(svg);
          facetWrap.append(fCard);
        });
        card.append(facetWrap);
      } else {
        const W = 460;
        const H = 180;
        const padX = 36;
        const padY = 20;
        const xAt = (idx) => periods.length <= 1 ? W / 2 : padX + (idx * (W - 2 * padX)) / (periods.length - 1);
        const yAt = (v) => H - padY - ((v - minY) * (H - 2 * padY)) / spanY;
        const svg = document.createElementNS(svgNS, "svg");
        svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
        svg.setAttribute("class", "trend-svg");
        svg.setAttribute("role", "img");
        svg.setAttribute("aria-label", `${label(metricId)} peer trend chart`);

        for (const tickVal of [maxY, (maxY + minY) / 2, minY]) {
          const y = yAt(tickVal);
          const gridLine = document.createElementNS(svgNS, "line");
          gridLine.setAttribute("x1", String(padX));
          gridLine.setAttribute("x2", String(W - padX));
          gridLine.setAttribute("y1", y.toFixed(1));
          gridLine.setAttribute("y2", y.toFixed(1));
          gridLine.setAttribute("stroke", "#e2eae4");
          gridLine.setAttribute("stroke-width", "1");
          svg.append(gridLine);
          const txt = document.createElementNS(svgNS, "text");
          txt.setAttribute("x", "2");
          txt.setAttribute("y", (y + 3).toFixed(1));
          txt.setAttribute("class", "trend-axis-label");
          txt.textContent = `${tickVal.toFixed(isPercent ? 0 : 1)}${unitSuffix}`;
          svg.append(txt);
        }
        for (const idx of [0, periods.length - 1]) {
          if (idx < 0 || !periods[idx]) continue;
          const lbl = document.createElementNS(svgNS, "text");
          lbl.setAttribute("x", xAt(idx).toFixed(1));
          lbl.setAttribute("y", String(H - 3));
          lbl.setAttribute("text-anchor", idx === 0 ? "start" : "end");
          lbl.setAttribute("class", "trend-axis-label");
          lbl.textContent = periods[idx];
          svg.append(lbl);
        }

        // Comparable-peer median dashed line — ONLY when NOT gap AND NOT suppressed!
        let medD = "";
        (spec.comparable_peer_median || []).forEach((m, idx) => {
          if (m.gap || m.suppressed || m.median == null) return;
          const prev = idx > 0 ? spec.comparable_peer_median[idx - 1] : null;
          const prevGap = !prev || prev.gap || prev.suppressed || prev.median == null;
          medD += `${prevGap ? "M" : "L"}${xAt(idx).toFixed(1)},${yAt(scaleVal(m.median)).toFixed(1)} `;
        });
        if (medD) {
          const medPath = document.createElementNS(svgNS, "path");
          medPath.setAttribute("d", medD.trim());
          medPath.setAttribute("fill", "none");
          medPath.setAttribute("stroke", "#52635b");
          medPath.setAttribute("stroke-width", "1.6");
          medPath.setAttribute("stroke-dasharray", "4 3");
          svg.append(medPath);
        }

        const legend = node("div", null, "trend-legend");
        (spec.issuers || []).forEach((iss, sIdx) => {
          const color = CHART_PALETTE[sIdx % CHART_PALETTE.length];
          let d = "";
          (iss.points || []).forEach((pt, idx) => {
            if (pt.gap || pt.value == null) return;
            const prevGap = idx === 0 || iss.points[idx - 1].gap;
            d += `${prevGap ? "M" : "L"}${xAt(idx).toFixed(1)},${yAt(scaleVal(pt.value)).toFixed(1)} `;
          });
          if (d) {
            const path = document.createElementNS(svgNS, "path");
            path.setAttribute("d", d.trim());
            path.setAttribute("fill", "none");
            path.setAttribute("stroke", color);
            path.setAttribute("stroke-width", "2.3");
            svg.append(path);
          }
          (iss.points || []).forEach((pt, idx) => {
            if (pt.gap || pt.value == null) return;
            const circle = document.createElementNS(svgNS, "circle");
            circle.setAttribute("cx", xAt(idx).toFixed(1));
            circle.setAttribute("cy", yAt(scaleVal(pt.value)).toFixed(1));
            circle.setAttribute("r", "4.2");
            circle.setAttribute("fill", color);
            circle.setAttribute("class", "trend-point");
            const tip = document.createElementNS(svgNS, "title");
            tip.textContent = `${iss.ticker} · ${pt.fiscal_period} (${pt.period_end || ""}): ${pt.display_value} (${isVi ? "bấm để xem Vì sao ra số này?" : "click for Why this number?"})`;
            circle.append(tip);
            circle.addEventListener("click", () => inspectCells([pt.cell_id], pt.primary_source || sourcesById.get((pt.source_ids || [])[0])));
            svg.append(circle);
          });
          const item = node("span", null, "trend-legend-item");
          const sw = node("span", null, "trend-swatch");
          sw.style.background = color;
          item.append(sw, document.createTextNode(iss.ticker));
          legend.append(item);
        });

        const latestMed = [...(spec.comparable_peer_median || [])].reverse().find((m) => !m.gap && !m.suppressed && m.median != null);
        if (latestMed) {
          legend.append(node("span", `Median: ${latestMed.display_median} (n=${latestMed.comparable_peer_count || latestMed.peer_count})`, "trend-legend-item"));
        } else if (spec.median_suppressed_in_some_periods) {
          legend.append(
            node(
              "span",
              `${isVi ? "Ẩn trung vị nhóm" : "Peer median suppressed"}: ${(spec.suppression_reasons || []).map(label).join(", ")}`,
              "trend-legend-item",
            ),
          );
        }
        card.append(svg, legend);
      }
      trendGrid.append(card);
    }
    if (trendGrid.childElementCount) body.append(trendGrid);
  }

  // 2. Backend-governed horizontal bar charts (latest common comparable period, or explicit suppression + dated rows)
  const barGrid = node("div", null, "comp-charts");
  if (chartSpec && chartSpec.bars) {
    for (const [metricId, barSpec] of Object.entries(chartSpec.bars)) {
      const items = barSpec.items || [];
      if (!items.length) continue;
      const firstUnit = items[0].unit || "";
      const isMonetary = !["percent", "pp", "ratio"].includes(firstUnit);
      const unitLabel = firstUnit === "percent" ? "%" : (firstUnit === "ratio" ? "x" : (firstUnit ? `${firstUnit} millions` : ""));
      const rows = items.map((it) => {
        const rawNum = Number(it.value);
        const numValue = firstUnit === "percent" ? rawNum * 100 : (isMonetary ? rawNum / 1e6 : rawNum);
        const firstSrc = (it.source_ids || []).length ? sourcesById.get(it.source_ids[0]) : null;
        return {
          label: `${it.ticker || it.company} · ${it.fiscal_period || ""} (${it.period_end || ""})`,
          numValue,
          displayValue: it.display_value || String(it.value),
          tooltip: isVi ? "Bấm để xem Vì sao ra số này? và hồ sơ SEC" : "Click to inspect Why this number? and SEC operands",
          onClick: () => inspectCells([it.cell_id], firstSrc),
        };
      });
      const periodHeading = barSpec.selected_period
        ? `${label(metricId)} (${barSpec.selected_period})`
        : `${label(metricId)} (${isVi ? "chưa xếp hạng — ngày công bố riêng" : "unranked — individually dated"})`;
      const noteText = barSpec.ranking_suppressed
        ? `${isVi ? "Không xếp hạng chung" : "Ranking suppressed"}: ${(barSpec.suppression_reasons || []).map(label).join(", ")}`
        : (isVi ? "Bấm thanh để xem Vì sao ra số này?" : "Click any bar to inspect Why this number?");
      barGrid.append(
        renderMetricBarChartCard({
          title: periodHeading,
          unitLabel,
          rows,
          comparabilityNote: noteText,
        }),
      );
    }
  }
  if (barGrid.childElementCount) body.append(barGrid);

  // 3. Backend-governed Growth vs. Operating Margin Scatter (STRICTLY same issuer + same fiscal interval!) + Cost Composition
  const advGrid = node("div", null, "comp-charts");
  const scatterSpec = chartSpec && chartSpec.scatter;
  const scatterPts = (scatterSpec && scatterSpec.points) || [];
  if (scatterPts.length >= 1) {
    const card = node("article", null, "comp-chart-card");
    const head = node("div", null, "comp-chart-head");
    head.append(
      node("h3", "Growth vs. Operating Margin (Quadrant)"),
      node("span", scatterSpec.cross_peer_aligned ? "Matched same fiscal interval" : "Fiscal calendars differ — inspect dates", "meta"),
    );
    card.append(head);

    if (scatterPts.length >= 2) {
      const xs = scatterPts.map((p) => p.x_value * 100);
      const ys = scatterPts.map((p) => p.y_value * 100);
      const med = (arr) => {
        const s = [...arr].sort((a, b) => a - b);
        const mid = Math.floor(s.length / 2);
        return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
      };
      const medX = med(xs);
      const medY = med(ys);
      const minX = Math.min(...xs) - 4;
      const maxX = Math.max(...xs) + 4;
      const minY = Math.min(...ys) - 4;
      const maxY = Math.max(...ys) + 4;
      const W = 440;
      const H = 220;
      const padX = 44;
      const padY = 24;
      const sx = (v) => padX + ((v - minX) / Math.max(1, maxX - minX)) * (W - 2 * padX);
      const sy = (v) => H - padY - ((v - minY) / Math.max(1, maxY - minY)) * (H - 2 * padY);
      const svgNS = "http://www.w3.org/2000/svg";
      const svg = document.createElementNS(svgNS, "svg");
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.setAttribute("class", "scatter-svg");
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", "Growth versus operating margin quadrant scatter chart");

      const rect = document.createElementNS(svgNS, "rect");
      rect.setAttribute("x", String(padX));
      rect.setAttribute("y", String(padY));
      rect.setAttribute("width", String(W - 2 * padX));
      rect.setAttribute("height", String(H - 2 * padY));
      rect.setAttribute("fill", "#f8fbf9");
      rect.setAttribute("stroke", "#dce4df");
      svg.append(rect);

      if (scatterSpec.cross_peer_aligned) {
        const vLine = document.createElementNS(svgNS, "line");
        vLine.setAttribute("x1", sx(medX).toFixed(1));
        vLine.setAttribute("x2", sx(medX).toFixed(1));
        vLine.setAttribute("y1", String(padY));
        vLine.setAttribute("y2", String(H - padY));
        vLine.setAttribute("stroke", "#7c9487");
        vLine.setAttribute("stroke-dasharray", "4 3");
        svg.append(vLine);

        const hLine = document.createElementNS(svgNS, "line");
        hLine.setAttribute("x1", String(padX));
        hLine.setAttribute("x2", String(W - padX));
        hLine.setAttribute("y1", sy(medY).toFixed(1));
        hLine.setAttribute("y2", sy(medY).toFixed(1));
        hLine.setAttribute("stroke", "#7c9487");
        hLine.setAttribute("stroke-dasharray", "4 3");
        svg.append(hLine);
      }

      const xCap = document.createElementNS(svgNS, "text");
      xCap.setAttribute("x", String(W / 2));
      xCap.setAttribute("y", String(H - 4));
      xCap.setAttribute("text-anchor", "middle");
      xCap.setAttribute("class", "trend-axis-label");
      xCap.textContent = scatterSpec.cross_peer_aligned
        ? `YoY Revenue Growth % (median ${medX.toFixed(1)}%)`
        : "YoY Revenue Growth % (cross-peer median suppressed)";
      svg.append(xCap);

      const yCap = document.createElementNS(svgNS, "text");
      yCap.setAttribute("x", "4");
      yCap.setAttribute("y", "14");
      yCap.setAttribute("class", "trend-axis-label");
      yCap.textContent = scatterSpec.cross_peer_aligned
        ? `Op. Margin % (med ${medY.toFixed(1)}%)`
        : "Op. Margin %";
      svg.append(yCap);

      scatterPts.forEach((pt, idx) => {
        const color = CHART_PALETTE[idx % CHART_PALETTE.length];
        const cx = sx(pt.x_value * 100);
        const cy = sy(pt.y_value * 100);
        const c = document.createElementNS(svgNS, "circle");
        c.setAttribute("cx", cx.toFixed(1));
        c.setAttribute("cy", cy.toFixed(1));
        c.setAttribute("r", "6");
        c.setAttribute("fill", color);
        c.setAttribute("stroke", "#fff");
        c.setAttribute("stroke-width", "1.5");
        c.setAttribute("class", "trend-point");
        const tip = document.createElementNS(svgNS, "title");
        tip.textContent = `${pt.ticker} (${pt.fiscal_period} · ${pt.period_end || ""}): Growth ${pt.x_display}, Operating Margin ${pt.y_display} — click to inspect BOTH axes`;
        c.append(tip);
        c.addEventListener("click", () => inspectCells([pt.x_cell_id, pt.y_cell_id], sourcesById.get((pt.y_source_ids || [])[0])));
        svg.append(c);

        const lbl = document.createElementNS(svgNS, "text");
        lbl.setAttribute("x", (cx + 8).toFixed(1));
        lbl.setAttribute("y", (cy + 3).toFixed(1));
        lbl.setAttribute("class", "trend-axis-label");
        lbl.setAttribute("font-weight", "700");
        lbl.textContent = pt.ticker;
        svg.append(lbl);
      });
      card.append(svg);
    }
    if ((scatterSpec.excluded_mismatches || []).length) {
      const exList = scatterSpec.excluded_mismatches.map((e) => `${e.ticker} (X: ${e.latest_x_period || "n/a"}, Y: ${e.latest_y_period || "n/a"})`).join("; ");
      card.append(node("p", `Omitted non-matching quarters: ${exList}`, "meta"));
    }
    advGrid.append(card);
  }

  // 3b. Backend-governed Cost Composition (100% revenue reconciliation enforced!)
  const costSpec = chartSpec && chartSpec.cost_composition;
  if (costSpec && ((costSpec.items || []).length || (costSpec.unreconciled_issuers || []).length)) {
    const card = node("article", null, "comp-chart-card");
    const head = node("div", null, "comp-chart-head");
    head.append(node("h3", "Cost Structure (% of Revenue)"), node("span", "Reconciled to 100% Revenue", "meta"));
    card.append(head);
    const list = node("div", null, "stacked-bar-list");
    for (const r of costSpec.items || []) {
      const row = node("div", null, "stacked-row");
      const meta = node("div", null, "comp-bar-meta");
      const summary = r.has_cogs_split
        ? `COGS ${r.cogs_pct.toFixed(1)}% · OpEx ${r.opex_pct.toFixed(1)}% · OpInc ${r.operating_income_pct.toFixed(1)}%`
        : `Total Costs ${r.opex_pct.toFixed(1)}% · OpInc ${r.operating_income_pct.toFixed(1)}%`;
      meta.append(
        node("span", `${r.ticker} · ${r.fiscal_period} (${r.period_end || ""})`),
        node("span", summary, "meta"),
      );
      row.append(meta);
      const track = node("div", null, "stacked-track");
      const segs = r.has_cogs_split
        ? [["cogs", r.cogs_pct, "COGS"], ["opex", r.opex_pct, "OpEx"], ["opinc", r.operating_income_pct, "OpInc"]]
        : [["opex", r.opex_pct, "Total Costs"], ["opinc", r.operating_income_pct, "OpInc"]];
      for (const [cls, pct, lbl] of segs) {
        const seg = node("span", pct >= 12 ? `${pct.toFixed(0)}%` : "", `stacked-seg ${cls}`);
        seg.style.width = `${pct.toFixed(2)}%`;
        seg.title = `${r.ticker} ${lbl}: ${pct.toFixed(1)}% of revenue`;
        seg.addEventListener("click", () => inspectCells([r.revenue_cell_id, r.gross_profit_cell_id, r.operating_income_cell_id].filter(Boolean)));
        track.append(seg);
      }
      row.append(track);
      list.append(row);
    }
    for (const u of costSpec.unreconciled_issuers || []) {
      list.append(node("p", `${u.ticker}: omitted from 100% stack (${label(u.reason || "unreconciled")}).`, "meta"));
    }
    const legend = node("div", null, "trend-legend");
    for (const [color, text] of [["#64748b", "COGS"], ["#b45309", "OpEx"], ["#1f5c3f", "Operating Income"]]) {
      const item = node("span", null, "trend-legend-item");
      const sw = node("span", null, "trend-swatch");
      sw.style.background = color;
      item.append(sw, document.createTextNode(text));
      legend.append(item);
    }
    card.append(list, legend);
    advGrid.append(card);
  }
  if (advGrid.childElementCount) body.append(advGrid);
  body.append(whySlot);

  section.hidden = false;
  byId("peer-charts-title").focus({ preventScroll: true });
}

async function runPeerComparisonChart(downloadXlsx = false) {
  if (busy) return;
  const rawIssuers = (peerIssuersInput?.value || "").split(",").map((s) => s.trim()).filter(Boolean);
  if (!rawIssuers.length) {
    byId("error").textContent = "Enter at least one ticker or CIK (e.g. CSCO, PEP).";
    byId("error").hidden = false;
    return;
  }
  const kpis = (peerKpisSelect?.value || "revenue,operating_margin,gross_margin,yoy_revenue_growth")
    .split(",").map((s) => s.trim()).filter(Boolean);
  busy = true;
  if (peerChartBtn) peerChartBtn.disabled = true;
  if (peerXlsxBtn) peerXlsxBtn.disabled = true;
  byId("error").hidden = true;
  if (!downloadXlsx) {
    byId("welcome").hidden = true;
    byId("peer-charts").hidden = true;
  }
  status.textContent = downloadXlsx ? "Building verified Excel workbook…" : "Fetching verified SEC peer comparison…";
  status.classList.remove("visually-hidden");
  try {
    const body = { issuers: rawIssuers, kpis, display_quarters: 8 };
    if (knowledgeAsOf && knowledgeAsOf.value) body.knowledge_as_of = knowledgeAsOf.value;
    const endpoint = downloadXlsx ? "/api/peer-grid.xlsx" : "/api/peer-grid";
    const resp = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      let msg = "Peer comparison failed.";
      try {
        const err = await resp.json();
        msg = err.message || err.error || msg;
      } catch {
        // ignore
      }
      throw new Error(msg);
    }
    if (downloadXlsx) {
      const url = URL.createObjectURL(await resp.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = "fisco-peer-grid.xlsx";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } else {
      const grid = await resp.json();
      renderPeerGridCharts(grid);
    }
    status.textContent = "Peer comparison ready";
    status.classList.add("visually-hidden");
  } catch (error) {
    status.textContent = "";
    byId("error").textContent = error instanceof Error ? error.message : "Peer comparison failed.";
    byId("error").hidden = false;
  } finally {
    busy = false;
    if (peerChartBtn) peerChartBtn.disabled = false;
    if (peerXlsxBtn) peerXlsxBtn.disabled = false;
  }
}

peerChartBtn?.addEventListener("click", () => runPeerComparisonChart(false));
peerXlsxBtn?.addEventListener("click", () => runPeerComparisonChart(true));

// Live SEC Analysis Studio tab switcher
const studioTabs = [...document.querySelectorAll("[data-studio-tab]")];
function selectStudioTab(name) {
  for (const btn of studioTabs) {
    const active = btn.dataset.studioTab === name;
    btn.setAttribute("aria-selected", String(active));
    const pane = byId(`studio-pane-${btn.dataset.studioTab}`);
    if (pane) pane.hidden = !active;
  }
}
studioTabs.forEach((btn) => btn.addEventListener("click", () => selectStudioTab(btn.dataset.studioTab)));

function showStudioOutput(title, badgeList, contentNodes) {
  const section = byId("studio-output");
  const titleEl = byId("studio-output-title");
  const badgesEl = byId("studio-output-badges");
  const bodyEl = byId("studio-output-body");
  if (!section || !bodyEl) return;
  titleEl.textContent = title;
  badgesEl.replaceChildren(...badgeList);
  bodyEl.replaceChildren(...contentNodes);
  section.hidden = false;
  titleEl.focus({ preventScroll: true });
}

function renderScenarioAndHeatmap(payload) {
  const sc = payload.scenario;
  const sens = payload.sensitivity;
  lastScenario = sc;
  const nodes = [];

  const kpis = node("div", null, "scenario-kpis");
  const cards = [
    ["Base revenue", sc.base_revenue_display],
    ["Base operating income", sc.base_operating_income_display],
    ["Base operating margin", sc.base_operating_margin_display],
    ["Projected revenue", sc.projected_revenue_display],
    ["Projected operating income", sc.projected_operating_income_display],
    ["Projected margin", `${sc.projected_operating_margin_display} (${sc.margin_delta_bp >= 0 ? "+" : ""}${sc.margin_delta_bp} bp)`],
  ];
  for (const [lbl, val] of cards) {
    const c = node("div", null, "scenario-kpi");
    c.append(node("span", lbl, "meta"), node("strong", val || "—"));
    kpis.append(c);
  }
  nodes.push(kpis);
  if (sc.formula) nodes.push(node("p", `Formula: ${sc.formula}`, "meta"));
  if (sc.base_filing_id) {
    nodes.push(node("p", `Cited base filing: ${sc.issuer} · ${sc.base_period} · ${sc.base_filing_id} (${sc.currency})`, "meta"));
  }

  // 5x5 Sensitivity Heatmap
  if (sens && Array.isArray(sens.matrix) && sens.matrix.length) {
    nodes.push(node("h3", "5×5 Operating-Margin Sensitivity Heatmap (Revenue growth × Cost growth)"));
    const wrap = node("div", null, "table-wrap");
    const tbl = node("table", null, "heatmap-table");
    const thead = tbl.createTHead();
    const hr = thead.insertRow();
    hr.append(node("th", "Cost \\ Rev"));
    for (const rLbl of sens.revenue_growth_labels || []) hr.append(node("th", `Rev ${rLbl}`));
    const tbody = tbl.createTBody();
    const allBps = sens.matrix.flat().map((c) => Math.abs(Number(c.margin_delta_bp) || 0));
    const maxAbsBp = Math.max(50, ...allBps);

    sens.matrix.forEach((rowCells, rIdx) => {
      const tr = tbody.insertRow();
      tr.append(node("th", `Cost ${(sens.cost_growth_labels || [])[rIdx] || ""}`));
      for (const cell of rowCells) {
        const bp = Number(cell.margin_delta_bp) || 0;
        const intensity = Math.min(1, Math.abs(bp) / maxAbsBp);
        const bg = bp >= 0
          ? `rgba(31, 92, 63, ${(0.08 + intensity * 0.34).toFixed(2)})`
          : `rgba(180, 67, 50, ${(0.08 + intensity * 0.34).toFixed(2)})`;
        const td = node("td", null, `hm-cell${cell.is_center ? " hm-center" : ""}`);
        td.style.background = bg;
        td.append(
          document.createTextNode(cell.projected_operating_margin_display || "—"),
          node("small", `${bp >= 0 ? "+" : ""}${bp} bp`),
        );
        tr.append(td);
      }
    });
    wrap.append(tbl);
    nodes.push(wrap);
  }

  const briefBtn = node("button", "Executive One-Pager", "chip-btn");
  briefBtn.type = "button";
  briefBtn.addEventListener("click", exportExecutiveOnePager);
  showStudioOutput(
    `Scenario & Sensitivity — ${sc.issuer} (${sc.base_period})`,
    [
      badge("User scenario", "good"),
      badge(`${sc.margin_delta_bp >= 0 ? "+" : ""}${sc.margin_delta_bp} bp`, sc.margin_delta_bp >= 0 ? "good" : "warn"),
      briefBtn,
    ],
    nodes,
  );
}

async function runScenarioTool(downloadXlsx = false) {
  if (busy) return;
  const issuer = (byId("scenario-issuer")?.value || "").trim();
  if (!issuer) {
    byId("error").textContent = "Enter a ticker or CIK for scenario modeling.";
    byId("error").hidden = false;
    return;
  }
  const revPct = Number(byId("scenario-rev-growth")?.value ?? 8);
  const costPct = Number(byId("scenario-cost-growth")?.value ?? 5);
  busy = true;
  byId("error").hidden = true;
  status.textContent = downloadXlsx ? "Exporting scenario workbook…" : "Computing exact-Decimal scenario & 5×5 heatmap…";
  status.classList.remove("visually-hidden");
  try {
    const body = {
      issuer,
      revenue_growth_assumption: (revPct / 100).toFixed(4),
      operating_cost_growth_assumption: (costPct / 100).toFixed(4),
    };
    if (knowledgeAsOf?.value) body.knowledge_as_of = knowledgeAsOf.value;
    const resp = await fetch(downloadXlsx ? "/api/scenarios.xlsx" : "/api/scenarios", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      let msg = "Scenario calculation failed.";
      try { msg = (await resp.json()).message || msg; } catch { /* ignore */ }
      throw new Error(msg);
    }
    if (downloadXlsx) {
      const url = URL.createObjectURL(await resp.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = `fisco-scenario-${issuer.toLowerCase()}.xlsx`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } else {
      byId("welcome").hidden = true;
      renderScenarioAndHeatmap(await resp.json());
    }
    status.textContent = "Scenario ready";
    status.classList.add("visually-hidden");
  } catch (err) {
    status.textContent = "";
    byId("error").textContent = err instanceof Error ? err.message : "Scenario failed.";
    byId("error").hidden = false;
  } finally {
    busy = false;
  }
}

byId("scenario-run-btn")?.addEventListener("click", () => runScenarioTool(false));
byId("scenario-xlsx-btn")?.addEventListener("click", () => runScenarioTool(true));

function renderForecastFanChart(fc) {
  const nodes = [];
  const hist = (fc.historical_yoy || []).slice(-12);
  const isOk = fc.status === "FORECAST_READY" || fc.status === "OK";
  if (!isOk) {
    nodes.push(node("p", fc.reason || "Insufficient comparable quarterly history to issue a validated 80% forecast.", "muted"));
  } else {
    const pt = Number(fc.point_estimate_yoy) * 100;
    const lo = Number(fc.interval_80?.lower_yoy) * 100;
    const hi = Number(fc.interval_80?.upper_yoy) * 100;
    const bSame = fc.baselines?.seasonal_yoy_baseline?.value_yoy != null ? Number(fc.baselines.seasonal_yoy_baseline.value_yoy) * 100 : null;
    const bCont = fc.baselines?.latest_yoy_baseline?.value_yoy != null ? Number(fc.baselines.latest_yoy_baseline.value_yoy) * 100 : null;
    const guid = fc.management_guidance?.value_yoy != null ? Number(fc.management_guidance.value_yoy) * 100 : null;
    const scen = fc.analyst_scenario?.value_yoy != null ? Number(fc.analyst_scenario.value_yoy) * 100 : null;

    const kpis = node("div", null, "scenario-kpis");
    const summaryCards = [
      ["Target quarter", fc.target_quarter || "Next Q"],
      ["Model estimate (YoY)", `${pt.toFixed(1)}%`],
      ["80% Prediction Interval", `${lo.toFixed(1)}% to ${hi.toFixed(1)}%`],
      ["Continuation baseline", bCont != null ? `${bCont.toFixed(1)}%` : "—"],
      ["Same-Q last year", bSame != null ? `${bSame.toFixed(1)}%` : "—"],
    ];
    if (guid != null) summaryCards.push(["Management guidance", `${guid.toFixed(1)}%`]);
    if (scen != null) summaryCards.push(["Analyst scenario", `${scen.toFixed(1)}%`]);
    for (const [k, v] of summaryCards) {
      const c = node("div", null, "scenario-kpi");
      c.append(node("span", k, "meta"), node("strong", v));
      kpis.append(c);
    }
    nodes.push(kpis);

    // SVG Fan Chart
    const allY = [...hist.map((h) => h.yoy_growth * 100), pt, lo, hi];
    if (guid != null) allY.push(guid);
    if (scen != null) allY.push(scen);
    if (bSame != null) allY.push(bSame);
    const minY = Math.min(...allY) - 3;
    const maxY = Math.max(...allY) + 3;
    const spanY = Math.max(1, maxY - minY);
    const W = 560;
    const H = 225;
    const padX = 44;
    const padY = 22;
    const totalPts = hist.length + 1;
    const xAt = (idx) => totalPts <= 1 ? W / 2 : padX + (idx * (W - 2 * padX)) / (totalPts - 1);
    const yAt = (v) => H - padY - ((v - minY) * (H - 2 * padY)) / spanY;
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.setAttribute("class", "fan-svg");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `${fc.issuer} 80% revenue growth forecast fan chart`);

    for (const tickVal of [maxY, (maxY + minY) / 2, minY]) {
      const y = yAt(tickVal);
      const gl = document.createElementNS(svgNS, "line");
      gl.setAttribute("x1", String(padX));
      gl.setAttribute("x2", String(W - padX));
      gl.setAttribute("y1", y.toFixed(1));
      gl.setAttribute("y2", y.toFixed(1));
      gl.setAttribute("stroke", "#e2eae4");
      svg.append(gl);
      const t = document.createElementNS(svgNS, "text");
      t.setAttribute("x", "2");
      t.setAttribute("y", (y + 3).toFixed(1));
      t.setAttribute("class", "trend-axis-label");
      t.textContent = `${tickVal.toFixed(0)}%`;
      svg.append(t);
    }

    // Historical line
    if (hist.length) {
      const d = hist.map((h, i) => `${i === 0 ? "M" : "L"}${xAt(i).toFixed(1)},${yAt(h.yoy_growth * 100).toFixed(1)}`).join(" ");
      const p = document.createElementNS(svgNS, "path");
      p.setAttribute("d", d);
      p.setAttribute("fill", "none");
      p.setAttribute("stroke", "#1d5b82");
      p.setAttribute("stroke-width", "2.4");
      svg.append(p);

      // Shaded 80% fan polygon from last actual to target
      const lastIdx = hist.length - 1;
      const lastX = xAt(lastIdx);
      const lastY = yAt(hist[lastIdx].yoy_growth * 100);
      const fcX = xAt(hist.length);
      const poly = document.createElementNS(svgNS, "polygon");
      poly.setAttribute(
        "points",
        `${lastX.toFixed(1)},${lastY.toFixed(1)} ${fcX.toFixed(1)},${yAt(hi).toFixed(1)} ${fcX.toFixed(1)},${yAt(lo).toFixed(1)}`,
      );
      poly.setAttribute("fill", "rgba(31, 92, 63, 0.22)");
      poly.setAttribute("stroke", "rgba(31, 92, 63, 0.45)");
      poly.setAttribute("stroke-width", "1");
      svg.append(poly);

      // Dashed line to point forecast
      const fcLine = document.createElementNS(svgNS, "line");
      fcLine.setAttribute("x1", lastX.toFixed(1));
      fcLine.setAttribute("y1", lastY.toFixed(1));
      fcLine.setAttribute("x2", fcX.toFixed(1));
      fcLine.setAttribute("y2", yAt(pt).toFixed(1));
      fcLine.setAttribute("stroke", "#1f5c3f");
      fcLine.setAttribute("stroke-width", "2.2");
      fcLine.setAttribute("stroke-dasharray", "5 3");
      svg.append(fcLine);

      hist.forEach((h, i) => {
        const dot = document.createElementNS(svgNS, "circle");
        dot.setAttribute("cx", xAt(i).toFixed(1));
        dot.setAttribute("cy", yAt(h.yoy_growth * 100).toFixed(1));
        dot.setAttribute("r", "3.5");
        dot.setAttribute("fill", "#1d5b82");
        const tip = document.createElementNS(svgNS, "title");
        tip.textContent = `${h.fiscal_period}: ${(h.yoy_growth * 100).toFixed(1)}% YoY (${h.filing_id || ""})`;
        dot.append(tip);
        svg.append(dot);
      });
    }

    // Forecast point & overlay markers at x = hist.length
    const fx = xAt(hist.length);
    const fcDot = document.createElementNS(svgNS, "circle");
    fcDot.setAttribute("cx", fx.toFixed(1));
    fcDot.setAttribute("cy", yAt(pt).toFixed(1));
    fcDot.setAttribute("r", "5.5");
    fcDot.setAttribute("fill", "#1f5c3f");
    const fcTip = document.createElementNS(svgNS, "title");
    fcTip.textContent = `Model estimate (${fc.target_quarter}): ${pt.toFixed(1)}% [80% PI: ${lo.toFixed(1)}% .. ${hi.toFixed(1)}%]`;
    fcDot.append(fcTip);
    svg.append(fcDot);

    if (guid != null) {
      const gy = yAt(guid);
      const diam = document.createElementNS(svgNS, "polygon");
      diam.setAttribute("points", `${fx},${gy - 6} ${fx + 6},${gy} ${fx},${gy + 6} ${fx - 6},${gy}`);
      diam.setAttribute("fill", "#b45309");
      const tip = document.createElementNS(svgNS, "title");
      tip.textContent = `Management guidance: ${guid.toFixed(1)}% YoY`;
      diam.append(tip);
      svg.append(diam);
    }
    if (scen != null) {
      const syVal = yAt(scen);
      const sq = document.createElementNS(svgNS, "rect");
      sq.setAttribute("x", (fx - 5).toFixed(1));
      sq.setAttribute("y", (syVal - 5).toFixed(1));
      sq.setAttribute("width", "10");
      sq.setAttribute("height", "10");
      sq.setAttribute("fill", "#6d28d9");
      const tip = document.createElementNS(svgNS, "title");
      tip.textContent = `Analyst scenario: ${scen.toFixed(1)}% YoY`;
      sq.append(tip);
      svg.append(sq);
    }

    // X labels
    const xLbls = [
      [0, hist[0]?.fiscal_period || ""],
      [hist.length, fc.target_quarter || "Next Q"],
    ];
    for (const [idx, txt] of xLbls) {
      if (!txt) continue;
      const el = document.createElementNS(svgNS, "text");
      el.setAttribute("x", xAt(idx).toFixed(1));
      el.setAttribute("y", String(H - 3));
      el.setAttribute("text-anchor", idx === 0 ? "start" : "end");
      el.setAttribute("class", "trend-axis-label");
      el.textContent = txt;
      svg.append(el);
    }

    const card = node("article", null, "comp-chart-card");
    const legend = node("div", null, "trend-legend");
    const legItems = [
      ["#1d5b82", "Historical YoY"],
      ["#1f5c3f", "Model estimate + 80% band"],
    ];
    if (guid != null) legItems.push(["#b45309", "Management guidance"]);
    if (scen != null) legItems.push(["#6d28d9", "Analyst scenario"]);
    for (const [col, txt] of legItems) {
      const it = node("span", null, "trend-legend-item");
      const sw = node("span", null, "trend-swatch");
      sw.style.background = col;
      it.append(sw, document.createTextNode(txt));
      legend.append(it);
    }
    card.append(svg, legend);
    nodes.push(card);
    nodes.push(node("p", `Model: ${fc.model_version} · Cutoff: ${fc.publication_cutoff} · Cited inputs: ${(fc.cited_inputs || []).length} SEC quarters`, "meta"));
  }

  showStudioOutput(
    `80% Revenue Growth Forecast — ${fc.issuer || ""}`,
    [
      badge(isOk ? "Model forecast" : label(fc.status || "ABSTAIN"), isOk ? "good" : "warn"),
      badge(`Cutoff ${fc.publication_cutoff || ""}`),
    ],
    nodes,
  );
}

async function runForecastTool() {
  if (busy) return;
  const issuer = (byId("forecast-issuer")?.value || "").trim();
  if (!issuer) {
    byId("error").textContent = "Enter a ticker or CIK to run the 80% forecast.";
    byId("error").hidden = false;
    return;
  }
  busy = true;
  byId("error").hidden = true;
  status.textContent = "Backfilling SEC revenue history & computing 80% forecast…";
  status.classList.remove("visually-hidden");
  try {
    const body = { issuer };
    if (knowledgeAsOf?.value) body.knowledge_as_of = knowledgeAsOf.value;
    const gVal = byId("forecast-guidance")?.value;
    if (gVal !== undefined && gVal !== "") body.published_guidance_yoy = (Number(gVal) / 100).toFixed(4);
    const sVal = byId("forecast-scenario")?.value;
    if (sVal !== undefined && sVal !== "") body.analyst_scenario_yoy = (Number(sVal) / 100).toFixed(4);
    const resp = await fetch("/api/forecast", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await resp.json();
    if (!resp.ok) throw new Error(payload.message || "Forecast failed.");
    byId("welcome").hidden = true;
    renderForecastFanChart(payload);
    status.textContent = "Forecast ready";
    status.classList.add("visually-hidden");
  } catch (err) {
    status.textContent = "";
    byId("error").textContent = err instanceof Error ? err.message : "Forecast failed.";
    byId("error").hidden = false;
  } finally {
    busy = false;
  }
}

byId("forecast-run-btn")?.addEventListener("click", runForecastTool);

// Group 3: Filing Redline / Diff
function renderFilingDiff(diff) {
  const nodes = [];
  const lf = diff.left_filing || {};
  const rf = diff.right_filing || {};

  const headCards = node("div", null, "scenario-kpis");
  for (const [roleLbl, f] of [["Prior / Left filing", lf], ["Current / Right filing", rf]]) {
    const c = node("div", null, "scenario-kpi");
    c.append(
      node("span", roleLbl, "meta"),
      node("strong", `${f.form || ""} · ${f.report_date || f.filing_date || ""}`),
      node("span", `Accession ${f.accession || ""}`, "meta"),
    );
    const link = externalLink(f.official_url, "Open SEC filing ↗");
    if (link) c.append(link);
    headCards.append(c);
  }
  nodes.push(headCards);

  if (diff.numeric_diffs?.length) {
    nodes.push(node("h3", "Numeric changes"));
    const wrap = node("div", null, "table-wrap");
    const tbl = node("table");
    const hr = tbl.createTHead().insertRow();
    for (const h of ["Metric", "Prior", "Current", "Delta", "% Change"]) hr.append(node("th", h));
    const tbody = tbl.createTBody();
    for (const row of diff.numeric_diffs) {
      const tr = tbody.insertRow();
      tr.append(
        node("td", label(row.metric_id)),
        node("td", row.left_display || row.left_value),
        node("td", row.right_display || row.right_value),
        node("td", row.delta_display || row.delta),
        node("td", row.pct_change || "—"),
      );
    }
    wrap.append(tbl);
    nodes.push(wrap);
  }

  const nd = diff.narrative_diff || {};
  nodes.push(node("h3", "MD&A & Risk Factors redline"));
  const list = node("div", null, "diff-list");
  for (const m of nd.modified || []) {
    const blk = node("article", null, "diff-block diff-modified");
    blk.append(
      node("strong", `Modified · ${m.section || "Narrative"} (${Math.round((m.similarity || 0) * 100)}% match)`),
      node("span", `- ${m.before}`, "diff-before"),
      node("span", `+ ${m.after}`, "diff-after"),
    );
    list.append(blk);
  }
  for (const a of nd.added || []) {
    const blk = node("article", null, "diff-block diff-added");
    blk.append(node("strong", `Added · ${a.section || "Narrative"}`), node("p", `+ ${a.text}`));
    list.append(blk);
  }
  for (const r of nd.removed || []) {
    const blk = node("article", null, "diff-block diff-removed");
    blk.append(node("strong", `Removed · ${r.section || "Narrative"}`), node("p", `- ${r.text}`));
    list.append(blk);
  }
  if (!list.childElementCount) {
    list.append(node("p", "No material narrative changes detected in MD&A or Risk Factors.", "muted"));
  }
  nodes.push(list);

  showStudioOutput(
    `Filing Redline / Diff — ${diff.issuer || ""}`,
    [
      badge(`+${nd.added_count || 0} added`, "good"),
      badge(`-${nd.removed_count || 0} removed`, "warn"),
      badge(`~${nd.modified_count || 0} modified`),
    ],
    nodes,
  );
}

async function runFilingDiffTool() {
  if (busy) return;
  const issuer = (byId("diff-issuer")?.value || "").trim();
  if (!issuer) {
    byId("error").textContent = "Enter a ticker or CIK to compare SEC filings.";
    byId("error").hidden = false;
    return;
  }
  busy = true;
  byId("error").hidden = true;
  status.textContent = "Comparing SEC filings (numbers + MD&A / Risk Factors redline)…";
  status.classList.remove("visually-hidden");
  try {
    const body = { issuer };
    const lAcc = (byId("diff-left-acc")?.value || "").trim();
    const rAcc = (byId("diff-right-acc")?.value || "").trim();
    if (lAcc) body.left_accession = lAcc;
    if (rAcc) body.right_accession = rAcc;
    if (knowledgeAsOf?.value) body.knowledge_as_of = knowledgeAsOf.value;
    const resp = await fetch("/api/filing-diff", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await resp.json();
    if (!resp.ok) throw new Error(payload.message || "Filing diff failed.");
    byId("welcome").hidden = true;
    renderFilingDiff(payload);
    status.textContent = "Filing diff ready";
    status.classList.add("visually-hidden");
  } catch (err) {
    status.textContent = "";
    byId("error").textContent = err instanceof Error ? err.message : "Filing diff failed.";
    byId("error").hidden = false;
  } finally {
    busy = false;
  }
}

byId("diff-run-btn")?.addEventListener("click", runFilingDiffTool);

// Group 3: KPI Threshold Alerts
function renderAlertRulesList() {
  const wrap = byId("alert-rules-list");
  if (!wrap) return;
  wrap.replaceChildren();
  alertRules.forEach((rule, idx) => {
    const unitTxt = rule.threshold_unit === "percent" ? "%" : (rule.threshold_unit === "ratio" ? "x" : ` ${rule.threshold_unit || ""}`);
    const chip = node("button", `${rule.ticker} · ${label(rule.metric_id)} ${rule.operator} ${rule.threshold}${unitTxt} ×`, "chip-btn");
    chip.type = "button";
    chip.title = "Click to remove rule";
    chip.addEventListener("click", () => {
      alertRules.splice(idx, 1);
      renderAlertRulesList();
    });
    wrap.append(chip);
  });
}

byId("alert-add-btn")?.addEventListener("click", () => {
  const metric_id = byId("alert-metric")?.value || "operating_margin";
  const operator = byId("alert-operator")?.value || "<";
  const threshold = Number(byId("alert-threshold")?.value ?? 20);
  const threshold_unit = byId("alert-unit")?.value || "percent";
  if (!Number.isFinite(threshold)) return;
  alertRules.push({ ticker: "*", metric_id, operator, threshold, threshold_unit });
  renderAlertRulesList();
});

async function runAlertRulesEval() {
  if (busy) return;
  const issuers = (byId("alert-issuers")?.value || "").split(",").map((s) => s.trim()).filter(Boolean);
  if (!issuers.length || !alertRules.length) {
    byId("error").textContent = "Provide at least one ticker and one threshold alert rule.";
    byId("error").hidden = false;
    return;
  }
  busy = true;
  byId("error").hidden = true;
  status.textContent = "Evaluating KPI threshold rules against live SEC filings…";
  status.classList.remove("visually-hidden");
  try {
    const body = { issuers, rules: alertRules };
    if (knowledgeAsOf?.value) body.knowledge_as_of = knowledgeAsOf.value;
    const resp = await fetch("/api/alerts/rules/evaluate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await resp.json();
    if (!resp.ok) throw new Error(payload.message || "Alert evaluation failed.");
    byId("welcome").hidden = true;
    const nodes = [];
    const alerts = payload.alerts || [];
    if (!alerts.length) {
      nodes.push(node("p", `No threshold alerts triggered across ${issuers.join(", ")} (${payload.evaluated_rules} rule(s) checked).`, "muted"));
    } else {
      const list = node("div", null, "entry-list");
      for (const al of alerts) {
        const card = node("article", null, "alert-card");
        card.append(
          node("strong", `${al.ticker} · ${label(al.metric_id)} (${al.fiscal_period || ""}): ${al.observed_display} ${al.operator} ${al.threshold_display}`),
          node("p", `${al.company} · Accession ${al.source_accession || "SEC"} · SHA ${String(al.content_sha256 || "").slice(0, 14)}`, "meta"),
        );
        const link = externalLink(al.official_url, "Open SEC filing ↗");
        if (link) card.append(link);
        list.append(card);
      }
      nodes.push(list);
    }
    showStudioOutput(
      `KPI Threshold Alerts — ${issuers.join(", ")}`,
      [
        badge(`${alerts.length} triggered`, alerts.length ? "warn" : "good"),
        badge(`${payload.evaluated_rules} rule(s)`),
        badge(`Cutoff ${payload.knowledge_as_of || ""}`),
      ],
      nodes,
    );
    status.textContent = "Alerts evaluated";
    status.classList.add("visually-hidden");
  } catch (err) {
    status.textContent = "";
    byId("error").textContent = err instanceof Error ? err.message : "Alert evaluation failed.";
    byId("error").hidden = false;
  } finally {
    busy = false;
  }
}

byId("alert-eval-btn")?.addEventListener("click", runAlertRulesEval);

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
    const isVnSource = source.market === "VN" || Boolean(source.crop_image_url || source.local_pdf_url);
    links.append(linkButton(isVnSource ? "Mở ô nguồn" : "Inspect inline", () => openEvidenceDrawer(source)));
    for (const link of [localFilingLink(source.local_pdf_url || source.local_url, isVnSource ? "Mở trang PDF đầy đủ" : "Open cited PDF page"),
      localFilingLink(source.unit_source_url, `Units declaration · page ${source.unit_source_page}`)]) {
      if (link) links.append(link);
    }
    for (const link of [externalLink(source.url, isVnSource ? "Hồ sơ gốc chính thức" : "Open source filing"), externalLink(source.facts_url, "Open SEC Company Facts")]) {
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
  lastResult = result;
  lastResearchContext = extractResearchContext(lastQuestion, result);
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
  lastMarginBridge = payload;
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
renderHistory();
renderAlertRulesList();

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
  } else if (sourceMode && sourceMode.value === "vn_filings") {
    payload.source_mode = "vn_filings";
    if (knowledgeAsOf && knowledgeAsOf.value) payload.knowledge_as_of = knowledgeAsOf.value;
    if (vnReportSelect && vnReportSelect.value) payload.selected_source_id = vnReportSelect.value;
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
    lastQuestion = question.value.trim();
    render(result, progress);
    saveHistoryEntry(lastQuestion, result);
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
