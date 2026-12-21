import { useMemo, useState } from "react";
import { type ColumnDef } from "@tanstack/react-table";
import {
  CheckCircle2,
  Info,
  Database,
  Scale,
  Cpu,
  BarChart3,
  Activity,
} from "lucide-react";
import { BENCHMARKS } from "@/data/content";
import {
  ALL_121_METRICS,
  COST_LEDGER_ROWS,
  COVERAGE_SUMMARY,
  CURRENT_RAG_EVAL_55B8DE9,
  CUSTOM_RAGAS4_COHORTS,
  GROUNDED_V2_MATRIX,
  METRIC_CATEGORIES,
  PG17_DB_BENCHMARKS,
  RANKED_RETRIEVAL_COMPARISON,
  RERANK_AB_COMPARISON,
  type MetricStatus,
} from "@/data/benchmarks121";
import { type Lang, tr } from "@/lib/i18n";
import { Badge, Input, Panel } from "@/components/ui/primitives";
import { FinancialTable } from "@/components/FinancialTable";
import { BenchmarkBarChart, GroupedMetricChart } from "@/components/FinancialChart";
import { AnimatedSwap, GlidingTabBar, SegmentedPill } from "@/components/ArcMotion";

/* =========================== BENCHMARKS PAGE =========================== */
function metricStatusBadge(st: MetricStatus, isVi: boolean) {
  if (st === "MEASURED") return <Badge tone="positive">{isVi ? "Đo trực tiếp" : "MEAS"}</Badge>;
  if (st === "OFFLINE") return <Badge tone="brand">{isVi ? "Tính offline" : "OFFL"}</Badge>;
  if (st === "NA") return <Badge tone="neutral">N/A</Badge>;
  return <Badge tone="warning">{isVi ? "Chưa đo" : "UNM"}</Badge>;
}

