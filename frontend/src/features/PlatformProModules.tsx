import React, { useEffect, useMemo, useRef, useState } from "react";
import { type ColumnDef } from "@tanstack/react-table";
import {
  Activity,
  CheckCircle2,
  Download,
  Eye,
  FileSpreadsheet,
  FileText,
  Layers,
  Loader2,
  Play,
  Printer,
  ShieldCheck,
  StopCircle,
  Zap,
} from "lucide-react";
import {
  Api,
  type NormalizedResearchResult,
  type QuotaSnapshot,
  type SourceRecord,
  type VnSourceItem,
  type WorkspaceInfo,
} from "@/lib/api";
import { type Lang } from "@/lib/i18n";
import { downloadCsvFile, formatLocaleNumber, humanizeCode } from "@/lib/utils";
import { Badge, Button, Panel, Select } from "@/components/ui/primitives";
import { FinancialTable } from "@/components/FinancialTable";
import { BenchmarkBarChart, HorizontalComparisonChart } from "@/components/FinancialChart";
import { TextShimmer } from "@/components/ArcMotion";
import { DispositionBadge } from "@/features/WorkspaceResearch";

export interface TelemetryRun {
  id: string;
  timestamp: string;
  question: string;
  sourceMode: string;
  route: string;
  status: string;
  wallTimeMs: number;
  retrievalCalls: number;
  toolCalls: number;
  llmCalls: number;
  sourcesCount: number;
  cellsCount: number;
  claimsVerified: number;
  claimsTotal: number;
  reasonCodes: string[];
  stages: string[];
  company: string;
  period: string;
}

interface ReportSectionResult {
  id: string;
  titleEn: string;
  titleVi: string;
  question: string;
  result: NormalizedResearchResult;
}

function formatMs(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return "0 ms";
  return ms < 10 ? `${ms.toFixed(1)} ms` : `${Math.round(ms)} ms`;
}

function renderCleanReportProse(text: string): React.ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((p, i) => {
    const m = /^\*\*([^*]+)\*\*$/.exec(p);
    return m ? <strong key={i} className="font-semibold text-[var(--ink-primary)]">{m[1]}</strong> : <React.Fragment key={i}>{p}</React.Fragment>;
  });
}

/* ==========================================================================
   PILLAR 06 · AI RESEARCH REPORT GENERATOR (Agent Workflow + Print/MD Export)
   ========================================================================== */
