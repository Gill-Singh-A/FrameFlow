import type { ButtonHTMLAttributes } from "react";
import { Link, type LinkProps } from "react-router";

const base =
  "inline-flex items-center justify-center gap-2 rounded-lg px-5 py-2.5 text-sm font-semibold transition duration-200 disabled:cursor-not-allowed disabled:opacity-50";

const variants = {
  primary: "bg-glow text-ink hover:bg-glow-soft",
  secondary: "bg-paper/12 text-paper backdrop-blur hover:bg-paper/20",
  ghost: "text-muted hover:bg-paper/8 hover:text-paper",
  danger: "bg-danger/15 text-danger hover:bg-danger/25",
};

type Variant = keyof typeof variants;

export function Button({
  variant = "secondary",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return (
    <button type="button" className={`${base} ${variants[variant]} ${className}`} {...props} />
  );
}

export function LinkButton({
  variant = "secondary",
  className = "",
  ...props
}: LinkProps & { variant?: Variant }) {
  return <Link className={`${base} ${variants[variant]} ${className}`} {...props} />;
}
