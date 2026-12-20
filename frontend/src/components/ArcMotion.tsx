import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { AnimatePresence, LayoutGroup, motion, useInView, useReducedMotion } from "motion/react";

/**
 * FiSco Motion System — grounded in Arc UI motion physics:
 * - smooth: panels, drawers, progress, height (bounce: 0 — never overshoots truth)
 * - snappy: presses, micro-controls, indicator dots, icon swaps
 * - morph: shared layoutId highlights gliding between tabs, pills, and selectable boxes
 */
export const ARC_MOTION = {
  spring: {
    smooth: { type: "spring" as const, duration: 0.4, bounce: 0 },
    snappy: { type: "spring" as const, duration: 0.26, bounce: 0.12 },
    morph: { type: "spring" as const, duration: 0.42, bounce: 0.14 },
  },
  duration: {
    instant: 0.12,
    fast: 0.16,
    exit: 0.15,
    standard: 0.24,
  },
  ease: {
    enter: [0.16, 1, 0.3, 1] as const,
    exit: [0.4, 0, 1, 1] as const,
    standard: [0.22, 1, 0.36, 1] as const,
  },
};

/**
 * Arc-inspired TextShimmer: calm light band sweeping across a short live status line.
 * Respects prefers-reduced-motion and settles cleanly to solid text when active=false.
 */
export function TextShimmer({
  children,
  active = true,
  className = "",
}: {
  children: string;
  active?: boolean;
  className?: string;
}) {
  const reduce = useReducedMotion();
  return (
    <span
      aria-busy={active || undefined}
      className={`${active && !reduce ? "fisco-text-shimmer" : ""} ${className}`}
    >
      {children}
    </span>
  );
}

/**
 * Tabular rolling number counter (inspired by Arc StatsBand / AnimatedCounter).
 * Reserves final width underneath to guarantee 0 CLS; jumps instantly under reduced motion.
 */
export function RollingNumber({
  value,
  decimals = 0,
  prefix = "",
  suffix = "",
  durationMs = 440,
  className = "",
}: {
  value: number;
  decimals?: number;
  prefix?: string;
  suffix?: string;
  durationMs?: number;
  className?: string;
}) {
  const reduce = useReducedMotion();
  const ref = useRef<HTMLSpanElement | null>(null);
  const inView = useInView(ref, { once: true, amount: 0.1 });
  const [display, setDisplay] = useState(value);

  useEffect(() => {
    if (reduce || !inView) {
      setDisplay(value);
      return;
    }
    let raf = 0;
    const start = performance.now();
    const startVal = value * 0.72;
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / durationMs);
      const eased = 1 - Math.pow(1 - t, 3);
      setDisplay(startVal + (value - startVal) * eased);
      if (t < 1) {
        raf = requestAnimationFrame(tick);
      } else {
        setDisplay(value);
      }
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value, inView, reduce, durationMs]);

  const formattedFinal = `${prefix}${value.toFixed(decimals)}${suffix}`;
  const formattedLive = `${prefix}${display.toFixed(decimals)}${suffix}`;

  return (
    <span ref={ref} className={`relative inline-grid tabular-nums ${className}`}>
      <span className="sr-only">{formattedFinal}</span>
      <span aria-hidden="true" className="invisible col-start-1 row-start-1">
        {formattedFinal}
      </span>
      <span aria-hidden="true" className="col-start-1 row-start-1">
        {formattedLive}
      </span>
    </span>
  );
}

/**
 * Arc-inspired SegmentedPill: gliding spring capsule between mutually exclusive options.
 * Full ArrowLeft / ArrowRight / Home / End keyboard support + isolated LayoutGroup.
 */
export interface SegmentedOption<T extends string = string> {
  value: T;
  label: string;
  icon?: React.ReactNode;
  badge?: string | number;
  disabled?: boolean;
}

