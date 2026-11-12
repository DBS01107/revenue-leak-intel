import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { CURRENCY } from "./api.js";

const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 2 });
const compactFixed = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const full = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const fullMoney = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

export function formatCompact(n) {
  if (n == null || Number.isNaN(n)) return "n/a";
  const abs = Math.abs(n);
  const text = abs < 10000 ? compactFixed.format(n) : compact.format(n);
  return `${CURRENCY}${text}`;
}

export function formatFull(n) {
  if (n == null || Number.isNaN(n)) return "n/a";
  return full.format(n);
}

export function formatMoney(n) {
  return formatCompact(n);
}

export function formatFullMoney(n) {
  if (n == null || Number.isNaN(n)) return "n/a";
  return `${CURRENCY}${fullMoney.format(n)}`;
}

export function formatShare(s) {
  if (s == null || Number.isNaN(s)) return "n/a";
  return `${(s * 100).toFixed(1)}%`;
}

const PALETTES = {
  light: {
    accent: "#1D4ED8",
    accentSoft: "#EFF4FF",
    loss: "#B42318",
    lossSoft: "#FEF3F2",
    border: "#E7E5E4",
    borderStrong: "#D6D3D1",
    muted: "#78716C",
    surface: "#FFFFFF",
    text: "#1C1917",
  },
  dark: {
    accent: "#6C93FF",
    accentSoft: "#16203A",
    loss: "#F97066",
    lossSoft: "#2A1514",
    border: "#26262A",
    borderStrong: "#35353B",
    muted: "#8E8E96",
    surface: "#131315",
    text: "#ECECEE",
  },
};

export function chartPalette() {
  return PALETTES[document.documentElement.classList.contains("dark") ? "dark" : "light"];
}

export function useAsync(load, deps) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    setState((s) => ({ ...s, loading: true, error: null }));
    load()
      .then((data) => alive && setState({ data, error: null, loading: false }))
      .catch((error) => alive && setState({ data: null, error, loading: false }));
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);

  return { ...state, reload: () => setTick((t) => t + 1) };
}

