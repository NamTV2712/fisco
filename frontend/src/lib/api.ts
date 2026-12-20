import { Lang } from "./i18n";

export interface SourceRecord {
  id: string;
  citation?: number | null;
  company?: string | null;
  ticker?: string | null;
  document?: string | null;
  source_id?: string | null;
  form?: string | null;
  period?: string | null;
  filed?: string | null;
  page?: number | null;
  section?: string | null;
  section_path?: string | null;
  metric?: string | null;
  metric_id?: string | null;
  value?: string | null;
  cell_text?: string | null;
  unit?: string | null;
  original_scale?: string | null;
  scope?: string | null;
  accounting_regime?: string | null;
  table_title?: string | null;
  row_label?: string | null;
  column_header?: string | null;
  excerpt?: string | null;
  quoted_span?: string | null;
  accession?: string | null;
  tag?: string | null;
  revision?: string | null;
  url?: string | null;
  official_url?: string | null;
  local_url?: string | null;
  local_pdf_url?: string | null;
  facts_url?: string | null;
  crop_image_url?: string | null;
  extraction_method?: string | null;
  bbox?: number[] | null;
  page_width?: number | null;
  page_height?: number | null;
  content_sha256?: string | null;
  cik?: string | null;
  market?: string | null;
}

export interface CellRecord {
  cell_id?: string;
  ticker?: string;
  company?: string;
  issuer_query?: string;
  metric_id?: string;
  fiscal_period?: string;
  period_end?: string;
  reporting_scope?: string;
  accounting_basis?: string;
  value?: string | number | null;
  display_value?: string | null;
  unit?: string | null;
  status?: string;
  filing_id?: string;
  source_ids?: string[];
  reason?: string;
}

export interface CalculationRecord {
  id: string;
  operation: string;
  period?: string | null;
  formula: string;
  result: string | number;
  unit?: string | null;
  status?: string;
  rounding?: string;
  inputs?: { source_id?: string; value: string | number; role?: string }[];
}

export interface NormalizedResearchResult {
  rankingSuppressed?: boolean;
  status: string;
  answer: string;
  route: string;
  source_mode: string;
  knowledge_as_of: string | null;
  sources: SourceRecord[];
  cells: CellRecord[];
  calculations: CalculationRecord[];
  coverage: { company?: string; metric?: string; period?: string; status: string; reason?: string; source_ids?: string[] }[];
  coverage_issues: string[];
  attempts: { stage: string; status: string; searches: number; tools: number; candidates: number; issues: string[] }[];
  scopes: { company?: string; metric?: string; period?: string; availability?: string; documents?: number }[];
  verification: {
    disposition: string;
    reason_codes: string[];
    claims: { status: string; statement?: string; citation_status?: string; reason_codes?: string[]; source_ids?: string[]; calculation_id?: string }[];
  };
  usage: { retrieval_calls: number; tool_calls: number; llm_calls: number; wall_time_ms: number };
  meta: { company: string; period: string; document: string; market: string };
}

export interface WorkspaceInfo {
  bundle: boolean;
  research_lab: boolean;
  live_sec_enabled: boolean;
  vn_enabled: boolean;
  metadata_backend?: string;
  retrieval_backend?: string;
  companies?: string[];
  archive_filings?: { id: string; company: string; form: string; period: string | null; url: string | null }[];
  filings?: {
    id: string; ticker: string; company: string; period: string; form: string; aliases?: string[];
    filed: string; accession: string; url: string;
    figures: { metric: string; amount: string; currency: string; period_end: string; tag: string }[];
  }[];
  documents?: number;
  cutoff?: string;
  retrieval_policy?: string;
  answer_model?: string | null;
  translation_model?: string | null;
  available_policies?: { policy: string; label: string }[];
  unavailable_policies?: { policy: string; label: string; reason: string }[];
  examples?: { question: string; mode: string }[];
  comparison_examples?: { label: string; question: string; mode: string; challenger: string }[];
}

export interface VnSourceItem {
  source_id: string;
  version_id: string;
  issuer: string;
  venue?: string | null;
  document_kind: string;
  scope: string;
  period_end: string;
  published_on_vn?: string | null;
  assurance_status?: string;
  accounting_regime?: string;
  source_type?: string;
  content_sha256?: string;
  pdf_pages?: number;
  cached_locally: boolean;
  local_pdf_url?: string | null;
  official_url?: string | null;
}

export interface VnTop50Filing {
  source_id: string;
  fiscal_year: number;
  cached_locally?: boolean;
  local_pdf_url?: string | null;
  document_kind?: string;
  scope?: string;
  published_on_vn?: string | null;
}

