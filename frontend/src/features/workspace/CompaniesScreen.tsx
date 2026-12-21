import { CURATED_US_SEC_ISSUERS, latestFiling, annualYears, vnReportQuestion } from "@/lib/issuers";
import { useEffect, useMemo, useState } from "react";
import { type ColumnDef } from "@tanstack/react-table";
import {
  Eye,
  Search,
  Star,
  Loader2,
  CloudDownload,
  CheckCircle2,
} from "lucide-react";
import {
  Api,
  type IssuerSuggestion,
  type VnSourceItem,
  type VnTop50Company,
  type WorkspaceInfo,
} from "@/lib/api";
import { type Lang, tr } from "@/lib/i18n";
import { humanizeCode } from "@/lib/utils";
import {
  Badge,
  Button,
  Input,
  Panel,
  Select,
} from "@/components/ui/primitives";
import { FinancialTable } from "@/components/FinancialTable";
import { GlidingTabBar, SegmentedPill } from "@/components/ArcMotion";
import { type WatchlistEntry, reportPeriod } from "./shared";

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