export function SegmentedPill<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  variant = "surface",
  size = "sm",
  wrap = false,
  className = "",
}: {
  options: readonly SegmentedOption<T>[];
  value: T;
  onChange: (next: T) => void;
  ariaLabel: string;
  variant?: "surface" | "dark-stage";
  size?: "xs" | "sm" | "md";
  wrap?: boolean;
  className?: string;
}) {
  const uid = useId();
  const reduce = useReducedMotion();
  const btnRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const handleKeyDown = (e: React.KeyboardEvent, idx: number) => {
    const enabled = options.map((o, i) => (o.disabled ? -1 : i)).filter((i) => i >= 0);
    if (!enabled.length) return;
    const pos = enabled.indexOf(idx);
    let nextIdx = -1;
    if (e.key === "ArrowRight") nextIdx = enabled[(pos + 1) % enabled.length];
    else if (e.key === "ArrowLeft") nextIdx = enabled[(pos - 1 + enabled.length) % enabled.length];
    else if (e.key === "Home") nextIdx = enabled[0];
    else if (e.key === "End") nextIdx = enabled[enabled.length - 1];
    if (nextIdx >= 0) {
      e.preventDefault();
      onChange(options[nextIdx].value);
      btnRefs.current[nextIdx]?.focus();
    }
  };

  const isDarkStage = variant === "dark-stage";
  const padCls =
    size === "xs"
      ? "px-2.5 py-1 text-[11px]"
      : size === "md"
        ? "px-4 py-2 text-[13px]"
        : "px-3 py-1.5 text-xs";

  return (
    <LayoutGroup id={`seg-${uid}`}>
      <div
        role="group"
        aria-label={ariaLabel}
        className={`inline-flex items-center gap-0.5 p-1 rounded-[10px] border ${
          wrap ? "flex-wrap" : "max-w-full overflow-x-auto"
        } ${
          isDarkStage
            ? "bg-white/[0.05] border-white/[0.1]"
            : "bg-[var(--bg-subtle)] border-[var(--border-default)]"
        } ${className}`}
      >
        {options.map((opt, idx) => {
          const active = opt.value === value;
          return (
            <button
              key={opt.value}
              ref={(el) => { btnRefs.current[idx] = el; }}
              type="button"
              disabled={opt.disabled}
              aria-pressed={active}
              tabIndex={active ? 0 : -1}
              onKeyDown={(e) => handleKeyDown(e, idx)}
              onClick={() => onChange(opt.value)}
              className={`relative z-10 inline-flex items-center gap-1.5 ${padCls} rounded-[7px] font-semibold border-0 bg-transparent whitespace-nowrap cursor-pointer select-none transition-colors duration-150 disabled:opacity-45 disabled:cursor-not-allowed ${
                isDarkStage
                  ? active
                    ? "text-white"
                    : "text-[#9db0b8] hover:text-white"
                  : active
                    ? "text-[var(--ink-primary)]"
                    : "text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
              }`}
            >
              {active && (
                <motion.span
                  layoutId={`seg-pill-${uid}`}
                  transition={reduce ? { duration: 0 } : ARC_MOTION.spring.morph}
                  aria-hidden="true"
                  className={`absolute inset-0 -z-10 rounded-[7px] ${
                    isDarkStage
                      ? "bg-[#145c4f]/85 border border-[#91d7be]/35 shadow-xs"
                      : "bg-[var(--bg-surface)] border border-[var(--border-strong)]/80 shadow-xs"
                  }`}
                />
              )}
              {opt.icon && <span className="shrink-0 opacity-85" aria-hidden="true">{opt.icon}</span>}
              <span>{opt.label}</span>
              {opt.badge !== undefined && (
                <span
                  className={`font-mono-code text-[10.5px] px-1.5 py-0.2 rounded-full tabular-nums ${
                    isDarkStage
                      ? "bg-white/10 text-[#b5e8d1]"
                      : active
                        ? "bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)]"
                        : "bg-[var(--bg-hover)] text-[var(--ink-muted)]"
                  }`}
                >
                  {opt.badge}
                </span>
              )}
            </button>
          );
        })}
      </div>
    </LayoutGroup>
  );
}

/**
 * Arc-inspired GlidingTabBar: horizontal peer tabs with a spring-gliding active rule.
 */
export interface TabItem<T extends string = string> {
  id: T;
  label: string;
  count?: number;
  icon?: React.ReactNode;
}