export interface VnTop50Company {
  industry_vi?: string;
  venue?: string;
  ticker: string;
  name: string;
  sector?: string;
  filings?: VnTop50Filing[];
}

export interface VnHoseFilingItem {
  source_id: string;
  ticker: string;
  fiscal_year: number;
  fiscal_period: string;
  file_name: string;
  title?: string;
  document_kind?: string;
  scope?: string;
  period_end?: string;
  published_on_vn?: string;
  pdf_url?: string;
  cached_locally?: boolean;
  local_pdf_url?: string | null;
}

export interface QuotaBucketStatus {
  limit: number;
  used: number;
  remaining: number;
  window_seconds: number;
}

export interface QuotaSnapshot {
  buckets: Record<string, QuotaBucketStatus>;
  security: {
    loopback_only: boolean;
    origin_host_lock: boolean;
    csp_enforced: boolean;
    x_frame_options: string;
    permissions_policy: string;
    pdf_magic_validation: boolean;
    max_upload_mb: number;
    fail_closed_gate: boolean;
    assistant_llm_configured: boolean;
  };
}

export interface IssuerSuggestion {
  ticker: string;
  cik: string;
  title: string;
}

export interface AssistantContext {
  issuer: string;
  period: string;
  scope: "parent" | "consolidated" | null;
  metric: string;
  source_mode: "frozen" | "live_sec" | "vn_filings";
}

export interface AssistantApiResponse {
  mode: "groq_copilot" | "local_copilot" | "research" | "filings";
  research?: { question: string; source_mode: AssistantContext["source_mode"] };
  context?: AssistantContext;
  route?: "research" | "guides" | "settings" | "companies" | "compare" | "documents";
  sources?: SourceRecord[];
  references?: string[];
  llm_available: boolean;
  model?: string;
  reply: string | null;
  workspace_summary?: {
    sec_companies?: string[];
    vn_cached_issuers?: string[];
    live_sec_enabled?: boolean;
    vn_enabled?: boolean;
  };
}

export function normalizeResearchResult(raw: any, meta: { source_mode?: string; knowledge_as_of?: string } = {}): NormalizedResearchResult {
  const r = raw && typeof raw === "object" ? raw : {};
  const sources: SourceRecord[] = Array.isArray(r.sources) ? r.sources : [];
  const cells: CellRecord[] = Array.isArray(r.cells) ? r.cells : [];
  const calculations: CalculationRecord[] = Array.isArray(r.calculations) ? r.calculations : [];
  const coverage = Array.isArray(r.coverage) ? r.coverage : [];
  const coverage_issues = Array.isArray(r.coverage_issues) ? r.coverage_issues : [];
  const attempts = Array.isArray(r.attempts) ? r.attempts : [];
  const scopes = Array.isArray(r.scopes) ? r.scopes : [];
  const verification = r.verification && typeof r.verification === "object"
    ? {
        disposition: String(r.verification.disposition || r.status || "UNVERIFIED"),
        reason_codes: Array.isArray(r.verification.reason_codes) ? r.verification.reason_codes : [],
        claims: Array.isArray(r.verification.claims) ? r.verification.claims : [],
      }
    : { disposition: String(r.status || "UNVERIFIED"), reason_codes: [], claims: [] };
  const usage = r.usage && typeof r.usage === "object"
    ? {
        retrieval_calls: Number(r.usage.retrieval_calls || 0),
        tool_calls: Number(r.usage.tool_calls || 0),
        llm_calls: Number(r.usage.llm_calls || 0),
        wall_time_ms: Number(r.usage.wall_time_ms ?? r.elapsed_ms ?? 0),
      }
    : { retrieval_calls: 0, tool_calls: 0, llm_calls: 0, wall_time_ms: Number(r.elapsed_ms || 0) };

  const firstCell = cells[0] || {};
  const firstSrc = sources.find((s) => s.local_pdf_url || s.local_url || s.page != null) || sources[0] || ({} as SourceRecord);
  const firstScope = scopes[0] || {};

  return {
    rankingSuppressed: r.chart_spec?.ranking_suppressed === true,
    status: String(r.status || "UNVERIFIED").toUpperCase(),
    answer: String(r.answer || ""),
    route: String(r.route || (r.market === "VN" ? "VN_VAS" : "STANDARD")),
    source_mode: String(r.source_mode || meta.source_mode || "frozen"),
    knowledge_as_of: r.knowledge_as_of || meta.knowledge_as_of || null,
    sources,
    cells,
    calculations,
    coverage,
    coverage_issues,
    attempts,
    scopes,
    verification,
    usage,
    meta: {
      company: String(firstCell.company || firstCell.ticker || firstSrc.company || firstSrc.ticker || firstScope.company || ""),
      period: String(firstCell.fiscal_period || firstSrc.period || firstScope.period || ""),
      document: String(firstSrc.document || firstSrc.source_id || firstSrc.form || ""),
      market: String(r.market || (r.source_mode === "vn_filings" ? "VN" : "US")),
    },
  };
}