export function PageHeader({ title, subtitle, action }) {
  return (
    <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
      <div className="min-w-0">
        <h1 className="text-[24px] leading-8 font-semibold tracking-[-0.01em] text-text">{title}</h1>
        {subtitle && <p className="mt-1 text-sm leading-[22px] text-muted">{subtitle}</p>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export function Card({ className = "", padded = true, children, ...rest }) {
  return (
    <section
      className={`rounded-xl border border-border bg-surface ${padded ? "p-5" : ""} ${className}`}
      {...rest}
    >
      {children}
    </section>
  );
}

export function SectionTitle({ title, caption, action }) {
  return (
    <div className="mb-4 flex items-center justify-between gap-4">
      <div className="flex min-w-0 items-baseline gap-3">
        <h2 className="text-[15px] leading-[22px] font-semibold text-text">{title}</h2>
        {caption && <p className="truncate text-xs leading-4 text-muted">{caption}</p>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export function Stat({ label, value, footer, valueTitle }) {
  return (
    <div className="min-w-0">
      <p className="text-xs leading-4 font-medium text-muted">{label}</p>
      <div
        className="mt-2 text-[28px] leading-8 font-semibold tracking-[-0.01em] text-text tabular-nums"
        title={valueTitle}
      >
        {value}
      </div>
      {footer && <div className="mt-1 text-[13px] leading-5 text-muted tabular-nums">{footer}</div>}
    </div>
  );
}

export function Skeleton({ className = "" }) {
  return <div aria-hidden="true" className={`skeleton rounded-md ${className}`} />;
}

export function Tooltip({ content, children, className = "" }) {
  return (
    <span className={`group relative inline-flex ${className}`}>
      {children}
      <span
        role="tooltip"
        className="pointer-events-none invisible absolute bottom-full left-1/2 z-50 mb-2 w-64 -translate-x-1/2 rounded-lg border border-border-strong bg-surface px-3 py-2 text-left text-xs leading-5 font-normal whitespace-normal text-text opacity-0 shadow-pop transition-opacity duration-150 group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:opacity-100"
      >
        {content}
      </span>
    </span>
  );
}

const BADGE_TONES = {
  neutral: "border-border bg-subtle text-muted",
  accent: "border-transparent bg-accent-soft text-accent",
  good: "border-transparent bg-good-soft text-good",
  warn: "border-transparent bg-warn-soft text-warn",
  danger: "border-transparent bg-loss-soft text-loss",
};

export function Badge({ tone = "neutral", className = "", children }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs leading-4 font-medium ${BADGE_TONES[tone]} ${className}`}
    >
      {children}
    </span>
  );
}

const CONFIDENCE = {
  high: { label: "High", dot: "bg-good" },
  medium: { label: "Medium", dot: "bg-warn" },
  low: { label: "Low", dot: "bg-loss" },
};

export function ConfidenceBadge({ level, reasons = [] }) {
  const meta = CONFIDENCE[level] ?? CONFIDENCE.low;
  const reasonText = reasons.length ? reasons.join(", ").replace(/_/g, " ") : "no concerns";
  return (
    <Tooltip
      content={
        <>
          <span className="block font-medium">Confidence: {meta.label.toLowerCase()}</span>
          <span className="block text-muted">Reasons: {reasonText}</span>
        </>
      }
    >
      <span
        tabIndex={0}
        aria-label={`${meta.label} confidence`}
        className="inline-flex items-center gap-2 rounded-md text-[13px] leading-5 text-text"
      >
        <span className={`size-1.5 rounded-full ${meta.dot}`} />
        {meta.label}
      </span>
    </Tooltip>
  );
}

export function EstimateTag() {
  return (
    <Tooltip
      content="Estimated demand that went unserved because stock ran out; not a measured amount."
    >
      <span
        tabIndex={0}
        className="inline-flex items-center rounded-md border border-border-strong px-1.5 text-[11px] leading-4 font-medium text-muted"
      >
        Estimate
      </span>
    </Tooltip>
  );
}

export function EstimateText({ est, format = formatMoney, className = "", valueClass = "" }) {
  return (
    <span className={`inline-flex flex-wrap items-baseline gap-x-2 gap-y-1 tabular-nums ${className}`}>
      <span className={`font-semibold text-text ${valueClass}`}>{format(est.value)}</span>
      <span className="text-[13px] text-muted">
        ({format(est.lower)} to {format(est.upper)})
      </span>
      <EstimateTag />
    </span>
  );
}

const BUTTON_VARIANTS = {
  primary: "bg-accent text-white hover:opacity-90",
  secondary: "border border-border bg-surface text-text hover:bg-subtle",
  danger: "bg-loss text-white hover:opacity-90",
  ghost: "text-muted hover:bg-subtle hover:text-text",
};

export function Button({ variant = "primary", className = "", children, ...rest }) {
  return (
    <button
      type="button"
      className={`inline-flex h-9 cursor-pointer items-center justify-center gap-2 rounded-lg px-3.5 text-sm font-medium transition-colors duration-150 disabled:pointer-events-none disabled:opacity-50 ${BUTTON_VARIANTS[variant]} ${className}`}
      {...rest}
    >
      {children}
    </button>
  );
}

export function Segmented({ label, options, value, onChange, className = "" }) {
  return (
    <div role="group" aria-label={label} className={`inline-flex h-8 items-center rounded-lg border border-border bg-subtle p-0.5 ${className}`}>
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(opt.value)}
            className={`h-7 cursor-pointer rounded-md border px-3 text-[13px] font-medium transition-colors duration-150 ${
              active
                ? "border-border-strong bg-surface text-text"
                : "border-transparent text-muted hover:text-text"
            }`}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

export function EmptyState({ title, children, action }) {
  return (
    <div className="animate-fade-up flex flex-col items-center gap-2 px-6 py-12 text-center">
      <p className="text-sm font-medium text-text">{title}</p>
      {children && <p className="max-w-[68ch] text-sm leading-[22px] text-muted">{children}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

export function Drawer({ open, title, subtitle, onClose, children }) {
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50">
      <div className="absolute inset-0 bg-black/25 animate-fade-up" onClick={onClose} aria-hidden="true" />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="animate-fade-up absolute inset-y-0 right-0 flex w-full flex-col border-l border-border bg-surface shadow-pop md:w-[480px]"
      >
        <header className="flex items-start justify-between gap-4 border-b border-border px-6 py-5">
          <div className="min-w-0">
            <h2 className="truncate font-mono text-[15px] leading-[22px] font-medium text-text">{title}</h2>
            {subtitle && <p className="mt-1 text-sm leading-5 text-muted">{subtitle}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close details"
            className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-md text-muted transition-colors duration-150 hover:bg-subtle hover:text-text"
          >
            <X size={16} strokeWidth={1.75} />
          </button>
        </header>
        <div className="flex-1 overflow-y-auto px-6 py-6">{children}</div>
      </aside>
    </div>
  );
}

export function Toast({ message, tone = "good", onDone }) {
  useEffect(() => {
    const t = setTimeout(onDone, 3200);
    return () => clearTimeout(t);
  }, [onDone]);

  const rule = tone === "danger" ? "border-l-loss" : "border-l-good";
  return (
    <div
      role="status"
      className={`animate-fade-up fixed right-4 bottom-4 z-[60] max-w-xs rounded-lg border border-border border-l-[3px] ${rule} bg-surface px-4 py-3 text-sm text-text shadow-pop`}
    >
      {message}
    </div>
  );
}
