/**
 * 2026-12-20 (the user: 「メッセージをコピーしようとしたとき、メッセージ右上に出る絵文字とかも選択・コピーされてしまう」): a
 * selection across message rows copied the rows' controls with the text. Every row keeps its hover bar in the page while it
 * is hidden (opacity 0), and its quick reactions are text; so are the reaction chips under a message. Controls like these
 * carry `data-no-copy` and `select-none`: Chrome and WebKit then leave them out of the selection's text (checked in both,
 * docs/MOBILE_UI.md §36). On a copy whose selection reaches one, this also puts both flavours on the clipboard without them:
 * the text from the browser's own serializer while they are out of the layout for that moment (so the lines break exactly
 * as the browser's copy would), the HTML from a copy of the selection without them.
 *
 * A selection that reaches no such control is left to the browser. So is a copy an editor already handled (it called
 * `preventDefault`, as the page and canvas editors do).
 */
export const NO_COPY_ATTR = "data-no-copy";
const NO_COPY = `[${NO_COPY_ATTR}]`;

/** The props that mark an element as a control left out of copies (spread them on the element). */
export const noCopy = { [NO_COPY_ATTR]: "" } as const;

/** The selection without its controls, or null when it reaches none (or there is no selection). */
export function selectionWithoutControls(selection: Selection | null, doc: Document = document): { text: string; html: string } | null {
  if (!selection || selection.isCollapsed || selection.rangeCount === 0) return null;
  const ranges = Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i));
  const reached = Array.from(doc.querySelectorAll<HTMLElement>(NO_COPY)).filter((control) => ranges.some((range) => range.intersectsNode(control)));
  if (reached.length === 0) return null;
  const saved = reached.map((control) => ({ control, value: control.style.getPropertyValue("display"), priority: control.style.getPropertyPriority("display") }));
  let text: string;
  try {
    for (const control of reached) control.style.setProperty("display", "none", "important");
    text = selection.toString();
  } finally {
    for (const { control, value, priority } of saved) {
      if (value) control.style.setProperty("display", value, priority);
      else control.style.removeProperty("display");
    }
  }
  const box = doc.createElement("div");
  for (const range of ranges) box.appendChild(range.cloneContents());
  box.querySelectorAll(NO_COPY).forEach((control) => control.remove());
  return { text, html: box.innerHTML };
}

/** Listens for copies on the whole page (once, at start-up); returns the way to stop. */
export function installCleanCopy(doc: Document = document): () => void {
  const onCopy = (event: ClipboardEvent) => {
    if (event.defaultPrevented || !event.clipboardData) return;
    const clean = selectionWithoutControls(doc.getSelection(), doc);
    if (!clean) return;
    event.clipboardData.setData("text/plain", clean.text);
    event.clipboardData.setData("text/html", clean.html);
    event.preventDefault();
  };
  doc.addEventListener("copy", onCopy);
  return () => doc.removeEventListener("copy", onCopy);
}
