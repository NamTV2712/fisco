import React, { useCallback, useEffect, useState } from "react";
import {
  AnimatePresence,
  motion,
  useReducedMotion,
  useScroll,
  useSpring,
} from "motion/react";
import {
  ArrowRight,
  ChevronDown,
  Globe,
  Sun,
  Moon,
  MessageSquareText,
} from "lucide-react";
import { type Lang, tr } from "@/lib/i18n";
import { BrandMark, Button } from "@/components/ui/primitives";
import { ARC_MOTION } from "@/components/ArcMotion";

export interface PublicNavProps {
  route: string;
  lang: Lang;
  dark: boolean;
  copilotOpen: boolean;
  onToggleCopilot: () => void;
  onNavigate: (r: string) => void;
  onToggleLang: () => void;
  onToggleTheme: () => void;
}

export function SpotlightPanel({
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
