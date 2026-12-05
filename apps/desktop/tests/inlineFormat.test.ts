/**
 * M107: inline markup (DATA_MODEL.md 「本文の形式」): `_` emphasis never inside a word, URLs and e-mail addresses never
 * read for emphasis, backslash escapes. The cases every client and the server share (apps/shared/inline-format.json).
 */
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { type EmphasisPiece, emphasisPieces, plainText, tokenize, tokenizeInline, type Token } from "../src/ui/markdown";

interface Vectors {
  cases: Array<{ name: string; line: string; tokens: string[][]; plain: string }>;
  emphasis_mentions: Array<{ name: string; text: string; pieces: string[][] }>;
  highlight: { cases: Array<{ name: string; line: string; canvas?: boolean; tokens: string[][] }> };
}

const vectors = JSON.parse(readFileSync(new URL("../../shared/inline-format.json", import.meta.url), "utf8")) as Vectors;

function simple(tokens: Token[]): string[][] {
  return tokens.map((token) => {
    if (token.kind === "link") return token.label ? ["link", token.url, token.label] : ["link", token.url];
    if ("text" in token) return [token.kind, token.text];
    return [token.kind];
  });
}

describe("inline format (apps/shared/inline-format.json)", () => {
  it.each(vectors.cases)("tokens: $name", ({ line, tokens }) => {
    expect(simple(tokenizeInline(line))).toEqual(tokens);
    // The whole-body tokenizer (search highlighting) reads a line the same way.
    expect(simple(tokenize(line))).toEqual(tokens);
  });

  it.each(vectors.cases)("plain: $name", ({ line, plain }) => {
    expect(plainText(line)).toBe(plain);
  });

  it("has the cases", () => {
    expect(vectors.cases.length).toBeGreaterThan(20);
  });

  it("an intraword underscore on one line does not stop italics on the next", () => {
    expect(simple(tokenize("my_var_ x\n_it_"))).toEqual([["text", "my_var_ x"], ["newline"], ["italic", "it"]]);
  });

  it("a link's label holds no `[` (2026-11-16, linear time): the last `[` before `](` starts it", () => {
    expect(simple(tokenizeInline("[a [b](https://example.com)"))).toEqual([["text", "[a "], ["link", "https://example.com", "b"]]);
    expect(simple(tokenizeInline("[論文](https://example.com/p)"))).toEqual([["link", "https://example.com/p", "論文"]]);
  });
});

// M156 (WIKI.md §32): `==text==` in the canvas dialect, `\\=` its escape; messages keep both as text.
describe("highlights (apps/shared/inline-format.json highlight)", () => {
  it.each(vectors.highlight.cases)("tokens: $name", ({ line, canvas, tokens }) => {
    expect(simple(tokenizeInline(line, canvas ?? true))).toEqual(tokens);
  });

  it("many openers without a closer read in linear time", () => {
    for (const unit of ["==a ", "==a=", "==\\=a "]) {
      const body = unit.repeat(8000);
      tokenizeInline(body.slice(0, 200), true);
      const started = performance.now();
      tokenizeInline(body, true);
      expect(performance.now() - started, unit).toBeLessThan(250);
    }
  });
});

// M230 (WIKI.md §34.26): text colours `{red}…{/}` and background colours `=={red}…==` in the canvas dialect.
describe("colours (apps/shared/inline-format.json color)", () => {
  interface ColorSection {
    names: string[];
    cases: Array<{ name: string; line: string; canvas?: boolean; tokens: unknown[] }>;
    timing: Timing[];
  }
  const section = (JSON.parse(readFileSync(new URL("../../shared/inline-format.json", import.meta.url), "utf8")) as { color: ColorSection }).color;
  const nested = (tokens: Token[]): unknown[] =>
    tokens.map((token) => {
      if (token.kind === "color") return ["color", token.color, nested(token.tokens)];
      if (token.kind === "highlight") return token.color ? ["highlight", token.text, token.color] : ["highlight", token.text];
      if (token.kind === "link") return token.label ? ["link", token.url, token.label] : ["link", token.url];
      if (token.kind === "mention") return ["mention", token.userId];
      if (token.kind === "date") return ["date", token.value];
      if ("text" in token) return [token.kind, token.text];
      return [token.kind];
    });

  it.each(section.cases)("tokens: $name", ({ line, canvas, tokens }) => {
    expect(nested(tokenizeInline(line, canvas ?? true))).toEqual(tokens);
  });

  it("names the nine colours in the menus' order", () => {
    expect(section.names).toEqual(["gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red"]);
    expect(section.cases.length).toBeGreaterThan(15);
  });

  it.each(section.timing)("$name ($repeat × $unit) within $max_ms ms", ({ unit, repeat, max_ms }) => {
    const body = unit.repeat(repeat);
    for (const read of [(text: string) => tokenizeInline(text, true), (text: string) => tokenizeInline(text)]) {
      read(body.slice(0, 200));
      const started = performance.now();
      read(body);
      expect(performance.now() - started).toBeLessThan(max_ms);
    }
  });

  it("a span's text in the one-line reading of a page's line", () => {
    expect(plainText("{red}x{/}")).toBe("{red}x{/}"); // messages keep it as text
  });
});

