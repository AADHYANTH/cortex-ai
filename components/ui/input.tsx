import { InputHTMLAttributes, TextareaHTMLAttributes, forwardRef } from "react";
import { cn } from "@/lib/utils";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  function Input({ className, ...props }, ref) {
    return (
      <input
        ref={ref}
        className={cn(
          "focus-ring h-10 w-full rounded-md border border-line bg-canvas/70 px-3 text-sm text-ink placeholder:text-muted",
          "hover:border-[#333a44] transition-colors",
          className,
        )}
        {...props}
      />
    );
  },
);

export const Textarea = forwardRef<
  HTMLTextAreaElement,
  TextareaHTMLAttributes<HTMLTextAreaElement>
>(function Textarea({ className, ...props }, ref) {
  return (
    <textarea
      ref={ref}
      className={cn(
        "focus-ring w-full resize-none rounded-md border border-line bg-canvas/70 px-3 py-2.5 text-sm text-ink placeholder:text-muted",
        "hover:border-[#333a44] transition-colors",
        className,
      )}
      {...props}
    />
  );
});
