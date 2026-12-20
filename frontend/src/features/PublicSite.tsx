import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, LayoutGroup, motion, useReducedMotion, useScroll, useSpring } from "motion/react";
import { type ColumnDef } from "@tanstack/react-table";
import {
  ArrowRight,
  ArrowUp,
  ChevronDown,
  CheckCircle2,
  ShieldCheck,
  FileText,
  Layers,
  Globe,
  Sun,
  Moon,
  AlertTriangle,
  ScanText,
  Terminal,
  Zap,
  Info,
  GitBranch,
  Database,
  Scale,
  Calculator,
  Lock,
  MessageSquareText,
  Gauge,
  Cpu,
  BarChart3,
  Activity,
  Sparkles,
} from "lucide-react";
import {
  BENCHMARKS,
  CHANGELOG_ENTRIES,
  DEPLOYMENT_SURFACES,
  DISPOSITION_GUIDE,
  DOCS_ARTICLES,
  FINANCIAL_GLOSSARY,
  MCP_TOOLS,
  REAL_WORKED_SCENARIOS,
  RECORDED_PROOF_CASES,
  SYNTHETIC_EXAMPLES,
} from "@/data/content";
import {
  ALL_121_METRICS,
  COST_LEDGER_ROWS,
  COVERAGE_SUMMARY,
  CUSTOM_RAGAS4_COHORTS,
  GROUNDED_V2_MATRIX,
  METRIC_CATEGORIES,
  PG17_DB_BENCHMARKS,
  RANKED_RETRIEVAL_COMPARISON,
  RERANK_AB_COMPARISON,
  type MetricStatus,
} from "@/data/benchmarks121";
import { type Lang, tr } from "@/lib/i18n";
import { type VnSourceItem, type VnTop50Company, type WorkspaceInfo } from "@/lib/api";
import { Badge, BrandMark, Button, HighlightedExcerpt, Input, Panel } from "@/components/ui/primitives";
import { FinancialTable } from "@/components/FinancialTable";
import { BenchmarkBarChart, GroupedMetricChart } from "@/components/FinancialChart";
import {
  AnimatedSwap,
  ARC_MOTION,
  GlidingTabBar,
  ProofStatsBand,
  SegmentedPill,
  SelectableBox,
  SelectionDot,
} from "@/components/ArcMotion";
import { ArchitectureExplorer } from "@/features/ArchitectureExplorer";

interface PublicNavProps {
  route: string;
  lang: Lang;
  dark: boolean;
  copilotOpen: boolean;
  onToggleCopilot: () => void;
  onNavigate: (r: string) => void;
  onToggleLang: () => void;
  onToggleTheme: () => void;
}

function SpotlightPanel({
  className = "",
  children,
}: {
  className?: string;
  children: React.ReactNode;
}) {
  const onMove = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    e.currentTarget.style.setProperty("--mx", `${(e.clientX - rect.left).toFixed(0)}px`);
    e.currentTarget.style.setProperty("--my", `${(e.clientY - rect.top).toFixed(0)}px`);
  }, []);
  return (
    <div
      onMouseMove={onMove}
      className={`fisco-spotlight-card fisco-rim-card rounded-[12px] border border-[var(--border-default)] bg-[var(--bg-surface)] ${className}`}
    >
      {children}
    </div>
  );
}

