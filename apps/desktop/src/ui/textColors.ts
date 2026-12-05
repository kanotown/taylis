/**
 * M230 (WIKI.md §34.26, apps/shared/inline-format.json `color.palette`): Notion's nine colours of text (`{red}…{/}`) and
 * of a text's background (`=={red}…==`) in Docs pages and canvases. app.css has the same values as its `--tc-*` /
 * `--tb-*` tokens (light, and dark in the dark blocks); the exported HTML (docExportHtml.ts) writes them from here. The
 * tests hold both to the shared palette.
 */
import type { MessageKey } from "../i18n";
import { TEXT_COLORS, type TextColor } from "./markdown";

/** A colour picked in the page editor's menu: a text colour or a background (null: none, 「既定」). */
export interface PickedColor {
  kind: "text" | "background";
  color: TextColor | null;
}

/** Each colour's name (the callouts' words; keys written out: the phones' bundle keeps only the keys its modules name). */
export const COLOR_LABELS: Record<TextColor, MessageKey> = {
  gray: "docs.callout.tone.gray",
  brown: "docs.callout.tone.brown",
  orange: "docs.callout.tone.orange",
  yellow: "docs.callout.tone.yellow",
  green: "docs.callout.tone.green",
  blue: "docs.callout.tone.blue",
  purple: "docs.callout.tone.purple",
  pink: "docs.callout.tone.pink",
  red: "docs.callout.tone.red",
};

const RECENT_COLOR = "taylis.docs.recentColor";

/** The colour this viewer picked last (this browser only; none when storage is not there). */
export function recentColor(): PickedColor | null {
  try {
    const saved = JSON.parse(localStorage.getItem(RECENT_COLOR) ?? "null") as PickedColor | null;
    return saved && (saved.kind === "text" || saved.kind === "background") && (TEXT_COLORS as readonly string[]).includes(String(saved.color)) ? saved : null;
  } catch {
    return null;
  }
}

export function rememberColor(pick: PickedColor): void {
  if (!pick.color) return;
  try {
    localStorage.setItem(RECENT_COLOR, JSON.stringify(pick));
  } catch {
    // no storage (a private window): the menu simply has no 「最近使った色」
  }
}

/** M230: what the Markdown editor's 「最近使った色」 wraps the selection in (red text before any colour was picked). */
export function recentWrap(): { name: TextColor; kind: PickedColor["kind"]; open: string; close: string } {
  const recent = recentColor();
  const name = recent?.color ?? "red";
  return recent?.kind === "background" ? { name, kind: "background", open: `=={${name}}`, close: "==" } : { name, kind: "text", open: `{${name}}`, close: "{/}" };
}

export interface ColorPair {
  light: string;
  dark: string;
}

export const TEXT_PALETTE: Readonly<Record<TextColor, { text: ColorPair; background: ColorPair }>> = {
  gray: { text: { light: "#73726E", dark: "#9B9B9B" }, background: { light: "#EEEEEC", dark: "#2F2F2F" } },
  brown: { text: { light: "#966450", dark: "#BA856F" }, background: { light: "#F3EAE6", dark: "#4A3228" } },
  orange: { text: { light: "#AA5604", dark: "#C77D48" }, background: { light: "#FBE7D4", dark: "#5C3B23" } },
  yellow: { text: { light: "#966A08", dark: "#CA9849" }, background: { light: "#FAEFC8", dark: "#564328" } },
  green: { text: { light: "#3D7B59", dark: "#529E72" }, background: { light: "#E3F0E2", dark: "#243D30" } },
  blue: { text: { light: "#2E75A0", dark: "#379AD3" }, background: { light: "#DDEDF6", dark: "#143A4E" } },
  purple: { text: { light: "#8659A9", dark: "#A673D9" }, background: { light: "#EEE6F6", dark: "#3C2D49" } },
  pink: { text: { light: "#B24280", dark: "#D15796" }, background: { light: "#F8E4EE", dark: "#4E2C3C" } },
  red: { text: { light: "#C23E39", dark: "#E2605D" }, background: { light: "#FBE1E0", dark: "#522E2A" } },
};

/** The colour tokens of one theme (`--tc-red: …; --tb-red: …`), as app.css declares them. */
export function colorTokens(theme: "light" | "dark"): string {
  return TEXT_COLORS.map((name) => `--tc-${name}: ${TEXT_PALETTE[name].text[theme]}; --tb-${name}: ${TEXT_PALETTE[name].background[theme]};`).join(" ");
}

/** The rules that draw the colours from the tokens, under `scope` (`.taylis-doc ` for the export). */
export function colorRules(scope = ""): string {
  return TEXT_COLORS.map((name) => `${scope}.tc[data-color="${name}"] { color: var(--tc-${name}); } ${scope}mark.hl[data-color="${name}"] { background: var(--tb-${name}); }`).join("\n");
}
