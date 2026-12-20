import { CURATED_US_SEC_ISSUERS, annualYears, livePeriods, vnReportQuestion } from "../lib/issuers";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { type ColumnDef } from "@tanstack/react-table";
import {
  ArrowRight,
  StopCircle,
  Upload,
  BookOpen,
  Check,
  CheckCircle2,
  AlertTriangle,
  Copy,
  Download,
  Bookmark,
  ExternalLink,
  Eye,
  Calculator,
  FileText,
  Loader2,
  ChevronDown,
  Building2,
  X,
  Info,
} from "lucide-react";
import {
  Api,
  type CellRecord,
  type NormalizedResearchResult,
  type SourceRecord,
  type WorkspaceInfo,
  type VnSourceItem,
  type VnTop50Company,
} from "@/lib/api";
import { FRIENDLY_REASONS, type Lang, STAGE_LABELS, tr } from "@/lib/i18n";
import { downloadCsvFile, formatLocaleNumber, humanizeCode } from "@/lib/utils";
import { Badge, Button, HighlightedExcerpt, MetricTooltip, Panel } from "@/components/ui/primitives";
import { FinancialTable } from "@/components/FinancialTable";
import { HorizontalComparisonChart } from "@/components/FinancialChart";
import { AnimatedSwap, GlidingTabBar, TextShimmer } from "@/components/ArcMotion";
import { VnUploadDialog } from "@/components/VnUploadDialog";

export type ResearchLifecycle =
  | "IDLE"
  | "VALIDATING"
  | "RESOLVING_COMPANY"
  | "LOCATING_DOCUMENTS"
  | "RETRIEVING_EVIDENCE"
  | "READING_DOCUMENTS"
  | "EXTRACTING_FINANCIAL_DATA"
  | "CALCULATING"
  | "GENERATING"
  | "VERIFYING"
  | "COMPLETE"
  | "PARTIAL"
  | "INSUFFICIENT_EVIDENCE"
  | "CANCELLED"
  | "ERROR";

export function isRunningLifecycle(l: ResearchLifecycle): boolean {
  return ![
    "IDLE",
    "COMPLETE",
    "PARTIAL",
    "INSUFFICIENT_EVIDENCE",
    "CANCELLED",
    "ERROR",
  ].includes(l);
}

export function lifecycleLabel(l: ResearchLifecycle, lang: Lang): string {
  const map: Record<ResearchLifecycle, { en: string; vi: string }> = {
    IDLE: { en: "Ready", vi: "Sẵn sàng" },
    VALIDATING: { en: "Analyzing", vi: "Đang phân tích" },
    RESOLVING_COMPANY: { en: "Resolving issuer", vi: "Đang định danh" },
    LOCATING_DOCUMENTS: { en: "Locating filings", vi: "Đang tìm báo cáo" },
    RETRIEVING_EVIDENCE: { en: "Retrieving evidence", vi: "Đang truy xuất nguồn" },
    READING_DOCUMENTS: { en: "Reading filing", vi: "Đang đọc tài liệu" },
    EXTRACTING_FINANCIAL_DATA: { en: "Extracting tables", vi: "Đang bóc tách bảng" },
    CALCULATING: { en: "Calculating", vi: "Đang tính Decimal" },
    GENERATING: { en: "Formatting note", vi: "Đang hoàn thiện" },
    VERIFYING: { en: "Verifying claims", vi: "Đang kiểm chứng" },
    COMPLETE: { en: "Complete", vi: "Hoàn tất" },
    PARTIAL: { en: "Partial", vi: "Một phần" },
    INSUFFICIENT_EVIDENCE: { en: "Abstained", vi: "Thiếu bằng chứng" },
    CANCELLED: { en: "Stopped", vi: "Đã dừng" },
    ERROR: { en: "Error", vi: "Lỗi" },
  };
  return map[l]?.[lang] || humanizeCode(l);
}

export function mapStageToLifecycle(stage: string): ResearchLifecycle {
  const s = stage.toLowerCase();
  if (s === "waiting_for_workspace" || s.includes("understand") || s.includes("validat")) return "VALIDATING";
  if (s.includes("identif") || s.includes("issuer") || s.includes("company")) return "RESOLVING_COMPANY";
  if (s.includes("check_sec") || s.includes("acquir") || s.includes("locat")) return "LOCATING_DOCUMENTS";
  if (s.includes("search") || s.includes("retriev")) return "RETRIEVING_EVIDENCE";
  if (s.includes("index") || s.includes("read")) return "READING_DOCUMENTS";
  if (s.includes("table") || s.includes("extract") || s.includes("coverage")) return "EXTRACTING_FINANCIAL_DATA";
  if (s.includes("calc")) return "CALCULATING";
  if (s.includes("claim") || s.includes("verif")) return "VERIFYING";
  if (s.includes("final") || s.includes("generat")) return "GENERATING";
  return "RETRIEVING_EVIDENCE";
}

export interface ResearchSessionState {
  lifecycle: ResearchLifecycle;
  question: string;
  submittedQuestion?: string;
  selectedTicker?: string;
  selectedCompany: string;
  selectedMarket: "" | "US" | "VN";
  reportingPeriod: string;
  sourceMode: string;
  searchMode: string;
  answerLanguage: string;
  selectedVnSourceId: string;
  knowledgeAsOf: string;
  elapsedSec: number;
  stages: string[];
  result: NormalizedResearchResult | null;
  error: { kind: string; message: string } | null;
}

export function DispositionBadge({ status, lang }: { status: string; lang: Lang }) {
  const s = String(status || "UNVERIFIED").toUpperCase();
  const map: Record<string, { label: string; tone: "positive" | "warning" | "negative" }> = {
    VERIFIED: { label: tr(lang, "statusVerified"), tone: "positive" },
    PARTIAL: { label: tr(lang, "statusPartial"), tone: "warning" },
    ABSTAIN: { label: tr(lang, "statusAbstain"), tone: "warning" },
    UNSUPPORTED: { label: tr(lang, "statusUnsupported"), tone: "warning" },
    REJECTED: { label: tr(lang, "statusRejected"), tone: "negative" },
  };
  const cfg = map[s] || { label: humanizeCode(s), tone: "warning" as const };
  return (
    <Badge tone={cfg.tone}>
      {s === "VERIFIED" ? <CheckCircle2 className="w-3.5 h-3.5" /> : <AlertTriangle className="w-3.5 h-3.5" />}
      {cfg.label}
    </Badge>
  );
}

function friendlyReason(code: string, lang: Lang): string {
  const rec = FRIENDLY_REASONS[code];
  return rec ? rec[lang] : humanizeCode(code);
}

function buildMarkdown(q: string, r: NormalizedResearchResult): string {
  const lines: string[] = [];
  if (q) lines.push(`### ${q}`, "");
  const meta = [r.meta.company, r.meta.period, r.meta.document].filter(Boolean).join(" · ");
  if (meta) lines.push(`*${meta}*`, "");
  lines.push(r.answer, "");
  if (r.calculations.length) {
    lines.push("#### Calculations");
    for (const c of r.calculations) {
      lines.push(`- ${humanizeCode(c.operation)}: \`${c.formula}\` = **${c.result}${c.unit === "%" ? "%" : c.unit ? ` ${c.unit}` : ""}**`);
    }
    lines.push("");
  }
  const cited = r.sources.filter((s) => s.citation);
  if (cited.length) {
    lines.push("#### Supporting Sources");
    for (const s of cited) {
      lines.push(`- [Source ${s.citation}] ${[s.company || s.ticker, s.document || s.form, s.period, s.page != null ? `p.${s.page}` : null].filter(Boolean).join(" · ")}`);
    }
  }
  return lines.join("\n");
}

