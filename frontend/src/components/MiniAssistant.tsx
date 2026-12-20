import React, { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import {
  ArrowRight,
  CheckCircle2,
  Compass,
  Eye,
  Maximize2,
  MessageSquareText,
  Minimize2,
  RotateCcw,
  Send,
  ShieldCheck,
  X,
} from "lucide-react";
import { STAGE_LABELS, type Lang } from "@/lib/i18n";
import { Api, type SourceRecord, type AssistantContext, type NormalizedResearchResult, type WorkspaceInfo } from "@/lib/api";
import { ARC_MOTION, TextShimmer } from "@/components/ArcMotion";

export interface AssistantAction {
  label: string;
  icon?: "pdf" | "arrow";
  onClick: () => void;
}

interface ChatMessage {
  id: string;
  role: "assistant" | "user";
  text: string;
  badge?: string;
  bullets?: string[];
  actions?: AssistantAction[];
  followUps?: string[];
}

function detectVietnameseInput(text: string, fallbackVi: boolean): boolean {
  if (/[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i.test(text)) {
    return true;
  }
  if (/\b(la gi|tu dau|o day|cach dung|huong dan|bao cao|du lieu|tai ve|so sanh|tai sao|khong co|kiem chung|trang nay|chi so|doanh thu|loi nhuan|tai san|chao|cam on|co nhung|cong ty nao|bao mat)\b/i.test(text)) {
    return true;
  }
  if (/\b(what|how|where|why|explain|upload|compare|data|source|report|benchmark|help|hello|hi|thanks|revenue|assets|margin|security|quota)\b/i.test(text)) {
    return false;
  }
  return fallbackVi;
}

function renderInlineBold(text: string): React.ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((p, i) => {
    const m = /^\*\*([^*]+)\*\*$/.exec(p);
    return m ? <strong key={i} className="font-semibold text-[var(--ink-primary)]">{m[1]}</strong> : <React.Fragment key={i}>{p}</React.Fragment>;
  });
}

export function MiniAssistant({
  lang,
  route,
  workspace,
  evidenceOpen,
  sidebarOffsetPx = 0,
  controlledOpen,
  onControlledOpenChange,
  hideFloatingTrigger = false,
  onNavigate,
  onOpenResult,
  onOpenSources,
  onOpenTutorial,
}: {
  lang: Lang;
  route: string;
  workspace: WorkspaceInfo | null;
  evidenceOpen: boolean;
  sidebarOffsetPx?: number;
  controlledOpen?: boolean;
  onControlledOpenChange?: (next: boolean) => void;
  hideFloatingTrigger?: boolean;
  onNavigate: (r: string) => void;
  onOpenResult: (question: string, mode: string, result: NormalizedResearchResult) => void;
  onOpenSources?: (sources: SourceRecord[], idx: number, claimText?: string) => void;
  onOpenTutorial: () => void;
}) {
  const isVi = lang === "vi";
  const reduce = useReducedMotion();
  const [internalOpen, setInternalOpen] = useState(false);
  const open = controlledOpen !== undefined ? controlledOpen : internalOpen;
  const setOpen = (next: boolean | ((prev: boolean) => boolean)) => {
    const resolved = typeof next === "function" ? next(open) : next;
    if (onControlledOpenChange) onControlledOpenChange(resolved);
    else setInternalOpen(resolved);
  };
  const [expanded, setExpanded] = useState(false);
  const [input, setInput] = useState("");
  const [thinking, setThinking] = useState(false);
  const [thinkingStage, setThinkingStage] = useState("");
  const [context, setContext] = useState<AssistantContext | null>(null);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const example = workspace?.examples?.[0]?.question;
  const makeWelcome = (): ChatMessage => ({
    id: "welcome", role: "assistant",
    text: isVi
      ? "Bạn đang tìm báo cáo, muốn hiểu một chỉ số hay cần kiểm tra số liệu? Hãy cho mình biết tên công ty và kỳ báo cáo."
      : "I can find a filing, explain a metric or check a figure. Which company and reporting period are you looking at?",
    followUps: [
      ...(isVi ? ["Cách tải báo cáo PDF", "Biên lợi nhuận gộp là gì?", "Tìm báo cáo đã có"] :
        ["How do I upload a PDF?", "Explain gross margin", "List available filings"]),
      ...(example ? [example] : []),
    ],
  });

  const [messages, setMessages] = useState<ChatMessage[]>(() => [makeWelcome()]);

  useEffect(() => {
    setMessages((prev) => (prev.length <= 1 ? [makeWelcome()] : prev));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang, example]);

  useEffect(() => {
    if (open) {
      window.setTimeout(() => inputRef.current?.focus(), 80);
    }
  }, [open]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (messages.length <= 1 && !thinking) {
      el.scrollTop = 0;
    } else {
      el.scrollTop = el.scrollHeight;
    }
  }, [messages, thinking, thinkingStage, open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const sendMessage = async (text: string) => {
    const clean = text.trim();
    if (!clean || pending.current) return;
    const vi = detectVietnameseInput(clean, isVi);
    const controller = new AbortController();
    pending.current = controller;
    const { signal } = controller;
    const now = Date.now();
    const append = (reply: Omit<ChatMessage, "id" | "role">) => {
      if (!signal.aborted) setMessages(prev => [...prev, { id: "a-" + now, role: "assistant", ...reply }]);
    };
    setMessages(prev => [...prev, { id: "u-" + now, role: "user", text: clean }]);
    setInput("");
    setThinking(true);
    setThinkingStage(vi ? "Đang tìm thông tin…" : "Looking up relevant information…");
    try {
      // Keep the current message separate. Bound the encoded body even for multi-byte chat.
      const body = {
        message: clean, route: route.slice(0, 120), language: vi ? "vi" : "en", context,
        history: messages.filter(m => m.id !== "welcome").slice(-6)
          .map(m => ({role: m.role, text: m.text.slice(0, 500)})),
      };
      while (body.history.length && new TextEncoder().encode(JSON.stringify(body)).length > 8192) {
        body.history.shift();
      }
      const plan = await Api.askAssistant(body, signal);
      if (signal.aborted) return;
      const actions: AssistantAction[] = [];
      const addSources = (sources: SourceRecord[], answer: string, list = false) => {
        if (!onOpenSources || !sources.length) return;
        sources.slice(0, list ? 8 : 1).forEach((s, idx) => {
          actions.push({
            label: list ? (s.document || s.id) : (vi ? "Xem nguồn" : "Inspect evidence") + " (" + sources.length + ")",
            icon: "pdf",
            onClick: () => { setOpen(false); onOpenSources(sources, idx, answer); },
          });
        });
      };
      if (plan.research && plan.context) {
        const { question, source_mode } = plan.research;
        const res = await Api.streamResearch(
          { question, source_mode, mode: "auto", language: vi ? "vi" : "en" },
          { signal, onProgress: stage => {
            const label = STAGE_LABELS[stage]?.[vi ? "vi" : "en"];
            if (label && !signal.aborted) setThinkingStage(label + "…");
          }},
        );
        if (signal.aborted) return;
        setContext(plan.context);
        addSources(res.sources, res.answer);
        actions.push({
          label: vi ? "Xem kết quả đầy đủ" : "Open full result",
          onClick: () => { setOpen(false); onOpenResult(question, source_mode, res); },
        });
        append({
          text: res.answer || res.verification.reason_codes.join(", ") || res.status,
          badge: res.status + " · " + source_mode,
          actions,
          followUps: vi ? ["Còn tổng tài sản thì sao?", "Giải thích kết quả vừa rồi"] :
            ["What about total assets?", "Explain the previous result"],
        });
        return;
      }
      if (plan.mode === "filings") setContext(plan.context ?? null);
      addSources(plan.sources || [], plan.reply || "", true);
      if (plan.route) {
        const links = {
          documents: vi ? "Mở tài liệu" : "Open documents",
          guides: vi ? "Hướng dẫn" : "Guides",
          compare: vi ? "So sánh" : "Compare",
          companies: vi ? "Doanh nghiệp" : "Companies",
          settings: vi ? "Cài đặt" : "Settings",
          research: vi ? "Tra cứu" : "Research",
        };
        const target = plan.route;
        if (Object.hasOwn(links, target)) actions.push({
          label: links[target], onClick: () => { setOpen(false); onNavigate("/workspace/" + target); },
        });
        if (target === "guides" || target === "research") actions.push({
          label: vi ? "Xem hướng dẫn tương tác" : "Start walkthrough",
          onClick: () => { setOpen(false); onOpenTutorial(); },
        });
      }
      append({
        text: plan.reply || (vi ? "Bạn muốn tra cứu gì?" : "What would you like to look up?"),
        badge: plan.mode === "groq_copilot" ? "Groq · " + plan.model :
          plan.mode === "filings" ? (vi ? "Danh mục hồ sơ" : "Filing catalog") : (vi ? "Tra cứu nội bộ" : "Workspace help"),
        actions,
        bullets: plan.references?.length ? [(vi ? "Tham khảo " : "Related guides · ") + plan.references.join(" · ")] : [],
      });
    } catch (err) {
      append({ badge: vi ? "Chưa hoàn tất" : "Request incomplete",
        text: err instanceof Error ? err.message : String(err) });
    } finally {
      if (pending.current === controller) {
        pending.current = null;
        setThinking(false);
        setThinkingStage("");
      }
    }
  };

  const positionClass = hideFloatingTrigger
    ? "top-[68px] right-4"
    : evidenceOpen
      ? "bottom-4"
      : "bottom-5 right-5";
  const positionStyle: React.CSSProperties | undefined =
    !hideFloatingTrigger && evidenceOpen
      ? { left: `${Math.max(16, sidebarOffsetPx + 14)}px` }
      : undefined;
  const drawerWidth = expanded ? "w-[540px]" : "w-[416px]";

  if (hideFloatingTrigger && !open) return null;

  return (
    <div style={positionStyle} className={`fixed ${positionClass} z-40 no-print`}>
      <AnimatePresence>
        {open && (
          <motion.section
            role="dialog"
            aria-label={isVi ? "Trợ lý hỗ trợ nhanh FiSco" : "FiSco quick assistant"}
            initial={reduce ? { opacity: 0 } : { opacity: 0, y: hideFloatingTrigger ? -10 : 12, scale: 0.97 }}
            animate={reduce ? { opacity: 1 } : { opacity: 1, y: 0, scale: 1 }}
            exit={reduce ? { opacity: 0 } : { opacity: 0, y: hideFloatingTrigger ? -6 : 6, scale: 0.98, transition: { duration: 0.14 } }}
            transition={reduce ? { duration: 0.08 } : ARC_MOTION.spring.smooth}
            className={`${hideFloatingTrigger ? "" : "mb-3"} ${drawerWidth} max-w-[calc(100vw-2.5rem)] h-[568px] max-h-[calc(100vh-5.5rem)] rounded-[14px] border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-2xl flex flex-col overflow-hidden transition-[width] duration-200`}
          >
            {/* Header */}
            <div className="px-4 py-3 bg-[#0d181b] text-white border-b border-white/10 flex items-center justify-between gap-2 shrink-0">
              <div className="flex items-center gap-2.5 min-w-0">
                <span className="w-7 h-7 rounded-[7px] bg-[#176b5b] border border-[#91d7be]/30 inline-flex items-center justify-center shrink-0">
                  <Compass className="w-4 h-4 text-[#b5e8d1]" strokeWidth={1.7} />
                </span>
                <div className="min-w-0">
                  <div className="text-sm font-semibold leading-tight flex items-center gap-1.5">
                    <span>{isVi ? "FiSco Copilot" : "FiSco Copilot"}</span>
                    <span className="w-1.5 h-1.5 rounded-full bg-[#68d3b4]" aria-hidden="true" />
                  </div>
                  <div className="text-[11px] text-[#94a3b8] truncate">
                    {isVi ? "Hỏi số liệu trực tiếp · Tự hiểu VI/EN · Chống spam" : "Live filing Q&A · Auto VI/EN · Rate-limited"}
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  title={expanded ? (isVi ? "Thu gọn" : "Compact width") : (isVi ? "Mở rộng" : "Expand width")}
                  aria-label={expanded ? "Compact assistant" : "Expand assistant"}
                  onClick={() => setExpanded((v) => !v)}
                  className="h-7 w-7 rounded-[6px] bg-transparent hover:bg-white/10 text-[#cbd5e1] border-0 inline-flex items-center justify-center cursor-pointer transition-colors"
                >
                  {expanded ? <Minimize2 className="w-3.5 h-3.5" strokeWidth={1.7} /> : <Maximize2 className="w-3.5 h-3.5" strokeWidth={1.7} />}
                </button>
                <button
                  type="button"
                  title={isVi ? "Làm mới cuộc trò chuyện" : "Reset chat"}
                  aria-label={isVi ? "Làm mới cuộc trò chuyện" : "Reset chat"}
                  onClick={() => {
                    pending.current?.abort();
                    pending.current = null;
                    setThinking(false);
                    setThinkingStage("");
                    setContext(null);
                    setMessages([makeWelcome()]);
                  }}
                  className="h-7 w-7 rounded-[6px] bg-transparent hover:bg-white/10 text-[#cbd5e1] border-0 inline-flex items-center justify-center cursor-pointer transition-colors"
                >
                  <RotateCcw className="w-3.5 h-3.5" strokeWidth={1.7} />
                </button>
                <button
                  type="button"
                  aria-label={isVi ? "Đóng trợ lý" : "Close assistant"}
                  onClick={() => setOpen(false)}
                  className="h-7 w-7 rounded-[6px] bg-transparent hover:bg-white/10 text-[#cbd5e1] border-0 inline-flex items-center justify-center cursor-pointer transition-colors"
                >
                  <X className="w-4 h-4" strokeWidth={1.7} />
                </button>
              </div>
            </div>

            {context && (
              <div className="px-4 py-1.5 bg-[var(--bg-subtle)] border-b border-[var(--border-default)] flex items-center justify-between text-[11px] text-[var(--ink-secondary)]">
                <span className="inline-flex items-center gap-1.5">
                  <ShieldCheck className="w-3.5 h-3.5 text-[var(--positive)]" />
                  {[context.issuer, context.period, context.scope].filter(Boolean).join(" · ")}
                </span>
                <button
                  type="button"
                  onClick={() => setContext(null)}
                  className="text-[11px] text-[var(--ink-muted)] hover:text-[var(--ink-primary)] bg-transparent border-0 cursor-pointer"
                >
                  {isVi ? "Xóa" : "Clear"}
                </button>
              </div>
            )}

            {/* Conversation thread */}
            <div role="log" aria-live="polite" ref={scrollRef} className="flex-1 overflow-y-auto px-4 pt-4 pb-3 space-y-3.5 bg-[var(--bg-canvas)] fisco-thin-scroll">
              {messages.map((m) => (
                <div key={m.id} className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"} gap-1.5`}>
                  <div
                    className={`max-w-[92%] rounded-[10px] px-3.5 py-2.5 text-[13px] leading-relaxed ${
                      m.role === "user"
                        ? "bg-[var(--brand-primary)] text-white"
                        : "bg-[var(--bg-surface)] text-[var(--ink-primary)] border border-[var(--border-default)]"
                    }`}
                  >
                    {m.badge && m.role === "assistant" && (
                      <div className="mb-1.5 inline-flex items-center gap-1 px-2 py-0.5 rounded-[5px] bg-[var(--bg-subtle)] border border-[var(--border-default)] text-[10.5px] font-mono-code font-semibold text-[var(--brand-accent)]">
                        {m.badge.startsWith("VERIFIED ·") && <CheckCircle2 className="w-3 h-3 text-[var(--positive)]" />}
                        {m.badge}
                      </div>
                    )}
                    <p className="m-0 whitespace-pre-line">{renderInlineBold(m.text)}</p>
                    {m.bullets && m.bullets.length > 0 && (
                      <ul className="mt-2 mb-0 pl-4 space-y-1.5 text-[12px] text-[var(--ink-secondary)] list-disc">
                        {m.bullets.map((b, bi) => (
                          <li key={bi}>{renderInlineBold(b)}</li>
                        ))}
                      </ul>
                    )}
                    {m.actions && m.actions.length > 0 && (
                      <div className="mt-2.5 pt-2 border-t border-[var(--border-default)] flex flex-wrap gap-1.5">
                        {m.actions.map((act) => (
                          <button
                            key={act.label}
                            type="button"
                            onClick={act.onClick}
                            className="px-2.5 py-1 rounded-[6px] bg-[var(--brand-subtle)] hover:bg-[var(--brand-accent)] text-[var(--brand-subtle-ink)] hover:text-white border border-[var(--brand-subtle-border)] text-[11.5px] font-medium inline-flex items-center gap-1 cursor-pointer transition-colors"
                          >
                            {act.icon === "pdf" ? <Eye className="w-3 h-3" /> : null}
                            {act.label}
                            {act.icon !== "pdf" ? <ArrowRight className="w-3 h-3" strokeWidth={1.7} /> : null}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Per-reply smart contextual follow-ups */}
                  {m.role === "assistant" && m.followUps && m.followUps.length > 0 && m.id === messages[messages.length - 1]?.id && !thinking && (
                    <div className="flex flex-wrap gap-1.5 pt-0.5 max-w-[94%]">
                      {m.followUps.map((chip) => (
                        <button
                          key={chip}
                          type="button"
                          onClick={() => void sendMessage(chip)}
                          className="px-2.5 py-1 rounded-[7px] bg-[var(--bg-surface)] hover:bg-[var(--brand-subtle)] border border-[var(--border-default)] hover:border-[var(--brand-accent)] text-[11.5px] font-medium text-[var(--ink-secondary)] hover:text-[var(--brand-subtle-ink)] cursor-pointer transition-colors text-left"
                        >
                          {chip}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ))}

              {/* Animated live thinking / querying indicator */}
              {thinking && (
                <div className="flex items-start">
                  <div className="rounded-[10px] px-3.5 py-2.5 bg-[var(--bg-surface)] border border-[var(--brand-subtle-border)] flex items-center gap-2.5 text-xs">
                    <span className="fisco-typing-dots inline-flex items-center gap-1" aria-hidden="true">
                      <span />
                      <span />
                      <span />
                    </span>
                    <TextShimmer active={true} className="font-medium">
                      {thinkingStage || (isVi ? "Đang xử lý…" : "Thinking…")}
                    </TextShimmer>
                  </div>
                </div>
              )}
            </div>

            {/* Composer */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void sendMessage(input);
              }}
              className="p-2.5 border-t border-[var(--border-default)] bg-[var(--bg-surface)] flex items-center gap-2 shrink-0"
            >
              <input
                ref={inputRef}
                type="text"
                disabled={thinking}
                maxLength={1000}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder={isVi ? "Hỏi cách dùng, FPT 2024, EBITDA, bảo mật…" : "Ask how to use, FPT/Cisco metrics, EBITDA…"}
                aria-label={isVi ? "Nhập câu hỏi cho trợ lý FiSco" : "Ask FiSco Assistant"}
                className="flex-1 h-9 px-3 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-subtle)] text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:outline-none focus:border-[var(--border-focus)]"
              />
              <button
                type="submit"
                disabled={thinking || !input.trim()}
                aria-label={isVi ? "Gửi câu hỏi" : "Send message"}
                className="h-9 w-9 rounded-[8px] bg-[#176b5b] hover:bg-[#115447] disabled:opacity-45 text-white border-0 inline-flex items-center justify-center cursor-pointer transition-colors shrink-0"
              >
                <Send className="w-3.5 h-3.5" strokeWidth={1.75} />
              </button>
            </form>
          </motion.section>
        )}
      </AnimatePresence>

      {/* Subtle Floating Trigger (Public pages only; in Workspace, docked cleanly in Top Header for ZERO content overlap!) */}
      {!hideFloatingTrigger && (
        <div className="flex justify-end">
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            aria-label={isVi ? "Mở Trợ lý FiSco" : "Open FiSco Assistant"}
            className="h-10 px-3.5 rounded-[10px] bg-[#0d181b] hover:bg-[#14282b] text-white border border-[#91d7be]/30 shadow-lg inline-flex items-center gap-2 text-xs font-semibold cursor-pointer active:scale-[0.98] transition-all"
          >
            {open ? (
              <X className="w-4 h-4 text-[#91d7be]" strokeWidth={1.75} />
            ) : (
              <>
                <span className="w-1.5 h-1.5 rounded-full bg-[#68d3b4]" aria-hidden="true" />
                <MessageSquareText className="w-4 h-4 text-[#b5e8d1]" strokeWidth={1.75} />
                <span>FiSco Copilot</span>
              </>
            )}
          </button>
        </div>
      )}
    </div>
  );
}