export function GlidingTabBar<T extends string>({
  tabs,
  activeId,
  onChange,
  ariaLabel,
  className = "",
}: {
  tabs: readonly TabItem<T>[];
  activeId: T;
  onChange: (id: T) => void;
  ariaLabel: string;
  className?: string;
}) {
  const uid = useId();
  const reduce = useReducedMotion();
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const handleKeyDown = (e: React.KeyboardEvent, idx: number) => {
    let next = -1;
    if (e.key === "ArrowRight") next = (idx + 1) % tabs.length;
    else if (e.key === "ArrowLeft") next = (idx - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = tabs.length - 1;
    if (next >= 0) {
      e.preventDefault();
      onChange(tabs[next].id);
      tabRefs.current[next]?.focus();
    }
  };

  return (
    <LayoutGroup id={`tabs-${uid}`}>
      <div
        role="tablist"
        aria-label={ariaLabel}
        className={`flex items-center gap-1 border-b border-[var(--border-default)] overflow-x-auto ${className}`}
      >
        {tabs.map((t, idx) => {
          const active = t.id === activeId;
          return (
            <button
              key={t.id}
              ref={(el) => { tabRefs.current[idx] = el; }}
              type="button"
              role="tab"
              aria-selected={active}
              tabIndex={active ? 0 : -1}
              onKeyDown={(e) => handleKeyDown(e, idx)}
              onClick={() => onChange(t.id)}
              className={`relative px-3.5 py-2.5 text-[13.5px] font-medium border-0 bg-transparent whitespace-nowrap cursor-pointer inline-flex items-center gap-1.5 transition-colors duration-150 ${
                active
                  ? "text-[var(--brand-accent)] font-semibold"
                  : "text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
              }`}
            >
              {t.icon && <span className="shrink-0" aria-hidden="true">{t.icon}</span>}
              <span>{t.label}</span>
              {t.count !== undefined && (
                <span
                  className={`font-mono-code text-[11px] px-1.5 py-0.5 rounded-[5px] tabular-nums ${
                    active
                      ? "bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)]"
                      : "bg-[var(--bg-subtle)] text-[var(--ink-muted)]"
                  }`}
                >
                  {t.count}
                </span>
              )}
              {active && (
                <motion.span
                  layoutId={`tab-rail-${uid}`}
                  transition={reduce ? { duration: 0 } : ARC_MOTION.spring.morph}
                  aria-hidden="true"
                  className="absolute left-0 right-0 bottom-0 h-[2px] rounded-t-full bg-[var(--brand-accent)]"
                />
              )}
            </button>
          );
        })}
      </div>
    </LayoutGroup>
  );
}

/**
 * Luxury Selectable Box (inspired by Arc RadioCards):
 * One gliding selection ring moves smoothly from card to card using layoutId,
 * paired with an animated precision indicator dot and cursor-reactive micro-sheen.
 */
export function SelectableBox({
  selected,
  onSelect,
  ringId,
  children,
  className = "",
  role = "radio",
  disabled = false,
}: {
  selected: boolean;
  onSelect: () => void;
  ringId: string;
  children: React.ReactNode;
  className?: string;
  role?: "radio" | "button";
  disabled?: boolean;
}) {
  const reduce = useReducedMotion();
  const onMove = useCallback((e: React.MouseEvent<HTMLButtonElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    e.currentTarget.style.setProperty("--mx", `${(e.clientX - rect.left).toFixed(0)}px`);
    e.currentTarget.style.setProperty("--my", `${(e.clientY - rect.top).toFixed(0)}px`);
  }, []);

  return (
    <button
      type="button"
      role={role}
      disabled={disabled}
      aria-checked={role === "radio" ? selected : undefined}
      aria-pressed={role === "button" ? selected : undefined}
      data-selected={selected ? "true" : "false"}
      onMouseMove={onMove}
      onClick={onSelect}
      className={`fisco-select-box relative w-full text-left rounded-[12px] border border-[var(--border-default)] bg-[var(--bg-surface)] cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${className}`}
    >
      {selected && (
        <motion.span
          layoutId={ringId}
          transition={reduce ? { duration: 0 } : ARC_MOTION.spring.morph}
          aria-hidden="true"
          className="pointer-events-none absolute -inset-[1px] rounded-[12px] border-[1.75px] border-[var(--brand-accent)] bg-[var(--brand-subtle)]/28"
        />
      )}
      <div className="relative z-10">{children}</div>
    </button>
  );
}

/**
 * Precision indicator dot for SelectableBox cards (snappy scale-in, non-color state cue).
 */
export function SelectionDot({ selected }: { selected: boolean }) {
  const reduce = useReducedMotion();
  return (
    <span
      aria-hidden="true"
      className={`w-4 h-4 rounded-full border inline-flex items-center justify-center shrink-0 transition-colors duration-150 ${
        selected
          ? "border-[var(--brand-accent)] bg-[var(--brand-subtle)]"
          : "border-[var(--border-strong)] bg-transparent"
      }`}
    >
      <motion.span
        initial={false}
        animate={{ scale: selected ? 1 : 0, opacity: selected ? 1 : 0 }}
        transition={reduce ? { duration: 0 } : ARC_MOTION.spring.snappy}
        className="w-2 h-2 rounded-full bg-[var(--brand-accent)]"
      />
    </span>
  );
}

/**
 * Smooth crossfade swap for panels & scenario detail cards (exit faster than enter).
 */
export function AnimatedSwap({
  swapKey,
  direction = "y",
  children,
  className = "",
}: {
  swapKey: string | number;
  direction?: "x" | "y" | "none";
  children: React.ReactNode;
  className?: string;
}) {
  const reduce = useReducedMotion();
  const enterOffset = reduce || direction === "none" ? {} : direction === "x" ? { x: 8 } : { y: 6 };
  const exitOffset = reduce || direction === "none" ? {} : direction === "x" ? { x: -6 } : { y: -4 };

  return (
    <AnimatePresence mode="wait" initial={false}>
      <motion.div
        key={swapKey}
        initial={{ opacity: 0, ...enterOffset }}
        animate={{ opacity: 1, x: 0, y: 0 }}
        exit={{
          opacity: 0,
          ...exitOffset,
          transition: { duration: reduce ? 0 : ARC_MOTION.duration.exit, ease: [...ARC_MOTION.ease.exit] },
        }}
        transition={{
          duration: reduce ? 0 : ARC_MOTION.duration.standard,
          ease: [...ARC_MOTION.ease.enter],
        }}
        className={className}
      >
        {children}
      </motion.div>
    </AnimatePresence>
  );
}

export interface ProofStatItem {
  value: number;
  decimals?: number;
  prefix?: string;
  suffix?: string;
  label: string;
  detail: string;
  context: string;
  bars: number[]; // normalized 0..100 proof micro-bars
  tone?: "teal" | "sapphire" | "amber";
}

/**
 * Arc-inspired divided StatsBand: 4 verifiable metrics in a hairline grid,
 * each with rolling tabular digits, tiny proof bar visual, gliding top edge accent, and hover/focus context swap.
 */
export function ProofStatsBand({
  stats,
  ariaLabel,
}: {
  stats: ProofStatItem[];
  ariaLabel: string;
}) {
  const uid = useId();
  const reduce = useReducedMotion();
  const [hovered, setHovered] = useState<number | null>(null);

  return (
    <section
      aria-label={ariaLabel}
      className="max-w-[1280px] mx-auto px-6"
    >
      <LayoutGroup id={`stats-${uid}`}>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 border border-[var(--border-default)] bg-[var(--bg-surface)] rounded-[14px] overflow-hidden divide-y sm:divide-y-0 sm:divide-x divide-[var(--border-default)] fisco-rim-card">
          {stats.map((st, idx) => {
            const isHot = hovered === idx;
            const barColor =
              st.tone === "amber"
                ? "var(--warning)"
                : st.tone === "sapphire"
                  ? "var(--accent-sapphire)"
                  : "var(--positive)";
            return (
              <div
                key={st.label}
                tabIndex={0}
                onMouseEnter={() => setHovered(idx)}
                onMouseLeave={() => setHovered(null)}
                onFocus={() => setHovered(idx)}
                onBlur={() => setHovered(null)}
                className="relative group p-6 flex flex-col justify-between gap-4 transition-colors duration-150 hover:bg-[var(--bg-subtle)]/55 focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-[var(--brand-accent)]"
              >
                {isHot && (
                  <motion.span
                    layoutId={`stats-top-${uid}`}
                    transition={reduce ? { duration: 0 } : ARC_MOTION.spring.morph}
                    aria-hidden="true"
                    style={{ backgroundColor: barColor }}
                    className="absolute left-0 right-0 top-0 h-[2px]"
                  />
                )}
                <div className="flex items-start justify-between gap-3">
                  <div className="text-[36px] font-bold tracking-[-0.03em] leading-none text-[var(--ink-primary)]">
                    <RollingNumber
                      value={st.value}
                      decimals={st.decimals || 0}
                      prefix={st.prefix || ""}
                      suffix={st.suffix || ""}
                    />
                  </div>
                  {/* Tiny micro-visual proof strip */}
                  <div className="flex items-end gap-[3px] h-7 pt-1" aria-hidden="true">
                    {st.bars.map((h, bi) => (
                      <motion.span
                        key={bi}
                        initial={reduce ? false : { scaleY: 0.25 }}
                        animate={{ scaleY: 1 }}
                        transition={reduce ? { duration: 0 } : { ...ARC_MOTION.spring.smooth, delay: bi * 0.04 }}
                        style={{
                          height: `${Math.max(18, h)}%`,
                          backgroundColor: isHot ? barColor : "var(--border-strong)",
                          transformOrigin: "bottom",
                        }}
                        className="w-[4px] rounded-full transition-colors duration-200"
                      />
                    ))}
                  </div>
                </div>

                <div className="space-y-1">
                  <div className="text-sm font-semibold text-[var(--ink-primary)]">{st.label}</div>
                  <div className="relative min-h-[32px] text-xs leading-snug">
                    <span
                      className={`block transition-opacity duration-150 ${
                        isHot ? "opacity-0" : "opacity-100 text-[var(--ink-muted)]"
                      }`}
                    >
                      {st.detail}
                    </span>
                    <span
                      className={`absolute inset-0 transition-opacity duration-150 font-medium ${
                        isHot ? "opacity-100 text-[var(--brand-accent)]" : "opacity-0 pointer-events-none"
                      }`}
                    >
                      {st.context}
                    </span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </LayoutGroup>
    </section>
  );
}
