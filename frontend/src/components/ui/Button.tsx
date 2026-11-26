import { type ButtonHTMLAttributes, forwardRef } from "react";
import { Loader2 } from "lucide-react";
import { cn } from "../../lib/cn";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "outline" | "ghost" | "danger" | "success" | "info";
  size?: "sm" | "md" | "lg";
  isLoading?: boolean;
}

const variantClasses: Record<string, string> = {
  primary: "bg-[var(--color-primary)] text-white hover:bg-[var(--color-primary-dark)] shadow-[var(--shadow-soft)]",
  secondary: "bg-[var(--color-accent)] text-white hover:brightness-95",
  outline: "border border-gray-300 text-[var(--color-text-primary)] hover:border-[var(--color-primary)] hover:text-[var(--color-primary)] hover:bg-[var(--ui-row-hover,#F9FAFB)] active:bg-[var(--ui-icon-bg,#F3F4F6)] bg-white",
  ghost: "text-[var(--color-text-primary)] hover:bg-gray-100 active:bg-gray-200",
  danger: "bg-[var(--color-error)] text-white hover:brightness-95",
  success: "bg-[var(--color-success)] text-white hover:brightness-95",
  // The v2 blue action (the staff/customer themes used to re-point the old
  // gold one to this) — mid-flow step buttons and "Book Now"-style actions.
  info: "bg-[#0A66F0] text-white hover:bg-[#0857D0]",
};

const sizeClasses: Record<string, string> = {
  sm: "text-sm px-3 py-1.5 gap-1.5 max-sm:min-h-10",
  md: "text-sm px-4 py-2.5 gap-2",
  lg: "text-base px-6 py-3 gap-2",
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "primary", size = "md", isLoading, disabled, children, ...props }, ref) => {
    return (
      <button
        ref={ref}
        disabled={disabled || isLoading}
        className={cn(
          "inline-flex items-center justify-center rounded-full font-medium transition-all duration-150 active:scale-[0.98] disabled:opacity-50 disabled:cursor-not-allowed disabled:active:scale-100",
          variantClasses[variant],
          sizeClasses[size],
          className
        )}
        {...props}
      >
        {isLoading && <Loader2 className="h-4 w-4 animate-spin" />}
        {children}
      </button>
    );
  }
);
Button.displayName = "Button";
