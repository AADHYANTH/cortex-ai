import { cn } from "@/lib/utils";

const styles: Record<string, string> = {
  ready: "border-signal/30 bg-signal/10 text-signal",
  processing: "border-amber/30 bg-amber/10 text-amber",
  failed: "border-danger/30 bg-danger/10 text-danger",
  deleted: "border-line bg-raised text-muted",
  neutral: "border-line bg-raised text-muted",
  llm: "border-signal/30 bg-signal/10 text-signal",
  extractive: "border-amber/30 bg-amber/10 text-amber",
  planned: "border-line bg-raised text-muted",
};

export function Badge({
  children,
  tone = "neutral",
  className,
}: {
  children: React.ReactNode;
  tone?: keyof typeof styles | string;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide",
        styles[tone] ?? styles.neutral,
        className,
      )}
    >
      {children}
    </span>
  );
}