export function ResearchComposer({
  state,
  lang,
  workspace,
  vnSources,
  vnTop50,
  compact = false,
  onChange,
  onSubmit,
  onStop,
  onOpenTemplates,
  onUploadedPdf,
  onToast,
}: {
  state: ResearchSessionState;
  lang: Lang;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  vnTop50: VnTop50Company[];
  compact?: boolean;
  onChange: (patch: Partial<ResearchSessionState>) => void;
  onSubmit: (overrideQ?: string) => void;
  onStop: () => void;
  onOpenTemplates: () => void;
  onUploadedPdf: (sourceId: string) => void;
  onToast: (msg: string) => void;
}) {
  const isVi = lang === "vi";
  const isRunning = isRunningLifecycle(state.lifecycle);
  const liveSecEnabled = Boolean(workspace?.live_sec_enabled);
  const vnEnabled = workspace?.vn_enabled !== false;
  const composingRef = useRef(false);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const companyMenuRef = useRef<HTMLDivElement | null>(null);
  const [companyMenuOpen, setCompanyMenuOpen] = useState(false);
  const [companyQuery, setCompanyQuery] = useState("");
  const [liveSecMatches, setLiveSecMatches] = useState<{ ticker: string; cik: string; title: string }[]>([]);
  const [showCutoffTip, setShowCutoffTip] = useState(false);

  // Close company dropdown when clicking outside so popovers never linger over controls
  useEffect(() => {
    if (!companyMenuOpen) return;
    const onDown = (ev: MouseEvent) => {
      if (companyMenuRef.current && !companyMenuRef.current.contains(ev.target as Node)) {
        setCompanyMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [companyMenuOpen]);

  // Live debounced SEC EDGAR issuer autocomplete (covers ~10,000+ US companies when typing!)
  useEffect(() => {
    const q = companyQuery.trim();
    if (!companyMenuOpen || !liveSecEnabled || q.length < 1) {
      setLiveSecMatches([]);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      Api.suggestIssuers(q, 10)
        .then((res) => {
          if (!cancelled) setLiveSecMatches(res.suggestions || []);
        })
        .catch(() => {
          if (!cancelled) setLiveSecMatches([]);
        });
    }, 160);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [companyQuery, companyMenuOpen, liveSecEnabled]);

  const companies = useMemo(() => {
    const map = new Map<string, { ticker: string; name: string; market: "US" | "VN"; sourceMode: string; aliases?: string[] }>();
    for (const {ticker, company: name, aliases} of workspace?.filings || []) {
      if (ticker) map.set(`US:${ticker}`, { ticker, name, aliases, market: "US", sourceMode: "frozen" });
    }
    if (liveSecEnabled) {
      for (const {ticker: tk, name: nm} of CURATED_US_SEC_ISSUERS) {
        if (!map.has(`US:${tk}`)) map.set(`US:${tk}`, { ticker: tk, name: nm, market: "US", sourceMode: "live_sec" });
      }
      for (const s of liveSecMatches) {
        if (!map.has(`US:${s.ticker}`)) {
          map.set(`US:${s.ticker}`, { ticker: s.ticker, name: s.title, market: "US", sourceMode: "live_sec" });
        }
      }
    }
    for (const s of vnSources) {
      map.set(`VN:${s.issuer}`, { ticker: s.issuer, name: s.issuer, market: "VN", sourceMode: "vn_filings" });
    }
    for (const co of vnTop50) {
      map.set(`VN:${co.ticker}`, { ticker: co.ticker, name: co.name, market: "VN", sourceMode: "vn_filings" });
    }
    return [...map.values()];
  }, [workspace, vnSources, vnTop50, liveSecMatches, liveSecEnabled]);

  const companyOptions = useMemo(() => {
    const q = companyQuery.trim().toLowerCase();
    const market = state.sourceMode === "vn_filings" ? "VN" : "US";
    const all = [...companies].sort((a, b) => Number(b.market === market) - Number(a.market === market));
    if (!q) return all;
    return all.filter((c) => `${c.ticker} ${c.name} ${c.market}`.toLowerCase().includes(q)).slice(0, 20);
  }, [companies, companyQuery, state.sourceMode]);

  const periods = useMemo(() => {
    const options = new Set<string>();
    if (state.sourceMode === "vn_filings") {
      for (const co of vnTop50) for (const year of annualYears(co)) options.add("FY" + year);
      for (const d of vnSources) if (d.period_end?.endsWith("-12-31")) options.add("FY" + d.period_end.slice(0, 4));
    } else if (state.sourceMode === "live_sec") {
      for (const period of livePeriods()) options.add(period);
    } else {
      const docs = state.sourceMode === "archive" ? workspace?.archive_filings : workspace?.filings;
      for (const doc of docs || []) if (doc.period) options.add(doc.period);
    }
    return [...options].sort().reverse();
  }, [workspace, state.sourceMode, vnSources, vnTop50]);

  function mentionedCompanies(question: string) {
    const matchesName = (name: string) => {
      const escaped = name.replace(/[.*+?^$(){}|[\]\\]/g, "\$&");
      return name.length >= 3 && new RegExp("(?<![\\p{L}\\d])" + escaped + "(?![\\p{L}\\d])", "iu").test(question);
    };
    const tokens = new Set(question.match(/[\p{L}\d]+/gu));
    const tickers = new Set([...tokens].map(t => t.toUpperCase()));
    return companies.filter(co => {
      if (co.market === "VN" && !vnEnabled) return false;
      const ambiguous = co.ticker.length <= 2 || ["COST", "BID", "GAS", "POW", "REE", "VND", "HCM"].includes(co.ticker);
      const explicit = ambiguous ? tokens.has(co.ticker) : tickers.has(co.ticker);
      const shortName = co.name.replace(/,?\s+(Inc\.?|Incorporated|Corporation|Corp\.?)$/i, "").replace(/\s+Systems$/i, "");
      const named = co.name !== co.ticker && (matchesName(co.name) ||
        (co.market === "US" && (co.aliases?.filter(a => a.toUpperCase() !== co.ticker).some(matchesName)
          ?? (shortName.length >= 4 && matchesName(shortName)))));
      if (co.ticker === "VND" && /(?:triệu|tỷ|đơn vị|bằng|in)\s+VND\b/i.test(question)) return named;
      if (co.ticker === "HCM" && /(?:TP\.?|tại|thành phố)\s+HCM\b/i.test(question)) return named;
      return explicit || named;
    });
  }

  function editQuestion(question: string) {
    const mentioned = mentionedCompanies(question);
    const patch: Partial<ResearchSessionState> = { question };
    if (mentioned.length) {
      // Never put an earlier issuer in front of a new, explicit question.
      patch.selectedTicker = patch.selectedCompany = patch.selectedMarket = "";
      const pinned = vnOptions.find(opt => opt.id === state.selectedVnSourceId);
      if (state.sourceMode === "vn_filings" && state.selectedVnSourceId && (!pinned || mentioned.some(co => co.ticker !== pinned.ticker))) {
        patch.selectedVnSourceId = "";
      }
      const first = mentioned[0];
      if (mentioned.every(c => c.market === first.market) &&
          ((first.market === "VN") !== (state.sourceMode === "vn_filings") ||
           (state.sourceMode === "frozen" && mentioned.some(c => c.sourceMode === "live_sec")))) {
        patch.sourceMode = mentioned.find(c => c.sourceMode === "live_sec")?.sourceMode || first.sourceMode;
      }
    }
    onChange(patch);
  }

  const vnOptions = useMemo(() => {
    const seen = new Set<string>();
    const list: { id: string; label: string; ticker: string }[] = [];
    for (const s of vnSources) {
      if (!s.source_id || !s.cached_locally || seen.has(s.source_id)) continue;
      seen.add(s.source_id);
      const tag = s.cached_locally ? (isVi ? "[Sẵn sàng]" : "[Ready]") : "[HOSE]";
      list.push({ id: s.source_id, ticker: s.issuer, label: `${tag} ${s.issuer} · ${s.period_end || s.document_kind}` });
    }
    for (const co of vnTop50) {
      for (const f of co.filings || []) {
        if (!f.cached_locally || seen.has(f.source_id)) continue;
        seen.add(f.source_id);
        const tag = isVi ? "[Sẵn sàng]" : "[Ready]";
        list.push({ id: f.source_id, ticker: co.ticker, label: tag + " " + co.ticker + " · " + co.name + " (" + f.fiscal_year + ")" });
      }
    }
    return list;
  }, [vnSources, vnTop50, isVi]);

  return (
    <>
      {pendingFile && (
        <VnUploadDialog
          file={pendingFile}
          isVi={isVi}
          onDismiss={() => setPendingFile(null)}
          onUploaded={(sourceId) => {
            setPendingFile(null);
            onUploadedPdf(sourceId);
            onToast(isVi ? "Đã lưu báo cáo." : "Report saved.");
          }}
        />
      )}
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (!isRunning) onSubmit();
      }}
      className="rounded-[14px] border border-[var(--border-strong)] bg-[var(--bg-surface)] fisco-rim-card focus-within:border-[var(--border-focus)] focus-within:ring-3 focus-within:ring-[var(--brand-subtle)] transition-all duration-200"
    >
      {state.selectedCompany && (
        <div className="px-4 pt-2.5 flex items-center justify-between gap-2 text-xs">
          <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[var(--brand-subtle)] border border-[var(--brand-subtle-border)] text-[var(--brand-subtle-ink)] font-medium">
            <Building2 className="w-3.5 h-3.5" />
            <span>{state.selectedCompany}</span>
            {state.selectedMarket && <span className="opacity-75">· {state.selectedMarket === "VN" ? "Vietnam" : "United States"}</span>}
            {state.reportingPeriod && <span className="font-mono-code opacity-80">· {state.reportingPeriod}</span>}
            <button
              type="button"
              disabled={isRunning}
              aria-label={isVi ? "Xóa ngữ cảnh công ty" : "Remove selected company"}
              onClick={() => onChange({ selectedCompany: "", selectedTicker: "", selectedMarket: "", reportingPeriod: "" })}
              className="ml-1 inline-flex items-center text-current bg-transparent border-0 p-0 cursor-pointer hover:opacity-70"
            >
              <X className="w-3 h-3" />
            </button>
          </div>
          <span className="text-[11px] text-[var(--ink-muted)]">
            {isVi ? "Chỉ áp dụng cho phiên này" : "Scoped to active session only"}
          </span>
        </div>
      )}
      <textarea
        id="research-question-input"
        rows={compact ? 2 : 3}
        maxLength={1000}
        readOnly={isRunning}
        value={state.question}
        onCompositionStart={() => { composingRef.current = true; }}
        onCompositionEnd={() => { composingRef.current = false; }}
        onChange={(e) => editQuestion(e.target.value)}
        onKeyDown={(e) => {
          if (composingRef.current || e.nativeEvent.isComposing || e.keyCode === 229) return;
          if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
            e.preventDefault();
            if (!isRunning) onSubmit();
          } else if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            if (!isRunning) onSubmit();
          }
        }}
        placeholder={tr(lang, "composerPlaceholder")}
        aria-label={isVi ? "Câu hỏi nghiên cứu tài chính" : "Financial research question"}
        className="w-full px-4 pt-3.5 pb-2 bg-transparent border-0 text-[15px] leading-relaxed text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] resize-none focus:outline-none"
      />

      {state.sourceMode === "vn_filings" && !state.selectedCompany && !state.selectedVnSourceId &&
        state.question.trim() && !isRunning && !mentionedCompanies(state.question).length && (
          <p className="px-4 pb-2 text-xs text-[var(--ink-secondary)]">
            {isVi ? "Chọn doanh nghiệp bên dưới hoặc nhập mã cổ phiếu trong câu hỏi, ví dụ FPT."
                  : "Choose a company below or include a ticker such as FPT in the question."}
          </p>
        )}
      <div className="px-3 py-2.5 border-t border-[var(--border-default)] flex items-center justify-between gap-2.5 flex-wrap">
        <div className="flex items-center flex-wrap gap-1.5 min-w-0 flex-1">
          {/* Searchable Company Combobox (Section 11.5 — live 10,000+ SEC + 50 VN HOSE) */}
          <div ref={companyMenuRef} className="relative">
            <button
              type="button"
              role="combobox"
              aria-expanded={companyMenuOpen}
              aria-label={isVi ? "Chọn doanh nghiệp" : "Select company"}
              disabled={isRunning}
              onClick={() => setCompanyMenuOpen((v) => !v)}
              className="h-8 px-2.5 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:border-[var(--border-strong)] text-xs font-medium text-[var(--ink-secondary)] inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Building2 className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
              <span className="max-w-[130px] truncate">{state.selectedCompany || (isVi ? "Doanh nghiệp" : "Company")}</span>
              <ChevronDown className="w-3 h-3 opacity-70" />
            </button>
            {companyMenuOpen && (
              <div className="absolute left-0 top-full mt-1.5 w-[310px] z-40 rounded-[10px] border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-xl p-2 space-y-1.5">
                <input
                  autoFocus
                  type="search"
                  value={companyQuery}
                  onChange={(e) => setCompanyQuery(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Escape") setCompanyMenuOpen(false); }}
                  placeholder={isVi ? "Tìm mã hoặc tên công ty…" : "Search ticker or company…"}
                  className="w-full h-8 px-2.5 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-surface)] text-xs text-[var(--ink-primary)] focus:outline-none focus:border-[var(--border-focus)]"
                />
                <div className="max-h-[220px] overflow-y-auto space-y-0.5">
                  {companyOptions.map((co) => (
                    <button
                      key={`${co.market}-${co.ticker}`}
                      type="button"
                      onClick={() => {
                        if (mentionedCompanies(state.question).some(c => c.ticker !== co.ticker)) {
                          onToast(isVi ? "Hãy sửa mã doanh nghiệp trong câu hỏi trước khi đổi công ty."
                                       : "Edit the ticker in the question before switching companies.");
                          return;
                        }
                        onChange({
                          selectedCompany: co.name,
                          selectedTicker: co.ticker,
                          selectedMarket: co.market,
                          sourceMode: co.sourceMode,
                        });
                        setCompanyMenuOpen(false);
                        setCompanyQuery("");
                      }}
                      className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-[6px] border-0 bg-transparent hover:bg-[var(--brand-subtle)] text-left cursor-pointer text-xs"
                    >
                      <span className="flex items-center gap-2 min-w-0">
                        <strong className="font-mono-code text-[var(--ink-primary)] shrink-0">{co.ticker}</strong>
                        <span className="truncate text-[var(--ink-secondary)]">{co.name}</span>
                      </span>
                      <span className="text-[10.5px] text-[var(--ink-muted)] shrink-0">{co.market === "VN" ? "Vietnam" : "US"}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          <select
            aria-label={isVi ? "Kỳ báo cáo" : "Reporting period"}
            disabled={isRunning || /(?:\bFY\s*|\b)(?:19|20)\d{2}\b|latest|mới nhất/i.test(state.question)}
            value={state.reportingPeriod}
            onChange={(e) => onChange({ reportingPeriod: e.target.value })}
            className="h-8 px-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-subtle)] text-xs font-medium text-[var(--ink-secondary)]"
          >
            <option value="">{isVi ? "Kỳ: Tự động" : "Period: Auto"}</option>
            {periods.map(period => <option key={period}>{period}</option>)}
          </select>

          <select
            id="composer-source-select"
            aria-label={isVi ? "Nguồn dữ liệu" : "Filing source"}
            disabled={isRunning}
            value={state.sourceMode}
            onChange={(e) => onChange({ sourceMode: e.target.value, selectedVnSourceId: "" })}
            className="h-8 px-2.5 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-subtle)] text-xs font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
          >
            <option value="frozen">{tr(lang, "sourceFrozen")}</option>
            {!!workspace?.archive_filings?.length && (
              <option value="archive">{isVi ? "Kho báo cáo Mỹ" : "U.S. archive"}</option>
            )}
            <option value="live_sec" disabled={!liveSecEnabled}>
              {liveSecEnabled ? tr(lang, "sourceLiveSec") : `${tr(lang, "sourceLiveSec")} (-LiveSEC)`}
            </option>
            <option value="vn_filings" disabled={!vnEnabled}>{tr(lang, "sourceVn")}</option>
          </select>

          <select
            aria-label={isVi ? "Chế độ tìm kiếm" : "Research depth"}
            disabled={isRunning}
            value={state.searchMode}
            onChange={(e) => onChange({ searchMode: e.target.value })}
            className="h-8 px-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-subtle)] text-xs font-medium text-[var(--ink-secondary)]"
          >
            <option value="auto">{tr(lang, "modeAuto")}</option>
            <option value="research">{tr(lang, "modeFull")}</option>
          </select>

          <select
            aria-label={isVi ? "Ngôn ngữ câu trả lời" : "Answer language"}
            disabled={isRunning}
            value={state.answerLanguage}
            onChange={(e) => onChange({ answerLanguage: e.target.value })}
            className="h-8 px-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-subtle)] text-xs font-medium text-[var(--ink-secondary)]"
          >
            <option value="auto">{tr(lang, "langAuto")}</option>
            <option value="en">English</option>
            <option value="vi">Tiếng Việt</option>
          </select>

          {state.sourceMode === "archive" && (
            <select
              aria-label={isVi ? "Báo cáo Mỹ đã lưu" : "Archived U.S. filing"}
              disabled={isRunning}
              value={state.selectedVnSourceId}
              onChange={e => onChange({ selectedVnSourceId: e.target.value })}
              className="h-8 max-w-[270px] px-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-subtle)] text-xs"
            >
              <option value="">{tr(lang, "reportAuto")}</option>
              {workspace?.archive_filings?.map(d => <option key={d.id} value={d.id}>{d.id}</option>)}
            </select>
          )}
          {state.sourceMode === "vn_filings" && (
            <>
              <select
                aria-label={isVi ? "Báo cáo Việt Nam" : "Vietnamese filing"}
                disabled={isRunning}
                value={state.selectedVnSourceId}
                onChange={(e) => onChange({ selectedVnSourceId: e.target.value })}
                className="h-8 max-w-[200px] px-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-subtle)] text-xs font-medium text-[var(--ink-secondary)]"
              >
                <option value="">{tr(lang, "reportAuto")}</option>
                {vnOptions.map((opt) => (
                  <option key={opt.id} value={opt.id}>{opt.label}</option>
                ))}
              </select>
              <input
                ref={fileRef}
                type="file"
                accept="application/pdf,image/png,image/jpeg,image/webp,.pdf,.png,.jpg,.jpeg,.webp"
                className="sr-only"
                onChange={(e) => {
                  setPendingFile(e.target.files?.[0] ?? null);
                  e.target.value = "";
                }}
              />
              <Button variant="secondary" size="sm" disabled={isRunning} onClick={() => fileRef.current?.click()}>
                <Upload className="w-3.5 h-3.5" />
                {isVi ? "Tải PDF / Ảnh" : "Upload PDF / Image"}
              </Button>
            </>
          )}

          <div className="relative inline-flex items-center gap-1">
            <input
              type="date"
              value={state.knowledgeAsOf}
              disabled={isRunning}
              title={tr(lang, "cutoffTip")}
              aria-label={tr(lang, "cutoffLabel")}
              onChange={(e) => onChange({ knowledgeAsOf: e.target.value })}
              className="h-8 px-2 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-subtle)] text-xs font-medium text-[var(--ink-secondary)]"
            />
            <button
              type="button"
              aria-label={tr(lang, "cutoffTip")}
              onClick={() => setShowCutoffTip((v) => !v)}
              onBlur={() => setShowCutoffTip(false)}
              className="h-8 w-6 inline-flex items-center justify-center rounded border-0 bg-transparent text-[var(--ink-muted)] hover:text-[var(--brand-accent)] cursor-pointer"
            >
              <Info className="w-3.5 h-3.5" />
            </button>
            {showCutoffTip && (
              <div role="tooltip" className="absolute left-0 bottom-full mb-2 w-[250px] max-w-[72vw] p-2.5 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-xl text-[11.5px] text-[var(--ink-secondary)] z-40">
                <strong className="block text-[var(--ink-primary)] mb-0.5">{tr(lang, "cutoffLabel")}</strong>
                {tr(lang, "cutoffTip")}
              </div>
            )}
          </div>

          <Button variant="ghost" size="sm" onClick={onOpenTemplates}>
            <BookOpen className="w-3.5 h-3.5" />
            {tr(lang, "templatesBtn")}
          </Button>
        </div>

        <div className="shrink-0">
          {isRunning ? (
            <Button key="stop" type="button" variant="danger" size="sm" onClick={(event) => { if (event.detail < 2) onStop(); }}>
              <StopCircle className="w-3.5 h-3.5" />
              {tr(lang, "stopResearch")}
            </Button>
          ) : (
            <Button key="submit" id="run-research-btn" type="submit" variant="primary" size="sm">
              {tr(lang, "runResearch")}
              <ArrowRight className="w-3.5 h-3.5" />
            </Button>
          )}
        </div>
      </div>
    </form>
    </>
  );
}

export function WorkspaceResearchView({
  state,
  lang,
  dark,
  devMode = false,
  workspace,
  vnSources,
  vnTop50,
  onChange,
  onSubmit,
  onStop,
  onOpenCitation,
  onOpenSources,
  onSaveToLibrary,
  onOpenTemplates,
  onOpenFeedback,
  onUploadedPdf,
  onNavigate,
  onToast,
}: {
  state: ResearchSessionState;
  lang: Lang;
  dark: boolean;
  devMode?: boolean;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  vnTop50: VnTop50Company[];
  onChange: (patch: Partial<ResearchSessionState>) => void;
  onSubmit: (overrideQ?: string, overrideMode?: string, overrideSource?: string) => void;
  onStop: () => void;
  onOpenCitation: (citationNum: number, claimText: string) => void;
  onOpenSources: (sources: SourceRecord[], idx: number, claimText?: string) => void;
  onSaveToLibrary: () => void;
  onOpenTemplates: () => void;
  onOpenFeedback: () => void;
  onUploadedPdf: (sourceId: string) => void;
  onNavigate: (route: string) => void;
  onToast: (msg: string) => void;
}) {
  const isVi = lang === "vi";
  const [activeTab, setActiveTab] = useState<"answer" | "sources" | "calculations" | "coverage" | "verification" | "diagnostics">("answer");
  const isRunning = isRunningLifecycle(state.lifecycle);
  const hasOutput = Boolean(state.result || state.error || isRunning);
  const result = state.result;
  const submitted = state.submittedQuestion || state.question;
  useEffect(() => { setActiveTab("answer"); }, [result]);

  const cellColumns = useMemo<ColumnDef<CellRecord>[]>(() => [
    {
      accessorFn: (row) => row.company || row.ticker || "—",
      id: "company",
      header: isVi ? "Doanh nghiệp" : "Company",
    },
    {
      accessorFn: (row) => `${humanizeCode(row.metric_id)}${row.reporting_scope ? ` (${row.reporting_scope})` : ""}`,
      id: "metric",
      header: isVi ? "Chỉ tiêu" : "Metric",
      cell: ({ row }) => (
        <MetricTooltip
          metricKey={row.original.metric_id}
          label={`${humanizeCode(row.original.metric_id)}${row.original.reporting_scope ? ` (${row.original.reporting_scope})` : ""}`}
          lang={lang}
        />
      ),
    },
    {
      accessorFn: (row) => row.fiscal_period || row.period_end || "—",
      id: "period",
      header: isVi ? "Kỳ báo cáo" : "Period",
      meta: { mono: true },
    },
    {
      accessorFn: (row) => row.display_value || formatLocaleNumber(row.value, lang),
      id: "value",
      header: isVi ? "Giá trị" : "Value",
      meta: { align: "right" },
    },
    {
      id: "source",
      header: isVi ? "Nguồn" : "Source",
      enableSorting: false,
      cell: ({ row }) => {
        if (!result) return "—";
        const cell = row.original;
        const matched =
          result.sources.find((s) => s.source_id === cell.filing_id || s.ticker === cell.ticker) ||
          result.sources[row.index] ||
          result.sources[0];
        if (!matched) return "—";
        return (
          <button
            type="button"
            onClick={() => onOpenSources(result.sources, Math.max(0, result.sources.indexOf(matched)))}
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)] border border-[var(--brand-subtle-border)] text-xs font-semibold hover:bg-[var(--brand-accent)] hover:text-white cursor-pointer"
          >
            <FileText className="w-3 h-3" />
            {matched.page != null ? `p.${matched.page}` : tr(lang, "inspectSource")}
          </button>
        );
      },
    },
  ], [isVi, lang, result, onOpenSources]);

  const verifiedCells = useMemo(
    () => (result?.cells || []).filter((c) => c && (c.display_value || c.value != null)),
    [result],
  );
  const comparableChartItems = useMemo(() => {
    if (result?.rankingSuppressed || verifiedCells.length < 2) return [];
    const metric = verifiedCells[0].metric_id;
    return verifiedCells
      .filter((c) => c.metric_id === metric && Number.isFinite(Number(c.value)))
      .map((c) => ({
        label: [c.ticker || c.company, c.fiscal_period].filter(Boolean).join(" · "),
        value: Number(c.value),
        display: c.display_value || formatLocaleNumber(c.value, lang),
      }));
  }, [verifiedCells, lang, result?.rankingSuppressed]);

  if (!hasOutput) {
    const examples: {q: string; mode: string; source: string}[] = [];
    const source = state.sourceMode;
    if (source === "vn_filings") {
      for (const co of vnTop50) {
        const year = annualYears(co)[0];
        if (year) examples.push({ q: vnReportQuestion(co.ticker, "FY" + year, co.sector === "banking", isVi), mode: "auto", source });
        if (examples.length === 3) break;
      }
    } else if (source === "archive") {
      for (const doc of workspace?.archive_filings || []) {
        if (doc.period && /^10-?k$/i.test(doc.form)) examples.push({
          q: `What were ${doc.company}'s total assets in ${doc.period}?`, mode: "auto", source,
        });
        if (examples.length === 3) break;
      }
    } else if (source === "live_sec") {
      for (const { ticker } of CURATED_US_SEC_ISSUERS.slice(0, 3)) {
        examples.push({ q: `What were ${ticker}'s total assets in the latest fiscal year?`, mode: "auto", source });
      }
    } else {
      for (const e of workspace?.examples || []) examples.push({ q: e.question, mode: e.mode, source });
    }

    return (
      <div className="max-w-[820px] mx-auto pt-12 flex flex-col gap-6">
        <div className="text-center space-y-2">
          <h1 className="font-editorial text-[34px] font-bold tracking-tight text-[var(--ink-primary)]">
            {tr(lang, "researchEmptyTitle")}
          </h1>
          <p className="text-[15px] text-[var(--ink-secondary)] max-w-[600px] mx-auto">
            {tr(lang, "researchEmptySub")}
          </p>
        </div>

        <ResearchComposer key="research"
          state={state}
          lang={lang}
          workspace={workspace}
          vnSources={vnSources}
          vnTop50={vnTop50}
          onChange={onChange}
          onSubmit={() => onSubmit()}
          onStop={onStop}
          onOpenTemplates={onOpenTemplates}
          onUploadedPdf={onUploadedPdf}
          onToast={onToast}
        />

        {!!examples.length && <div className="space-y-2.5">
          <div className="text-xs font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
            {tr(lang, "tryQuestion")}
          </div>
          <div className="grid grid-cols-1 gap-2">
            {examples.map((ex, i) => (
              <button
                key={i}
                type="button"
                onClick={() => onSubmit(ex.q, ex.mode, ex.source)}
                className="group flex items-center justify-between gap-4 px-4 py-3.5 rounded-[11px] border border-[var(--border-default)] bg-[var(--bg-surface)] fisco-card-lift hover:bg-[var(--brand-subtle)]/35 text-left cursor-pointer"
              >
                <span className="text-sm font-medium text-[var(--ink-primary)]">{ex.q}</span>
                <ArrowRight className="w-4 h-4 text-[var(--ink-muted)] group-hover:text-[var(--brand-accent)] group-hover:translate-x-0.5 transition-all shrink-0" />
              </button>
            ))}
          </div>
        </div>}

        {workspace && (
          <p className="text-xs text-center text-[var(--ink-muted)]">
            {isVi
              ? `Sẵn sàng cục bộ: ${workspace.documents || 0} hồ sơ SEC (${(workspace.companies || []).join(", ")}) · ${vnSources.length} báo cáo Việt Nam đã lưu đệm.`
              : `Ready locally: ${workspace.documents || 0} SEC filings (${(workspace.companies || []).join(", ")}) · ${vnSources.length} cached Vietnamese VAS filings.`}
          </p>
        )}
      </div>
    );
  }

  // Render prose safely with **bold** and clickable [Source N]
  const renderProse = (text: string) => {
    const tokens = text.split(/(\[Source \d+\]|\*\*[^*]+\*\*)/gi);
    return tokens.map((tok, i) => {
      const mCite = /^\[Source (\d+)\]$/i.exec(tok);
      const mBold = /^\*\*([^*]+)\*\*$/.exec(tok);
      if (mCite) {
        const num = Number(mCite[1]);
        return (
          <button
            key={i}
            type="button"
            onClick={() => onOpenCitation(num, text)}
            className="cite-btn inline-flex items-center px-1.5 py-0.5 mx-0.5 rounded bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)] border border-[var(--brand-subtle-border)] text-[12px] font-semibold hover:bg-[var(--brand-accent)] hover:text-white cursor-pointer align-baseline"
          >
            [Source {num}]
          </button>
        );
      }
      if (mBold) {
        const clean = mBold[1] === "pretax_income" ? (isVi ? "lợi nhuận trước thuế" : "pre-tax income") : mBold[1];
        return <strong key={i} className="font-semibold text-[var(--ink-primary)]">{clean}</strong>;
      }
      return <React.Fragment key={i}>{tok}</React.Fragment>;
    });
  };

  // Determine KPI hero for verified result
  const renderKpiHero = (res: NormalizedResearchResult) => {
    const verifiedCells = res.cells.filter((c) => c.status === "verified" && (c.display_value || c.value != null));
    const calc = res.calculations.find((c) => c.result != null);
    if (calc) {
      const suffix = calc.unit === "%" ? "%" : calc.unit ? ` ${calc.unit}` : "";
      return (
        <div className="px-5 py-4 rounded-r-[8px] bg-[var(--bg-subtle)] border-l-[3px] border-[var(--brand-accent)] flex flex-wrap items-baseline gap-3">
          <span className="text-[30px] font-bold tracking-tight tabular-nums text-[var(--ink-primary)]">{calc.result}{suffix}</span>
          <span className="text-sm text-[var(--ink-secondary)]">{[humanizeCode(calc.operation), calc.period].filter(Boolean).join(" · ")}</span>
        </div>
      );
    }
    if (verifiedCells.length === 2 && verifiedCells[0].ticker !== verifiedCells[1].ticker) {
      const [c1, c2] = verifiedCells;
      return (
        <div className="px-5 py-4 rounded-r-[8px] bg-[var(--bg-subtle)] border-l-[3px] border-[var(--brand-accent)] flex flex-col gap-1">
          <span className="text-[24px] font-bold tracking-tight tabular-nums text-[var(--ink-primary)]">
            {c1.ticker}: {c1.display_value} <span className="text-[var(--ink-muted)] font-normal mx-1">vs</span> {c2.ticker}: {c2.display_value}
          </span>
          <span className="text-xs text-[var(--ink-secondary)]">{[humanizeCode(c1.metric_id), c1.fiscal_period, c1.reporting_scope].filter(Boolean).join(" · ")}</span>
        </div>
      );
    }
    if (verifiedCells.length >= 1) {
      const c = verifiedCells[0];
      return (
        <div className="px-5 py-4 rounded-r-[8px] bg-[var(--bg-subtle)] border-l-[3px] border-[var(--brand-accent)] flex flex-col gap-1">
          <span className="text-[30px] font-bold tracking-tight tabular-nums text-[var(--ink-primary)]">{c.display_value || formatLocaleNumber(c.value, lang)}</span>
          <span className="text-xs text-[var(--ink-secondary)]">{[c.company || c.ticker, humanizeCode(c.metric_id), c.fiscal_period, c.reporting_scope].filter(Boolean).join(" · ")}</span>
        </div>
      );
    }
    const valSrc = res.sources.find((s) => s.citation && s.value);
    if (valSrc && res.status === "VERIFIED") {
      const rawV = String(valSrc.value).trim();
      const fmtV = /^-?\d+(\.\d+)?$/.test(rawV) ? formatLocaleNumber(rawV, lang) : rawV;
      const hasDollar = fmtV.includes("$");
      const prefix = valSrc.unit === "USD" && !hasDollar ? "USD" : null;
      const suffix = valSrc.unit && valSrc.unit !== "USD" ? valSrc.unit : null;
      return (
        <div className="px-5 py-4 rounded-r-[8px] bg-[var(--bg-subtle)] border-l-[3px] border-[var(--brand-accent)] flex flex-wrap items-baseline gap-3">
          <span className="text-[30px] font-bold tracking-tight tabular-nums text-[var(--ink-primary)]">
            {[prefix, fmtV, valSrc.original_scale, suffix].filter(Boolean).join(" ")}
          </span>
          <span className="text-xs text-[var(--ink-secondary)]">{[valSrc.company, humanizeCode(valSrc.metric), valSrc.period].filter(Boolean).join(" · ")}</span>
        </div>
      );
    }
    return null;
  };

  return (
    <div className="max-w-[980px] mx-auto flex flex-col gap-5">
      <ResearchComposer key="research"
        compact
        state={state}
        lang={lang}
        workspace={workspace}
        vnSources={vnSources}
        vnTop50={vnTop50}
        onChange={onChange}
        onSubmit={() => onSubmit()}
        onStop={onStop}
        onOpenTemplates={onOpenTemplates}
        onUploadedPdf={onUploadedPdf}
        onToast={onToast}
      />

      {/* Elevated Long-Wait / OCR Live Progress Panel (Arc TextShimmer + 5-Stage Pipeline Stepper) */}
      {isRunning && (() => {
        const activePhaseIdx = (() => {
          switch (state.lifecycle) {
            case "VALIDATING":
            case "RESOLVING_COMPANY":
              return state.elapsedSec >= 4 ? 2 : 0;
            case "LOCATING_DOCUMENTS":
              return 1;
            case "RETRIEVING_EVIDENCE":
            case "READING_DOCUMENTS":
            case "EXTRACTING_FINANCIAL_DATA":
              return 2;
            case "CALCULATING":
              return 3;
            case "GENERATING":
            case "VERIFYING":
              return 4;
            default:
              return 0;
          }
        })();
        const phaseSteps = isVi
          ? [
              { id: "route", title: "Định tuyến", sub: "Mã, kỳ & cutoff" },
              { id: "fetch", title: "Kho / Tự kéo", sub: "Cache · EDGAR · HOSE" },
              { id: "read", title: "Đọc bảng / OCR", sub: "PDF · PaddleOCR v5" },
              { id: "math", title: "Decimal", sub: "Tính toán chính xác" },
              { id: "verify", title: "Kiểm định", sub: "Cổng Fail-Closed" },
            ]
          : [
              { id: "route", title: "Routing", sub: "Issuer, period, cutoff" },
              { id: "fetch", title: "Cache / Fetch", sub: "Local · EDGAR · HOSE" },
              { id: "read", title: "Read / OCR", sub: "PDF · PaddleOCR v5" },
              { id: "math", title: "Decimal", sub: "Exact math DAG" },
              { id: "verify", title: "Verify", sub: "Fail-Closed gate" },
            ];
        const mins = Math.floor(state.elapsedSec / 60);
        const secs = (state.elapsedSec % 60).toFixed(1).padStart(4, "0");
        const formattedClock = mins > 0 ? `${String(mins).padStart(2, "0")}:${secs}` : `${state.elapsedSec.toFixed(1)}s`;
        const activeHeadline =
          state.stages.length > 0
            ? (STAGE_LABELS[state.stages[state.stages.length - 1]]?.[lang] || humanizeCode(state.stages[state.stages.length - 1]))
            : state.elapsedSec >= 6 && state.sourceMode === "vn_filings"
              ? (isVi ? "Đang đọc bảng BCTC Việt Nam / quét PaddleOCR v5 cục bộ…" : "Reading Vietnamese filing tables / running local PaddleOCR v5…")
              : (isVi ? "Đang phân tích câu hỏi & định tuyến kho dữ liệu…" : "Analyzing financial question & routing evidence sources…");

        return (
          <Panel className="overflow-hidden fisco-rim-card">
            {/* Calm sweeping top beam */}
            <div className="fisco-progress-beam" aria-hidden="true" />

            <div className="p-5 space-y-5">
              {/* Top Status Bar */}
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-3 min-w-0">
                  <span className="fisco-orbital-ring w-7 h-7 rounded-full bg-[var(--brand-subtle)] border border-[var(--brand-subtle-border)] text-[var(--brand-accent)] shrink-0">
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  </span>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <Badge tone="brand">{lifecycleLabel(state.lifecycle, lang)}</Badge>
                      <h1 className="text-base font-semibold text-[var(--ink-primary)] truncate">{submitted}</h1>
                    </div>
                    <div className="text-xs mt-1">
                      <TextShimmer active={true} className="font-medium">
                        {activeHeadline}
                      </TextShimmer>
                    </div>
                  </div>
                </div>
                <span
                  aria-label={isVi ? "Thời gian đã trôi qua" : "Elapsed time"}
                  className="px-2.5 py-1 rounded-[7px] bg-[var(--bg-subtle)] border border-[var(--border-default)] text-xs font-mono-code font-semibold tabular-nums text-[var(--ink-primary)] shrink-0"
                >
                  {formattedClock}
                </span>
              </div>

              {/* 5-Stage Visual Pipeline Stepper (reflows cleanly when Evidence Panel opens) */}
              <div className="grid grid-cols-[repeat(auto-fit,minmax(112px,1fr))] gap-2" role="group" aria-label={isVi ? "Tiến trình thực thi 5 bước" : "5-stage execution pipeline"}>
                {phaseSteps.map((step, i) => {
                  const done = i < activePhaseIdx;
                  const current = i === activePhaseIdx;
                  return (
                    <div
                      key={step.id}
                      aria-current={current ? "step" : undefined}
                      className={`p-2.5 rounded-[9px] border transition-colors ${
                        current
                          ? "bg-[var(--brand-subtle)]/75 border-[var(--brand-accent)]"
                          : done
                            ? "bg-[var(--positive-bg)]/55 border-[var(--positive-border)]"
                            : "bg-[var(--bg-subtle)]/45 border-[var(--border-default)] opacity-70"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1 mb-1">
                        <span
                          className={`text-[10.5px] font-mono-code font-bold ${
                            done ? "text-[var(--positive)]" : current ? "text-[var(--brand-accent)]" : "text-[var(--ink-muted)]"
                          }`}
                        >
                          0{i + 1}
                        </span>
                        {done ? (
                          <Check className="w-3.5 h-3.5 text-[var(--positive)]" />
                        ) : current ? (
                          <span className="w-2 h-2 rounded-full bg-[var(--brand-accent)] fisco-soft-breathe" />
                        ) : (
                          <span className="w-1.5 h-1.5 rounded-full bg-[var(--border-strong)]" />
                        )}
                      </div>
                      <div className="text-xs font-semibold text-[var(--ink-primary)] truncate">{step.title}</div>
                      <div className="text-[10.5px] text-[var(--ink-muted)] truncate">{step.sub}</div>
                    </div>
                  );
                })}
              </div>

              {/* Live Server Event History */}
              {state.stages.length > 0 && (
                <ol className="space-y-1.5 list-none p-3 rounded-[9px] bg-[var(--bg-subtle)]/60 border border-[var(--border-default)] m-0" aria-live="polite">
                  {state.stages.map((st, idx) => {
                    const active = idx === state.stages.length - 1;
                    const lbl = STAGE_LABELS[st]?.[lang] || humanizeCode(st);
                    return (
                      <li key={st} className={`flex items-center gap-2 text-xs ${active ? "text-[var(--brand-accent)] font-semibold" : "text-[var(--ink-secondary)]"}`}>
                        {active ? <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" /> : <Check className="w-3.5 h-3.5 text-[var(--positive)] shrink-0" />}
                        <span>{lbl}</span>
                      </li>
                    );
                  })}
                </ol>
              )}

              {/* Calm structured placeholder matching answer layout dimensions */}
              {state.elapsedSec >= 0.5 && (
                <div className="space-y-2.5 fisco-soft-breathe" aria-hidden="true">
                  <div className="h-14 rounded-[9px] bg-[var(--bg-subtle)] border-l-[3px] border-[var(--brand-accent)]/50" />
                  <div className="grid grid-cols-3 gap-2">
                    <div className="h-3.5 rounded bg-[var(--bg-subtle)] col-span-2" />
                    <div className="h-3.5 rounded bg-[var(--bg-subtle)]" />
                  </div>
                </div>
              )}

              {state.elapsedSec >= 5 && state.stages.at(-1) !== "waiting_for_workspace" && (
                <p className="text-xs text-[var(--ink-secondary)]">
                  {isVi
                    ? "Tải hồ sơ và đọc PDF scan có thể mất vài phút. Nếu dừng, bạn vẫn giữ được câu hỏi."
                    : "Fetching a filing and reading a scanned PDF can take a few minutes. Stopping keeps your question."}
                </p>
              )}

              <div className="pt-3 border-t border-[var(--border-default)] flex items-center justify-between text-xs text-[var(--ink-muted)]">
                <span>{isVi ? "Bạn có thể dừng chờ bất cứ lúc nào." : "You can stop waiting at any time."}</span>
                <Button variant="secondary" size="sm" onClick={onStop}>
                  <StopCircle className="w-3.5 h-3.5" /> {tr(lang, "stopResearch")}
                </Button>
              </div>
            </div>
          </Panel>
        );
      })()}

      {/* Structured Error / Cancellation Recovery */}
      {state.error && (
        <div
          role="alert"
          className={`p-4 rounded-[10px] border flex gap-3 text-sm ${
            state.error.kind === "cancelled"
              ? "bg-[var(--warning-bg)] border-[var(--warning-border)] text-[var(--warning)]"
              : "bg-[var(--negative-bg)] border-[var(--negative-border)] text-[var(--negative)]"
          }`}
        >
          <AlertTriangle className="w-5 h-5 shrink-0 mt-0.5" />
          <div className="space-y-2 flex-1">
            <h1 className="font-semibold text-sm">
              {state.error.kind === "cancelled"
                ? (isVi ? "Đã dừng hiển thị kết quả" : "Request stopped")
                : (isVi ? "Không thể hoàn tất phân tích" : "Research could not complete")}
            </h1>
            <p>{state.error.message}</p>
            <div className="flex flex-wrap gap-2 pt-1">
              <Button variant="primary" size="sm" onClick={() => onSubmit()}>{tr(lang, "retryBtn")}</Button>
              {state.error.kind === "live_sec_disabled" && (
                <Button variant="secondary" size="sm" onClick={() => onChange({ sourceMode: "frozen", error: null })}>{tr(lang, "switchSourceBtn")}</Button>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Editorial Financial Research Note */}
      {result && (
        <article className="answer-note rounded-[12px] border border-[var(--border-default)] bg-[var(--bg-surface)] fisco-rim-card overflow-hidden">
          <header className="px-6 py-5 border-b border-[var(--border-default)] space-y-2">
            <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--ink-muted)]">
              <DispositionBadge status={result.status} lang={lang} />
              <span className="break-words">
                {[
                  result.meta.company,
                  result.meta.period,
                  result.meta.document,
                  result.knowledge_as_of ? `${tr(lang, "cutoffLabel")}: ${result.knowledge_as_of}` : null,
                ].filter(Boolean).join(" · ")}
              </span>
            </div>
            <h1 className="font-editorial text-[24px] font-bold leading-snug text-[var(--ink-primary)] break-words">
              {submitted || (isVi ? "Kết quả nghiên cứu" : "Research result")}
            </h1>
            {devMode && (
              <div className="pt-1 flex flex-wrap items-center gap-2 text-[11px] font-mono-code text-[var(--ink-muted)]">
                <span className="px-2 py-0.5 rounded bg-[var(--bg-subtle)] border border-[var(--border-default)]">route={result.route}</span>
                <span className="px-2 py-0.5 rounded bg-[var(--bg-subtle)] border border-[var(--border-default)]">retrieval={result.usage.retrieval_calls}</span>
                <span className="px-2 py-0.5 rounded bg-[var(--bg-subtle)] border border-[var(--border-default)]">llm={result.usage.llm_calls}</span>
                <span className="px-2 py-0.5 rounded bg-[var(--bg-subtle)] border border-[var(--border-default)]">
                  {result.usage.wall_time_ms < 10 ? `${result.usage.wall_time_ms.toFixed(1)}ms` : `${Math.round(result.usage.wall_time_ms)}ms`}
                </span>
                {result.verification.reason_codes.length > 0 && (
                  <span className="px-2 py-0.5 rounded bg-[var(--bg-subtle)] border border-[var(--border-default)]">
                    codes={result.verification.reason_codes.slice(0, 3).join(",")}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => onNavigate("/workspace/observability")}
                  className="text-[var(--brand-accent)] hover:underline bg-transparent border-0 p-0 cursor-pointer font-mono-code text-[11px]"
                >
                  Observability →
                </button>
              </div>
            )}
          </header>

          {/* Gliding Inspection Tabs (Diagnostics hidden in clean Analyst mode, surfaced in Developer mode) */}
          <GlidingTabBar
            ariaLabel={isVi ? "Các ngăn kiểm tra kết quả" : "Result inspection tabs"}
            className="px-4"
            activeId={activeTab}
            onChange={setActiveTab}
            tabs={[
              { id: "answer", label: tr(lang, "tabAnswer") },
              { id: "sources", label: tr(lang, "tabSources"), count: result.sources.length },
              { id: "calculations", label: tr(lang, "tabCalculations"), count: result.calculations.length },
              { id: "coverage", label: tr(lang, "tabCoverage") },
              { id: "verification", label: tr(lang, "tabVerification") },
              ...(devMode ? ([{ id: "diagnostics", label: tr(lang, "tabDiagnostics") }] as const) : []),
            ]}
          />

          <div className="p-6">
            <AnimatedSwap swapKey={activeTab} direction="y" className="space-y-5">
            {activeTab === "answer" && (
              <>
                {renderKpiHero(result)}

                <p className="text-[15.5px] leading-[1.7] text-[var(--ink-primary)] whitespace-pre-wrap">
                  {renderProse(result.answer)}
                </p>

                {verifiedCells.length > 0 && (
                  <FinancialTable
                    data={verifiedCells}
                    columns={cellColumns}
                    caption={isVi ? "Bảng số liệu trích xuất đã kiểm chứng" : "Verified extracted financial figures"}
                  />
                )}

                {comparableChartItems.length >= 2 && (
                  <HorizontalComparisonChart
                    title={humanizeCode(verifiedCells[0].metric_id)}
                    unit={verifiedCells[0].unit || ""}
                    items={comparableChartItems}
                    dark={dark}
                    onSelect={(idx) => onOpenSources(result.sources, Math.min(idx, result.sources.length - 1))}
                  />
                )}

                {/* Expandable Calculation Drawer */}
                {result.calculations.length > 0 && (
                  <details open className="rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-subtle)] overflow-hidden">
                    <summary className="px-4 py-3 text-sm font-semibold cursor-pointer flex items-center justify-between list-none">
                      <span className="inline-flex items-center gap-2">
                        <Calculator className="w-4 h-4 text-[var(--brand-accent)]" />
                        {tr(lang, "calculationHeading")}
                      </span>
                      <ChevronDown className="w-4 h-4 text-[var(--ink-muted)]" />
                    </summary>
                    <div className="px-4 pb-4 space-y-3">
                      {result.calculations.map((calc) => (
                        <div key={calc.id} className="space-y-2">
                          <div className="px-3.5 py-2.5 rounded-[6px] bg-[var(--bg-surface)] border border-[var(--border-default)] font-mono-code text-xs text-[var(--ink-primary)]">
                            {humanizeCode(calc.operation)}{calc.period ? ` (${calc.period})` : ""}: {calc.formula} = <strong>{calc.result}{calc.unit === "%" ? "%" : calc.unit ? ` ${calc.unit}` : ""}</strong>
                          </div>
                          {calc.inputs && calc.inputs.length > 0 && (
                            <ul className="space-y-1.5 list-none p-0 m-0">
                              {calc.inputs.map((inp, idx) => {
                                const src = result.sources.find((s) => s.id === inp.source_id);
                                return (
                                  <li key={idx} className="flex items-center justify-between gap-3 px-3 py-2 rounded-[6px] bg-[var(--bg-surface)] border border-[var(--border-default)] text-xs">
                                    <span className="text-[var(--ink-secondary)]">
                                      {[src?.company, humanizeCode(src?.metric || inp.role || "Operand"), src?.period].filter(Boolean).join(" · ")}
                                    </span>
                                    <span className="flex items-center gap-2">
                                      <strong className="tabular-nums">{src?.unit ? `${src.unit} ` : ""}{formatLocaleNumber(inp.value, lang)}</strong>
                                      {src && (
                                        <button
                                          type="button"
                                          onClick={() => onOpenSources(result.sources, Math.max(0, result.sources.indexOf(src)))}
                                          className="px-1.5 py-0.5 rounded bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)] border border-[var(--brand-subtle-border)] text-[11px] font-semibold cursor-pointer"
                                        >
                                          {src.citation ? `[Source ${src.citation}]` : src.page != null ? `p.${src.page}` : tr(lang, "inspectSource")}
                                        </button>
                                      )}
                                    </span>
                                  </li>
                                );
                              })}
                            </ul>
                          )}
                        </div>
                      ))}
                    </div>
                  </details>
                )}

                {/* Partial / Abstention Limitations */}
                {["ABSTAIN", "UNSUPPORTED", "REJECTED", "PARTIAL"].includes(result.status) && (
                  <div className="callout-warning p-4 rounded-[8px] border border-[var(--warning-border)] bg-[var(--warning-bg)] text-[var(--warning)] flex gap-3 text-sm">
                    <AlertTriangle className="w-5 h-5 shrink-0 mt-0.5" />
                    <div className="space-y-2 flex-1">
                      <strong className="block font-semibold">{tr(lang, "evidenceGapsHeading")}</strong>
                      {result.coverage.filter((c) => c.status !== "found").length > 0 && (
                        <ul className="list-disc pl-5 space-y-1">
                          {result.coverage.filter((c) => c.status !== "found").map((c, idx) => (
                            <li key={idx}>
                              {[c.company, humanizeCode(c.metric), c.period].filter(Boolean).join(" · ")} — {c.reason ? friendlyReason(c.reason, lang) : humanizeCode(c.status)}
                            </li>
                          ))}
                        </ul>
                      )}
                      {[...new Set([...result.coverage_issues, ...(result.verification?.reason_codes || [])])].length > 0 && (
                        <ul className="list-disc pl-5 space-y-1">
                          {[...new Set([...result.coverage_issues, ...(result.verification?.reason_codes || [])])].map((code) => (
                            <li key={code}>{friendlyReason(code, lang)}</li>
                          ))}
                        </ul>
                      )}
                      <div className="flex gap-2 pt-1">
                        <Button variant="secondary" size="sm" onClick={() => setActiveTab("coverage")}>{tr(lang, "tabCoverage")}</Button>
                        <Button variant="secondary" size="sm" onClick={() => onNavigate("/workspace/documents")}>{tr(lang, "wsDocuments")}</Button>
                      </div>
                    </div>
                  </div>
                )}

                {/* Supporting Sources Quick Strip */}
                {result.sources.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-xs font-semibold text-[var(--ink-secondary)]">{tr(lang, "sourcesHeading")} ({result.sources.length})</div>
                    <div className="flex flex-wrap gap-2">
                      {result.sources.slice(0, 6).map((src, sIdx) => (
                        <button
                          key={src.id || sIdx}
                          type="button"
                          onClick={() => onOpenSources(result.sources, sIdx, result.answer)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)] hover:border-[var(--brand-accent)] hover:bg-[var(--brand-subtle)] text-xs font-medium text-[var(--ink-secondary)] cursor-pointer transition-colors"
                        >
                          <FileText className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
                          {[src.citation ? `Source ${src.citation}` : null, src.document || src.company, src.page != null ? `p.${src.page}` : null].filter(Boolean).join(" · ")}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {/* Action Bar */}
                <div className="pt-4 border-t border-[var(--border-default)] flex flex-wrap items-center gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={async () => {
                      try {
                        await navigator.clipboard.writeText(buildMarkdown(submitted, result));
                        onToast(tr(lang, "copiedToast"));
                      } catch { onToast("Clipboard unavailable"); }
                    }}
                  >
                    <Copy className="w-3.5 h-3.5" /> {tr(lang, "copyAnswer")}
                  </Button>
                  {(verifiedCells.length > 0 || result.calculations.length > 0) && (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => {
                        if (verifiedCells.length) {
                          downloadCsvFile("fisco-financial-facts.csv", ["Company", "Metric", "Period", "Value", "Display", "Unit"],
                            verifiedCells.map((c) => [c.company || c.ticker, c.metric_id, c.fiscal_period, c.value, c.display_value, c.unit]));
                        } else {
                          downloadCsvFile("fisco-calculations.csv", ["Operation", "Period", "Formula", "Result", "Unit"],
                            result.calculations.map((c) => [c.operation, c.period, c.formula, c.result, c.unit]));
                        }
                      }}
                    >
                      <Download className="w-3.5 h-3.5" /> {tr(lang, "downloadCsv")}
                    </Button>
                  )}
                  <Button variant="secondary" size="sm" onClick={onSaveToLibrary}>
                    <Bookmark className="w-3.5 h-3.5" /> {tr(lang, "saveResearch")}
                  </Button>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={async () => {
                      try {
                        await Api.exportOnePager({
                          title: result.meta.company ? `FiSco Brief — ${result.meta.company}` : "FiSco Research Brief",
                          language: lang,
                          summary_items: [{ question: submitted, answer: result.answer, status: result.status }],
                          sources: result.sources,
                        });
                      } catch (err) {
                        onToast(err instanceof Error ? err.message : "Export failed");
                      }
                    }}
                  >
                    <ExternalLink className="w-3.5 h-3.5" /> {tr(lang, "exportOnePager")}
                  </Button>
                  {result.sources.length > 0 && (
                    <Button
                      variant="accent"
                      size="sm"
                      onClick={() => {
                        const bestIdx = Math.max(0, result.sources.findIndex((s) => s.crop_image_url || s.local_pdf_url || s.local_url));
                        onOpenSources(result.sources, bestIdx, result.answer);
                      }}
                    >
                      <Eye className="w-3.5 h-3.5" /> {tr(lang, "inspectSource")}
                    </Button>
                  )}
                  <Button variant="ghost" size="sm" onClick={onOpenFeedback}>{tr(lang, "reportIssue")}</Button>
                </div>

                {/* Follow-Up Context Chips */}
                {result.meta.company && (
                  <div className="space-y-2">
                    <div className="text-xs font-semibold text-[var(--ink-muted)]">
                      {tr(lang, "followUpLabel")} · {result.meta.company}{result.meta.period ? ` (${result.meta.period})` : ""}
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {(isVi
                        ? [
                            `Biên lợi nhuận hoạt động của ${result.meta.company}${result.meta.period ? ` kỳ ${result.meta.period}` : ""} là bao nhiêu?`,
                            `Tổng tài sản của ${result.meta.company}${result.meta.period ? ` kỳ ${result.meta.period}` : ""} là bao nhiêu?`,
                            `Dòng tiền từ hoạt động kinh doanh của ${result.meta.company}${result.meta.period ? ` kỳ ${result.meta.period}` : ""} là bao nhiêu?`,
                          ]
                        : [
                            `What was ${result.meta.company}'s operating margin${result.meta.period ? ` in ${result.meta.period}` : ""}?`,
                            `What were ${result.meta.company}'s total liabilities${result.meta.period ? ` in ${result.meta.period}` : ""}?`,
                            `What was ${result.meta.company}'s operating cash flow${result.meta.period ? ` in ${result.meta.period}` : ""}?`,
                          ]
                      ).map((fq) => (
                        <button
                          key={fq}
                          type="button"
                          onClick={() => onChange({ question: fq })}
                          className="px-3 py-1.5 rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)] hover:border-[var(--brand-accent)] hover:bg-[var(--brand-subtle)] text-xs text-[var(--ink-secondary)] cursor-pointer"
                        >
                          {fq}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}

            {activeTab === "sources" && (
              <div className="space-y-3">
                {result.sources.length === 0 ? (
                  <p className="text-sm text-[var(--ink-muted)]">{isVi ? "Không có nguồn tài liệu." : "No primary sources recorded."}</p>
                ) : (
                  result.sources.map((src, sIdx) => (
                    <div key={src.id || sIdx} className="p-4 rounded-[8px] border border-[var(--border-default)] space-y-2">
                      <div className="flex items-center justify-between gap-2 flex-wrap">
                        <strong className="text-sm">{src.citation ? `Source ${src.citation} · ` : ""}{src.company || src.document || "Filing source"}</strong>
                        <div className="flex items-center gap-1.5">
                          {src.page != null && <Badge tone="brand">p.{src.page}</Badge>}
                          {src.form && <Badge>{src.form}</Badge>}
                        </div>
                      </div>
                      <p className="text-xs text-[var(--ink-muted)]">{[src.document, src.period, src.section_path || (src.section !== "document" ? src.section : null), src.filed ? `Filed ${src.filed}` : null].filter(Boolean).join(" · ")}</p>
                      {(src.excerpt || src.quoted_span) && <HighlightedExcerpt text={src.excerpt || src.quoted_span || ""} needle={src.cell_text || src.value} />}
                      <Button variant="secondary" size="sm" onClick={() => onOpenSources(result.sources, sIdx, result.answer)}>
                        <Eye className="w-3.5 h-3.5" /> {tr(lang, "inspectSource")}
                      </Button>
                    </div>
                  ))
                )}
              </div>
            )}

            {activeTab === "calculations" && (
              <div className="space-y-3">
                {result.calculations.length === 0 ? (
                  <p className="text-sm text-[var(--ink-muted)]">{isVi ? "Câu trả lời lấy trực tiếp từ số liệu công bố, không phát sinh phép tính phụ." : "Direct filing value lookup — no derived calculation steps."}</p>
                ) : (
                  result.calculations.map((c) => (
                    <div key={c.id} className="p-4 rounded-[8px] border border-[var(--border-default)] space-y-2">
                      <div className="flex items-center justify-between">
                        <strong className="text-sm">{[humanizeCode(c.operation), c.period].filter(Boolean).join(" · ")}</strong>
                        <Badge tone={c.status === "verified" ? "positive" : "warning"}>{humanizeCode(c.status)}</Badge>
                      </div>
                      <div className="p-3 rounded bg-[var(--bg-subtle)] font-mono-code text-xs">{c.formula} = {c.result}{c.unit === "%" ? "%" : c.unit ? ` ${c.unit}` : ""}</div>
                    </div>
                  ))
                )}
              </div>
            )}

            {activeTab === "coverage" && (
              result.coverage.length === 0 ? (
                <p className="text-sm text-[var(--ink-muted)]">{isVi ? "Không có bảng yêu cầu dữ liệu chi tiết cho tuyến này." : "No itemized requirement slots returned for this route."}</p>
              ) : (
                <FinancialTable
                  data={result.coverage}
                  columns={[
                    { accessorFn: (r) => [r.company, humanizeCode(r.metric)].filter(Boolean).join(" · "), id: "req", header: isVi ? "Chỉ tiêu yêu cầu" : "Required fact" },
                    { accessorFn: (r) => r.period || "—", id: "per", header: isVi ? "Kỳ" : "Period", meta: { mono: true } },
                    {
                      id: "st",
                      header: isVi ? "Trạng thái" : "Status",
                      cell: ({ row }) => (
                        <div className="space-y-1">
                          <Badge tone={row.original.status === "found" ? "positive" : "warning"}>{humanizeCode(row.original.status)}</Badge>
                          {row.original.reason && <div className="text-xs text-[var(--ink-muted)]">{friendlyReason(row.original.reason, lang)}</div>}
                        </div>
                      ),
                    },
                  ]}
                />
              )
            )}

            {activeTab === "verification" && (
              <div className="space-y-3">
                <p className="text-sm text-[var(--ink-secondary)]">
                  {isVi
                    ? "Kiểm chứng nội bộ đối chiếu từng nhận định với nguồn trích dẫn và phép tính Decimal. Nhãn 'Đã kiểm tra nguồn' không thay thế kiểm toán độc lập."
                    : "Internal verification checks released claims against cited records and Decimal arithmetic. 'Evidence checked' is not an independent audit certification."}
                </p>
                {(result.verification.claims || []).map((cl, idx) => (
                  <div key={idx} className="p-3.5 rounded-[8px] border border-[var(--border-default)] space-y-1.5">
                    <div className="flex items-center gap-2">
                      <Badge tone={cl.status === "SUPPORTED" ? "positive" : "warning"}>{humanizeCode(cl.status)}</Badge>
                      <span className="text-xs text-[var(--ink-muted)]">Citation: {humanizeCode(cl.citation_status)}</span>
                    </div>
                    {cl.statement && <p className="text-sm text-[var(--ink-primary)]">{cl.statement}</p>}
                  </div>
                ))}
              </div>
            )}

            {activeTab === "diagnostics" && (
              <div className="grid grid-cols-[repeat(auto-fit,minmax(140px,1fr))] gap-3">
                {[
                  ["Route", result.route],
                  ["Retrieval calls", String(result.usage.retrieval_calls)],
                  ["LLM calls", String(result.usage.llm_calls)],
                  ["Wall time", `${(result.usage.wall_time_ms / 1000).toFixed(2)} s`],
                ].map(([k, v]) => (
                  <div key={k} className="p-3.5 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)]">
                    <div className="text-xs text-[var(--ink-muted)]">{k}</div>
                    <div className="text-lg font-bold font-mono-code text-[var(--ink-primary)] mt-1">{v}</div>
                  </div>
                ))}
              </div>
            )}
            </AnimatedSwap>
          </div>
        </article>
      )}
    </div>
  );
}
