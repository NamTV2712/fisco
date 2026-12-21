import { annualYears } from "@/lib/issuers";
import { useEffect, useRef, useState } from "react";
import {
  FileText,
  Scale,
  Download,
  Info,
  Loader2,
} from "lucide-react";
import {
  Api,
  classifyError,
  type NormalizedResearchResult,
  type SourceRecord,
  type VnTop50Company,
  type WorkspaceInfo,
} from "@/lib/api";
import { type Lang, STAGE_LABELS, tr } from "@/lib/i18n";
import { humanizeCode } from "@/lib/utils";
import {
  Badge,
  Button,
  Input,
  Panel,
  Select,
} from "@/components/ui/primitives";
import { HorizontalComparisonChart, PeerTrendEChart } from "@/components/FinancialChart";
import { TextShimmer } from "@/components/ArcMotion";
import { DispositionBadge } from "../WorkspaceResearch";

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