export function classifyError(err: unknown, lang: Lang): { kind: string; message: string } {
  if (err && typeof err === "object" && "name" in err && (err as { name: string }).name === "AbortError") {
    return {
      kind: "cancelled",
      message: lang === "vi"
        ? "Đã dừng nhận luồng kết quả phía trình duyệt. Tác vụ đã gửi có thể vẫn đang hoàn tất trên máy chủ cục bộ."
        : "Response stream stopped on the client. Any backend task already started may still complete on the local server.",
    };
  }
  const msg = err instanceof Error ? err.message : String(err || "");
  if (/Research could not finish/i.test(msg)) {
    return {
      kind: "server",
      message: lang === "vi" ? "Máy chủ không thể xử lý xong câu hỏi này. Vui lòng thử lại." : msg,
    };
  }
  if (/Failed to fetch|network ?error|Load failed|stream ended before|connection reset|terminated/i.test(msg)) {
    return {
      kind: "network",
      message: lang === "vi"
        ? "Kết nối với FiSco bị gián đoạn. Câu hỏi vẫn còn trong ô nhập. Hãy thử lại khi máy chủ sẵn sàng."
        : "The connection to FiSco was interrupted. Your question is still in the editor. Retry when the server is ready.",
    };
  }
  if (/Rate limit exceeded|429/i.test(msg)) {
    return {
      kind: "rate_limited",
      message: lang === "vi"
        ? `Hệ thống đang kích hoạt giới hạn tốc độ chống spam. ${msg}`
        : `Anti-spam rate limit active. ${msg}`,
    };
  }
  if (/Another question is running/i.test(msg)) {
    return {
      kind: "busy",
      message: lang === "vi"
        ? "Máy chủ vẫn đang bận sau 10 phút chờ. Câu hỏi này chưa được chạy. Hãy thử lại sau."
        : "The workspace is still busy after ten minutes. This question has not run. Please retry later.",
    };
  }
  if (/Live SEC mode is not enabled/i.test(msg)) {
    return {
      kind: "live_sec_disabled",
      message: lang === "vi"
        ? "Chế độ SEC EDGAR trực tiếp chưa được bật. Hãy chuyển sang Báo cáo sẵn có hoặc Báo cáo Việt Nam."
        : "Live SEC EDGAR is not enabled in this session. Switch to Available filings or Vietnamese filings, or launch with -LiveSEC.",
    };
  }
  return {
    kind: "general",
    message: msg || (lang === "vi" ? "Không thể hoàn tất phân tích. Vui lòng thử lại." : "Research could not complete. Please retry."),
  };
}

async function getJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const resp = await fetch(url, { signal });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.message || data.error || `Request failed (${resp.status}).`);
  return data as T;
}

async function postJson<T>(url: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.message || data.error || `Request failed (${resp.status}).`);
  return data as T;
}

export interface VnUploadMetadata {
  issuer: string;
  period_end: string;
  scope: "consolidated" | "parent";
}

