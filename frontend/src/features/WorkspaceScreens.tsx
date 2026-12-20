import { CURATED_US_SEC_ISSUERS, latestFiling, annualYears, livePeriods, vnReportQuestion } from "../lib/issuers";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { type ColumnDef } from "@tanstack/react-table";
import {
  FileText,
  Scale,
  BarChart3,
  BookOpen,
  Upload,
  Eye,
  Search,
  Star,
  Trash2,
  Plus,
  Download,
  ExternalLink,
  AlertTriangle,
  Info,
  Loader2,
  CloudDownload,
  CheckCircle2,
} from "lucide-react";
import {
  Api,
  classifyError,
  type NormalizedResearchResult,
  type IssuerSuggestion,
  type SourceRecord,
  type VnHoseFilingItem,
  type VnSourceItem,
  type VnTop50Company,
  type WorkspaceInfo,
} from "@/lib/api";
import { type Lang, STAGE_LABELS, tr } from "@/lib/i18n";
import { humanizeCode } from "@/lib/utils";
import { DOCS_ARTICLES } from "@/data/content";
import { Badge, Button, Input, Panel, Select } from "@/components/ui/primitives";
import { FinancialTable } from "@/components/FinancialTable";
import { HorizontalComparisonChart, PeerTrendEChart } from "@/components/FinancialChart";
import { type HistoryEntry } from "@/components/Overlays";
import { GlidingTabBar, SegmentedPill, TextShimmer } from "@/components/ArcMotion";
import { VnUploadDialog } from "@/components/VnUploadDialog";
import { DispositionBadge, ResearchComposer, type ResearchSessionState } from "./WorkspaceResearch";

export interface WatchlistEntry {
  ticker: string;
  name: string;
  market: "US" | "VN";
}

export function OverviewScreen({
  lang,
  workspace,
  vnSources,
  vnTop50,
  history,
  researchState,
  onChangeResearch,
  onSubmitResearch,
  onStopResearch,
  onReopenHistory,
  onOpenTemplates,
  onOpenTutorial,
  onUploadedPdf,
  onNavigate,
  onToast,
}: {
  lang: Lang;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  vnTop50: VnTop50Company[];
  history: HistoryEntry[];
  researchState: ResearchSessionState;
  onChangeResearch: (p: Partial<ResearchSessionState>) => void;
  onSubmitResearch: () => void;
  onStopResearch: () => void;
  onReopenHistory: (e: HistoryEntry) => void;
  onOpenTemplates: () => void;
  onOpenTutorial: () => void;
  onUploadedPdf: (id: string) => void;
  onNavigate: (r: string) => void;
  onToast: (m: string) => void;
}) {
  const isVi = lang === "vi";
  const visibleHistory = history;
  return (
    <div className="max-w-[1280px] mx-auto space-y-6">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">{isVi ? "Tổng quan không gian nghiên cứu" : "Research Overview"}</h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">
            {isVi ? "Tiếp tục phân tích báo cáo tài chính hoặc bắt đầu truy vấn mới có kiểm chứng nguồn." : "Resume verified filing research or launch a new company investigation."}
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={onOpenTutorial}>
          <BookOpen className="w-4 h-4" />
          {isVi ? "Hướng dẫn 8 bước" : "8-step walkthrough"}
        </Button>
      </div>

      <ResearchComposer
        compact
        state={researchState}
        lang={lang}
        workspace={workspace}
        vnSources={vnSources}
        vnTop50={vnTop50}
        onChange={onChangeResearch}
        onSubmit={() => { onNavigate("/workspace/research"); onSubmitResearch(); }}
        onStop={onStopResearch}
        onOpenTemplates={onOpenTemplates}
        onUploadedPdf={onUploadedPdf}
        onToast={onToast}
      />

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {[
          { route: "/workspace/documents", icon: <FileText className="w-5 h-5 text-[var(--brand-accent)]" />, title: isVi ? "Duyệt & tải lên PDF" : "Browse & upload filings", sub: isVi ? `${(workspace?.documents || 0) + vnSources.length} báo cáo sẵn sàng ngoại tuyến` : `${(workspace?.documents || 0) + vnSources.length} local filings ready offline` },
          { route: "/workspace/compare", icon: <Scale className="w-5 h-5 text-[var(--brand-accent)]" />, title: isVi ? "So sánh doanh nghiệp" : "Compare companies", sub: isVi ? "Lưới chỉ tiêu đa quý & xuất Excel" : "Multi-quarter peer grids & Excel export" },
          { route: "/workspace/analysis", icon: <BarChart3 className="w-5 h-5 text-[var(--brand-accent)]" />, title: tr(lang, "wsAnalysis"), sub: isVi ? "Biên LN, kịch bản 5×5, dự báo & redline" : "Margin bridge, 5×5 scenarios, forecast & diff" },
        ].map((card) => (
          <button
            key={card.route}
            type="button"
            onClick={() => onNavigate(card.route)}
            className="p-5 rounded-[12px] border border-[var(--border-default)] bg-[var(--bg-surface)] fisco-card-lift fisco-rim-card text-left space-y-2 cursor-pointer"
          >
            {card.icon}
            <div className="text-sm font-semibold text-[var(--ink-primary)]">{card.title}</div>
            <div className="text-xs text-[var(--ink-muted)]">{card.sub}</div>
          </button>
        ))}
      </div>

      {visibleHistory.length > 0 ? (
        <Panel>
          <div className="px-5 py-3.5 border-b border-[var(--border-default)] flex items-center justify-between">
            <strong className="text-sm">{isVi ? "Tiếp tục nghiên cứu gần đây" : "Continue recent research"}</strong>
            <Button variant="ghost" size="sm" onClick={() => onNavigate("/workspace/library")}>
              {isVi ? "Xem thư viện" : "Open library"}
            </Button>
          </div>
          <div className="p-4 space-y-2">
            {visibleHistory.slice(0, 5).map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => onReopenHistory(item)}
                className="w-full p-3.5 rounded-[8px] border border-[var(--border-default)] hover:border-[var(--brand-accent)] bg-[var(--bg-surface)] text-left flex items-center justify-between gap-4 cursor-pointer"
              >
                <div className="min-w-0 space-y-1">
                  <div className="text-sm font-medium text-[var(--ink-primary)] truncate">{item.title || item.question}</div>
                  <div className="text-xs text-[var(--ink-muted)]">{[item.company, item.period].filter(Boolean).join(" · ")}</div>
                </div>
                <DispositionBadge status={item.status} lang={lang} />
              </button>
            ))}
          </div>
        </Panel>
      ) : (
        <Panel className="p-5 space-y-2">
          <h2 className="text-base font-semibold">{isVi ? "Cách FiSco kiểm chứng mọi con số" : "How source verification works"}</h2>
          <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">
            {isVi
              ? "Mọi kết luận tài chính đều tính bằng số học Decimal và gắn thẻ [Source N]. Nhấn vào trích dẫn để mở trực tiếp trang PDF gốc qua PDF.js ngay cạnh câu trả lời."
              : "Every numerical conclusion runs in exact Decimal arithmetic and attaches clickable [Source N] citations that render the cited PDF page directly beside the answer."}
          </p>
        </Panel>
      )}
    </div>
  );
}

function reportPeriod(doc: VnSourceItem) {
  const year = doc.period_end.slice(0, 4);
  const quarter = doc.document_kind.match(/(?:^|_)q([1-4])(?:_|$)/i);
  return quarter ? "Q" + quarter[1] + " FY" + year : doc.period_end;
}