export function PublicHeader({ route, lang, dark, copilotOpen, onToggleCopilot, onNavigate, onToggleLang, onToggleTheme }: PublicNavProps) {
  const [openMenu, setOpenMenu] = useState<string | null>(null);
  const [scrolled, setScrolled] = useState(false);
  const reduce = useReducedMotion();
  const { scrollYProgress } = useScroll();
  const scaleX = useSpring(scrollYProgress, { stiffness: 260, damping: 32, restDelta: 0.001 });
  const isVi = lang === "vi";

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    if (!openMenu) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpenMenu(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openMenu]);

  const dropdowns = [
    {
      id: "how",
      label: tr(lang, "navHowItWorks"),
      items: [
        { route: "/how-it-works/us-sec", title: tr(lang, "navUsSec"), sub: isVi ? "EDGAR · XBRL · 10-K/10-Q/8-K & So sánh chính sách" : "EDGAR · XBRL · 10-K/10-Q/8-K & Policy Replay" },
        { route: "/how-it-works/vietnam", title: tr(lang, "navVietnam"), sub: isVi ? "VAS TT200/49/210 · OCR v5 · Cutoff & Tọa độ ô" : "VAS TT200/49/210 · OCR v5 · Cutoff & Cell BBox" },
        { route: "/coverage", title: tr(lang, "navCoverage"), sub: isVi ? "Kho dữ liệu thực tế & kiến trúc triển khai" : "Live inventory & deployment surfaces" },
      ],
    },
    {
      id: "tech",
      label: tr(lang, "navTechnology"),
      items: [
        { route: "/architecture", title: tr(lang, "navArchitecture"), sub: isVi ? "6 sơ đồ: LangGraph, PG17 Lai, Recovery & MCP" : "6 blueprints: LangGraph, PG17 Hybrid, Recovery & MCP" },
        { route: "/methodology", title: tr(lang, "navMethodology"), sub: isVi ? "Decimal tất định, xử lý xung đột & 5 trạng thái" : "Decimal engine, conflict guards & 5 dispositions" },
        { route: "/privacy", title: tr(lang, "navPrivacy"), sub: isVi ? "Kiến trúc cục bộ, CSP & 4 vùng tin cậy" : "Local-first, CSP & 4 trust boundaries" },
      ],
    },
    {
      id: "res",
      label: tr(lang, "navResources"),
      items: [
        { route: "/examples", title: tr(lang, "navExamples"), sub: isVi ? "12 tình huống phân tích tài chính minh họa" : "12 illustrated financial research examples" },
        { route: "/docs", title: tr(lang, "navDocs"), sub: isVi ? "Hướng dẫn thực hành & quy trình tra cứu" : "User guides & research workflows" },
        { route: "/glossary", title: tr(lang, "navGlossary"), sub: isVi ? "Từ điển chỉ tiêu & công thức chuẩn" : "Standard metrics & formulas" },
        { route: "/about", title: tr(lang, "navAbout"), sub: isVi ? "Nguyên tắc AI có trách nhiệm & giới hạn" : "Responsible AI principles & limits" },
        { route: "/changelog", title: tr(lang, "navChangelog"), sub: isVi ? "Lịch sử phát hành & cột mốc" : "Release history & milestones" },
      ],
    },
  ];

  return (
    <header
      data-scrolled={scrolled ? "true" : "false"}
      className="fisco-header-bar sticky top-0 z-30 h-16 border-b border-[var(--border-default)] bg-[var(--bg-canvas)]/92 backdrop-blur-md"
      onMouseLeave={() => setOpenMenu(null)}
    >
      {!reduce && (
        <motion.div
          aria-hidden="true"
          style={{ scaleX, transformOrigin: "0% 50%" }}
          className="pointer-events-none absolute left-0 right-0 bottom-0 h-[2px] bg-gradient-to-r from-[#145c4f] via-[#2a8b78] to-[#8d5c16]"
        />
      )}
      <div className="max-w-[1280px] h-full mx-auto px-6 flex items-center justify-between gap-6">
        <a
          href="#/"
          onClick={(e) => { e.preventDefault(); onNavigate("/"); }}
          className="flex items-center gap-2.5 text-[var(--ink-primary)] no-underline shrink-0 group"
        >
          <BrandMark size={26} className="transition-transform duration-200 group-hover:scale-[1.03]" />
          <span className="font-bold text-[17px] tracking-tight">FiSco</span>
        </a>

        <nav aria-label="Primary" className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => onNavigate("/")}
            className={`px-3 py-2 rounded-[8px] text-sm font-medium border-0 bg-transparent cursor-pointer transition-colors ${
              route === "/" ? "text-[var(--brand-accent)] font-semibold bg-[var(--brand-subtle)]/55" : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            {tr(lang, "navHome")}
          </button>

          {dropdowns.map((dd) => {
            const isActive = dd.items.some((i) => i.route === route);
            const isOpen = openMenu === dd.id;
            return (
              <div key={dd.id} className="relative" onMouseEnter={() => setOpenMenu(dd.id)}>
                <button
                  type="button"
                  aria-expanded={isOpen}
                  onClick={() => setOpenMenu(isOpen ? null : dd.id)}
                  className={`inline-flex items-center gap-1 px-3 py-2 rounded-[8px] text-sm font-medium border-0 bg-transparent cursor-pointer transition-colors ${
                    isActive
                      ? "text-[var(--brand-accent)] font-semibold bg-[var(--brand-subtle)]/55"
                      : isOpen
                        ? "text-[var(--ink-primary)] bg-[var(--bg-hover)]"
                        : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  {dd.label}
                  <ChevronDown className={`w-3.5 h-3.5 opacity-70 transition-transform duration-200 ${isOpen ? "rotate-180" : ""}`} />
                </button>
                <AnimatePresence>
                  {isOpen && (
                    <motion.div
                      initial={reduce ? { opacity: 0 } : { opacity: 0, y: -5, scale: 0.985 }}
                      animate={{ opacity: 1, y: 0, scale: 1 }}
                      exit={reduce ? { opacity: 0 } : { opacity: 0, y: -4, scale: 0.985, transition: { duration: 0.12 } }}
                      transition={reduce ? { duration: 0.08 } : ARC_MOTION.spring.smooth}
                      className="absolute left-0 top-full pt-2 w-[320px] z-40"
                    >
                      <div
                        style={{ boxShadow: "var(--shadow-floating)" }}
                        className="rounded-[12px] border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-1.5 space-y-0.5"
                      >
                        {dd.items.map((item) => {
                          const selected = route === item.route;
                          return (
                            <button
                              key={item.route}
                              type="button"
                              onClick={() => { setOpenMenu(null); onNavigate(item.route); }}
                              className={`w-full text-left px-3 py-2.5 rounded-[8px] border-0 cursor-pointer transition-colors ${
                                selected
                                  ? "bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)]"
                                  : "bg-transparent text-[var(--ink-primary)] hover:bg-[var(--bg-hover)]"
                              }`}
                            >
                              <div className="text-[13px] font-semibold flex items-center justify-between">
                                <span>{item.title}</span>
                                {selected && <span className="w-1.5 h-1.5 rounded-full bg-[var(--brand-accent)]" />}
                              </div>
                              <div className="text-[11.5px] text-[var(--ink-muted)] mt-0.5 leading-snug">{item.sub}</div>
                            </button>
                          );
                        })}
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            );
          })}

          <button
            type="button"
            onClick={() => onNavigate("/benchmarks")}
            className={`px-3 py-2 rounded-[8px] text-sm font-medium border-0 bg-transparent cursor-pointer transition-colors ${
              route === "/benchmarks" ? "text-[var(--brand-accent)] font-semibold bg-[var(--brand-subtle)]/55" : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            {tr(lang, "navBenchmarks")}
          </button>
        </nav>

        <div className="flex items-center gap-2 shrink-0">
          <Button
            variant={copilotOpen ? "primary" : "secondary"}
            size="sm"
            aria-expanded={copilotOpen}
            aria-label={isVi ? "Mở Trợ lý FiSco" : "Open FiSco Assistant"}
            onClick={onToggleCopilot}
          >
            <span className="w-1.5 h-1.5 rounded-full bg-[var(--positive)]" aria-hidden="true" />
            <MessageSquareText className="w-3.5 h-3.5" />
            <span>Copilot</span>
          </Button>
          <Button variant="ghost" size="sm" onClick={onToggleLang} aria-label="Switch language">
            <Globe className="w-4 h-4" />
            {lang.toUpperCase()}
          </Button>
          <Button variant="ghost" size="icon" onClick={onToggleTheme} aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}>
            {dark ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </Button>
          <Button variant="primary" size="sm" onClick={() => onNavigate("/workspace/research")}>
            {tr(lang, "openWorkspace")}
            <ArrowRight className="w-4 h-4" />
          </Button>
        </div>
      </div>
    </header>
  );
}

export function PublicFooter({ lang, onNavigate }: { lang: Lang; onNavigate: (r: string) => void }) {
  const isVi = lang === "vi";
  return (
    <footer className="border-t border-[var(--border-default)] bg-[var(--bg-surface)] mt-20">
      <div className="max-w-[1280px] mx-auto px-6 py-12 grid grid-cols-12 gap-8">
        <div className="col-span-4 space-y-3">
          <div className="flex items-center gap-2.5">
            <BrandMark size={22} />
            <span className="font-bold text-base">FiSco</span>
          </div>
          <p className="text-sm text-[var(--ink-secondary)] leading-relaxed max-w-xs">
            {isVi
              ? "Nền tảng nghiên cứu báo cáo tài chính Agentic RAG gắn bằng chứng gốc cho hồ sơ US SEC và BCTC Việt Nam (VAS)."
              : "Evidence-grounded Agentic RAG platform for U.S. SEC filings and Vietnamese VAS financial statements."}
          </p>
          <p className="text-[11.5px] text-[var(--ink-muted)] font-mono-code">
            LangGraph · PostgreSQL 17 · PaddleOCR v5 · MCP (10)
          </p>
        </div>
        <div className="col-span-2 space-y-2.5 text-sm">
          <div className="font-semibold text-[var(--ink-primary)]">{isVi ? "Sản phẩm" : "Product"}</div>
          {[
            ["/workspace/research", tr(lang, "openWorkspace")],
            ["/how-it-works/us-sec", tr(lang, "navUsSec")],
            ["/how-it-works/vietnam", tr(lang, "navVietnam")],
            ["/coverage", tr(lang, "navCoverage")],
          ].map(([r, lbl]) => (
            <button key={r} type="button" onClick={() => onNavigate(r)} className="block bg-transparent border-0 p-0 text-[var(--ink-secondary)] hover:text-[var(--brand-accent)] cursor-pointer text-left transition-colors">
              {lbl}
            </button>
          ))}
        </div>
        <div className="col-span-3 space-y-2.5 text-sm">
          <div className="font-semibold text-[var(--ink-primary)]">{isVi ? "Công nghệ & Đánh giá" : "Technology & Benchmarks"}</div>
          {[
            ["/architecture", tr(lang, "navArchitecture")],
            ["/methodology", tr(lang, "navMethodology")],
            ["/benchmarks", tr(lang, "navBenchmarks")],
            ["/privacy", tr(lang, "navPrivacy")],
          ].map(([r, lbl]) => (
            <button key={r} type="button" onClick={() => onNavigate(r)} className="block bg-transparent border-0 p-0 text-[var(--ink-secondary)] hover:text-[var(--brand-accent)] cursor-pointer text-left transition-colors">
              {lbl}
            </button>
          ))}
        </div>
        <div className="col-span-3 space-y-2.5 text-sm">
          <div className="font-semibold text-[var(--ink-primary)]">{isVi ? "Tài nguyên" : "Resources"}</div>
          {[
            ["/examples", tr(lang, "navExamples")],
            ["/docs", tr(lang, "navDocs")],
            ["/glossary", tr(lang, "navGlossary")],
            ["/about", tr(lang, "navAbout")],
            ["/changelog", tr(lang, "navChangelog")],
          ].map(([r, lbl]) => (
            <button key={r} type="button" onClick={() => onNavigate(r)} className="block bg-transparent border-0 p-0 text-[var(--ink-secondary)] hover:text-[var(--brand-accent)] cursor-pointer text-left transition-colors">
              {lbl}
            </button>
          ))}
        </div>
      </div>
      <div className="border-t border-[var(--border-default)] py-4 px-6">
        <div className="max-w-[1280px] mx-auto flex items-center justify-between text-xs text-[var(--ink-muted)]">
          <span>FiSco · {isVi ? "Nghiên cứu báo cáo tài chính có kiểm chứng — không phải khuyến nghị đầu tư." : "Verifiable financial filing research software — not investment advice."}</span>
          <span>EN · VI</span>
        </div>
      </div>
    </footer>
  );
}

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
            detail: isVi ? "Val30 30/30 (100%) · $0,00 LLM · P50 30,3 ms" : "Val30 30/30 (100%) · $0.00 LLM · 30.3 ms P50",
            context: isVi ? "106/106 tọa độ PDF · 24/24 tính toán · 12/12 chặn bẫy" : "106/106 PDF bboxes · 24/24 math · 12/12 traps (F1=1.0)",
            bars: [48, 68, 82, 92, 97, 100],
            tone: "teal",
          },
          {
            value: 93.3,
            decimals: 1,
            suffix: "%",
            label: isVi ? "FinanceBench SEC 150 · V2 (140/150)" : "FinanceBench SEC 150 · V2 (140/150)",
            detail: isVi ? "PG17 c3d3e76 · 95,3% 0-LLM · $0,033 tổng" : "PG17 c3d3e76 · 95.3% 0-LLM · $0.033 total",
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
            context: isVi ? "Hit@20 (fe8f2e4) +13,8 pts (52,8%) · FastAPI 35,7 QPS · 100% cache" : "Hit@20 (fe8f2e4) +13.8 pts (52.8%) · FastAPI 35.7 QPS · 100% cache",
            bars: [96, 88, 76, 62, 48, 34],
            tone: "teal",
          },
          {
            value: 99.2,
            decimals: 1,
            suffix: "%",
            label: isVi ? "Custom RAGAS Context Precision" : "Custom RAGAS Context Precision",
            detail: isVi ? "VN80 0,992 · SEC150 0,890 · Faithfulness 0,888" : "VN80 0.992 · SEC150 0.890 · Faithfulness 0.888",
            context: isVi ? "Đủ 230/230 PG17 (reasoning=medium) · 107/121 metric" : "Full 230/230 PG17 (medium) · 107/121 metrics audited",
            bars: [70, 82, 89, 90, 95, 99],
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
                <li>{isVi ? "492/492 (100%) vùng trích dẫn PDF gốc mở lại chính xác trên Local fe8f2e4" : "492/492 (100%) raw PDF citation spans reopened cleanly on Local fe8f2e4"}</li>
                <li>{isVi ? "95,3% (143/150) giải cục bộ 0 gọi LLM (P50 44,1 ms · tổng chi phí $0,032)" : "95.3% (143/150) local deterministic answers at 44.1 ms P50 ($0.032 total)"}</li>
                <li>{isVi ? "PostgreSQL 17 pgvector HNSW + GIN tăng Hit@20 (fe8f2e4) lên 52,8% (DB P50 2,37 ms)" : "PostgreSQL 17 pgvector HNSW + GIN boosted ranked Hit@20 (fe8f2e4) to 52.8% (2.37 ms DB P50)"}</li>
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
                <li>{isVi ? "97,5% (78/80 · Val30 30/30 = 100%) trên PostgreSQL 17 ở chi phí LLM $0,00" : "97.5% (78/80 · Val30 30/30 = 100%) on live PostgreSQL 17 at $0.00 LLM cost"}</li>
                <li>{isVi ? "100% mở lại PDF bbox (106/106) · 100% tính toán (24/24) · 12/12 chặn bẫy (F1=1,00)" : "100% PDF bbox reopen (106/106) · 100% Decimal math (24/24) · 12/12 traps (F1=1.00)"}</li>
                <li>{isVi ? "Cache PG17 (111/111 hit) giảm độ trễ PDF scan từ 370,5 s xuống 28,2 ms (13.150×)" : "PG17 cache (111/111 hits) cuts scanned PDF latency from 370.5s to 28.2 ms (13,150×)"}</li>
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
              {isVi ? "Kiểm định Thực nghiệm & Chỉ số Nổi bật · c3d3e76 / fe8f2e4 PostgreSQL 17" : "Verified Telemetry & Standout Benchmarks · c3d3e76 / fe8f2e4 PostgreSQL 17"}
            </div>
            <h2 className="font-editorial text-[32px] font-bold tracking-tight">
              {isVi
                ? "107 / 121 chỉ số định lượng thực đo — nổi bật ở độ tin cậy, tốc độ PG17 & chi phí gần $0."
                : "107 / 121 metrics empirically quantified — standout precision, PG17 speed & near-$0 cost."}
            </h2>
          </div>
          <Button variant="primary" size="sm" onClick={() => onNavigate("/benchmarks")}>
            <BarChart3 className="w-4 h-4" />
            {isVi ? "Mở Trung tâm 121 Metric đầy đủ" : "Explore Full 121-Metric Center"} <ArrowRight className="w-3.5 h-3.5" />
          </Button>
        </div>

        {/* High-Impact Obsidian-Teal Bento Showcase of Strongest Verified Metrics */}
        <div className="fisco-tina-stage p-6 md:p-7 space-y-5">
          <div className="fisco-tina-glow" aria-hidden="true" />
          <div className="fisco-tina-grid" aria-hidden="true" />

          <div className="relative z-10 flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[#145c4f]/50 border border-[#91d7be]/35 text-[11px] font-semibold text-[#b5e8d1]">
                <Sparkles className="w-3.5 h-3.5" />
                {isVi ? "Bản chạy thực đo c3d3e76 / fe8f2e4 · PostgreSQL 17 + Local Control" : "Profiled c3d3e76 / fe8f2e4 Run · Live PostgreSQL 17 + Local Control"}
              </span>
              <span className="text-xs font-mono-code text-[#94a3b8]">
                {isVi ? "230 câu (SEC150 + VN80) · 0 lỗi runtime · Tổng chi phí $0,72" : "230 queries (SEC150 + VN80) · 0 runtime crashes · $0.72 primary cost"}
              </span>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("/benchmarks")}
              className="text-xs font-semibold text-[#91d7be] hover:text-white inline-flex items-center gap-1 bg-transparent border-0 cursor-pointer transition-colors"
            >
              {isVi ? "Xem bảng đủ 121 metric & hạn chế" : "Inspect all 121 metrics & limitations"} <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="relative z-10 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {[
              {
                icon: ShieldCheck,
                tag: isVi ? "Bằng chứng & Trích dẫn PDF" : "PDF Evidence & Citation Lineage",
                stat: "100%",
                accent: "#68d3b4",
                sub: isVi ? "492/492 SEC Local · 106/106 VN80 PG17" : "492/492 SEC Local · 106/106 VN80 PG17",
                desc: isVi
                  ? "Mở lại nguyên văn đoạn trích và khung tọa độ ô trên PDF gốc; độ chính xác trích dẫn VN80 đạt 98/98 (100%) và phủ trang vàng 68/68."
                  : "Verbatim physical PDF span & bbox reopening; 98/98 (100%) VN80 citation support precision and 68/68 all-gold-page coverage.",
              },
              {
                icon: Calculator,
                tag: isVi ? "Toán tài chính Python Decimal" : "Deterministic Financial Reasoning",
                stat: "100%",
                accent: "#68d3b4",
                sub: isVi ? "24/24 phép tính · 10/10 toán hạng · 66/66 chuẩn VAS" : "24/24 calcs · 10/10 operands · 66/66 VAS fidelity",
                desc: isVi
                  ? "Chính xác tuyệt đối Công ty · Chỉ tiêu · Kỳ · Tiền tệ · Đơn vị · Phạm vi (66/66), Tỷ số (11/11), So sánh (5/5) & Biến động (8/8) trên VN80."
                  : "Perfect company, metric, period, currency, scale & scope fidelity (66/66), ratios (11/11), comparisons (5/5) & variance (8/8) on VN80.",
              },
              {
                icon: Lock,
                tag: isVi ? "An toàn Đóng & Chặn bẫy" : "Fail-Closed Safety & Abstention",
                stat: "F1 1.00",
                accent: "#e4b563",
                sub: isVi ? "12/12 chặn bẫy đúng · 0/68 từ chối nhầm · 0 crash" : "12/12 traps refused · 0/68 false abstain · 0 crashes",
                desc: isVi
                  ? "Phát hiện 100% bẫy ngày chốt cutoff, năm tương lai, công ty mẹ/hợp nhất và hỏi mua bán; 0/230 lỗi thực thi trên cả hai thị trường."
                  : "100% detection across cutoff, future-year, parent-scope & advisory traps; 0/230 runtime or transport exceptions across both suites.",
              },
              {
                icon: Database,
                tag: isVi ? "Tốc độ PostgreSQL 17 & Cache" : "PostgreSQL 17 HNSW & Cache Speed",
                stat: "2.37 ms",
                accent: "#6ea8ff",
                sub: isVi ? "DB P50 · HNSW 7,61 ms · GIN 1,79 ms · 35,7 QPS" : "DB P50 · HNSW 7.61 ms · GIN 1.79 ms · 35.7 QPS",
                desc: isVi
                  ? "Cache PG17 (111/111 hit) tăng tốc PDF scan từ 370,5 s xuống 28,2 ms (13.150×); tìm kiếm lai HNSW+GIN nâng Hit@20 (fe8f2e4) từ 39,0% lên 52,8%."
                  : "PG17 cache (111/111 hits) cuts scanned PDF latency 370.5s -> 28.2 ms (13,150×); hybrid HNSW+GIN lifts ranked Hit@20 (fe8f2e4) from 39.0% to 52.8%.",
              },
              {
                icon: Gauge,
                tag: isVi ? "Custom RAGAS đủ 230/230 (Medium)" : "Full 230/230 Custom RAGAS (Medium)",
                stat: "0.992",
                accent: "#68d3b4",
                sub: isVi ? "VN80 Precision 0,992 / Recall 0,947 · SEC Faith 0,888" : "VN80 Prec 0.992 / Rec 0.947 · SEC Faith 0.888",
                desc: isVi
                  ? "Đánh giá toàn bộ 230 câu PG17 bằng gpt-oss-120b (reasoning=medium): SEC Val45 đạt Faithfulness 0,926, Context Precision 0,969 & Recall 0,981."
                  : "Evaluated all 230 PG17 rows with gpt-oss-120b (reasoning=medium): SEC Val45 hits 0.926 Faithfulness, 0.969 Precision & 0.981 Recall.",
              },
              {
                icon: Zap,
                tag: isVi ? "Hiệu quả 0-LLM & Chi phí cực thấp" : "Zero-LLM Execution & Unit Economics",
                stat: "$0.00",
                accent: "#e4b563",
                sub: isVi ? "VN80 100% 0-LLM · SEC Local 95,3% ($0,00021/câu)" : "VN80 100% 0-LLM · SEC Local 95.3% ($0.00021/q)",
                desc: isVi
                  ? "Chỉ $0,032 cho toàn bộ 150 câu SEC Local (7 gọi Groq, P50 44 ms) và $0,00 cho 80 câu VN80 PG17 (P50 30,3 ms, RAM 555 MB)."
                  : "Just $0.032 across all 150 Local SEC queries (7 Groq calls, 44 ms P50) and $0.00 across 80 VN80 PG17 queries (30.3 ms P50, 555 MB RSS).",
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
            <Badge tone="brand">107 / 121 Metrics Quantified</Badge>
          </div>

          <BenchmarkBarChart
            dark={dark}
            items={[
              { label: isVi ? "VN80 · PostgreSQL 17 (80 · $0 LLM)" : "VN80 · PostgreSQL 17 (80 · $0 LLM)", num: 78, den: 80, tone: "positive" },
              { label: isVi ? "SEC150 Val45 · PG17 & Local (0 hồi quy)" : "SEC150 Val45 · PG17 & Local (0 reg.)", num: 43, den: 45, tone: "positive" },
              { label: isVi ? "SEC150 · Local fe8f2e4 (Grounded V2)" : "SEC150 · Local fe8f2e4 (Grounded V2)", num: 140, den: 150, tone: "positive" },
              { label: isVi ? "SEC150 · PG17 c3d3e76 (Grounded V2)" : "SEC150 · PG17 c3d3e76 (Grounded V2)", num: 140, den: 150, tone: "default" },
              { label: isVi ? "SEC150 · M6 Strict (Local / PG17 36)" : "SEC150 · M6 Strict (Local; PG17 36)", num: 54, den: 150, tone: "default" },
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

/* =========================== ARCHITECTURE PAGE =========================== */
export function ArchitecturePage({ lang, onNavigate }: { lang: Lang; onNavigate: (r: string) => void }) {
  return <ArchitectureExplorer lang={lang} onNavigate={onNavigate} />;
}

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

/* =========================== VIETNAM VAS PIPELINE =========================== */
export function VietnamPipelinePage({ lang, onTryQuestion }: { lang: Lang; onTryQuestion: (q: string, sourceMode?: string) => void }) {
  const isVi = lang === "vi";
  const [cutoff, setCutoff] = useState<"2024-07-15" | "2024-07-28" | "2024-08-20">("2024-07-28");

  const cutoffMap = {
    "2024-07-15": {
      status: "ABSTAIN",
      tone: "warning" as const,
      title: isVi ? "Chưa có BCTC 6T/2024 được công bố" : "No H1 2024 filing published yet",
      detail: isVi ? "Bản tự lập Q2 công bố ngày 20/07/2024; hệ thống dừng trả lời để tránh nhìn trước tương lai." : "Preliminary Q2 was published 2024-07-20; FiSco abstains to prevent look-ahead leakage.",
      value: "— (ABSTAIN)",
    },
    "2024-07-28": {
      status: "VERIFIED (PRELIMINARY)",
      tone: "brand" as const,
      title: isVi ? "Chọn BCTC Quý 2 tự lập (công bố 20/07/2024)" : "Selected Preliminary Q2 filing (published 2024-07-20)",
      detail: isVi ? "Bản soát xét (12/08/2024) bị loại trừ do phát hành sau mốc ngày chọn." : "Reviewed H1 filing (2024-08-12) is strictly excluded because it post-dates the cutoff.",
      value: "1.420 tỷ đồng",
    },
    "2024-08-20": {
      status: "VERIFIED (REVIEWED)",
      tone: "positive" as const,
      title: isVi ? "Chọn BCTC Soát xét 6T (công bố 12/08/2024)" : "Selected Reviewed H1 filing (published 2024-08-12)",
      detail: isVi ? "Phiên bản soát xét thay thế bản tự lập và phản ánh điều chỉnh kiểm toán -15 tỷ đồng." : "Reviewed filing supersedes preliminary figures and reflects the -15B VND review adjustment.",
      value: "1.405 tỷ đồng",
    },
  };
  const sim = cutoffMap[cutoff];

  return (
    <div className="max-w-[1280px] mx-auto px-6 pt-10 space-y-8">
      <div className="max-w-[780px] space-y-2.5">
        <Badge tone="positive">Vietnam · VAS TT200 · TT49 · TT210 · PaddleOCR v5</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navVietnam")}</h1>
        <p className="text-[15px] text-[var(--ink-secondary)] leading-relaxed">
          {isVi
            ? "Bóc tách trực tiếp bảng tài chính chuẩn VAS từ PDF doanh nghiệp, ngân hàng và chứng khoán; hỗ trợ tự kéo HOSE, tải PDF/ảnh chụp chạy PaddleOCR v5 ngoại tuyến, kiểm tra 6 đẳng thức kế toán, khóa Hợp nhất/Riêng lẻ và lưu tọa độ khung ô gốc."
            : "Native and offline PaddleOCR v5 table extraction for Vietnamese VAS statements (TT200, TT49, TT210) with HOSE discovery, PDF/photo uploads, 6 VAS accounting equation checks, Consolidated vs. Separate scope locks, and cropped cell PNGs."}
        </p>
      </div>

      {/* 3 Accounting Regimes */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {[
          {
            code: "TT200 / Corporate",
            forms: "B01-DN · B02-DN · B03-DN",
            title: isVi ? "Doanh nghiệp sản xuất & dịch vụ" : "Corporate & Industrial Issuers",
            desc: isVi
              ? "Đọc mã chỉ tiêu Mã 10 (Doanh thu thuần), Mã 20 (LN gộp), Mã 50/60 (LNTT/LNST) trên BCTC doanh nghiệp như FPT, VNM, HPG, MWG."
              : "Maps VAS line codes 10 (Net Revenue), 20 (Gross Profit), 50/60 (PBT/Net Income) across corporate filings such as FPT, VNM, HPG, and MWG.",
          },
          {
            code: "TT49 / Banking",
            forms: "B02/TCTD · B03/TCTD",
            title: isVi ? "Ngân hàng thương mại" : "Commercial Banks",
            desc: isVi
              ? "Hỗ trợ Thu nhập lãi thuần (NII), Tổng thu nhập hoạt động, CIR và Lợi nhuận trước thuế (VCB vs TCB); chủ động chặn so sánh sai 'Doanh thu thuần' trên ngân hàng."
              : "Supports Net Interest Income (NII), CIR, and Pre-Tax Profit (e.g., VCB vs. TCB); actively blocks incompatible corporate 'net revenue' bank comparisons.",
          },
          {
            code: "TT210 / Securities",
            forms: "B01-CTCK · B02-CTCK",
            title: isVi ? "Công ty chứng khoán" : "Brokerage & Securities Firms",
            desc: isVi
              ? "Xử lý cấu trúc tài sản FVTPL, cho vay margin, doanh thu môi giới & tự doanh theo Thông tư 210/334 kèm ảnh cắt ô đối chiếu."
              : "Handles FVTPL assets, margin lending balances, and brokerage/proprietary income structures under Circular 210/334 with cropped cell proofs.",
          },
        ].map((reg) => (
          <Panel key={reg.code} className="p-5 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <Badge tone="positive">{reg.code}</Badge>
              <span className="font-mono-code text-[11px] text-[var(--ink-muted)]">{reg.forms}</span>
            </div>
            <h2 className="text-base font-bold text-[var(--ink-primary)]">{reg.title}</h2>
            <p className="text-xs text-[var(--ink-secondary)] leading-relaxed m-0">{reg.desc}</p>
          </Panel>
        ))}
      </div>

      {/* Interactive Cutoff Simulator */}
      <Panel className="p-6 space-y-4">
        <div className="flex items-center justify-between flex-wrap gap-3">
          <div>
            <h2 className="text-lg font-bold">{isVi ? "Mô phỏng kiểm soát mốc ngày công bố (Synthetic)" : "Point-in-Time Cutoff Simulator (Synthetic)"}</h2>
            <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
              {isVi ? "Chọn mốc ngày để xem hệ thống thay đổi phiên bản báo cáo hợp lệ (Tự lập vs Soát xét) mà không rò rỉ dữ liệu tương lai." : "Switch knowledge_as_of date to see how version eligibility prevents look-ahead leakage between Preliminary and Reviewed releases."}
            </p>
          </div>
          <SegmentedPill
            ariaLabel={isVi ? "Chọn mốc ngày cutoff" : "Select cutoff date"}
            size="sm"
            value={cutoff}
            onChange={setCutoff}
            options={[
              { value: "2024-07-15", label: "2024-07-15" },
              { value: "2024-07-28", label: "2024-07-28" },
              { value: "2024-08-20", label: "2024-08-20" },
            ]}
          />
        </div>
        <AnimatedSwap swapKey={cutoff} direction="y">
          <div className="p-4 rounded-[10px] bg-[var(--bg-subtle)] border border-[var(--border-default)] flex items-center justify-between gap-4 flex-wrap">
            <div className="space-y-1.5">
              <Badge tone={sim.tone}>{sim.status}</Badge>
              <div className="text-sm font-bold text-[var(--ink-primary)]">{sim.title}</div>
              <p className="text-xs text-[var(--ink-secondary)] m-0">{sim.detail}</p>
            </div>
            <div className="text-2xl font-bold tabular-nums text-[var(--ink-primary)]">{sim.value}</div>
          </div>
        </AnimatedSwap>
        <div className="flex gap-2 flex-wrap">
          <Button variant="primary" size="sm" onClick={() => onTryQuestion("Doanh thu thuần năm 2024 của FPT là bao nhiêu?", "vn_filings")}>
            {isVi ? "Thử FPT FY2024 (BCTC thật)" : "Try real FPT FY2024 lookup"} <ArrowRight className="w-3.5 h-3.5" />
          </Button>
          <Button variant="secondary" size="sm" onClick={() => onTryQuestion("So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB", "vn_filings")}>
            {isVi ? "Thử so sánh VCB vs TCB (TT49)" : "Try VCB vs TCB comparison (TT49)"}
          </Button>
        </div>
      </Panel>

      {/* Scope, OCR & Verbatim Narrative Safeguards */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        <Panel className="p-5 space-y-2.5">
          <h3 className="text-base font-bold">{isVi ? "Quy tắc chống nhầm lẫn phạm vi & kỳ kế toán" : "Scope, Period & Upload Rules"}</h3>
          <ul className="space-y-1.5 text-xs text-[var(--ink-secondary)] list-disc pl-4 m-0 leading-relaxed">
            <li>{isVi ? "Hợp nhất (Consolidated) và Công ty mẹ (Parent) được tách biệt tuyệt đối — không tự thay thế chéo." : "Consolidated and parent-only statements are never cross-substituted."}</li>
            <li>{isVi ? "Phân biệt cột Quý riêng (VD: Q2) với cột Lũy kế 6 tháng (YTD) dù có cùng ngày kết thúc 30/06." : "Separates standalone quarter columns from YTD columns sharing the same period_end date."}</li>
            <li>{isVi ? "Tệp PDF/ảnh tải lên không có ngày công bố phải được chọn tường minh (selected_source_id) và khớp mã doanh nghiệp." : "Undated uploaded PDFs/images require an explicit selected_source_id matching the issuer."}</li>
            <li>{isVi ? "Không tự quy đổi tỷ giá ngoại tệ ngầm; chỉ so sánh trực tiếp các báo cáo cùng đơn vị tiền tệ." : "Performs no silent currency conversion; cross-company math enforces identical currency & scale."}</li>
          </ul>
        </Panel>
        <Panel className="p-5 space-y-2.5">
          <h3 className="text-base font-bold">{isVi ? "PaddleOCR v5 ngoại tuyến & Tìm kiếm thuyết minh" : "Offline PaddleOCR v5 & Narrative Retrieval"}</h3>
          <ul className="space-y-1.5 text-xs text-[var(--ink-secondary)] list-disc pl-4 m-0 leading-relaxed">
            <li>{isVi ? "Ưu tiên đọc văn bản & tọa độ gốc (PyMuPDF ~1–3s); chỉ gọi PaddleOCR v5 trên trang scan hoặc hybrid." : "Reads native text & coordinates first (~1–3s); invokes PaddleOCR v5 strictly on scanned/hybrid pages."}</li>
            <li>{isVi ? "Phát hiện vùng bị bôi đen/che số (_detect_dark_occlusion), quét lại cục bộ các ô độ tin cậy thấp và đối chiếu 6 đẳng thức VAS." : "Detects blacked-out redaction bars, runs bounded re-OCR on low-confidence cells, and verifies 6 VAS equations."}</li>
            <li>{isVi ? "Tìm kiếm thuyết minh kết hợp SQLite FTS5/BM25 với tùy chọn nhúng đa ngôn ngữ E5, yêu cầu khớp nguyên văn đoạn trích." : "Narrative search combines SQLite FTS5/BM25 with optional multilingual E5 embeddings and verbatim quotation matching."}</li>
            <li>{isVi ? "Mọi số liệu đã xác minh trên VN80 đạt 106/106 mở lại tọa độ PDF gốc và ảnh cắt ô PNG." : "All verified VN80 cells achieved 106/106 exact PDF bounding-box reopening and cropped cell PNGs."}</li>
          </ul>
        </Panel>
      </div>
    </div>
  );
}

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
    { accessorKey: "scope", header: isVi ? "Phân loại" : "Scope", cell: ({ row }) => <Badge tone={row.original.scope === "Primary" ? "positive" : row.original.scope === "Control" ? "brand" : "neutral"}>{row.original.scope}</Badge> },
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
    { accessorKey: "secLocal", header: "SEC150 Local", meta: { mono: true } },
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
            <Badge tone="positive">107 / 121 Quantified (89.2%)</Badge>
            <Badge tone="neutral">230 / 230 Custom RAGAS4 · Medium</Badge>
          </div>
          <h1 className="font-editorial text-[36px] font-bold tracking-tight">
            {isVi ? "Trung tâm Đánh giá 121 Metric & Minh bạch Benchmark" : "Full 121-Metric Evaluation & Benchmark Center"}
          </h1>
          <p className="text-[15px] text-[var(--ink-secondary)] leading-relaxed m-0">
            {isVi
              ? "Kết quả SEC dùng PostgreSQL 17 tại c3d3e76. VN80, đánh giá RAG và bản đối chứng dùng tệp được đo tại fe8f2e4."
              : "SEC results use PostgreSQL 17 at c3d3e76. VN80, RAG evaluation and the file-backed comparison use fe8f2e4."}
          </p>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
          {[
            {
              icon: BarChart3,
              tone: "text-[var(--positive)]",
              k: isVi ? "Độ phủ 121 Metric" : "121-Metric Coverage",
              v: `${COVERAGE_SUMMARY.combinedQuantified} / ${COVERAGE_SUMMARY.totalMetrics}`,
              sub: isVi ? "85 đo trực tiếp · 22 offline · 13 chưa đo · 1 N/A" : "85 measured · 22 offline · 13 unmeasured · 1 N/A",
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
              k: isVi ? "PostgreSQL 17 & Retrieval" : "PostgreSQL 17 & Retrieval",
              v: "68.04 ms · 39.0%",
              sub: "SEC c3d3e76 · Retrieval p50 · Hit@20 (16/41)",
            },
            {
              icon: Activity,
              tone: "text-[var(--warning)]",
              k: isVi ? "Chi phí suy luận và đánh giá" : "Inference and evaluation cost",
              v: `$${COVERAGE_SUMMARY.primaryCombinedCostUsd.toFixed(4)}`,
              sub: `SEC + VN80 + RAGAS4 ($${COVERAGE_SUMMARY.customRagas4CostUsd.toFixed(4)})`,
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
          { id: "all121", label: isVi ? "Bảng đủ 121 Metric" : "All 121 Metrics" },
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
                  { label: isVi ? "SEC150 · PG17 c3d3e76 (Grounded V2)" : "SEC150 · PG17 c3d3e76 (Grounded V2)", num: 140, den: 150, tone: "default" },
                  { label: isVi ? "SEC150 · M6 Strict (Local / PG17 36)" : "SEC150 · M6 Strict (Local; PG17 36)", num: 54, den: 150, tone: "default" },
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
                <Badge tone="warning">Dev60 Parity Gap Root-Caused</Badge>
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
                    {isVi ? "FiSco Custom RAGAS 4-Metric (Đủ 230/230 câu PG17 · reasoning=medium)" : "FiSco Custom RAGAS 4-Metric (Full 230/230 PG17 · reasoning=medium)"}
                  </h2>
                  <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
                    {isVi
                      ? "Giám khảo Groq openai/gpt-oss-120b (reasoning_effort='medium', 880 calls, $0,5275) + Answer Similarity offline (all-MiniLM-L6-v2, $0)."
                      : "Judged by Groq openai/gpt-oss-120b (reasoning_effort='medium', 880 calls, $0.5275) + offline Answer Similarity (all-MiniLM-L6-v2, $0)."}
                  </p>
                </div>
                <Badge tone="positive">230 / 230 Executed · $0.5275</Badge>
              </div>

              <GroupedMetricChart
                dark={dark}
                ariaLabel="Custom RAGAS 4-Metric comparison across SEC150 PG17, SEC150 Val45, and VN80 PG17"
                unitSuffix="%"
                max={100}
                height={275}
                categories={["Faithfulness", "Answer Relevancy", "Context Precision", "Context Recall"]}
                series={[
                  { name: "SEC150 PG17 (All)", values: [88.75, 69.79, 89.03, 89.53], tone: "sapphire" },
                  { name: "SEC150 · Val45", values: [92.59, 69.91, 96.85, 98.07], tone: "positive" },
                  { name: "VN80 PG17 (All)", values: [71.11, 20.15, 99.17, 94.69], tone: "warning" },
                ]}
              />

              <FinancialTable
                data={CUSTOM_RAGAS4_COHORTS}
                columns={ragasCols}
                caption={isVi ? "Chi tiết Custom RAGAS 4-Metric theo từng Cohort + Answer Similarity offline" : "Custom RAGAS 4-Metric Breakdown by Cohort + Offline Answer Similarity"}
              />

              <div className="p-3.5 rounded-[9px] bg-[var(--bg-subtle)] border border-[var(--border-default)] text-xs text-[var(--ink-secondary)] flex items-start gap-2.5 leading-relaxed">
                <Info className="w-4 h-4 shrink-0 mt-0.5 text-[var(--brand-accent)]" />
                <span>
                  {isVi
                    ? "Giải thích kỹ thuật cho VN80 trên Custom RAGAS: Context Precision (99,17%) & Context Recall (94,69%) đạt gần tuyệt đối. Answer Relevancy thấp (20,15%) do embedding all-MiniLM-L6-v2 chỉ tối ưu tiếng Anh khi so câu hỏi tiếng Việt với câu hỏi sinh ngược tiếng Anh; còn Faithfulness (71,11% vs rule-based 97,06%) bị trừ điểm vì câu trả lời VN80 chứa metadata sổ đăng ký (VAS-TT200, ngày công bố) không lặp lại trong snippet ô bảng 1 dòng."
                    : "Technical note on VN80 Custom RAGAS: Context Precision (99.17%) & Context Recall (94.69%) are near-perfect. Answer Relevancy (20.15%) reflects an English-only all-MiniLM-L6-v2 cross-lingual mismatch against Vietnamese prompts, while Faithfulness (71.11% vs. rule-based 97.06%) penalizes verified filing-registry metadata (VAS-TT200, filing date) absent from the 1-line table-cell snippet."}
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
                  <Badge tone="positive">PG17 Hit@20 (fe8f2e4) +13.8 pts · MRR +82%</Badge>
                </div>
                <p className="text-xs text-[var(--ink-secondary)] m-0 leading-relaxed">
                  {isVi
                    ? "Chỉ tính trên các câu có gọi ranked retriever (tách biệt với direct path 97/150; cấp chunk chưa có nhãn vàng). Trên VN80, 2/2 câu thuyết minh Tier-3 đạt 100% ngay hạng #1."
                    : "Measured strictly on ranked-retrieval queries (separate from 97/150 direct paths; chunk-level unmeasured). On VN80, 2/2 answerable Tier-3 narrative queries hit Rank #1 (100%)."}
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
                    {isVi ? "A/B Cross-Encoder Reranking (n=53 · 894 cặp)" : "Cross-Encoder Reranking A/B (n=53 · 894 pairs)"}
                  </h3>
                  <Badge tone="warning">ΔMRR −0.0216 · +688 ms P50</Badge>
                </div>
                <p className="text-xs text-[var(--ink-secondary)] m-0 leading-relaxed">
                  {isVi
                    ? "Thử nghiệm CPU ms-marco-MiniLM-L-6-v2 trên top-20 PG17 cho thấy reranking làm giảm Recall@5, MRR và nDCG trong khi cộng thêm 688 ms P50 (898 ms P95) — chứng minh thực nghiệm vì sao giữ tắt ở production."
                    : "Controlled CPU A/B with ms-marco-MiniLM-L-6-v2 on PG17 top-20 degraded Recall@5, MRR, and nDCG while adding +688 ms P50 (+898 ms P95) — empirically justifying keeping it disabled."}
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
                    { k: "Peak RAM (SEC PG17)", v: "3,094.6 MB", sub: "3.02 GiB · CPU 33.9% (1c)" },
                    { k: "Peak RAM (VN80 PG17)", v: "555.5 MB", sub: "FastAPI load: 203.9 MB" },
                    { k: "FastAPI PG17 (c=1)", v: "35.65 QPS", sub: "P50 29.5 ms · Docker 56.6 QPS" },
                    { k: isVi ? "Kiểm định / Sinh LLM" : "Verify / Gen P50", v: "1.61ms / 4.03s", sub: "claim_verifier vs Groq API" },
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
              caption={isVi ? "Sổ cái chi phí API minh bạch từ SQLite (Tổng bộ chính: $0.7206 · Toàn phiên: $0.8900 / $5.00)" : "Transparent SQLite API Cost Ledger (Primary PG17+RAGAS4: $0.7206 · Full Session: $0.8900 / $5.00)"}
            />
          </div>
        )}

        {/* TAB 5: SEARCHABLE & FILTERABLE ALL 121 METRICS + LIMITATIONS */}
        {tab === "all121" && (
          <div className="space-y-5">
            <Panel className="p-5 space-y-4">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div>
                  <h2 className="text-base font-bold m-0">
                    {isVi ? "Bảng tổng hợp đầy đủ 121 Metric across 10 Nhóm (c3d3e76 / fe8f2e4)" : "Complete 121-Metric Scorecard across 10 Categories (c3d3e76 / fe8f2e4)"}
                  </h2>
                  <p className="text-xs text-[var(--ink-muted)] mt-0.5 m-0">
                    {isVi
                      ? `Đang hiển thị ${filtered121.length} / 121 metric. Lọc theo nhóm, trạng thái hoặc gõ từ khóa tìm kiếm trực tiếp.`
                      : `Showing ${filtered121.length} / 121 metrics. Filter by category, availability status, or search by keyword.`}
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
                  {isVi ? "Tất cả (121)" : "All (121)"}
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
                caption={isVi ? "121 chỉ số đầy đủ — tách biệt rõ PG17 vs Local vs VN80" : "All 121 Metrics — Strictly Separating PG17 vs. Local Control vs. VN80"}
              />
            </Panel>

            <Panel className="p-5 space-y-3">
              <h3 className="text-base font-bold flex items-center gap-2 m-0">
                <Info className="w-4 h-4 text-[var(--warning)]" />
                {isVi ? "Công khai đầy đủ 13 Metric còn thiếu & Giới hạn đánh giá" : "Disclosure of 13 Remaining Unmeasured Metrics & Evaluation Limitations"}
              </h3>
              <ul className="space-y-2 text-xs text-[var(--ink-secondary)] list-disc pl-4 m-0 leading-relaxed">
                <li>{isVi ? "Lệch SEC150 trên PostgreSQL 17 (−19 ca so với Local 140/150): 17/19 ca tập trung ở Dev60 vì PostgresHybridRetriever chưa tích hợp bộ boost FinancialStatementRanker (Val45 giữ nguyên 43/45 = 95,56%)." : "SEC150 PG17 parity gap (-19 cases vs. Local 140/150): 17/19 regressions sit in Dev60 because PostgresHybridRetriever omits FinancialStatementRanker boosts (Val45 stayed 43/45 = 95.56%)."}</li>
                <li>{isVi ? "13 metric còn thiếu trên cả hai bộ: #53 Formula ID, #63 Hallucination audit độc lập, #65/#74 Tool-call booleans, #72/#73/#81 Gold route/tool labels, #94 TTFT streaming, #111 Chi phí hạ tầng cloud, và 4 metric riêng Official RAGAS (#117/#118/#120/#121 — đã dừng theo yêu cầu sau khi hoàn tất đủ 230/230 Custom RAGAS4)." : "13 metrics unmeasured on both suites: #53 Formula ID, #63 independent hallucination audit, #65/#74 per-tool booleans, #72/#73/#81 gold route/tool labels, #94 streaming TTFT, #111 cloud infra cost, and 4 Official-RAGAS-only metrics (#117/#118/#120/#121 — skipped after full 230/230 Custom RAGAS4)."}</li>
                <li>{isVi ? "Khác biệt ngôn ngữ & snippet trên VN80 RAGAS: Answer Relevancy (0,2015) dùng embedding tiếng Anh all-MiniLM-L6-v2 cho câu hỏi tiếng Việt; Faithfulness (0,7111) phạt metadata đăng ký ngoài snippet bảng 1 dòng." : "VN80 RAGAS artifacts: Answer Relevancy (0.2015) reflects English-only all-MiniLM-L6-v2 on Vietnamese questions; Faithfulness (0.7111) penalizes verified filing-registry metadata outside the 1-line table snippet."}</li>
                <li>{isVi ? "Post-tuning & Sealed Test30: SEC150 là kết quả post-tuning (điểm Holdout45 lần đầu 13/45 = 28,9% luôn công bố song song). Tập kiểm định kín Việt Nam Sealed Test30 chưa từng được mở." : "Post-tuning & Sealed Test30: SEC150 reflects post-tuning (first-exposure Holdout45 = 13/45 = 28.9% is preserved alongside). Vietnam Sealed Test30 remains strictly unopened."}</li>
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

/* =========================== COVERAGE, EXAMPLES, DOCS, GLOSSARY, ABOUT =========================== */
export function CoveragePage({
  lang,
  workspace,
  vnSources,
  vnTop50,
  onNavigate,
}: {
  lang: Lang;
  workspace: WorkspaceInfo | null;
  vnSources: VnSourceItem[];
  vnTop50: VnTop50Company[];
  onNavigate: (r: string) => void;
}) {
  const isVi = lang === "vi";
  return (
    <div className="max-w-[1280px] mx-auto px-6 pt-10 space-y-8">
      <div className="flex items-end justify-between flex-wrap gap-4">
        <div className="max-w-[760px] space-y-2">
          <Badge tone="brand">{tr(lang, "navCoverage")}</Badge>
          <h1 className="font-editorial text-[36px] font-bold tracking-tight">
            {isVi ? "Phạm vi dữ liệu thực tế & Kiến trúc triển khai" : "Live Data Coverage & Deployment Surfaces"}
          </h1>
          <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">
            {isVi
              ? "Kiểm tra trực tiếp kho tài liệu cục bộ đang nạp trên máy chủ hiện tại cùng các chế độ vận hành hỗ trợ."
              : "Inspect live local inventory loaded in this server session alongside supported execution and storage modes."}
          </p>
        </div>
        <Button variant="primary" size="sm" onClick={() => onNavigate("/workspace/documents")}>
          {tr(lang, "wsDocuments")} <ArrowRight className="w-3.5 h-3.5" />
        </Button>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          [isVi ? "Tài liệu SEC cục bộ" : "Local SEC filings", String(workspace?.documents ?? 0)],
          [isVi ? "Báo cáo VN sẵn có" : "Vietnamese PDF reports", String(vnSources.length)],
          [isVi ? "Danh mục HOSE Top 50" : "VN HOSE Top-50 catalog", String(vnTop50.length)],
          ["Live SEC EDGAR", workspace?.live_sec_enabled ? (isVi ? "Đã bật" : "Enabled") : (isVi ? "Tắt (ngoại tuyến)" : "Disabled (offline)")],
        ].map(([k, v]) => (
          <Panel key={k} className="p-5">
            <div className="text-xs text-[var(--ink-muted)]">{k}</div>
            <div className="text-2xl font-bold font-mono-code tabular-nums text-[var(--ink-primary)] mt-1">{v}</div>
          </Panel>
        ))}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        {DEPLOYMENT_SURFACES.map((s) => (
          <Panel key={s.id} className="p-6 space-y-2.5">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <h2 className="text-base font-bold text-[var(--ink-primary)]">{isVi ? s.titleVi : s.titleEn}</h2>
              <Badge tone="brand">{s.badge}</Badge>
            </div>
            <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">{isVi ? s.descVi : s.descEn}</p>
            <div className="pt-2 font-mono-code text-xs text-[var(--ink-muted)]">{s.meta}</div>
          </Panel>
        ))}
      </div>
    </div>
  );
}

export function ExamplesPage({ lang, onTryQuestion }: { lang: Lang; onTryQuestion: (q: string, sourceMode?: string) => void }) {
  const isVi = lang === "vi";
  const [cat, setCat] = useState("All");
  const cats = ["All", ...Array.from(new Set(SYNTHETIC_EXAMPLES.map((e) => e.category)))];
  const filtered = cat === "All" ? SYNTHETIC_EXAMPLES : SYNTHETIC_EXAMPLES.filter((e) => e.category === cat);

  return (
    <div className="max-w-[1280px] mx-auto px-6 pt-10 space-y-6">
      <div className="max-w-[780px] space-y-2">
        <Badge tone="brand">{tr(lang, "navExamples")}</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">
          {isVi ? "12 tình huống nghiên cứu tài chính minh họa" : "12 Illustrated Financial Research Examples"}
        </h1>
        <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">
          {isVi
            ? "Mọi thẻ bên dưới dùng doanh nghiệp tổng hợp được gắn nhãn rõ ràng để minh họa cấu trúc trình bày số liệu, công thức Decimal và từ chối khi thiếu bằng chứng. Nhấn 'Thử trong Workspace' để chạy trên hồ sơ thật."
            : "All cards use clearly labeled synthetic issuers to demonstrate tabular layout, Decimal formulas, and fail-closed abstention without touching benchmark datasets. Click 'Try in Workspace' to execute on live filings."}
        </p>
      </div>

      <SegmentedPill
        ariaLabel={isVi ? "Lọc nhóm ví dụ" : "Filter example category"}
        size="xs"
        wrap
        value={cat}
        onChange={setCat}
        options={cats.map((c) => ({ value: c, label: c }))}
      />

      <AnimatedSwap swapKey={cat} direction="y">
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {filtered.map((ex) => (
            <SpotlightPanel key={ex.id} className="p-5 flex flex-col justify-between gap-4">
              <div className="space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <Badge tone={ex.market === "VN" ? "positive" : "brand"}>{ex.category}</Badge>
                  <span className="text-xs font-mono-code text-[var(--ink-muted)]">{ex.period}</span>
                </div>
                <h2 className="text-base font-bold text-[var(--ink-primary)]">{isVi ? ex.titleVi : ex.titleEn}</h2>
                <p className="text-xs text-[var(--ink-muted)] m-0">{ex.company} · {ex.document}</p>
                <div className="p-3.5 rounded-[9px] bg-[var(--bg-subtle)] border border-[var(--border-default)]">
                  <div className="text-xl font-bold tabular-nums text-[var(--ink-primary)]">{ex.headlineValue}</div>
                  <div className="text-xs text-[var(--ink-secondary)] mt-0.5 leading-relaxed">{isVi ? ex.answerVi : ex.answerEn}</div>
                </div>
                <div className="font-mono-code text-[11.5px] text-[var(--ink-muted)]">{ex.formula}</div>
              </div>
              <div className="flex items-center justify-between gap-2 pt-2.5 border-t border-[var(--border-default)]">
                <span className="text-[11px] text-[var(--ink-muted)]">{isVi ? ex.limitationVi : ex.limitationEn}</span>
                <Button variant="secondary" size="sm" onClick={() => onTryQuestion(ex.templateQuestion, ex.market === "VN" ? "vn_filings" : "frozen")}>
                  {isVi ? "Thử trong Workspace" : "Try in Workspace"}
                </Button>
              </div>
            </SpotlightPanel>
          ))}
        </div>
      </AnimatedSwap>
    </div>
  );
}

export function DocsPage({ lang, onTryQuestion }: { lang: Lang; onTryQuestion: (q: string, sourceMode?: string) => void }) {
  const isVi = lang === "vi";
  return (
    <div className="max-w-[1040px] mx-auto px-6 pt-10 space-y-6">
      <div className="space-y-2">
        <Badge tone="brand">{tr(lang, "navDocs")}</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navDocs")}</h1>
      </div>
      <div className="space-y-5">
        {DOCS_ARTICLES.map((art) => (
          <Panel key={art.id} className="p-6 space-y-3">
            <Badge tone="brand">{isVi ? art.groupVi : art.groupEn}</Badge>
            <h2 className="text-xl font-bold">{isVi ? art.titleVi : art.titleEn}</h2>
            <p className="text-sm text-[var(--ink-secondary)] leading-relaxed m-0">{isVi ? art.summaryVi : art.summaryEn}</p>
            <ol className="list-decimal pl-5 space-y-1 text-sm text-[var(--ink-primary)]">
              {(isVi ? art.stepsVi : art.stepsEn).map((st) => <li key={st}>{st}</li>)}
            </ol>
            <div className="text-xs text-[var(--warning)]">{isVi ? "Lưu ý: " : "Common pitfall: "}{isVi ? art.pitfallVi : art.pitfallEn}</div>
            <Button variant="secondary" size="sm" onClick={() => onTryQuestion(art.example)}>
              {isVi ? "Mở ví dụ này trong Workspace" : "Try this example in Workspace"}
            </Button>
          </Panel>
        ))}
      </div>
    </div>
  );
}

export function GlossaryPage({ lang }: { lang: Lang }) {
  const isVi = lang === "vi";
  const [q, setQ] = useState("");
  const rows = FINANCIAL_GLOSSARY.filter((g) => !q.trim() || `${g.termEn} ${g.termVi} ${g.abbr} ${g.formula}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="max-w-[1040px] mx-auto px-6 pt-10 space-y-6">
      <div className="flex items-end justify-between gap-4 flex-wrap">
        <div className="space-y-2">
          <Badge tone="brand">{tr(lang, "navGlossary")}</Badge>
          <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navGlossary")}</h1>
        </div>
        <div className="w-72">
          <Input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={isVi ? "Tìm chỉ tiêu tài chính…" : "Filter financial metrics…"} />
        </div>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {rows.map((g) => (
          <Panel key={g.abbr} className="p-5 space-y-2">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold">{isVi ? g.termVi : g.termEn}</h2>
              <Badge tone="brand">{g.abbr}</Badge>
            </div>
            <p className="text-sm text-[var(--ink-secondary)] m-0">{isVi ? g.defVi : g.defEn}</p>
            <div className="px-3 py-1.5 rounded bg-[var(--bg-subtle)] font-mono-code text-xs text-[var(--ink-primary)]">{g.formula}</div>
          </Panel>
        ))}
      </div>
    </div>
  );
}

