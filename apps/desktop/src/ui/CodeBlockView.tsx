/**
 * M156 (WIKI.md §32): a code block of a canvas or Docs page as the reader shows it — its language, 「折り返す」 (this
 * screen only, never written) and 「コピー」 (its text) in a small bar over its top right corner (on hover and focus with
 * a mouse, always on a touch screen). No syntax highlighting (§32: none is bundled).
 */
import { Check, Copy, WrapText } from "lucide-react";
import { useEffect, useState } from "react";

import { codeLanguageLabel } from "./codeLanguages";
import { cn } from "./primitives";
import { t } from "../i18n";

export function CodeBlockView({ text, lang, onCopy }: { text: string; lang: string | null; onCopy: (text: string) => void }) {
  const [wrap, setWrap] = useState(false);
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  const button = "grid h-6 w-6 place-items-center rounded-md text-muted hover:bg-ink/6 hover:text-ink";
  return (
    <div className="group/code relative my-1" data-code-block={lang ?? ""}>
      {/* M239: the label and the buttons on the code's own background, so a long first line runs under them, not through them. */}
      <div className="absolute right-1.5 top-1 z-[1] flex items-center gap-0.5">
        {lang && <span className="mr-0.5 rounded bg-panel-2 px-1 text-[10px] uppercase tracking-wide text-muted">{codeLanguageLabel(lang)}</span>}
        <span className="flex items-center gap-0.5 rounded-md bg-panel-2 opacity-0 transition-opacity focus-within:opacity-100 group-hover/code:opacity-100 [@media(hover:none)]:opacity-100">
          <button type="button" className={cn(button, wrap && "bg-accent-soft text-ink")} aria-pressed={wrap} aria-label={t("docs.code.wrap")} title={t("docs.code.wrap")} onClick={() => setWrap(!wrap)}>
            <WrapText size={14} />
          </button>
          <button
            type="button"
            className={button}
            aria-label={copied ? t("docs.code.copied") : t("docs.code.copy")}
            title={t("docs.code.copy")}
            onClick={() => {
              onCopy(text);
              setCopied(true);
            }}
          >
            {copied ? <Check size={14} className="text-success" /> : <Copy size={14} />}
          </button>
        </span>
      </div>
      <pre className={cn("my-0", wrap && "whitespace-pre-wrap break-words")}>{text}</pre>
    </div>
  );
}
