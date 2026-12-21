import { CURATED_US_SEC_ISSUERS, latestFiling, livePeriods, vnReportQuestion } from "@/lib/issuers";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { type ColumnDef } from "@tanstack/react-table";
import {
  Upload,
  Eye,
  Search,
  Download,
  Loader2,
  CloudDownload,
  CheckCircle2,
} from "lucide-react";
import {
  Api,
  type IssuerSuggestion,
  type SourceRecord,
  type VnHoseFilingItem,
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
import { SegmentedPill } from "@/components/ArcMotion";
import { VnUploadDialog } from "@/components/VnUploadDialog";
import { reportPeriod } from "./shared";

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