/**
 * 2026-11-16 (a hostile-server review): a body of many emphasis openers is read in linear time. `_a ` repeated took
 * seconds on every client before; the shared `timing` list holds each tokenizer to `max_ms`.
 */
describe("linear time (apps/shared/inline-format.json timing)", () => {
  const timing = (JSON.parse(readFileSync(new URL("../../shared/inline-format.json", import.meta.url), "utf8")) as { timing: Timing[] }).timing;
  // Snake_case and dunder chains: an underscore after a word character never opens emphasis, so none of them may make
  // the scan go back over the rest of the line (the opener's check runs after the match here, not in a lookbehind).
  const local: Timing[] = [
    { name: "a snake_case chain", unit: "a_", repeat: 10000, max_ms: 250 },
    { name: "dunder chains", unit: "a__", repeat: 7000, max_ms: 250 },
    { name: "a chain that ends in an emphasis", unit: "ab_", repeat: 6000, max_ms: 250 },
  ];
  const readers: Array<[string, (body: string) => unknown]> = [
    ["tokenizeInline", (body) => tokenizeInline(body)],
    ["tokenizeInline (canvas)", (body) => tokenizeInline(body, true)],
    ["tokenize", (body) => tokenize(body)],
    ["plainText", (body) => plainText(body)],
  ];

  it("has the shared cases", () => {
    expect(timing.length).toBeGreaterThanOrEqual(3);
  });

  it.each([...timing, ...local])("$name ($repeat × $unit) within $max_ms ms", ({ unit, repeat, max_ms }) => {
    const body = unit.repeat(repeat);
    for (const [name, read] of readers) {
      read(body.slice(0, 200)); // compiled and warm
      const started = performance.now();
      read(body);
      const ms = performance.now() - started;
      expect(ms, `${name}: ${ms.toFixed(0)} ms`).toBeLessThan(max_ms);
    }
  });
});

interface Timing {
  name: string;
  unit: string;
  repeat: number;
  max_ms: number;
}

/**
 * The tokenizer avoids lookbehinds (older WebKit); the server's rule is written with them. Over random lines of
 * letters, digits, CJK, underscores, spaces and punctuation (no other markup), both read the same italics and text.
 */
describe("the italic rule matches the server's (mentions.py)", () => {
  const SERVER_ITALIC = /(?<![\p{L}\p{N}_])_(?![\s　_])((?:[^\n\\_]|(?<=[\p{L}\p{N}])_)*?[^\s　_\\])_(?![\p{L}\p{N}_])/gu;
  function serverTokens(line: string): string[][] {
    const out: string[][] = [];
    const text = (value: string) => {
      if (!value) return;
      const last = out[out.length - 1];
      if (last?.[0] === "text") last[1] += value;
      else out.push(["text", value]);
    };
    let at = 0;
    for (const match of line.matchAll(SERVER_ITALIC)) {
      text(line.slice(at, match.index));
      out.push(["italic", match[1]!]);
      at = match.index + match[0].length;
    }
    text(line.slice(at));
    return out;
  }

  it("on 5,000 random lines", () => {
    const alphabet = ["a", "b", "1", "日", "_", "_", " ", ",", ".", "　"];
    let seed = 20261116;
    const next = () => (seed = (seed * 1103515245 + 12345) % 2 ** 31) / 2 ** 31;
    for (let i = 0; i < 5000; i++) {
      const line = Array.from({ length: Math.floor(next() * 14) }, () => alphabet[Math.floor(next() * alphabet.length)]).join("");
      expect(simple(tokenizeInline(line)), JSON.stringify(line)).toEqual(serverTokens(line));
    }
  });
});

/** M188: an emphasis piece as the shared file writes it. */
function piece(p: EmphasisPiece): string[] {
  switch (p.kind) {
    case "text":
      return ["text", p.text];
    case "mention":
      return ["mention", p.userId];
    case "mention_group":
      return ["mention_group", p.groupId];
    case "mention_all":
      return ["mention_all", p.target];
  }
}

describe("mentions in emphasis (apps/shared/inline-format.json emphasis_mentions, M188)", () => {
  it.each(vectors.emphasis_mentions)("pieces: $name", ({ text, pieces }) => {
    expect(emphasisPieces(text).map(piece)).toEqual(pieces);
  });

  it.each(vectors.emphasis_mentions)("bold, italic and strike hold the text whole: $name", ({ text }) => {
    expect(simple(tokenizeInline(`**${text}**`))).toEqual([["bold", text]]);
    expect(simple(tokenizeInline(`~~${text}~~`))).toEqual([["strike", text]]);
  });

  it("has the cases", () => {
    expect(vectors.emphasis_mentions.length).toBeGreaterThan(4);
  });
});
