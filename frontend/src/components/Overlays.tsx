import React, { useEffect, useMemo, useState } from "react";
import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import {
  Search,
  X,
  ArrowRight,
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  Building2,
  Bookmark,
  Layers,
  BarChart3,
  FileText,
  Globe,
  Sun,
  Moon,
  BookOpen,
  Info,
  Scale,
  Star,
  Bell,
  Settings,
  LayoutGrid,
} from "lucide-react";
import { type Lang, tr } from "@/lib/i18n";
import { type WorkspaceInfo, type VnTop50Company, type NormalizedResearchResult } from "@/lib/api";
import { RESEARCH_TEMPLATES } from "@/data/content";
import { Badge, Button, HighlightedExcerpt } from "./ui/primitives";
import { SelectableBox, SelectionDot } from "./ArcMotion";

export interface HistoryEntry {
  id: string;
  question: string;
  title: string;
  status: string;
  company: string;
  period: string;
  sourceMode: string;
  selectedVnSourceId?: string;
  knowledgeAsOf: string;
  answer: string;
  pinned: boolean;
  savedAt: string;
  result?: NormalizedResearchResult;
}

function ModalShell({
  open,
  onClose,
  label,
  children,
}: {
  open: boolean;
  onClose: () => void;
  label: string;
  children: React.ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.14 }}
          onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
          className="fixed inset-0 z-50 bg-[var(--bg-scrim)] flex items-start justify-center pt-[10vh] px-4 pb-8 overflow-y-auto"
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label={label}
            initial={{ opacity: 0, y: -8, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -6, scale: 0.98 }}
            transition={{ duration: 0.16 }}
            className="w-full max-w-[600px] bg-[var(--bg-elevated)] border border-[var(--border-strong)] rounded-[14px] shadow-2xl overflow-hidden"
          >
            {children}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export function CommandPaletteModal({
  open,
  onClose,
  lang,
  dark,
  workspace,
  vnTop50,
  history,
  onNavigate,
  onToggleLang,
  onToggleTheme,
  onPickCompany,
  onReopenHistory,
  onOpenShortcuts,
  onOpenTutorial,
}: {
  open: boolean;
  onClose: () => void;
  lang: Lang;
  dark: boolean;
  workspace: WorkspaceInfo | null;
  vnTop50: VnTop50Company[];
  history: HistoryEntry[];
  onNavigate: (route: string) => void;
  onToggleLang: () => void;
  onToggleTheme: () => void;
  onPickCompany: (q: string, sourceMode: string) => void;
  onReopenHistory: (entry: HistoryEntry) => void;
  onOpenShortcuts: () => void;
  onOpenTutorial: () => void;
}) {
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const isVi = lang === "vi";

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIdx(0);
    }
  }, [open]);

  const items = useMemo(() => {
    const list: { group: string; title: string; sub: string; icon: React.ReactNode; run: () => void }[] = [
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsResearch"), sub: "#/workspace/research", icon: <Search className="w-4 h-4" />, run: () => onNavigate("/workspace/research") },
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsOverview"), sub: "#/workspace/overview", icon: <LayoutGrid className="w-4 h-4" />, run: () => onNavigate("/workspace/overview") },
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsCompanies"), sub: "#/workspace/companies", icon: <Building2 className="w-4 h-4" />, run: () => onNavigate("/workspace/companies") },
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsDocuments"), sub: "#/workspace/documents", icon: <FileText className="w-4 h-4" />, run: () => onNavigate("/workspace/documents") },
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsCompare"), sub: "#/workspace/compare", icon: <Scale className="w-4 h-4" />, run: () => onNavigate("/workspace/compare") },
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsAnalysis"), sub: "#/workspace/analysis", icon: <BarChart3 className="w-4 h-4" />, run: () => onNavigate("/workspace/analysis") },
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsWatchlists"), sub: "#/workspace/watchlists", icon: <Star className="w-4 h-4" />, run: () => onNavigate("/workspace/watchlists") },
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsLibrary"), sub: "#/workspace/library", icon: <Bookmark className="w-4 h-4" />, run: () => onNavigate("/workspace/library") },
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsAlerts"), sub: "#/workspace/alerts", icon: <Bell className="w-4 h-4" />, run: () => onNavigate("/workspace/alerts") },
      { group: isVi ? "Không gian nghiên cứu" : "Workspace", title: tr(lang, "wsSettings"), sub: "#/workspace/settings", icon: <Settings className="w-4 h-4" />, run: () => onNavigate("/workspace/settings") },
      { group: isVi ? "Trang giới thiệu" : "Public Site", title: tr(lang, "navArchitecture"), sub: "#/architecture", icon: <Layers className="w-4 h-4" />, run: () => onNavigate("/architecture") },
      { group: isVi ? "Trang giới thiệu" : "Public Site", title: tr(lang, "navBenchmarks"), sub: "#/benchmarks", icon: <BarChart3 className="w-4 h-4" />, run: () => onNavigate("/benchmarks") },
      { group: isVi ? "Trang giới thiệu" : "Public Site", title: tr(lang, "navUsSec"), sub: "#/how-it-works/us-sec", icon: <FileText className="w-4 h-4" />, run: () => onNavigate("/how-it-works/us-sec") },
      { group: isVi ? "Trang giới thiệu" : "Public Site", title: tr(lang, "navVietnam"), sub: "#/how-it-works/vietnam", icon: <Globe className="w-4 h-4" />, run: () => onNavigate("/how-it-works/vietnam") },
      { group: isVi ? "Thao tác" : "Actions", title: isVi ? "Đổi ngôn ngữ EN / VI" : "Switch language EN / VI", sub: lang.toUpperCase(), icon: <Globe className="w-4 h-4" />, run: onToggleLang },
      { group: isVi ? "Thao tác" : "Actions", title: isVi ? "Chuyển giao diện Sáng / Tối" : "Toggle Light / Dark theme", sub: dark ? "Dark" : "Light", icon: dark ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />, run: onToggleTheme },
      { group: isVi ? "Thao tác" : "Actions", title: tr(lang, "kbShortcutsTitle"), sub: "Ctrl+/", icon: <Info className="w-4 h-4" />, run: onOpenShortcuts },
      { group: isVi ? "Thao tác" : "Actions", title: isVi ? "Chạy hướng dẫn tương tác" : "Start interactive walkthrough", sub: "Synthetic · $0", icon: <BookOpen className="w-4 h-4" />, run: onOpenTutorial },
    ];

    for (const co of workspace?.companies || []) {
      list.push({
        group: isVi ? "Doanh nghiệp" : "Companies",
        title: co,
        sub: "US SEC",
        icon: <Building2 className="w-4 h-4" />,
        run: () => onPickCompany(`What were ${co}'s total assets in FY2026?`, "frozen"),
      });
    }
    for (const co of vnTop50.slice(0, 50)) {
      list.push({
        group: isVi ? "Doanh nghiệp" : "Companies",
        title: `${co.ticker} · ${co.name}`,
        sub: "Vietnam HOSE",
        icon: <Building2 className="w-4 h-4" />,
        run: () => onPickCompany(`Doanh thu thuần năm 2024 của ${co.ticker} là bao nhiêu?`, "vn_filings"),
      });
    }
    for (const h of history.slice(0, 6)) {
      list.push({
        group: isVi ? "Đã lưu" : "Saved Research",
        title: h.title || h.question,
        sub: h.company || h.status,
        icon: <Bookmark className="w-4 h-4" />,
        run: () => onReopenHistory(h),
      });
    }

    const q = query.trim().toLowerCase();
    if (!q) return list.slice(0, 14);
    return list.filter((it) => `${it.title} ${it.sub} ${it.group}`.toLowerCase().includes(q)).slice(0, 16);
  }, [query, lang, dark, workspace, vnTop50, history]);

  const safeIdx = Math.max(0, Math.min(activeIdx, Math.max(0, items.length - 1)));

  return (
    <ModalShell open={open} onClose={onClose} label={tr(lang, "searchPlaceholder")}>
      <div className="flex items-center gap-3 px-4 py-3 border-b border-[var(--border-default)]">
        <Search className="w-4 h-4 text-[var(--ink-muted)] shrink-0" />
        <input
          autoFocus
          type="search"
          value={query}
          onChange={(e) => { setQuery(e.target.value); setActiveIdx(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setActiveIdx((i) => (i + 1) % Math.max(1, items.length)); }
            else if (e.key === "ArrowUp") { e.preventDefault(); setActiveIdx((i) => (i - 1 + Math.max(1, items.length)) % Math.max(1, items.length)); }
            else if (e.key === "Enter" && items[safeIdx]) { e.preventDefault(); onClose(); items[safeIdx].run(); }
          }}
          placeholder={tr(lang, "searchPlaceholder")}
          aria-label={tr(lang, "searchPlaceholder")}
          className="flex-1 bg-transparent border-0 text-[15px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:outline-none"
        />
        <kbd className="px-1.5 py-0.5 text-[11px] font-mono-code rounded border border-[var(--border-strong)] bg-[var(--bg-subtle)] text-[var(--ink-muted)]">ESC</kbd>
      </div>
      <div className="max-h-[380px] overflow-y-auto p-2">
        {items.length === 0 ? (
          <div className="py-10 text-center text-sm text-[var(--ink-muted)]">
            {isVi ? "Không tìm thấy kết quả phù hợp." : "No matching companies, screens, or commands."}
          </div>
        ) : (
          items.map((item, idx) => {
            const showGroup = idx === 0 || items[idx - 1].group !== item.group;
            return (
              <React.Fragment key={`${item.group}-${item.title}-${idx}`}>
                {showGroup && (
                  <div className="px-3 pt-2 pb-1 text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                    {item.group}
                  </div>
                )}
                <button
                  type="button"
                  onClick={() => { onClose(); item.run(); }}
                  onMouseEnter={() => setActiveIdx(idx)}
                  className={`w-full flex items-center justify-between gap-3 px-3 py-2 rounded-[8px] border-0 text-left text-sm cursor-pointer transition-colors ${
                    idx === safeIdx
                      ? "bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)]"
                      : "bg-transparent text-[var(--ink-primary)] hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  <span className="flex items-center gap-2.5 min-w-0 truncate">
                    {item.icon}
                    <span className="truncate">{item.title}</span>
                  </span>
                  <span className="text-xs font-mono-code text-[var(--ink-muted)] shrink-0">{item.sub}</span>
                </button>
              </React.Fragment>
            );
          })
        )}
      </div>
    </ModalShell>
  );
}

export function TemplatesModal({
  open,
  onClose,
  lang,
  liveSecEnabled,
  onPick,
}: {
  open: boolean;
  onClose: () => void;
  lang: Lang;
  liveSecEnabled: boolean;
  onPick: (q: string, sourceMode: string) => void;
}) {
  const [filter, setFilter] = useState("");
  const [companyVar, setCompanyVar] = useState("");
  const [periodVar, setPeriodVar] = useState("");
  const isVi = lang === "vi";
  const rows = RESEARCH_TEMPLATES.filter((it) => {
    const q = filter.trim().toLowerCase();
    if (!q) return true;
    return `${it.cat} ${it.labelEn} ${it.labelVi} ${it.qEn} ${it.qVi}`.toLowerCase().includes(q);
  });

  const fillTemplate = (tpl: (typeof RESEARCH_TEMPLATES)[0]) => {
    const raw = isVi ? tpl.qVi : tpl.qEn;
    const co = companyVar.trim() || tpl.defaultCompany;
    const per = periodVar.trim() || tpl.defaultPeriod;
    return raw.replaceAll("[company]", co).replaceAll("[period]", per);
  };

  return (
    <ModalShell open={open} onClose={onClose} label={tr(lang, "templatesBtn")}>
      <div className="flex items-center gap-3 px-4 py-3 border-b border-[var(--border-default)]">
        <BookOpen className="w-4 h-4 text-[var(--ink-muted)]" />
        <input
          autoFocus
          type="search"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder={isVi ? "Lọc 12 nhóm mẫu câu hỏi tài chính…" : "Filter 12 financial research categories…"}
          className="flex-1 bg-transparent border-0 text-sm text-[var(--ink-primary)] focus:outline-none"
        />
        <Button variant="ghost" size="icon" aria-label={tr(lang, "close")} onClick={onClose}>
          <X className="w-4 h-4" />
        </Button>
      </div>
      <div className="px-4 py-2.5 bg-[var(--bg-subtle)] border-b border-[var(--border-default)] flex items-center gap-2 text-xs">
        <span className="text-[var(--ink-muted)] shrink-0">{isVi ? "Biến động:" : "Variables:"}</span>
        <input
          type="text"
          value={companyVar}
          onChange={(e) => setCompanyVar(e.target.value)}
          placeholder={isVi ? "[company] vd: FPT, Cisco" : "[company] e.g., Cisco, FPT"}
          className="flex-1 h-7 px-2 rounded border border-[var(--border-strong)] bg-[var(--bg-surface)] text-xs"
        />
        <input
          type="text"
          value={periodVar}
          onChange={(e) => setPeriodVar(e.target.value)}
          placeholder={isVi ? "[period] vd: FY2024" : "[period] e.g., FY2026"}
          className="w-32 h-7 px-2 rounded border border-[var(--border-strong)] bg-[var(--bg-surface)] text-xs font-mono-code"
        />
      </div>
      <div className="max-h-[380px] overflow-y-auto p-2 space-y-1">
        {rows.map((item, idx) => {
          const qText = fillTemplate(item);
          const mode = item.source === "vn_filings" ? "vn_filings" : item.source === "live_sec" && liveSecEnabled ? "live_sec" : "frozen";
          return (
            <button
              key={idx}
              type="button"
              onClick={() => { onPick(qText, mode); onClose(); }}
              className="w-full flex items-center justify-between gap-3 px-3 py-2.5 rounded-[8px] border-0 bg-transparent hover:bg-[var(--brand-subtle)] text-left cursor-pointer"
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <Badge tone="neutral">{item.cat}</Badge>
                <span className="text-sm font-medium text-[var(--ink-primary)] truncate">{isVi ? item.labelVi : item.labelEn}</span>
              </div>
              <span className="text-xs text-[var(--ink-muted)] truncate max-w-[230px]">{qText}</span>
            </button>
          );
        })}
      </div>
    </ModalShell>
  );
}

export function OnboardingModal({
  open,
  lang,
  preferredMarket,
  onSetLang,
  onSetMarket,
  onSkip,
  onComplete,
}: {
  open: boolean;
  lang: Lang;
  preferredMarket: "us" | "vn" | "both";
  onSetLang: (l: Lang) => void;
  onSetMarket: (m: "us" | "vn" | "both") => void;
  onSkip: () => void;
  onComplete: (taskRoute: string, sourceMode?: string) => void;
}) {
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [selectedTask, setSelectedTask] = useState<string>("/workspace/research");
  const [sourceInspected, setSourceInspected] = useState(false);
  const isVi = lang === "vi";

  useEffect(() => {
    if (open) {
      setStep(1);
      setSourceInspected(false);
    }
  }, [open]);

  return (
    <ModalShell open={open} onClose={onSkip} label="Welcome to FiSco">
      <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--border-default)]">
        <div className="flex items-center gap-2.5">
          <h2 className="text-base font-bold">{isVi ? "Chào mừng đến với FiSco" : "Welcome to FiSco"}</h2>
          <Badge tone="brand">{step} / 3</Badge>
        </div>
        <Button variant="ghost" size="sm" onClick={onSkip}>
          {isVi ? "Bỏ qua" : "Skip"}
        </Button>
      </div>

      <div className="p-5 space-y-4">
        {step === 1 && (
          <>
            <div className="space-y-2">
              <div className="text-xs font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                {isVi ? "1. Chọn ngôn ngữ giao diện" : "1. Choose your preferred language"}
              </div>
              <LayoutGroup id="onboard-lang">
                <div role="radiogroup" className="grid grid-cols-2 gap-3">
                  {([["en", "English", "US SEC & international research"], ["vi", "Tiếng Việt", "BCTC Việt Nam (VAS) & quốc tế"]] as const).map(([code, title, sub]) => (
                    <SelectableBox
                      key={code}
                      selected={lang === code}
                      onSelect={() => onSetLang(code)}
                      ringId="onboard-lang-ring"
                      className="p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="text-sm font-bold text-[var(--ink-primary)]">{title}</div>
                        <SelectionDot selected={lang === code} />
                      </div>
                      <div className="text-xs text-[var(--ink-muted)] mt-0.5">{sub}</div>
                    </SelectableBox>
                  ))}
                </div>
              </LayoutGroup>
            </div>

            <div className="space-y-2">
              <div className="text-xs font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                {isVi ? "Thị trường báo cáo bạn thường phân tích?" : "Which financial reports do you research most?"}
              </div>
              <LayoutGroup id="onboard-mkt">
                <div role="radiogroup" className="grid grid-cols-3 gap-2.5">
                  {([
                    ["us", isVi ? "Hoa Kỳ (SEC)" : "United States"],
                    ["vn", isVi ? "Việt Nam (VAS)" : "Vietnam"],
                    ["both", isVi ? "Cả hai thị trường" : "Both"],
                  ] as const).map(([m, label]) => (
                    <SelectableBox
                      key={m}
                      selected={preferredMarket === m}
                      onSelect={() => onSetMarket(m)}
                      ringId="onboard-mkt-ring"
                      className="px-3 py-2.5"
                    >
                      <div className="flex items-center justify-between gap-1.5 text-xs font-semibold text-[var(--ink-primary)]">
                        <span>{label}</span>
                        <SelectionDot selected={preferredMarket === m} />
                      </div>
                    </SelectableBox>
                  ))}
                </div>
              </LayoutGroup>
            </div>
          </>
        )}

        {step === 2 && (
          <div className="space-y-2.5">
            <div className="text-xs font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              {isVi ? "2. Bạn muốn bắt đầu từ tác vụ nào?" : "2. What would you like to do first?"}
            </div>
            <LayoutGroup id="onboard-task">
              <div role="radiogroup" className="grid grid-cols-2 gap-3">
                {[
                  { route: "/workspace/research", title: isVi ? "Đặt câu hỏi tài chính" : "Ask a financial question", sub: isVi ? "Tra cứu doanh thu, biên lợi nhuận, dòng tiền" : "Query revenue, margins, cash flow & ratios" },
                  { route: "/workspace/compare", title: isVi ? "So sánh doanh nghiệp" : "Compare companies", sub: isVi ? "Bảng đối chiếu & biểu đồ ECharts" : "Side-by-side peer tables & ECharts" },
                  { route: "/workspace/companies", title: isVi ? "Khám phá báo cáo doanh nghiệp" : "Explore a financial report", sub: isVi ? "Hồ sơ công ty & bảng tài chính" : "Company profile & statement explorer" },
                  { route: "/workspace/documents", title: isVi ? "Tải lên tệp PDF của tôi" : "Upload my own document", sub: isVi ? "BCTC Việt Nam cục bộ (tối đa 38 MiB)" : "Local Vietnamese PDF indexing (max 38 MiB)" },
                ].map((t) => (
                  <SelectableBox
                    key={t.route}
                    selected={selectedTask === t.route}
                    onSelect={() => setSelectedTask(t.route)}
                    ringId="onboard-task-ring"
                    className="p-3.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="text-sm font-bold text-[var(--ink-primary)]">{t.title}</div>
                      <SelectionDot selected={selectedTask === t.route} />
                    </div>
                    <div className="text-xs text-[var(--ink-muted)] mt-0.5">{t.sub}</div>
                  </SelectableBox>
                ))}
              </div>
            </LayoutGroup>
          </div>
        )}

        {step === 3 && (
          <div className="space-y-3">
            <div className="text-xs font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              {isVi ? "3. Kiểm chứng con số từ nguồn gốc (Dữ liệu tổng hợp · $0)" : "3. Verify figures against the original filing (Synthetic · $0)"}
            </div>
            <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">
              {isVi
                ? "Nhấn vào thẻ trích dẫn bên dưới để xem cách FiSco mở thẳng tới đúng dòng bảng trên trang PDF gốc:"
                : "Click the citation pill below to preview how FiSco traces every number directly back to the original filing page:"}
            </p>
            <div className="p-4 rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-subtle)] space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-semibold">Meridian Industrial Corp · FY2024 Operating Margin: <strong>18.40%</strong></span>
                <button
                  type="button"
                  onClick={() => setSourceInspected(true)}
                  className="px-2 py-1 rounded bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)] border border-[var(--brand-subtle-border)] text-xs font-semibold cursor-pointer hover:bg-[var(--btn-accent-bg)] hover:text-white"
                >
                  [Source 1 · p.64]
                </button>
              </div>
              {sourceInspected && (
                <HighlightedExcerpt
                  text={"Consolidated Statements of Operations (Page 64)\nNet sales ..................... $3,000.0M\nOperating income ..............   $552.0M  -> 552.0 / 3,000.0 = 18.40%"}
                  needle="$552.0M"
                />
              )}
            </div>
          </div>
        )}
      </div>

      <div className="flex items-center justify-between px-5 py-3.5 border-t border-[var(--border-default)] bg-[var(--bg-subtle)]">
        <Button variant="secondary" size="sm" disabled={step === 1} onClick={() => setStep((s) => (s > 1 ? ((s - 1) as 1 | 2 | 3) : 1))}>
          <ChevronLeft className="w-4 h-4" /> {isVi ? "Quay lại" : "Back"}
        </Button>
        {step < 3 ? (
          <Button variant="primary" size="sm" onClick={() => setStep((s) => ((s + 1) as 1 | 2 | 3))}>
            {isVi ? "Tiếp theo" : "Continue"} <ChevronRight className="w-4 h-4" />
          </Button>
        ) : (
          <Button
            variant="primary"
            size="sm"
            onClick={() => onComplete(selectedTask, preferredMarket === "vn" ? "vn_filings" : "frozen")}
          >
            {isVi ? "Vào không gian làm việc" : "Start researching"} <ArrowRight className="w-4 h-4" />
          </Button>
        )}
      </div>
    </ModalShell>
  );
}

export function KeyboardShortcutsModal({ open, onClose, lang }: { open: boolean; onClose: () => void; lang: Lang }) {
  const isVi = lang === "vi";
  const rows = [
    ["Ctrl / Cmd + K", isVi ? "Mở bảng tìm kiếm & điều hướng nhanh" : "Open global search & command palette"],
    ["Ctrl / Cmd + Enter", isVi ? "Gửi câu hỏi nghiên cứu" : "Submit financial research question"],
    ["Shift + Enter", isVi ? "Xuống dòng trong ô câu hỏi" : "Insert a new line in the research composer"],
    ["Escape", isVi ? "Đóng hộp thoại hoặc bảng bằng chứng" : "Dismiss active overlay or evidence viewer"],
    ["Ctrl / Cmd + /", isVi ? "Xem danh sách phím tắt" : "Open keyboard shortcuts"],
  ];
  return (
    <ModalShell open={open} onClose={onClose} label={tr(lang, "kbShortcutsTitle")}>
      <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--border-default)]">
        <h2 className="text-base font-semibold">{tr(lang, "kbShortcutsTitle")}</h2>
        <Button variant="ghost" size="icon" aria-label={tr(lang, "close")} onClick={onClose}><X className="w-4 h-4" /></Button>
      </div>
      <div className="p-5 space-y-2">
        {rows.map(([k, d]) => (
          <div key={k} className="flex items-center justify-between gap-4 py-2 border-b border-[var(--border-default)] last:border-b-0 text-sm">
            <span className="text-[var(--ink-secondary)]">{d}</span>
            <kbd className="px-2 py-0.5 font-mono-code text-xs rounded border border-[var(--border-strong)] bg-[var(--bg-subtle)]">{k}</kbd>
          </div>
        ))}
      </div>
    </ModalShell>
  );
}

export function InteractiveTutorialModal({
  open,
  onClose,
  lang,
  onFinish,
}: {
  open: boolean;
  onClose: () => void;
  lang: Lang;
  onFinish: () => void;
}) {
  const [step, setStep] = useState(0);
  const isVi = lang === "vi";
  const steps = [
    { t: isVi ? "1. Chọn doanh nghiệp" : "1. Select a company", b: isVi ? "Chọn Meridian Industrial Corp (dữ liệu tổng hợp) từ danh sách hoặc gõ trực tiếp vào ô câu hỏi." : "Select Meridian Industrial Corp (synthetic) or type the company name directly." },
    { t: isVi ? "2. Chọn báo cáo & mốc thời gian" : "2. Choose filing & cutoff date", b: isVi ? "Giới hạn vào Báo cáo thường niên FY2024 (10-K) và mốc ngày công bố 31/12/2025." : "Scope to the FY2024 Form 10-K with an explicit information cutoff date." },
    { t: isVi ? "3. Đặt câu hỏi tài chính" : "3. Ask a financial question", b: isVi ? "“Biên lợi nhuận hoạt động của Meridian Industrial thay đổi thế nào giữa FY2023 và FY2024?”" : "“How did Meridian Industrial's operating margin change between FY2023 and FY2024?”" },
    { t: isVi ? "4. Theo dõi tiến độ thực tế" : "4. Observe streamed stages", b: isVi ? "FiSco hiển thị từng giai đoạn thật từ luồng xử lý backend — không dùng thanh phần trăm giả." : "FiSco streams actual backend processing stages with elapsed time and a Stop button." },
    { t: isVi ? "5. Đọc phiếu phân tích" : "5. Read the financial note", b: isVi ? "Dẫn đầu bằng con số trọng tâm 18,40% (+1,20 điểm %) kèm bảng số liệu thẳng hàng." : "Leads with the headline KPI (18.40%, +1.20 pp) and a sortable TanStack financial table." },
    { t: isVi ? "6. Mở rộng cách tính Decimal" : "6. Inspect exact Decimal math", b: isVi ? "(552,0 ÷ 3.000,0) − (430,0 ÷ 2.500,0) = +1,20 điểm %. Mọi toán hạng gắn nguồn riêng." : "(552.0 ÷ 3,000.0) − (430.0 ÷ 2,500.0) = +1.20 pp. Every operand links to its filing source." },
    { t: isVi ? "7. Đối chiếu trực tiếp trên PDF.js" : "7. Verify on rendered PDF.js page", b: isVi ? "Nhấn [Source 1] để mở bảng Bằng chứng song song hiển thị trang PDF gốc kèm zoom và chuyển trang." : "Click [Source 1] to open the resizable PDF.js Evidence Panel directly to the cited page." },
    { t: isVi ? "8. Lưu & xuất bản nghiên cứu" : "8. Save & export brief", b: isVi ? "Lưu vào Thư viện để mở lại tức thì mà không gọi lại API, hoặc xuất Executive One-Pager." : "Save to the Library to reopen without regenerating, or export an Executive One-Pager." },
  ];
  const cur = steps[step];

  return (
    <ModalShell open={open} onClose={onClose} label="Interactive walkthrough">
      <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--border-default)]">
        <div className="flex items-center gap-2.5">
          <h2 className="text-base font-semibold">{isVi ? "Hướng dẫn thực hành (Tổng hợp · $0)" : "Interactive Walkthrough (Synthetic · $0)"}</h2>
          <Badge tone="brand">{step + 1} / {steps.length}</Badge>
        </div>
        <Button variant="ghost" size="icon" aria-label={tr(lang, "close")} onClick={onClose}><X className="w-4 h-4" /></Button>
      </div>
      <div className="p-5 space-y-3">
        <h3 className="text-base font-semibold text-[var(--ink-primary)]">{cur.t}</h3>
        <p className="text-sm text-[var(--ink-secondary)] leading-relaxed">{cur.b}</p>
        {step >= 4 && (
          <HighlightedExcerpt text={"FY2023: 430.0 / 2,500.0 = 17.20%\nFY2024: 552.0 / 3,000.0 = 18.40%\nDelta:  +1.20 pp (+120 bps)  [Source 1 · p.64]"} needle="+1.20 pp" />
        )}
      </div>
      <div className="flex items-center justify-between px-5 py-3.5 border-t border-[var(--border-default)] bg-[var(--bg-subtle)]">
        <Button variant="secondary" size="sm" disabled={step === 0} onClick={() => setStep((s) => s - 1)}>
          <ChevronLeft className="w-4 h-4" /> {isVi ? "Trước" : "Previous"}
        </Button>
        {step < steps.length - 1 ? (
          <Button variant="primary" size="sm" onClick={() => setStep((s) => s + 1)}>
            {isVi ? "Tiếp theo" : "Next"} <ChevronRight className="w-4 h-4" />
          </Button>
        ) : (
          <Button variant="primary" size="sm" onClick={() => { onClose(); onFinish(); }}>
            {tr(lang, "openWorkspace")} <ArrowRight className="w-4 h-4" />
          </Button>
        )}
      </div>
    </ModalShell>
  );
}

export function FeedbackModal({
  open,
  onClose,
  lang,
  question,
  onToast,
}: {
  open: boolean;
  onClose: () => void;
  lang: Lang;
  question: string;
  onToast: (msg: string) => void;
}) {
  const isVi = lang === "vi";
  const [category, setCategory] = useState("incorrect_value");
  const [note, setNote] = useState("");
  return (
    <ModalShell open={open} onClose={onClose} label={tr(lang, "reportIssue")}>
      <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--border-default)]">
        <h2 className="text-base font-semibold">{tr(lang, "reportIssue")}</h2>
        <Button variant="ghost" size="icon" aria-label={tr(lang, "close")} onClick={onClose}><X className="w-4 h-4" /></Button>
      </div>
      <div className="p-5 space-y-4">
        <div className="p-3 rounded-[8px] bg-[var(--brand-subtle)] border border-[var(--brand-subtle-border)] text-xs text-[var(--brand-subtle-ink)]">
          {isVi
            ? "Báo lỗi chỉ được sao chép cục bộ để bạn tự gửi. FiSco không tự động truyền tài liệu PDF hay lịch sử cá nhân ra ngoài."
            : "This report is copied locally for manual submission. No private filings or session history are transmitted externally."}
        </div>
        <label className="block space-y-1.5">
          <span className="text-xs font-semibold text-[var(--ink-secondary)]">{isVi ? "Loại vấn đề" : "Category"}</span>
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className="w-full h-9 px-3 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] text-sm"
          >
            <option value="incorrect_value">{isVi ? "Sai số liệu tài chính" : "Incorrect financial value"}</option>
            <option value="wrong_period">{isVi ? "Sai kỳ báo cáo" : "Wrong reporting period"}</option>
            <option value="wrong_source">{isVi ? "Sai nguồn trích dẫn" : "Incorrect source citation"}</option>
            <option value="missing_info">{isVi ? "Thiếu thông tin" : "Missing information"}</option>
            <option value="ui_issue">{isVi ? "Vấn đề giao diện" : "Interface problem"}</option>
          </select>
        </label>
        <label className="block space-y-1.5">
          <span className="text-xs font-semibold text-[var(--ink-secondary)]">{isVi ? "Chi tiết" : "Details"}</span>
          <textarea
            rows={3}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            className="w-full p-3 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] text-sm resize-y"
          />
        </label>
      </div>
      <div className="flex items-center justify-end gap-2 px-5 py-3.5 border-t border-[var(--border-default)] bg-[var(--bg-subtle)]">
        <Button variant="secondary" size="sm" onClick={onClose}>{tr(lang, "close")}</Button>
        <Button
          variant="primary"
          size="sm"
          onClick={async () => {
            const payload = JSON.stringify({ category, question, note, timestamp: new Date().toISOString() }, null, 2);
            try { await navigator.clipboard.writeText(payload); } catch { /* ignore */ }
            onClose();
            onToast(isVi ? "Đã sao chép báo cáo lỗi." : "Issue summary copied to clipboard.");
          }}
        >
          {isVi ? "Sao chép báo cáo" : "Copy issue summary"}
        </Button>
      </div>
    </ModalShell>
  );
}