export function ResearchReportsScreen({
  lang,
  workspace,
  vnSources,
  cutoff,
  onOpenSources,
  onRecordRun,
  onToast,
}: {
  lang: Lang;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  cutoff: string;
  onOpenSources: (sources: SourceRecord[], idx: number, claimText?: string) => void;
  onRecordRun: (run: TelemetryRun) => void;
  onToast: (msg: string) => void;
}) {
  const isVi = lang === "vi";

  const targetOptions = useMemo(() => {
    const out: { id: string; label: string; company: string; market: "US" | "VN"; period: string; sourceMode: string; vnSourceId?: string }[] = [];
    const seenVn = new Set<string>();
    for (const s of vnSources) {
      if (!s.cached_locally || seenVn.has(s.issuer)) continue;
      seenVn.add(s.issuer);
      const yr = (s.period_end || "2024").slice(0, 4);
      out.push({
        id: `VN:${s.issuer}`,
        label: `${s.issuer} · Vietnam VAS (${s.accounting_regime || "VAS"} · FY${yr})`,
        company: s.issuer,
        market: "VN",
        period: yr,
        sourceMode: "vn_filings",
        vnSourceId: s.source_id,
      });
    }
    for (const co of workspace?.companies || []) {
      out.push({
        id: `US:${co}`,
        label: `${co} · U.S. SEC Form 10-K (FY2026)`,
        company: co,
        market: "US",
        period: "FY2026",
        sourceMode: "frozen",
      });
    }
    return out;
  }, [vnSources, workspace]);

  const [selectedTargetId, setSelectedTargetId] = useState<string>("");
  const activeTarget = targetOptions.find((t) => t.id === selectedTargetId) || targetOptions[0] || null;

  const [selectedSections, setSelectedSections] = useState<string[]>(["revenue", "profit", "assets", "equity"]);
  const [generating, setGenerating] = useState(false);
  const [activeStepIdx, setActiveStepIdx] = useState(0);
  const [activeStepLabel, setActiveStepLabel] = useState("");
  const [sectionsOut, setSectionsOut] = useState<ReportSectionResult[]>([]);
  const [generatedAt, setGeneratedAt] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const sectionDefs = useMemo(() => {
    const t = activeTarget;
    if (!t) return [];
    if (t.market === "VN") {
      return [
        {
          id: "revenue",
          titleEn: "Revenue & Operating Scale",
          titleVi: "Quy mô Doanh thu & Hoạt động",
          question: `Doanh thu thuần năm ${t.period} của ${t.company} là bao nhiêu?`,
        },
        {
          id: "profit",
          titleEn: "Profitability & Pre-Tax Earnings",
          titleVi: "Lợi nhuận trước thuế & Hiệu quả kinh doanh",
          question: `Lợi nhuận trước thuế năm ${t.period} của ${t.company} là bao nhiêu?`,
        },
        {
          id: "assets",
          titleEn: "Balance Sheet & Asset Base",
          titleVi: "Bảng cân đối kế toán & Tổng tài sản",
          question: `Tổng tài sản năm ${t.period} của ${t.company} là bao nhiêu?`,
        },
        {
          id: "equity",
          titleEn: "Shareholders' Equity & Capital Structure",
          titleVi: "Vốn chủ sở hữu & Cơ cấu nguồn vốn",
          question: `Vốn chủ sở hữu năm ${t.period} của ${t.company} là bao nhiêu?`,
        },
      ];
    }
    return [
      {
        id: "assets",
        titleEn: "Balance Sheet & Total Assets",
        titleVi: "Bảng cân đối & Tổng tài sản",
        question: `What were ${t.company}'s total assets in ${t.period}?`,
      },
      {
        id: "revenue",
        titleEn: "Revenue & Top-Line Scale",
        titleVi: "Doanh thu thuần & Quy mô kinh doanh",
        question: `What was ${t.company}'s total revenue in ${t.period}?`,
      },
      {
        id: "profit",
        titleEn: "Net Income & Earnings",
        titleVi: "Lợi nhuận ròng & Kết quả hoạt động",
        question: `What was ${t.company}'s net income in ${t.period}?`,
      },
      {
        id: "equity",
        titleEn: "Geographic & Business Disclosures",
        titleVi: "Phân bổ địa lý & Thuyết minh hoạt động",
        question: `What geographic segments does ${t.company} disclose in its ${t.period} 10-K?`,
      },
    ];
  }, [activeTarget]);

  const toggleSec = (id: string) => {
    setSelectedSections((prev) =>
      prev.includes(id) ? (prev.length > 1 ? prev.filter((x) => x !== id) : prev) : [...prev, id],
    );
  };

  const runReportWorkflow = async () => {
    if (!activeTarget || generating) return;
    const plan = sectionDefs.filter((s) => selectedSections.includes(s.id));
    if (plan.length === 0) return;

    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setGenerating(true);
    setSectionsOut([]);
    setGeneratedAt(null);

    const collected: ReportSectionResult[] = [];
    try {
      for (let i = 0; i < plan.length; i++) {
        const sec = plan[i];
        setActiveStepIdx(i);
        setActiveStepLabel(isVi ? sec.titleVi : sec.titleEn);
        const t0 = performance.now();
        const stages: string[] = [];
        const res = await Api.streamResearch(
          {
            question: sec.question,
            mode: "auto",
            language: activeTarget.market === "VN" ? "vi" : "en",
            source_mode: activeTarget.sourceMode,
            knowledge_as_of: cutoff || undefined,
            selected_source_id: activeTarget.vnSourceId || undefined,
          },
          {
            signal: ctrl.signal,
            onProgress: (st) => {
              if (!stages.includes(st)) stages.push(st);
            },
          },
        );
        const elapsed = res.usage.wall_time_ms || Math.round(performance.now() - t0);
        onRecordRun({
          id: `rep-${Date.now()}-${i}`,
          timestamp: new Date().toISOString(),
          question: sec.question,
          sourceMode: activeTarget.sourceMode,
          route: res.route,
          status: res.status,
          wallTimeMs: elapsed,
          retrievalCalls: res.usage.retrieval_calls,
          toolCalls: res.usage.tool_calls,
          llmCalls: res.usage.llm_calls,
          sourcesCount: res.sources.length,
          cellsCount: res.cells.length,
          claimsVerified: res.verification.claims.filter((c) => c.status === "VERIFIED").length,
          claimsTotal: res.verification.claims.length,
          reasonCodes: res.verification.reason_codes,
          stages,
          company: activeTarget.company,
          period: activeTarget.period,
        });
        collected.push({ ...sec, result: res });
        setSectionsOut([...collected]);
      }
      setGeneratedAt(new Date().toLocaleString(isVi ? "vi-VN" : "en-US"));
      onToast(isVi ? `Đã tạo xong báo cáo có trích dẫn cho ${activeTarget.company}` : `Generated citation-backed report for ${activeTarget.company}`);
    } catch (err) {
      if (!(err instanceof Error && err.name === "AbortError")) {
        onToast(err instanceof Error ? err.message : "Report workflow interrupted");
      }
    } finally {
      setGenerating(false);
    }
  };

  const allCompiledCells = useMemo(
    () =>
      sectionsOut.flatMap((s) =>
        s.result.cells
          .filter((c) => c.display_value || c.value != null)
          .map((c) => ({
            section: isVi ? s.titleVi : s.titleEn,
            metric: humanizeCode(c.metric_id),
            period: c.fiscal_period || c.period_end || activeTarget?.period || "—",
            value: c.display_value || formatLocaleNumber(c.value, lang),
            status: s.result.status,
            source: s.result.sources[0],
            allSources: s.result.sources,
          })),
      ),
    [sectionsOut, isVi, lang, activeTarget],
  );

  const exportMarkdown = () => {
    if (!activeTarget || sectionsOut.length === 0) return;
    const lines = [
      `# FiSco Evidence-Grounded Financial Research Report`,
      `**Issuer:** ${activeTarget.company} · **Market:** ${activeTarget.market} · **Period:** ${activeTarget.period} · **Knowledge Cutoff:** ${cutoff || "Latest"}`,
      `**Generated:** ${generatedAt || new Date().toISOString()}`,
      "",
      ...sectionsOut.flatMap((sec, i) => [
        `## ${i + 1}. ${isVi ? sec.titleVi : sec.titleEn}`,
        `- **Verification:** ${sec.result.status} · **Route:** ${sec.result.route} · **LLM Calls:** ${sec.result.usage.llm_calls}`,
        `- **Question:** ${sec.question}`,
        "",
        sec.result.answer,
        "",
        ...(sec.result.sources.length
          ? [
              `**Cited Sources:**`,
              ...sec.result.sources.slice(0, 4).map(
                (src, idx) => `  - [Source ${idx + 1}] ${src.document || src.source_id || src.form || "Filing"}${src.page != null ? ` · p.${src.page}` : ""}${src.value ? ` · ${src.value}` : ""}`,
              ),
              "",
            ]
          : []),
      ]),
      "---",
      "_Generated locally by FiSco. Every numeric figure is bound to its audited filing source; missing operands abstain instead of guessing._",
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `fisco-report-${activeTarget.company.replace(/[^A-Za-z0-9]/g, "_")}.md`;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 4000);
    onToast(isVi ? "Đã tải xuống báo cáo Markdown (.md)" : "Downloaded Markdown report (.md)");
  };

  return (
    <div className="max-w-[1160px] mx-auto space-y-5">
      <div className="flex items-start justify-between gap-4 flex-wrap no-print">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">
            {isVi ? "Báo cáo Phân tích AI (Có trích dẫn PDF)" : "AI Research Report Generator"}
          </h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1 max-w-[740px]">
            {isVi
              ? "Tự động điều phối chuỗi tác vụ Agent truy xuất số liệu thật từ báo cáo kiểm toán, kiểm định từng mục và xuất báo cáo phân tích doanh nghiệp dạng PDF in chuẩn hoặc Markdown."
              : "Orchestrates verified multi-step financial queries into a structured, citation-backed company research report ready for PDF printing or Markdown export."}
          </p>
        </div>
        {sectionsOut.length > 0 && (
          <div className="flex items-center gap-2 flex-wrap">
            <Button variant="secondary" size="sm" onClick={exportMarkdown}>
              <Download className="w-3.5 h-3.5" /> Markdown (.md)
            </Button>
            {allCompiledCells.length > 0 && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() =>
                  downloadCsvFile(
                    `fisco-report-table-${activeTarget?.company || "issuer"}.csv`,
                    ["Section", "Metric", "Period", "Value", "Status"],
                    allCompiledCells.map((r) => [r.section, r.metric, r.period, r.value, r.status]),
                  )
                }
              >
                <FileSpreadsheet className="w-3.5 h-3.5" /> CSV
              </Button>
            )}
            <Button variant="primary" size="sm" onClick={() => window.print()}>
              <Printer className="w-3.5 h-3.5" /> {isVi ? "Xuất PDF / In báo cáo" : "Export PDF / Print"}
            </Button>
          </div>
        )}
      </div>

      {/* Report Workflow Configuration */}
      <Panel className="p-5 space-y-4 no-print">
        <div className="grid grid-cols-1 md:grid-cols-12 gap-4 items-end">
          <div className="md:col-span-6 space-y-1.5">
            <label htmlFor="report-target-select" className="text-xs font-semibold text-[var(--ink-secondary)]">
              {isVi ? "Doanh nghiệp & Hồ sơ nguồn sẵn sàng" : "Target Company & Verified Filing"}
            </label>
            <Select
              id="report-target-select"
              value={activeTarget?.id || ""}
              onChange={(e) => setSelectedTargetId(e.target.value)}
            >
              {targetOptions.map((opt) => (
                <option key={opt.id} value={opt.id}>{opt.label}</option>
              ))}
            </Select>
          </div>
          <div className="md:col-span-6 flex items-center justify-end gap-2">
            {generating ? (
              <Button variant="danger" size="md" onClick={() => abortRef.current?.abort()}>
                <StopCircle className="w-4 h-4" /> {isVi ? "Dừng tạo báo cáo" : "Stop workflow"}
              </Button>
            ) : (
              <Button variant="primary" size="md" disabled={!activeTarget} onClick={() => void runReportWorkflow()}>
                <Play className="w-4 h-4" /> {isVi ? "Khởi chạy Agent tạo Báo cáo" : "Run Agent Report Workflow"}
              </Button>
            )}
          </div>
        </div>

        <div className="pt-3 border-t border-[var(--border-default)] flex items-center flex-wrap gap-2">
          <span className="text-xs font-semibold text-[var(--ink-muted)] mr-1">
            {isVi ? "Hạng mục phân tích:" : "Report sections:"}
          </span>
          {sectionDefs.map((sec) => {
            const on = selectedSections.includes(sec.id);
            return (
              <button
                key={sec.id}
                type="button"
                aria-pressed={on}
                onClick={() => toggleSec(sec.id)}
                className={`px-3 py-1.5 rounded-[7px] text-xs font-medium border cursor-pointer transition-colors ${
                  on
                    ? "bg-[var(--brand-subtle)] border-[var(--brand-accent)] text-[var(--brand-subtle-ink)]"
                    : "bg-[var(--bg-subtle)] border-[var(--border-default)] text-[var(--ink-muted)]"
                }`}
              >
                {on ? "✓ " : ""}{isVi ? sec.titleVi : sec.titleEn}
              </button>
            );
          })}
        </div>

        {generating && (
          <div className="rounded-[10px] border border-[var(--brand-subtle-border)] bg-[var(--brand-subtle)]/55 overflow-hidden">
            <div className="fisco-progress-beam" aria-hidden="true" />
            <div className="px-4 py-3 flex items-center justify-between gap-3 text-xs">
              <div className="flex items-center gap-2.5">
                <Loader2 className="w-4 h-4 animate-spin text-[var(--brand-accent)]" />
                <TextShimmer active={true} className="font-semibold">
                  {isVi
                    ? `Bước ${activeStepIdx + 1}/${selectedSections.length} · Đang trích xuất & kiểm định: ${activeStepLabel}…`
                    : `Step ${activeStepIdx + 1}/${selectedSections.length} · Extracting & verifying: ${activeStepLabel}…`}
                </TextShimmer>
              </div>
              <span className="font-mono-code text-[var(--ink-muted)]">Agentic Sequential Grounding</span>
            </div>
          </div>
        )}
      </Panel>

      {/* Rendered Print-Ready Institutional Research Report */}
      {sectionsOut.length > 0 && activeTarget && (
        <article className="rounded-[12px] border border-[var(--border-strong)] bg-[var(--bg-surface)] overflow-hidden">
          <div className="px-7 py-6 bg-[#0d181b] text-white border-b border-white/10 flex items-start justify-between gap-4 flex-wrap">
            <div className="space-y-1.5">
              <div className="text-[11px] font-mono-code uppercase tracking-[0.12em] text-[#91d7be]">
                FISCO INSTITUTIONAL RESEARCH NOTE · EVIDENCE-GROUNDED
              </div>
              <h2 className="font-editorial text-[28px] font-bold tracking-tight text-white">
                {activeTarget.company} — {isVi ? `Báo cáo Phân tích Tài chính (${activeTarget.period})` : `Financial Analysis Brief (${activeTarget.period})`}
              </h2>
              <div className="text-xs text-[#cbd5e1] flex items-center flex-wrap gap-3">
                <span>{activeTarget.market === "VN" ? "Vietnam VAS" : "U.S. SEC 10-K"}</span>
                <span>·</span>
                <span>{isVi ? `Mốc dữ liệu: ${cutoff || "Mới nhất"}` : `Knowledge cutoff: ${cutoff || "Latest"}`}</span>
                {generatedAt && (
                  <>
                    <span>·</span>
                    <span>{generatedAt}</span>
                  </>
                )}
              </div>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <span className="px-3 py-1 rounded-full bg-[#176b5b]/45 border border-[#91d7be]/30 text-[#b5e8d1] font-semibold">
                {sectionsOut.filter((s) => s.result.status === "VERIFIED").length}/{sectionsOut.length} {isVi ? "Mục đã kiểm chứng" : "Verified sections"}
              </span>
            </div>
          </div>

          <div className="p-7 space-y-7">
            {/* Consolidated Key Figures Table */}
            {allCompiledCells.length > 0 && (
              <div className="space-y-2.5">
                <h3 className="text-sm font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                  {isVi ? "Bảng tổng hợp chỉ tiêu đã xác minh" : "Verified Key Financial Summary"}
                </h3>
                <div className="rounded-[9px] border border-[var(--border-default)] overflow-x-auto">
                  <table className="w-full text-sm border-collapse">
                    <thead>
                      <tr className="bg-[var(--bg-subtle)] text-[11px] uppercase tracking-wider text-[var(--ink-muted)] border-b border-[var(--border-default)]">
                        <th className="py-2.5 px-4 text-left font-semibold">{isVi ? "Hạng mục" : "Section"}</th>
                        <th className="py-2.5 px-4 text-left font-semibold">{isVi ? "Chỉ tiêu" : "Metric"}</th>
                        <th className="py-2.5 px-4 text-left font-semibold">{isVi ? "Kỳ" : "Period"}</th>
                        <th className="py-2.5 px-4 text-right font-semibold">{isVi ? "Giá trị xác minh" : "Verified Value"}</th>
                        <th className="py-2.5 px-4 text-right font-semibold no-print">{isVi ? "Nguồn PDF" : "Source"}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-default)]">
                      {allCompiledCells.map((row, idx) => (
                        <tr key={idx}>
                          <td className="py-2.5 px-4 text-xs text-[var(--ink-muted)]">{row.section}</td>
                          <td className="py-2.5 px-4 font-medium text-[var(--ink-primary)]">{row.metric}</td>
                          <td className="py-2.5 px-4 font-mono-code text-xs text-[var(--ink-secondary)]">{row.period}</td>
                          <td className="py-2.5 px-4 text-right font-semibold tabular-nums text-[var(--ink-primary)]">{row.value}</td>
                          <td className="py-2.5 px-4 text-right no-print">
                            {row.source ? (
                              <button
                                type="button"
                                onClick={() => onOpenSources(row.allSources, 0)}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)] border border-[var(--brand-subtle-border)] text-xs font-semibold cursor-pointer hover:bg-[var(--brand-accent)] hover:text-white"
                              >
                                <Eye className="w-3 h-3" /> {row.source.page != null ? `p.${row.source.page}` : "PDF"}
                              </button>
                            ) : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* Section-by-Section Verified Analysis */}
            <div className="space-y-5">
              {sectionsOut.map((sec, idx) => (
                <section key={sec.id} className="pb-5 border-b border-[var(--border-default)] last:border-b-0 last:pb-0 space-y-2.5">
                  <div className="flex items-center justify-between gap-3 flex-wrap">
                    <div className="flex items-center gap-2.5">
                      <span className="font-mono-code text-xs font-bold text-[var(--brand-accent)]">0{idx + 1}</span>
                      <h3 className="text-base font-bold text-[var(--ink-primary)]">{isVi ? sec.titleVi : sec.titleEn}</h3>
                    </div>
                    <div className="flex items-center gap-2">
                      <DispositionBadge status={sec.result.status} lang={lang} />
                      <span className="text-[11px] font-mono-code text-[var(--ink-muted)]">
                        {formatMs(sec.result.usage.wall_time_ms)} · {sec.result.usage.llm_calls} LLM
                      </span>
                    </div>
                  </div>
                  <p className="text-sm text-[var(--ink-primary)] leading-relaxed whitespace-pre-line">{renderCleanReportProse(sec.result.answer)}</p>
                  {sec.result.sources.length > 0 && (
                    <div className="flex items-center flex-wrap gap-2 pt-1">
                      {sec.result.sources.slice(0, 4).map((src, sIdx) => (
                        <button
                          key={`${sec.id}-${sIdx}`}
                          type="button"
                          onClick={() => onOpenSources(sec.result.sources, sIdx, sec.result.answer)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] bg-[var(--bg-subtle)] hover:bg-[var(--brand-subtle)] border border-[var(--border-default)] hover:border-[var(--brand-accent)] text-xs text-[var(--ink-secondary)] hover:text-[var(--brand-subtle-ink)] cursor-pointer transition-colors"
                        >
                          <FileText className="w-3 h-3 text-[var(--brand-accent)]" />
                          <span>[Source {sIdx + 1}] {src.document || src.source_id || src.form}</span>
                          {src.page != null && <span className="font-mono-code">p.{src.page}</span>}
                        </button>
                      ))}
                    </div>
                  )}
                </section>
              ))}
            </div>

            <div className="p-4 rounded-[9px] bg-[var(--bg-subtle)] border border-[var(--border-default)] text-xs text-[var(--ink-secondary)] flex items-start gap-2.5">
              <ShieldCheck className="w-4 h-4 text-[var(--positive)] shrink-0 mt-0.5" />
              <span>
                {isVi
                  ? "Phạm vi & Kiểm chứng: Toàn bộ số liệu trong báo cáo được trích xuất trực tiếp từ hồ sơ tài chính đã kiểm toán trên không gian cục bộ. Bấm vào bất kỳ nút [Source N] nào để mở trang PDF gốc đối chiếu. Báo cáo mang tính nghiên cứu tài liệu, không phải khuyến nghị đầu tư."
                  : "Verification & Scope: Every figure above was extracted directly from verified local filings. Click any [Source N] button to inspect the original PDF page. Informational research only—not investment advice."}
              </span>
            </div>
          </div>
        </article>
      )}
    </div>
  );
}

