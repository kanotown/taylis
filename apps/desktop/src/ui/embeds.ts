/**
 * M223 (WIKI.md §34.3-5, §34.13): which bookmarks (a URL alone in its paragraph, M156) are an allow-listed provider's
 * player or viewer, and the URL its frame loads. The table is apps/shared/embed-providers.json (generated into
 * embedProvidersData.ts); the rule is the one its `_comment` states, and its `cases` are the tests (the phones run the
 * same). Nothing here fetches anything: the frame is put in only when the reader presses 「▶ 読み込む」 (EmbedCard.tsx).
 */
import { getLocale } from "../i18n";
import { EMBED_KEEP_VALUE, EMBED_PROVIDERS, EMBED_TIME, type EmbedProviderData } from "./embedProvidersData";

export interface EmbedMatch {
  provider: EmbedProviderData;
  /** The URL the frame loads (always on one of the provider's origins). */
  src: string;
}

const RULES = EMBED_PROVIDERS.flatMap((provider) => provider.rules.map((rule) => ({ provider, rule, pattern: new RegExp(rule.pattern, "i") })));
const KEEP_VALUE = new RegExp(EMBED_KEEP_VALUE);
const TIME = new RegExp(EMBED_TIME);

/** The pieces `name=value` of a URL's query: the URL cut at its first `#`, what follows the first `?` of the rest. */
function queryPieces(url: string): Array<[string, string]> {
  const rest = url.split("#", 1)[0] ?? "";
  const at = rest.indexOf("?");
  if (at < 0) return [];
  const out: Array<[string, string]> = [];
  for (const piece of rest.slice(at + 1).split("&")) {
    const eq = piece.indexOf("=");
    if (eq >= 0) out.push([piece.slice(0, eq), piece.slice(eq + 1)]);
  }
  return out;
}

/** A time `90`, `90s`, `1m30s`, `1h2m3s` in seconds (0 for anything else). */
export function embedSeconds(value: string): number {
  const match = value ? TIME.exec(value) : null;
  if (!match) return 0;
  const [h, m, s] = [match[1], match[2], match[3]].map((group) => (group ? Number(group) : 0));
  return h! * 3600 + m! * 60 + s!;
}

/** The provider and frame URL of a bookmark's URL, or null when it stays a card. */
export function embedFor(url: string): EmbedMatch | null {
  for (const { provider, rule, pattern } of RULES) {
    const match = pattern.exec(url);
    if (!match) continue;
    let src = rule.embed.replace(/\{(\d)\}/g, (_, n: string) => match[Number(n)] ?? "");
    const add = (name: string, value: string) => {
      src += `${src.includes("?") ? "&" : "?"}${name}=${value}`;
    };
    const pieces = queryPieces(url);
    for (const name of rule.keep) {
      const found = pieces.find(([n, value]) => n === name && KEEP_VALUE.test(value));
      if (found) add(name, found[1]);
    }
    const start = pieces.map(([n, value]) => (provider.start.includes(n) ? embedSeconds(value) : 0)).find((seconds) => seconds > 0);
    if (start) add("start", String(start));
    return { provider, src };
  }
  return null;
}

/** The provider's name in the UI language. */
export function providerName(provider: EmbedProviderData): string {
  return provider.name[getLocale()] ?? provider.name.ja;
}

/**
 * Whether this page may frame the provider. YouTube plays only with a Referer (error 153), and a page whose origin is
 * not http(s) — the macOS app's tauri://localhost — sends none: there the card opens the URL in the browser instead.
 */
export function framesHere(provider: EmbedProviderData, protocol: string = globalThis.location?.protocol ?? "https:"): boolean {
  return !provider.needsReferrer || protocol === "http:" || protocol === "https:";
}
