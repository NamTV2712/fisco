import React, { useCallback, useMemo, useRef, useState } from "react";
import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import {
  ArrowRight,
  ArrowUp,
  ChevronDown,
  CheckCircle2,
  ShieldCheck,
  Layers,
  AlertTriangle,
  ScanText,
  Terminal,
  Zap,
  Info,
  GitBranch,
  Database,
  Calculator,
  Lock,
  Gauge,
  BarChart3,
  Sparkles,
} from "lucide-react";
import { DEPLOYMENT_SURFACES, MCP_TOOLS, REAL_WORKED_SCENARIOS, RECORDED_PROOF_CASES } from "@/data/content";
import { COVERAGE_SUMMARY } from "@/data/benchmarks121";
import { type Lang, tr } from "@/lib/i18n";
import { type VnSourceItem, type WorkspaceInfo } from "@/lib/api";
import {
  Badge,
  Button,
  HighlightedExcerpt,
  Input,
  Panel,
} from "@/components/ui/primitives";
import { BenchmarkBarChart } from "@/components/FinancialChart";
import {
  AnimatedSwap,
  ARC_MOTION,
  ProofStatsBand,
  SegmentedPill,
  SelectableBox,
  SelectionDot,
} from "@/components/ArcMotion";
import { SpotlightPanel } from "./PublicHeader";

