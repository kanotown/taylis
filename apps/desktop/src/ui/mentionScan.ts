/**
 * Which `@name`s of a text are mentions (apps/shared/mention-encode.json), apart from mentions.ts so that the rich
 * composer's conversions (richMarkdown.ts, also in the phones' editor bundle) need nothing else.
 */

// After anything but an ASCII handle character, @ or <: 「まとめます。@kano」 is a mention, a@b.jp and <@uuid> are not.
// M189: also after the `_` that opens italic (「_@kano 確認_」; not after a letter or digit, as italic: 「確認_@kano」 is not).
const HANDLE = /(^|[^A-Za-z0-9._@<-])(_*)@([A-Za-z0-9._-]+)/g;
const WORD = /^[\p{L}\p{N}]$/u;

/** A mention found in text: `@name` from `start` (the `@`) to `end` (exclusive), `name` as written. */
export interface MentionRange {
  start: number;
  end: number;
  name: string;
}

/**
 * The `@name`s of `text` that are someone's (`known` gets the name lower-cased), as encodeMentions reads them
 * (apps/shared/mention-encode.json). M189: the longest known name wins, so a `.`, `_` or `-` that ends the handle but is
 * no one's (「@kano.」 ending a sentence, 「_確認 @kano_」 closing italic) is left after it.
 */
export function findMentions(text: string, known: (lower: string) => boolean): MentionRange[] {
  const found: MentionRange[] = [];
  for (const match of text.matchAll(HANDLE)) {
    const [, lead = "", opens = "", name = ""] = match;
    if (opens && WORD.test(lead)) continue;
    const at = match.index + lead.length + opens.length;
    for (let end = name.length; end > 0; end--) {
      if (known(name.slice(0, end).toLowerCase())) {
        found.push({ start: at, end: at + 1 + end, name: name.slice(0, end) });
        break;
      }
      if (!"._-".includes(name[end - 1]!)) break;
    }
  }
  return found;
}