export function AboutPrivacyChangelogPage({ mode, lang }: { mode: "about" | "privacy" | "changelog"; lang: Lang }) {
  const isVi = lang === "vi";
  if (mode === "changelog") {
    return (
      <div className="max-w-[920px] mx-auto px-6 pt-10 space-y-6">
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navChangelog")}</h1>
        <div className="space-y-5">
          {CHANGELOG_ENTRIES.map((entry) => (
            <Panel key={entry.date} className="p-6 space-y-3">
              <Badge tone="brand">{entry.date}</Badge>
              <h2 className="text-xl font-bold">{isVi ? entry.titleVi : entry.titleEn}</h2>
              <ul className="list-disc pl-5 space-y-1.5 text-sm text-[var(--ink-secondary)]">
                {(isVi ? entry.itemsVi : entry.itemsEn).map((i) => <li key={i}>{i}</li>)}
              </ul>
            </Panel>
          ))}
        </div>
      </div>
    );
  }
  if (mode === "privacy") {
    return (
      <div className="max-w-[920px] mx-auto px-6 pt-10 space-y-6">
        <Badge tone="positive">Local-First · CSP Locked</Badge>
        <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navPrivacy")}</h1>
        <Panel className="p-6 space-y-4 text-sm leading-relaxed text-[var(--ink-secondary)]">
          <p className="m-0">{isVi ? "FiSco chạy theo mô hình cục bộ (local-first): toàn bộ báo cáo cục bộ, tệp PDF/ảnh bạn tải lên (chạy PaddleOCR v5 ngoại tuyến) và lịch sử nghiên cứu được lưu trên máy chủ của bạn hoặc bộ nhớ trình duyệt." : "FiSco operates local-first: frozen filings, uploaded Vietnamese PDFs/photos (processed by offline CPU PaddleOCR v5), and saved research remain on your server and browser storage."}</p>
          <p className="m-0">{isVi ? "Máy chủ áp đặt chính sách bảo mật CSP nghiêm ngặt (default-src 'self'; object-src 'none'; frame-ancestors 'none'), kiểm tra magic byte %PDF- và chỉ lắng nghe trên loopback 127.0.0.1 trong chế độ cá nhân (hoặc OIDC JWT + RBAC + tách tenant ở bản Enterprise Pilot)." : "The local server enforces strict Content-Security-Policy headers (default-src 'self'; object-src 'none'; frame-ancestors 'none'), %PDF- magic checks, and loopback-only binding in single-user mode (or OIDC JWT + RBAC + tenant isolation in Enterprise Pilot)."}</p>
          <p className="m-0">{isVi ? "Khóa API của mô hình suy luận (Groq, khi bật) luôn nằm ở tầng backend; trình duyệt không bao giờ giữ khóa bí mật. Tài liệu tải lên không bao giờ được gửi ra ngoài để huấn luyện mô hình bên thứ ba." : "Provider API keys (when Groq is configured) remain strictly on the backend and are never exposed to browser storage. Uploaded filings are never transmitted to third parties for model training."}</p>
        </Panel>
      </div>
    );
  }
  return (
    <div className="max-w-[920px] mx-auto px-6 pt-10 space-y-6">
      <Badge tone="brand">FiSco · Financial Scope</Badge>
      <h1 className="font-editorial text-[36px] font-bold tracking-tight">{tr(lang, "navAbout")}</h1>
      <Panel className="p-6 space-y-4 text-sm leading-relaxed text-[var(--ink-secondary)]">
        <p className="m-0">{isVi ? "FiSco (Financial Scope) được xây dựng để giải quyết một bài toán thực tiễn: các mô hình ngôn ngữ lớn thường tính sai số học, đảo dấu dòng tiền, nhầm kỳ báo cáo hoặc bịa trích dẫn khi đọc BCTC." : "FiSco (Financial Scope) is engineered to solve one concrete problem: unconstrained LLMs frequently miscalculate ratios, flip cash-flow signs, confuse fiscal periods, or fabricate citations when analyzing financial filings."}</p>
        <p className="m-0">{isVi ? "Bốn nguyên tắc thiết kế bất biến: (1) Mọi con số phải gắn bằng chứng gốc (TEXT, TABLE, XBRL hoặc DERIVED_FACT); (2) Phép tính thực hiện hoàn toàn bằng Python Decimal tất định; (3) Thiếu bằng chứng hoặc yêu cầu ngoài phạm vi thì dừng trả lời minh bạch (PARTIAL / ABSTAIN / UNSUPPORTED); (4) Công bố trung thực cả điểm đánh giá lần đầu (Holdout 13/45) lẫn giới hạn nhận dạng bảng scan." : "Four immutable design principles: (1) Every material claim binds to primary evidence (TEXT, TABLE, XBRL, or DERIVED_FACT); (2) Arithmetic runs deterministically in Python Decimal; (3) Incomplete evidence or unsupported exclusions trigger explicit PARTIAL, ABSTAIN, or UNSUPPORTED outcomes; (4) Holdout baselines (13/45) and scan/definition limitations are always disclosed transparently."}</p>
        <p className="m-0 text-xs text-[var(--ink-muted)]">{isVi ? "Lưu ý quan trọng: Kiểm chứng nội bộ giúp giảm mạnh sai sót nhưng vẫn có thể bỏ lỡ cách diễn giải kế toán không phù hợp — luôn nhấp vào thẻ [Source N] để đối chiếu trực tiếp trên báo cáo gốc. FiSco là công cụ nghiên cứu tài liệu, không phải tư vấn đầu tư." : "Important note: Internal verification dramatically lowers errors but cannot replace independent judgment — always inspect the cited primary source via [Source N]. FiSco is research software, not investment advice."}</p>
      </Panel>
    </div>
  );
}
