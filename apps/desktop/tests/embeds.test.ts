/**
 * M223 (WIKI.md §34.13): the outside embeds' table (apps/shared/embed-providers.json) — every shared case through the
 * matcher (ui/embeds.ts), the generated data equal to the JSON, and the CSPs that let exactly its origins in a frame
 * (the desktop app's tauri.conf.json and the web client's Caddyfile; the server's tests check the Caddyfile too).
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { embedFor, embedSeconds, framesHere, providerName } from "../src/ui/embeds";
import { EMBED_ALLOW, EMBED_FRAME_SRC, EMBED_KEEP_VALUE, EMBED_PROVIDERS, EMBED_REFERRER_POLICY, EMBED_SANDBOX, EMBED_TIME } from "../src/ui/embedProvidersData";

const here = dirname(fileURLToPath(import.meta.url));
const read = (...path: string[]) => readFileSync(join(here, "..", ...path), "utf8");

interface Table {
  referrer_policy: string;
  sandbox: string;
  allow: string;
  keep_value: string;
  time: string;
  frame_src: string[];
  providers: Array<{ id: string; name: Record<string, string>; icon: string; aspect: [number, number]; origins: string[]; needs_referrer?: boolean; start?: string[]; rules: Array<{ pattern: string; embed: string; keep?: string[] }> }>;
  cases: Array<{ name: string; url: string; provider: string | null; embed: string | null }>;
}
const table = JSON.parse(read("..", "shared", "embed-providers.json")) as Table;

describe("the matcher (apps/shared/embed-providers.json cases)", () => {
  it.each(table.cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const match = embedFor(c.url);
    expect(match ? { provider: match.provider.id, embed: match.src } : { provider: null, embed: null }).toEqual({ provider: c.provider, embed: c.embed });
  });

  it("times in seconds", () => {
    expect([embedSeconds("90"), embedSeconds("90s"), embedSeconds("1m30s"), embedSeconds("1h2m3s"), embedSeconds("2m"), embedSeconds("0"), embedSeconds("abc"), embedSeconds(""), embedSeconds("1H")]).toEqual([90, 90, 90, 3723, 120, 0, 0, 0, 0]);
  });

  it("every frame URL is on one of its provider's origins", () => {
    for (const c of table.cases) {
      const match = embedFor(c.url);
      if (match) expect(match.provider.origins.some((origin) => match.src.startsWith(`${origin}/`))).toBe(true);
    }
  });

  it("YouTube is framed only where the page has an http(s) origin (it plays only with a Referer)", () => {
    const youtube = embedFor("https://youtu.be/dQw4w9WgXcQ")!.provider;
    const maps = embedFor("https://maps.google.com/?q=Kyoto")!.provider;
    expect([framesHere(youtube, "https:"), framesHere(youtube, "http:"), framesHere(youtube, "tauri:"), framesHere(maps, "tauri:")]).toEqual([true, true, false, true]);
  });

  it("the provider's name in the UI language (Japanese here)", () => {
    expect(providerName(embedFor("https://maps.google.com/?q=Kyoto")!.provider)).toBe("Google マップ");
  });
});

describe("the generated table (embedProvidersData.ts)", () => {
  it("is the JSON", () => {
    expect({ referrer_policy: EMBED_REFERRER_POLICY, sandbox: EMBED_SANDBOX, allow: EMBED_ALLOW, keep_value: EMBED_KEEP_VALUE, time: EMBED_TIME, frame_src: [...EMBED_FRAME_SRC] })
      .toEqual({ referrer_policy: table.referrer_policy, sandbox: table.sandbox, allow: table.allow, keep_value: table.keep_value, time: table.time, frame_src: table.frame_src });
    expect(EMBED_PROVIDERS.map((p) => ({ id: p.id, name: p.name, icon: p.icon, aspect: [...p.aspect], origins: [...p.origins], needs_referrer: p.needsReferrer, start: [...p.start], rules: p.rules.map((r) => ({ pattern: r.pattern, embed: r.embed, keep: [...r.keep] })) })))
      .toEqual(table.providers.map((p) => ({ id: p.id, name: p.name, icon: p.icon, aspect: p.aspect, origins: p.origins, needs_referrer: p.needs_referrer ?? false, start: p.start ?? [], rules: p.rules.map((r) => ({ pattern: r.pattern, embed: r.embed, keep: r.keep ?? [] })) })));
  });

  it("frame_src is the providers' origins, each once, in order", () => {
    expect(table.frame_src).toEqual([...new Set(table.providers.flatMap((p) => p.origins))]);
  });
});

describe("the CSPs frame only the table's origins", () => {
  const frameSrc = `frame-src 'self' ${table.frame_src.join(" ")}`;
  const directives = (csp: string) => csp.split(";").map((part) => part.trim()).filter(Boolean);

  it("the desktop app (tauri.conf.json)", () => {
    const conf = JSON.parse(read("src-tauri", "tauri.conf.json")) as { app: { security: { csp: string } } };
    expect(directives(conf.app.security.csp).filter((d) => d.startsWith("frame-src"))).toEqual([frameSrc]);
  });

  it("the web client (infra/Caddyfile: the app's handle has it, the share page none)", () => {
    const csps = [...read("..", "..", "infra", "Caddyfile").matchAll(/header Content-Security-Policy "([^"]+)"/g)].map((m) => m[1]!);
    const framing = csps.map((csp) => directives(csp).filter((d) => d.startsWith("frame-src")));
    expect(framing).toEqual([[], [frameSrc]]);
  });
});
