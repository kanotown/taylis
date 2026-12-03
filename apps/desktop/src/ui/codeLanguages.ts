/**
 * M156 (WIKI.md §32): the languages a code block's selector offers (the page editor's bar). The fence keeps whatever was
 * written (`[A-Za-z0-9_+#.-]{1,20}`); a language not in this list still shows, as written. No highlighting (§32: no
 * highlighter is bundled), so the language is a label and what the export and other tools read.
 */
export const CODE_LANGUAGES: ReadonlyArray<{ id: string; label: string }> = [
  { id: "bash", label: "Bash" },
  { id: "c", label: "C" },
  { id: "cpp", label: "C++" },
  { id: "csharp", label: "C#" },
  { id: "css", label: "CSS" },
  { id: "diff", label: "Diff" },
  { id: "go", label: "Go" },
  { id: "html", label: "HTML" },
  { id: "java", label: "Java" },
  { id: "javascript", label: "JavaScript" },
  { id: "json", label: "JSON" },
  { id: "julia", label: "Julia" },
  { id: "kotlin", label: "Kotlin" },
  { id: "latex", label: "LaTeX" },
  { id: "markdown", label: "Markdown" },
  { id: "matlab", label: "MATLAB" },
  { id: "python", label: "Python" },
  { id: "r", label: "R" },
  { id: "ruby", label: "Ruby" },
  { id: "rust", label: "Rust" },
  { id: "shell", label: "Shell" },
  { id: "sql", label: "SQL" },
  { id: "swift", label: "Swift" },
  { id: "typescript", label: "TypeScript" },
  { id: "yaml", label: "YAML" },
];

/** The name a code block's bar shows for its language ("" for none). */
export function codeLanguageLabel(language: string | null | undefined): string {
  if (!language) return "";
  return CODE_LANGUAGES.find((entry) => entry.id === language)?.label ?? language;
}
