import { useEffect, useState } from "react";
import {
  BarChart3,
  Download,
  AlertTriangle,
  Info,
  Loader2,
} from "lucide-react";
import { Api, type WorkspaceInfo } from "@/lib/api";
import { type Lang, tr } from "@/lib/i18n";
import { humanizeCode } from "@/lib/utils";
import {
  Badge,
  Button,
  Input,
  Panel,
  Select,
} from "@/components/ui/primitives";
import { GlidingTabBar, SegmentedPill } from "@/components/ArcMotion";
import { DispositionBadge } from "../WorkspaceResearch";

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
