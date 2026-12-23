import * as React from "react";
import { cn } from "./cn";

export type ButtonVariant = "primary" | "secondary" | "destructive" | "outline" | "ghost";
export type ButtonSize = "sm" | "md" | "icon";

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

const variantClasses: Record<ButtonVariant, string> = {
  primary:
    "bg-emerald-600 text-white hover:bg-emerald-500 active:bg-emerald-700 border border-emerald-500/40 shadow-sm",
  secondary:
    "bg-zinc-800 text-zinc-100 hover:bg-zinc-700 active:bg-zinc-800 border border-zinc-700",
  destructive:
    "bg-rose-600/90 text-white hover:bg-rose-500 active:bg-rose-700 border border-rose-500/40 shadow-sm",
  outline:
    "bg-transparent text-zinc-200 hover:bg-zinc-800/80 active:bg-zinc-800 border border-zinc-700",
  ghost:
    "bg-transparent text-zinc-300 hover:bg-zinc-800/60 hover:text-zinc-100 border border-transparent",
};

const sizeClasses: Record<ButtonSize, string> = {
  sm: "min-h-[38px] px-3 py-1.5 text-xs font-medium rounded-lg",
  md: "min-h-[44px] px-4 py-2 text-sm font-medium rounded-xl",
  icon: "min-h-[44px] min-w-[44px] p-2 rounded-xl",
};

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "secondary", size = "md", type = "button", ...props }, ref) => {
    return (
      <button
        ref={ref}
        type={type}
        className={cn(
          "inline-flex items-center justify-center gap-1.5 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/70 disabled:pointer-events-none disabled:opacity-45 select-none whitespace-nowrap",
          variantClasses[variant],
          sizeClasses[size],
          className,
        )}
        {...props}
      />
    );
  },
);

Button.displayName = "Button";