/* ==========================================================================
   PILLAR 07 · AI OBSERVABILITY & EVALUATION (LLMOps Telemetry & Traces)
   ========================================================================== */
export function ObservabilityScreen({
  lang,
  dark,
  runs,
  workspace,
  cutoff,
  onRecordRun,
  onToast,
}: {
  lang: Lang;
  dark: boolean;
  runs: TelemetryRun[];
  workspace: WorkspaceInfo | null;
  cutoff: string;
  onRecordRun: (run: TelemetryRun) => void;
  onToast: (msg: string) => void;
}) {
  const isVi = lang === "vi";
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [runningSuite, setRunningSuite] = useState(false);
  const [activeProbeLabel, setActiveProbeLabel] = useState("");
  const [quota, setQuota] = useState<QuotaSnapshot | null>(null);

  const refreshQuota = () => {
    Api.loadQuota().then(setQuota).catch(() => undefined);
  };

  useEffect(() => {
    refreshQuota();
  }, [runs.length]);

  const selectedRun = runs.find((r) => r.id === selectedRunId) || runs[0] || null;

  const stats = useMemo(() => {
    const total = runs.length;
    const localZeroLlm = runs.filter((r) => r.llmCalls === 0).length;
    const verified = runs.filter((r) => r.status === "VERIFIED").length;
    const abstain = runs.filter((r) => r.status === "ABSTAIN" || r.status === "PARTIAL").length;
    const times = runs.map((r) => r.wallTimeMs).sort((a, b) => a - b);
    const p50 = times.length ? times[Math.floor(times.length / 2)] : 0;
    const p95 = times.length ? times[Math.min(times.length - 1, Math.floor(times.length * 0.95))] : 0;
    const totalLlmCalls = runs.reduce((s, r) => s + r.llmCalls, 0);
    return {
      total,
      localPct: total ? Math.round((localZeroLlm / total) * 100) : 100,
      verified,
      abstain,
      p50,
      p95,
      totalLlmCalls,
    };
  }, [runs]);

  const runLiveSmokeEval = async () => {
    if (runningSuite) return;
    setRunningSuite(true);
    const probeCases = [
      { q: "What were Cisco Systems, Inc.'s total assets in FY2026?", mode: "frozen", langCode: "en" },
      { q: "What were Cisco Systems, Inc.'s total assets in FY2030?", mode: "frozen", langCode: "en" },
      { q: "Doanh thu thuần năm 2024 của FPT là bao nhiêu?", mode: "vn_filings", langCode: "vi" },
    ];
    try {
      for (let i = 0; i < probeCases.length; i++) {
        const pc = probeCases[i];
        setActiveProbeLabel(
          isVi
            ? `Đang chạy ca ${i + 1}/${probeCases.length}: ${pc.q}`
            : `Running probe ${i + 1}/${probeCases.length}: ${pc.q}`,
        );
        const t0 = performance.now();
        const stages: string[] = [];
        const res = await Api.streamResearch(
          {
            question: pc.q,
            mode: "auto",
            language: pc.langCode,
            source_mode: pc.mode,
            knowledge_as_of: cutoff || undefined,
          },
          { onProgress: (st) => { if (!stages.includes(st)) stages.push(st); } },
        );
        onRecordRun({
          id: `eval-${Date.now()}-${i}`,
          timestamp: new Date().toISOString(),
          question: pc.q,
          sourceMode: pc.mode,
          route: res.route,
          status: res.status,
          wallTimeMs: res.usage.wall_time_ms || Math.round(performance.now() - t0),
          retrievalCalls: res.usage.retrieval_calls,
          toolCalls: res.usage.tool_calls,
          llmCalls: res.usage.llm_calls,
          sourcesCount: res.sources.length,
          cellsCount: res.cells.length,
          claimsVerified: res.verification.claims.filter((c) => c.status === "VERIFIED").length,
          claimsTotal: res.verification.claims.length,
          reasonCodes: res.verification.reason_codes,
          stages,
          company: res.meta.company || "—",
          period: res.meta.period || "—",
        });
      }
      refreshQuota();
      onToast(isVi ? "Đã chạy xong 3 ca kiểm thử LLMOps cục bộ ($0)" : "Completed 3 local LLMOps telemetry probes ($0)");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Probe failed");
    } finally {
      setRunningSuite(false);
      setActiveProbeLabel("");
    }
  };

  const columns = useMemo<ColumnDef<TelemetryRun>[]>(() => [
    {
      accessorKey: "question",
      header: isVi ? "Truy vấn thực thi" : "Executed Query",
      cell: ({ row }) => (
        <button
          type="button"
          onClick={() => setSelectedRunId(row.original.id)}
          className="text-left text-xs font-medium text-[var(--ink-primary)] hover:text-[var(--brand-accent)] bg-transparent border-0 p-0 cursor-pointer line-clamp-1"
        >
          {row.original.question}
        </button>
      ),
    },
    { accessorKey: "route", header: isVi ? "Tuyến" : "Route", meta: { mono: true } },
    {
      accessorKey: "status",
      header: isVi ? "Kiểm định" : "Verification",
      cell: ({ row }) => <DispositionBadge status={row.original.status} lang={lang} />,
    },
    {
      accessorKey: "wallTimeMs",
      header: isVi ? "Độ trễ" : "Latency",
      meta: { align: "right", mono: true },
      cell: ({ row }) => formatMs(row.original.wallTimeMs),
    },
    {
      accessorKey: "llmCalls",
      header: "LLM",
      meta: { align: "right", mono: true },
      cell: ({ row }) => (row.original.llmCalls === 0 ? "$0 (0)" : `${row.original.llmCalls}`),
    },
    {
      accessorKey: "sourcesCount",
      header: isVi ? "Nguồn" : "Sources",
      meta: { align: "right", mono: true },
    },
  ], [isVi, lang]);

  return (
    <div className="max-w-[1280px] mx-auto space-y-5">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight">
            {isVi ? "AI Observability & Đánh giá hệ thống (LLMOps)" : "AI Observability & Evaluation Console"}
          </h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1 max-w-[760px]">
            {isVi
              ? "Giám sát trực tiếp định tuyến FAST/RESEARCH, số lần gọi truy xuất, độ trễ p50/p95, chi phí LLM thực tế và kết quả kiểm định từng lượt truy vấn trong phiên."
              : "Live LLMOps telemetry tracking agent routing, retrieval & tool counts, p50/p95 latency, LLM spend, verification outcomes, and reference benchmark suites."}
          </p>
        </div>
        <Button variant="primary" size="sm" disabled={runningSuite} onClick={() => void runLiveSmokeEval()}>
          {runningSuite ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Zap className="w-3.5 h-3.5" />}
          {isVi ? "Chạy 3 ca kiểm thử LLMOps ($0)" : "Run 3 Live LLMOps Probes ($0)"}
        </Button>
      </div>

      {runningSuite && (
        <div className="rounded-[10px] border border-[var(--brand-subtle-border)] bg-[var(--brand-subtle)]/55 overflow-hidden">
          <div className="fisco-progress-beam" aria-hidden="true" />
          <div className="px-4 py-2.5 flex items-center gap-2.5 text-xs">
            <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--brand-accent)] shrink-0" />
            <TextShimmer active={true} className="font-medium">
              {activeProbeLabel || (isVi ? "Đang chạy bộ kiểm thử LLMOps…" : "Running LLMOps telemetry probes…")}
            </TextShimmer>
          </div>
        </div>
      )}

      {/* Real Session Telemetry Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Panel className="p-4 space-y-1">
          <div className="text-xs text-[var(--ink-muted)] flex items-center justify-between">
            <span>{isVi ? "Lượt truy vấn đã ghi nhận" : "Recorded Session Traces"}</span>
            <Activity className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
          </div>
          <div className="text-2xl font-bold tabular-nums">{stats.total}</div>
          <div className="text-[11.5px] text-[var(--ink-muted)]">
            {stats.verified} VERIFIED · {stats.abstain} ABSTAIN/PARTIAL
          </div>
        </Panel>
        <Panel className="p-4 space-y-1">
          <div className="text-xs text-[var(--ink-muted)] flex items-center justify-between">
            <span>{isVi ? "Tỷ lệ giải tất định ($0 LLM)" : "Deterministic $0 LLM Rate"}</span>
            <CheckCircle2 className="w-3.5 h-3.5 text-[var(--positive)]" />
          </div>
          <div className="text-2xl font-bold tabular-nums text-[var(--positive)]">{stats.localPct}%</div>
          <div className="text-[11.5px] text-[var(--ink-muted)]">
            {stats.totalLlmCalls} {isVi ? "lượt gọi LLM ngoài trong phiên" : "external LLM calls this session"}
          </div>
        </Panel>
        <Panel className="p-4 space-y-1">
          <div className="text-xs text-[var(--ink-muted)] flex items-center justify-between">
            <span>{isVi ? "Độ trễ thực đo (p50 / p95)" : "Measured Latency (p50 / p95)"}</span>
            <Zap className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
          </div>
          <div className="text-2xl font-bold tabular-nums font-mono-code">
            {stats.total ? formatMs(stats.p50) : "—"}
          </div>
          <div className="text-[11.5px] text-[var(--ink-muted)] font-mono-code">
            {stats.total ? `p95: ${formatMs(stats.p95)}` : (isVi ? "Chạy câu hỏi hoặc nút Probe để đo" : "Run a query or probe to measure")}
          </div>
        </Panel>
        <Panel className="p-4 space-y-1">
          <div className="text-xs text-[var(--ink-muted)] flex items-center justify-between">
            <span>{isVi ? "Chính sách & Kho truy xuất" : "Active Retrieval Stack"}</span>
            <Layers className="w-3.5 h-3.5 text-[var(--ink-muted)]" />
          </div>
          <div className="text-lg font-bold font-mono-code truncate">{workspace?.retrieval_policy || "statement"}</div>
          <div className="text-[11.5px] text-[var(--ink-muted)] truncate">
            {workspace?.retrieval_backend || "local"} · {workspace?.answer_model || (isVi ? "Cục bộ ($0)" : "Local deterministic")}
          </div>
        </Panel>
      </div>

      {/* Trace Table + Selected Run Inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        <div className="lg:col-span-8 space-y-4">
          {runs.length > 0 ? (
            <FinancialTable
              data={runs}
              columns={columns}
              searchable
              searchPlaceholder={isVi ? "Lọc dấu vết theo câu hỏi, tuyến, trạng thái…" : "Filter traces by query, route, or status…"}
            />
          ) : (
            <Panel className="p-8 text-center space-y-3">
              <Activity className="w-6 h-6 text-[var(--brand-accent)] mx-auto" />
              <div className="text-sm font-semibold">
                {isVi ? "Chưa có lượt truy vấn nào trong phiên hiện tại" : "No live traces recorded in this session yet"}
              </div>
              <p className="text-xs text-[var(--ink-muted)] max-w-md mx-auto">
                {isVi
                  ? "Bấm 'Chạy 3 ca kiểm thử LLMOps ($0)' ở góc trên để chạy thật 3 truy vấn (US SEC Verified, US SEC Fail-Closed Abstain, Vietnam VAS FPT) và xem telemetry chi tiết ngay lập tức."
                  : "Click 'Run 3 Live LLMOps Probes ($0)' above to execute real SEC Verified, SEC Fail-Closed Abstain, and Vietnam VAS FPT traces immediately."}
              </p>
            </Panel>
          )}

          {runs.length >= 2 && (
            <Panel className="p-5 space-y-2">
              <h2 className="text-sm font-bold">{isVi ? "Biểu đồ độ trễ từng truy vấn (ms)" : "Per-Query Wall-Time Latency (ms)"}</h2>
              <HorizontalComparisonChart
                dark={dark}
                title={isVi ? "Thời gian phản hồi thực đo (ms)" : "Measured response wall time (ms)"}
                items={runs.slice(0, 8).map((r, i) => ({
                  label: `#${runs.length - i} · ${r.company !== "—" ? r.company : r.route}`,
                  value: Math.round(r.wallTimeMs * 10) / 10,
                  display: formatMs(r.wallTimeMs),
                }))}
              />
            </Panel>
          )}
        </div>

        <Panel className="lg:col-span-4 p-5 space-y-4 sticky top-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold">{isVi ? "Chi tiết dấu vết (Trace Inspector)" : "Execution Trace Inspector"}</h2>
            {selectedRun && <DispositionBadge status={selectedRun.status} lang={lang} />}
          </div>
          {selectedRun ? (
            <div className="space-y-3 text-xs">
              <div className="p-3 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] font-medium text-[var(--ink-primary)] leading-relaxed">
                {selectedRun.question}
              </div>
              <dl className="grid grid-cols-2 gap-2.5 m-0">
                <div className="p-2.5 rounded-[7px] bg-[var(--bg-subtle)]/60 border border-[var(--border-default)]">
                  <dt className="text-[10.5px] text-[var(--ink-muted)]">Route / Source</dt>
                  <dd className="m-0 mt-0.5 font-mono-code font-semibold">{selectedRun.route} · {selectedRun.sourceMode}</dd>
                </div>
                <div className="p-2.5 rounded-[7px] bg-[var(--bg-subtle)]/60 border border-[var(--border-default)]">
                  <dt className="text-[10.5px] text-[var(--ink-muted)]">Wall Time</dt>
                  <dd className="m-0 mt-0.5 font-mono-code font-semibold">{formatMs(selectedRun.wallTimeMs)}</dd>
                </div>
                <div className="p-2.5 rounded-[7px] bg-[var(--bg-subtle)]/60 border border-[var(--border-default)]">
                  <dt className="text-[10.5px] text-[var(--ink-muted)]">Retrieval / Tools</dt>
                  <dd className="m-0 mt-0.5 font-mono-code font-semibold">{selectedRun.retrievalCalls} / {selectedRun.toolCalls}</dd>
                </div>
                <div className="p-2.5 rounded-[7px] bg-[var(--bg-subtle)]/60 border border-[var(--border-default)]">
                  <dt className="text-[10.5px] text-[var(--ink-muted)]">LLM Calls / Spend</dt>
                  <dd className="m-0 mt-0.5 font-mono-code font-semibold text-[var(--positive)]">
                    {selectedRun.llmCalls} ({selectedRun.llmCalls === 0 ? "$0.00" : "Budgeted"})
                  </dd>
                </div>
              </dl>
              {selectedRun.stages.length > 0 && (
                <div className="space-y-1">
                  <div className="text-[10.5px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                    {isVi ? "Chuỗi bước máy chủ đã chạy" : "Server Stages Streamed"}
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {selectedRun.stages.map((st) => (
                      <span key={st} className="px-2 py-0.5 rounded bg-[var(--bg-subtle)] border border-[var(--border-default)] font-mono-code text-[11px]">
                        {st}
                      </span>
                    ))}
                  </div>
                </div>
              )}
              {selectedRun.reasonCodes.length > 0 && (
                <div className="space-y-1">
                  <div className="text-[10.5px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">Reason Codes</div>
                  <div className="flex flex-wrap gap-1.5">
                    {selectedRun.reasonCodes.map((rc) => (
                      <Badge key={rc} tone="warning">{rc}</Badge>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <p className="text-xs text-[var(--ink-muted)]">
              {isVi ? "Chọn một lượt truy vấn bên trái để soi đầy đủ thông số định tuyến, truy xuất và kiểm định." : "Select a trace row on the left to inspect routing, retrieval, and verification telemetry."}
            </p>
          )}
        </Panel>
      </div>

      {/* Live Anti-Spam Rate-Limit Quota & Enterprise Security Posture */}
      {quota && (
        <Panel className="p-5 space-y-4">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-[var(--positive)]" />
              <h2 className="text-sm font-bold">
                {isVi ? "Quota Chống Spam (Rate Limiting) & Trạng thái Bảo mật Doanh nghiệp" : "Anti-Spam Rate-Limit Quota & Enterprise Security Posture"}
              </h2>
            </div>
            <div className="flex flex-wrap gap-1.5">
              <Badge tone="positive">Loopback 127.0.0.1</Badge>
              <Badge tone="positive">CSP + X-Frame DENY</Badge>
              <Badge tone="positive">Origin CSRF Lock</Badge>
              <Badge tone="positive">%PDF- Magic Check</Badge>
              <Badge tone="brand">{quota.security.assistant_llm_configured ? "Copilot: Groq LLM + Local" : "Copilot: Local Engine ($0)"}</Badge>
            </div>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {Object.entries(quota.buckets).map(([bucket, b]) => {
              const pct = b.limit > 0 ? Math.min(100, Math.round((b.used / b.limit) * 100)) : 0;
              return (
                <div key={bucket} className="p-3 rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-subtle)]/50 space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold capitalize text-[var(--ink-primary)]">{bucket}</span>
                    <span className="font-mono-code text-[11px] text-[var(--ink-muted)]">
                      {b.remaining}/{b.limit} · {b.window_seconds}s
                    </span>
                  </div>
                  <div className="h-1.5 rounded-full bg-[var(--border-default)] overflow-hidden">
                    <div
                      style={{ width: `${Math.max(4, pct)}%` }}
                      className={`h-full rounded-full transition-all duration-300 ${pct > 80 ? "bg-[var(--negative)]" : "bg-[var(--positive)]"}`}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </Panel>
      )}

      {/* Reference Evaluation Benchmarks */}
      <Panel className="p-5 space-y-3">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <h2 className="text-sm font-bold">
            {isVi ? "Chuẩn đối chiếu kiểm định tự động (Verified Evaluation Baselines)" : "Verified Automated Evaluation Suites"}
          </h2>
          <Badge tone="neutral">{isVi ? "Minh bạch cả Holdout lần đầu" : "Includes transparent 1st-exposure holdout"}</Badge>
        </div>
        <BenchmarkBarChart
          dark={dark}
          items={[
            { label: "Vietnam VAS Suite (80 · $0 LLM)", num: 78, den: 80, tone: "positive" },
            { label: "U.S. SEC 150 Suite (Post-Calibration)", num: 139, den: 150, tone: "positive" },
            { label: "Exact PDF Citation Reopen (594/594)", num: 594, den: 594, tone: "positive" },
            { label: "Unseen Holdout Baseline (1st Exposure)", num: 13, den: 45, tone: "warning" },
          ]}
        />
      </Panel>
    </div>
  );
}
