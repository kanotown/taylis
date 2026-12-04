import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { dateLabel, dateReading, dateTitle, localValue, nextMonday, parseDateValue, reminderPresets, typedDate } from "../src/ui/dateMentions";
import { parseBlocks, type Token, tokenizeInline } from "../src/ui/markdown";
import { visibleText } from "../src/ui/canvasText";

// M233 (WIKI.md §34.24): the shared cases of date mentions (apps/shared/inline-format.json `date_mention`).
interface Vectors {
  date_mention: {
    cases: Array<{ name: string; line: string; canvas?: boolean; tokens: string[][]; reading?: string }>;
    labels: Array<{ name: string; value: string; now: string; zone: string; locale: string; text: string }>;
  };
}

const vectors = JSON.parse(readFileSync(new URL("../../shared/inline-format.json", import.meta.url), "utf8")) as Vectors;

function simple(tokens: Token[]): string[][] {
  return tokens.map((token) => {
    switch (token.kind) {
      case "link":
        return token.label ? ["link", token.url, token.label] : ["link", token.url];
      case "date":
        return ["date", token.value];
      case "mention":
        return ["mention", token.userId];
      case "mention_group":
        return ["mention_group", token.groupId];
      case "mention_all":
        return ["mention_all", token.target];
      default:
        return "text" in token ? [token.kind, token.text] : [token.kind];
    }
  });
}

describe("date mentions (apps/shared/inline-format.json date_mention)", () => {
  it.each(vectors.date_mention.cases)("tokens: $name", ({ line, canvas, tokens }) => {
    expect(simple(tokenizeInline(line, canvas ?? true))).toEqual(tokens);
  });

  it.each(vectors.date_mention.cases.filter((c) => c.reading !== undefined))("reading: $name", ({ line, reading }) => {
    // What plain text has of each chip: its reading (the other tokens as written).
    const read = simple(tokenizeInline(line, true))
      .map(([kind, value]) => (kind === "date" ? dateReading(value!) : kind === "mention" ? `<@${value}>` : kind === "code" ? `\`${value}\`` : value))
      .join("");
    expect(read).toBe(reading);
  });

  it.each(vectors.date_mention.labels)("label: $name", ({ value, now, zone, locale, text }) => {
    expect(dateLabel(value, new Date(now), zone, locale)).toBe(text);
  });

  it("has the cases", () => {
    expect(vectors.date_mention.cases.length).toBeGreaterThan(10);
    expect(vectors.date_mention.labels.length).toBeGreaterThan(20);
  });

  it("checks the value and words the whole date", () => {
    expect(parseDateValue("2026-02-30")).toBeNull();
    expect(parseDateValue("2028-02-29")).not.toBeNull();
    expect(dateTitle("2026-12-04T15:00+09:00", "Asia/Tokyo", "ja")).toBe("2026年12月4日（金）15:00");
    expect(dateTitle("2026-12-04", "Asia/Tokyo", "en")).toBe("Fri, Dec 4, 2026");
    expect(dateLabel("2026-02-30", new Date(), "Asia/Tokyo", "ja")).toBe("2026-02-30");
  });

  it("reads in every inline place of the canvas dialect, never in messages", () => {
    const blocks = parseBlocks("# 締切 <@date:2026-12-04>\n\n- [ ] 提出 <@date:2026-12-05>\n\n| a |\n| --- |\n| <@date:2026-12-06> |", { canvas: true });
    const found = JSON.stringify(blocks).match(/"kind":"date","value":"[^"]+"/g);
    expect(found).toEqual(['"kind":"date","value":"2026-12-04"', '"kind":"date","value":"2026-12-05"', '"kind":"date","value":"2026-12-06"']);
    expect(JSON.stringify(parseBlocks("<@date:2026-12-04>"))).not.toContain('"kind":"date"');
  });

  it("plain text of a page's line has the reading", () => {
    expect(visibleText(tokenizeInline("締切 **重要** <@date:2026-12-04T15:00+09:00>", true))).toBe("締切 重要 2026-12-04 15:00");
  });

  it("the @ menu's words: a typed date, next Monday, local values", () => {
    expect(typedDate("2026-12-04")).toBe("2026-12-04");
    expect(typedDate("2026-1-5")).toBe("2026-01-05");
    expect(typedDate("2026-02-30")).toBeNull();
    expect(typedDate("2026-12-04 15:00")).toMatch(/^2026-12-04T15:00[+-]\d{2}:\d{2}$/);
    expect(typedDate("12/4")).toBeNull();
    expect(localValue(new Date(2026, 11, 4, 9, 5), false)).toBe("2026-12-04");
    expect(nextMonday(new Date(2026, 11, 3, 10))).toEqual(new Date(2026, 11, 7)); // a Thursday
    expect(nextMonday(new Date(2026, 11, 7, 10))).toEqual(new Date(2026, 11, 14)); // a Monday: the next one
  });

  it("offers reminder times still ahead", () => {
    const now = new Date(2026, 11, 3, 10);
    expect(reminderPresets("2026-12-04", now).map((p) => p.key)).toEqual(["day"]); // the day before at 9:00 has passed
    expect(reminderPresets("2026-12-20", now).map((p) => p.key)).toEqual(["day", "dayBefore", "weekBefore"]);
    expect(reminderPresets("2026-12-04", now)[0]!.at).toEqual(new Date(2026, 11, 4, 9, 0));
    const timed = localValue(new Date(2026, 11, 3, 10, 30), true);
    expect(reminderPresets(timed, now).map((p) => p.key)).toEqual(["atTime", "min15"]);
    expect(reminderPresets("x", now)).toEqual([]);
  });
});
