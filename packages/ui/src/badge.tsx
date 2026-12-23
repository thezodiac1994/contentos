import * as React from "react";
import { cn } from "./cn";

export type BadgeVariant = "default" | "success" | "warning" | "danger" | "neutral" | "info";

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  variant?: BadgeVariant;
}

const variantClasses: Record<BadgeVariant, string> = {
  default: "bg-zinc-800 text-zinc-200 border-zinc-700",
  success: "bg-emerald-950/80 text-emerald-300 border-emerald-700/60",
  warning: "bg-amber-950/80 text-amber-300 border-amber-700/60",
  danger: "bg-rose-950/80 text-rose-300 border-rose-700/60",
  neutral: "bg-zinc-900 text-zinc-400 border-zinc-800",
  info: "bg-sky-950/80 text-sky-300 border-sky-700/60",
};

export function Badge({ className, variant = "default", ...props }: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium leading-tight tracking-wide",
        variantClasses[variant],
        className,
      )}
      {...props}
    />
  );
}