export const Api = {
  loadWorkspace: () => getJson<WorkspaceInfo>("/api/workspace"),
  loadQuota: () => getJson<QuotaSnapshot>("/api/quota"),
  askAssistant: (body: { message: string; route: string; language: string; history?: { role: string; text: string }[]; context?: AssistantContext | null }, signal?: AbortSignal) =>
    postJson<AssistantApiResponse>("/api/assistant", body, signal),
  loadVnSources: () => getJson<{ enabled: boolean; sources: VnSourceItem[] }>("/api/vn/sources"),
  loadVnTop50: () => getJson<{ enabled: boolean; companies: VnTop50Company[] }>("/api/vn/top50"),
  suggestIssuers: (q: string, limit = 12) =>
    getJson<{ suggestions: IssuerSuggestion[] }>(
      `/api/issuers/suggest?q=${encodeURIComponent(q.trim())}&limit=${limit}`,
    ),
  listVnHoseFilings: (ticker: string) =>
    getJson<{ enabled: boolean; ticker: string; filings: VnHoseFilingItem[] }>(
      `/api/vn/hose/filings?ticker=${encodeURIComponent(ticker.trim().toUpperCase())}`,
    ),
  fetchVnFiling: (body: { source_id?: string; ticker?: string; fiscal_year?: number }) =>
    postJson<{ event: any; version: any; local_pdf_url: string }>("/api/vn/fetch", body),
  readEvidence: (body: Record<string, unknown>) => postJson<{ blocks?: { section_heading?: string; text?: string; excerpt?: string }[] }>("/api/evidence/read", body),
  comparePolicies: (body: Record<string, unknown>) => postJson<any>("/api/research/compare", body),
  runPeerGrid: (body: Record<string, unknown>) => postJson<any>("/api/peer-grid", body),
  runScenario: (body: Record<string, unknown>) => postJson<any>("/api/scenarios", body),
  runForecast: (body: Record<string, unknown>) => postJson<any>("/api/forecast", body),
  runFilingDiff: (body: Record<string, unknown>) => postJson<any>("/api/filing-diff", body),
  explainMarginChange: (body: Record<string, unknown>) => postJson<any>("/api/v1/explain-margin-change", body),
  explainVariance: (body: Record<string, unknown>) => postJson<any>("/api/variance/explain", body),
  evaluateAlertRules: (body: Record<string, unknown>) => postJson<any>("/api/alerts/rules/evaluate", body),

  async postBlob(url: string, body: unknown, filename: string) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.message || err.error || `Export failed (${resp.status}).`);
    }
    const blob = await resp.blob();
    const dlUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = dlUrl;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(dlUrl), 5000);
  },

  async exportOnePager(body: Record<string, unknown>) {
    const resp = await fetch("/api/export/one-pager", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) throw new Error("Unable to generate Executive One-Pager.");
    const htmlDoc = await resp.text();
    const blob = new Blob([htmlDoc], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    window.open(url, "_blank", "noopener");
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  },

  async uploadVnPdf(file: File, metadata: VnUploadMetadata) {
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let binary = "";
    for (let i = 0; i < bytes.length; i += 8192) {
      binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
    }
    return postJson<{ version: { source_id: string } }>("/api/vn/upload", {
      filename: file.name,
      pdf_base64: btoa(binary),
      ...metadata,
    });
  },

  async streamResearch(
    payload: { question: string; mode: string; language: string; source_mode: string; knowledge_as_of?: string; selected_source_id?: string },
    opts: { signal?: AbortSignal; onProgress?: (stage: string) => void } = {},
  ): Promise<NormalizedResearchResult> {
    // Only an explicit busy rejection is safe to retry. A broken stream may
    // already have initiated a paid request, so never replay it automatically.
    const send = () => fetch("/api/research", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: opts.signal,
    });
    // Cold OCR on a pair of scanned filings can occupy the workspace for several minutes.
    const deadline = Date.now() + 600_000;
    let delay = 1000;
    let resp = await send();
    while (resp.status === 409 && Date.now() + delay <= deadline) {
      const busy = await resp.clone().json().catch(() => null);
      if (!/Another question is running/i.test(busy?.message || busy?.error || "")) break;
      opts.onProgress?.("waiting_for_workspace");
      await new Promise<void>((resolve, reject) => {
        const stop = () => {
          window.clearTimeout(timer);
          reject(new DOMException("Stopped", "AbortError"));
        };
        const timer = window.setTimeout(() => {
          opts.signal?.removeEventListener("abort", stop);
          resolve();
        }, delay);
        if (opts.signal?.aborted) stop();
        else opts.signal?.addEventListener("abort", stop, { once: true });
      });
      delay = Math.min(10000, delay * 2);
      resp = await send();
    }
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.message || err.error || `Request failed (${resp.status}).`);
    }
    if (!resp.body) throw new Error("Response stream unavailable.");
    const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = "";
    let result: any = null;
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        pending += value;
        const lines = pending.split("\n");
        pending = lines.pop() ?? "";
        for (const line of lines) {
          if (!line.trim()) continue;
          const ev = JSON.parse(line);
          if (ev.type === "error") throw new Error(ev.message || "Research error.");
          if (ev.type === "progress" && ev.stage && opts.onProgress) opts.onProgress(String(ev.stage));
          // A complete terminal event is authoritative even if the proxy
          // closes the connection before sending the final HTTP chunk.
          if (ev.type === "result" && ev.result) return normalizeResearchResult(ev.result, payload);
        }
      }
      if (pending.trim()) {
        const ev = JSON.parse(pending.trim());
        if (ev.type === "error") throw new Error(ev.message || "Research error.");
        if (ev.type === "result") result = ev.result;
      }
    } finally {
      reader.releaseLock();
    }
    if (!result) throw new Error("The research stream ended before a result arrived.");
    return normalizeResearchResult(result, payload);
  },
};