export function CompaniesScreen({
  lang,
  workspace,
  vnSources,
  vnTop50,
  watchlist,
  onAddWatchlist,
  onAskCompany,
  onToast,
}: {
  lang: Lang;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  vnTop50: VnTop50Company[];
  watchlist: WatchlistEntry[];
  onAddWatchlist: (entry: WatchlistEntry) => void;
  onAskCompany: (q: string, sourceMode: string, id?: string) => void;
  onToast: (m: string) => void;
}) {
  const isVi = lang === "vi";
  const liveSec = Boolean(workspace?.live_sec_enabled);
  const [marketFilter, setMarketFilter] = useState<"all" | "US" | "VN">("all");
  const [universalQuery, setUniversalQuery] = useState("");
  const [secSuggestions, setSecSuggestions] = useState<IssuerSuggestion[]>([]);
  const [searchingSec, setSearchingSec] = useState(false);

  useEffect(() => {
    const q = universalQuery.trim();
    if (q.length < 1) {
      setSecSuggestions([]);
      return;
    }
    let cancelled = false;
    setSearchingSec(true);
    const timer = window.setTimeout(() => {
      Api.suggestIssuers(q, 10)
        .then((res) => {
          if (!cancelled) setSecSuggestions(res.suggestions || []);
        })
        .catch(() => {
          if (!cancelled) setSecSuggestions([]);
        })
        .finally(() => {
          if (!cancelled) setSearchingSec(false);
        });
    }, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [universalQuery]);

  interface CompanyRow {
    ticker: string;
    name: string;
    market: "US" | "VN";
    sourceMode: string;
    filingsCount: number;
    availability: "cached" | "on_demand";
    sector?: string;
  }

  const allRows = useMemo<CompanyRow[]>(() => {
    const map = new Map<string, CompanyRow>();
    for (const {ticker, company: name} of workspace?.filings || []) {
      if (!ticker) continue;
      const matching = workspace?.filings?.filter(f => f.ticker === ticker) || [];
      map.set(`US:${ticker}`, {
        ticker,
        name,
        market: "US",
        sourceMode: "frozen",
        filingsCount: matching.length,
        availability: "cached",
      });
    }
    for (const us of CURATED_US_SEC_ISSUERS) {
      const k = `US:${us.ticker}`;
      const existing = map.get(k);
      if (existing) {
        existing.sector = us.sector;
      } else {
        map.set(k, {
          ticker: us.ticker,
          name: us.name,
          market: "US",
          sourceMode: liveSec ? "live_sec" : "frozen",
          filingsCount: 0,
          availability: "on_demand",
          sector: us.sector,
        });
      }
    }
    for (const s of vnSources) {
      const k = `VN:${s.issuer.toUpperCase()}`;
      const existing = map.get(k);
      if (existing) {
        existing.filingsCount += 1;
        if (s.cached_locally) existing.availability = "cached";
      } else {
        map.set(k, {
          ticker: s.issuer.toUpperCase(),
          name: `${s.issuer.toUpperCase()} (${s.venue || "HOSE"})`,
          market: "VN",
          sourceMode: "vn_filings",
          filingsCount: 1,
          availability: s.cached_locally ? "cached" : "on_demand",
        });
      }
    }
    for (const co of vnTop50) {
      const k = `VN:${co.ticker.toUpperCase()}`;
      const existing = map.get(k);
      const anyCached = Boolean(existing?.availability === "cached" || (co.filings || []).some((f) => f.cached_locally));
      if (existing) {
        existing.name = co.name;
        existing.sector = co.sector;
        existing.filingsCount = Math.max(existing.filingsCount, (co.filings || []).length);
        existing.availability = anyCached ? "cached" : "on_demand";
      } else {
        map.set(k, {
          ticker: co.ticker.toUpperCase(),
          name: co.name,
          market: "VN",
          sourceMode: "vn_filings",
          filingsCount: Math.max(1, (co.filings || []).length),
          availability: anyCached ? "cached" : "on_demand",
          sector: co.sector,
        });
      }
    }
    return [...map.values()].sort((a, b) => {
      if (a.availability !== b.availability) return a.availability === "cached" ? -1 : 1;
      return a.ticker.localeCompare(b.ticker);
    });
  }, [workspace, vnSources, vnTop50, liveSec]);

  const rows = useMemo(
    () => (marketFilter === "all" ? allRows : allRows.filter((r) => r.market === marketFilter)),
    [allRows, marketFilter],
  );

  const usCount = allRows.filter((r) => r.market === "US").length;
  const vnCount = allRows.filter((r) => r.market === "VN").length;

  const [selectedCompany, setSelectedCompany] = useState<CompanyRow | null>(null);
  const [profileTab, setProfileTab] = useState<"overview" | "financials" | "reports">("overview");
  const [stmtTab, setStmtTab] = useState<"income" | "balance" | "cashflow" | "ratios" | "notes">("income");

  const columns = useMemo<ColumnDef<CompanyRow>[]>(() => [
    { accessorKey: "ticker", header: isVi ? "Mã" : "Ticker", meta: { mono: true } },
    { accessorKey: "name", header: isVi ? "Doanh nghiệp" : "Company" },
    {
      accessorKey: "market",
      header: isVi ? "Thị trường" : "Market",
      cell: ({ row }) => <Badge tone={row.original.market === "VN" ? "positive" : "brand"}>{row.original.market === "VN" ? "Vietnam · VAS" : "US · SEC"}</Badge>,
    },
    {
      accessorKey: "availability",
      header: isVi ? "Trạng thái dữ liệu" : "Data Status",
      cell: ({ row }) => {
        const co = row.original;
        if (co.availability === "cached") {
          const cached = co.market === "VN"
            ? vnSources.filter(d => d.issuer === co.ticker && d.cached_locally).length
            : co.filingsCount;
          return (
            <span className="inline-flex items-center gap-1 text-xs font-medium text-[var(--positive)] whitespace-nowrap">
              <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
              {isVi ? "Sẵn sàng" : "Cached"} {cached > 0 && "(" + cached + ")"}
            </span>
          );
        }
        return (
          <span className="inline-flex items-center gap-1 text-xs text-[var(--ink-muted)] whitespace-nowrap">
            <CloudDownload className="w-3.5 h-3.5 shrink-0" />
            {co.market === "US"
              ? liveSec
                ? (isVi ? "Tự kéo EDGAR" : "Live EDGAR fetch")
                : (isVi ? "Cần Live SEC" : "Requires Live SEC")
              : (isVi ? "Tự kéo HOSE" : "Auto-fetch HOSE")}
          </span>
        );
      },
    },
    {
      id: "actions",
      header: isVi ? "Thao tác" : "Actions",
      enableSorting: false,
      cell: ({ row }) => {
        const co = row.original;
        const watched = watchlist.some((w) => w.ticker === co.ticker && w.market === co.market);
        const sampleQ = co.market === "VN"
          ? vnReportQuestion(co.ticker, periodOf(co), co.sector === "banking", isVi)
          : assetQuestion(co);
        const canQuery = co.market === "VN" || co.availability === "cached" || liveSec;
        return (
          <div className="flex items-center gap-1.5 flex-wrap">
            <Button variant="secondary" size="sm" onClick={() => { setSelectedCompany(co); setProfileTab("overview"); }}>
              <Eye className="w-3.5 h-3.5" /> {isVi ? "Hồ sơ" : "Profile"}
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={!canQuery}
              onClick={() => onAskCompany(sampleQ, co.sourceMode)}
            >
              {co.availability === "on_demand" ? <CloudDownload className="w-3.5 h-3.5" /> : <Search className="w-3.5 h-3.5" />}
              {co.availability === "on_demand"
                ? (isVi ? "Tải & Phân tích" : "Fetch & Research")
                : (isVi ? "Nghiên cứu" : "Research")}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={watched}
              onClick={() => {
                onAddWatchlist({ ticker: co.ticker, name: co.name, market: co.market });
                onToast(isVi ? `Đã thêm ${co.ticker} vào danh sách theo dõi` : `Added ${co.ticker} to watchlist`);
              }}
            >
              <Star className="w-3.5 h-3.5" /> {watched ? (isVi ? "Đã theo dõi" : "Watched") : (isVi ? "Theo dõi" : "Watch")}
            </Button>
          </div>
        );
      },
    },
  ], [isVi, liveSec, workspace, vnSources, vnTop50, watchlist, onAddWatchlist, onAskCompany, onToast]);

  const companyDocs = useMemo(() => {
    if (!selectedCompany) return [];
    if (selectedCompany.market === "VN") {
      return vnSources.filter((s) => s.issuer.toUpperCase() === selectedCompany.ticker.toUpperCase());
    }
    return [];
  }, [selectedCompany, vnSources]);

  const secDocs = (workspace?.filings || []).filter(f => f.ticker === selectedCompany?.ticker);
  const sector = vnTop50.find(c => c.ticker === selectedCompany?.ticker);
  const figureNames: Record<string, string> = isVi
    ? { revenue: "Doanh thu", operating_income: "Lợi nhuận hoạt động", total_assets: "Tổng tài sản", operating_cash_flow: "Dòng tiền hoạt động" }
    : { revenue: "Revenue", operating_income: "Operating income", total_assets: "Total assets", operating_cash_flow: "Operating cash flow" };

  function periodOf(co: CompanyRow) {
    if (co.market === "VN") {
      const year = annualYears(vnTop50.find(c => c.ticker === co.ticker))[0];
      if (year) return "FY" + year;
      const report = vnSources.filter(d => d.issuer === co.ticker && d.period_end)
        .sort((a, b) => b.period_end.localeCompare(a.period_end))[0];
      if (report) return reportPeriod(report);
    } else {
      const filing = latestFiling(workspace, co.ticker);
      if (filing) return filing.period;
    }
    return useVietnamese(co) ? "năm tài chính mới nhất" : "the latest fiscal year";
  }

  function useVietnamese(co: CompanyRow) {
    return isVi && (co.sourceMode !== "frozen" || Boolean(workspace?.translation_model));
  }

  function assetQuestion(co: CompanyRow) {
    return useVietnamese(co) ? "Tổng tài sản của " + co.ticker + " trong " + periodOf(co) + " là bao nhiêu?"
      : "What were " + (co.sourceMode === "frozen" ? co.name : co.ticker) + "'s total assets in " + periodOf(co) + "?";
  }

  function statementQuestions(co: CompanyRow) {
    const issuer = co.sourceMode === "frozen" ? co.name : co.ticker;
    const metric = (vi: string, en: string) => useVietnamese(co)
      ? vi + " của " + co.ticker + " trong " + periodOf(co) + " là bao nhiêu?"
      : "What was " + issuer + "'s " + en + " in " + periodOf(co) + "?";
    const vn = co.market === "VN";
    const bank = vn && co.sector === "banking";
    return {
      income: [
        ...(bank ? [] : [metric(vn ? "Doanh thu thuần" : "Doanh thu", vn ? "net revenue" : "total revenue")]),
        vn ? metric("Lợi nhuận trước thuế", "profit before tax") : metric("Lợi nhuận hoạt động", "operating income"),
      ],
      balance: [assetQuestion(co), vn ? metric("Vốn chủ sở hữu", "equity") : metric("Tiền và tương đương tiền", "cash and cash equivalents")],
      cashflow: [metric("Lưu chuyển tiền thuần từ hoạt động kinh doanh", "operating cash flow")],
      ratios: [metric(vn ? "Biên lợi nhuận gộp" : "Biên lợi nhuận hoạt động", vn ? "gross margin" : "operating margin")],
      notes: [useVietnamese(co) ? "Thuyết minh doanh thu theo bộ phận của " + co.ticker + " trong " + periodOf(co)
        : "What segments does " + issuer + " disclose in " + periodOf(co) + "?"],
    };
  }

  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsCompanies")}</h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">
            {isVi
              ? `Danh mục ${allRows.length}+ doanh nghiệp (Top-50 HOSE Việt Nam & 30 cổ phiếu lớn US SEC) + tra cứu trực tiếp toàn bộ ~10.000 mã SEC EDGAR theo yêu cầu.`
              : `${allRows.length}+ browsable issuers (Vietnam Top-50 HOSE & 30 U.S. SEC blue chips) plus live search across ~10,000+ SEC EDGAR companies on demand.`}
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <SegmentedPill
            ariaLabel={isVi ? "Lọc thị trường" : "Filter market"}
            size="xs"
            value={marketFilter}
            onChange={setMarketFilter}
            options={[
              { value: "all", label: isVi ? `Tất cả (${allRows.length})` : `All (${allRows.length})` },
              { value: "US", label: `US SEC (${usCount})` },
              { value: "VN", label: `Vietnam (${vnCount})` },
            ]}
          />
        </div>
      </div>

      {/* Live Universal SEC EDGAR (~10,000+ issuers) & Vietnam Auto-Fetch Bar */}
      <Panel className="p-4 space-y-3">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div className="min-w-0">
            <strong className="text-sm">
              {isVi ? "Tra cứu mở rộng toàn sàn US SEC EDGAR (~10.000+ mã) & Tự kéo về kho" : "Universal SEC EDGAR Lookup (~10,000+ U.S. Issuers) & On-Demand Auto-Fetch"}
            </strong>
            <p className="text-xs text-[var(--ink-muted)] m-0 mt-0.5">
              {liveSec
                ? (isVi ? "Nếu doanh nghiệp Mỹ chưa có trong bảng dưới, gõ mã chứng khoán bất kỳ (VD: UBER, SBUX, PLTR, TSM…) để FiSco tự kéo hồ sơ 10-K/XBRL ngay." : "Need an issuer outside the list below? Type any U.S. ticker or company name (e.g., UBER, SBUX, PLTR) to auto-fetch 10-K/XBRL filings on demand.")
                : (isVi ? "Bật Live SEC (-LiveSEC) để tự kéo hơn 10.000 doanh nghiệp SEC EDGAR ngoài gói cục bộ." : "Enable Live SEC (-LiveSEC) to auto-fetch any of ~10,000+ SEC EDGAR issuers beyond the local bundle.")}
            </p>
          </div>
          <div className="relative w-full sm:w-[320px]">
            <Search className="w-3.5 h-3.5 text-[var(--ink-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <Input
              type="search"
              value={universalQuery}
              onChange={(e) => setUniversalQuery(e.target.value)}
              placeholder={isVi ? "Tìm bất kỳ mã SEC nào (VD: AAPL, UBER, SBUX)…" : "Search any SEC ticker or name (e.g. AAPL, UBER)…"}
              className="pl-9 w-full"
            />
            {searchingSec && <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--brand-accent)] absolute right-3 top-1/2 -translate-y-1/2" />}
          </div>
        </div>
        {secSuggestions.length > 0 && (
          <div className="pt-2.5 border-t border-[var(--border-default)] grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2">
            {secSuggestions.map((s) => (
              <div
                key={`${s.cik}-${s.ticker}`}
                className="p-2.5 rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-subtle)]/55 flex items-center justify-between gap-2"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono-code font-bold text-xs text-[var(--brand-accent)]">{s.ticker}</span>
                    <span className="text-[10.5px] font-mono-code text-[var(--ink-muted)]">CIK {s.cik}</span>
                  </div>
                  <div className="text-xs text-[var(--ink-primary)] truncate">{s.title}</div>
                </div>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={!liveSec}
                  onClick={() => onAskCompany(`What were ${s.ticker}'s revenue and operating margin in the latest fiscal year?`, "live_sec")}
                >
                  <CloudDownload className="w-3 h-3" />
                  {isVi ? "Tải & Hỏi" : "Fetch"}
                </Button>
              </div>
            ))}
          </div>
        )}
      </Panel>

      {selectedCompany && (
        <Panel className="p-5 space-y-4 border-[var(--brand-accent)]">
          <div className="flex items-start justify-between gap-4 flex-wrap">
            <div>
              <div className="flex items-center gap-2">
                <Badge tone={selectedCompany.market === "VN" ? "positive" : "brand"}>{selectedCompany.ticker} · {selectedCompany.market === "VN" ? "Vietnam" : "United States"}</Badge>
                <span className="text-xs text-[var(--ink-muted)]">{selectedCompany.filingsCount} {isVi ? "hồ sơ trong danh mục" : selectedCompany.filingsCount === 1 ? "listed filing" : "listed filings"}</span>
              </div>
              <h2 className="text-xl font-bold mt-1">{selectedCompany.name}</h2>
            </div>
            <Button variant="ghost" size="sm" onClick={() => setSelectedCompany(null)}>
              {tr(lang, "close")}
            </Button>
          </div>

          <GlidingTabBar
            ariaLabel={isVi ? "Thẻ hồ sơ công ty" : "Company profile tabs"}
            activeId={profileTab}
            onChange={setProfileTab}
            tabs={[
              { id: "overview", label: isVi ? "Tổng quan" : "Overview" },
              { id: "financials", label: isVi ? "Khám phá BCTC" : "Financial Statements" },
              { id: "reports", label: isVi ? "Báo cáo" : "Reports", count: selectedCompany.filingsCount },
            ]}
          />

          {profileTab === "overview" && (
            <div className="space-y-3 text-sm">
              <dl className="grid grid-cols-2 lg:grid-cols-3 gap-3 text-xs">
                {[
                  [isVi ? "Ngành" : "Sector", (isVi && sector?.industry_vi) || selectedCompany.sector],
                  [isVi ? "Nguồn dữ liệu" : "Filing source", selectedCompany.market === "VN" ? sector?.venue || companyDocs[0]?.venue || "VAS" : "SEC EDGAR"],
                  [isVi ? "Phạm vi dữ liệu" : "Coverage", selectedCompany.market === "VN"
                    ? [...new Set(companyDocs.map(d => d.period_end.slice(0, 4)).concat((sector?.filings || []).map(f => String(f.fiscal_year))))].sort().reverse().join(" · ")
                    : secDocs.map(d => d.form + " · " + d.period).join(", ")],
                ].map(([label, value]) => (
                  <div key={label} className="space-y-1">
                    <dt className="text-[var(--ink-muted)]">{label}</dt>
                    <dd className="font-medium">{value || (isVi ? "Chưa có trong kho" : "Not indexed")}</dd>
                  </div>
                ))}
              </dl>
              {secDocs.map(doc => (
                <div key={doc.id} className="space-y-3">
                  <div className="grid grid-cols-2 xl:grid-cols-4 gap-2">
                    {doc.figures.map(f => (
                      <div key={f.metric} title={f.tag} className="p-3 rounded-lg border border-[var(--border-default)] bg-[var(--bg-subtle)]">
                        <div className="text-xs text-[var(--ink-secondary)]">{figureNames[f.metric] || f.metric}</div>
                        <div className="mt-1 font-semibold tabular-nums break-words">{/^-?\d+$/.test(f.amount) ? BigInt(f.amount).toLocaleString(isVi ? "vi-VN" : "en-US") : f.amount} {f.currency}</div>
                      </div>
                    ))}
                  </div>
                  <div className="flex flex-wrap items-center gap-3 text-xs">
                    <span>SEC Company Facts · {doc.period} · {isVi ? "Ngày nộp" : "Filed"} {doc.filed}</span>
                    <a className="underline" href={doc.url} target="_blank" rel="noreferrer">{doc.accession}</a>
                    <a className="underline" href={"/api/filings/" + encodeURIComponent(doc.id) + ".pdf"} target="_blank" rel="noreferrer">PDF</a>
                  </div>
                </div>
              ))}
              {selectedCompany.market === "VN" && companyDocs.filter(d => d.cached_locally).sort((a,b) => b.period_end.localeCompare(a.period_end)).slice(0,3).map(d => (
                <div key={d.source_id} className="text-xs flex flex-wrap items-center gap-3">
                  <span>{reportPeriod(d)} · {d.accounting_regime} · {isVi ? ({ parent: "Riêng lẻ", consolidated: "Hợp nhất" }[d.scope] || d.scope) : d.scope} · {isVi ? "Công bố" : "Published"} {d.published_on_vn || "—"}</span>
                  {d.local_pdf_url && <a className="underline" href={d.local_pdf_url} target="_blank" rel="noreferrer">PDF</a>}
                </div>
              ))}
              <p className="text-xs text-[var(--ink-secondary)]">{isVi ? "Tra cứu chỉ tiêu" : "Explore financial metrics"}</p>
              <div className="flex flex-wrap gap-2">
                {[...statementQuestions(selectedCompany).income, ...statementQuestions(selectedCompany).balance].map((q) => (
                  <Button key={q} variant="secondary" size="sm" disabled={selectedCompany.market === "US" && !secDocs.length && !liveSec}
                    onClick={() => onAskCompany(q, selectedCompany.sourceMode)}>
                    {q}
                  </Button>
                ))}
              </div>
            </div>
          )}

          {profileTab === "financials" && (
            <div className="space-y-3">
              <SegmentedPill
                ariaLabel={isVi ? "Chọn báo cáo tài chính" : "Select financial statement"}
                size="xs"
                wrap
                value={stmtTab}
                onChange={setStmtTab}
                options={[
                  { value: "income", label: isVi ? "Kết quả kinh doanh" : "Income statement" },
                  { value: "balance", label: isVi ? "Cân đối kế toán" : "Balance sheet" },
                  { value: "cashflow", label: isVi ? "Lưu chuyển tiền tệ" : "Cash flow" },
                  { value: "ratios", label: isVi ? "Tỷ số" : "Ratios" },
                  { value: "notes", label: isVi ? "Thuyết minh" : "Notes" },
                ]}
              />
              <div className="space-y-2">
                {statementQuestions(selectedCompany)[stmtTab].map((q) => (
                  <button
                    key={q}
                    type="button"
                    disabled={selectedCompany.market === "US" && !secDocs.length && !liveSec}
                    onClick={() => onAskCompany(q, selectedCompany.sourceMode)}
                    className="w-full flex items-center justify-between px-3.5 py-2.5 rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:border-[var(--brand-accent)] text-left text-xs font-medium text-[var(--ink-primary)] cursor-pointer"
                  >
                    <span>{q}</span>
                    <span className="text-[var(--brand-accent)] font-semibold">{isVi ? "Truy xuất →" : "Query →"}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {profileTab === "reports" && (
            <div className="space-y-2 text-xs">
              {selectedCompany.market === "US" ? (
                <>
                  {secDocs.map(d => <a className="block underline" key={d.id} href={d.url} target="_blank" rel="noreferrer">{d.form} · {d.period} · {d.filed} · {d.accession}</a>)}
                  {!secDocs.length && (liveSec ? (isVi ? "Tra cứu EDGAR khi đặt câu hỏi." : "EDGAR filings are retrieved on request.") : (isVi ? "Chưa bật SEC trực tiếp." : "Live SEC is disabled."))}
                </>
              ) : companyDocs.length === 0 ? (
                <p className="text-[var(--ink-muted)]">{isVi ? "Báo cáo nằm trong danh mục VN Top-50 (tải theo yêu cầu khi đặt câu hỏi)." : "Listed in Vietnam Top-50 catalog (indexed on demand when queried)."}</p>
              ) : (
                companyDocs.map((d) => (
                  <div key={d.source_id} className="p-3 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] flex items-center justify-between gap-3">
                    <span>{d.issuer} · {humanizeCode(d.document_kind)} ({d.accounting_regime || "VAS"}) · {d.period_end} · {d.pdf_pages || "?"}p</span>
                    <Button variant="primary" size="sm" disabled={!d.cached_locally}
                      onClick={() => onAskCompany(vnReportQuestion(d.issuer, reportPeriod(d), selectedCompany.sector === "banking", isVi), "vn_filings", d.source_id)}>
                      {d.cached_locally ? (isVi ? "Nghiên cứu" : "Research") : (isVi ? "Chưa có PDF" : "PDF unavailable")}
                    </Button>
                  </div>
                ))
              )}
            </div>
          )}
        </Panel>
      )}

      <FinancialTable
        data={rows}
        columns={columns}
        searchable
        searchPlaceholder={isVi ? "Tìm theo mã cổ phiếu hoặc tên doanh nghiệp…" : "Search ticker or company name…"}
      />
    </div>
  );
}

export function DocumentsScreen({
  lang,
  workspace,
  vnSources,
  vnTop50 = [],
  onOpenSources,
  onAskDoc,
  onUploaded,
  onRefreshInventory,
  onToast,
}: {
  lang: Lang;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  vnTop50?: VnTop50Company[];
  onOpenSources: (sources: SourceRecord[], idx: number) => void;
  onAskDoc: (q: string, sourceMode: string, vnSourceId?: string) => void;
  onUploaded: (sourceId: string) => void;
  onRefreshInventory?: () => void;
  onToast: (m: string) => void;
}) {
  const isVi = lang === "vi";
  const [docTab, setDocTab] = useState<"cached" | "vn_catalog" | "sec_edgar">("cached");
  const [marketFilter, setMarketFilter] = useState<"all" | "US" | "VN">("all");
  const [dragging, setDragging] = useState(false);
  const [lastUploaded, setLastUploaded] = useState<{ sourceId: string; name: string } | null>(null);
  const [fetchingId, setFetchingId] = useState<string | null>(null);
  const [hoseQuery, setHoseQuery] = useState("");
  const [hoseBusy, setHoseBusy] = useState(false);
  const [hoseResults, setHoseResults] = useState<VnHoseFilingItem[]>([]);
  const [top50Filter, setTop50Filter] = useState("");
  const [secTicker, setSecTicker] = useState("AAPL");
  const [secPeriod, setSecPeriod] = useState("the latest fiscal year");
  const [secSuggests, setSecSuggests] = useState<IssuerSuggestion[]>([]);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [pendingFile, setPendingFile] = useState<File | null>(null);

  useEffect(() => {
    const q = secTicker.trim();
    if (docTab !== "sec_edgar" || q.length < 1) {
      setSecSuggests([]);
      return;
    }
    let cancelled = false;
    const t = window.setTimeout(() => {
      Api.suggestIssuers(q, 8)
        .then((r) => { if (!cancelled) setSecSuggests(r.suggestions || []); })
        .catch(() => { if (!cancelled) setSecSuggests([]); });
    }, 180);
    return () => { cancelled = true; window.clearTimeout(t); };
  }, [secTicker, docTab]);

  const cachedVnByTicker = useMemo(() => {
    const m = new Map<string, VnSourceItem>();
    const isAnnual = (s: VnSourceItem) =>
      String(s.period_end || "").endsWith("-12-31") ||
      /annual|full.?year|audited/i.test(`${s.document_kind || ""} ${s.assurance_status || ""}`);
    for (const s of vnSources) {
      if (!s.cached_locally) continue;
      const k = s.issuer.toUpperCase();
      const prev = m.get(k);
      if (!prev) {
        m.set(k, s);
      } else {
        const sAnn = isAnnual(s);
        const pAnn = isAnnual(prev);
        if ((sAnn && !pAnn) || (sAnn === pAnn && (s.period_end || "") > (prev.period_end || ""))) {
          m.set(k, s);
        }
      }
    }
    return m;
  }, [vnSources]);

  const filteredTop50 = useMemo(() => {
    const q = top50Filter.trim().toLowerCase();
    const list = !q
      ? vnTop50
      : vnTop50.filter((c) => `${c.ticker} ${c.name} ${c.sector || ""}`.toLowerCase().includes(q));
    return [...list].sort((a, b) => {
      const aCached = Boolean(cachedVnByTicker.has(a.ticker.toUpperCase()) || (a.filings || []).some((f) => f.cached_locally));
      const bCached = Boolean(cachedVnByTicker.has(b.ticker.toUpperCase()) || (b.filings || []).some((f) => f.cached_locally));
      if (aCached !== bCached) return aCached ? -1 : 1;
      return a.ticker.localeCompare(b.ticker);
    });
  }, [vnTop50, top50Filter, cachedVnByTicker]);

  interface DocRow {
    id: string;
    company: string;
    type: string;
    period: string;
    published: string;
    market: "US" | "VN";
    statusLabel: string;
    pages?: number;
    pdfUrl?: string | null;
    officialUrl?: string | null;
    sourceMode: string;
  }

  const docs = useMemo<DocRow[]>(() => {
    const out: DocRow[] = [];
    for (const f of workspace?.filings || []) {
      out.push({
        id: f.id, company: f.company, type: "Form " + f.form, period: f.period,
        published: f.filed, market: "US", statusLabel: isVi ? "Đã lập chỉ mục" : "Indexed",
        pdfUrl: "/api/filings/" + encodeURIComponent(f.id) + ".pdf", officialUrl: f.url, sourceMode: "frozen",
      });
    }
    for (const f of workspace?.archive_filings || []) {
      out.push({
        id: f.id, company: f.company, type: f.form.toUpperCase(), period: f.period || "—",
        published: "—", market: "US", statusLabel: isVi ? "Kho lưu trữ" : "Archived",
        pdfUrl: "/api/filings/" + encodeURIComponent(f.id) + ".pdf", officialUrl: f.url, sourceMode: "archive",
      });
    }
    for (const s of vnSources) {
      out.push({
        id: s.source_id,
        company: s.issuer,
        type: `${humanizeCode(s.document_kind)} (${s.accounting_regime || "VAS"})`,
        period: reportPeriod(s),
        published: s.published_on_vn || "—",
        market: "VN",
        statusLabel:
          s.source_type === "user_upload"
            ? (isVi ? "Người dùng tải lên" : "User upload")
            : s.cached_locally
              ? (isVi ? "Sẵn sàng cục bộ" : "Cached local")
              : (isVi ? "Chưa tải PDF" : "Not cached"),
        pages: s.pdf_pages,
        pdfUrl: s.cached_locally ? s.local_pdf_url : null,
        officialUrl: s.official_url,
        sourceMode: "vn_filings",
      });
    }
    return marketFilter === "all" ? out : out.filter((d) => d.market === marketFilter);
  }, [workspace, vnSources, marketFilter, isVi]);

  const handleFetchFiling = async (sourceId: string, ticker: string, fiscalYear?: number) => {
    setFetchingId(sourceId || ticker);
    try {
      const res = await Api.fetchVnFiling({ source_id: sourceId || undefined, ticker, fiscal_year: fiscalYear });
      if (sourceId && res?.local_pdf_url) {
        setHoseResults((rows) => rows.map((row) => row.source_id === sourceId
          ? { ...row, cached_locally: true, local_pdf_url: res.local_pdf_url }
          : row));
      }
      onRefreshInventory?.();
      onToast(
        isVi
          ? `Đã tải & kiểm định SHA-256 cho ${ticker} (${fiscalYear || "mới nhất"}). Sẵn sàng xem PDF và phân tích!`
          : `Downloaded & verified SHA-256 for ${ticker} (${fiscalYear || "latest"}). Ready to inspect or analyze!`,
      );
      if (res?.local_pdf_url) {
        onOpenSources(
          [
            {
              id: res.version?.source_id || sourceId,
              company: ticker,
              document: res.version?.source_id || sourceId,
              form: "Vietnam VAS PDF",
              period: res.event?.period_end || String(fiscalYear || ""),
              filed: res.event?.published_on_vn || "",
              page: 1,
              local_pdf_url: `${res.local_pdf_url}#page=1`,
            },
          ],
          0,
        );
      }
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Could not fetch filing from HOSE");
    } finally {
      setFetchingId(null);
    }
  };

  const handleHoseSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    const tk = hoseQuery.trim().toUpperCase();
    if (!tk) return;
    setHoseBusy(true);
    try {
      const res = await Api.listVnHoseFilings(tk);
      setHoseResults(res.filings || []);
      if (!res.filings?.length) {
        onToast(isVi ? `Không tìm thấy hồ sơ HOSE công khai cho mã ${tk}.` : `No official HOSE filings found for ${tk}.`);
      }
    } catch (err) {
      onToast(err instanceof Error ? err.message : "HOSE lookup unavailable");
    } finally {
      setHoseBusy(false);
    }
  };

  const handleFile = (file?: File) => {
    if (!file) return;
    setLastUploaded(null);
    setPendingFile(file);
  };

  const columns = useMemo<ColumnDef<DocRow>[]>(() => [
    { accessorKey: "company", header: isVi ? "Doanh nghiệp" : "Company" },
    { accessorFn: (r) => `${r.type}${r.pages ? ` · ${r.pages}p` : ""}`, id: "doc", header: isVi ? "Tài liệu" : "Document" },
    { accessorKey: "period", header: isVi ? "Kỳ" : "Period", meta: { mono: true } },
    { accessorKey: "published", header: isVi ? "Công bố" : "Published", meta: { mono: true } },
    {
      id: "market",
      header: isVi ? "Thị trường" : "Market",
      cell: ({ row }) => (
        <div className="flex items-center gap-1.5">
          <Badge tone={row.original.market === "VN" ? "positive" : "brand"}>{row.original.market}</Badge>
          <span className="text-[11px] text-[var(--ink-muted)]">{row.original.statusLabel}</span>
        </div>
      ),
    },
    {
      id: "actions",
      header: isVi ? "Thao tác" : "Actions",
      enableSorting: false,
      cell: ({ row }) => {
        const d = row.original;
        return (
          <div className="flex items-center gap-1.5 flex-wrap">
            {d.pdfUrl && (
              <>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => onOpenSources([{ id: d.id, company: d.company, document: d.id, form: d.type, period: d.period, filed: d.published, page: 1, local_pdf_url: `${d.pdfUrl}#page=1`, official_url: d.officialUrl }], 0)}
                >
                  <Eye className="w-3.5 h-3.5" /> {isVi ? "Xem PDF" : "PDF"}
                </Button>
                <a
                  href={d.pdfUrl}
                  download={`${d.id}.pdf`}
                  title={isVi ? "Tải tệp PDF về máy" : "Download verified PDF"}
                  className="h-8 px-2.5 rounded-[7px] border border-[var(--border-default)] bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] text-xs font-medium text-[var(--ink-secondary)] inline-flex items-center gap-1 no-underline"
                >
                  <Download className="w-3.5 h-3.5" />
                </a>
              </>
            )}
            <Button
              variant="primary"
              size="sm"
              onClick={() =>
                onAskDoc(
                  d.sourceMode === "archive" ? "" : d.market === "VN"
                    ? vnReportQuestion(d.company, d.period, vnTop50.some(c => c.ticker === d.company && c.sector === "banking"), isVi)
                    : isVi && workspace?.translation_model ? "Tổng tài sản của " + d.company + " trong " + d.period + " là bao nhiêu?"
                      : "What were " + d.company + "'s total assets in " + d.period + "?",
                  d.sourceMode,
                  (d.market === "VN" || d.sourceMode === "archive") && d.pdfUrl ? d.id : undefined,
                )
              }
            >
              {d.sourceMode === "archive" ? (isVi ? "Hỏi về hồ sơ" : "Ask about filing") : d.market === "VN" && !d.pdfUrl ? (isVi ? "Tìm cùng kỳ" : "Find same period") : (isVi ? "Phân tích" : "Research")}
            </Button>
          </div>
        );
      },
    },
  ], [isVi, onOpenSources, onAskDoc, vnTop50, workspace]);

  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsDocuments")}</h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">
            {isVi
              ? "Xem trực tiếp PDF, tải về máy, kéo thêm báo cáo Top-50 Việt Nam & HOSE theo nhu cầu, hoặc tải PDF/ảnh chụp để OCR cục bộ."
              : "Inspect or download cached filings, fetch missing Top-50 Vietnam & live HOSE filings in one click, or upload PDFs & table photos for offline OCR."}
          </p>
        </div>
        <SegmentedPill
          ariaLabel={isVi ? "Nguồn tài liệu" : "Document sources"}
          size="xs"
          value={docTab}
          onChange={setDocTab}
          options={[
            { value: "cached", label: isVi ? `Kho cục bộ (${docs.length})` : `Local Cached (${docs.length})` },
            { value: "vn_catalog", label: isVi ? `Top-50 VN & HOSE (${vnTop50.length})` : `Top-50 VN & HOSE (${vnTop50.length})` },
            { value: "sec_edgar", label: "US SEC EDGAR" },
          ]}
        />
      </div>

      {pendingFile && (
        <VnUploadDialog
          file={pendingFile}
          isVi={isVi}
          onDismiss={() => setPendingFile(null)}
          onUploaded={(sourceId) => {
            setPendingFile(null);
            setLastUploaded({ sourceId, name: pendingFile.name });
            onUploaded(sourceId);
            onToast(isVi ? "Đã lưu báo cáo." : "Report saved.");
          }}
        />
      )}
      <div
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => { e.preventDefault(); setDragging(false); handleFile(e.dataTransfer.files?.[0]); }}
        className={`relative overflow-hidden rounded-[12px] border-2 border-dashed p-7 text-center flex flex-col items-center gap-2.5 transition-colors ${
          dragging ? "border-[var(--brand-accent)] bg-[var(--brand-subtle)]" : "border-[var(--border-strong)] bg-[var(--bg-surface)]"
        }`}
      >
        <Upload className="w-6 h-6 text-[var(--brand-accent)]" />
        <strong className="text-sm">
          {isVi
            ? "Tải lên Báo cáo tài chính PDF hoặc Ảnh chụp bảng số liệu (PNG, JPG, WebP · <= 38 MiB)"
            : "Upload a Vietnamese Financial Report PDF or Table Photo (PNG, JPG, WebP · <= 38 MiB)"}
        </strong>
        <p className="text-xs text-[var(--ink-muted)] max-w-xl leading-relaxed">
          {isVi
            ? "Trình duyệt chuyển ảnh sang PDF. Báo cáo dạng ảnh cần OCR để trích xuất số liệu."
            : "Your browser converts images to PDF. Scanned reports require OCR for data extraction."}
        </p>
        <input
          ref={fileRef}
          type="file"
          accept="application/pdf,image/png,image/jpeg,image/webp,.pdf,.png,.jpg,.jpeg,.webp"
          className="sr-only"
          onChange={(e) => {
            handleFile(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
        <Button variant="primary" size="sm" onClick={() => fileRef.current?.click()}>
          <Upload className="w-3.5 h-3.5" /> {isVi ? "Chọn PDF hoặc Ảnh BCTC" : "Choose PDF or Image"}
        </Button>
        {lastUploaded && (
          <div className="mt-1 px-3.5 py-2 rounded-[8px] bg-[var(--positive-bg)] border border-[var(--positive-border)] flex items-center flex-wrap justify-center gap-3 text-xs text-[var(--positive)]">
            <span>
              {isVi ? `Đã lưu "${lastUploaded.name}" vào kho cục bộ.` : `Saved "${lastUploaded.name}" into local inventory.`}
            </span>
            <Button
              variant="secondary"
              size="sm"
              onClick={() =>
                onAskDoc(
                  isVi
                    ? "Doanh thu thuần trong báo cáo vừa tải lên là bao nhiêu?"
                    : "What is net revenue in the uploaded financial report?",
                  "vn_filings",
                  lastUploaded.sourceId,
                )
              }
            >
              {isVi ? "Hỏi ngay trên tài liệu này →" : "Query this document now →"}
            </Button>
          </div>
        )}
      </div>

      {docTab === "cached" && (
        <div className="space-y-3">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <span className="text-xs font-semibold text-[var(--ink-muted)]">
              {isVi ? "Lọc theo thị trường:" : "Filter market:"}
            </span>
            <SegmentedPill
              ariaLabel={isVi ? "Lọc thị trường tài liệu" : "Filter document market"}
              size="xs"
              value={marketFilter}
              onChange={setMarketFilter}
              options={[
                { value: "all", label: isVi ? "Tất cả" : "All" },
                { value: "US", label: "US SEC" },
                { value: "VN", label: "Vietnam VAS" },
              ]}
            />
          </div>
          <FinancialTable
            data={docs}
            columns={columns}
            searchable
            searchPlaceholder={isVi ? "Lọc báo cáo theo doanh nghiệp, kỳ, loại…" : "Filter filings by company, period, or type…"}
          />
        </div>
      )}

      {docTab === "vn_catalog" && (
        <div className="space-y-4">
          <Panel className="p-4 space-y-3">
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <div>
                <strong className="text-sm">{isVi ? "Tra cứu trực tiếp BCTC từ HOSE theo mã chứng khoán" : "Live HOSE Financial Filing Discovery"}</strong>
                <p className="text-xs text-[var(--ink-muted)] m-0 mt-0.5">
                  {isVi ? "Nhập bất kỳ mã HOSE nào (VD: FPT, VCB, HPG, MWG, ACB, SSI…) để xem danh sách BCTC chính thức và tải về máy." : "Enter any HOSE ticker (e.g., FPT, VCB, HPG, MWG, ACB, SSI) to discover official filings and download locally."}
                </p>
              </div>
              <form onSubmit={handleHoseSearch} className="flex items-center gap-2">
                <Input
                  value={hoseQuery}
                  onChange={(e) => setHoseQuery(e.target.value)}
                  placeholder={isVi ? "Nhập mã CK (VD: HPG)…" : "Ticker (e.g. HPG)…"}
                  className="w-[180px]"
                />
                <Button type="submit" variant="primary" size="sm" disabled={hoseBusy || !hoseQuery.trim()}>
                  {hoseBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
                  {isVi ? "Tìm trên HOSE" : "Search HOSE"}
                </Button>
              </form>
            </div>
            {hoseResults.length > 0 && (
              <div className="pt-2 border-t border-[var(--border-default)] grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {hoseResults.slice(0, 8).map((item) => (
                  <div key={item.source_id} className="p-3 rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-subtle)]/55 flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-[var(--ink-primary)] truncate">{item.title || item.file_name || item.source_id}</div>
                      <div className="text-[11px] font-mono-code text-[var(--ink-muted)]">{item.period_end || "—"} · {item.published_on_vn || "—"}</div>
                    </div>
                    {item.cached_locally && item.local_pdf_url ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => onAskDoc(`Doanh thu thuần của ${item.ticker} trong báo cáo ${item.fiscal_period} là bao nhiêu?`, "vn_filings", item.source_id)}
                      >
                        {isVi ? "Phân tích" : "Research"}
                      </Button>
                    ) : (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={fetchingId === item.source_id}
                        onClick={() => void handleFetchFiling(item.source_id, item.ticker, item.fiscal_year)}
                      >
                        {fetchingId === item.source_id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CloudDownload className="w-3.5 h-3.5" />}
                        {isVi ? "Tải về máy" : "Fetch PDF"}
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </Panel>

          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="relative w-full sm:w-[340px]">
              <Search className="w-3.5 h-3.5 text-[var(--ink-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <Input
                type="search"
                value={top50Filter}
                onChange={(e) => setTop50Filter(e.target.value)}
                placeholder={isVi ? "Lọc nhanh trong Top-50 VN (VD: FPT, VCB, Ngân hàng)…" : "Filter Top-50 Vietnam catalog by ticker or name…"}
                className="pl-9 w-full"
              />
            </div>
            <span className="text-xs text-[var(--ink-muted)]">
              {isVi
                ? `${cachedVnByTicker.size} doanh nghiệp đã sẵn sàng cục bộ · ${filteredTop50.length}/${vnTop50.length} mã hiển thị`
                : `${cachedVnByTicker.size} issuers cached locally · showing ${filteredTop50.length}/${vnTop50.length}`}
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3.5">
            {filteredTop50.map((co) => {
              const filing = (co.filings || [])[0];
              const localSrc = cachedVnByTicker.get(co.ticker.toUpperCase());
              const isCached = Boolean(filing?.cached_locally || localSrc);
              const cachedYear = localSrc?.period_end?.slice(0, 4) || String(filing?.fiscal_year || "");
              const cachedPeriod = localSrc ? reportPeriod(localSrc) : cachedYear ? "FY" + cachedYear : "";
              const cachedSourceId = localSrc?.source_id || filing?.source_id || "";
              const cachedPdfUrl = localSrc?.local_pdf_url || filing?.local_pdf_url || null;
              const hasNewerOnHose = Boolean(filing && !filing.cached_locally && (!localSrc || String(filing.fiscal_year) !== cachedYear));
              const isBusy = fetchingId === (filing?.source_id || co.ticker);
              return (
                <Panel key={co.ticker} className="relative overflow-hidden p-4 flex flex-col justify-between gap-3">
                  {isBusy && <div className="fisco-progress-beam absolute top-0 left-0 right-0" aria-hidden="true" />}
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-mono-code font-bold text-sm text-[var(--brand-accent)]">{co.ticker}</span>
                        <span className="text-[11px] font-mono-code text-[var(--ink-muted)]">
                          {isCached ? cachedPeriod : filing?.fiscal_year ? `FY${filing.fiscal_year}` : "HOSE"}
                        </span>
                      </div>
                      <div className="text-xs font-medium text-[var(--ink-primary)] truncate mt-0.5">{co.name}</div>
                    </div>
                    {isCached ? (
                      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--positive)] shrink-0">
                        <CheckCircle2 className="w-3.5 h-3.5" /> {isVi ? `Sẵn sàng (${cachedYear})` : `Cached (${cachedYear})`}
                      </span>
                    ) : (
                      <span className="text-[11px] text-[var(--ink-muted)] shrink-0">{isVi ? "Trên HOSE" : "On HOSE"}</span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 flex-wrap pt-2 border-t border-[var(--border-default)]">
                    {isCached ? (
                      <>
                        {cachedPdfUrl && (
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => onOpenSources([{ id: cachedSourceId, company: co.ticker, document: cachedSourceId, form: "Vietnam VAS PDF", period: cachedPeriod, page: 1, local_pdf_url: `${cachedPdfUrl}#page=1` }], 0)}
                          >
                            <Eye className="w-3.5 h-3.5" /> PDF
                          </Button>
                        )}
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={!cachedPeriod || !cachedSourceId}
                          onClick={() => onAskDoc(vnReportQuestion(co.ticker, cachedPeriod, co.sector === "banking", isVi), "vn_filings", cachedSourceId)}
                        >
                          {isVi ? "Phân tích" : "Analyze"}
                        </Button>
                        {hasNewerOnHose && filing && (
                          <Button
                            variant="ghost"
                            size="sm"
                            disabled={isBusy}
                            onClick={() => void handleFetchFiling(filing.source_id || "", co.ticker, filing.fiscal_year)}
                          >
                            {isBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CloudDownload className="w-3.5 h-3.5" />}
                            {isVi ? `Tải FY${filing.fiscal_year}` : `FY${filing.fiscal_year}`}
                          </Button>
                        )}
                      </>
                    ) : (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={isBusy}
                        onClick={() => void handleFetchFiling(filing?.source_id || "", co.ticker, filing?.fiscal_year)}
                      >
                        {isBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CloudDownload className="w-3.5 h-3.5" />}
                        {isBusy ? (isVi ? "Đang tải từ HOSE…" : "Fetching…") : (isVi ? "Tải từ HOSE về máy" : "Fetch from HOSE")}
                      </Button>
                    )}
                  </div>
                </Panel>
              );
            })}
          </div>
        </div>
      )}

      {docTab === "sec_edgar" && (
        <div className="space-y-4">
          <Panel className="p-5 space-y-4">
            <div className="flex items-center justify-between flex-wrap gap-3">
              <div>
                <strong className="text-sm">{isVi ? "Tra cứu & Tự kéo hồ sơ U.S. SEC EDGAR theo mã cổ phiếu Mỹ" : "On-Demand U.S. SEC EDGAR Acquisition"}</strong>
                <p className="text-xs text-[var(--ink-muted)] m-0 mt-0.5">
                  {workspace?.live_sec_enabled
                    ? (isVi ? "Chế độ Live SEC EDGAR đang BẬT — nhập bất kỳ mã Mỹ nào để FiSco tự kéo 10-K/10-Q/XBRL mới nhất về SourceCache." : "Live SEC EDGAR is ACTIVE — enter any U.S. ticker to auto-fetch verified 10-K/10-Q/XBRL facts.")
                    : (isVi ? "Live SEC chưa bật. Chỉ có thể mở báo cáo trong kho đã nạp." : "Live SEC is disabled. Only loaded filings are available.")}
                </p>
              </div>
              <Badge tone={workspace?.live_sec_enabled ? "positive" : "warning"}>
                {workspace?.live_sec_enabled ? "Live SEC Active" : "Offline Local Bundle"}
              </Badge>
            </div>
            <div className="flex items-end gap-3 flex-wrap">
              <label className="space-y-1">
                <span className="text-xs font-semibold text-[var(--ink-secondary)]">US Ticker / Company</span>
                <Input value={secTicker} onChange={(e) => setSecTicker(e.target.value.toUpperCase())} className="w-[180px] font-mono-code" placeholder="AAPL, MSFT, NVDA…" />
              </label>
              <label className="space-y-1">
                <span className="text-xs font-semibold text-[var(--ink-secondary)]">{isVi ? "Kỳ báo cáo" : "Period"}</span>
                <Select value={secPeriod} onChange={(e) => setSecPeriod(e.target.value)} className="w-[140px]">
                  <option value="the latest fiscal year">{isVi ? "Năm mới nhất" : "Latest FY"}</option>
                  {livePeriods().map(period => <option key={period}>{period}</option>)}
                </Select>
              </label>
              <Button
                variant="primary"
                size="sm"
                disabled={!workspace?.live_sec_enabled || !secTicker.trim()}
                onClick={() => onAskDoc(`What were ${secTicker.trim()}'s revenue and operating margin in ${secPeriod}?`, "live_sec")}
              >
                <CloudDownload className="w-3.5 h-3.5" />
                {isVi ? "Tự kéo EDGAR & Phân tích" : "Auto-Fetch EDGAR & Analyze"}
              </Button>
              {!workspace?.live_sec_enabled && (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    navigator.clipboard?.writeText(".\\demo.ps1 -LiveSEC");
                    onToast(isVi ? "Đã sao chép lệnh .\\demo.ps1 -LiveSEC" : "Copied .\\demo.ps1 -LiveSEC");
                  }}
                >
                  {isVi ? "Sao chép lệnh bật Live SEC" : "Copy -LiveSEC command"}
                </Button>
              )}
            </div>

            {secSuggests.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-2 border-t border-[var(--border-default)]">
                {secSuggests.map((s) => (
                  <button
                    key={`${s.cik}-${s.ticker}`}
                    type="button"
                    onClick={() => setSecTicker(s.ticker)}
                    className="px-2.5 py-1 rounded-[6px] border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:border-[var(--brand-accent)] text-xs cursor-pointer"
                  >
                    <strong className="font-mono-code text-[var(--brand-accent)]">{s.ticker}</strong>{" "}
                    <span className="text-[var(--ink-secondary)]">{s.title.slice(0, 28)}</span>
                  </button>
                ))}
              </div>
            )}

            <div className="pt-3 border-t border-[var(--border-default)] space-y-2.5">
              <div className="text-xs font-semibold text-[var(--ink-secondary)]">
                {isVi ? "Chọn nhanh 12 tập đoàn Mỹ lớn để kéo trực tiếp từ SEC EDGAR:" : "Quick-launch 12 major U.S. SEC EDGAR issuers:"}
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2.5">
                {CURATED_US_SEC_ISSUERS.slice(0, 12).map((u) => {
                  const local = latestFiling(workspace, u.ticker);
                  const isFrozenLocal = Boolean(local);
                  return (
                    <div
                      key={u.ticker}
                      className="p-3 rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-subtle)]/55 flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="font-mono-code text-xs font-bold text-[var(--brand-accent)]">{u.ticker}</div>
                        <div className="text-[11px] text-[var(--ink-secondary)] truncate">{u.name}</div>
                      </div>
                      <Button
                        variant={isFrozenLocal ? "secondary" : "primary"}
                        size="sm"
                        disabled={!isFrozenLocal && !workspace?.live_sec_enabled}
                        onClick={() =>
                          onAskDoc(
                            local
                              ? `What were ${local.company}'s total assets in ${local.period}?`
                              : `What were ${u.ticker}'s revenue and operating margin in ${secPeriod}?`,
                            isFrozenLocal ? "frozen" : "live_sec",
                          )
                        }
                      >
                        {isFrozenLocal ? (isVi ? "Mở" : "Open") : (isVi ? "Kéo" : "Fetch")}
                      </Button>
                    </div>
                  );
                })}
              </div>
            </div>
          </Panel>

          <FinancialTable
            data={docs.filter((d) => d.market === "US")}
            columns={columns}
          />
        </div>
      )}
    </div>
  );
}

const vnExamples = [
  { a: "VCB", b: "TCB", metric: "lợi nhuận trước thuế", year: "2024" },
  { a: "FPT", b: "VNM", metric: "doanh thu thuần", year: "2024" },
  { a: "HPG", b: "MWG", metric: "tổng tài sản", year: "2024" },
];

function comparisonQuestion({ a, b, metric, year }: typeof vnExamples[number]) {
  return "So sánh " + metric + " năm " + year + " giữa " + a + " và " + b;
}

export function CompareScreen({
  lang,
  dark,
  workspace,
  cutoff,
  vnTop50,
  onRecord,
  onOpenSources,
  onToast,
}: {
  lang: Lang;
  dark: boolean;
  workspace: WorkspaceInfo | null;
  cutoff: string;
  vnTop50: VnTop50Company[];
  onRecord: (q: string, result: NormalizedResearchResult, stages: string[], started: number) => void;
  onOpenSources: (sources: SourceRecord[], index: number) => void;
  onToast: (m: string) => void;
}) {
  const isVi = lang === "vi";
  const liveSec = Boolean(workspace?.live_sec_enabled);
  const [selection, setSelection] = useState(vnExamples[0]);
  const { a: vnCompA, b: vnCompB, metric: vnMetric, year: vnYear } = selection;
  const [vnResult, setVnResult] = useState<NormalizedResearchResult | null>(null);
  const [vnError, setVnError] = useState("");
  const [stage, setStage] = useState("");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  function changeSelection(next: typeof selection) {
    active.current?.abort();
    active.current = null;
    setStage("");
    setVnError("");
    setVnResult(null);
    setSelection(next);
  }

  async function compare(next: typeof selection) {
    if (active.current || !workspace?.vn_enabled || next.a === next.b) return;
    changeSelection(next);
    const controller = new AbortController();
    active.current = controller;
    const question = comparisonQuestion(next);
    const started = Date.now();
    const stages: string[] = [];
    setStage("understanding_question");
    try {
      const result = await Api.streamResearch({
        question, language: lang, mode: "auto", source_mode: "vn_filings", knowledge_as_of: cutoff || undefined,
      }, {
        signal: controller.signal,
        onProgress: (step) => {
          if (controller.signal.aborted) return;
          if (!stages.includes(step)) stages.push(step);
          setStage(step);
        },
      });
      if (controller.signal.aborted) return;
      setVnResult(result);
      onRecord(question, result, stages, started);
    } catch (error) {
      if (!controller.signal.aborted) setVnError(classifyError(error, lang).message);
    } finally {
      if (active.current === controller) {
        active.current = null;
        setStage("");
      }
    }
  }

  const bankSelected = vnTop50.some(co => co.sector === "banking" && [vnCompA, vnCompB].includes(co.ticker));
  const incompatibleMetric = bankSelected && vnMetric === "doanh thu thuần";
  const duplicate = vnCompA === vnCompB;
  const yearsFor = (ticker: string) => annualYears(vnTop50.find(c => c.ticker === ticker));
  const years = [...new Set([...yearsFor(vnCompA), ...yearsFor(vnCompB), vnYear])].sort().reverse();
  const peers = [vnCompA, vnCompB].map(ticker => vnResult?.cells.find(c =>
    c.ticker === ticker && c.status?.toLowerCase() === "verified" && c.fiscal_period === "FY" + vnYear &&
    c.unit === "VND" && c.value != null && Number.isFinite(Number(c.value))));
  const chartItems = peers.flatMap(cell => {
    if (!cell || !vnResult) return [];
    const sourceIndex = vnResult.sources.findIndex(s => s.ticker === cell.ticker && s.period === cell.fiscal_period);
    if (sourceIndex < 0) return [];
    const value = Number(cell.value) / 1e6;
    return [{ label: cell.ticker!, value, display: value.toLocaleString(isVi ? "vi-VN" : "en-US", { maximumFractionDigits: 6 }), sourceIndex }];
  });
  const chartReady = vnResult?.status === "VERIFIED" && !vnResult.rankingSuppressed && chartItems.length === 2 &&
    peers[0]?.metric_id && peers[0].metric_id === peers[1]?.metric_id && peers[0]?.reporting_scope === peers[1]?.reporting_scope;
  const [issuers, setIssuers] = useState("CSCO, PEP");
  const [kpis, setKpis] = useState("revenue,operating_margin,gross_margin,yoy_revenue_growth");
  const [grid, setGrid] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [exportingXlsx, setExportingXlsx] = useState(false);

  const trendEntries = Object.entries((grid?.chart_spec?.trends || grid?.trends?.metrics || {}) as Record<string, any>).slice(0, 4);
  const gridCells: any[] = Array.isArray(grid?.cells) ? grid.cells.filter((c: any) => c && (c.display_value || c.value != null)).slice(0, 32) : [];

  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div>
        <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsCompare")}</h1>
        <p className="text-sm text-[var(--ink-muted)] mt-1">
          {isVi ? "So sánh chỉ tiêu tài chính cùng kỳ giữa nhiều doanh nghiệp với bảng chuẩn hóa, biểu đồ Apache ECharts và xuất Excel/CSV." : "Compare verified financial metrics across peers with standardized tables, Apache ECharts visualizations, and Excel/CSV export."}
        </p>
      </div>

      <Panel className="p-5 space-y-4">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <strong className="text-sm">{isVi ? "So sánh doanh nghiệp Việt Nam" : "Compare Vietnamese companies"}</strong>
        </div>
        <div className="grid grid-cols-2 lg:grid-cols-[1fr_1fr_2fr_6rem_auto] gap-3 items-end">
          <label className="space-y-1">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">{isVi ? "Doanh nghiệp A" : "Company A"}</span>
            <Select disabled={!!stage} className="w-full" value={vnCompA} onChange={(e) => changeSelection({ ...selection, a: e.target.value })}>
              {vnTop50.map(({ ticker: tk }) => (
                <option key={tk} value={tk} disabled={tk === vnCompB}>{tk}</option>
              ))}
            </Select>
          </label>
          <label className="space-y-1">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">{isVi ? "Doanh nghiệp B" : "Company B"}</span>
            <Select disabled={!!stage} className="w-full" value={vnCompB} onChange={(e) => changeSelection({ ...selection, b: e.target.value })}>
              {vnTop50.map(({ ticker: tk }) => (
                <option key={tk} value={tk} disabled={tk === vnCompA}>{tk}</option>
              ))}
            </Select>
          </label>
          <label className="col-span-2 lg:col-span-1 space-y-1">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">{isVi ? "Chỉ tiêu tài chính" : "Financial Metric"}</span>
            <Select disabled={!!stage} className="w-full" value={vnMetric} onChange={(e) => changeSelection({ ...selection, metric: e.target.value })}>
              <option value="lợi nhuận trước thuế">{isVi ? "Lợi nhuận trước thuế" : "Pre-tax Income"}</option>
              <option value="doanh thu thuần" disabled={bankSelected}>{isVi ? "Doanh thu thuần" : "Net Revenue"}</option>
              <option value="lợi nhuận sau thuế">{isVi ? "Lợi nhuận sau thuế" : "Net Income"}</option>
              <option value="tổng tài sản">{isVi ? "Tổng tài sản" : "Total Assets"}</option>
              <option value="vốn chủ sở hữu">{isVi ? "Vốn chủ sở hữu" : "Shareholders' Equity"}</option>
            </Select>
          </label>
          <label className="space-y-1">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">{isVi ? "Năm" : "Year"}</span>
            <Select disabled={!!stage} className="w-full" value={vnYear} onChange={(e) => changeSelection({ ...selection, year: e.target.value })}>
              {years.map(year => <option key={year}>{year}</option>)}
            </Select>
          </label>
          <div className="col-span-2 lg:col-span-1">
            {stage ? (
              <Button className="w-full" variant="danger" onClick={(event) => { if (event.detail < 2) changeSelection(selection); }}>
                {tr(lang, "stopResearch")}
              </Button>
            ) : (
              <Button variant="primary" className="w-full" onClick={() => compare(selection)}
                disabled={!workspace?.vn_enabled || !vnTop50.length || duplicate || incompatibleMetric}>
                <Scale className="w-3.5 h-3.5" /> {isVi ? "So sánh & mở biểu đồ" : "Run Comparison"}
              </Button>
            )}
          </div>
        </div>
        {workspace && !workspace.vn_enabled && (
          <p role="status">{isVi ? "Nguồn báo cáo Việt Nam chưa được bật." : "Vietnamese reports are disabled."}</p>
        )}
        {stage && (
          <p role="status" className="text-sm flex items-center gap-2">
            <Loader2 className="animate-spin w-4 h-4" />
            {STAGE_LABELS[stage]?.[lang] || (isVi ? "Đang đối chiếu báo cáo…" : "Comparing filings…")}
          </p>
        )}
        {vnError && <p role="alert" className="text-sm">{vnError}</p>}
        {vnResult && (
          <section aria-label={comparisonQuestion(selection)} className="space-y-3">
            <DispositionBadge status={vnResult.status} lang={lang} />
            {chartReady && (
              <HorizontalComparisonChart dark={dark} items={chartItems}
                title={comparisonQuestion(selection)} unit={isVi ? "Triệu đồng" : "VND million"}
                onSelect={idx => onOpenSources(vnResult.sources, chartItems[idx].sourceIndex)} />
            )}
            <p className="whitespace-pre-wrap text-sm leading-relaxed">{vnResult.answer.replaceAll("**", "")}</p>
            <div className="flex flex-wrap gap-2">
              {vnResult.sources.map((source, i) => (
                <Button key={source.id} size="sm" variant="secondary" onClick={() => onOpenSources(vnResult.sources, i)}>
                  <FileText className="w-4 h-4" />{isVi ? "Nguồn" : "Source"} {source.citation ?? i + 1} · {source.ticker}
                  {source.page != null && (isVi ? " · Trang " : " · Page ") + source.page}
                </Button>
              ))}
            </div>
          </section>
        )}
        {(duplicate || bankSelected) && (
          <p role="status" className="text-xs text-[var(--ink-secondary)]">
            {duplicate ? (isVi ? "Hãy chọn hai doanh nghiệp khác nhau." : "Choose two different companies.")
              : (isVi ? "Khi so sánh ngân hàng, hãy chọn lợi nhuận hoặc tổng tài sản thay cho doanh thu thuần."
                      : "For banks, choose profit or total assets instead of net revenue.")}
          </p>
        )}
        <div className="flex flex-wrap gap-2 pt-2 border-t border-[var(--border-default)]">
          {vnExamples.map(example => (
            <Button key={example.a} variant="secondary" size="sm" disabled={!!stage || !workspace?.vn_enabled}
              onClick={() => compare(example)}>
              <Scale className="w-3.5 h-3.5 text-[var(--brand-accent)]" /> {comparisonQuestion(example)}
            </Button>
          ))}
        </div>
      </Panel>

      <Panel className="relative overflow-hidden p-5 space-y-4">
        {(loading || exportingXlsx) && <div className="fisco-progress-beam absolute top-0 left-0 right-0" aria-hidden="true" />}
        <div className="flex items-center justify-between flex-wrap gap-2">
          <strong className="text-sm">{isVi ? "Lưới so sánh đa quý US SEC" : "Multi-Quarter US SEC Peer Grid"}</strong>
          <Badge tone={liveSec ? "positive" : "warning"}>{liveSec ? "Live SEC Active" : "Requires -LiveSEC"}</Badge>
        </div>
        {!liveSec && (
          <div className="p-3 rounded-[8px] bg-[var(--brand-subtle)] border border-[var(--brand-subtle-border)] text-xs text-[var(--brand-subtle-ink)] flex items-center gap-2">
            <Info className="w-4 h-4 shrink-0" /> {tr(lang, "sourceUnavailableSec")}
          </div>
        )}
        <div className="flex items-end gap-3 flex-wrap">
          <label className="flex-1 min-w-[200px] space-y-1">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">Tickers / CIKs</span>
            <Input value={issuers} onChange={(e) => setIssuers(e.target.value)} placeholder="AAPL, MSFT, CSCO, PEP" />
          </label>
          <label className="flex-1 min-w-[240px] space-y-1">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">KPI Preset</span>
            <Select className="w-full" value={kpis} onChange={(e) => setKpis(e.target.value)}>
              <option value="revenue,operating_margin,gross_margin,yoy_revenue_growth">Revenue, margins & YoY growth</option>
              <option value="revenue,operating_income,operating_cash_flow,free_cash_flow">Revenue, Operating Income, OCF & FCF</option>
              <option value="gross_margin,operating_margin,quick_ratio,yoy_revenue_growth">Margins, Quick Ratio & YoY growth</option>
            </Select>
          </label>
          <Button
            variant="primary"
            disabled={!liveSec || loading}
            onClick={async () => {
              setLoading(true);
              try {
                const res = await Api.runPeerGrid({
                  issuers: issuers.split(",").map((s) => s.trim()).filter(Boolean),
                  kpis: kpis.split(","),
                  display_quarters: 8,
                  knowledge_as_of: cutoff || undefined,
                });
                setGrid(res);
                onToast(isVi ? "Đã cập nhật lưới so sánh & biểu đồ US SEC" : "Updated U.S. SEC peer grid & charts");
              } catch (err) {
                onToast(err instanceof Error ? err.message : "Peer grid failed");
              } finally {
                setLoading(false);
              }
            }}
          >
            {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Scale className="w-3.5 h-3.5" />}
            {loading ? (isVi ? "Đang tải từ EDGAR…" : "Fetching EDGAR…") : (isVi ? "So sánh & vẽ biểu đồ" : "Compare & chart")}
          </Button>
          <Button
            variant="secondary"
            disabled={!liveSec || exportingXlsx}
            onClick={async () => {
              setExportingXlsx(true);
              try {
                await Api.postBlob(
                  "/api/peer-grid.xlsx",
                  { issuers: issuers.split(",").map((s) => s.trim()).filter(Boolean), kpis: kpis.split(","), display_quarters: 8 },
                  "fisco-peer-grid.xlsx",
                );
                onToast(isVi ? "Đã tải tệp Excel fisco-peer-grid.xlsx" : "Downloaded fisco-peer-grid.xlsx");
              } catch (err) {
                onToast(err instanceof Error ? err.message : "Export failed");
              } finally {
                setExportingXlsx(false);
              }
            }}
          >
            {exportingXlsx ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
            Excel
          </Button>
        </div>
        {loading && (
          <div className="text-xs text-[var(--brand-accent)] font-medium">
            <TextShimmer active={true}>
              {isVi ? "Đang đồng bộ XBRL CompanyFacts từ SEC EDGAR và chuẩn hóa 8 quý liên tiếp…" : "Synchronizing SEC EDGAR XBRL CompanyFacts and normalizing 8 trailing quarters…"}
            </TextShimmer>
          </div>
        )}
      </Panel>

      {gridCells.length > 0 && (
        <Panel className="p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <strong className="text-sm">{isVi ? "Bảng số liệu chuẩn hóa đa quý" : "Standardized Multi-Quarter Peer Table"}</strong>
            <Badge tone="brand">{gridCells.length} {isVi ? "ô dữ liệu" : "verified cells"}</Badge>
          </div>
          <div className="overflow-x-auto rounded-[8px] border border-[var(--border-default)]">
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="bg-[var(--bg-subtle)] text-[11px] uppercase tracking-wider text-[var(--ink-muted)] border-b border-[var(--border-default)]">
                  <th className="py-2 px-3 text-left font-semibold">Ticker</th>
                  <th className="py-2 px-3 text-left font-semibold">Metric</th>
                  <th className="py-2 px-3 text-left font-semibold">Period</th>
                  <th className="py-2 px-3 text-right font-semibold">Value</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-default)]">
                {gridCells.map((c: any, idx: number) => (
                  <tr key={idx} className="hover:bg-[var(--bg-hover)]">
                    <td className="py-2 px-3 font-mono-code font-bold text-[var(--brand-accent)]">{c.ticker || c.issuer_query}</td>
                    <td className="py-2 px-3">{humanizeCode(c.metric_id)}</td>
                    <td className="py-2 px-3 font-mono-code text-[var(--ink-muted)]">{c.fiscal_period || c.period_end}</td>
                    <td className="py-2 px-3 text-right tabular-nums font-semibold">{c.display_value || c.value}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}

      {trendEntries.length > 0 && (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          {trendEntries.map(([metricId, spec]) => {
            const periods = (spec.periods || []).map((p: any) => (typeof p === "string" ? p : p.fiscal_period));
            const isPct = spec.unit === "percent" || ["yoy_revenue_growth", "operating_margin", "gross_margin"].includes(metricId);
            const scale = (v: number) => (isPct ? +(v * 100).toFixed(2) : spec.unit === "ratio" ? +v.toFixed(2) : +(v / 1e6).toFixed(1));
            return (
              <PeerTrendEChart
                key={metricId}
                title={humanizeCode(metricId)}
                periods={periods}
                unitSuffix={isPct ? "%" : spec.unit === "ratio" ? "x" : "M"}
                dark={dark}
                series={(spec.issuers || []).map((iss: any) => ({
                  name: iss.ticker,
                  values: (iss.points || []).map((pt: any) => (!pt.gap && pt.value != null ? scale(Number(pt.value)) : null)),
                }))}
                median={(spec.comparable_peer_median || []).map((m: any) => (!m.gap && !m.suppressed && m.median != null ? scale(Number(m.median)) : null))}
              />
            );
          })}
        </div>
      )}
    </div>
  );
}

export function AnalysisStudioScreen({
  lang,
  workspace,
  onToast,
}: {
  lang: Lang;
  workspace: WorkspaceInfo | null;
  onToast: (m: string) => void;
}) {
  const isVi = lang === "vi";
  const liveSec = Boolean(workspace?.live_sec_enabled);
  const challengers = (workspace?.available_policies || []).filter((p) => p.policy !== "statement");
  const [tab, setTab] = useState<"margin" | "scenarios" | "forecast" | "diff" | "diagnostics">("margin");
  const [busyTab, setBusyTab] = useState<string | null>(null);
  const [marginMarket, setMarginMarket] = useState<"VN_HOSE" | "US_SEC">(liveSec ? "US_SEC" : "VN_HOSE");
  const [vnVarTicker, setVnVarTicker] = useState("FPT");
  const [vnVarMetric, setVnVarMetric] = useState("revenue");
  const [vnVarPrior, setVnVarPrior] = useState("FY2023");
  const [vnVarCurr, setVnVarCurr] = useState("FY2024");
  const [vnVarRes, setVnVarRes] = useState<any>(null);
  const [marginQ, setMarginQ] = useState("Why did Cisco product gross margin change in Q1 FY2027?");
  const [marginRes, setMarginRes] = useState<any>(null);
  const [scenIssuer, setScenIssuer] = useState("CSCO");
  const [revG, setRevG] = useState("8");
  const [costG, setCostG] = useState("5");
  const [scenRes, setScenRes] = useState<any>(null);
  const [fcIssuer, setFcIssuer] = useState("CSCO");
  const [fcRes, setFcRes] = useState<any>(null);
  const [diffIssuer, setDiffIssuer] = useState("CSCO");
  const [diffRes, setDiffRes] = useState<any>(null);
  const [labQ, setLabQ] = useState(workspace?.comparison_examples?.[0]?.question || "What geographic segments does Cisco Systems, Inc. disclose in its FY2026 10-K?");
  const [labPolicy, setLabPolicy] = useState(challengers[0]?.policy || "");
  const [labRes, setLabRes] = useState<any>(null);

  useEffect(() => {
    if (!labPolicy && challengers[0]?.policy) {
      setLabPolicy(challengers[0].policy);
    }
  }, [challengers, labPolicy]);

  const runWithBusy = async (key: string, fn: () => Promise<void>) => {
    setBusyTab(key);
    try {
      await fn();
    } catch (e) {
      onToast(e instanceof Error ? e.message : "Operation failed");
    } finally {
      setBusyTab(null);
    }
  };

  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div>
        <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsAnalysis")}</h1>
        <p className="text-sm text-[var(--ink-muted)] mt-1">
          {isVi ? "Phân rã biên lợi nhuận & biến động Việt Nam/Mỹ, kịch bản giả định 5×5, dự báo 80%, so sánh hồ sơ và chẩn đoán truy xuất." : "Vietnam & U.S. variance attribution, hypothetical 5×5 scenarios, 80% revenue forecasts, filing redlines, and retrieval diagnostics."}
        </p>
      </div>

      <GlidingTabBar
        ariaLabel={isVi ? "Công cụ phân tích chuyên sâu" : "Analysis studio tools"}
        activeId={tab}
        onChange={setTab}
        tabs={[
          { id: "margin", label: isVi ? "Phân rã biến động" : "Margin & Variance" },
          { id: "scenarios", label: isVi ? "Kịch bản & 5×5" : "Scenarios & Heatmap" },
          { id: "forecast", label: isVi ? "Dự báo 80%" : "80% Forecast" },
          { id: "diff", label: isVi ? "So sánh hồ sơ" : "Filing Redline Diff" },
          { id: "diagnostics", label: isVi ? "Chẩn đoán truy xuất" : "Retrieval Lab" },
        ]}
      />

      <Panel className="relative overflow-hidden p-5 space-y-4">
        {busyTab && <div className="fisco-progress-beam absolute top-0 left-0 right-0" aria-hidden="true" />}

        {tab !== "diagnostics" && !(tab === "margin" && marginMarket === "VN_HOSE") && !liveSec && (
          <div className="p-3 rounded-[8px] bg-[var(--brand-subtle)] border border-[var(--brand-subtle-border)] text-xs text-[var(--brand-subtle-ink)] flex items-center gap-2">
            <Info className="w-4 h-4 shrink-0" /> {tr(lang, "sourceUnavailableSec")}
          </div>
        )}

        {tab === "margin" && (
          <div className="space-y-4">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <SegmentedPill
                ariaLabel={isVi ? "Chọn thị trường phân tích" : "Select variance market"}
                size="xs"
                value={marginMarket}
                onChange={setMarginMarket}
                options={[
                  { value: "VN_HOSE", label: isVi ? "Việt Nam HOSE (Cục bộ · $0)" : "Vietnam HOSE (Local · $0)" },
                  { value: "US_SEC", label: isVi ? "US SEC EDGAR (Trực tiếp)" : "U.S. SEC EDGAR (Live)" },
                ]}
              />
              <Badge tone={marginMarket === "VN_HOSE" ? "positive" : liveSec ? "brand" : "warning"}>
                {marginMarket === "VN_HOSE" ? (isVi ? "Chạy ngay ngoại tuyến" : "Instant Local VAS") : liveSec ? "Live SEC Active" : "Requires -LiveSEC"}
              </Badge>
            </div>

            {marginMarket === "VN_HOSE" ? (
              <div className="space-y-4">
                <div className="grid grid-cols-1 md:grid-cols-12 gap-3 items-end">
                  <label className="md:col-span-2 space-y-1">
                    <span className="text-xs font-semibold">{isVi ? "Mã CK VN" : "VN Ticker"}</span>
                    <Select className="w-full" value={vnVarTicker} onChange={(e) => setVnVarTicker(e.target.value)}>
                      {["FPT", "VCB", "TCB", "HPG", "VNM", "SSI", "MWG", "MBB", "BID", "ACB", "MSN", "PNJ", "GAS", "DGC"].map((tk) => (
                        <option key={tk} value={tk}>{tk}</option>
                      ))}
                    </Select>
                  </label>
                  <label className="md:col-span-3 space-y-1">
                    <span className="text-xs font-semibold">{isVi ? "Chỉ tiêu" : "Metric"}</span>
                    <Select className="w-full" value={vnVarMetric} onChange={(e) => setVnVarMetric(e.target.value)}>
                      <option value="revenue">{isVi ? "Doanh thu thuần" : "Net Revenue"}</option>
                      <option value="gross_margin">{isVi ? "Biên lợi nhuận gộp" : "Gross Margin"}</option>
                      <option value="operating_margin">{isVi ? "Biên lợi nhuận HĐ" : "Operating Margin"}</option>
                      <option value="pretax_income">{isVi ? "Lợi nhuận trước thuế" : "Pre-tax Income"}</option>
                      <option value="net_income">{isVi ? "Lợi nhuận sau thuế" : "Net Income"}</option>
                      <option value="nii">{isVi ? "Thu nhập lãi thuần (NH)" : "Net Interest Income (Bank)"}</option>
                      <option value="cir">CIR (Bank)</option>
                    </Select>
                  </label>
                  <label className="md:col-span-2 space-y-1">
                    <span className="text-xs font-semibold">{isVi ? "Kỳ trước" : "Prior"}</span>
                    <Select className="w-full" value={vnVarPrior} onChange={(e) => setVnVarPrior(e.target.value)}>
                      <option value="FY2023">FY2023</option>
                      <option value="FY2022">FY2022</option>
                    </Select>
                  </label>
                  <label className="md:col-span-2 space-y-1">
                    <span className="text-xs font-semibold">{isVi ? "Kỳ hiện tại" : "Current"}</span>
                    <Select className="w-full" value={vnVarCurr} onChange={(e) => setVnVarCurr(e.target.value)}>
                      <option value="FY2024">FY2024</option>
                      <option value="FY2023">FY2023</option>
                    </Select>
                  </label>
                  <div className="md:col-span-3">
                    <Button
                      variant="primary"
                      className="w-full"
                      disabled={busyTab === "vn_var"}
                      onClick={() =>
                        void runWithBusy("vn_var", async () => {
                          const r = await Api.explainVariance({
                            ticker: vnVarTicker,
                            metric_id: vnVarMetric,
                            prior_period: vnVarPrior,
                            current_period: vnVarCurr,
                            market: "VN_HOSE",
                            language: lang,
                          });
                          setVnVarRes(r);
                        })
                      }
                    >
                      {busyTab === "vn_var" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <BarChart3 className="w-3.5 h-3.5" />}
                      {busyTab === "vn_var" ? (isVi ? "Đang phân tích…" : "Analyzing…") : (isVi ? "Phân tích biến động" : "Explain variance")}
                    </Button>
                  </div>
                </div>
                {vnVarRes && (() => {
                  const rawAnswer = String(vnVarRes.answer || vnVarRes.summary || "");
                  const lines = rawAnswer.split(/\r?\n/);
                  const tableLines = lines.filter((l) => l.trim().startsWith("|") && l.trim().endsWith("|"));
                  const proseLines = lines.filter((l) => !(l.trim().startsWith("|") && l.trim().endsWith("|"))).filter((l) => l.trim().length > 0);
                  const parseRow = (line: string) =>
                    line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.replaceAll("**", "").trim());
                  const headers = tableLines.length >= 2 ? parseRow(tableLines[0]) : [];
                  const bodyRows = tableLines
                    .slice(1)
                    .filter((l) => !/^\|[\s:|-]+\|$/.test(l.trim()))
                    .map(parseRow);
                  const firstRow = bodyRows[0] || [];
                  const priorVal = vnVarRes.prior_display || firstRow[2] || null;
                  const currVal = vnVarRes.current_display || firstRow[3] || null;
                  const deltaVal = vnVarRes.delta_display || firstRow[4] || null;

                  return (
                    <div className="space-y-3.5 pt-3 border-t border-[var(--border-default)]">
                      <div className="flex items-center gap-2 flex-wrap">
                        <DispositionBadge status={vnVarRes.status || "VERIFIED"} lang={lang} />
                        <span className="text-xs font-mono-code text-[var(--ink-muted)]">
                          {vnVarRes.ticker || vnVarTicker} · {humanizeCode(vnVarRes.metric_id || vnVarMetric)} · {vnVarPrior} → {vnVarCurr}
                        </span>
                      </div>
                      {(priorVal || currVal || deltaVal) && (
                        <div className="grid grid-cols-[repeat(auto-fit,minmax(190px,1fr))] gap-3">
                          {priorVal && (
                            <div className="p-3.5 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)]">
                              <div className="text-xs text-[var(--ink-muted)]">{vnVarPrior}</div>
                              <div className="text-sm font-bold tabular-nums mt-1 text-[var(--ink-primary)]">{priorVal.replace(/\[Source \d+\]/g, "").trim()}</div>
                            </div>
                          )}
                          {currVal && (
                            <div className="p-3.5 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)]">
                              <div className="text-xs text-[var(--ink-muted)]">{vnVarCurr}</div>
                              <div className="text-sm font-bold tabular-nums mt-1 text-[var(--ink-primary)]">{currVal.replace(/\[Source \d+\]/g, "").trim()}</div>
                            </div>
                          )}
                          {deltaVal && (
                            <div className="p-3.5 rounded-[8px] bg-[var(--brand-subtle)] border border-[var(--brand-subtle-border)]">
                              <div className="text-xs text-[var(--brand-subtle-ink)]">{isVi ? "Biến động (Variance)" : "Variance"}</div>
                              <div className="text-sm font-bold tabular-nums mt-1 text-[var(--brand-subtle-ink)]">{deltaVal.replace(/\[Source \d+\]/g, "").trim()}</div>
                            </div>
                          )}
                        </div>
                      )}
                      {headers.length > 0 && bodyRows.length > 0 && (
                        <div className="overflow-x-auto rounded-[8px] border border-[var(--border-default)]">
                          <table className="w-full text-xs border-collapse">
                            <thead>
                              <tr className="bg-[var(--bg-subtle)] text-[11px] uppercase tracking-wider text-[var(--ink-muted)] border-b border-[var(--border-default)]">
                                {headers.map((h, i) => (
                                  <th key={i} className="py-2 px-3 text-left font-semibold whitespace-nowrap">{h}</th>
                                ))}
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-[var(--border-default)]">
                              {bodyRows.map((row, ri) => (
                                <tr key={ri} className="hover:bg-[var(--bg-hover)]">
                                  {row.map((cell, ci) => (
                                    <td key={ci} className={`py-2.5 px-3 ${ci >= 2 && ci <= 4 ? "tabular-nums font-medium" : ""}`}>
                                      {cell}
                                    </td>
                                  ))}
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                      {proseLines.length > 0 && (
                        <div className="p-3.5 rounded-[8px] bg-[var(--bg-subtle)]/55 border border-[var(--border-default)] text-xs text-[var(--ink-secondary)] leading-relaxed space-y-1.5">
                          {proseLines.map((ln, idx) => (
                            <p key={idx} className="m-0">{ln.replaceAll("**", "")}</p>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })()}
              </div>
            ) : (
              <div className="space-y-4">
                <div className="flex items-end gap-3 flex-wrap">
                  <label className="flex-1 min-w-[260px] space-y-1">
                    <span className="text-xs font-semibold text-[var(--ink-secondary)]">{isVi ? "Câu hỏi giải trình biên lợi nhuận (US SEC)" : "Margin-change question (U.S. SEC)"}</span>
                    <Input value={marginQ} onChange={(e) => setMarginQ(e.target.value)} />
                  </label>
                  <Button
                    variant="primary"
                    disabled={!liveSec || busyTab === "margin"}
                    onClick={() =>
                      void runWithBusy("margin", async () => {
                        const r = await Api.explainMarginChange({ question: marginQ, language: lang });
                        setMarginRes(r);
                      })
                    }
                  >
                    {busyTab === "margin" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <BarChart3 className="w-3.5 h-3.5" />}
                    {busyTab === "margin" ? (isVi ? "Đang trích xuất EDGAR…" : "Analyzing EDGAR…") : (isVi ? "Phân tích biến động" : "Explain change")}
                  </Button>
                </div>
                {marginRes && (
                  <div className="space-y-2.5 pt-2 border-t border-[var(--border-default)]">
                    <DispositionBadge status={marginRes.status || "VERIFIED"} lang={lang} />
                    <p className="text-sm text-[var(--ink-primary)] leading-relaxed whitespace-pre-line">
                      {marginRes.summary || marginRes.answer}
                    </p>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {tab === "scenarios" && (
          <div className="space-y-4">
            <div className="p-3 rounded-[8px] bg-[var(--warning-bg)] border border-[var(--warning-border)] text-xs text-[var(--warning)] flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              {isVi ? "Kết quả kịch bản là tính toán giả định từ giả thiết người dùng, KHÔNG phải số liệu công bố của doanh nghiệp." : "Scenario results are hypothetical user-driven calculations and never represent reported company results."}
            </div>
            <div className="flex items-end gap-3 flex-wrap">
              <label className="w-36 space-y-1"><span className="text-xs font-semibold">Ticker</span><Input value={scenIssuer} onChange={(e) => setScenIssuer(e.target.value.toUpperCase())} /></label>
              <label className="w-40 space-y-1"><span className="text-xs font-semibold">Rev growth (%)</span><Input type="number" step="0.5" value={revG} onChange={(e) => setRevG(e.target.value)} /></label>
              <label className="w-40 space-y-1"><span className="text-xs font-semibold">Cost growth (%)</span><Input type="number" step="0.5" value={costG} onChange={(e) => setCostG(e.target.value)} /></label>
              <Button
                variant="primary"
                disabled={!liveSec || busyTab === "scenarios"}
                onClick={() =>
                  void runWithBusy("scenarios", async () => {
                    const r = await Api.runScenario({
                      issuer: scenIssuer,
                      revenue_growth_assumption: (+revG / 100).toFixed(4),
                      operating_cost_growth_assumption: (+costG / 100).toFixed(4),
                    });
                    setScenRes(r);
                  })
                }
              >
                {busyTab === "scenarios" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                {busyTab === "scenarios" ? (isVi ? "Đang tính kịch bản…" : "Calculating…") : (isVi ? "Chạy kịch bản" : "Run scenario")}
              </Button>
              <Button
                variant="secondary"
                disabled={!liveSec || busyTab === "scenarios_xlsx"}
                onClick={() =>
                  void runWithBusy("scenarios_xlsx", async () => {
                    await Api.postBlob(
                      "/api/scenarios.xlsx",
                      {
                        issuer: scenIssuer,
                        revenue_growth_assumption: (+revG / 100).toFixed(4),
                        operating_cost_growth_assumption: (+costG / 100).toFixed(4),
                      },
                      `fisco-scenario-${scenIssuer}.xlsx`,
                    );
                    onToast(isVi ? `Đã xuất fisco-scenario-${scenIssuer}.xlsx` : `Downloaded fisco-scenario-${scenIssuer}.xlsx`);
                  })
                }
              >
                {busyTab === "scenarios_xlsx" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
                Excel
              </Button>
            </div>
            {scenRes?.scenario && (
              <div className="grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-3">
                {[
                  ["Base revenue", scenRes.scenario.base_revenue_display],
                  ["Base margin", scenRes.scenario.base_operating_margin_display],
                  ["Projected revenue", scenRes.scenario.projected_revenue_display],
                  ["Projected margin", `${scenRes.scenario.projected_operating_margin_display} (${scenRes.scenario.margin_delta_bp >= 0 ? "+" : ""}${scenRes.scenario.margin_delta_bp} bp)`],
                ].map(([k, v]) => (
                  <div key={k} className="p-3.5 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)]">
                    <div className="text-xs text-[var(--ink-muted)]">{k}</div>
                    <div className="text-lg font-bold tabular-nums mt-1">{v}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {tab === "forecast" && (
          <div className="space-y-4">
            <div className="flex items-end gap-3 flex-wrap">
              <label className="w-48 space-y-1"><span className="text-xs font-semibold">Ticker / CIK</span><Input value={fcIssuer} onChange={(e) => setFcIssuer(e.target.value.toUpperCase())} /></label>
              <Button
                variant="primary"
                disabled={!liveSec || busyTab === "forecast"}
                onClick={() =>
                  void runWithBusy("forecast", async () => {
                    const r = await Api.runForecast({ issuer: fcIssuer });
                    setFcRes(r);
                  })
                }
              >
                {busyTab === "forecast" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                {busyTab === "forecast" ? (isVi ? "Đang tính dự báo…" : "Forecasting…") : (isVi ? "Chạy dự báo 80%" : "Run 80% forecast")}
              </Button>
            </div>
            {fcRes && (
              <div className="grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-3">
                {[
                  [isVi ? "Trạng thái" : "Status", String(fcRes.status || "OK")],
                  [isVi ? "Quý mục tiêu" : "Target Quarter", String(fcRes.target_quarter || "—")],
                  [isVi ? "Ước tính tăng trưởng YoY" : "Point Estimate YoY", fcRes.point_estimate_yoy != null ? `${(Number(fcRes.point_estimate_yoy) * 100).toFixed(2)}%` : "—"],
                  [isVi ? "Khoảng tin cậy 80%" : "80% Prediction Band", Array.isArray(fcRes.interval_80) ? `${(Number(fcRes.interval_80[0]) * 100).toFixed(1)}% .. ${(Number(fcRes.interval_80[1]) * 100).toFixed(1)}%` : "—"],
                ].map(([k, v]) => (
                  <div key={k} className="p-3.5 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)]">
                    <div className="text-xs text-[var(--ink-muted)]">{k}</div>
                    <div className="text-base font-bold font-mono-code tabular-nums mt-1">{v}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {tab === "diff" && (
          <div className="space-y-4">
            <div className="flex items-end gap-3 flex-wrap">
              <label className="w-48 space-y-1"><span className="text-xs font-semibold">Ticker / CIK</span><Input value={diffIssuer} onChange={(e) => setDiffIssuer(e.target.value.toUpperCase())} /></label>
              <Button
                variant="primary"
                disabled={!liveSec || busyTab === "diff"}
                onClick={() =>
                  void runWithBusy("diff", async () => {
                    const r = await Api.runFilingDiff({ issuer: diffIssuer });
                    setDiffRes(r);
                  })
                }
              >
                {busyTab === "diff" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                {busyTab === "diff" ? (isVi ? "Đang đối chiếu 2 kỳ…" : "Comparing filings…") : (isVi ? "So sánh hai kỳ báo cáo" : "Compare periodic filings")}
              </Button>
            </div>
            {diffRes && (
              <div className="space-y-3">
                <div className="flex flex-wrap gap-2">
                  <Badge tone="positive">+{diffRes.narrative_diff?.added_count || 0} added</Badge>
                  <Badge tone="negative">-{diffRes.narrative_diff?.removed_count || 0} removed</Badge>
                  <Badge tone="brand">~{diffRes.narrative_diff?.modified_count || 0} modified</Badge>
                </div>
                {Array.isArray(diffRes.narrative_diff?.changes) && diffRes.narrative_diff.changes.length > 0 && (
                  <div className="space-y-2 max-h-[320px] overflow-y-auto">
                    {diffRes.narrative_diff.changes.slice(0, 6).map((ch: any, idx: number) => (
                      <div key={idx} className="p-3 rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-subtle)]/55 text-xs space-y-1">
                        <div className="font-semibold text-[var(--ink-primary)]">{ch.section || ch.kind || `Change #${idx + 1}`}</div>
                        <div className="text-[var(--ink-secondary)] line-clamp-3">{ch.after || ch.before || ch.summary}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {tab === "diagnostics" && (
          <div className="space-y-4">
            <p className="text-sm text-[var(--ink-secondary)]">
              {isVi
                ? "Chẩn đoán kỹ thuật tách biệt khỏi luồng phân tích thường ngày: so sánh tuần tự chính sách truy xuất mặc định với chính sách đối chứng trên cùng bộ hồ sơ."
                : "Engineering diagnostics kept separate from the default research composer: compare baseline statement retrieval against an allowlisted challenger policy."}
            </p>
            {!challengers.length && (
              <div className="p-3 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] text-xs text-[var(--ink-secondary)] flex items-center gap-2">
                <Info className="w-4 h-4 shrink-0 text-[var(--brand-accent)]" />
                {isVi
                  ? "Chế độ so sánh 2 chính sách (Research Lab) chưa được nạp trên máy chủ hiện tại. Khởi chạy máy chủ kèm cờ --research-lab để bật FTS5 Hybrid & Cross-Encoder."
                  : "Two-policy Research Lab is not loaded in this server session. Pass --research-lab at startup to compare FTS5 Hybrid and Cross-Encoder policies."}
              </div>
            )}
            <div className="flex items-end gap-3 flex-wrap">
              <label className="flex-1 min-w-[260px] space-y-1"><span className="text-xs font-semibold">{isVi ? "Câu hỏi thử nghiệm" : "Test question"}</span><Input value={labQ} onChange={(e) => setLabQ(e.target.value)} /></label>
              <label className="w-64 space-y-1">
                <span className="text-xs font-semibold">Challenger policy</span>
                <Select className="w-full" value={labPolicy} onChange={(e) => setLabPolicy(e.target.value)}>
                  {challengers.length ? challengers.map((p) => <option key={p.policy} value={p.policy}>{p.label}</option>) : <option value="">None loaded (--research-lab)</option>}
                </Select>
              </label>
              <Button
                variant="primary"
                disabled={!challengers.length || busyTab === "lab"}
                onClick={() =>
                  void runWithBusy("lab", async () => {
                    const r = await Api.comparePolicies({
                      question: labQ,
                      mode: "research",
                      language: lang,
                      challenger: labPolicy || challengers[0]?.policy,
                    });
                    setLabRes(r);
                  })
                }
              >
                {busyTab === "lab" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                {isVi ? "So sánh chính sách" : "Run comparison"}
              </Button>
            </div>
            {labRes && (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                {[labRes.baseline, labRes.challenger].map((arm: any, i: number) => (
                  <div key={i} className="p-4 rounded-[8px] border border-[var(--border-default)] space-y-2">
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <strong className="text-sm">{i === 0 ? "Baseline" : "Challenger"}: {arm.label}</strong>
                      <DispositionBadge status={arm.result?.status} lang={lang} />
                    </div>
                    <div className="text-xs font-mono-code text-[var(--ink-muted)]">{arm.route} · {arm.request_wall_ms?.toFixed(1)} ms</div>
                    <p className="text-sm text-[var(--ink-primary)]">{arm.result?.answer || "No answer released."}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </Panel>
    </div>
  );
}

export function WatchlistsScreen({
  workspace,
  vnTop50,
  lang,
  watchlist,
  onAdd,
  onRemove,
  onAsk,
}: {
  lang: Lang;
  workspace: WorkspaceInfo | null;
  vnTop50: VnTop50Company[];
  watchlist: WatchlistEntry[];
  onAdd: (e: WatchlistEntry) => void;
  onRemove: (idx: number) => void;
  onAsk: (q: string, sourceMode: string) => void;
}) {
  const isVi = lang === "vi";
  const [ticker, setTicker] = useState("");
  const [name, setName] = useState("");
  const [market, setMarket] = useState<"US" | "VN">("US");

  const columns: ColumnDef<WatchlistEntry>[] = [
    { accessorKey: "ticker", header: isVi ? "Mã" : "Ticker", meta: { mono: true } },
    { accessorKey: "name", header: isVi ? "Doanh nghiệp" : "Company" },
    { accessorKey: "market", header: isVi ? "Thị trường" : "Market", cell: ({ row }) => <Badge tone={row.original.market === "VN" ? "positive" : "brand"}>{row.original.market === "VN" ? "Vietnam" : "US SEC"}</Badge> },
    {
      id: "actions",
      header: isVi ? "Thao tác" : "Actions",
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              const tk = row.original.ticker.toUpperCase();
              const local = latestFiling(workspace, tk);
              if (row.original.market === "VN") {
                const co = vnTop50.find(c => c.ticker === tk);
                const year = annualYears(co)[0];
                const period = year ? "FY" + year : isVi ? "mới nhất" : "the latest fiscal year";
                onAsk(vnReportQuestion(tk, period, co?.sector === "banking", isVi), "vn_filings");
              } else if (local) {
                onAsk(`What were ${local.company}'s total assets in ${local.period}?`, "frozen");
              } else {
                onAsk(`What were ${tk}'s revenue and operating margin in the latest fiscal year?`, "live_sec");
              }
            }}
          >
            <Search className="w-3.5 h-3.5" /> {isVi ? "Nghiên cứu" : "Research"}
          </Button>
          <Button variant="ghost" size="icon" aria-label={`Remove ${row.original.ticker}`} onClick={() => onRemove(row.index)}>
            <Trash2 className="w-4 h-4" />
          </Button>
        </div>
      ),
    },
  ];

  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div>
        <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsWatchlists")}</h1>
        <p className="text-sm text-[var(--ink-muted)] mt-1">{isVi ? "Theo dõi các doanh nghiệp bạn thường nghiên cứu." : "Track companies for fast filing research and comparisons."}</p>
      </div>
      <Panel className="p-4 flex items-end gap-3 flex-wrap">
        <label className="w-36 space-y-1"><span className="text-xs font-semibold">{isVi ? "Mã" : "Ticker"}</span><Input value={ticker} onChange={(e) => setTicker(e.target.value)} placeholder="FPT, CSCO" /></label>
        <label className="flex-1 min-w-[200px] space-y-1"><span className="text-xs font-semibold">{isVi ? "Tên công ty" : "Company"}</span><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Company name" /></label>
        <label className="w-44 space-y-1">
          <span className="text-xs font-semibold">{isVi ? "Thị trường" : "Market"}</span>
          <Select className="w-full" value={market} onChange={(e) => setMarket(e.target.value as "US" | "VN")}>
            <option value="US">US SEC</option>
            <option value="VN">Vietnam VAS</option>
          </Select>
        </label>
        <Button
          variant="primary"
          onClick={() => {
            if (!ticker.trim()) return;
            onAdd({ ticker: ticker.trim().toUpperCase(), name: name.trim() || ticker.trim().toUpperCase(), market });
            setTicker("");
            setName("");
          }}
        >
          <Plus className="w-4 h-4" /> {isVi ? "Thêm" : "Add company"}
        </Button>
      </Panel>
      <FinancialTable data={watchlist} columns={columns} />
    </div>
  );
}

export function LibraryScreen({
  lang,
  history,
  onReopen,
  onRerun,
  liveSec,
  onTogglePin,
  onDelete,
  onToast,
}: {
  lang: Lang;
  history: HistoryEntry[];
  onReopen: (e: HistoryEntry) => void;
  onRerun: (entry: HistoryEntry) => void;
  liveSec: boolean;
  onTogglePin: (id: string) => void;
  onDelete: (id: string) => void;
  onToast: (m: string) => void;
}) {
  const isVi = lang === "vi";
  const [filter, setFilter] = useState("");
  const [tab, setTab] = useState<"all" | "pinned" | "verified">("all");
  const items = history
    .filter((it) => {
      if (tab === "pinned" && !it.pinned) return false;
      if (tab === "verified" && it.status !== "VERIFIED") return false;
      const q = filter.trim().toLowerCase();
      return !q || `${it.title} ${it.question} ${it.company} ${it.answer}`.toLowerCase().includes(q);
    })
    .sort((a, b) => Number(b.pinned) - Number(a.pinned));

  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsLibrary")}</h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">
            {isVi ? "Mở lại kết quả đã lưu tức thì mà không cần gọi lại API hay tái tạo câu trả lời." : "Reopen saved research with original answers, formulas, and citations preserved—zero regeneration."}
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          disabled={!items.length}
          onClick={() => {
            const picked = items.filter((x) => x.pinned).length ? items.filter((x) => x.pinned) : items.slice(0, 3);
            Api.exportOnePager({
              title: "FiSco Research Library Brief",
              language: lang,
              summary_items: picked.map((h) => ({ question: h.question, answer: h.answer, status: h.status })),
              sources: picked[0]?.result?.sources || [],
            }).catch((e) => onToast(e.message));
          }}
        >
          <ExternalLink className="w-3.5 h-3.5" /> {tr(lang, "exportOnePager")}
        </Button>
      </div>

      <div className="flex items-center gap-3 flex-wrap">
        <div className="max-w-sm flex-1">
          <Input type="search" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={isVi ? "Tìm trong thư viện…" : "Search saved research…"} />
        </div>
        <SegmentedPill
          ariaLabel={isVi ? "Lọc thư viện" : "Filter library"}
          size="xs"
          value={tab}
          onChange={setTab}
          options={[
            { value: "all", label: isVi ? "Tất cả" : "All" },
            { value: "pinned", label: isVi ? "Đã ghim" : "Pinned" },
            { value: "verified", label: isVi ? "Đã kiểm tra" : "Evidence checked" },
          ]}
        />
      </div>

      {items.length === 0 ? (
        <Panel className="p-12 text-center space-y-2">
          <div className="text-base font-semibold">{isVi ? "Chưa có nghiên cứu nào được lưu" : "No saved research yet"}</div>
          <p className="text-sm text-[var(--ink-muted)]">{isVi ? "Các phiên phân tích hoàn tất sẽ xuất hiện tại đây." : "Completed research sessions are automatically saved locally."}</p>
        </Panel>
      ) : (
        <div className="space-y-3">
          {items.map((item) => (
            <Panel key={item.id} className="p-4 space-y-2">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div className="flex items-center gap-2 text-xs text-[var(--ink-muted)]">
                  <DispositionBadge status={item.status} lang={lang} />
                  <time dateTime={item.savedAt}>{new Date(item.savedAt).toLocaleString(isVi ? "vi-VN" : "en-US")}</time>
                  <span>{[item.company, item.period].filter(Boolean).join(" · ")}</span>
                </div>
                <div className="flex items-center gap-2 flex-wrap">
                  <Button variant={item.pinned ? "accent" : "secondary"} size="sm" onClick={() => onTogglePin(item.id)}>
                    <Star className="w-3.5 h-3.5" /> {item.pinned ? (isVi ? "Đã ghim" : "Pinned") : (isVi ? "Ghim" : "Pin")}
                  </Button>
                  {["ABSTAIN", "UNSUPPORTED", "REJECTED", "PARTIAL"].includes(item.status) && (
                    <Button variant="secondary" size="sm" onClick={() => onRerun(item)}>
                      {item.sourceMode === "vn_filings" && item.selectedVnSourceId ? (isVi ? "Tìm báo cáo cùng kỳ" : "Find another filing")
                        : item.sourceMode === "frozen" && liveSec ? (isVi ? "Tra cứu SEC trực tiếp" : "Try live SEC")
                          : (isVi ? "Chạy lại" : "Run again")}
                    </Button>
                  )}
                  <Button variant="primary" size="sm" onClick={() => onReopen(item)}>{isVi ? "Mở lại" : "Reopen"}</Button>
                  <Button variant="ghost" size="icon" aria-label="Delete" onClick={() => onDelete(item.id)}><Trash2 className="w-4 h-4" /></Button>
                </div>
              </div>
              <div className="text-sm font-semibold text-[var(--ink-primary)]">{item.title || item.question}</div>
              <p className="text-xs text-[var(--ink-secondary)] line-clamp-2">{item.answer.replaceAll("**", "")}</p>
            </Panel>
          ))}
        </div>
      )}
    </div>
  );
}

export function AlertsScreen({ lang, workspace, onToast }: { lang: Lang; workspace: WorkspaceInfo | null; onToast: (m: string) => void }) {
  const isVi = lang === "vi";
  const liveSec = Boolean(workspace?.live_sec_enabled);
  const [issuers, setIssuers] = useState("CSCO, PEP");
  const [metric, setMetric] = useState("operating_margin");
  const [op, setOp] = useState("<");
  const [thr, setThr] = useState("20");
  const [rules, setRules] = useState([
    { ticker: "*", metric_id: "operating_margin", operator: "<", threshold: 20, threshold_unit: "percent" },
    { ticker: "*", metric_id: "yoy_revenue_growth", operator: "<", threshold: 5, threshold_unit: "percent" },
  ]);
  const [res, setRes] = useState<any>(null);
  const [evaluating, setEvaluating] = useState(false);

  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsAlerts")}</h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">{isVi ? "Đánh giá quy tắc ngưỡng chỉ tiêu theo yêu cầu (thủ công, không chạy nền tự động)." : "On-demand manual KPI threshold rule evaluation (no continuous background monitor in local mode)."}</p>
        </div>
        <Badge tone="neutral">{isVi ? "Đánh giá thủ công" : "Manual evaluation"}</Badge>
      </div>
      <Panel className="relative overflow-hidden p-5 space-y-4">
        {evaluating && <div className="fisco-progress-beam absolute top-0 left-0 right-0" aria-hidden="true" />}
        <div className="flex items-end gap-3 flex-wrap">
          <label className="flex-1 min-w-[180px] space-y-1"><span className="text-xs font-semibold">Tickers</span><Input value={issuers} onChange={(e) => setIssuers(e.target.value)} /></label>
          <label className="w-44 space-y-1">
            <span className="text-xs font-semibold">Metric</span>
            <Select className="w-full" value={metric} onChange={(e) => setMetric(e.target.value)}>
              {["operating_margin", "gross_margin", "yoy_revenue_growth", "quick_ratio", "free_cash_flow", "revenue"].map((m) => <option key={m} value={m}>{humanizeCode(m)}</option>)}
            </Select>
          </label>
          <label className="w-24 space-y-1"><span className="text-xs font-semibold">Op</span><Select className="w-full" value={op} onChange={(e) => setOp(e.target.value)}>{["<", "<=", ">", ">="].map((o) => <option key={o} value={o}>{o}</option>)}</Select></label>
          <label className="w-28 space-y-1"><span className="text-xs font-semibold">Threshold %</span><Input type="number" value={thr} onChange={(e) => setThr(e.target.value)} /></label>
          <Button variant="secondary" onClick={() => setRules((r) => [...r, { ticker: "*", metric_id: metric, operator: op, threshold: Number(thr), threshold_unit: "percent" }])}><Plus className="w-4 h-4" /> Add</Button>
          <Button
            variant="primary"
            disabled={!liveSec || evaluating}
            onClick={async () => {
              setEvaluating(true);
              try {
                const out = await Api.evaluateAlertRules({
                  issuers: issuers.split(",").map((s) => s.trim()).filter(Boolean),
                  rules,
                });
                setRes(out);
              } catch (e) {
                onToast(e instanceof Error ? e.message : "Alert evaluation failed");
              } finally {
                setEvaluating(false);
              }
            }}
          >
            {evaluating && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            {evaluating ? (isVi ? "Đang quét…" : "Evaluating…") : (isVi ? "Đánh giá ngay" : "Evaluate alerts")}
          </Button>
        </div>
        <div className="flex flex-wrap gap-2">
          {rules.map((r, i) => (
            <button key={i} type="button" onClick={() => setRules((prev) => prev.filter((_, idx) => idx !== i))} className="px-3 py-1 rounded-full border border-[var(--border-default)] bg-[var(--bg-subtle)] text-xs cursor-pointer">
              {r.ticker} · {humanizeCode(r.metric_id)} {r.operator} {r.threshold}% ×
            </button>
          ))}
        </div>
      </Panel>
      {res && (
        <Panel className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <strong className="text-sm">
              {(res.alerts || []).length} {isVi ? `cảnh báo kích hoạt trên ${res.evaluated_rules} quy tắc` : `alerts triggered across ${res.evaluated_rules} rules`}
            </strong>
            <Badge tone={(res.alerts || []).length > 0 ? "warning" : "positive"}>
              {(res.alerts || []).length > 0 ? (isVi ? "Cần chú ý" : "Triggered") : (isVi ? "Trong ngưỡng an toàn" : "All clear")}
            </Badge>
          </div>
          {Array.isArray(res.alerts) && res.alerts.length > 0 && (
            <div className="space-y-2">
              {res.alerts.map((al: any, i: number) => (
                <div key={i} className="p-3 rounded-[8px] border border-[var(--warning-border)] bg-[var(--warning-bg)] text-xs text-[var(--warning)] flex items-center justify-between gap-3 flex-wrap">
                  <span className="font-semibold">{al.ticker} · {humanizeCode(al.metric_id)} ({al.fiscal_period || "Latest"})</span>
                  <span className="font-mono-code">{al.actual_display || al.actual_value} {al.operator} {al.threshold}%</span>
                </div>
              ))}
            </div>
          )}
        </Panel>
      )}
    </div>
  );
}

export function GuidesScreen({
  lang,
  onOpenTutorial,
  onOpenOnboarding,
  onNavigate,
  onTryExample,
}: {
  lang: Lang;
  onOpenTutorial: () => void;
  onOpenOnboarding: () => void;
  onNavigate: (r: string) => void;
  onTryExample: (q: string) => void;
}) {
  const isVi = lang === "vi";
  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsGuides")}</h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">{isVi ? "13 bài hướng dẫn thực hành, từ điển chỉ tiêu và mô phỏng tương tác." : "13 practical research guides, financial glossary, and synthetic walkthroughs."}</p>
        </div>
        <div className="flex gap-2 flex-wrap">
          <Button variant="primary" size="sm" onClick={onOpenTutorial}><BookOpen className="w-4 h-4" /> {isVi ? "Hướng dẫn 8 bước" : "Launch 8-step tutorial"}</Button>
          <Button variant="secondary" size="sm" onClick={onOpenOnboarding}>{isVi ? "Chạy lại thiết lập ban đầu" : "Restart onboarding"}</Button>
          <Button variant="secondary" size="sm" onClick={() => onNavigate("/docs")}>{tr(lang, "navDocs")}</Button>
          <Button variant="secondary" size="sm" onClick={() => onNavigate("/glossary")}>{tr(lang, "navGlossary")}</Button>
        </div>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {DOCS_ARTICLES.map((art) => (
          <Panel key={art.id} className="p-5 flex flex-col justify-between gap-4">
            <div className="space-y-2">
              <Badge tone="brand">{isVi ? art.groupVi : art.groupEn}</Badge>
              <h2 className="text-base font-semibold">{isVi ? art.titleVi : art.titleEn}</h2>
              <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">{isVi ? art.summaryVi : art.summaryEn}</p>
            </div>
            <Button variant="secondary" size="sm" onClick={() => onTryExample(art.example)}>{isVi ? "Thử ví dụ này" : "Try example"}</Button>
          </Panel>
        ))}
      </div>
    </div>
  );
}

export function SettingsScreen({
  lang,
  theme,
  workspace,
  vnSourcesCount,
  onSetLang,
  onSetTheme,
}: {
  lang: Lang;
  theme: "light" | "dark" | "system";
  workspace: WorkspaceInfo | null;
  vnSourcesCount: number;
  onSetLang: (l: Lang) => void;
  onSetTheme: (t: "light" | "dark" | "system") => void;
}) {
  const isVi = lang === "vi";
  return (
    <div className="max-w-[860px] mx-auto space-y-5">
      <div>
        <h1 className="text-[26px] font-bold tracking-tight">{tr(lang, "wsSettings")}</h1>
        <p className="text-sm text-[var(--ink-muted)] mt-1">{isVi ? "Tùy chỉnh ngôn ngữ, giao diện và kiểm tra trạng thái phiên máy chủ cục bộ." : "Configure language, theme, and inspect active local server capabilities."}</p>
      </div>
      <Panel className="p-5 space-y-5">
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="text-sm font-semibold">{isVi ? "Ngôn ngữ giao diện" : "Interface language"}</div>
            <div className="text-xs text-[var(--ink-muted)]">English / Tiếng Việt</div>
          </div>
          <SegmentedPill
            ariaLabel={isVi ? "Ngôn ngữ giao diện" : "Interface language"}
            size="xs"
            value={lang}
            onChange={onSetLang}
            options={[
              { value: "en", label: "English" },
              { value: "vi", label: "Tiếng Việt" },
            ]}
          />
        </div>
        <div className="flex items-center justify-between gap-4 pt-4 border-t border-[var(--border-default)]">
          <div>
            <div className="text-sm font-semibold">{isVi ? "Chế độ màu" : "Color theme"}</div>
            <div className="text-xs text-[var(--ink-muted)]">{isVi ? "Đồng bộ đầy đủ bảng số liệu, ECharts và PDF.js" : "Synchronized across tables, ECharts, and PDF.js"}</div>
          </div>
          <SegmentedPill
            ariaLabel={isVi ? "Chế độ màu" : "Color theme"}
            size="xs"
            value={theme}
            onChange={onSetTheme}
            options={[
              { value: "light", label: isVi ? "Sáng" : "Light" },
              { value: "dark", label: isVi ? "Tối" : "Dark" },
              { value: "system", label: isVi ? "Hệ thống" : "System" },
            ]}
          />
        </div>
      </Panel>
      <Panel className="p-5 space-y-3">
        <h2 className="text-sm font-semibold">{isVi ? "Năng lực phiên cục bộ hiện tại" : "Active Local Server Capabilities"}</h2>
        <div className="grid grid-cols-3 gap-3">
          {[
            ["Metadata backend", workspace?.metadata_backend || "local"],
            ["Retrieval backend", workspace?.retrieval_backend || "local"],
            ["Live SEC EDGAR", workspace?.live_sec_enabled ? "Enabled" : "Disabled (-LiveSEC)"],
            ["Vietnam VAS + OCR", workspace?.vn_enabled !== false ? `Enabled (${vnSourcesCount} cached · PaddleOCR v5)` : "Disabled"],
            ["Hosted LLM writer", workspace?.answer_model || "Offline ($0)"],
            ["MCP stdio server", "10 financial tools (fisco-sec)"],
          ].map(([k, v]) => (
            <div key={k} className="p-3 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)]">
              <div className="text-[11px] text-[var(--ink-muted)]">{k}</div>
              <div className="text-sm font-semibold font-mono-code mt-0.5">{v}</div>
            </div>
          ))}
        </div>
        <div className="pt-2 border-t border-[var(--border-default)] text-xs text-[var(--ink-secondary)] space-y-1.5">
          <div className="font-semibold text-[var(--ink-primary)]">{isVi ? "Kích hoạt đầy đủ Live SEC, PostgreSQL 17 & MCP:" : "Enable Live SEC EDGAR, PostgreSQL 17 & MCP Server:"}</div>
          <div className="font-mono-code text-[11.5px] p-3 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] space-y-1">
            <div># Live SEC EDGAR + Peer Grids + Scenarios + Forecasts</div>
            <div>.\demo.ps1 -LiveSEC</div>
            <div className="pt-1"># Native 10-Tool MCP Server (Claude Desktop / Cursor / Codex)</div>
            <div>uv run --locked --extra mcp python -m scripts.run_sec_mcp</div>
          </div>
        </div>
      </Panel>
    </div>
  );
}