/* =========================== LANDING PAGE =========================== */
export function LandingPage({
  lang,
  dark,
  workspace,
  vnSources,
  onNavigate,
  onTryQuestion,
}: {
  lang: Lang;
  dark: boolean;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  onNavigate: (r: string) => void;
  onTryQuestion: (q: string, sourceMode?: string) => void;
}) {
  const isVi = lang === "vi";
  const heroShowcaseItems = useMemo(
    () => [REAL_WORKED_SCENARIOS[0], REAL_WORKED_SCENARIOS[1], REAL_WORKED_SCENARIOS[2], REAL_WORKED_SCENARIOS[3]],
    [],
  );
  const [heroIdx, setHeroIdx] = useState(0);
  const [heroTab, setHeroTab] = useState<"answer" | "math" | "source">("answer");
  const [switchingDemo, setSwitchingDemo] = useState(false);
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>(REAL_WORKED_SCENARIOS[0].id);
  const [activeStage, setActiveStage] = useState(0);
  const [openFaq, setOpenFaq] = useState<number | null>(0);

  const backCardRef = useRef<HTMLDivElement | null>(null);
  const frontBarRef = useRef<HTMLDivElement | null>(null);

  const heroEx = heroShowcaseItems[heroIdx] || REAL_WORKED_SCENARIOS[0];
  const activeScenario = REAL_WORKED_SCENARIOS.find((s) => s.id === selectedScenarioId) || REAL_WORKED_SCENARIOS[0];

  const handleShowcaseMove = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const x = (e.clientX - rect.left) / rect.width - 0.5;
    const y = (e.clientY - rect.top) / rect.height - 0.5;
    if (backCardRef.current) {
      backCardRef.current.style.transform = `translate3d(${(x * 7).toFixed(1)}px, ${(y * 6).toFixed(1)}px, 0)`;
    }
    if (frontBarRef.current) {
      frontBarRef.current.style.transform = `translate3d(${(x * 14).toFixed(1)}px, ${(y * 10).toFixed(1)}px, 0)`;
    }
  }, []);

  const handleShowcaseLeave = useCallback(() => {
    if (backCardRef.current) backCardRef.current.style.transform = "";
    if (frontBarRef.current) frontBarRef.current.style.transform = "";
  }, []);

  const cycleHeroScenario = (targetIdx?: number) => {
    setSwitchingDemo(true);
    const next = typeof targetIdx === "number" ? targetIdx : (heroIdx + 1) % heroShowcaseItems.length;
    window.setTimeout(() => {
      setHeroIdx(next);
      setHeroTab("answer");
      setSwitchingDemo(false);
    }, 180);
  };

  const stages = [
    {
      num: "01",
      title: isVi ? "Lập kế hoạch & Định tuyến LangGraph" : "Financial Plan & LangGraph Routing",
      desc: isVi
        ? "ComplexityRouter trích xuất công ty, kỳ kế toán, phạm vi Hợp nhất/Riêng lẻ và khóa trần ngân sách trước khi chạy: FAST (4 bước), RESEARCH (8 bước, Send <=3 worker song song) hoặc UNSUPPORTED (dừng sớm 0 chi phí)."
        : "ComplexityRouter extracts issuer, fiscal periods, Consolidated/Parent scope, and formula DAGs, locking hard budgets before search: FAST (4 steps), RESEARCH (8 steps, Send <=3 parallel workers), or UNSUPPORTED (early exit).",
      detail: "plan = { issuer: 'CSCO', operation: 'free_cash_flow', period: 'FY2026', route: 'FAST', budget: { retr: 2, llm: 1 } }",
      module: "src/agent/complexity_router.py · src/decision/financial_question_plan.py",
    },
    {
      num: "02",
      title: isVi ? "Kiểm soát mốc công bố (Point-in-Time)" : "Point-in-Time Cutoff Enforcement",
      desc: isVi
        ? "Tách bạch hoàn toàn kỳ báo cáo với ngày công bố (knowledge_as_of). Ví dụ với Cisco: mốc 02/09/2026 chọn 10-K ($129.637M), mốc 24/11/2026 tự nâng lên 10-Q ngày 17/11 ($129.458M) mà không rò rỉ tương lai."
        : "Separates reporting period from publication cutoff (knowledge_as_of). For Cisco: cutoff 2026-09-02 locks 10-K ($129,637M); 2026-11-24 discovers the Nov 17 10-Q ($129,458M) with zero look-ahead leakage.",
      detail: "eligible_filings = filter(filed_date <= knowledge_as_of)  # PepsiCo May 30 8-K blocked at May 26 cutoff",
      module: "src/runtime/live_sec.py · src/runtime/vietnam_provider.py",
    },
    {
      num: "03",
      title: isVi ? "Truy xuất lai PG17, XBRL & Bảng VAS PDF" : "PG17 Hybrid Search, XBRL & VAS PDF Tables",
      desc: isVi
        ? "Đọc trực tiếp XBRL Company Facts / ô bảng tài chính (0 lượt xếp hạng khi trúng). Khi cần tìm thuyết minh, PostgreSQL 17 kết hợp pgvector HNSW (Nomic 768d) + GIN tsvector qua RRF 1/(60+rank) và tùy chọn MiniLM top-12; BCTC Việt Nam dùng native/PaddleOCR v5 kèm tọa độ ô."
        : "Reads SEC Company Facts and statement cells directly (skipping ranked search on FAST hits). For disclosures, PostgreSQL 17 fuses 768-d Nomic pgvector HNSW + GIN tsvector via RRF 1/(60+rank) + optional top-12 MiniLM; Vietnam uses native or offline PaddleOCR v5 with cell bboxes.",
      detail: "cells = [ OCF: $14,177M (CSCO p.78), CapEx: $(1,410)M (CSCO p.78) ]  |  RRF = sum(1 / (60 + rank))",
      module: "src/retrieval/postgres_retriever.py · src/ingestion/vn_table_extractor.py",
    },
    {
      num: "04",
      title: isVi ? "Động cơ Python Decimal & Chuẩn hóa dấu" : "Deterministic Python Decimal & Sign Lock",
      desc: isVi
        ? "Mọi công thức (FCF, biên lợi nhuận, tăng trưởng, Chu kỳ tiền mặt 8 toán hạng, chênh lệch đa ngân hàng) chạy hoàn toàn bằng Python Decimal — tự chuẩn hóa dấu chi đầu tư và đơn vị trước khi tính, lưu đủ mã nguồn từng biến."
        : "All formulas (FCF, margins, YoY growth, 8-operand Cash Conversion Cycle, bank spreads) run in exact Python Decimal — normalizing outflow signs and units before arithmetic while recording ordered operand IDs.",
      detail: "Decimal('14177') - abs(Decimal('-1410')) = USD 12,767 million  # Never double-negates to $15,587M",
      module: "src/runtime/financial_operation_engine.py · src/runtime/peer_grid_export.py",
    },
    {
      num: "05",
      title: isVi ? "Sổ Bằng chứng & Cổng Kiểm chứng Đóng" : "Evidence Ledger & Fail-Closed Release Gate",
      desc: isVi
        ? "Sổ bằng chứng chỉ chấp nhận TEXT, TABLE, XBRL và DERIVED_FACT (cấm nguồn LLM tự sinh). Claim Verifier kiểm từng câu trích dẫn, cho phép tối đa 1 lượt sửa số học trong ngân sách và dừng ABSTAIN/PARTIAL nếu thiếu dữ liệu."
        : "EvidenceLedger accepts strictly TEXT, TABLE, XBRL, and DERIVED_FACT (never LLM-generated evidence). Claim Verifier checks single-sentence support, allows <=1 budgeted arithmetic recheck, and withholds unsupported drafts.",
      detail: "disposition = VERIFIED · claims_supported = 100% · source = PDF p.78 · PDF.js + Cell Crop ready",
      module: "src/ledger/evidence_ledger.py · src/verification/claim_verifier.py · src/verification/response_policy.py",
    },
  ];

  const faqs = [
    {
      q: isVi ? "FiSco khác gì với việc dán tệp PDF vào chatbot AI thông thường?" : "How is FiSco different from uploading a PDF to a general AI chatbot?",
      a: isVi
        ? "Chatbot thông thường tự nhẩm phép tính bằng mô hình ngôn ngữ, dễ nhầm dấu CapEx, lệch đơn vị triệu/tỷ hoặc trộn lẫn BCTC Hợp nhất với Riêng lẻ. FiSco tách hẳn tầng truy xuất có cấu trúc, tính toán bằng Python Decimal, lưu mã băm SHA-256 cho từng nguồn và chạy Cổng kiểm chứng đóng — nếu thiếu toán hạng hệ thống dừng trả lời thay vì đoán."
        : "General chatbots perform mental math inside a language model, frequently flipping CapEx signs, mixing scales, or conflating consolidated and separate statements. FiSco separates structured extraction, exact Python Decimal calculation trees, SHA-256 evidence provenance, and a fail-closed Claim Verifier that abstains whenever mandatory inputs are missing.",
    },
    {
      q: isVi ? "Tôi có thể tải lên báo cáo tài chính PDF hoặc ảnh chụp của riêng mình không?" : "Can I upload my own financial report PDF or statement photo?",
      a: isVi
        ? "Có. Bạn có thể tải trực tiếp tệp PDF hoặc ảnh chụp bảng (PNG/JPG/WebP, tối đa 38 MiB) trong Không gian nghiên cứu hoặc mục Tài liệu. Ảnh chụp được đóng gói thành PDF 1.4 ngay tại trình duyệt và chạy PaddleOCR v5 ngoại tuyến hoàn toàn trên máy chủ cục bộ."
        : "Yes. Upload Vietnamese financial PDFs or table photos (PNG/JPG/WebP, up to 38 MiB) from the Research composer or Documents screen. Photos are packaged to PDF 1.4 locally in browser memory and processed with offline CPU PaddleOCR v5 on your server.",
    },
    {
      q: isVi ? "Khi nào hệ thống gọi mô hình LLM ngoài (Groq) và chi phí thế nào?" : "When does FiSco call an external LLM (Groq), and what does it cost?",
      a: isVi
        ? "FiSco xử lý 143/150 câu SEC và 80/80 câu VN80 trên PostgreSQL 17 mà không gọi LLM. Bảy lần gọi Groq cho SEC tốn tổng cộng 0,033 USD."
        : "FiSco handled 143/150 SEC questions and all 80 VN80 questions on PostgreSQL 17 without an LLM call. The seven Groq calls for SEC cost $0.033 in total.",
    },
    {
      q: isVi ? "Điều gì xảy ra khi báo cáo không có đủ thông tin hoặc có xung đột?" : "What happens when evidence is missing, post-dates cutoff, or conflicts?",
      a: isVi
        ? "Bộ lọc chính sách từ chối cứng các nguồn sai kỳ/phạm vi/mâu thuẫn (không để điểm vector cao vượt qua). Nếu không đủ toán hạng bắt buộc hoặc hồ sơ công bố sau ngày knowledge_as_of, FiSco trả trạng thái PARTIAL, ABSTAIN hoặc UNSUPPORTED và liệt kê rõ hạng mục còn thiếu."
        : "The candidate policy engine hard-rejects entity, period, scope, or contradiction mismatches regardless of vector similarity. If mandatory operands remain missing or a filing post-dates knowledge_as_of, FiSco returns PARTIAL, ABSTAIN, or UNSUPPORTED and pinpoints the exact gap.",
    },
    {
      q: isVi ? "Sự khác biệt giữa Single-User Workspace và Enterprise Pilot là gì?" : "What is the difference between the Single-User Workspace and Enterprise Pilot?",
      a: isVi
        ? "Cả hai đều dùng FastAPI + PostgreSQL 17. Single-User Workspace (compose.yaml) chạy trên loopback 127.0.0.1, phát tiến độ NDJSON trực tiếp với 1 luồng đồng thời (HTTP 409 khi trùng) và tích hợp Trợ lý Copilot. Enterprise Pilot (deploy/docker-compose.yml) bổ sung OIDC JWT, RBAC, Idempotency-Key và hàng đợi tác vụ PostgreSQL (HTTP 202) chạy trên worker độc lập."
        : "Both run FastAPI + PostgreSQL 17. Single-User Workspace (compose.yaml) runs on loopback with live NDJSON streaming (1 slot + HTTP 409 guard) and the read-only Copilot. Enterprise Pilot (deploy/docker-compose.yml) adds OIDC JWT, RBAC, Idempotency-Key, and persistent PostgreSQL job queues (HTTP 202) processed by a dedicated worker.",
    },
  ];

  return (
    <div className="space-y-20">
      {/* Editorial Atmospheric Hero + Deep Obsidian-Teal 2-Layer Parallax Showcase */}
      <section className="fisco-hero-atmosphere overflow-hidden pt-12 pb-10">
        <div className="fisco-hero-grid" aria-hidden="true" />
        <div className="relative z-10 max-w-[1280px] mx-auto px-6 grid grid-cols-12 gap-10 items-center">
          <motion.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={ARC_MOTION.spring.smooth}
            className="col-span-12 lg:col-span-6 space-y-6"
          >
            <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full fisco-metallic-seal text-[11.5px] font-semibold tracking-[0.03em]">
              <span className="w-1.5 h-1.5 rounded-full bg-[var(--positive)]" />
              {tr(lang, "heroEyebrow")}
            </div>
            <h1 className="font-editorial text-[48px] xl:text-[54px] font-bold leading-[1.06] tracking-[-0.03em] text-[var(--ink-primary)]">
              {isVi ? (
                <>
                  Hiểu rõ những con số{" "}
                  <em className="italic font-normal text-[var(--hero-italic-accent)]">trong từng báo cáo tài chính.</em>
                </>
              ) : (
                <>
                  Understand the numbers{" "}
                  <em className="italic font-normal text-[var(--hero-italic-accent)]">behind every filing.</em>
                </>
              )}
            </h1>
            <p className="text-[16.5px] leading-[1.68] text-[var(--ink-secondary)] max-w-[540px]">
              {isVi
                ? "Hệ thống Agentic RAG cho hồ sơ US SEC và BCTC Việt Nam (VAS). Tra cứu số liệu, tính toán bằng Python Decimal, đối chiếu mốc ngày công bố và mở lại chính xác trang PDF gốc chứng minh cho từng kết luận."
                : "Agentic RAG for U.S. SEC filings and Vietnamese financial statements. Trace every reported figure or Python Decimal calculation back to the exact filing page, XBRL fact, or cropped PDF cell."}
            </p>
            <div className="flex items-center gap-3 pt-1 flex-wrap">
              <Button variant="primary" size="lg" onClick={() => onNavigate("/workspace/research")}>
                {tr(lang, "openWorkspace")}
                <ArrowRight className="w-4 h-4" />
              </Button>
              <Button variant="secondary" size="lg" onClick={() => onNavigate("/architecture")}>
                <Layers className="w-4 h-4" />
                {isVi ? "Kiến trúc 6 bản vẽ" : "6 Architecture Blueprints"}
              </Button>
            </div>
            <div className="pt-4 border-t border-[var(--border-default)] flex items-center flex-wrap gap-x-5 gap-y-2 text-xs text-[var(--ink-muted)]">
              <span className="inline-flex items-center gap-1.5 font-medium text-[var(--ink-secondary)]">
                <ShieldCheck className="w-3.5 h-3.5 text-[var(--positive)]" />
                {isVi ? "LangGraph + Python Decimal tất định" : "LangGraph + Deterministic Python Decimal"}
              </span>
              <span className="inline-flex items-center gap-1.5 font-medium text-[var(--ink-secondary)]">
                <Database className="w-3.5 h-3.5 text-[var(--brand-accent)]" />
                {isVi ? "PostgreSQL 17 pgvector + RRF" : "PostgreSQL 17 pgvector + RRF"}
              </span>
              <span className="inline-flex items-center gap-1.5 font-medium text-[var(--ink-secondary)]">
                <ScanText className="w-3.5 h-3.5 text-[var(--ink-primary)]" />
                {isVi ? "PaddleOCR v5 ngoại tuyến & MCP 10 công cụ" : "Offline PaddleOCR v5 & 10-Tool MCP"}
              </span>
            </div>
          </motion.div>

          {/* Right: Deep Obsidian-Teal Atmospheric Showcase with REAL Recorded FiSco Traces */}
          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ ...ARC_MOTION.spring.smooth, delay: 0.06 }}
            className="col-span-12 lg:col-span-6"
          >
            <div
              className="fisco-tina-stage p-5 space-y-3.5"
              onMouseMove={handleShowcaseMove}
              onMouseLeave={handleShowcaseLeave}
            >
              <div className="fisco-tina-glow" aria-hidden="true" />
              <div className="fisco-tina-grid" aria-hidden="true" />

              <svg
                aria-hidden="true"
                viewBox="0 0 400 400"
                className="pointer-events-none absolute -right-24 -top-24 w-[360px] h-[360px] opacity-25"
              >
                <circle cx="200" cy="200" r="120" fill="none" stroke="rgba(145, 215, 190, 0.45)" strokeWidth="0.9" />
                <circle cx="200" cy="200" r="175" fill="none" stroke="rgba(228, 181, 99, 0.28)" strokeWidth="0.9" strokeDasharray="4 6" />
              </svg>

              {/* Layer 1 (Back): Elevated Dark Rim-Lit Research Note */}
              <div ref={backCardRef} className="fisco-parallax-layer relative z-10">
                <div className="fisco-tina-card overflow-hidden">
                  <div className="px-4 py-3 bg-white/[0.03] border-b border-white/[0.08] flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 text-xs min-w-0">
                      <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[#145c4f]/45 border border-[#91d7be]/30 text-[#a8ead6] font-semibold">
                        <CheckCircle2 className="w-3.5 h-3.5" /> {heroEx.disposition}
                      </span>
                      <span className="font-mono-code text-[#cbd5e1] truncate">{heroEx.routeBadge}</span>
                    </div>
                    <span className="px-2 py-0.5 rounded-full bg-white/[0.06] border border-white/[0.1] text-[11px] font-mono-code text-[#e4b563] shrink-0">
                      {heroEx.llmLabel}
                    </span>
                  </div>

                  <div className="p-4 space-y-3.5">
                    <div className="space-y-1">
                      <div className="text-[11px] font-mono-code text-[#91d7be]/85 truncate">
                        {isVi ? heroEx.filingMetaVi : heroEx.filingMetaEn}
                      </div>
                      <AnimatedSwap swapKey={`${heroEx.id}-${lang}`} direction="y">
                        <div className="font-editorial text-[18px] font-bold leading-snug text-white">
                          {isVi ? heroEx.questionVi : heroEx.questionEn}
                        </div>
                      </AnimatedSwap>
                    </div>

                    <SegmentedPill
                      ariaLabel={isVi ? "Chuyển ngăn xem ví dụ" : "Switch demo inspection view"}
                      variant="dark-stage"
                      size="xs"
                      value={heroTab}
                      onChange={setHeroTab}
                      options={[
                        { value: "answer", label: isVi ? "Kết quả & Bảng" : "Result & Table" },
                        { value: "math", label: isVi ? "Luồng & Công thức" : "Trace & Decimal" },
                        { value: "source", label: isVi ? "Trích dẫn gốc" : "Source Excerpt" },
                      ]}
                    />

                    <AnimatedSwap swapKey={`${heroEx.id}-${heroTab}`} direction="y">
                      {heroTab === "answer" && (
                        <div className="space-y-3">
                          <div className="p-3.5 rounded-[10px] bg-white/[0.04] border border-white/[0.09] flex items-baseline justify-between gap-3">
                            <div>
                              <div className="text-[28px] font-bold tabular-nums tracking-tight text-white">{heroEx.headlineValue}</div>
                              <div className="text-xs text-[#b5e8d1] mt-0.5">{isVi ? heroEx.headlineSubVi : heroEx.headlineSubEn}</div>
                            </div>
                            <button
                              type="button"
                              onClick={() => setHeroTab("source")}
                              className="px-2.5 py-1 rounded-[6px] bg-[#145c4f]/55 text-[#b5e8d1] border border-[#91d7be]/35 text-xs font-semibold cursor-pointer hover:bg-[#145c4f] hover:text-white shrink-0 transition-colors"
                            >
                              [Source 1]
                            </button>
                          </div>

                          <div className="rounded-[9px] border border-white/[0.09] overflow-hidden bg-black/20">
                            <table className="w-full text-xs border-collapse">
                              <thead>
                                <tr className="bg-white/[0.04] text-[#94a3b8] uppercase text-[10.5px]">
                                  <th className="py-2 px-3 text-left font-semibold">{isVi ? "Khoản mục" : "Line Item"}</th>
                                  <th className="py-2 px-3 text-right font-semibold">{isVi ? "Tham chiếu" : "Ref"}</th>
                                  <th className="py-2 px-3 text-right font-semibold">{isVi ? "Giá trị" : "Figure"}</th>
                                  <th className="py-2 px-3 text-right font-semibold">{isVi ? "Ghi chú" : "Note"}</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-white/[0.07]">
                                {heroEx.table.map((row) => (
                                  <tr key={row.metric}>
                                    <td className="py-2 px-3 font-medium text-[#e2e8f0]">{row.metric}</td>
                                    <td className="py-2 px-3 text-right font-mono-code text-[#94a3b8]">{row.colA}</td>
                                    <td className="py-2 px-3 text-right tabular-nums font-semibold text-white">{row.colB}</td>
                                    <td className="py-2 px-3 text-right font-mono-code text-[11px] text-[#68d3b4]">{row.note}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}

                      {heroTab === "math" && (
                        <div className="space-y-2.5">
                          <div className="p-3.5 rounded-[9px] bg-black/35 border border-white/[0.09] font-mono-code text-xs leading-relaxed">
                            <div className="text-[#91d7be]/80 mb-1"># Verified execution trace · {heroEx.latencyLabel}</div>
                            <div className="text-white font-semibold">{heroEx.formula}</div>
                          </div>
                          <p className="text-xs text-[#cbd5e1] leading-relaxed m-0">
                            {isVi ? heroEx.resolutionStepVi : heroEx.resolutionStepEn}
                          </p>
                        </div>
                      )}

                      {heroTab === "source" && (
                        <div className="space-y-2">
                          <div className="flex items-center justify-between text-xs text-[#91d7be]">
                            <span className="truncate">{isVi ? heroEx.categoryVi : heroEx.categoryEn}</span>
                            <span className="font-mono-code shrink-0">Verified trace</span>
                          </div>
                          <pre className="m-0 p-3 rounded-[9px] bg-black/35 border border-[#91d7be]/25 text-xs text-[#e2e8f0] leading-relaxed font-mono-code whitespace-pre-wrap">
                            {heroEx.excerpt}
                          </pre>
                        </div>
                      )}
                    </AnimatedSwap>
                  </div>
                </div>
              </div>

              {/* Layer 2 (Front): Floating Interactive Scenario Switcher */}
              <div ref={frontBarRef} className="fisco-parallax-layer relative z-20">
                <div className="fisco-tina-prompt px-3.5 py-2.5 flex items-center justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      {[
                        { label: "Cisco FCF", idx: 0 },
                        { label: "VCB vs TCB", idx: 1 },
                        { label: "P&G FAST", idx: 2 },
                        { label: "Cisco Segments", idx: 3 },
                      ].map((sc) => (
                        <button
                          key={sc.label}
                          type="button"
                          onClick={() => cycleHeroScenario(sc.idx)}
                          className={`px-2 py-0.5 rounded-full text-[10.5px] font-semibold border cursor-pointer transition-colors ${
                            heroIdx === sc.idx
                              ? "bg-[#145c4f]/60 border-[#91d7be]/50 text-[#b5e8d1]"
                              : "bg-transparent border-white/15 text-[#94a3b8] hover:text-white"
                          }`}
                        >
                          {sc.label}
                        </button>
                      ))}
                    </div>
                    <div className="text-xs text-[#cbd5e1] truncate flex items-center gap-2">
                      <span className="w-1.5 h-1.5 rounded-full bg-[#68d3b4] shrink-0" />
                      <span className="truncate">
                        {switchingDemo
                          ? (isVi ? "Đang đối chiếu nguồn báo cáo…" : "Grounding figures in original filing…")
                          : (isVi ? heroEx.questionVi : heroEx.questionEn)}
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <button
                      type="button"
                      aria-label={isVi ? "Chuyển ví dụ tiếp theo" : "Cycle demo scenario"}
                      onClick={() => cycleHeroScenario()}
                      className="h-8 w-8 rounded-[8px] bg-[#145c4f] hover:bg-[#197262] text-white border border-[#91d7be]/25 inline-flex items-center justify-center cursor-pointer active:scale-95 transition-all"
                    >
                      <ArrowUp className="w-4 h-4" />
                    </button>
                    <button
                      type="button"
                      onClick={() => onTryQuestion(heroEx.tryQuestion, heroEx.trySourceMode)}
                      className="h-8 px-3 rounded-[8px] bg-white text-[#0b1419] hover:bg-[#e8f5ef] border-0 text-xs font-bold cursor-pointer active:scale-95 transition-all"
                    >
                      {isVi ? "Chạy thật" : "Run live"}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </motion.div>
        </div>
      </section>

      {/* Rolling Verifiable Proof Stats Band */}
      <ProofStatsBand
        ariaLabel={isVi ? "Chỉ số kiểm định thực tế của FiSco (c3d3e76 / fe8f2e4)" : "FiSco verified performance metrics (c3d3e76 / fe8f2e4)"}
        stats={[
          {
            value: 97.5,
            decimals: 1,
            suffix: "%",
            label: isVi ? "BCTC Việt Nam VN80 · PG17 (78/80)" : "Vietnam VAS VN80 · PG17 (78/80)",
            detail: isVi ? "50 dev + 30 val đã tiếp xúc · $0,00 LLM · P50 30,3 ms" : "50 dev + 30 exposed val · $0.00 LLM · 30.3 ms P50",
            context: isVi ? "106/106 tọa độ PDF · 24/24 tính toán · 12/12 dừng đúng" : "106/106 PDF bboxes · 24/24 math · 12/12 withheld (F1=1.0)",
            bars: [48, 68, 82, 92, 97, 100],
            tone: "teal",
          },
          {
            value: 93.3,
            decimals: 1,
            suffix: "%",
            label: isVi ? "FinanceBench SEC 150 · V2 (140/150)" : "FinanceBench SEC 150 · V2 (140/150)",
            detail: isVi ? "PG17 c3d3e76 (hậu tinh chỉnh) · 95,3% 0-LLM · $0,033" : "PG17 c3d3e76 (post-tuning) · 95.3% 0-LLM · $0.033",
            context: isVi ? "PG17 Val45 95,6% (43/45) · Holdout lần đầu 13/45" : "PG17 Val45 95.6% (43/45) · 1st-exposure Holdout 13/45",
            bars: [36, 56, 74, 86, 93, 95],
            tone: "sapphire",
          },
          {
            value: 2.37,
            decimals: 2,
            suffix: " ms",
            label: isVi ? "PostgreSQL 17 pgvector DB P50" : "PostgreSQL 17 pgvector DB P50",
            detail: isVi ? "33.080 chunks · 29.521 vector · P95 15,3 ms" : "33,080 chunks · 29,521 vectors · 15.3 ms P95",
            context: isVi ? "Hybrid 140/150 vs FTS 130/150 (55b8de9) · FastAPI c=1: 35,7 QPS" : "Hybrid 140/150 vs FTS 130/150 (55b8de9) · FastAPI c=1: 35.7 QPS",
            bars: [96, 88, 76, 62, 48, 34],
            tone: "teal",
          },
          {
            value: 96.25,
            decimals: 2,
            suffix: "%",
            label: isVi ? "Custom RAG Context Precision (230 câu)" : "Custom RAG Context Precision (230q)",
            detail: isVi ? "Recall 94,80% (230 câu) · Faithfulness 83,60% (218 câu)" : "Recall 94.80% (230q) · Faithfulness 83.60% (218 rel.)",
            context: isVi ? "SEC c3d3e76 (94,69%) + VN80 fe8f2e4 (99,17%) · 55b8de9" : "SEC c3d3e76 (94.69%) + VN80 fe8f2e4 (99.17%) · 55b8de9",
            bars: [72, 84, 90, 94, 95, 96],
            tone: "amber",
          },
        ]}
      />

      <div className="max-w-[1280px] mx-auto px-6">
        <div className="fisco-horizon-rule" />
      </div>

      {/* NEW: Interactive Real-World Scenarios & Resolution Playbook (SelectableBox + Gliding Ring) */}
      <section className="max-w-[1280px] mx-auto px-6 space-y-6">
        <div className="flex items-end justify-between gap-4 flex-wrap">
          <div className="max-w-[780px] space-y-2">
            <div className="text-xs font-semibold uppercase tracking-[0.09em] text-[var(--brand-accent)]">
              {isVi ? "Luồng xử lý & Giải quyết tình huống thực tế" : "Real-world execution & conflict resolution playbook"}
            </div>
            <h2 className="font-editorial text-[34px] font-bold tracking-tight">
              {isVi
                ? "Chọn từng tình huống tài chính để xem cách FiSco định tuyến, truy xuất và kiểm chứng."
                : "Select a real filing situation to inspect routing, retrieval, and fail-closed verification."}
            </h2>
            <p className="text-[15px] text-[var(--ink-secondary)] leading-relaxed">
              {isVi
                ? "Sáu tình huống đã ghi nhận trực tiếp từ hồ sơ thật (Cisco, Procter & Gamble, PepsiCo, Vietcombank & Techcombank) minh họa cách hệ thống xử lý chuẩn hóa dấu, fallback thuyết minh, mốc ngày công bố và từ chối an toàn."
                : "Six real documented traces across Cisco, Procter & Gamble, PepsiCo, Vietcombank, and Techcombank showing sign normalization, table-miss recovery, point-in-time cutoffs, and fail-closed guards."}
            </p>
          </div>
          <Button variant="secondary" size="sm" onClick={() => onNavigate("/methodology")}>
            {isVi ? "Xem chi tiết cơ chế kiểm chứng" : "Deep-dive verification rules"} <ArrowRight className="w-3.5 h-3.5" />
          </Button>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* Left 5 cols: Tactile SelectableBox Stack with Gliding Selection Ring */}
          <LayoutGroup id="landing-scenarios">
            <div role="radiogroup" aria-label={isVi ? "Chọn tình huống thực tế" : "Select real scenario"} className="lg:col-span-5 space-y-2.5">
              {REAL_WORKED_SCENARIOS.map((sc) => {
                const selected = sc.id === activeScenario.id;
                return (
                  <SelectableBox
                    key={sc.id}
                    selected={selected}
                    onSelect={() => setSelectedScenarioId(sc.id)}
                    ringId="landing-scenario-ring"
                    className="p-4"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex items-start gap-3 min-w-0">
                        <span className={`font-mono-code text-xs font-bold pt-0.5 shrink-0 ${selected ? "text-[var(--brand-accent)]" : "text-[var(--ink-muted)]"}`}>
                          {sc.index}
                        </span>
                        <div className="min-w-0 space-y-1">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="text-[11px] font-mono-code font-semibold text-[var(--ink-muted)]">{sc.routeBadge}</span>
                            <span className="text-[11px] text-[var(--ink-muted)]">·</span>
                            <span className="text-[11px] font-mono-code text-[var(--brand-accent)]">{sc.latencyLabel}</span>
                          </div>
                          <div className="text-sm font-bold text-[var(--ink-primary)] leading-snug">
                            {isVi ? sc.titleVi : sc.titleEn}
                          </div>
                          <div className="text-xs text-[var(--ink-secondary)] truncate">
                            {isVi ? sc.categoryVi : sc.categoryEn}
                          </div>
                        </div>
                      </div>
                      <div className="flex items-center gap-2 shrink-0 pt-0.5">
                        <span className="font-mono-code text-[11px] font-bold tabular-nums text-[var(--ink-primary)] hidden sm:inline max-w-[126px] truncate">
                          {sc.headlineValue}
                        </span>
                        <SelectionDot selected={selected} />
                      </div>
                    </div>
                  </SelectableBox>
                );
              })}
            </div>
          </LayoutGroup>

          {/* Right 7 cols: Smooth Animated Scenario Dossier */}
          <Panel className="lg:col-span-7 p-6 sticky top-20">
            <AnimatedSwap swapKey={activeScenario.id} direction="y" className="space-y-5">
              <div className="flex items-start justify-between gap-3 flex-wrap pb-4 border-b border-[var(--border-default)]">
                <div className="space-y-1.5 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <Badge tone={activeScenario.disposition === "VERIFIED" ? "positive" : "warning"}>
                      {activeScenario.disposition === "VERIFIED" ? <CheckCircle2 className="w-3 h-3" /> : <AlertTriangle className="w-3 h-3" />}
                      {activeScenario.disposition}
                    </Badge>
                    <Badge tone="brand">{activeScenario.routeBadge}</Badge>
                    <span className="text-xs font-mono-code text-[var(--ink-muted)]">{activeScenario.llmLabel}</span>
                  </div>
                  <h3 className="font-editorial text-[22px] font-bold text-[var(--ink-primary)] leading-snug">
                    {isVi ? activeScenario.questionVi : activeScenario.questionEn}
                  </h3>
                  <div className="text-xs font-mono-code text-[var(--ink-muted)]">
                    {isVi ? activeScenario.filingMetaVi : activeScenario.filingMetaEn}
                  </div>
                </div>
                <div className="text-right shrink-0">
                  <div className="text-[24px] font-bold tabular-nums text-[var(--ink-primary)] leading-none">
                    {activeScenario.headlineValue}
                  </div>
                  <div className="text-[11.5px] text-[var(--brand-accent)] mt-1">
                    {isVi ? activeScenario.headlineSubVi : activeScenario.headlineSubEn}
                  </div>
                </div>
              </div>

              <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">
                {isVi ? activeScenario.summaryVi : activeScenario.summaryEn}
              </p>

              {/* Two-Step Resolution Breakdown */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                <div className="p-4 rounded-[10px] bg-[var(--bg-subtle)]/75 border border-[var(--border-default)] space-y-1.5">
                  <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--brand-accent)] flex items-center gap-1.5">
                    <GitBranch className="w-3.5 h-3.5" />
                    {isVi ? "1. Luồng truy xuất & Định vị nguồn" : "1. Retrieval & Evidence Binding"}
                  </div>
                  <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">
                    {isVi ? activeScenario.retrievalStepVi : activeScenario.retrievalStepEn}
                  </p>
                </div>
                <div className="p-4 rounded-[10px] bg-[var(--positive-bg)]/55 border border-[var(--positive-border)] space-y-1.5">
                  <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--positive)] flex items-center gap-1.5">
                    <ShieldCheck className="w-3.5 h-3.5" />
                    {isVi ? "2. Xử lý xung đột & Kiểm định" : "2. Resolution & Verification Gate"}
                  </div>
                  <p className="text-xs text-[var(--ink-primary)] leading-relaxed m-0">
                    {isVi ? activeScenario.resolutionStepVi : activeScenario.resolutionStepEn}
                  </p>
                </div>
              </div>

              {/* Formula & Audit Table */}
              <div className="px-3.5 py-2.5 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] font-mono-code text-xs text-[var(--ink-primary)]">
                {activeScenario.formula}
              </div>

              <div className="rounded-[9px] border border-[var(--border-default)] overflow-hidden">
                <table className="w-full text-xs border-collapse">
                  <thead>
                    <tr className="bg-[var(--bg-subtle)] text-[10.5px] uppercase tracking-wider text-[var(--ink-muted)] border-b border-[var(--border-default)]">
                      <th className="py-2 px-3 text-left font-semibold">{isVi ? "Hạng mục kiểm chứng" : "Audited Input / Check"}</th>
                      <th className="py-2 px-3 text-right font-semibold">{isVi ? "Vị trí" : "Locator"}</th>
                      <th className="py-2 px-3 text-right font-semibold">{isVi ? "Giá trị" : "Result"}</th>
                      <th className="py-2 px-3 text-right font-semibold">{isVi ? "Chi tiết" : "Status"}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-default)]">
                    {activeScenario.table.map((r) => (
                      <tr key={r.metric}>
                        <td className="py-2 px-3 font-medium text-[var(--ink-primary)]">{r.metric}</td>
                        <td className="py-2 px-3 text-right font-mono-code text-[var(--ink-muted)]">{r.colA}</td>
                        <td className="py-2 px-3 text-right font-semibold tabular-nums text-[var(--ink-primary)]">{r.colB}</td>
                        <td className="py-2 px-3 text-right font-mono-code text-[11px] text-[var(--brand-accent)]">{r.note}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <HighlightedExcerpt text={activeScenario.excerpt} needle={activeScenario.headlineValue} />

              <div className="flex items-center justify-between gap-3 flex-wrap pt-1">
                <Button variant="secondary" size="sm" onClick={() => onNavigate("/architecture")}>
                  <Layers className="w-3.5 h-3.5" /> {isVi ? "Xem trên sơ đồ kiến trúc" : "Inspect on architecture map"}
                </Button>
                <Button variant="primary" size="sm" onClick={() => onTryQuestion(activeScenario.tryQuestion, activeScenario.trySourceMode)}>
                  {isVi ? "Chạy câu hỏi này trong Workspace" : "Run this question in Workspace"} <ArrowRight className="w-3.5 h-3.5" />
                </Button>
              </div>
            </AnimatedSwap>
          </Panel>
        </div>
      </section>

      <div className="max-w-[1280px] mx-auto px-6">
        <div className="fisco-horizon-rule" />
      </div>

      {/* The Core Problem: Why Generic AI Breaks on Financial Filings */}
      <section className="max-w-[1280px] mx-auto px-6 space-y-6">
        <div className="max-w-[760px] space-y-2">
          <div className="text-xs font-semibold uppercase tracking-[0.09em] text-[var(--brand-accent)]">
            {isVi ? "Bài toán cốt lõi" : "Why FiSco exists"}
          </div>
          <h2 className="font-editorial text-[34px] font-bold tracking-tight">
            {isVi ? "Chatbot AI thông thường không thể chịu trách nhiệm cho con số tài chính." : "Generic AI chatbots were never built to defend audited financial numbers."}
          </h2>
          <p className="text-[15px] text-[var(--ink-secondary)] leading-relaxed">
            {isVi
              ? "Khi phân tích 10-K hay BCTC Việt Nam, sai một dấu chi đầu tư, lệch một kỳ kế toán hoặc đọc nhầm bản tự lập thay vì bản kiểm toán đủ làm sai toàn bộ định giá."
              : "In institutional research, a single flipped CapEx sign, mismatched fiscal scope, or look-ahead restatement invalidates the entire investment thesis."}
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          {[
            {
              probEn: "LLM mental arithmetic & scale drift",
              probVi: "AI nhẩm toán & lệch đơn vị triệu/tỷ",
              badEn: "Mixes millions vs. billions, double-negates CapEx outflows like $(1,410)M, and improvises EBITDA when D&A is absent.",
              badVi: "Lẫn đơn vị triệu và tỷ đồng, cộng nhầm dấu chi CapEx (1.410)M hoặc tự bịa số EBITDA khi thiếu khấu hao.",
              fixEn: "Python Decimal calculation trees + Unit & Sign Lock — 100% deterministic math with ordered operand provenance.",
              fixVi: "Cây tính toán Python Decimal + Khóa đơn vị & dấu — 100% tính toán tất định, mỗi toán hạng gắn 1 nguồn gốc riêng.",
            },
            {
              probEn: "Look-ahead bias across revisions",
              probVi: "Rò rỉ dữ liệu tương lai giữa các bản BCTC",
              badEn: "Silently pulls later 10-Q/10-K/A or reviewed Vietnamese statements when answering as of a historical cutoff date.",
              badVi: "Lẫn lộn số liệu 10-Q/soát xét/kiểm toán công bố muộn hơn khi kiểm thử tại một mốc thời gian quá khứ.",
              fixEn: "Point-in-time cutoff filter (filed_date <= knowledge_as_of) separates Preliminary, Reviewed, Audited & /A releases.",
              fixVi: "Bộ lọc mốc công bố nghiêm ngặt phân tách rõ 10-K/10-Q/8-K/A và BCTC Tự lập, Soát xét, Kiểm toán.",
            },
            {
              probEn: "Unverifiable PDF tables & scans",
              probVi: "Trích dẫn mù & BCTC scan không đối chiếu được",
              badEn: "Cites vague page ranges, conflates Consolidated vs. Parent scopes, or misreads occluded Vietnamese scan tables.",
              badVi: "Nêu trang mơ hồ, trộn báo cáo Hợp nhất với Riêng lẻ hoặc đọc sai số trên bảng PDF scan bị che/mờ.",
              fixEn: "Side-by-side PDF.js rendering, exact cell bounding boxes, cropped PNGs, dark-redaction checks & 6 VAS equations.",
              fixVi: "Mở song song trang PDF.js, khung tọa độ ô chính xác, ảnh cắt PNG, phát hiện vùng che đen và 6 đẳng thức VAS.",
            },
          ].map((item) => (
            <SpotlightPanel key={item.probEn} className="p-5 flex flex-col justify-between gap-4">
              <div className="space-y-2.5">
                <div className="text-xs font-bold uppercase tracking-wider text-[var(--negative)]">
                  {isVi ? item.probVi : item.probEn}
                </div>
                <p className="text-xs leading-relaxed text-[var(--ink-muted)] m-0">{isVi ? item.badVi : item.badEn}</p>
              </div>
              <div className="pt-3 border-t border-[var(--border-default)] space-y-1">
                <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--positive)] flex items-center gap-1.5">
                  <ShieldCheck className="w-3.5 h-3.5" /> FiSco Guarantee
                </div>
                <p className="text-xs leading-relaxed text-[var(--ink-primary)] font-medium m-0">{isVi ? item.fixVi : item.fixEn}</p>
              </div>
            </SpotlightPanel>
          ))}
        </div>
      </section>

      {/* Recorded Real-World Proof Achievements */}
      <section className="max-w-[1280px] mx-auto px-6 space-y-6">
        <div className="flex items-end justify-between gap-4 flex-wrap">
          <div className="max-w-[720px] space-y-2">
            <div className="text-xs font-semibold uppercase tracking-[0.09em] text-[var(--brand-accent)]">
              {isVi ? "Kết quả thực nghiệm đã ghi nhận" : "Verified production capabilities"}
            </div>
            <h2 className="font-editorial text-[32px] font-bold tracking-tight">
              {isVi ? "Từ phép tính 8 toán hạng trong 231 ms đến so sánh ngân hàng Việt Nam trong 3,5 ms." : "From 8-operand working-capital cycles in 231 ms to cross-bank comparisons in 3.5 ms."}
            </h2>
          </div>
          <Button variant="secondary" size="sm" onClick={() => onNavigate("/examples")}>
            {isVi ? "Xem 12 tình huống minh họa" : "Explore 12 research examples"} <ArrowRight className="w-3.5 h-3.5" />
          </Button>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          {RECORDED_PROOF_CASES.map((proof) => (
            <SpotlightPanel key={proof.id} className="p-6 flex flex-col justify-between gap-4">
              <div className="space-y-3">
                <Badge tone={proof.id === "proof-abstain" ? "warning" : "positive"}>
                  {isVi ? proof.badgeVi : proof.badgeEn}
                </Badge>
                <div className="text-[28px] font-bold tabular-nums tracking-tight text-[var(--ink-primary)]">{proof.metric}</div>
                <h3 className="text-base font-bold text-[var(--ink-primary)]">{isVi ? proof.titleVi : proof.titleEn}</h3>
                <p className="text-xs text-[var(--ink-muted)] italic m-0">&ldquo;{isVi ? proof.questionVi : proof.questionEn}&rdquo;</p>
                <p className="text-xs leading-relaxed text-[var(--ink-secondary)] m-0">{isVi ? proof.detailVi : proof.detailEn}</p>
              </div>
            </SpotlightPanel>
          ))}
        </div>
      </section>

      {/* Complete Platform Capabilities & Full Deployment Stack */}
      <section className="max-w-[1280px] mx-auto px-6 space-y-6">
        <div className="max-w-[760px] space-y-2">
          <div className="text-xs font-semibold uppercase tracking-[0.09em] text-[var(--brand-accent)]">
            {isVi ? "Nền tảng hoàn chỉnh cho nhà phân tích, doanh nghiệp & AI Agent" : "Complete analyst, enterprise & AI-agent stack"}
          </div>
          <h2 className="font-editorial text-[34px] font-bold tracking-tight">
            {isVi ? "US SEC trực tiếp, BCTC Việt Nam OCR ngoại tuyến, PostgreSQL 17 & MCP 10 công cụ." : "Live SEC EDGAR, offline Vietnamese OCR, PostgreSQL 17 hybrid search & 10-tool MCP."}
          </h2>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <SpotlightPanel className="p-6 flex flex-col justify-between gap-5">
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <Badge tone="brand"><Zap className="w-3 h-3" /> Live SEC · EDGAR · XBRL</Badge>
                <span className="text-xs font-mono-code text-[var(--ink-muted)]">10-K · 10-Q · 8-K/A · .xlsx</span>
              </div>
              <h3 className="text-xl font-bold">{isVi ? "Hồ sơ US SEC trực tiếp & Phân tích tài chính chuyên sâu" : "Live SEC EDGAR & Financial Modeling Studio"}</h3>
              <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">
                {isVi
                  ? "Khám phá trực tiếp 10-K/10-Q/8-K và bản điều chỉnh /A theo mốc ngày công bố, đọc dữ liệu Inline XBRL chính thức, lập lưới so sánh đa quý xuất Excel công thức sống (kiểm định bằng LibreOffice), phân rã biên lợi nhuận, kịch bản 5×5 và so sánh thay đổi thuyết minh."
                  : "Discover point-in-time 10-K/10-Q/8-K filings & /A amendments, read official Inline XBRL facts, build 8–12Q peer grids with live-formula openpyxl Excel exports (verified via LibreOffice), margin bridges, 5×5 sensitivity heatmaps, and filing redlines."}
              </p>
              <ul className="space-y-1.5 text-sm text-[var(--ink-secondary)] pl-4 list-disc m-0">
                <li>{isVi ? "490/490 (100%) vùng trích dẫn PDF đã kiểm tra mở lại chính xác trên PG17 c3d3e76" : "490/490 (100%) checked PDF citation spans reopened on PostgreSQL 17 (c3d3e76)"}</li>
                <li>{isVi ? "95,3% (143/150) xử lý cục bộ với 0 gọi LLM (P50 102,5 ms · P95 1,01 s · $0,033 suy luận)" : "95.3% (143/150) local execution with 0 LLM calls (102.5 ms P50 · 1.01 s P95 · $0.033 inference)"}</li>
                <li>{isVi ? "PostgreSQL 17 pgvector HNSW + GIN: 2,37 ms DB P50; Hybrid & Dense đều đạt 140/150 vs FTS 130/150 (55b8de9)" : "PostgreSQL 17 pgvector HNSW + GIN: 2.37 ms DB P50; Hybrid & Dense each passed 140/150 vs. 130/150 FTS-only (55b8de9)"}</li>
              </ul>
            </div>
            <div className="flex items-center gap-3 pt-3 border-t border-[var(--border-default)]">
              <Button variant="secondary" size="sm" onClick={() => onNavigate("/how-it-works/us-sec")}>
                {isVi ? "Xem luồng US SEC" : "Explore US SEC pipeline"} <ArrowRight className="w-3.5 h-3.5" />
              </Button>
              <Button variant="ghost" size="sm" onClick={() => onTryQuestion("What was Cisco Systems, Inc.'s FY2026 free cash flow?", "frozen")}>
                {isVi ? "Thử FCF Cisco" : "Try Cisco FCF"}
              </Button>
            </div>
          </SpotlightPanel>

          <SpotlightPanel className="p-6 flex flex-col justify-between gap-5">
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <Badge tone="positive"><ScanText className="w-3 h-3" /> Vietnam VAS · PaddleOCR v5</Badge>
                <span className="text-xs font-mono-code text-[var(--ink-muted)]">TT200 · TT49 · TT210</span>
              </div>
              <h3 className="text-xl font-bold">{isVi ? "Trí tuệ BCTC Việt Nam: PDF Văn bản + OCR Ngoại tuyến" : "Vietnamese Statement Intelligence: Native + Offline OCR"}</h3>
              <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">
                {isVi
                  ? "Bóc tách trực tiếp bảng CĐKT, KQKD và LCTT cho doanh nghiệp (TT200), ngân hàng (TT49) và chứng khoán (TT210). Tự động chuyển sang PaddleOCR v5 cục bộ khi gặp PDF scan ảnh — kèm phát hiện vùng bôi đen che số, 6 đẳng thức VAS và cắt ảnh ô gốc."
                  : "Extracts multi-column VAS statements across corporate (TT200), banking (TT49), and brokerage (TT210) PDFs. Automatically engages offline CPU PaddleOCR v5 on scanned filings with dark-redaction detection, 6 VAS equations, and cropped cell PNGs."}
              </p>
              <ul className="space-y-1.5 text-sm text-[var(--ink-secondary)] pl-4 list-disc m-0">
                <li>{isVi ? "97,5% (78/80: 50 dev + 30 validation đã tiếp xúc) trên PostgreSQL 17 ở chi phí LLM $0,00" : "97.5% (78/80: 50 dev + 30 previously exposed validation) on live PostgreSQL 17 at $0.00 LLM cost"}</li>
                <li>{isVi ? "100% mở lại PDF bbox (106/106) · 100% tính toán (24/24) · 12/12 dừng đúng (F1=1,00)" : "100% PDF bbox reopen (106/106) · 100% Decimal math (24/24) · 12/12 withheld (F1=1.00)"}</li>
                <li>{isVi ? "Cache PG17 (111/111 hit) giảm độ trễ PDF scan từ 370,5 s (OCR lạnh) xuống 28,2 ms" : "PG17 cache (111/111 hits) lowers scanned PDF lookup latency from 370.5 s (cold OCR) to 28.2 ms"}</li>
              </ul>
            </div>
            <div className="flex items-center gap-3 pt-3 border-t border-[var(--border-default)]">
              <Button variant="secondary" size="sm" onClick={() => onNavigate("/how-it-works/vietnam")}>
                {isVi ? "Xem luồng Việt Nam" : "Explore Vietnam pipeline"} <ArrowRight className="w-3.5 h-3.5" />
              </Button>
              <Button variant="ghost" size="sm" onClick={() => onTryQuestion("So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB", "vn_filings")}>
                {isVi ? "Thử VCB vs TCB" : "Try VCB vs TCB"}
              </Button>
            </div>
          </SpotlightPanel>
        </div>

        {/* 4 Engineering & Deployment Surfaces */}
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          {DEPLOYMENT_SURFACES.map((s) => (
            <Panel key={s.id} className="p-5 flex flex-col justify-between gap-3">
              <div className="space-y-2">
                <Badge tone="neutral">{s.badge}</Badge>
                <h3 className="text-sm font-bold text-[var(--ink-primary)]">{isVi ? s.titleVi : s.titleEn}</h3>
                <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">{isVi ? s.descVi : s.descEn}</p>
              </div>
              <div className="pt-2 border-t border-[var(--border-default)] font-mono-code text-[10.5px] text-[var(--ink-muted)] truncate">
                {s.meta}
              </div>
            </Panel>
          ))}
        </div>

        {/* Native 10-Tool MCP Server Spotlight */}
        <Panel className="p-6 space-y-5">
          <div className="flex items-start justify-between gap-4 flex-wrap">
            <div className="space-y-1.5 max-w-[700px]">
              <div className="flex items-center gap-2 flex-wrap">
                <Badge tone="brand"><Terminal className="w-3 h-3" /> Model Context Protocol (MCP)</Badge>
                <Badge tone="neutral">PostgreSQL 17 + pgvector HNSW</Badge>
                <Badge tone="neutral">Enterprise OIDC / RBAC</Badge>
              </div>
              <h3 className="text-xl font-bold text-[var(--ink-primary)]">
                {isVi ? "Kết nối thẳng động cơ kiểm chứng FiSco vào Claude, Cursor và AI Agent qua MCP" : "Plug FiSco's verified financial tools directly into Claude, Cursor & autonomous agents"}
              </h3>
              <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">
                {isVi
                  ? "FiSco tích hợp sẵn máy chủ stdio MCP chuẩn JSON-RPC / FastMCP với 10 công cụ tài chính chuyên biệt cho cả US SEC và Việt Nam VAS — chia sẻ cùng SourceCache SHA-256, giới hạn 2 req/s và khóa mốc cutoff."
                  : "Ships a standards-compliant stdio MCP server exposing 10 typed financial research tools across U.S. SEC and Vietnam VAS — sharing the exact SHA-256 SourceCache, 2 req/s rate limit, and cutoff enforcement."}
              </p>
            </div>
            <Button variant="secondary" size="sm" onClick={() => onNavigate("/architecture")}>
              {isVi ? "Xem kiến trúc & cấu hình MCP" : "Inspect MCP & Architecture"} <ArrowRight className="w-3.5 h-3.5" />
            </Button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5">
            {MCP_TOOLS.map((tool) => (
              <div
                key={tool.name}
                className="p-3 rounded-[9px] border border-[var(--border-default)] bg-[var(--bg-subtle)]/70 space-y-1 hover:border-[var(--brand-accent)]/60 transition-colors"
              >
                <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--brand-accent)]">{tool.group}</div>
                <div className="font-mono-code text-[11.5px] font-bold text-[var(--ink-primary)] break-all">{tool.name}</div>
                <p className="text-[11px] leading-snug text-[var(--ink-muted)] m-0">{isVi ? tool.descVi : tool.descEn}</p>
              </div>
            ))}
          </div>
        </Panel>
      </section>

      {/* Interactive 5-Stage Pipeline Explorer with Live Animated Beam Strip */}
      <section className="max-w-[1280px] mx-auto px-6 space-y-6">
        <div className="flex items-end justify-between gap-4 flex-wrap">
          <div className="max-w-[680px] space-y-2">
            <div className="text-xs font-semibold uppercase tracking-[0.09em] text-[var(--brand-accent)]">
              {isVi ? "Kiến trúc & Cơ chế vận hành minh bạch" : "System architecture & execution pipeline"}
            </div>
            <h2 className="font-editorial text-[32px] font-bold tracking-tight">
              {isVi ? "Tách bạch tính toán tất định khỏi ngôn ngữ suy diễn." : "Separating deterministic math from probabilistic generation."}
            </h2>
          </div>
          <Button variant="primary" size="sm" onClick={() => onNavigate("/architecture")}>
            <Layers className="w-4 h-4" /> {isVi ? "Mở Sơ đồ Kiến trúc 6 lớp" : "Open 6-Blueprint Architecture"} <ArrowRight className="w-3.5 h-3.5" />
          </Button>
        </div>

        {/* Live Animated End-to-End Verification Beam Strip */}
        <div className="fisco-tina-stage px-5 py-4">
          <div className="relative z-10 overflow-x-auto">
            <svg viewBox="0 0 1160 96" className="w-full min-w-[760px] h-auto block" role="img" aria-label="Live end-to-end verification flow">
              <defs>
                <linearGradient id="fiscoBeamGrad" x1="0%" y1="0%" x2="100%" y2="0%">
                  <stop offset="0%" stopColor="#68d3b4" />
                  <stop offset="50%" stopColor="#e4b563" />
                  <stop offset="100%" stopColor="#68d3b4" />
                </linearGradient>
              </defs>
              {[
                [206, 242],
                [442, 478],
                [678, 714],
                [914, 950],
              ].map(([x1, x2], idx) => (
                <g key={idx}>
                  <line x1={x1} y1="48" x2={x2} y2="48" stroke="rgba(148,163,184,0.28)" strokeWidth="2" />
                  <line x1={x1} y1="48" x2={x2} y2="48" stroke="url(#fiscoBeamGrad)" strokeWidth="2.5" strokeLinecap="round" className="fisco-live-beam" />
                </g>
              ))}
              {[
                { x: 10, n: "01", t: isVi ? "LangGraph Router" : "LangGraph Router", s: "FAST · RESEARCH · STOP" },
                { x: 246, n: "02", t: isVi ? "Mốc ngày Cutoff" : "Cutoff Control", s: "filed <= knowledge_as_of" },
                { x: 482, n: "03", t: isVi ? "PG17 Lai & OCR v5" : "PG17 Hybrid & OCR", s: "HNSW + GIN + RRF · BBox" },
                { x: 718, n: "04", t: "Python Decimal", s: isVi ? "Khóa dấu, đơn vị & kỳ" : "Sign, unit & period lock" },
                { x: 954, n: "05", t: isVi ? "Cổng kiểm định" : "Fail-Closed Gate", s: isVi ? "Mở trang PDF.js" : "PDF.js [Source N]" },
              ].map((node, i) => {
                const isHot = activeStage === i;
                return (
                  <g
                    key={node.n}
                    onClick={() => setActiveStage(i)}
                    style={{ cursor: "pointer" }}
                  >
                    <rect
                      x={node.x}
                      y="14"
                      width="196"
                      height="68"
                      rx="10"
                      fill={isHot ? "rgba(20, 92, 79, 0.42)" : "rgba(255, 255, 255, 0.04)"}
                      stroke={isHot ? "#68d3b4" : "rgba(255, 255, 255, 0.14)"}
                      strokeWidth={isHot ? "1.6" : "1"}
                    />
                    <text x={node.x + 14} y="36" fill="#68d3b4" fontSize="10.5" fontFamily="IBM Plex Mono, Consolas, monospace" fontWeight="700">
                      {node.n}
                    </text>
                    <text x={node.x + 38} y="36" fill="#f8fafc" fontSize="12.5" fontFamily="Inter, Segoe UI, sans-serif" fontWeight="700">
                      {node.t}
                    </text>
                    <text x={node.x + 14} y="60" fill="#94a3b8" fontSize="11" fontFamily="IBM Plex Mono, Consolas, monospace">
                      {node.s}
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>
        </div>

        <Panel className="grid grid-cols-12 overflow-hidden">
          <div className="col-span-12 md:col-span-5 border-b md:border-b-0 md:border-r border-[var(--border-default)] divide-y divide-[var(--border-default)]">
            {stages.map((st, idx) => (
              <button
                key={st.num}
                type="button"
                onClick={() => setActiveStage(idx)}
                className={`relative w-full text-left px-5 py-4 border-0 cursor-pointer transition-colors ${
                  activeStage === idx
                    ? "bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)]"
                    : "bg-transparent text-[var(--ink-primary)] hover:bg-[var(--bg-hover)]"
                }`}
              >
                {activeStage === idx && (
                  <motion.span
                    layoutId="pipeline-active-rail"
                    transition={ARC_MOTION.spring.morph}
                    className="absolute left-0 top-0 bottom-0 w-[3px] bg-[var(--brand-accent)]"
                  />
                )}
                <div className="flex items-center gap-3">
                  <span className="font-mono-code text-xs font-bold opacity-75">{st.num}</span>
                  <span className="text-sm font-semibold">{st.title}</span>
                </div>
              </button>
            ))}
          </div>
          <div className="col-span-12 md:col-span-7 p-7 flex flex-col justify-between gap-5 bg-[var(--bg-surface)]">
            <AnimatedSwap swapKey={activeStage} direction="x" className="space-y-4">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <Badge tone="brand">Stage {stages[activeStage].num}</Badge>
                <span className="text-[11px] font-mono-code text-[var(--ink-muted)]">{stages[activeStage].module}</span>
              </div>
              <h3 className="text-xl font-bold text-[var(--ink-primary)]">{stages[activeStage].title}</h3>
              <p className="text-[15px] leading-relaxed text-[var(--ink-secondary)] m-0">{stages[activeStage].desc}</p>
              <div className="p-4 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] font-mono-code text-xs text-[var(--ink-primary)]">
                {stages[activeStage].detail}
              </div>
            </AnimatedSwap>
            <div className="pt-3 border-t border-[var(--border-default)] flex items-center justify-between gap-2 flex-wrap text-xs text-[var(--ink-muted)]">
              <span>{isVi ? "Xem đủ 6 sơ đồ: LangGraph, Tìm kiếm lai PG17, Recovery 2 tầng, Live SEC, OCR & MCP" : "Inspect all 6 blueprints: LangGraph, PG17 Hybrid, Recovery, Live SEC, OCR & MCP"}</span>
              <Button variant="ghost" size="sm" onClick={() => onNavigate("/architecture")}>
                {isVi ? "Khám phá kiến trúc 6 lớp" : "Explore 6 blueprints"} <ArrowRight className="w-3.5 h-3.5" />
              </Button>
            </div>
          </div>
        </Panel>
      </section>

      {/* Executive Telemetry Spotlight + Grounded V2 Benchmark Disclosure */}
      <section className="max-w-[1280px] mx-auto px-6 space-y-6">
        <div className="flex items-end justify-between gap-4 flex-wrap">
          <div className="max-w-[740px] space-y-2">
            <div className="text-xs font-semibold uppercase tracking-[0.09em] text-[var(--brand-accent)]">
              {isVi ? "Kết quả Đánh giá Thực nghiệm · c3d3e76 / fe8f2e4 / 55b8de9" : "Measured Evaluation Summary · c3d3e76 / fe8f2e4 / 55b8de9"}
            </div>
            <h2 className="font-editorial text-[32px] font-bold tracking-tight">
              {isVi
                ? `${COVERAGE_SUMMARY.combinedQuantified} / ${COVERAGE_SUMMARY.totalMetrics} chỉ số định lượng thực đo — minh bạch độ chính xác, độ trễ PG17 và chi phí suy luận.`
                : `${COVERAGE_SUMMARY.combinedQuantified} / ${COVERAGE_SUMMARY.totalMetrics} distinct metrics quantified — transparent accuracy, PG17 latency, and inference cost.`}
            </h2>
          </div>
          <Button variant="primary" size="sm" onClick={() => onNavigate("/benchmarks")}>
            <BarChart3 className="w-4 h-4" />
            {isVi ? `Mở Trung tâm ${COVERAGE_SUMMARY.totalMetrics} chỉ số` : `Explore All ${COVERAGE_SUMMARY.totalMetrics} Metrics`} <ArrowRight className="w-3.5 h-3.5" />
          </Button>
        </div>

        {/* Obsidian-Teal Bento Summary of Measured Evaluation Metrics */}
        <div className="fisco-tina-stage p-6 md:p-7 space-y-5">
          <div className="fisco-tina-glow" aria-hidden="true" />
          <div className="fisco-tina-grid" aria-hidden="true" />

          <div className="relative z-10 flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[#145c4f]/50 border border-[#91d7be]/35 text-[11px] font-semibold text-[#b5e8d1]">
                <Sparkles className="w-3.5 h-3.5" />
                {isVi ? "Bản chạy thực đo c3d3e76 / fe8f2e4 · PostgreSQL 17" : "Measured c3d3e76 / fe8f2e4 Runs · Live PostgreSQL 17"}
              </span>
              <span className="text-xs font-mono-code text-[#94a3b8]">
                {isVi ? "230 câu (SEC150 + VN80) · 0 lỗi runtime · Chi phí suy luận $0,033029" : "230 queries (SEC150 + VN80) · 0 runtime crashes · $0.033029 inference cost"}
              </span>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("/benchmarks")}
              className="text-xs font-semibold text-[#91d7be] hover:text-white inline-flex items-center gap-1 bg-transparent border-0 cursor-pointer transition-colors"
            >
              {isVi ? `Xem bảng đủ ${COVERAGE_SUMMARY.totalMetrics} chỉ số & hạn chế` : `Inspect all ${COVERAGE_SUMMARY.totalMetrics} metrics & limitations`} <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="relative z-10 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {[
              {
                icon: ShieldCheck,
                tag: isVi ? "Bằng chứng & Mở lại PDF" : "PDF Evidence & Span Reopening",
                stat: "100%",
                accent: "#68d3b4",
                sub: isVi ? "490/490 SEC PG17 (c3d3e76) · 106/106 VN80 PG17" : "490/490 SEC PG17 (c3d3e76) · 106/106 VN80 PG17",
                desc: isVi
                  ? "Mở lại nguyên văn vùng trích dẫn đã kiểm tra (SEC còn 1 tham chiếu chưa giải ở 04854 ngoài 490 vùng); trên VN80, độ chính xác hỗ trợ trích dẫn đạt 98/98 và phủ đủ trang gốc 68/68."
                  : "Verbatim reopening on checked PDF spans (SEC had 1 unresolved ref on 04854 outside the 490 spans); VN80 reached 98/98 citation support precision and 68/68 all-gold-page coverage.",
              },
              {
                icon: Calculator,
                tag: isVi ? "Toán tài chính Python Decimal" : "Deterministic Financial Reasoning",
                stat: "100%",
                accent: "#68d3b4",
                sub: isVi ? "VN80: 24/24 phép tính · 10/10 toán hạng · 66/66 chuẩn VAS" : "VN80: 24/24 calcs · 10/10 operands · 66/66 VAS checks",
                desc: isVi
                  ? "Trên VN80: khớp Công ty, Chỉ tiêu, Kỳ, Tiền tệ, Đơn vị & Phạm vi (66/66), Tỷ số (11/11), So sánh (5/5) & Biến động (8/8). Trên SEC150: độ chính xác số đạt 93/99 (93,94%)."
                  : "On VN80: matched company, metric, period, currency, scale & scope (66/66), ratios (11/11), comparisons (5/5) & variance (8/8). On SEC150: numeric accuracy reached 93/99 (93.94%).",
              },
              {
                icon: Lock,
                tag: isVi ? "An toàn Đóng & Dừng trả lời" : "Fail-Closed Safety & Withholding",
                stat: "F1 1.00",
                accent: "#e4b563",
                sub: isVi ? "VN80: 12/12 dừng đúng (10 ABSTAIN, 2 UNSUP) · 0/68 từ chối nhầm" : "VN80: 12/12 withheld (10 ABSTAIN, 2 UNSUP) · 0/68 false abstain",
                desc: isVi
                  ? "Chủ động dừng đúng toàn bộ 12 câu hỏi bẫy ngày chốt, năm tương lai, phạm vi và tư vấn đầu tư trên VN80; 0/230 lỗi runtime trên cả hai bộ."
                  : "Correctly withheld all 12 cutoff, future-year, scope & advisory traps on VN80; 0/230 runtime or transport exceptions across both suites.",
              },
              {
                icon: Database,
                tag: isVi ? "PostgreSQL 17 HNSW & Cache" : "PostgreSQL 17 HNSW & Cache",
                stat: "2.37 ms",
                accent: "#6ea8ff",
                sub: isVi ? "DB P50 · HNSW 7,61 ms · GIN 1,79 ms · c=1: 35,7 QPS" : "DB P50 · HNSW 7.61 ms · GIN 1.79 ms · c=1: 35.7 QPS",
                desc: isVi
                  ? "Cache PG17 VN80 (111/111 hit) giảm độ trễ PDF scan từ 370,5 s xuống 28,2 ms; trong ablation SEC 55b8de9, Hybrid và Dense đều đạt 140/150 so với 130/150 khi chỉ dùng FTS."
                  : "VN80 PG17 cache (111/111 hits) lowers scanned PDF lookup from 370.5 s to 28.2 ms; in the 55b8de9 SEC ablation, Hybrid and Dense each passed 140/150 vs. 130/150 for FTS-only.",
              },
              {
                icon: Gauge,
                tag: isVi ? "Custom RAG đủ 230/230 (55b8de9)" : "Full 230/230 Custom RAG (55b8de9)",
                stat: "96.25%",
                accent: "#68d3b4",
                sub: isVi ? "Precision 96,25% · Recall 94,80% · Faithfulness 83,60%" : "Precision 96.25% · Recall 94.80% · Faithfulness 83.60%",
                desc: isVi
                  ? "Đánh giá trên dự đoán PG17 SEC c3d3e76 (Precision 94,69%, Recall 94,87%, Faithfulness 89,26%) & VN80 fe8f2e4 (Precision 99,17%, Recall 94,69%, Faithfulness 71,11%); Faithfulness tính trên 218 câu phát hành."
                  : "Evaluated on PG17 predictions SEC c3d3e76 (94.69% Prec, 94.87% Rec, 89.26% Faith) & VN80 fe8f2e4 (99.17% Prec, 94.69% Rec, 71.11% Faith); Faithfulness covers 218 released answers.",
              },
              {
                icon: Zap,
                tag: isVi ? "Hiệu quả 0-LLM & Chi phí suy luận" : "Zero-LLM Execution & Inference Cost",
                stat: "$0.033",
                accent: "#e4b563",
                sub: isVi ? "SEC PG17 95,3% 0-LLM ($0,033029) · VN80 100% 0-LLM ($0,00)" : "SEC PG17 95.3% 0-LLM ($0.033029) · VN80 100% 0-LLM ($0.00)",
                desc: isVi
                  ? "Chỉ 7 lượt gọi Groq cho đủ 150 câu SEC PG17 c3d3e76 (P50 102 ms, P95 1,01 s) và 0 lượt gọi cho 80 câu VN80 (P50 30,3 ms). Chi phí giám khảo đánh giá tách riêng."
                  : "Only 7 Groq calls across 150 SEC PG17 c3d3e76 queries (102 ms P50, 1.01 s P95) and 0 calls across 80 VN80 queries (30.3 ms P50). Evaluation judge spend tracked separately.",
              },
            ].map((card) => {
              const Icon = card.icon;
              return (
                <div
                  key={card.tag}
                  className="fisco-tina-card p-4.5 flex flex-col justify-between gap-3 hover:border-[#91d7be]/35 transition-colors"
                >
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] font-semibold uppercase tracking-wider text-[#94a3b8] inline-flex items-center gap-1.5">
                        <Icon className="w-3.5 h-3.5" style={{ color: card.accent }} />
                        {card.tag}
                      </span>
                    </div>
                    <div className="text-[30px] font-bold tabular-nums tracking-tight leading-none text-white">
                      {card.stat}
                    </div>
                    <div className="text-[11.5px] font-mono-code font-semibold" style={{ color: card.accent }}>
                      {card.sub}
                    </div>
                  </div>
                  <p className="text-xs text-[#cbd5e1] leading-relaxed m-0">{card.desc}</p>
                </div>
              );
            })}
          </div>
        </div>

        {/* Grounded V2 & VN80 Benchmark Comparison Chart + Transparent Disclosure */}
        <Panel className="p-6 space-y-5">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div>
              <h3 className="text-base font-bold text-[var(--ink-primary)]">
                {isVi ? "Đối chiếu Grounded V2 (SEC150) & VN80 trên c3d3e76 / fe8f2e4" : "Grounded V2 (SEC150) & VN80 Accuracy Comparison on c3d3e76 / fe8f2e4"}
              </h3>
              <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
                {isVi
                  ? "So sánh minh bạch cả PG17 Primary, Local Frozen Control, Val45, M6 Strict và Holdout45 lần đầu."
                  : "Side-by-side disclosure across PG17 Primary, Local Frozen Control, Val45, M6 Strict, and first-exposure Holdout45."}
              </p>
            </div>
            <Badge tone="brand">{COVERAGE_SUMMARY.combinedQuantified} / {COVERAGE_SUMMARY.totalMetrics} Metrics Quantified</Badge>
          </div>

          <BenchmarkBarChart
            dark={dark}
            items={[
              { label: isVi ? "VN80 · PostgreSQL 17 (80 · $0 LLM)" : "VN80 · PostgreSQL 17 (80 · $0 LLM)", num: 78, den: 80, tone: "positive" },
              { label: isVi ? "SEC150 Val45 · PG17 & Local (0 hồi quy)" : "SEC150 Val45 · PG17 & Local (0 reg.)", num: 43, den: 45, tone: "positive" },
              { label: isVi ? "SEC150 · Local fe8f2e4 (Grounded V2)" : "SEC150 · Local fe8f2e4 (Grounded V2)", num: 140, den: 150, tone: "positive" },
              { label: isVi ? "SEC150 · PG17 c3d3e76 (Grounded V2)" : "SEC150 · PG17 c3d3e76 (Grounded V2)", num: 140, den: 150, tone: "positive" },
              { label: isVi ? "SEC150 · M6 Strict · PG17 c3d3e76 (PG17 cũ 36)" : "SEC150 · M6 Strict · PG17 c3d3e76 (Earlier PG17 36)", num: 55, den: 150, tone: "default" },
              { label: isVi ? "Holdout45 Lần đầu (Chưa tiếp xúc)" : "Original Holdout45 (1st Exposure)", num: 13, den: 45, tone: "warning" },
            ]}
          />

          <div className="p-3.5 rounded-[9px] bg-[var(--warning-bg)] border border-[var(--warning-border)] text-xs text-[var(--warning)] flex items-start gap-2.5 leading-relaxed">
            <Info className="w-4 h-4 shrink-0 mt-0.5" />
            <span>
              {isVi
                ? "PostgreSQL 17 đạt 140/150 trên FinanceBench ở c3d3e76, tăng 19 câu so với fe8f2e4. Các câu hỏi đã được dùng trong quá trình phát triển. Điểm holdout lần đầu là 13/45."
                : "PostgreSQL 17 passed 140/150 FinanceBench questions at c3d3e76, up 19 from fe8f2e4. All questions had been seen during development. The first-exposure holdout score was 13/45."}
            </span>
          </div>
        </Panel>
      </section>

      {/* Practical FAQ Accordion */}
      <section className="max-w-[960px] mx-auto px-6 space-y-6">
        <div className="space-y-2">
          <div className="text-xs font-semibold uppercase tracking-[0.09em] text-[var(--brand-accent)]">FAQ</div>
          <h2 className="font-editorial text-[30px] font-bold tracking-tight">
            {isVi ? "Câu hỏi thường gặp" : "Frequently asked questions"}
          </h2>
        </div>
        <div className="divide-y divide-[var(--border-default)] border-y border-[var(--border-default)]">
          {faqs.map((item, idx) => {
            const isOpen = openFaq === idx;
            return (
              <div key={item.q}>
                <button
                  type="button"
                  aria-expanded={isOpen}
                  onClick={() => setOpenFaq(isOpen ? null : idx)}
                  className="w-full py-4.5 flex items-center justify-between gap-4 text-left bg-transparent border-0 cursor-pointer group"
                >
                  <span className="text-[15px] font-semibold text-[var(--ink-primary)] group-hover:text-[var(--brand-accent)] transition-colors">{item.q}</span>
                  <ChevronDown className={`w-4 h-4 text-[var(--ink-muted)] transition-transform duration-200 shrink-0 ${isOpen ? "rotate-180 text-[var(--brand-accent)]" : ""}`} />
                </button>
                <AnimatePresence initial={false}>
                  {isOpen && (
                    <motion.div
                      initial={{ height: 0, opacity: 0 }}
                      animate={{ height: "auto", opacity: 1 }}
                      exit={{ height: 0, opacity: 0, transition: { duration: 0.15 } }}
                      transition={ARC_MOTION.spring.smooth}
                      style={{ overflow: "hidden" }}
                    >
                      <p className="pb-4 text-sm leading-relaxed text-[var(--ink-secondary)] max-w-[820px] m-0">{item.a}</p>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            );
          })}
        </div>
      </section>

      {/* Atmospheric Closing CTA */}
      <section className="max-w-[1280px] mx-auto px-6">
        <div className="fisco-tina-stage p-9 flex items-center justify-between gap-6 flex-wrap">
          <div className="fisco-tina-grid" aria-hidden="true" />
          <div className="relative z-10 space-y-2 max-w-[700px]">
            <div className="inline-flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.09em] text-[#91d7be]">
              <span className="w-1.5 h-1.5 rounded-full bg-[#68d3b4]" />
              {isVi ? "Sẵn sàng nghiên cứu cục bộ · Không rò rỉ dữ liệu" : "Ready on your local workspace · Zero data leakage"}
            </div>
            <h2 className="font-editorial text-[30px] font-bold tracking-tight text-white">
              {isVi ? "Bắt đầu kiểm chứng báo cáo tài chính ngay trên dữ liệu cục bộ." : "Start verifying financial statements on your local workspace."}
            </h2>
            <p className="text-sm text-[#cbd5e1] m-0">
              {isVi
                ? `${(workspace?.documents || 0) + vnSources.length} tài liệu cục bộ sẵn sàng. Tự kéo SEC EDGAR / HOSE khi thiếu hoặc tải PDF/ảnh chụp để OCR ngoại tuyến.`
                : `${(workspace?.documents || 0) + vnSources.length} local filings ready in this workspace. Auto-fetch missing SEC/HOSE filings or upload PDFs & table photos for offline OCR.`}
            </p>
          </div>
          <div className="relative z-10 flex items-center gap-3">
            <button
              type="button"
              onClick={() => onNavigate("/architecture")}
              className="h-11 px-5 rounded-[9px] bg-white/[0.08] hover:bg-white/[0.15] text-white border border-white/15 text-sm font-semibold cursor-pointer transition-colors"
            >
              {isVi ? "Xem Kiến trúc 6 lớp" : "Explore 6 Blueprints"}
            </button>
            <button
              type="button"
              onClick={() => onNavigate("/workspace/research")}
              className="h-11 px-5 rounded-[9px] bg-white hover:bg-[#e8f5ef] text-[#0b1419] border-0 text-sm font-bold inline-flex items-center gap-2 cursor-pointer transition-colors"
            >
              {tr(lang, "openWorkspace")} <ArrowRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
