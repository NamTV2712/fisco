import React, { useState } from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { Info } from "lucide-react";
import { cn } from "@/lib/utils";
import { FINANCIAL_GLOSSARY } from "@/data/content";
import { type Lang } from "@/lib/i18n";

/* Customized FiSco Brand Mark (Ledger Meridian — Swiss financial fold & column mark, crisp 16–48px) */
export function BrandMark({ size = 28, className }: { size?: number; className?: string }) {
  return (
    <svg
      viewBox="0 0 40 40"
      width={size}
      height={size}
      fill="none"
      aria-hidden="true"
      className={cn("shrink-0", className)}
    >
      <rect x="2" y="2" width="36" height="36" rx="8" fill="#0D181B" />
      <rect x="2.5" y="2.5" width="35" height="35" rx="7.5" stroke="rgba(145,215,190,0.34)" />
      <path d="M12 10.5H26.5V14.8H16.4V18.8H24.6V22.9H16.4V29.5H12V10.5Z" fill="#FFFFFF" />
      <rect x="23" y="25.8" width="5" height="3.7" rx="0.8" fill="#68D3B4" />
      <path d="M26.5 10.5L30.2 14.2V14.8H26.5V10.5Z" fill="#68D3B4" />
    </svg>
  );
}

/* Customized shadcn/ui-pattern Button tailored to FiSco tokens */
const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 font-medium transition-all duration-150 ease-out active:scale-[0.985] whitespace-nowrap select-none cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed disabled:active:scale-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--border-focus)]",
  {
    variants: {
      variant: {
        primary: "bg-[var(--btn-primary-bg)] text-white hover:bg-[var(--btn-primary-hover)] border border-transparent shadow-xs hover:shadow-sm",
        accent: "bg-[var(--btn-accent-bg)] text-white hover:bg-[var(--btn-accent-hover)] border border-transparent shadow-xs hover:shadow-sm",
        secondary: "bg-[var(--bg-surface)] text-[var(--ink-primary)] border border-[var(--border-strong)] hover:bg-[var(--bg-hover)] hover:border-[var(--ink-muted)]/50",
        ghost: "bg-transparent text-[var(--ink-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--ink-primary)] border border-transparent",
        danger: "bg-[var(--negative-bg)] text-[var(--negative)] border border-[var(--negative-border)] hover:bg-[var(--negative)] hover:text-white",
      },
      size: {
        sm: "h-8 px-3 text-xs rounded-[7px]",
        md: "h-9 px-4 text-sm rounded-[8px]",
        lg: "h-11 px-5 text-[15px] rounded-[9px]",
        icon: "h-9 w-9 p-0 rounded-[8px]",
      },
    },
    defaultVariants: {
      variant: "secondary",
      size: "md",
    },
  },
);

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, type = "button", ...props }, ref) => (
    <button ref={ref} type={type} className={cn(buttonVariants({ variant, size }), className)} {...props} />
  ),
);
Button.displayName = "Button";

/* Customized semantic Badge (crisp hairline technical label, zero bubbly clutter) */
const badgeVariants = cva(
  "inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[6px] text-[11.5px] font-medium border whitespace-nowrap",
  {
    variants: {
      tone: {
        neutral: "bg-[var(--bg-subtle)] text-[var(--ink-secondary)] border-[var(--border-default)]",
        brand: "bg-[var(--brand-subtle)] text-[var(--brand-subtle-ink)] border-[var(--brand-subtle-border)]",
        positive: "bg-[var(--positive-bg)] text-[var(--positive)] border-[var(--positive-border)]",
        warning: "bg-[var(--warning-bg)] text-[var(--warning)] border-[var(--warning-border)]",
        negative: "bg-[var(--negative-bg)] text-[var(--negative)] border-[var(--negative-border)]",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

export function Badge({
  tone,
  className,
  children,
}: {
  tone?: VariantProps<typeof badgeVariants>["tone"];
  className?: string;
  children: React.ReactNode;
}) {
  return <span className={cn(badgeVariants({ tone }), className)}>{children}</span>;
}

/* Structural Surface Panel (crisp hairline border + subtle specular top rim) */
export function Panel({ className, children }: { className?: string; children: React.ReactNode }) {
  return (
    <div className={cn("bg-[var(--bg-surface)] border border-[var(--border-default)] rounded-[12px] fisco-rim-card", className)}>
      {children}
    </div>
  );
}

/* Form Input & Select */
export const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => (
    <input
      ref={ref}
      className={cn(
        "w-full h-9 px-3 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] hover:border-[var(--ink-muted)] focus:outline-none focus:border-[var(--border-focus)] focus:ring-2 focus:ring-[var(--brand-subtle)] transition-colors duration-150",
        className,
      )}
      {...props}
    />
  ),
);
Input.displayName = "Input";

export const Select = React.forwardRef<HTMLSelectElement, React.SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, ...props }, ref) => (
    <select
      ref={ref}
      className={cn(
        "h-9 px-2.5 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] text-sm text-[var(--ink-primary)] hover:border-[var(--ink-muted)] focus:outline-none focus:border-[var(--border-focus)] focus:ring-2 focus:ring-[var(--brand-subtle)] transition-colors duration-150",
        className,
      )}
      {...props}
    />
  ),
);
Select.displayName = "Select";

