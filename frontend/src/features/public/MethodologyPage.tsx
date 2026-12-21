import { useState } from "react";
import { LayoutGroup } from "motion/react";
import { Calculator, Lock } from "lucide-react";
import { DISPOSITION_GUIDE } from "@/data/content";
import { type Lang, tr } from "@/lib/i18n";
import { Badge, Panel } from "@/components/ui/primitives";
import { AnimatedSwap, SelectableBox, SelectionDot } from "@/components/ArcMotion";

/* =========================== METHODOLOGY PAGE =========================== */
export function MethodologyPage({ lang }: { lang: Lang }) {
  const isVi = lang === "vi";
  type SimKey = "missing" | "unit" | "sign" | "scope" | "merge" | "recheck";
  const [simCase, setSimCase] = useState<SimKey>("sign");

  const cases: Record<
    SimKey,
    {
      index: string;
      label: string;
      tag: string;
      before: string;
      after: string;
      mechanism: string;
    }
  > = {
    sign: {
      index: "01",
      label: isVi ? "Sai dấu dòng tiền CapEx (Cisco FCF)" : "Cash flow CapEx sign convention (Cisco FCF)",
      tag: "Decimal Sign Lock",
      before: "OCF = $14,177M, Acquisition of property & equipment = $(1,410)M -> naive subtraction 14,177 − (−1,410) inflates FCF to $15,587M.",
      after: "FiSco Operation Engine: operating_cash_flow − abs(capital_expenditures) -> 14,177 − 1,410 = USD 12,767 million [CSCO p.78 · VERIFIED].",
      mechanism: "src/runtime/financial_operation_engine.py",
    },
    missing: {
      index: "02",
      label: isVi ? "Thiếu toán hạng bắt buộc (EBITDA)" : "Missing required operand (EBITDA)",
      tag: "Fail-Closed ABSTAIN",
      before: "Operating Income = FOUND, Revenue = FOUND, Cash-Flow D&A = MISSING -> unchecked LLM guesses ~$21,000M from memory.",
      after: "FiSco Release Policy: ABSTAIN · missing_required_operand (depreciation_and_amortization not established in scope) -> 0 fabricated figures.",
      mechanism: "src/decision/evidence_coverage.py · src/verification/response_policy.py",
    },
    unit: {
      index: "03",
      label: isVi ? "Lệch đơn vị & Quy đổi thang đo" : "Unit & scale mismatch (Millions vs Billions)",
      tag: "Base-Unit Lock",
      before: "Revenue reported in USD billions (12.5) and Operating Income in millions (2,250) -> unaligned division outputs 18,000%.",
      after: "FiSco Unit Lock: Converts every operand to canonical base currency & scale before Python Decimal division -> 18.00% exact.",
      mechanism: "src/runtime/financial_operation_engine.py",
    },
    scope: {
      index: "04",
      label: isVi ? "Xung đột phạm vi & Loại trừ FX" : "Scope collision & FX-exclusion traps",
      tag: "Policy Hard Reject",
      before: "P&G 'sales excluding FX' answered with unadjusted GAAP sales; or Vietnam Parent-only figure substituted for Consolidated.",
      after: "ComplexityRouter exits early with UNSUPPORTED (0 retrieval calls) on unsupported FX exclusions; Candidate Policy hard-rejects scope mismatches even with high vector score.",
      mechanism: "src/agent/complexity_router.py · src/policy/",
    },
    merge: {
      index: "05",
      label: isVi ? "Xung đột giữa các worker song song" : "Concurrent worker payload conflict",
      tag: "Order-Independent Merge",
      before: "Parallel agents racing on the same chunk ID overwrite each other unpredictably depending on completion timing.",
      after: "EvidenceLedger reducer groups receipts by assignment ID, merges in deterministic sorted order, and excludes workers that disagree on chunk identity or text.",
      mechanism: "src/ledger/evidence_ledger.py · src/agent/specialist_graph.py",
    },
    recheck: {
      index: "06",
      label: isVi ? "Kiểm định từng câu & Restatement /A" : "Single-sentence audit & 10-K/A restatements",
      tag: "Claim Verifier + Diff",
      before: "Qualitative claim blends keywords scattered across unrelated paragraphs, or a 10-K/A restatement silently overwrites an approved memo.",
      after: "AtomicClaimVerifier requires qualitative support within ONE cited sentence and allows <=1 budgeted math recheck (0 extra calls). Restatement workflow preserves prior approved memos and creates a 2-source diff draft.",
      mechanism: "src/verification/claim_verifier.py · m40 restatement workflow",
    },
  };

  const activeCase = cases[simCase];

  return (
    <div className="max-w-[1280px] mx-auto px-6 pt-10 space-y-8">
      <div className="max-w-[780px] space-y-2.5">
        <Badge tone="brand">{tr(lang, "navMethodology")}</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">
          {isVi ? "Tính toán tất định, Giải quyết xung đột & Cổng Kiểm chứng Đóng" : "Deterministic Financial Reasoning, Conflict Resolution & Fail-Closed Verification"}
        </h1>
        <p className="text-[15px] text-[var(--ink-secondary)] leading-relaxed">
          {isVi
            ? "Mô hình ngôn ngữ không được phép tự làm số học hay tự sinh bằng chứng. FiSco tách biệt hoàn toàn máy tính Python Decimal, Sổ bằng chứng bất biến, bộ lọc từ chối cứng và Cổng kiểm định nguyên tử."
            : "Language models should never do financial arithmetic or invent evidence. FiSco isolates Python Decimal calculation trees, a content-hashed EvidenceLedger, hard-reject candidate policies, and an atomic Claim Verifier."}
        </p>
      </div>

      {/* Interactive 6-Case Conflict & Failure Prevention Selector */}
      <Panel className="p-6 space-y-5">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h2 className="text-lg font-bold">{isVi ? "6 Cơ chế chặn lỗi & Giải quyết xung đột cốt lõi" : "6 Core Failure Prevention & Conflict Resolution Mechanisms"}</h2>
            <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
              {isVi ? "Chọn từng tình huống để đối chiếu rủi ro của LLM tự do với cách FiSco xử lý an toàn." : "Select any scenario below to compare an unchecked LLM failure mode against FiSco's deterministic guard."}
            </p>
          </div>
          <Badge tone="positive">0 LLM_GENERATED Evidence Allowed</Badge>
        </div>

        <LayoutGroup id="methodology-cases">
          <div role="radiogroup" aria-label="Verification failure prevention scenarios" className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {(Object.keys(cases) as SimKey[]).map((k) => {
              const c = cases[k];
              const selected = simCase === k;
              return (
                <SelectableBox
                  key={k}
                  selected={selected}
                  onSelect={() => setSimCase(k)}
                  ringId="methodology-case-ring"
                  className="p-4"
                >
                  <div className="flex items-center justify-between gap-2 mb-1.5">
                    <span className="font-mono-code text-[11px] font-bold text-[var(--brand-accent)]">
                      {c.index} · {c.tag}
                    </span>
                    <SelectionDot selected={selected} />
                  </div>
                  <div className="text-xs font-bold text-[var(--ink-primary)] leading-snug">{c.label}</div>
                </SelectableBox>
              );
            })}
          </div>
        </LayoutGroup>

        <AnimatedSwap swapKey={simCase} direction="y" className="space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="p-4 rounded-[10px] border border-[var(--negative-border)] bg-[var(--negative-bg)] space-y-1.5">
              <div className="text-xs font-bold uppercase tracking-wider text-[var(--negative)]">
                {isVi ? "Rủi ro khi không có cổng kiểm chứng" : "Unchecked LLM failure mode"}
              </div>
              <p className="font-mono-code text-xs text-[var(--ink-primary)] leading-relaxed m-0">{activeCase.before}</p>
            </div>
            <div className="p-4 rounded-[10px] border border-[var(--positive-border)] bg-[var(--positive-bg)] space-y-1.5">
              <div className="text-xs font-bold uppercase tracking-wider text-[var(--positive)]">
                {isVi ? "Cơ chế xử lý & Kiểm chứng FiSco" : "FiSco Deterministic Resolution"}
              </div>
              <p className="font-mono-code text-xs text-[var(--ink-primary)] leading-relaxed m-0">{activeCase.after}</p>
            </div>
          </div>
          <div className="text-[11.5px] font-mono-code text-[var(--ink-muted)] flex items-center gap-2">
            <Lock className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
            <span>{activeCase.mechanism}</span>
          </div>
        </AnimatedSwap>
      </Panel>

      {/* 5 Release Disposition States Guide */}
      <div className="space-y-4">
        <div className="space-y-1">
          <h2 className="font-editorial text-[26px] font-bold tracking-tight">
            {isVi ? "5 Trạng thái phát hành kết quả (Release Dispositions)" : "5 Transparent Release Dispositions"}
          </h2>
          <p className="text-sm text-[var(--ink-secondary)] m-0">
            {isVi
              ? "Mọi câu trả lời từ FiSco đều đi qua một trong 5 trạng thái tường minh — không bao giờ trộn lẫn phỏng đoán vào kết quả đã xác minh."
              : "Every FiSco response resolves to one of 5 explicit statuses — never blending speculation into verified figures."}
          </p>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-3.5">
          {DISPOSITION_GUIDE.map((d) => (
            <Panel key={d.status} className="p-4 flex flex-col justify-between gap-3">
              <div className="space-y-2">
                <Badge tone={d.tone}>{d.status}</Badge>
                <div className="text-sm font-bold text-[var(--ink-primary)]">{isVi ? d.labelVi : d.labelEn}</div>
                <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">{isVi ? d.triggerVi : d.triggerEn}</p>
              </div>
              <div className="pt-2.5 border-t border-[var(--border-default)] text-[11px] text-[var(--ink-muted)] leading-snug">
                {isVi ? d.actionVi : d.actionEn}
              </div>
            </Panel>
          ))}
        </div>
      </div>

      {/* Worked 8-Operand Decimal Verification Proof (General Mills FY2019 CCC) */}
      <Panel className="p-6 space-y-4">
        <div className="flex items-start justify-between gap-4 flex-wrap">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <Badge tone="positive"><Calculator className="w-3 h-3" /> Real Worked Check · Python Decimal</Badge>
              <span className="font-mono-code text-xs text-[var(--ink-muted)]">General Mills FY2019 10-K · PDF pp. 53 &amp; 55</span>
            </div>
            <h2 className="text-lg font-bold">{isVi ? "Kiểm chứng Chu kỳ Chuyển đổi Tiền mặt 8 toán hạng (Purchases-Based DPO)" : "8-Operand Cash Conversion Cycle Verification (Purchases-Based DPO)"}</h2>
          </div>
          <div className="text-right">
            <div className="text-2xl font-bold tabular-nums text-[var(--ink-primary)]">−3.70 days</div>
            <div className="text-xs font-mono-code text-[var(--positive)]">0 LLM calls · 231 ms</div>
          </div>
        </div>
        <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">
          {isVi
            ? "Ví dụ chứng minh vì sao định nghĩa kế toán quan trọng: đề bài yêu cầu tính DPO theo ước tính hàng mua (Purchases = COGS + Tồn kho cuối kỳ − Tồn kho đầu kỳ) thay vì dùng đơn thuần Giá vốn hàng bán. Tất cả đơn vị tính bằng triệu USD."
            : "Demonstrates why accounting definitions matter: this case requires a purchases-based DPO denominator (COGS + Closing Inventory − Opening Inventory) rather than COGS alone. All amounts in USD millions."}
        </p>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 font-mono-code text-xs">
          <div className="p-3.5 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] space-y-1">
            <div className="text-[10.5px] uppercase text-[var(--ink-muted)]">1. Avg Accounts Payable</div>
            <div className="font-semibold text-[var(--ink-primary)]">(2,746.2 + 2,854.1) / 2 = 2,800.15</div>
          </div>
          <div className="p-3.5 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] space-y-1">
            <div className="text-[10.5px] uppercase text-[var(--ink-muted)]">2. Estimated Purchases</div>
            <div className="font-semibold text-[var(--ink-primary)]">11,108.4 + 1,559.3 − 1,642.2 = 11,025.5</div>
          </div>
          <div className="p-3.5 rounded-[8px] bg-[var(--positive-bg)] border border-[var(--positive-border)] space-y-1">
            <div className="text-[10.5px] uppercase text-[var(--positive)]">3. DPO &amp; Final CCC</div>
            <div className="font-semibold text-[var(--ink-primary)]">DPO = 92.70d → 52.60 + 36.40 − 92.70 = −3.70d</div>
          </div>
        </div>
      </Panel>
    </div>
  );
}
