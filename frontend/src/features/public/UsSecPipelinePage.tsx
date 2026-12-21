import { useState } from "react";
import { LayoutGroup } from "motion/react";
import { ArrowRight } from "lucide-react";
import { type Lang, tr } from "@/lib/i18n";
import { Badge, Button, Panel } from "@/components/ui/primitives";
import { AnimatedSwap, SegmentedPill, SelectableBox, SelectionDot } from "@/components/ArcMotion";

/* =========================== US SEC PIPELINE =========================== */
export function UsSecPipelinePage({ lang, onTryQuestion }: { lang: Lang; onTryQuestion: (q: string, sourceMode?: string) => void }) {
  const isVi = lang === "vi";
  const [flowMode, setFlowMode] = useState<"fast" | "research" | "live">("fast");
  const [step, setStep] = useState(0);

  const flows = {
    fast: {
      titleEn: "FAST Path · P&G FY2026 Total Assets (24.6 ms · 0 searches)",
      titleVi: "Luồng nhanh FAST · Tổng tài sản P&G FY2026 (24,6 ms · 0 tìm kiếm)",
      tryQ: "What were The Procter & Gamble Company's total assets in FY2026?",
      mode: "frozen",
      steps: [
        { t: isVi ? "1. Định tuyến ComplexityRouter" : "1. ComplexityRouter", body: "Query: 'P&G FY2026 total assets' -> single issuer + single period -> route=FAST (budget: 4 steps, 2 retr, 1 model)." },
        { t: isVi ? "2. Nút direct_sources (0 tìm kiếm)" : "2. direct_sources (0 searches)", body: "Reads SEC Company Facts (us-gaap:Assets, end=2026-06-30, accession 0000080424-26-000103) + consolidated balance sheet table. Ranked search skipped (0 calls, 0.0 ms)." },
        { t: isVi ? "3. Kiểm tra độ phủ & đơn vị" : "3. Coverage & unit lock", body: "evidence_analyst confirms entity=PG, period=FY2026, unit=USD, value=126,521,000,000. 0 missing operands." },
        { t: isVi ? "4. Tổng hợp tất định (0 LLM)" : "4. Deterministic render (0 LLM)", body: "report_writer emits: 'The Procter & Gamble Company reported total assets of USD 126,521,000,000 for FY2026. [Source 2]'" },
        { t: isVi ? "5. Cổng kiểm định VERIFIED" : "5. Claim Verifier VERIFIED", body: "Wall time: 24.62 ms · 0 ranked searches · 0 LLM calls · Clicking [Source 2] opens the XBRL provenance & PDF page." },
      ],
    },
    research: {
      titleEn: "RESEARCH Path · Cisco Segments & Sign-Normalized FCF",
      titleVi: "Luồng RESEARCH · Phân khúc Cisco & FCF chuẩn hóa dấu",
      tryQ: "What geographic segments does Cisco Systems, Inc. disclose in its FY2026 10-K?",
      mode: "frozen",
      steps: [
        { t: isVi ? "1. Fan-out song song LangGraph Send" : "1. LangGraph Send fan-out", body: "Supervisor groups normalized queries by filing scope and dispatches parallel_filing_worker (up to 3 simultaneous workers)." },
        { t: isVi ? "2. Gộp theo thứ tự khóa" : "2. Deterministic sorted merge", body: "structured_data_worker merges worker snapshots in sorted assignment order and drops conflicting chunk writes." },
        { t: isVi ? "3. Bù bảng thiếu -> Thuyết minh" : "3. Table miss -> Filing passage", body: "For Cisco geographic segments, table_worker finds no matching table; filing worker evidence on PDF page 80 supplies Americas, EMEA, APJC." },
        { t: isVi ? "4. Chuẩn hóa dấu Decimal (FCF)" : "4. Decimal sign normalization", body: "For Cisco FY2026 FCF (p.78): operating_cash_flow (14,177) − abs(Acquisition of property & equipment −1,410) = USD 12,767 million." },
        { t: isVi ? "5. So sánh chính sách truy xuất" : "5. Policy replay invariance", body: "Switching statement (178.5ms) -> hybrid_statement_rerank (1,400.3ms) changed 14 page ranks, while the verified answer on p.80 remained identical." },
      ],
    },
    live: {
      titleEn: "Live SEC · Point-in-Time EDGAR Freshness & 8-K Guard",
      titleVi: "Live SEC · Tự kéo EDGAR theo ngày chốt & Chặn 8-K",
      tryQ: "What were Cisco Systems, Inc.'s total assets in FY2026?",
      mode: "frozen",
      steps: [
        { t: isVi ? "1. Giải mã mã CP -> CIK EDGAR" : "1. Resolve ticker -> SEC CIK", body: "LiveSecService resolves CSCO -> CIK 0000858877, downloads EDGAR submissions & historical filings.files pagination (<=2 req/s)." },
        { t: isVi ? "2. Lọc cứng filed_date <= cutoff" : "2. Enforce filed_date <= cutoff", body: "At cutoff 2026-09-02 -> selects 10-K (filed Sep 2). At cutoff 2026-11-24 -> automatically discovers 10-Q (filed Nov 17)." },
        { t: isVi ? "3. Khóa ô HTML / XBRL & SHA-256" : "3. HTML/XBRL bind & SHA-256", body: "Stores official bytes in .local/filingscope/live-sec/ SourceCache: $129,637M (Sep 2 10-K) vs $129,458M (Nov 17 10-Q)." },
        { t: isVi ? "4. Chặn nhìn trước 8-K PepsiCo" : "4. PepsiCo 8-K look-ahead guard", body: "PepsiCo's May 30, 2023 8-K (+$400M credit agreement) verifies at cutoff 2026-11-24 and cleanly ABSTAINs at cutoff 2023-05-26." },
        { t: isVi ? "5. Đồng nhất UI = CLI = MCP" : "5. Byte-level UI = CLI = MCP parity", body: "Web /api/research, CLI, and all stdio MCP tools resolve the exact same accession, figure, and SHA-256 evidence_fingerprint." },
      ],
    },
  };

  const curFlow = flows[flowMode];
  const curStep = curFlow.steps[step] || curFlow.steps[0];

  return (
    <div className="max-w-[1280px] mx-auto px-6 pt-10 space-y-8">
      <div className="max-w-[780px] space-y-2.5">
        <Badge tone="brand">U.S. SEC · EDGAR · XBRL · PostgreSQL 17 Hybrid</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navUsSec")}</h1>
        <p className="text-[15px] text-[var(--ink-secondary)] leading-relaxed">
          {isVi
            ? "Cách FiSco kết hợp gói SEC đóng băng (LangGraph + PostgreSQL 17 pgvector HNSW/GIN), Live EDGAR theo ngày công bố (10-K, 10-Q, 8-K và bản sửa đổi /A) và động cơ Python Decimal để trả lời chính xác chuẩn US-GAAP."
            : "How FiSco combines the pinned SEC bundle (LangGraph + PostgreSQL 17 pgvector HNSW/GIN), point-in-time Live EDGAR discovery (10-K, 10-Q, 8-K & /A amendments), and Python Decimal calculation trees for auditable US-GAAP research."}
        </p>
      </div>

      {/* 4 SEC Filing & Fact Pillars */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          { doc: "Form 10-K", scope: isVi ? "Báo cáo thường niên" : "Annual report", use: isVi ? "Bảng CĐKT, KQKD, LCTT, thuyết minh phân khúc địa lý, nợ vay & rủi ro." : "Full statements, geographic segment notes, debt schedules, and risk factors." },
          { doc: "Form 10-Q", scope: isVi ? "Báo cáo quý" : "Quarterly report", use: isVi ? "Cập nhật số liệu mới nhất theo cutoff, tách riêng quý độc lập vs lũy kế YTD." : "Fresh quarterly balances under cutoff, standalone quarter vs. YTD derivation." },
          { doc: "Form 8-K & /A", scope: isVi ? "Sự kiện trọng yếu & Sửa đổi" : "Current reports & Amendments", use: isVi ? "Phát hiện hạn mức tín dụng, M&A (Item 8.01) và bản điều chỉnh restatement /A." : "Captures material events (e.g., PepsiCo Item 8.01 credit lines) & /A restatements." },
          { doc: "XBRL Company Facts", scope: isVi ? "Dữ liệu có cấu trúc" : "Structured GAAP tags", use: isVi ? "Tra cứu tức thì thẻ us-gaap:* (như Assets) kèm ngày nộp & ô HTML đối chiếu." : "Instant us-gaap:* lookup (e.g., Assets) paired with filing date & HTML cell locators." },
        ].map((item) => (
          <Panel key={item.doc} className="p-5 space-y-2">
            <div className="font-mono-code text-xs font-bold text-[var(--brand-accent)]">{item.doc}</div>
            <h2 className="text-base font-bold">{item.scope}</h2>
            <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">{item.use}</p>
          </Panel>
        ))}
      </div>

      {/* Interactive 3-Flow, 5-Step Walkthrough */}
      <Panel className="p-6 space-y-5">
        <div className="flex items-center justify-between flex-wrap gap-3">
          <div className="space-y-1">
            <h2 className="text-lg font-bold">{isVi ? "Mô phỏng từng bước 3 luồng thực thi US SEC" : "Interactive Walkthrough of 3 U.S. SEC Execution Paths"}</h2>
            <p className="text-xs text-[var(--ink-muted)] m-0">{isVi ? curFlow.titleVi : curFlow.titleEn}</p>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <SegmentedPill
              ariaLabel={isVi ? "Chọn luồng US SEC" : "Select US SEC path"}
              size="xs"
              value={flowMode}
              onChange={(m) => { setFlowMode(m); setStep(0); }}
              options={[
                { value: "fast", label: "FAST (24.6ms)" },
                { value: "research", label: "RESEARCH + FCF" },
                { value: "live", label: "Live SEC Cutoff" },
              ]}
            />
            <Button variant="primary" size="sm" onClick={() => onTryQuestion(curFlow.tryQ, curFlow.mode)}>
              {isVi ? "Chạy thật trong Workspace" : "Run live in Workspace"} <ArrowRight className="w-3.5 h-3.5" />
            </Button>
          </div>
        </div>

        <LayoutGroup id="us-sec-steps">
          <div role="radiogroup" aria-label="US SEC steps" className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5">
            {curFlow.steps.map((w, i) => {
              const active = step === i;
              return (
                <SelectableBox
                  key={w.t}
                  selected={active}
                  onSelect={() => setStep(i)}
                  ringId="us-sec-step-ring"
                  className="p-3.5"
                >
                  <div className="flex items-center justify-between gap-2 mb-1">
                    <span className="font-mono-code text-[11px] font-bold text-[var(--brand-accent)]">0{i + 1}</span>
                    <SelectionDot selected={active} />
                  </div>
                  <div className="text-xs font-semibold text-[var(--ink-primary)] leading-snug">{w.t.replace(/^\d+\.\s*/, "")}</div>
                </SelectableBox>
              );
            })}
          </div>
        </LayoutGroup>

        <AnimatedSwap swapKey={`${flowMode}-${step}`} direction="y">
          <div className="p-4 rounded-[9px] bg-[var(--bg-subtle)] border border-[var(--border-default)] font-mono-code text-xs leading-relaxed text-[var(--ink-primary)]">
            {curStep.body}
          </div>
        </AnimatedSwap>
      </Panel>

      {/* Recorded Policy Replay & Live Cutoff Comparison Tables */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <Panel className="p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-base font-bold">{isVi ? "So sánh chính sách truy xuất (Cisco Segments)" : "Retrieval Policy Replay (Cisco Segments)"}</h3>
            <Badge tone="positive">14 Rank Deltas · Same Answer</Badge>
          </div>
          <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">
            {isVi
              ? "Thử nghiệm song song trên cùng gói hồ sơ P&G & Cisco FY2026: bật thêm FTS5 + MiniLM reranking làm đổi 14 vị trí trang nhưng cổng kiểm định vẫn giữ nguyên kết quả VERIFIED tại trang 80."
              : "Sequential replay on the pinned FY2026 bundle: enabling FTS5 + MiniLM reranking shifted 14 page ranks and raised wall time 7.8×, while the verified answer citing PDF page 80 stayed identical."}
          </p>
          <div className="rounded-[8px] border border-[var(--border-default)] overflow-hidden">
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="bg-[var(--bg-subtle)] text-[10.5px] uppercase text-[var(--ink-muted)] border-b border-[var(--border-default)]">
                  <th className="py-2 px-3 text-left font-semibold">{isVi ? "Chính sách" : "Policy"}</th>
                  <th className="py-2 px-3 text-right font-semibold">{isVi ? "Truy xuất" : "Retrieval"}</th>
                  <th className="py-2 px-3 text-right font-semibold">{isVi ? "Tổng thời gian" : "Wall Time"}</th>
                  <th className="py-2 px-3 text-right font-semibold">Top-3</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-default)]">
                <tr>
                  <td className="py-2 px-3 font-mono-code font-semibold">statement (baseline)</td>
                  <td className="py-2 px-3 text-right tabular-nums">146.9 ms</td>
                  <td className="py-2 px-3 text-right tabular-nums font-semibold text-[var(--positive)]">178.5 ms</td>
                  <td className="py-2 px-3 text-right font-mono-code text-[var(--ink-muted)]">p.56, p.50, p.58</td>
                </tr>
                <tr>
                  <td className="py-2 px-3 font-mono-code font-semibold">hybrid_statement_rerank</td>
                  <td className="py-2 px-3 text-right tabular-nums">1,368.2 ms</td>
                  <td className="py-2 px-3 text-right tabular-nums">1,400.3 ms</td>
                  <td className="py-2 px-3 text-right font-mono-code text-[var(--ink-muted)]">p.6, p.115, p.56</td>
                </tr>
              </tbody>
            </table>
          </div>
        </Panel>

        <Panel className="p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-base font-bold">{isVi ? "Kiểm chứng mốc ngày công bố (Live SEC)" : "Point-in-Time Live SEC Freshness Replay"}</h3>
            <Badge tone="brand">Zero Look-Ahead</Badge>
          </div>
          <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">
            {isVi
              ? "Bản ghi trực tiếp từ SEC EDGAR cho thấy việc thay đổi mốc knowledge_as_of chọn đúng hồ sơ hợp lệ tại từng thời điểm mà không làm hỏng kho đóng băng."
              : "Direct EDGAR replay proving that shifting knowledge_as_of switches eligible accessions accurately and blocks later filings without mutating the frozen bundle."}
          </p>
          <div className="rounded-[8px] border border-[var(--border-default)] overflow-hidden">
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="bg-[var(--bg-subtle)] text-[10.5px] uppercase text-[var(--ink-muted)] border-b border-[var(--border-default)]">
                  <th className="py-2 px-3 text-left font-semibold">{isVi ? "Trường hợp & Cutoff" : "Case & Cutoff"}</th>
                  <th className="py-2 px-3 text-left font-semibold">{isVi ? "Hồ sơ chọn" : "Filing"}</th>
                  <th className="py-2 px-3 text-right font-semibold">{isVi ? "Kết quả" : "Outcome"}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-default)]">
                <tr>
                  <td className="py-2 px-3 font-medium">Cisco · 2026-09-02</td>
                  <td className="py-2 px-3 font-mono-code text-[var(--ink-muted)]">10-K (Sep 2)</td>
                  <td className="py-2 px-3 text-right tabular-nums font-semibold">$129,637M</td>
                </tr>
                <tr>
                  <td className="py-2 px-3 font-medium">Cisco · 2026-11-24</td>
                  <td className="py-2 px-3 font-mono-code text-[var(--ink-muted)]">10-Q (Nov 17)</td>
                  <td className="py-2 px-3 text-right tabular-nums font-semibold text-[var(--positive)]">$129,458M</td>
                </tr>
                <tr>
                  <td className="py-2 px-3 font-medium">PepsiCo · 2023-05-26</td>
                  <td className="py-2 px-3 font-mono-code text-[var(--ink-muted)]">8-K filed May 30</td>
                  <td className="py-2 px-3 text-right font-mono-code font-semibold text-[var(--warning)]">ABSTAIN (blocked)</td>
                </tr>
              </tbody>
            </table>
          </div>
        </Panel>
      </div>
    </div>
  );
}