/* Highlighted Filing Excerpt Block (pure React nodes — zero dangerouslySetInnerHTML) */
export function HighlightedExcerpt({ text, needle, className }: { text: string; needle?: string | null; className?: string }) {
  const full = String(text || "");
  const q = String(needle || "").trim();
  const idx = q.length >= 3 ? full.toLowerCase().indexOf(q.toLowerCase()) : -1;
  return (
    <pre
      className={cn(
        "m-0 px-3.5 py-3 rounded-[8px] bg-[var(--bg-subtle)] border border-[var(--border-default)] font-mono-code text-[12.5px] leading-relaxed whitespace-pre-wrap break-words text-[var(--ink-primary)]",
        className,
      )}
    >
      {idx === -1 ? (
        full
      ) : (
        <>
          {full.slice(0, idx)}
          <mark className="fisco-mark">{full.slice(idx, idx + q.length)}</mark>
          {full.slice(idx + q.length)}
        </>
      )}
    </pre>
  );
}

/* Contextual Financial Glossary Tooltip */
export function MetricTooltip({
  metricKey,
  label,
  lang,
}: {
  metricKey?: string | null;
  label: string;
  lang: Lang;
}) {
  const [open, setOpen] = useState(false);
  const k = String(metricKey || label).toLowerCase().replace(/[^a-z0-9]+/g, "_");
  const entry = FINANCIAL_GLOSSARY.find((g) => g.keys.some((gk) => k.includes(gk)));
  if (!entry) return <span>{label}</span>;
  const isVi = lang === "vi";
  return (
    <span
      className="relative inline-flex items-center gap-1"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <span>{label}</span>
      <button
        type="button"
        aria-label={`${isVi ? "Định nghĩa" : "Definition"}: ${isVi ? entry.termVi : entry.termEn}`}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onClick={(e) => { e.stopPropagation(); setOpen((v) => !v); }}
        className="inline-flex items-center text-[var(--ink-muted)] hover:text-[var(--brand-accent)] bg-transparent border-0 p-0 cursor-pointer transition-colors"
      >
        <Info className="w-3.5 h-3.5" />
      </button>
      {open && (
        <span
          role="tooltip"
          className="absolute left-0 bottom-full mb-2 z-40 w-[280px] p-3 rounded-[10px] border border-[var(--border-strong)] bg-[var(--bg-elevated)] shadow-xl text-left font-normal"
        >
          <span className="block text-xs font-bold text-[var(--ink-primary)]">
            {isVi ? entry.termVi : entry.termEn} ({entry.abbr})
          </span>
          <span className="block text-[11.5px] text-[var(--ink-secondary)] mt-1 leading-snug">
            {isVi ? entry.defVi : entry.defEn}
          </span>
          <span className="block mt-1.5 px-2 py-1 rounded bg-[var(--bg-subtle)] font-mono-code text-[11px] text-[var(--ink-primary)]">
            {entry.formula}
          </span>
        </span>
      )}
    </span>
  );
}