export function BenchmarksPage({ lang, dark }: { lang: Lang; dark: boolean }) {
  const isVi = lang === "vi";
  const [tab, setTab] = useState<"overview" | "suites" | "ragas" | "systems" | "all121" | "timeline">("overview");
  const [secBackend, setSecBackend] = useState<"pg17" | "local" | "earlier">("pg17");
  const [catFilter, setCatFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<"ALL" | MetricStatus>("ALL");

  const activeSecSplits = useMemo(() => {
    if (secBackend === "pg17") return BENCHMARKS.financebench.splitsPg17;
    if (secBackend === "local") return BENCHMARKS.financebench.splitsLocalFe8;
    return BENCHMARKS.financebench.splits;
  }, [secBackend]);

  const filtered121 = useMemo(() => {
    return ALL_121_METRICS.filter((row) => {
      if (catFilter !== "all" && row.categoryId !== catFilter) return false;
      if (statusFilter !== "ALL") {
        return row.statusSec === statusFilter || row.statusVn === statusFilter;
      }
      return true;
    });
  }, [catFilter, statusFilter]);

  const secCols = useMemo<ColumnDef<(typeof BENCHMARKS.financebench.splits)[0]>[]>(() => [
    { accessorKey: "label", header: isVi ? "Tập đánh giá" : "Split" },
    { id: "v2", header: "Grounded V2", accessorFn: (r) => `${r.correct} / ${r.total} (${((r.correct / r.total) * 100).toFixed(1)}%)`, meta: { align: "right", mono: true } },
    { accessorKey: "m6", header: "M6 Strict", meta: { align: "right", mono: true } },
    { accessorKey: "verified", header: "Internal VERIFIED", meta: { align: "right", mono: true } },
    { accessorKey: "groq", header: "Groq LLM Cost", meta: { mono: true } },
    { accessorKey: "exposure", header: isVi ? "Tình trạng lộ dữ liệu" : "Exposure", cell: ({ row }) => <Badge tone={row.original.id === "holdout_first" ? "warning" : "neutral"}>{row.original.exposure}</Badge> },
  ], [isVi]);

  const vnCols = useMemo<ColumnDef<(typeof BENCHMARKS.vietnam.splits)[0]>[]>(() => [
    { accessorKey: "label", header: isVi ? "Tập đánh giá" : "Split" },
    { id: "pass", header: "VN80 Rubric PASS", accessorFn: (r) => `${r.correct} / ${r.total} (${((r.correct / r.total) * 100).toFixed(1)}%)`, meta: { align: "right", mono: true } },
    { accessorKey: "verified", header: "Internal VERIFIED", meta: { align: "right", mono: true } },
    { accessorKey: "partial", header: "Honest PARTIAL", meta: { align: "right", mono: true } },
    { accessorKey: "abstain", header: "ABSTAIN", meta: { align: "right", mono: true } },
    { accessorKey: "groq", header: "LLM Cost", meta: { align: "right", mono: true } },
  ], [isVi]);

  const latCols = useMemo<ColumnDef<(typeof BENCHMARKS.latencyAndCost)[0]>[]>(() => [
    { id: "cohort", header: isVi ? "Tập đo kiểm" : "Cohort", accessorFn: (r) => (isVi ? r.cohortVi : r.cohortEn) },
    { accessorKey: "p50", header: "p50 Latency", meta: { align: "right", mono: true } },
    { accessorKey: "p95", header: "p95 Latency", meta: { align: "right", mono: true } },
    { accessorKey: "llm", header: isVi ? "Lượt gọi / Chi tiết" : "LLM Calls / Detail", meta: { align: "right", mono: true } },
    { accessorKey: "cost", header: isVi ? "Chi phí / câu" : "Model Cost / Query", meta: { align: "right", mono: true } },
  ], [isVi]);

  const costCols = useMemo<ColumnDef<(typeof COST_LEDGER_ROWS)[0]>[]>(() => [
    { id: "run", header: isVi ? "Hạng mục đánh giá" : "Evaluation Run", accessorFn: (r) => (isVi ? r.runVi : r.runEn) },
    { accessorKey: "calls", header: isVi ? "Số lượt gọi" : "Calls", meta: { align: "right", mono: true } },
    { accessorKey: "inTok", header: "Input Tokens", meta: { align: "right", mono: true } },
    { accessorKey: "outTok", header: "Output Tokens", meta: { align: "right", mono: true } },
    { accessorKey: "usd", header: "USD", meta: { align: "right", mono: true } },
    { accessorKey: "scope", header: isVi ? "Phân loại" : "Scope", cell: ({ row }) => <Badge tone={row.original.scope === "Inference" ? "positive" : row.original.scope.startsWith("Eval") ? "brand" : "neutral"}>{row.original.scope}</Badge> },
  ], [isVi]);

  const currentRagCols = useMemo<ColumnDef<(typeof CURRENT_RAG_EVAL_55B8DE9)[0]>[]>(() => [
    { accessorKey: "cohort", header: isVi ? "Tập dữ liệu (55b8de9)" : "Suite (55b8de9)" },
    { accessorKey: "released", header: isVi ? "Phát hành" : "Released", meta: { align: "right", mono: true } },
    { id: "cp", header: "Context Precision", accessorFn: (r) => `${r.contextPrecision.toFixed(2)}%`, meta: { align: "right", mono: true } },
    { id: "cr", header: "Context Recall", accessorFn: (r) => `${r.contextRecall.toFixed(2)}%`, meta: { align: "right", mono: true } },
    { id: "faith", header: "Faithfulness", accessorFn: (r) => `${r.faithfulness.toFixed(2)}%`, meta: { align: "right", mono: true } },
    { id: "rel", header: "Answer Relevancy", accessorFn: (r) => `${r.relevancy.toFixed(2)}%`, meta: { align: "right", mono: true } },
    { accessorKey: "invalidVerdicts", header: isVi ? "Verdict lỗi đã loại" : "Excluded Invalid", meta: { align: "right", mono: true } },
  ], [isVi]);

  const ragasCols = useMemo<ColumnDef<(typeof CUSTOM_RAGAS4_COHORTS)[0]>[]>(() => [
    { accessorKey: "cohort", header: isVi ? "Tập dữ liệu" : "Cohort" },
    { accessorKey: "released", header: isVi ? "Phát hành" : "Released", meta: { align: "right", mono: true } },
    { id: "faith", header: "Faithfulness", accessorFn: (r) => `${r.faithfulness.toFixed(2)}%`, meta: { align: "right", mono: true } },
    { id: "rel", header: "Answer Relevancy", accessorFn: (r) => `${r.relevancy.toFixed(2)}%`, meta: { align: "right", mono: true } },
    { id: "cp", header: "Context Precision", accessorFn: (r) => `${r.contextPrecision.toFixed(2)}%`, meta: { align: "right", mono: true } },
    { id: "cr", header: "Context Recall", accessorFn: (r) => `${r.contextRecall.toFixed(2)}%`, meta: { align: "right", mono: true } },
    { id: "sim", header: "Similarity ($0)", accessorFn: (r) => (r.similarity !== null ? `${r.similarity.toFixed(2)}%` : "—"), meta: { align: "right", mono: true } },
  ], [isVi]);

  const all121Cols = useMemo<ColumnDef<(typeof ALL_121_METRICS)[0]>[]>(() => [
    { accessorKey: "num", header: "#", meta: { align: "right", mono: true } },
    {
      accessorKey: "name",
      header: isVi ? "Chỉ số đánh giá" : "Metric",
      cell: ({ row }) => (
        <div className="space-y-0.5 min-w-[180px]">
          <div className="font-semibold text-[var(--ink-primary)] text-[13px]">{row.original.name}</div>
          <div className="text-[11px] text-[var(--ink-muted)] leading-snug">{isVi ? row.original.noteVi : row.original.noteEn}</div>
        </div>
      ),
    },
    {
      id: "status",
      header: isVi ? "Trạng thái [SEC | VN]" : "Status [SEC | VN]",
      accessorFn: (r) => `${r.statusSec} ${r.statusVn}`,
      cell: ({ row }) => (
        <div className="flex items-center gap-1 flex-nowrap">
          {metricStatusBadge(row.original.statusSec, isVi)}
          {metricStatusBadge(row.original.statusVn, isVi)}
        </div>
      ),
    },
    { accessorKey: "secPg17", header: "SEC150 PG17", meta: { mono: true } },
    { accessorKey: "secEarlier", header: isVi ? "Trước đó / Local" : "Earlier / Local", meta: { mono: true } },
    { accessorKey: "vnPg17", header: "VN80 PG17", meta: { mono: true } },
  ], [isVi]);

  const tlCols = useMemo<ColumnDef<(typeof BENCHMARKS.timeline)[0]>[]>(() => [
    { accessorKey: "milestone", header: isVi ? "Cột mốc" : "Milestone" },
    { accessorKey: "protocol", header: isVi ? "Giao thức chấm" : "Protocol" },
    { accessorKey: "score", header: isVi ? "Điểm" : "Score", meta: { align: "right", mono: true } },
    { id: "pct", header: "%", accessorFn: (r) => `${r.pct.toFixed(1)}%`, meta: { align: "right", mono: true } },
    { accessorKey: "note", header: isVi ? "Ghi chú minh bạch" : "Disclosure" },
  ], [isVi]);

  return (
    <div className="max-w-[1280px] mx-auto px-6 pt-10 space-y-7">
      {/* Header + 4 Executive Telemetry Summary Cards */}
      <div className="space-y-5">
        <div className="max-w-[880px] space-y-2.5">
          <div className="flex items-center gap-2 flex-wrap">
            <Badge tone="brand">{BENCHMARKS.releaseLabel}</Badge>
            <Badge tone="positive">
              {COVERAGE_SUMMARY.combinedQuantified} / {COVERAGE_SUMMARY.totalMetrics} Quantified ({COVERAGE_SUMMARY.combinedQuantifiedPct.toFixed(1)}%)
            </Badge>
            <Badge tone="neutral">230q Custom RAG · 218 Released (55b8de9)</Badge>
          </div>
          <h1 className="font-editorial text-[36px] font-bold tracking-tight">
            {isVi ? "Trung tâm Đánh giá & Minh bạch Benchmark" : "Evaluation & Benchmark Transparency Center"}
          </h1>
          <p className="text-[15px] text-[var(--ink-secondary)] leading-relaxed m-0">
            {isVi
              ? `Tổng hợp ${COVERAGE_SUMMARY.totalMetrics} chỉ số đánh giá độc lập (không trùng lặp). SEC150 dùng PostgreSQL 17 tại c3d3e76 (140/150, hậu tinh chỉnh), VN80 dùng PostgreSQL 17 tại fe8f2e4 (78/80: 50 dev + 30 validation đã tiếp xúc trước), và đánh giá Custom RAG 230 câu + ablation dùng mốc 55b8de9. Các mốc fe8f2e4 trước đó được tách biệt hoàn toàn.`
              : `Consolidated across ${COVERAGE_SUMMARY.totalMetrics} distinct, non-overlapping metrics. SEC150 uses PostgreSQL 17 at c3d3e76 (140/150, post-tuning), VN80 uses PostgreSQL 17 at fe8f2e4 (78/80: 50 dev + 30 previously exposed validation), and the 230-query Custom RAG evaluation and PG17 ablations are recorded at 55b8de9. Earlier fe8f2e4 baselines remain strictly separated.`}
          </p>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
          {[
            {
              icon: BarChart3,
              tone: "text-[var(--positive)]",
              k: isVi ? `Độ phủ ${COVERAGE_SUMMARY.totalMetrics} chỉ số` : `${COVERAGE_SUMMARY.totalMetrics}-Metric Coverage`,
              v: `${COVERAGE_SUMMARY.combinedQuantified} / ${COVERAGE_SUMMARY.totalMetrics}`,
              sub: isVi
                ? `${COVERAGE_SUMMARY.combinedMeasured} đo trực tiếp · ${COVERAGE_SUMMARY.combinedOffline} offline · ${COVERAGE_SUMMARY.combinedUnmeasured} chưa đo · ${COVERAGE_SUMMARY.combinedNa} N/A`
                : `${COVERAGE_SUMMARY.combinedMeasured} measured · ${COVERAGE_SUMMARY.combinedOffline} offline · ${COVERAGE_SUMMARY.combinedUnmeasured} unmeasured · ${COVERAGE_SUMMARY.combinedNa} N/A`,
            },
            {
              icon: CheckCircle2,
              tone: "text-[var(--brand-accent)]",
              k: isVi ? "Grounded V2 & VN80" : "Grounded V2 & VN80",
              v: "97.5% · 93.3%",
              sub: "PostgreSQL 17 · VN80 78/80 · SEC 140/150",
            },
            {
              icon: Database,
              tone: "text-[var(--accent-sapphire)]",
              k: isVi ? "PostgreSQL 17 & Truy xuất" : "PostgreSQL 17 & Retrieval",
              v: "68.04 ms · 39.0%",
              sub: "SEC c3d3e76 · Retrieval p50 · Hit@20 (16/41)",
            },
            {
              icon: Activity,
              tone: "text-[var(--warning)]",
              k: isVi ? "Chi phí suy luận (tách giám khảo)" : "Inference Cost (Judge Separate)",
              v: `$${COVERAGE_SUMMARY.primaryInferenceCostUsd.toFixed(6)}`,
              sub: isVi ? "SEC $0,033029 + VN80 $0,00 · Eval RAG: $0,081489 (55b8de9)" : "SEC $0.033029 + VN80 $0.00 · RAG Eval: $0.081489 (55b8de9)",
            },
          ].map((kpi) => {
            const Icon = kpi.icon;
            return (
              <Panel key={kpi.k} className="p-4 space-y-1.5">
                <div className="flex items-center justify-between text-xs text-[var(--ink-muted)] font-medium">
                  <span>{kpi.k}</span>
                  <Icon className={`w-4 h-4 ${kpi.tone}`} />
                </div>
                <div className="text-[24px] font-bold font-mono-code tabular-nums text-[var(--ink-primary)] leading-tight">
                  {kpi.v}
                </div>
                <div className="text-[11px] text-[var(--ink-muted)] leading-snug">{kpi.sub}</div>
              </Panel>
            );
          })}
        </div>
      </div>

      <GlidingTabBar
        ariaLabel={isVi ? "Nhóm chỉ số đánh giá" : "Benchmark categories"}
        activeId={tab}
        onChange={setTab}
        tabs={[
          { id: "overview", label: isVi ? "Tổng quan & Grounded V2" : "Overview & Grounded V2" },
          { id: "suites", label: "SEC 150 & VN 80" },
          { id: "ragas", label: isVi ? "RAGAS · Retrieval · Rerank" : "RAGAS · Retrieval · Rerank" },
          { id: "systems", label: isVi ? "Hệ thống · PG17 · Chi phí" : "Systems · PG17 · Cost" },
          { id: "all121", label: isVi ? `Bảng đủ ${COVERAGE_SUMMARY.totalMetrics} chỉ số` : `All ${COVERAGE_SUMMARY.totalMetrics} Metrics` },
          { id: "timeline", label: isVi ? "Lịch sử" : "Timeline" },
        ]}
      />

      <AnimatedSwap swapKey={tab} direction="y">
        {/* TAB 1: OVERVIEW & GROUNDED V2 MATRIX */}
        {tab === "overview" && (
          <div className="space-y-6">
            <Panel className="p-6 space-y-4">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <h2 className="text-base font-bold m-0">
                  {isVi ? "So sánh tỷ lệ đạt chuẩn Grounded V2 & VN80 (c3d3e76 vs. fe8f2e4)" : "Grounded V2 & VN80 Pass Rate Comparison (c3d3e76 vs. fe8f2e4)"}
                </h2>
                <Badge tone="neutral">SEC150 (150q) · VN80 (80q)</Badge>
              </div>
              <BenchmarkBarChart
                dark={dark}
                items={[
                  { label: isVi ? "VN80 · PostgreSQL 17 (80 · $0 LLM)" : "VN80 · PostgreSQL 17 (80 · $0 LLM)", num: 78, den: 80, tone: "positive" },
                  { label: isVi ? "SEC150 Val45 · PG17 & Local (0 hồi quy)" : "SEC150 Val45 · PG17 & Local (0 reg.)", num: 43, den: 45, tone: "positive" },
                  { label: isVi ? "SEC150 · Local fe8f2e4 (Grounded V2)" : "SEC150 · Local fe8f2e4 (Grounded V2)", num: 140, den: 150, tone: "positive" },
                  { label: isVi ? "SEC150 · PG17 fe8f2e4 (Grounded V2)" : "SEC150 · PG17 fe8f2e4 (Grounded V2)", num: 121, den: 150, tone: "positive" },
                  { label: isVi ? "SEC150 · PG17 c3d3e76 (Grounded V2)" : "SEC150 · PG17 c3d3e76 (Grounded V2)", num: 140, den: 150, tone: "positive" },
                  { label: isVi ? "SEC150 · M6 Strict · PG17 c3d3e76 (PG17 cũ 36)" : "SEC150 · M6 Strict · PG17 c3d3e76 (Earlier PG17 36)", num: 55, den: 150, tone: "default" },
                  { label: isVi ? "Holdout45 Lần đầu (Chưa tiếp xúc)" : "Original Holdout45 (1st Exposure)", num: 13, den: 45, tone: "warning" },
                ]}
              />
            </Panel>

            {/* Complete Grounded V2 Verdict & Split Matrix */}
            <Panel className="p-6 space-y-4">
              <div className="flex items-start justify-between gap-3 flex-wrap">
                <div>
                  <h2 className="text-base font-bold text-[var(--ink-primary)] m-0">
                    {isVi ? "Ma trận đối chiếu Grounded V2 (Splits & Verdicts) vs. VN80" : "Grounded V2 Splits & Verdicts Matrix vs. VN80"}
                  </h2>
                  <p className="text-xs text-[var(--ink-muted)] mt-1 m-0">
                    {isVi
                      ? "PostgreSQL 17 đạt 140/150 trên FinanceBench ở c3d3e76, tăng 19 câu so với fe8f2e4. Các câu hỏi đã được dùng trong quá trình phát triển. Điểm holdout lần đầu là 13/45."
                      : "PostgreSQL 17 passed 140/150 FinanceBench questions at c3d3e76, up 19 from fe8f2e4. All questions had been seen during development. The first-exposure holdout score was 13/45."}
                  </p>
                </div>
                <Badge tone="positive">PG17 Parity Restored (+19 in c3d3e76)</Badge>
              </div>
              <div className="w-full overflow-x-auto rounded-[8px] border border-[var(--border-default)]">
                <table className="w-full text-xs border-collapse">
                  <thead>
                    <tr className="bg-[var(--bg-subtle)] text-[10.5px] uppercase tracking-wider text-[var(--ink-secondary)] border-b border-[var(--border-strong)]">
                      <th className="py-2.5 px-3.5 text-left font-semibold">{isVi ? "Chỉ tiêu / Verdict" : "Metric / Verdict"}</th>
                      <th className="py-2.5 px-3.5 text-right font-semibold">SEC PG17 fe8f2e4</th>
                      <th className="py-2.5 px-3.5 text-right font-semibold">SEC Local fe8f2e4</th>
                      <th className="py-2.5 px-3.5 text-right font-semibold">SEC PG17 c3d3e76</th>
                      <th className="py-2.5 px-3.5 text-right font-semibold">VN80 PG17 fe8f2e4</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-default)]">
                    {GROUNDED_V2_MATRIX.map((r) => (
                      <tr key={r.metricEn} className={r.highlight ? "bg-[var(--brand-subtle)]/35 font-semibold" : "hover:bg-[var(--bg-hover)]"}>
                        <td className="py-2.5 px-3.5 text-[var(--ink-primary)]">{isVi ? r.metricVi : r.metricEn}</td>
                        <td className="py-2.5 px-3.5 text-right font-mono-code tabular-nums text-[var(--ink-secondary)]">{r.earlierPg17}</td>
                        <td className="py-2.5 px-3.5 text-right font-mono-code tabular-nums text-[var(--positive)]">{r.localFe8}</td>
                        <td className="py-2.5 px-3.5 text-right font-mono-code tabular-nums text-[var(--ink-primary)]">{r.pg17Sec}</td>
                        <td className="py-2.5 px-3.5 text-right font-mono-code tabular-nums text-[var(--positive)]">{r.pg17Vn}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <Panel className="p-5 space-y-3">
                <h3 className="text-base font-bold">FinanceBench SEC 150 Subscores (c3d3e76)</h3>
                <BenchmarkBarChart
                  dark={dark}
                  items={BENCHMARKS.financebench.subscores.map((s) => ({ label: isVi ? s.labelVi : s.labelEn, num: s.num, den: s.den, tone: "positive" }))}
                />
              </Panel>
              <Panel className="p-5 space-y-3">
                <h3 className="text-base font-bold">Vietnam VN80 Subscores (PG17 · fe8f2e4)</h3>
                <BenchmarkBarChart
                  dark={dark}
                  items={BENCHMARKS.vietnam.subscores.map((s) => ({ label: isVi ? s.labelVi : s.labelEn, num: s.num, den: s.den, tone: "positive" }))}
                />
              </Panel>
            </div>
          </div>
        )}

        {/* TAB 2: SEC150 & VN80 DETAILED SPLITS */}
        {tab === "suites" && (
          <div className="space-y-6">
            <Panel className="p-5 space-y-4">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div>
                  <h2 className="text-base font-bold m-0">FinanceBench U.S. SEC Suite (150 cases · Grounded V2 &amp; M6 Strict)</h2>
                  <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
                    {isVi ? "Chuyển đổi giữa 3 cấu hình chạy để so sánh từng cohort Dev60 / Val45 / Holdout45." : "Switch across all 3 evaluated backends to inspect Dev60, Val45, and Holdout45 splits."}
                  </p>
                </div>
                <SegmentedPill
                  ariaLabel={isVi ? "Chọn cấu hình SEC150" : "Select SEC150 backend"}
                  size="xs"
                  value={secBackend}
                  onChange={setSecBackend}
                  options={[
                    { value: "pg17", label: "PG17 c3d3e76 (140/150)" },
                    { value: "local", label: "Local fe8f2e4 (140/150)" },
                    { value: "earlier", label: "PG17 fe8f2e4 (121/150)" },
                  ]}
                />
              </div>
              <FinancialTable
                data={activeSecSplits}
                columns={secCols}
                caption={`FinanceBench SEC 150 — ${secBackend === "pg17" ? "PostgreSQL 17 Hybrid (c3d3e76)" : secBackend === "local" ? "Local Frozen Control (fe8f2e4)" : "PostgreSQL 17 Hybrid (fe8f2e4)"}`}
              />
            </Panel>

            <Panel className="p-5 space-y-4">
              <div>
                <h2 className="text-base font-bold m-0">Vietnam VAS Filing Suite — VN80 on PostgreSQL 17 (80 cases · Sealed Test30 Unopened)</h2>
                <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
                  {isVi ? "Chạy thực tế qua PostgresMetadataStore (vn_extraction_cache) · 0 lượt gọi LLM · 0 lỗi hồi quy." : "Executed live against PostgresMetadataStore (vn_extraction_cache) · 0 LLM calls · 0 regressions."}
                </p>
              </div>
              <FinancialTable data={BENCHMARKS.vietnam.splits} columns={vnCols} caption="Vietnam VAS VN80 on PostgreSQL 17 (fe8f2e4)" />
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                {[
                  { k: isVi ? "6 chiều nhận dạng VAS" : "6 VAS Dimensions", v: "66 / 66 (100%)", sub: isVi ? "Công ty · Chỉ tiêu · Kỳ · Tiền · Đơn vị · Phạm vi" : "Company · Metric · Period · Currency · Scale · Scope" },
                  { k: isVi ? "Tính toán & Toán hạng" : "Decimal Math & Operands", v: "24/24 · 10/10", sub: isVi ? "100% tính toán tất định & trích xuất toán hạng" : "100% deterministic math & explicit operand capture" },
                  { k: isVi ? "Theo loại câu hỏi" : "By Question Type", v: "100% Non-Numeric", sub: isVi ? "Ratio 11/11 · Compare 5/5 · Var 8/8 · Narr 2/2" : "Ratio 11/11 · Compare 5/5 · Var 8/8 · Narr 2/2" },
                  { k: isVi ? "An toàn & Cache PG17" : "Safety & PG17 Cache", v: "F1 1.00 · 111/111", sub: isVi ? "12/12 chặn bẫy · 0 từ chối nhầm · 100% cache hit" : "12/12 traps · 0 false abstain · 100% PG17 cache" },
                ].map((box) => (
                  <div key={box.k} className="p-3.5 rounded-[9px] border border-[var(--border-default)] bg-[var(--bg-subtle)]/65 space-y-1">
                    <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--brand-accent)]">{box.k}</div>
                    <div className="text-base font-bold font-mono-code tabular-nums text-[var(--ink-primary)]">{box.v}</div>
                    <div className="text-[11px] text-[var(--ink-muted)] leading-snug">{box.sub}</div>
                  </div>
                ))}
              </div>
            </Panel>
          </div>
        )}

        {/* TAB 3: CUSTOM RAGAS 4-METRIC (230/230), RETRIEVAL & RERANKING A/B */}
        {tab === "ragas" && (
          <div className="space-y-6">
            <Panel className="p-6 space-y-4">
              <div className="flex items-start justify-between gap-3 flex-wrap">
                <div>
                  <h2 className="text-base font-bold m-0">
                    {isVi ? "Đánh giá Custom RAG 4-Metric hiện hành (230/230 câu PG17 · mốc 55b8de9)" : "Current Custom RAG 4-Metric Evaluation (230/230 PG17 · commit 55b8de9)"}
                  </h2>
                  <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
                    {isVi
                      ? "Đo trên dự đoán PG17 SEC150 (c3d3e76) và VN80 (fe8f2e4) bằng Groq openai/gpt-oss-120b (medium): 798 cache hit + 107 gọi mới ($0,0815). Tách biệt hoàn toàn với bản fe8f2e4 trước đó bên dưới."
                      : "Evaluated on frozen PG17 predictions from SEC150 (c3d3e76) and VN80 (fe8f2e4) via Groq openai/gpt-oss-120b (medium): 798 cache hits + 107 fresh calls ($0.0815). Kept strictly separate from the historical fe8f2e4 run below."}
                  </p>
                </div>
                <Badge tone="positive">CP 96.25% · CR 94.80% · Faith 83.60% (218 rel.)</Badge>
              </div>

              <GroupedMetricChart
                dark={dark}
                ariaLabel="Current Custom RAG 4-Metric comparison (55b8de9) across SEC150 c3d3e76, VN80 fe8f2e4, and Combined 230"
                unitSuffix="%"
                max={100}
                height={275}
                categories={["Context Precision", "Context Recall", "Faithfulness", "Answer Relevancy"]}
                series={[
                  { name: "SEC150 PG17 (c3d3e76 · 150q)", values: [94.69, 94.87, 89.26, 70.16], tone: "sapphire" },
                  { name: "VN80 PG17 (fe8f2e4 · 80q)", values: [99.17, 94.69, 71.11, 20.15], tone: "warning" },
                  { name: "Combined (230q · 218 rel.)", values: [96.25, 94.8, 83.6, 54.56], tone: "positive" },
                ]}
              />

              <FinancialTable
                data={CURRENT_RAG_EVAL_55B8DE9}
                columns={currentRagCols}
                caption={isVi ? "Kết quả Custom RAG hiện hành (21/12/2026 · 55b8de9 · docs/scorecards/pg17-ablation-55b8de9.json)" : "Current Custom RAG Evaluation (21 Dec 2026 · 55b8de9 · docs/scorecards/pg17-ablation-55b8de9.json)"}
              />

              <div className="pt-2 space-y-2">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <h3 className="text-sm font-bold m-0 text-[var(--ink-secondary)]">
                    {isVi ? "Bản phân tách theo Cohort lịch sử (fe8f2e4 · 210/230 câu phát hành · $0,5275)" : "Historical Per-Cohort Breakdown (fe8f2e4 · 210/230 released · $0.5275)"}
                  </h3>
                  <Badge tone="neutral">Historical · fe8f2e4 (Not merged with c3d3e76)</Badge>
                </div>
                <FinancialTable
                  data={CUSTOM_RAGAS4_COHORTS}
                  columns={ragasCols}
                  caption={isVi ? "Lịch sử Custom RAGAS 4-Metric trên fe8f2e4 (giữ nguyên tách biệt với mốc 55b8de9)" : "Historical fe8f2e4 Custom RAGAS 4-Metric by Cohort (kept separate from 55b8de9)"}
                />
              </div>

              <div className="p-3.5 rounded-[9px] bg-[var(--bg-subtle)] border border-[var(--border-default)] text-xs text-[var(--ink-secondary)] flex items-start gap-2.5 leading-relaxed">
                <Info className="w-4 h-4 shrink-0 mt-0.5 text-[var(--brand-accent)]" />
                <span>
                  {isVi
                    ? "Ghi chú phương pháp Custom RAG (lấy cảm hứng từ RAGAS, tách biệt với bản pilot Official RAGAS 8 câu): Context Precision (96,25%) và Context Recall (94,80%) đo trên đủ 230 câu; Faithfulness (83,60%) đo trên 218 câu phát hành sau khi loại 17 nhận định không hợp lệ trên 3 câu (độ nhạy bỏ hẳn 3 câu = 83,72% trên 215 câu). Điểm Answer Relevancy tiếng Việt (20,15%) có thể chịu ảnh hưởng từ việc sử dụng mô hình embedding tối ưu cho tiếng Anh (all-MiniLM-L6-v2)."
                    : "Method note (custom RAGAS-inspired evaluator; separate from the 8-case official RAGAS pilot): Context Precision (96.25%) and Context Recall (94.80%) cover all 230 queries; Faithfulness (83.60%) averages across 218 released answers after excluding 17 invalid statement judgments across 3 answers (sensitivity check excluding those 3 answers = 83.72% on 215). Vietnamese Answer Relevancy (20.15%) may be affected by using an English-optimized embedding model (all-MiniLM-L6-v2); no controlled multilingual comparison has been run."}
                </span>
              </div>
            </Panel>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              {/* Ranked Retrieval Page-Level Table */}
              <Panel className="p-5 space-y-3.5">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <h3 className="text-base font-bold m-0">
                    {isVi ? "Truy xuất Xếp hạng cấp Trang (SEC150)" : "Page-Level Ranked Retrieval (SEC150)"}
                  </h3>
                  <Badge tone="neutral">c3d3e76: 41 ranked · 109 direct</Badge>
                </div>
                <p className="text-xs text-[var(--ink-secondary)] m-0 leading-relaxed">
                  {isVi
                    ? "Chỉ tính trên các câu có gọi tìm kiếm xếp hạng (tách biệt với 109/150 câu đi thẳng ở c3d3e76 và 97/150 ở fe8f2e4; tập con n=41 và n=53 khác nhau nên không so sánh trực tiếp tỷ lệ chênh lệch). Cấp chunk chưa có nhãn vàng. Trên VN80, 2/2 câu thuyết minh Tier-3 đạt hạng #1."
                    : "Measured strictly on queries invoking ranked retrieval (separate from 109/150 direct paths on c3d3e76 and 97/150 on fe8f2e4; the n=41 and n=53 subsets differ and are not apples-to-apples). Chunk-level retrieval is unmeasured. On VN80, 2/2 answerable Tier-3 narrative queries hit Rank #1."}
                </p>
                <div className="rounded-[8px] border border-[var(--border-default)] overflow-x-auto">
                  <table className="w-full text-xs border-collapse">
                    <thead>
                      <tr className="bg-[var(--bg-subtle)] text-[10.5px] uppercase text-[var(--ink-muted)] border-b border-[var(--border-default)]">
                        <th className="py-2 px-3 text-left font-semibold">Metric (Page)</th>
                        <th className="py-2 px-3 text-right font-semibold">PG17 c3d3e76 (n=41)</th>
                        <th className="py-2 px-3 text-right font-semibold">Local fe8 (n=41)</th>
                        <th className="py-2 px-3 text-right font-semibold">PG17 fe8f2e4 (n=53)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-default)]">
                      {RANKED_RETRIEVAL_COMPARISON.map((r) => (
                        <tr key={r.metric}>
                          <td className="py-2 px-3 font-medium text-[var(--ink-primary)]">{r.metric}</td>
                          <td className="py-2 px-3 text-right font-mono-code font-semibold text-[var(--positive)]">{r.c3d3Pg17}</td>
                          <td className="py-2 px-3 text-right font-mono-code text-[var(--ink-secondary)]">{r.localFe8}</td>
                          <td className="py-2 px-3 text-right font-mono-code text-[var(--ink-muted)]">{r.fe8Pg17}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>

              {/* Cross-Encoder Reranking A/B */}
              <Panel className="p-5 space-y-3.5">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <h3 className="text-base font-bold m-0">
                    {isVi ? "A/B Cross-Encoder Reranking (fe8f2e4 n=53 · 55b8de9 A1 n=41)" : "Cross-Encoder Reranking A/B (fe8f2e4 n=53 · 55b8de9 A1 n=41)"}
                  </h3>
                  <Badge tone="warning">0 Extra Passes · P95 1.01s → 2.24s</Badge>
                </div>
                <p className="text-xs text-[var(--ink-secondary)] m-0 leading-relaxed">
                  {isVi
                    ? "Biểu đồ dưới ghi nhận thực nghiệm CPU lịch sử trên tập fe8f2e4 (n=53, 894 cặp, +688 ms P50). Trong bản ablation 55b8de9 A1 (n=41, 756 cặp), Hit@5 tăng 4→6/41 và MRR@20 tăng 0,0803→0,0898 nhưng số câu đạt Grounded V2 vẫn giữ nguyên 140/150 trong khi P95 tăng từ 1,01 s lên 2,24 s — do đó reranker được giữ tắt mặc định."
                    : "The chart shows the historical fe8f2e4 CPU replay (n=53, 894 pairs, +688 ms P50). In the updated 55b8de9 A1 ablation (n=41, 756 pairs), Hit@5 rose 4→6/41 and MRR@20 rose 0.0803→0.0898, while Grounded V2 passes stayed unchanged at 140/150 and P95 latency rose from 1.01 s to 2.24 s — supporting keeping reranking disabled by default."}
                </p>
                <GroupedMetricChart
                  dark={dark}
                  ariaLabel="Cross-Encoder Reranking Before vs After on PG17 SEC150"
                  unitSuffix="%"
                  max={60}
                  height={255}
                  categories={RERANK_AB_COMPARISON.map((r) => r.metric)}
                  series={[
                    { name: isVi ? "Trước (PG17 Hybrid RRF)" : "Before (PG17 Hybrid RRF)", values: RERANK_AB_COMPARISON.map((r) => r.before), tone: "positive" },
                    { name: isVi ? "Sau (+MiniLM Rerank)" : "After (+MiniLM Rerank)", values: RERANK_AB_COMPARISON.map((r) => r.after), tone: "warning" },
                  ]}
                />
              </Panel>
            </div>
          </div>
        )}

        {/* TAB 4: SYSTEMS, PG17 DB LATENCY, LOAD & COST LEDGER */}
        {tab === "systems" && (
          <div className="space-y-6">
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
              <Panel className="lg:col-span-7 p-6 space-y-3">
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <h2 className="text-base font-bold m-0">
                    {isVi ? "Độ trễ truy vấn PostgreSQL 17.12 (P50 vs P95 · ms)" : "PostgreSQL 17.12 Query Latency (P50 vs P95 · ms)"}
                  </h2>
                  <Badge tone="brand">242 Filings · 33,080 Chunks · 29,521 Vectors</Badge>
                </div>
                <GroupedMetricChart
                  dark={dark}
                  horizontal
                  ariaLabel="PostgreSQL 17 DB query latency P50 vs P95 in milliseconds"
                  unitSuffix=" ms"
                  height={310}
                  categories={PG17_DB_BENCHMARKS.map((d) => (isVi ? d.labelVi : d.labelEn))}
                  series={[
                    { name: "P50 (ms)", values: PG17_DB_BENCHMARKS.map((d) => d.p50), tone: "positive" },
                    { name: "P95 (ms)", values: PG17_DB_BENCHMARKS.map((d) => d.p95), tone: "sapphire" },
                  ]}
                />
              </Panel>

              <Panel className="lg:col-span-5 p-6 space-y-4">
                <h2 className="text-base font-bold m-0 flex items-center gap-2">
                  <Cpu className="w-4 h-4 text-[var(--brand-accent)]" />
                  {isVi ? "Profiler Hệ thống & Tải FastAPI + PG17" : "System Profiler & FastAPI + PG17 Load"}
                </h2>
                <div className="grid grid-cols-2 gap-3">
                  {[
                    { k: "Peak RAM (SEC PG17 c3d3)", v: "3,162.1 MB", sub: "3.09 GiB · CPU 79.6% (1c)" },
                    { k: "Peak RAM (VN80 PG17)", v: "555.5 MB", sub: "FastAPI load: 203.9 MB" },
                    { k: "FastAPI PG17 (c=1)", v: "35.65 QPS", sub: "P50 29.5 ms · Docker 56.6 QPS" },
                    { k: isVi ? "Kiểm định / Sinh LLM (c3d3)" : "Verify / Gen P50 (c3d3)", v: "10.2ms / 2.63s", sub: "claim_verifier vs Groq API (n=7)" },
                  ].map((s) => (
                    <div key={s.k} className="p-3.5 rounded-[9px] bg-[var(--bg-subtle)]/75 border border-[var(--border-default)] space-y-1">
                      <div className="text-[11px] text-[var(--ink-muted)] font-medium">{s.k}</div>
                      <div className="text-base font-bold font-mono-code tabular-nums text-[var(--ink-primary)]">{s.v}</div>
                      <div className="text-[10.5px] text-[var(--ink-muted)]">{s.sub}</div>
                    </div>
                  ))}
                </div>
                <div className="p-3.5 rounded-[9px] bg-[var(--warning-bg)] border border-[var(--warning-border)] text-xs text-[var(--warning)] leading-relaxed">
                  <strong>{isVi ? "Khả năng đồng thời (Concurrency):" : "Concurrent Request Capacity:"}</strong>{" "}
                  {isVi
                    ? "Bản cá nhân 1-worker (LocalResearchServer) cố tình khóa đơn luồng self.research_lock trên /api/research (max=1, trả 409 khi trùng c≥4) + bộ giới hạn 60 RPM. Phục vụ đa người dùng cần chạy Enterprise Pilot đa worker (đã kiểm thử M14: 20 VUs · 2.400/2.400 đạt 100%)."
                    : "Single-worker LocalResearchServer intentionally enforces a non-blocking single-flight self.research_lock on /api/research (max=1, returning 409 at c>=4) + default 60 RPM limiter. Multi-user concurrency uses the multi-worker Enterprise Pilot (M14 verified 20 VUs · 2,400/2,400)."}
                </div>
              </Panel>
            </div>

            <FinancialTable
              data={BENCHMARKS.latencyAndCost}
              columns={latCols}
              caption={isVi ? "Độ trễ thực đo & chi phí mô hình mỗi câu hỏi (chưa gồm hạ tầng cloud)" : "Measured per-question latency & model cost (excluding cloud infrastructure)"}
            />

            <FinancialTable
              data={COST_LEDGER_ROWS}
              columns={costCols}
              caption={isVi ? "Sổ cái chi phí API Groq tách biệt rõ Suy luận (SEC c3d3e76 $0,0330 + VN80 $0,00) với Đánh giá giám khảo ($0,0815 rerun 55b8de9 · $0,5275 fe8f2e4)" : "Groq API Cost Ledger strictly separating Inference (SEC c3d3e76 $0.0330 + VN80 $0.00) from Evaluation Judges ($0.0815 rerun 55b8de9 · $0.5275 fe8f2e4)"}
            />
          </div>
        )}

        {/* TAB 5: SEARCHABLE & FILTERABLE CONSOLIDATED METRICS + LIMITATIONS */}
        {tab === "all121" && (
          <div className="space-y-5">
            <Panel className="p-5 space-y-4">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div>
                  <h2 className="text-base font-bold m-0">
                    {isVi
                      ? `Bảng tổng hợp ${COVERAGE_SUMMARY.totalMetrics} chỉ số độc lập qua 10 nhóm (c3d3e76 / fe8f2e4 / 55b8de9)`
                      : `Consolidated ${COVERAGE_SUMMARY.totalMetrics}-Metric Scorecard across 10 Categories (c3d3e76 / fe8f2e4 / 55b8de9)`}
                  </h2>
                  <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
                    {isVi
                      ? `Đang hiển thị ${filtered121.length} / ${COVERAGE_SUMMARY.totalMetrics} chỉ số. Lọc theo nhóm, trạng thái hoặc tìm kiếm theo từ khóa.`
                      : `Showing ${filtered121.length} / ${COVERAGE_SUMMARY.totalMetrics} distinct metrics. Filter by category, measurement status, or search by keyword.`}
                  </p>
                </div>
                <div className="flex items-center gap-1.5 flex-wrap">
                  {(["ALL", "MEASURED", "OFFLINE", "UNMEASURED", "NA"] as const).map((st) => (
                    <button
                      key={st}
                      type="button"
                      onClick={() => setStatusFilter(st)}
                      className={`px-2.5 py-1 rounded-[7px] text-[11.5px] font-semibold border cursor-pointer transition-colors ${
                        statusFilter === st
                          ? "bg-[var(--btn-primary-bg)] text-white border-transparent"
                          : "bg-[var(--bg-surface)] text-[var(--ink-secondary)] border-[var(--border-default)] hover:border-[var(--brand-accent)]"
                      }`}
                    >
                      {st === "ALL" ? (isVi ? "Mọi trạng thái" : "All Statuses") : st}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex items-center gap-1.5 flex-wrap">
                <button
                  type="button"
                  onClick={() => setCatFilter("all")}
                  className={`px-2.5 py-1 rounded-full text-xs font-semibold border cursor-pointer transition-colors ${
                    catFilter === "all"
                      ? "bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)] border-[var(--brand-subtle-border)]"
                      : "bg-transparent text-[var(--ink-secondary)] border-[var(--border-default)] hover:border-[var(--brand-accent)]"
                  }`}
                >
                  {isVi ? `Tất cả (${COVERAGE_SUMMARY.totalMetrics})` : `All (${COVERAGE_SUMMARY.totalMetrics})`}
                </button>
                {METRIC_CATEGORIES.map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => setCatFilter(c.id)}
                    className={`px-2.5 py-1 rounded-full text-xs font-medium border cursor-pointer transition-colors ${
                      catFilter === c.id
                        ? "bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)] border-[var(--brand-subtle-border)] font-semibold"
                        : "bg-transparent text-[var(--ink-secondary)] border-[var(--border-default)] hover:border-[var(--brand-accent)]"
                    }`}
                  >
                    {isVi ? c.labelVi : `${c.num}. ${c.labelEn}`} ({c.count})
                  </button>
                ))}
              </div>

              <FinancialTable
                data={filtered121}
                columns={all121Cols}
                searchable
                searchPlaceholder={isVi ? "Tìm theo tên metric, PG17, RAGAS, MRR, latency…" : "Filter by metric name, PG17, RAGAS, MRR, latency…"}
                caption={isVi ? `${COVERAGE_SUMMARY.totalMetrics} chỉ số độc lập — tách biệt rõ PG17 c3d3e76, bản lịch sử fe8f2e4 và VN80` : `All ${COVERAGE_SUMMARY.totalMetrics} Distinct Metrics — Separating PG17 c3d3e76, Historical fe8f2e4, and VN80`}
              />
            </Panel>

            <Panel className="p-5 space-y-3">
              <h3 className="text-base font-bold flex items-center gap-2 m-0">
                <Info className="w-4 h-4 text-[var(--warning)]" />
                {isVi
                  ? `Công khai ${COVERAGE_SUMMARY.combinedUnmeasured} chỉ số chưa đo & Giới hạn đánh giá`
                  : `Disclosure of ${COVERAGE_SUMMARY.combinedUnmeasured} Unmeasured Metrics & Evaluation Limitations`}
              </h3>
              <ul className="space-y-2 text-xs text-[var(--ink-secondary)] list-disc pl-4 m-0 leading-relaxed">
                <li>{isVi ? "Lịch sử khắc phục chênh lệch SEC150 trên PostgreSQL 17: bản fe8f2e4 đạt 121/150 (thiếu 19 câu so với bản tệp 140/150, chủ yếu ở Dev60); bản c3d3e76 đã bổ sung ứng viên bảng vật lý và khôi phục đầy đủ 140/150 (93,33%), giảm gọi Groq từ 46 xuống 7 và P95 từ 13,34 s xuống 1,01 s." : "Historical SEC150 PG17 parity recovery: the earlier fe8f2e4 PG17 baseline passed 121/150 (-19 vs. file-backed 140/150, mostly Dev60); c3d3e76 restored physical statement candidates and recovered all 19 passes to reach 140/150 (93.33%), cutting Groq calls from 46 to 7 and P95 latency from 13.34 s to 1.01 s."}</li>
                <li>{isVi ? `${COVERAGE_SUMMARY.combinedUnmeasured} chỉ số chưa đo trên cả hai bộ: Unsupported Claim Rate cấp claim độc lập, Formula Selection ID, Hallucination Rate cấp claim độc lập, Tool Execution Success booleans, Routing Accuracy, Tool Selection Accuracy, Unnecessary Tool Call Rate, TTFT streaming, Chi phí hạ tầng cloud, và 4 chỉ số Official RAGAS (Context Entity Recall, Answer Correctness LLM, Noise Sensitivity, Response Groundedness — mới chạy pilot 8 câu).` : `${COVERAGE_SUMMARY.combinedUnmeasured} metrics remain unmeasured across both suites: independent claim-level Unsupported Claim Rate, Formula Selection ID, independent claim-level Hallucination Rate, per-tool execution booleans, Routing Accuracy, Tool Selection Accuracy, Unnecessary Tool Call Rate, streaming TTFT, cloud infrastructure cost, and 4 Official-RAGAS-only metrics (Context Entity Recall, LLM Answer Correctness, Noise Sensitivity, Response Groundedness — 8-case pilot only).`}</li>
                <li>{isVi ? "Lưu ý về đánh giá RAG trên VN80: điểm Answer Relevancy tiếng Việt (20,15%) có thể chịu ảnh hưởng từ việc sử dụng mô hình embedding tối ưu cho tiếng Anh (all-MiniLM-L6-v2); Faithfulness (71,11%) có thể chịu ảnh hưởng khi metadata hồ sơ nằm ngoài đoạn trích bảng 1 dòng." : "VN80 Custom RAG considerations: Vietnamese Answer Relevancy (20.15%) may be affected by using an English-optimized embedding model (all-MiniLM-L6-v2); Faithfulness (71.11%) can be penalized when verified filing-registry metadata sits outside a 1-line table snippet."}</li>
                <li>{isVi ? "Hậu tinh chỉnh & Sealed Test30: SEC150 là kết quả hậu tinh chỉnh trên 150 câu công khai đã từng tiếp xúc (điểm Holdout45 lần đầu 13/45 = 28,9% luôn công bố song song). VN80 gồm 50 câu dev và 30 câu validation đã tiếp xúc trước; tập kiểm định kín Sealed Test30 chưa từng được mở." : "Post-tuning & Sealed Test30: SEC150 reflects post-tuning across 150 previously seen public questions (first-exposure Holdout45 = 13/45 = 28.9% is preserved alongside). VN80 covers 50 dev and 30 previously exposed validation cases; Vietnam Sealed Test30 remains unopened."}</li>
              </ul>
            </Panel>
          </div>
        )}

        {/* TAB 6: TIMELINE */}
        {tab === "timeline" && (
          <FinancialTable data={BENCHMARKS.timeline} columns={tlCols} caption={isVi ? "Tiến độ độ chính xác qua các phiên bản đến c3d3e76 / fe8f2e4 PostgreSQL 17" : "Evaluation progression across releases through c3d3e76 / fe8f2e4 PostgreSQL 17"} />
        )}
      </AnimatedSwap>
    </div>
  );
}
