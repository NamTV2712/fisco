import React, { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import {
  Activity,
  FileCheck2,
  Search,
  Plus,
  LayoutGrid,
  Building2,
  FileText,
  Scale,
  BarChart3,
  Star,
  Bookmark,
  Bell,
  BookOpen,
  Settings,
  Globe,
  Sun,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Terminal,
  SlidersHorizontal,
  MessageSquareText,
  ArrowUpRight,
} from "lucide-react";
import {
  Api,
  classifyError,
  type NormalizedResearchResult,
  type SourceRecord,
  type VnSourceItem,
  type VnTop50Company,
  type WorkspaceInfo,
} from "@/lib/api";
import { type Lang, tr } from "@/lib/i18n";
import { BrandMark, Button } from "@/components/ui/primitives";
import { PdfEvidenceViewer } from "@/components/PdfEvidenceViewer";
import { MiniAssistant } from "@/components/MiniAssistant";
import { AnimatedSwap, ARC_MOTION } from "@/components/ArcMotion";
import {
  ObservabilityScreen,
  ResearchReportsScreen,
  type TelemetryRun,
} from "@/features/PlatformProModules";
import {
  CommandPaletteModal,
  FeedbackModal,
  type HistoryEntry,
  InteractiveTutorialModal,
  KeyboardShortcutsModal,
  OnboardingModal,
  TemplatesModal,
} from "@/components/Overlays";
import { mapStageToLifecycle, type ResearchSessionState, WorkspaceResearchView } from "@/features/WorkspaceResearch";
import {
  AlertsScreen,
  AnalysisStudioScreen,
  CompaniesScreen,
  CompareScreen,
  DocumentsScreen,
  GuidesScreen,
  LibraryScreen,
  OverviewScreen,
  SettingsScreen,
  type WatchlistEntry,
  WatchlistsScreen,
} from "@/features/WorkspaceScreens";
import {
  AboutPrivacyChangelogPage,
  ArchitecturePage,
  BenchmarksPage,
  CoveragePage,
  DocsPage,
  ExamplesPage,
  GlossaryPage,
  LandingPage,
  MethodologyPage,
  PublicFooter,
  PublicHeader,
  UsSecPipelinePage,
  VietnamPipelinePage,
} from "@/features/PublicSite";

const PREFS_KEY = "fisco.ui.prefs.v3";
const HISTORY_KEY = "fisco.ui.history.v3";
const WATCHLIST_KEY = "fisco.ui.watchlist.v3";

function readHashRoute(): string {
  const raw = (window.location.hash || "#/").replace(/^#/, "");
  if (!raw || raw === "") return "/";
  const normalized = raw.startsWith("/") ? raw : `/${raw}`;
  if (normalized === "/workspace") return "/workspace/research";
  return normalized;
}

function loadJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

const clearIssuer = { selectedCompany: "", selectedTicker: "", selectedMarket: "" } as const;
const clearScope = { ...clearIssuer, reportingPeriod: "", selectedVnSourceId: "" };

function updateDraft(prev: ResearchSessionState, patch: Partial<ResearchSessionState>): ResearchSessionState {
  const switched = patch.sourceMode !== undefined && patch.sourceMode !== prev.sourceMode;
  const next = { ...prev, ...(switched || patch.selectedVnSourceId ? clearScope : {}), ...patch };
  if (patch.selectedCompany) next.selectedVnSourceId = "";
  if (/(?:\bFY\s*|\b)(?:19|20)\d{2}\b|latest|mới nhất/i.test(next.question)) next.reportingPeriod = "";
  return { ...next, lifecycle: "IDLE", error: null, result: null, submittedQuestion: "", stages: [] };
}

export function App() {
  const savedPrefs = useRef(
    loadJson<{
      lang: Lang;
      theme: "light" | "dark" | "system";
      sidebarCollapsed: boolean;
      sidebarWidth?: number;
      devMode?: boolean;
      preferredMarket?: "us" | "vn" | "both";
      onboardingDone?: boolean;
    }>(PREFS_KEY, {
      lang: "en",
      theme: "light",
      sidebarCollapsed: false,
      sidebarWidth: 244,
      devMode: false,
      preferredMarket: "both",
      onboardingDone: true,
    }),
  ).current;

  const [route, setRoute] = useState<string>(() => readHashRoute());
  const [lang, setLang] = useState<Lang>(savedPrefs.lang);
  const [theme, setTheme] = useState<"light" | "dark" | "system">(savedPrefs.theme);
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(savedPrefs.sidebarCollapsed);
  const [sidebarWidth, setSidebarWidth] = useState<number>(
    Math.max(200, Math.min(340, savedPrefs.sidebarWidth || 244)),
  );
  const [sidebarResizing, setSidebarResizing] = useState<boolean>(false);
  const [preferredMarket, setPreferredMarket] = useState<"us" | "vn" | "both">(savedPrefs.preferredMarket || "both");
  const [onboardingDone, setOnboardingDone] = useState<boolean>(savedPrefs.onboardingDone !== false);
  const [onboardingOpen, setOnboardingOpen] = useState(false);
  const [devMode, setDevMode] = useState<boolean>(Boolean(savedPrefs.devMode));
  const autoCollapsedForEvidenceRef = useRef<boolean>(false);
  const userSetSourceModeRef = useRef<boolean>(false);

  const [workspace, setWorkspace] = useState<WorkspaceInfo | null>(null);
  const [vnSources, setVnSources] = useState<VnSourceItem[]>([]);
  const [vnTop50, setVnTop50] = useState<VnTop50Company[]>([]);
  const [telemetryRuns, setTelemetryRuns] = useState<TelemetryRun[]>([]);
  const [history, setHistory] = useState<HistoryEntry[]>(() => loadJson<HistoryEntry[]>(HISTORY_KEY, []));
  const [watchlist, setWatchlist] = useState<WatchlistEntry[]>(() =>
    loadJson<WatchlistEntry[]>(WATCHLIST_KEY, []),
  );

  const [research, setResearch] = useState<ResearchSessionState>({
    lifecycle: "IDLE",
    question: "",
    selectedCompany: "",
    selectedMarket: "",
    reportingPeriod: "",
    sourceMode: "frozen",
    searchMode: "auto",
    answerLanguage: "auto",
    selectedVnSourceId: "",
    knowledgeAsOf: "",
    elapsedSec: 0,
    stages: [],
    result: null,
    error: null,
  });

  const [evidence, setEvidence] = useState<{
    open: boolean;
    sources: SourceRecord[];
    activeIndex: number;
    claimText?: string;
  }>({ open: false, sources: [], activeIndex: 0 });

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [templatesOpen, setTemplatesOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [tutorialOpen, setTutorialOpen] = useState(false);
  const [feedbackOpen, setFeedbackOpen] = useState(false);
  const [copilotOpen, setCopilotOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const reduce = useReducedMotion();

  const activeRequest = useRef<{ key: string; controller: AbortController } | null>(null);
  const reqIdRef = useRef<number>(0);
  const timerRef = useRef<number | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 2800);
  }, []);

  // Resolve active dark theme
  const prefersDark = typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  const isDark = theme === "dark" || (theme === "system" && prefersDark);

  useEffect(() => {
    document.documentElement.dataset.theme = isDark ? "dark" : "light";
    document.documentElement.lang = lang;
    try {
      localStorage.setItem(
        PREFS_KEY,
        JSON.stringify({ lang, theme, sidebarCollapsed, sidebarWidth, devMode, preferredMarket, onboardingDone }),
      );
    } catch { /* ignore */ }
  }, [lang, theme, sidebarCollapsed, sidebarWidth, devMode, preferredMarket, onboardingDone, isDark]);

  useEffect(() => {
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(history.slice(0, 50)));
    } catch { /* ignore */ }
  }, [history]);

  useEffect(() => {
    try {
      localStorage.setItem(WATCHLIST_KEY, JSON.stringify(watchlist));
    } catch { /* ignore */ }
  }, [watchlist]);

  // Hash navigation listener
  const navigate = useCallback((target: string) => {
    const clean = target.startsWith("/") ? target : `/${target}`;
    const resolved = clean === "/workspace" ? "/workspace/research" : clean;
    if (window.location.hash !== `#${resolved}`) {
      window.location.hash = `#${resolved}`;
    }
    setRoute(resolved);
    window.scrollTo({ top: 0, behavior: "auto" });
  }, []);

  useEffect(() => {
    const onHash = () => setRoute(readHashRoute());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // Load workspace inventory on mount
  const refreshInventory = useCallback(async () => {
    try {
      const ws = await Api.loadWorkspace();
      setWorkspace(ws);
      if (ws?.live_sec_enabled && !userSetSourceModeRef.current) {
        setResearch((prev) =>
          prev.lifecycle === "IDLE" && !prev.question && !prev.selectedCompany && prev.sourceMode === "frozen"
            ? { ...prev, sourceMode: "live_sec" }
            : prev,
        );
      }
    } catch { /* offline / degraded */ }
    try {
      const vn = await Api.loadVnSources();
      setVnSources(vn.sources || []);
    } catch { /* ignore */ }
    try {
      const top = await Api.loadVnTop50();
      setVnTop50(top.companies || []);
    } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    void refreshInventory();
  }, [refreshInventory]);

  const closeEvidence = useCallback(() => {
    setEvidence((ev) => ({ ...ev, open: false }));
    if (autoCollapsedForEvidenceRef.current) {
      autoCollapsedForEvidenceRef.current = false;
      setSidebarCollapsed(false);
    }
  }, []);

  // Global keyboard shortcuts (respecting Vietnamese IME composition!)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      } else if ((e.ctrlKey || e.metaKey) && e.key === "/") {
        e.preventDefault();
        setShortcutsOpen((v) => !v);
      } else if (e.key === "Escape") {
        if (evidence.open && !paletteOpen && !templatesOpen && !shortcutsOpen && !tutorialOpen && !feedbackOpen) {
          closeEvidence();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [evidence.open, paletteOpen, templatesOpen, shortcutsOpen, tutorialOpen, feedbackOpen, closeEvidence]);

  const clearRequest = useCallback(() => {
    activeRequest.current?.controller.abort();
    activeRequest.current = null;
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    reqIdRef.current += 1;
  }, []);

  const editResearch = useCallback((patch: Partial<ResearchSessionState>) => {
    if (patch.sourceMode !== undefined) userSetSourceModeRef.current = true;
    clearRequest();
    setResearch(prev => updateDraft(prev, patch));
    setEvidence(prev => prev.open ? { open: false, sources: [], activeIndex: 0 } : prev);
  }, [clearRequest]);

  const stopResearch = useCallback(() => {
    clearRequest();
    setResearch((prev) => ({
      ...prev,
      lifecycle: prev.result ? "COMPLETE" : "CANCELLED",
    }));
    showToast(tr(lang, "cancelledNotice"));
  }, [clearRequest, lang, showToast]);

  const recordResearch = useCallback((
    q: string, res: NormalizedResearchResult, recordedStages: string[], started: number, selectedVnSourceId = "",
  ) => {
    const sourceMode = res.source_mode;
    if (sourceMode === "vn_filings" && res.sources.some(s => s.source_id && !vnSources.some(d => d.source_id === s.source_id && d.cached_locally))) {
      void refreshInventory();
    }
    const wallMs = res.usage.wall_time_ms || (Date.now() - started);
    setTelemetryRuns((prev) => [
      {
        id: `run-${Date.now()}-${started}`,
        timestamp: new Date().toISOString(),
        question: q,
        sourceMode,
        route: res.route,
        status: res.status,
        wallTimeMs: wallMs,
        retrievalCalls: res.usage.retrieval_calls,
        toolCalls: res.usage.tool_calls,
        llmCalls: res.usage.llm_calls,
        sourcesCount: res.sources.length,
        cellsCount: res.cells.length,
        claimsVerified: res.verification.claims.filter((c) => c.status === "VERIFIED").length,
        claimsTotal: res.verification.claims.length,
        reasonCodes: res.verification.reason_codes,
        stages: recordedStages,
        company: res.meta.company || "—",
        period: res.meta.period || "—",
      },
      ...prev,
    ].slice(0, 60));

    // Persist in local Research Library
    const entry: HistoryEntry = {
      id: `res-${Date.now()}`,
      question: q,
      title: q,
      status: res.status,
      company: res.meta.company,
      period: res.meta.period,
      sourceMode,
      selectedVnSourceId,
      knowledgeAsOf: res.knowledge_as_of || "",
      answer: res.answer,
      pinned: false,
      savedAt: new Date().toISOString(),
      result: res,
    };
    setHistory((prev) => [entry, ...prev.filter(h => h.pinned || h.question !== q || h.sourceMode !== sourceMode
      || h.selectedVnSourceId !== selectedVnSourceId || h.knowledgeAsOf !== entry.knowledgeAsOf)].slice(0, 40));
  }, [refreshInventory, vnSources]);

  const submitResearch = useCallback(
    async (overrideQ?: string, overrideMode?: string, overrideSource?: string, pinnedSource?: string, cutoff = research.knowledgeAsOf) => {
      const draft = (overrideQ ?? research.question).trim();
      if (!draft) return;
      const sourceMode = overrideSource ?? research.sourceMode;
      const context = overrideQ ? clearScope : research;
      const compatible = context.selectedMarket === (sourceMode === "vn_filings" ? "VN" : "US");
      const company = compatible && !context.selectedVnSourceId
        ? (sourceMode === "frozen" ? context.selectedCompany : context.selectedTicker || context.selectedCompany)
        : "";
      const alreadyNamed = draft.toLowerCase().includes(company.toLowerCase()) ||
        (context.selectedTicker && draft.toUpperCase().split(/[^A-Z0-9]+/).includes(context.selectedTicker));
      const title = [alreadyNamed ? "" : company, context.reportingPeriod].filter(Boolean).join(" ");
      const q = title ? title + ": " + draft : draft;
      const searchMode = overrideMode ?? research.searchMode;
      const selectedVnSourceId = sourceMode === "vn_filings" || sourceMode === "archive"
        ? (pinnedSource ?? (overrideQ ? "" : research.selectedVnSourceId)) : "";

      const request = {
        question: q,
        mode: searchMode,
        language: research.answerLanguage,
        source_mode: sourceMode,
        knowledge_as_of: cutoff || undefined,
        selected_source_id: selectedVnSourceId || undefined,
      };
      // Two submissions can arrive before React switches the form to its running state.
      const key = JSON.stringify(request);
      if (activeRequest.current?.key === key) return;
      activeRequest.current?.controller.abort();
      if (timerRef.current !== null) window.clearInterval(timerRef.current);

      const myReqId = ++reqIdRef.current;
      const controller = new AbortController();
      activeRequest.current = { key, controller };

      // Clear stale evidence panel when starting a new question (UI-32)
      setEvidence({ open: false, sources: [], activeIndex: 0 });
      setResearch((prev) => ({
        ...prev,
        ...(overrideQ ? clearScope : {}),
        question: draft,
        submittedQuestion: q,
        knowledgeAsOf: cutoff,
        sourceMode,
        searchMode,
        selectedVnSourceId,
        lifecycle: "VALIDATING",
        elapsedSec: 0,
        stages: ["understanding_question"],
        result: null,
        error: null,
      }));

      const started = Date.now();
      const recordedStages: string[] = ["understanding_question"];
      timerRef.current = window.setInterval(() => {
        if (reqIdRef.current !== myReqId) return;
        setResearch((prev) => ({ ...prev, elapsedSec: (Date.now() - started) / 1000 }));
      }, 250);

      try {
        const res = await Api.streamResearch(
          request,
          {
            signal: controller.signal,
            onProgress: (stage) => {
              if (reqIdRef.current !== myReqId) return;
              if (!recordedStages.includes(stage)) recordedStages.push(stage);
              setResearch((prev) => ({
                ...prev,
                lifecycle: mapStageToLifecycle(stage),
                stages: [...prev.stages.filter(s => s !== stage && s !== "waiting_for_workspace"), stage],
              }));
            },
          },
        );
        if (reqIdRef.current !== myReqId) return;
        if (timerRef.current !== null) { window.clearInterval(timerRef.current); timerRef.current = null; }
        activeRequest.current = null;

        recordResearch(q, res, recordedStages, started, selectedVnSourceId);
        const nextLife =
          res.status === "PARTIAL"
            ? "PARTIAL"
            : ["ABSTAIN", "UNSUPPORTED", "REJECTED"].includes(res.status)
              ? "INSUFFICIENT_EVIDENCE"
              : "COMPLETE";

        setResearch((prev) => ({
          ...prev,
          lifecycle: nextLife,
          elapsedSec: (Date.now() - started) / 1000,
          result: res,
          error: null,
        }));

      } catch (err) {
        if (reqIdRef.current !== myReqId) return;
        if (timerRef.current !== null) { window.clearInterval(timerRef.current); timerRef.current = null; }
        activeRequest.current = null;
        if (err instanceof Error && err.name === "AbortError") return;
        setResearch((prev) => ({
          ...prev,
          lifecycle: "ERROR",
          error: classifyError(err, lang),
        }));
      }
    },
    [research, lang, recordResearch],
  );

  const openSources = useCallback((sources: SourceRecord[], idx: number, claimText?: string) => {
    if (!sources.length) return;
    if (typeof window !== "undefined" && window.innerWidth < 1480 && !sidebarCollapsed) {
      autoCollapsedForEvidenceRef.current = true;
      setSidebarCollapsed(true);
    }
    setEvidence({
      open: true,
      sources,
      activeIndex: Math.max(0, Math.min(idx, sources.length - 1)),
      claimText,
    });
  }, [sidebarCollapsed]);

  const startSidebarResize = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      const startX = e.clientX;
      const startW = sidebarWidth;
      setSidebarResizing(true);
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
      const onMove = (ev: MouseEvent) => {
        setSidebarWidth(Math.max(200, Math.min(340, startW + (ev.clientX - startX))));
      };
      const onUp = () => {
        setSidebarResizing(false);
        document.body.style.cursor = "";
        document.body.style.userSelect = "";
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    },
    [sidebarWidth],
  );

  const openCitation = useCallback(
    (citationNum: number, claimText: string) => {
      const sources = research.result?.sources || [];
      if (!sources.length) return;
      const idx = Math.max(
        0,
        sources.findIndex((s) => Number(s.citation) === citationNum),
      );
      openSources(sources, idx, claimText);
    },
    [research.result, openSources],
  );

  const reopenHistory = useCallback(
    (entry: HistoryEntry) => {
      clearRequest();
      setEvidence({ open: false, sources: [], activeIndex: 0 });
      setResearch((prev) => ({
        ...prev,
        ...clearScope,
        submittedQuestion: entry.question,
        question: entry.question,
        sourceMode: entry.sourceMode || prev.sourceMode,
        selectedVnSourceId: entry.selectedVnSourceId || "",
        knowledgeAsOf: entry.sourceMode === "archive" ? "" : entry.knowledgeAsOf || "",
        lifecycle: entry.result ? "COMPLETE" : "IDLE",
        result: entry.result || null,
        error: null,
      }));
      navigate("/workspace/research");
    },
    [navigate, clearRequest],
  );

  const launchQuestionInWorkspace = useCallback(
    (q: string, sourceMode?: string, vnSourceId?: string) => {
      const tokens = new Set(q.match(/[\p{L}\d]+/gu));
      const vnIssuer = vnTop50.some(c => tokens.has(c.ticker)) || vnSources.some(d => tokens.has(d.issuer));
      const mode = sourceMode || (workspace?.vn_enabled && vnIssuer ? "vn_filings" : "frozen");
      navigate("/workspace/research");
      void submitResearch(q, "auto", mode, vnSourceId);
    },
    [navigate, submitResearch, workspace, vnTop50, vnSources],
  );

  const isWorkspaceRoute = route.startsWith("/workspace");

  const renderPublicPage = () => {
    switch (route) {
      case "/architecture":
        return <ArchitecturePage lang={lang} onNavigate={navigate} />;
      case "/how-it-works/us-sec":
        return <UsSecPipelinePage lang={lang} onTryQuestion={(q, m) => launchQuestionInWorkspace(q, m)} />;
      case "/how-it-works/vietnam":
        return <VietnamPipelinePage lang={lang} onTryQuestion={(q, m) => launchQuestionInWorkspace(q, m)} />;
      case "/methodology":
        return <MethodologyPage lang={lang} />;
      case "/benchmarks":
        return <BenchmarksPage lang={lang} dark={isDark} />;
      case "/coverage":
        return <CoveragePage lang={lang} workspace={workspace} vnSources={vnSources} vnTop50={vnTop50} onNavigate={navigate} />;
      case "/examples":
        return <ExamplesPage lang={lang} onTryQuestion={(q, m) => launchQuestionInWorkspace(q, m)} />;
      case "/docs":
        return <DocsPage lang={lang} onTryQuestion={(q, m) => launchQuestionInWorkspace(q, m)} />;
      case "/glossary":
        return <GlossaryPage lang={lang} />;
      case "/about":
        return <AboutPrivacyChangelogPage mode="about" lang={lang} />;
      case "/privacy":
        return <AboutPrivacyChangelogPage mode="privacy" lang={lang} />;
      case "/changelog":
        return <AboutPrivacyChangelogPage mode="changelog" lang={lang} />;
      default:
        return (
          <LandingPage
            lang={lang}
            dark={isDark}
            workspace={workspace}
            vnSources={vnSources}
            onNavigate={navigate}
            onTryQuestion={(q, m) => launchQuestionInWorkspace(q, m)}
          />
        );
    }
  };

  const navGroups = [
    {
      label: tr(lang, "wsGroupResearch"),
      items: [
        { route: "/workspace/overview", icon: LayoutGrid, label: tr(lang, "wsOverview") },
        { route: "/workspace/research", icon: Search, label: tr(lang, "wsResearch") },
        { route: "/workspace/companies", icon: Building2, label: tr(lang, "wsCompanies") },
        { route: "/workspace/documents", icon: FileText, label: tr(lang, "wsDocuments") },
        { route: "/workspace/compare", icon: Scale, label: tr(lang, "wsCompare") },
        { route: "/workspace/analysis", icon: BarChart3, label: tr(lang, "wsAnalysis") },
        { route: "/workspace/reports", icon: FileCheck2, label: lang === "vi" ? "Báo cáo AI (PDF)" : "AI Research Report" },
        { route: "/workspace/observability", icon: Activity, label: lang === "vi" ? "Giám sát AI & Eval" : "AI Observability" },
      ],
    },
    {
      label: tr(lang, "wsGroupPersonal"),
      items: [
        { route: "/workspace/watchlists", icon: Star, label: tr(lang, "wsWatchlists") },
        { route: "/workspace/library", icon: Bookmark, label: tr(lang, "wsLibrary") },
        { route: "/workspace/alerts", icon: Bell, label: tr(lang, "wsAlerts") },
      ],
    },
    {
      label: tr(lang, "wsGroupSupport"),
      items: [
        { route: "/workspace/guides", icon: BookOpen, label: tr(lang, "wsGuides") },
        { route: "/workspace/settings", icon: Settings, label: tr(lang, "wsSettings") },
      ],
    },
  ];

  const renderWorkspaceScreen = () => {
    switch (route) {
      case "/workspace/overview":
        return (
          <OverviewScreen
            lang={lang}
            workspace={workspace}
            vnSources={vnSources}
            vnTop50={vnTop50}
            history={history}
            researchState={research}
            onChangeResearch={editResearch}
            onSubmitResearch={() => void submitResearch()}
            onStopResearch={stopResearch}
            onReopenHistory={reopenHistory}
            onOpenTemplates={() => setTemplatesOpen(true)}
            onOpenTutorial={() => setTutorialOpen(true)}
            onUploadedPdf={(id) => {
              editResearch({ sourceMode: "vn_filings", selectedVnSourceId: id });
              void refreshInventory();
            }}
            onNavigate={navigate}
            onToast={showToast}
          />
        );
      case "/workspace/companies":
        return (
          <CompaniesScreen
            lang={lang}
            workspace={workspace}
            vnSources={vnSources}
            vnTop50={vnTop50}
            watchlist={watchlist}
            onAddWatchlist={(e) => setWatchlist((w) => (w.some((x) => x.ticker === e.ticker) ? w : [e, ...w]))}
            onAskCompany={(q, mode, id) => launchQuestionInWorkspace(q, mode, id)}
            onToast={showToast}
          />
        );
      case "/workspace/documents":
        return (
          <DocumentsScreen
            lang={lang}
            workspace={workspace}
            vnSources={vnSources}
            vnTop50={vnTop50}
            onOpenSources={(sources, idx) => openSources(sources, idx)}
            onAskDoc={(q, mode, id) => {
              if (mode === "archive" && id) {
                editResearch({ ...clearScope, question: "", sourceMode: mode, knowledgeAsOf: "", selectedVnSourceId: id });
                navigate("/workspace/research");
                return;
              }
              launchQuestionInWorkspace(q, mode, id);
            }}
            onUploaded={(id) => {
              editResearch({ sourceMode: "vn_filings", selectedVnSourceId: id });
              void refreshInventory();
            }}
            onRefreshInventory={() => void refreshInventory()}
            onToast={showToast}
          />
        );
      case "/workspace/reports":
        return (
          <ResearchReportsScreen
            lang={lang}
            workspace={workspace}
            vnSources={vnSources}
            cutoff={research.knowledgeAsOf}
            onOpenSources={(sources, idx, claim) => openSources(sources, idx, claim)}
            onRecordRun={(run) => setTelemetryRuns((prev) => [run, ...prev].slice(0, 60))}
            onToast={showToast}
          />
        );
      case "/workspace/observability":
        return (
          <ObservabilityScreen
            lang={lang}
            dark={isDark}
            runs={telemetryRuns}
            workspace={workspace}
            cutoff={research.knowledgeAsOf}
            onRecordRun={(run) => setTelemetryRuns((prev) => [run, ...prev].slice(0, 60))}
            onToast={showToast}
          />
        );
      case "/workspace/compare":
        return (
          <CompareScreen
            lang={lang}
            dark={isDark}
            workspace={workspace}
            cutoff={research.knowledgeAsOf}
            vnTop50={vnTop50}
            onRecord={recordResearch}
            onOpenSources={openSources}
            onToast={showToast}
          />
        );
      case "/workspace/analysis":
        return <AnalysisStudioScreen lang={lang} workspace={workspace} onToast={showToast} />;
      case "/workspace/watchlists":
        return (
          <WatchlistsScreen
            workspace={workspace}
            vnTop50={vnTop50}
            lang={lang}
            watchlist={watchlist}
            onAdd={(e) => setWatchlist((w) => [e, ...w])}
            onRemove={(idx) => setWatchlist((w) => w.filter((_, i) => i !== idx))}
            onAsk={(q, mode) => launchQuestionInWorkspace(q, mode)}
          />
        );
      case "/workspace/library":
        return (
          <LibraryScreen
            lang={lang}
            history={history}
            liveSec={Boolean(workspace?.live_sec_enabled)}
            onReopen={reopenHistory}
            onRerun={(entry) => {
              navigate("/workspace/research");
              const mode = entry.sourceMode === "frozen" && workspace?.live_sec_enabled ? "live_sec" : entry.sourceMode;
              void submitResearch(entry.question, "auto", mode, mode === "archive" ? entry.selectedVnSourceId : "",
                mode === "archive" ? "" : entry.knowledgeAsOf || "");
            }}
            onTogglePin={(id) => setHistory((h) => h.map((x) => (x.id === id ? { ...x, pinned: !x.pinned } : x)))}
            onDelete={(id) => setHistory((h) => h.filter((x) => x.id !== id))}
            onToast={showToast}
          />
        );
      case "/workspace/alerts":
        return <AlertsScreen lang={lang} workspace={workspace} onToast={showToast} />;
      case "/workspace/guides":
        return (
          <GuidesScreen
            lang={lang}
            onOpenTutorial={() => setTutorialOpen(true)}
            onOpenOnboarding={() => setOnboardingOpen(true)}
            onNavigate={navigate}
            onTryExample={(q) => launchQuestionInWorkspace(q)}
          />
        );
      case "/workspace/settings":
        return (
          <SettingsScreen
            lang={lang}
            theme={theme}
            workspace={workspace}
            vnSourcesCount={vnSources.length}
            onSetLang={setLang}
            onSetTheme={setTheme}
          />
        );
      default:
        return (
          <WorkspaceResearchView
            state={research}
            lang={lang}
            dark={isDark}
            devMode={devMode}
            workspace={workspace}
            vnSources={vnSources}
            vnTop50={vnTop50}
            onChange={editResearch}
            onSubmit={(q, m, s) => void submitResearch(q, m, s)}
            onStop={stopResearch}
            onOpenCitation={openCitation}
            onOpenSources={openSources}
            onSaveToLibrary={() => {
              if (!research.result) return;
              const entry: HistoryEntry = {
                id: `saved-${Date.now()}`,
                question: research.submittedQuestion || research.question,
                title: research.submittedQuestion || research.question,
                selectedVnSourceId: research.selectedVnSourceId,
                status: research.result.status,
                company: research.result.meta.company,
                period: research.result.meta.period,
                sourceMode: research.sourceMode,
                knowledgeAsOf: research.knowledgeAsOf,
                answer: research.result.answer,
                pinned: true,
                savedAt: new Date().toISOString(),
                result: research.result,
              };
              setHistory((h) => [entry, ...h.filter((x) => x.question !== entry.question)]);
              showToast(tr(lang, "savedToast"));
            }}
            onOpenTemplates={() => setTemplatesOpen(true)}
            onOpenFeedback={() => setFeedbackOpen(true)}
            onUploadedPdf={(id) => {
              editResearch({ sourceMode: "vn_filings", selectedVnSourceId: id });
              void refreshInventory();
            }}
            onNavigate={navigate}
            onToast={showToast}
          />
        );
    }
  };

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--ink-primary)]">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:px-3 focus:py-2 focus:rounded bg-[var(--brand-primary)] text-white text-xs font-semibold"
      >
        Skip to content
      </a>

      {!isWorkspaceRoute ? (
        <>
          <PublicHeader
            route={route}
            lang={lang}
            dark={isDark}
            copilotOpen={copilotOpen}
            onToggleCopilot={() => setCopilotOpen((o) => !o)}
            onNavigate={navigate}
            onToggleLang={() => setLang((l) => (l === "en" ? "vi" : "en"))}
            onToggleTheme={() => setTheme(isDark ? "light" : "dark")}
          />
          <main id="main-content">
            <AnimatedSwap swapKey={route} direction="y">
              {renderPublicPage()}
            </AnimatedSwap>
          </main>
          <PublicFooter lang={lang} onNavigate={navigate} />
        </>
      ) : (
        <div className="flex flex-col h-screen overflow-hidden">
          {/* Desktop Workspace Top Bar */}
          <header className="no-print h-14 border-b border-[var(--border-default)] bg-[var(--bg-surface)] px-4 flex items-center justify-between gap-4 shrink-0">
            <div className="flex items-center gap-3">
              <Button
                variant="ghost"
                size="icon"
                aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
                onClick={() => {
                  autoCollapsedForEvidenceRef.current = false;
                  setSidebarCollapsed((c) => !c);
                }}
              >
                {sidebarCollapsed ? <PanelLeftOpen className="w-4 h-4" /> : <PanelLeftClose className="w-4 h-4" />}
              </Button>
              <a
                href="#/"
                onClick={(e) => { e.preventDefault(); navigate("/"); }}
                className="flex items-center gap-2 text-[var(--ink-primary)] no-underline"
              >
                <BrandMark size={22} />
                <span className="font-bold text-[15px] tracking-tight">FiSco</span>
              </a>
            </div>

            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="flex items-center justify-between gap-3 w-[440px] max-w-[40vw] h-9 px-3 rounded-[8px] border border-[var(--border-default)] bg-[var(--bg-subtle)] hover:border-[var(--border-strong)] text-xs text-[var(--ink-muted)] cursor-pointer"
            >
              <span className="inline-flex items-center gap-2 truncate">
                <Search className="w-3.5 h-3.5 shrink-0" />
                <span className="truncate">{tr(lang, "searchPlaceholder")}</span>
              </span>
              <kbd className="px-1.5 py-0.5 font-mono-code text-[10.5px] rounded border border-[var(--border-strong)] bg-[var(--bg-surface)] shrink-0">Ctrl+K</kbd>
            </button>

            <div className="flex items-center gap-1.5 shrink-0">
              <Button
                variant={copilotOpen ? "primary" : "secondary"}
                size="sm"
                aria-expanded={copilotOpen}
                aria-label={lang === "vi" ? "Mở Trợ lý FiSco" : "Open FiSco Assistant"}
                onClick={() => setCopilotOpen((o) => !o)}
              >
                <span className="w-1.5 h-1.5 rounded-full bg-[var(--positive)]" aria-hidden="true" />
                <MessageSquareText className="w-3.5 h-3.5" />
                <span>Copilot</span>
              </Button>
              <Button
                variant={devMode ? "accent" : "ghost"}
                size="sm"
                title={tr(lang, "devModeTip")}
                aria-pressed={devMode}
                onClick={() => {
                  setDevMode((d) => {
                    const next = !d;
                    showToast(
                      next
                        ? (lang === "vi" ? "Đã bật Chế độ Dev — hiển thị telemetry & tuyến xử lý" : "Developer mode active — showing routing & diagnostics telemetry")
                        : (lang === "vi" ? "Đã chuyển về Chế độ Phân tích chuẩn" : "Switched to standard Analyst mode"),
                    );
                    return next;
                  });
                }}
              >
                {devMode ? <Terminal className="w-3.5 h-3.5" /> : <SlidersHorizontal className="w-3.5 h-3.5" />}
                {devMode ? tr(lang, "devMode") : tr(lang, "analystMode")}
              </Button>
              <Button variant="ghost" size="sm" onClick={() => setLang((l) => (l === "en" ? "vi" : "en"))}>
                <Globe className="w-3.5 h-3.5" /> {lang.toUpperCase()}
              </Button>
              <Button variant="ghost" size="icon" aria-label="Toggle theme" onClick={() => setTheme(isDark ? "light" : "dark")}>
                {isDark ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
              </Button>
            </div>
          </header>

          {/* Desktop 3-Pane Workspace Shell */}
          <div className="flex flex-1 min-h-0 overflow-hidden">
            {/* Collapsible & Drag-Resizable Left Navigation Sidebar */}
            <aside
              style={{ width: sidebarCollapsed ? "64px" : `${sidebarWidth}px` }}
              className={`relative no-print border-r border-[var(--border-default)] bg-[var(--bg-surface)] flex flex-col shrink-0 overflow-y-auto overflow-x-hidden ${
                sidebarResizing ? "" : "transition-[width] duration-200"
              }`}
              aria-label="Workspace navigation"
            >
              {!sidebarCollapsed && (
                <div
                  role="separator"
                  aria-orientation="vertical"
                  aria-label={lang === "vi" ? "Kéo để chỉnh chiều rộng thanh điều hướng" : "Resize navigation sidebar"}
                  title={lang === "vi" ? "Kéo để chỉnh độ rộng · nhấp đúp đặt lại 244px" : "Drag to resize · double-click resets to 244px"}
                  onMouseDown={startSidebarResize}
                  onDoubleClick={() => setSidebarWidth(244)}
                  className={`group absolute right-0 top-0 bottom-0 w-2 cursor-col-resize z-30 flex items-center justify-center transition-colors ${
                    sidebarResizing ? "bg-[var(--brand-accent)]/35" : "hover:bg-[var(--brand-accent)]/20"
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className={`w-[2px] h-10 rounded-full transition-colors ${
                      sidebarResizing ? "bg-[var(--brand-accent)]" : "bg-transparent group-hover:bg-[var(--brand-accent)]"
                    }`}
                  />
                </div>
              )}
              <div className="p-3">
                <Button
                  variant="primary"
                  size={sidebarCollapsed ? "icon" : "md"}
                  className={sidebarCollapsed ? "w-10 mx-auto" : "w-full justify-start"}
                  title={tr(lang, "wsNewResearch")}
                  onClick={() => {
                    clearRequest();
                    setEvidence({ open: false, sources: [], activeIndex: 0 });
                    setResearch((p) => ({
                      ...p,
                      lifecycle: "IDLE",
                      question: "",
                      ...clearScope,
                      submittedQuestion: "",
                      knowledgeAsOf: "",
                      result: null,
                      error: null,
                      stages: [],
                    }));
                    navigate("/workspace/research");
                  }}
                >
                  <Plus className="w-4 h-4 shrink-0" />
                  {!sidebarCollapsed && <span>{tr(lang, "wsNewResearch")}</span>}
                </Button>
              </div>

              <nav className="flex-1 px-2.5 pb-4 space-y-4">
                {navGroups.map((grp) => (
                  <div key={grp.label} className="space-y-0.5">
                    {!sidebarCollapsed && (
                      <div className="px-2.5 pb-1 text-[11px] font-bold uppercase tracking-wider text-[var(--ink-muted)]">
                        {grp.label}
                      </div>
                    )}
                    {grp.items.map((item) => {
                      const Icon = item.icon;
                      const active = route === item.route;
                      return (
                        <button
                          key={item.route}
                          type="button"
                          title={sidebarCollapsed ? item.label : undefined}
                          onClick={() => navigate(item.route)}
                          className={`relative w-full flex items-center ${sidebarCollapsed ? "justify-center" : "gap-2.5"} px-2.5 h-9 rounded-[7px] border-0 text-[13.5px] font-medium cursor-pointer transition-colors ${
                            active
                              ? "text-[var(--brand-subtle-ink)] font-semibold"
                              : "bg-transparent text-[var(--ink-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--ink-primary)]"
                          }`}
                        >
                          {active && (
                            <motion.span
                              layoutId="ws-sidebar-active"
                              transition={ARC_MOTION.spring.morph}
                              aria-hidden="true"
                              className="absolute inset-0 rounded-[7px] bg-[var(--brand-subtle)] border border-[var(--brand-subtle-border)]/70"
                            />
                          )}
                          <Icon className="relative z-10 w-4 h-4 shrink-0" strokeWidth={1.65} />
                          {!sidebarCollapsed && <span className="relative z-10 truncate">{item.label}</span>}
                        </button>
                      );
                    })}
                  </div>
                ))}
              </nav>

              <div className="p-2.5 border-t border-[var(--border-default)]">
                <button
                  type="button"
                  title={sidebarCollapsed ? tr(lang, "wsPublicSite") : undefined}
                  onClick={() => navigate("/")}
                  className={`w-full flex items-center ${sidebarCollapsed ? "justify-center" : "justify-between"} px-2.5 h-9 rounded-[7px] border-0 bg-transparent text-xs font-medium text-[var(--ink-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--ink-primary)] cursor-pointer`}
                >
                  {!sidebarCollapsed && <span>{tr(lang, "wsPublicSite")}</span>}
                  <ArrowUpRight className="w-3.5 h-3.5 shrink-0" />
                </button>
              </div>
            </aside>

            {/* Main Working Canvas with generous bottom clearance so Copilot pill never overlaps content */}
            <main
              id="main-content"
              className={`flex-1 min-w-0 overflow-y-auto overflow-x-hidden pb-24 ${
                evidence.open && evidence.sources.length > 0 ? "px-5 py-5" : "px-8 py-6"
              }`}
            >
              <motion.div
                key={route}
                initial={{ opacity: 0, y: 5 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
              >
                {renderWorkspaceScreen()}
              </motion.div>
            </main>

            {/* Contextual Resizable PDF.js Evidence Panel */}
            <AnimatePresence>
              {evidence.open && evidence.sources.length > 0 && (
                <PdfEvidenceViewer
                  key="pdf-evidence-viewer"
                  sources={evidence.sources}
                  activeIndex={evidence.activeIndex}
                  claimText={evidence.claimText}
                  lang={lang}
                  liveSecEnabled={Boolean(workspace?.live_sec_enabled)}
                  cutoff={research.knowledgeAsOf}
                  onChangeIndex={(idx) => setEvidence((ev) => ({ ...ev, activeIndex: idx }))}
                  onClose={closeEvidence}
                  onToast={showToast}
                />
              )}
            </AnimatePresence>
          </div>
        </div>
      )}

      {/* Modals & Overlays */}
      <CommandPaletteModal
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        lang={lang}
        dark={isDark}
        workspace={workspace}
        vnTop50={vnTop50}
        history={history}
        onNavigate={navigate}
        onToggleLang={() => setLang((l) => (l === "en" ? "vi" : "en"))}
        onToggleTheme={() => setTheme(isDark ? "light" : "dark")}
        onPickCompany={(q, mode) => launchQuestionInWorkspace(q, mode)}
        onReopenHistory={reopenHistory}
        onOpenShortcuts={() => setShortcutsOpen(true)}
        onOpenTutorial={() => setTutorialOpen(true)}
      />
      <TemplatesModal
        open={templatesOpen}
        onClose={() => setTemplatesOpen(false)}
        lang={lang}
        liveSecEnabled={Boolean(workspace?.live_sec_enabled)}
        onPick={(q, mode) => editResearch({ ...clearScope, question: q, sourceMode: mode })}
      />
      <KeyboardShortcutsModal open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} lang={lang} />
      <InteractiveTutorialModal open={tutorialOpen} onClose={() => setTutorialOpen(false)} lang={lang} onFinish={() => navigate("/workspace/research")} />
      <OnboardingModal
        open={onboardingOpen}
        lang={lang}
        preferredMarket={preferredMarket}
        onSetLang={setLang}
        onSetMarket={setPreferredMarket}
        onSkip={() => { setOnboardingDone(true); setOnboardingOpen(false); }}
        onComplete={(taskRoute, sourceMode) => {
          setOnboardingDone(true);
          setOnboardingOpen(false);
          if (sourceMode) editResearch({ sourceMode });
          navigate(taskRoute);
        }}
      />
      <FeedbackModal open={feedbackOpen} onClose={() => setFeedbackOpen(false)} lang={lang} question={research.submittedQuestion || research.question} onToast={showToast} />

      {/* FiSco Copilot (Header-docked across both Public & Workspace for ZERO floating content overlap) */}
      <MiniAssistant
        lang={lang}
        route={route}
        workspace={workspace}
        evidenceOpen={isWorkspaceRoute && evidence.open && evidence.sources.length > 0}
        sidebarOffsetPx={isWorkspaceRoute ? (sidebarCollapsed ? 64 : sidebarWidth) : 0}
        controlledOpen={copilotOpen}
        onControlledOpenChange={setCopilotOpen}
        hideFloatingTrigger={true}
        onNavigate={navigate}
        onOpenResult={(q, sourceMode, result) => reopenHistory({
          id: "assistant-" + Date.now(), question: q, title: q, sourceMode, result,
          status: result.status, company: result.meta.company, period: result.meta.period,
          knowledgeAsOf: result.knowledge_as_of || "", answer: result.answer,
          pinned: false, savedAt: new Date().toISOString(),
        })}
        onOpenSources={(sources, idx, claim) => {
          if (!isWorkspaceRoute) navigate("/workspace/research");
          openSources(sources, idx, claim);
        }}
        onOpenTutorial={() => setTutorialOpen(true)}
      />

      {/* Live Toast (Bottom-Center pointer-events-none so it NEVER covers top-right CTAs or buttons) */}
      <AnimatePresence>
        {toast && (
          <motion.div
            key={toast}
            role="status"
            aria-live="polite"
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: 10, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={reduce ? { opacity: 0 } : { opacity: 0, y: 6, scale: 0.97, transition: { duration: 0.14 } }}
            transition={reduce ? { duration: 0.08 } : ARC_MOTION.spring.smooth}
            className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 pointer-events-none max-w-[460px] px-4 py-2 rounded-full bg-[#0b161a] text-white text-xs font-medium shadow-xl border border-[#91d7be]/30"
          >
            {toast}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
