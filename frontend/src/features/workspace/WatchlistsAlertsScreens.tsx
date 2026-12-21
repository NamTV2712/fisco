import { latestFiling, annualYears, vnReportQuestion } from "@/lib/issuers";
import { useState } from "react";
import { type ColumnDef } from "@tanstack/react-table";
import { Search, Trash2, Plus, Loader2 } from "lucide-react";
import { Api, type VnTop50Company, type WorkspaceInfo } from "@/lib/api";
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
import { type WatchlistEntry } from "./shared";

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
