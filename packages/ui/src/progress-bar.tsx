import * as React from "react";
import { cn } from "./cn";

export interface ProgressBarProps {
  value: number;
  max: number;
  label?: string;
  className?: string;
}

export function ProgressBar({ value, max, label, className }: ProgressBarProps) {
  const ratio = max > 0 ? Math.min(1, Math.max(0, value / max)) : 0;
  const pct = Math.round(ratio * 100);
  const barColor =
    ratio >= 0.9 ? "bg-rose-500" : ratio >= 0.7 ? "bg-amber-400" : "bg-emerald-500";

  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuenow={pct}
      aria-valuemin={0}
      aria-valuemax={100}
      className={cn("h-2.5 w-full overflow-hidden rounded-full bg-zinc-800", className)}
    >
      <div
        className={cn("h-full rounded-full transition-all duration-300", barColor)}
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}
