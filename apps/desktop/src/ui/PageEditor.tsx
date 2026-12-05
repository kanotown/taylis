/**
 * M150 (WIKI.md §22.6, §27): the 見たまま (WYSIWYG) editor of a Docs page on Desktop / Web. Loaded lazily
 * (DocPage.tsx): TipTap and this file are their own chunk. The body stays Markdown: the editor reads it with
 * ui/pageMarkdown.ts and, once typing pauses (and on leaving, ⌘S, switching to Markdown, the window hiding), writes it
 * back and hands it to the same save loop as the Markdown editor (sync/canvasSave.ts: autosave, the server's merge,
 * versions, conflicts). Untouched blocks are written back as they were read, so opening and closing a page never
 * changes a byte; a merged body coming back replaces only the blocks it changed (ui/pageEditorDoc.ts). IME: the editor
 * takes no merged body while a composition is open or while an edit waits to be written (the loop keeps it for the
 * next save, which the server merges again).
 *
 * Like the Markdown editor: the `/` menu (anywhere in a line), `[[` page links (`![[` embeds a database), `@` mentions,
 * images pasted, dropped or picked (uploaded, then a block), tables through the table dialog. Markdown typed converts
 * (`# `, `- `, `1. `, `[] `, `> `, ``` ``` ```, `---`, `$$ `, `**x**`…); pasted text is read as Markdown, pasted HTML keeps
 * headings, lists, quotes, code and the marks.
 *
 * M151 (WIKI.md §28): a ⋮⋮ handle and a ＋ beside the block under the pointer (drag to move it, click for its menu:
 * turn into, duplicate, move, delete; ＋ opens the `/` menu on a new line under it), ⌘⇧↑ / ⌘⇧↓ (ui/pageEditorBlocks.ts);
 * table cells edited in place with the table's tools above it (ui/pageEditorTable.ts); HTML from Notion, Word and
 * Google Docs made into callouts, toggles, tables, list lines and checklists (ui/pagePaste.ts).
 *
 * M154 (WIKI.md §30.1): Esc selects the block (ui/pageEditorSelection.ts: the arrows, Shift, ⌘A, Enter, Delete, ⌘D,
 * the clipboard; ⌘V pastes after the blocks), Shift and the handle extend the selection, the handle's menu has 「選択」;
 * Enter in the title puts the caret at the start of the body (`focusStart`), ↑ on the body's first line goes back
 * (`onTitle`).
 *
 * M155 (WIKI.md §30.2): a toolbar floats over a text selection (ui/pageEditorToolbar.tsx: the marks, inline math, the
 * link box, 「変換 ▾」); ⌘/ opens the 「変換」 list for the caret's block or the selected blocks; the `/` menu has icons,
 * a line of help, sections and 「最近使ったもの」 (this device's localStorage); `@` offers pages after the people.
 *
 * M153a (WIKI.md §30.3): the app around the editor is a PageEditorEnv (ui/pageEditorEnv.tsx: the people, the custom
 * emoji, what the atoms draw, uploads, errors) and the save loop a PageEditorSink, so the same editor is bundled for
 * the phones' WebView (src/mobileEditor/) without the controller, the store or the API client. The handle gained
 * `focus`, `blur`, `insertImage` and `command` for the native bridge; the formatting row can sit at the bottom of the
 * screen, above the keyboard (`env.toolbar`).
 *
 * M226 (WIKI.md §34.11): page comments (`comments`, Desktop / Web only): the open threads' words marked as decorations
 * (ui/pageEditorComments.ts: never in the document, so never in the body), a click on one opens its thread; 「コメント」
 * on the floating toolbar and ⌘⇧M hand the selection (or the caret's block) to the page as a new thread's anchor.
 *
 * M228 (WIKI.md §34.19): the other editors' carets (`carets`, Desktop / Web only) — thin carets with their names, drawn
 * as widget decorations (ui/pageEditorCarets.ts: never in the document); mine goes to them while this editor has the
 * focus, at most every 300 ms (null when it loses it).
 */
import { Editor, type JSONContent } from "@tiptap/core";
import type { Node as PMNode } from "@tiptap/pm/model";
import { Selection, TextSelection } from "@tiptap/pm/state";
import { AlignCenter, AlignLeft, AlignRight, ArrowDown, ArrowUp, AtSign, Baseline, BetweenHorizontalEnd, Bookmark, CalendarDays, BetweenHorizontalStart, BetweenVerticalEnd, BetweenVerticalStart, Columns3, Rows3, Bold, Code, Copy, GripVertical, Heading1, Heading2, Heading3, Heading4, Highlighter, ImagePlus, Italic, Link as LinkIcon, List, ListChecks, ListOrdered, Loader2, Minus, Pencil, Plus, BoxSelect, Strikethrough, Table as TableIcon, TextQuote, Trash2 } from "lucide-react";
import { Fragment, type MouseEvent as ReactMouseEvent, type MutableRefObject, type ReactNode, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";

import type { PageRef } from "../api/types";
import { ATTACHMENT_MAX_BYTES, forEachPicked, isPickBusy, refusePicked, takePicked } from "../platform/pickedFiles";
import { withUploadNames } from "../platform/uploadNames";
import { isImeKeyEvent } from "./ime";
import type { DocEditorLinks } from "./CanvasEditor";
import { parseTable, sameTable, serializeTable, type Table } from "./canvasTable";
import { CanvasTableDialog } from "./CanvasTableDialog";
import { attachmentRefs, MAX_CANVAS_IMAGES } from "./canvasText";
import { readSlashRecents, rememberSlashKey, type SlashKey, slashSections } from "./docEditor";
import { emojiByShortcode } from "./emoji";
import { embedFor, providerName } from "./embeds";
import { CALLOUT_TONES, type CalloutTone, loneUrl, type TextColor } from "./markdown";
import { loadKatex, mathFits, MathView } from "./MathView";
import { encodeMentions, type MentionCandidate, mentionCandidates, mentionQuery, mentionsToNames } from "./mentions";
import { OverflowToolbar, type ToolbarTool } from "./OverflowToolbar";
import type { EditorCommand, PageEditorEnv, PageEditorSink } from "./pageEditorEnv";
import { cellPlace, editTable, type TableEdit } from "./pageEditorTable";
import { blockPosAt, type BlockUnit, canPlace, deleteUnit, duplicateUnit, lineAfter, moveUnit, stepBlocks, unitAt } from "./pageEditorBlocks";
import { applyMerge, caretLine, createPageDocument, placeCaretAtLine } from "./pageEditorDoc";
import { EditorToc, ImageBlock } from "./pageEditorAtoms";
import { editorMarkdown, type ImageAttrs, markdownSlice, pageExtensions, type PageEditorHost, PortalRegistry, sliceMarkdown, SourceMap, untied } from "./pageEditorSchema";
import { BlockSelection, clearedSelection, extendTo, pasteAfterBlocks } from "./pageEditorSelection";
import type { CommentMark, NewAnchor } from "./commentAnchors";
import { commentsKey, commentsPlugin, type LeafText, selectionAnchor, setCommentMarks } from "./pageEditorComments";
import { caretsKey, caretsPlugin, type PageCaretMark, setRemoteCarets, storedCaretAt } from "./pageEditorCarets";
import type { CanvasCaret } from "../sync/types";
import { applyColor, ColorMenu, containerDepthAt, kindOf, mathSelectable, selectionColors, SelectionToolbar, setKind, slashIcon, stepMenuFocus, toolbarState, type ToolbarPlace, turnBlocks, TurnIntoList, type TurnKey, turnOptions, turnRange, wrapMath } from "./pageEditorToolbar";
import { pageHtmlFromPaste } from "./pagePaste";
import { cn, modKey } from "./primitives";
import { type PickedColor, recentColor, rememberColor } from "./textColors";
import { getLocale, type MessageKey, t } from "../i18n";
import { DateChipLabel, DateChipPanel, type DateReminders } from "./DateChip";
import { dateTitle, localValue, localZone, nextMonday, typedDate } from "./dateMentions";

/** How long typing pauses before the document is written to Markdown (the save loop then waits its own 2 s). */
export const WRITE_DELAY_MS = 300;

/** M226: the page's comments in the editor (absent: none, as in the phones' bundle). */
export interface PageEditorComments {
  /** The open threads' words to mark (the server's lines of the body). */
  marks: readonly CommentMark[];
  /** The thread shown in the panel (its mark stronger). */
  active: string | null;
  /** 「コメント」 / ⌘⇧M: the selection (or the caret's block) as a new thread's anchor. */
  onComment(anchor: NewAnchor): void;
  /** A click on a mark. */
  onOpen(threadId: string): void;
}

/** M228: the other editors' carets on the page, and where mine is (absent: none, as in the phones' bundle). */
export interface PageEditorCarets {
  marks: readonly PageCaretMark[];
  /** My caret (stored terms) while the editor has the focus; null when it lost it. */
  onCaret(caret: CanvasCaret | null): void;
}

/** M228: a moved caret is said at most this often (the last position always). */
export const CARET_SEND_MS = 300;

/** What the page asks of the editor (switching to Markdown: the text written now, the caret's line; Enter in the title). */
export interface PageEditorHandle {
  commit(): void;
  caretLine(): number;
  /** M154: the caret at the start of the body (the first text in it; the body always has a line). */
  focusStart(): void;
  /** M153a (the native bridge): the keyboard's focus into and out of the body. */
  focus(): void;
  blur(): void;
  /** M153a: an image native uploaded, as a block at the caret (the `/` menu's image). */
  insertImage(attachmentId: string, alt: string): void;
  /** M153a: a native toolbar's button; false when the name is not one of the editor's. */
  command(name: EditorCommand): boolean;
  /** M153a: the caret scrolled clear of the keyboard (after the viewport changed). */
  revealCaret(): void;
}

type Menu =
  | { kind: "slash"; from: number; to: number; query: string }
  | { kind: "link"; from: number; to: number; query: string; embed: boolean }
  | { kind: "mention"; from: number; to: number; query: string };

/**
 * M155: a row of the `@` menu — a person or group, or (after them) a page. M233: dates first (today, tomorrow, next
 * Monday, 「日付を選ぶ…」, or the date typed after `@`).
 */
type MentionRow = { kind: "mention"; candidate: MentionCandidate } | { kind: "page"; page: PageRef } | { kind: "date"; key: DateRowKey; value: string };

/** M155: the 「変換」 list open: where, for which blocks, the text selection it keeps (null: the caret goes to the end). */
interface TurnMenu {
  rect: DOMRect;
  range: { from: number; to: number };
  keep: { from: number; to: number } | null;
  current: TurnKey | null;
  canWrap: boolean;
}

const SLASH_AT = /(?:^|\s)\/([^\s/]{0,20})$/u;
const LINK_AT = /(!?)\[\[([^[\]\n]{0,80})$/;

export default function PageEditor({ env, saver, links, initialLine = null, handle, onTitle, comments, carets, className }: {
  env: PageEditorEnv;
  saver: PageEditorSink;
  links: DocEditorLinks;
  /** The body line to put the caret on (coming from the Markdown editor); null: the start. */
  initialLine?: number | null;
  handle?: MutableRefObject<PageEditorHandle | null>;
  /** M154: ↑ on the body's first line (← at its very start): the page puts the caret at the end of its title. */
  onTitle?: () => void;
  /** M226: the page's comments (marks, 「コメント」); absent: none. */
  comments?: PageEditorComments;
  /** M228: the other editors' carets, and mine to them; absent: none. */
  carets?: PageEditorCarets;
  className?: string;
}) {
  const hostElement = useRef<HTMLDivElement>(null);
  const editorRef = useRef<Editor | null>(null);
  const sources = useRef(new SourceMap()).current;
  const portals = useRef(new PortalRegistry()).current;
  const emitted = useRef(saver.text);
  const pending = useRef(false);
  const refused = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [menu, setMenu] = useState<Menu | null>(null);
  const [selected, setSelected] = useState(0);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(0);
  const [tableEdit, setTableEdit] = useState<{ table: Table; isNew: boolean; pos: number | null } | null>(null);
  const [iconPick, setIconPick] = useState<{ pos: number; rect: DOMRect } | null>(null);
  const [linkEdit, setLinkEdit] = useState<{ href: string; rect: DOMRect } | null>(null);
  const [mathEdit, setMathEdit] = useState<{ pos: number; tex: string; rect: DOMRect } | null>(null);
  /** M233: a date chip's panel open (its position, its value, under it). */
  const [dateEdit, setDateEdit] = useState<{ pos: number; value: string; rect: DOMRect } | null>(null);
  // M156: the choice under a URL just pasted as a bookmark (「ブックマーク」 / 「リンク」); gone with the next change.
  const [pasteChoice, setPasteChoice] = useState<{ pos: number; url: string; rect: DOMRect } | null>(null);
  // M223: the `/` 「埋め込み」 URL box (at the caret), and what the file picker is for (its `accept`).
  const [embedAsk, setEmbedAsk] = useState<DOMRect | null>(null);
  const [fileAccept, setFileAccept] = useState("");
  const filePicker = useRef<HTMLInputElement>(null);
  // M155: the toolbar over a text selection (gone while the pointer selects, during a composition, after Esc until the
  // selection changes), the 「変換」 list, the `/` menu's recents.
  const [bubble, setBubble] = useState<{ place: ToolbarPlace; marks: { bold: boolean; italic: boolean; strike: boolean; highlight: boolean; code: boolean; color: TextColor | null }; mathEnabled: boolean } | null>(null);
  const bubbleDismissed = useRef<string | null>(null);
  const pointerDown = useRef(false);
  const [turnMenu, setTurnMenu] = useState<TurnMenu | null>(null);
  // M230: the colour menu (the toolbar's 「A ▾」, the formatting row's 「文字の色」) and its selection's colours.
  const [colorMenu, setColorMenu] = useState<{ rect: DOMRect; text: TextColor | null; background: TextColor | null } | null>(null);
  const [recents, setRecents] = useState<SlashKey[]>(() => readSlashRecents());
  // M151: the ⋮⋮ handle of the block under the pointer, a drag in progress, the handle's menu.
  const wrapper = useRef<HTMLDivElement>(null);
  const [hovered, setHovered] = useState<{ pos: number; top: number; left: number } | null>(null);
  const [dropLine, setDropLine] = useState<{ top: number; left: number; width: number } | null>(null);
  const [blockMenu, setBlockMenu] = useState<{ pos: number; rect: DOMRect } | null>(null);
  const dragging = useRef(false);
  // M151: the table the caret is in and the caret's column (its tools above it; typing in it draws nothing more).
  const [tableAt, setTableAt] = useState<{ pos: number; col: number; align: unknown } | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  useSyncExternalStore((listener) => portals.subscribe(listener), () => portals.version);
  useSyncExternalStore((listener) => saver.subscribe(listener), () => saver.textRevision);
  // M153a: the people, pages and emoji the app offers (on a phone they arrive after the body).
  useSyncExternalStore((listener) => env.subscribe(listener), () => env.version());

  const isEmoji = (name: string) => !!emojiByShortcode(name) || env.isCustomEmoji(name);

  /** The document written as Markdown and handed to the save loop (nothing when it is what the loop holds). */
  const commit = () => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    const editor = editorRef.current;
    if (!editor || !pending.current) return;
    pending.current = false;
    const markdown = editorMarkdown(editor.state.doc, sources).text;
    if (markdown !== emitted.current) {
      emitted.current = markdown;
      saver.edit(markdown);
    } else if (refused.current) saver.compositionEnded(); // a merge waited for nothing: read it now
    refused.current = false;
  };
  const commitRef = useRef(commit);
  commitRef.current = commit;

  /** The editor (M156: what `[[toc]]` reads its headings from). */
  const currentEditor = useRef(() => editorRef.current).current;
  // The page around the nodes (portals, dialogs); read through a ref so the editor is built once.
  const live = useRef({ env, links, onTitle, comments, carets });
  live.current = { env, links, onTitle, comments, carets };
  // M228: my caret to the others, once CARET_SEND_MS is up after it moved (a burst of keys makes one frame).
  const caretTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sayCaret = useRef(() => {});
  sayCaret.current = () => {
    if (caretTimer.current || !live.current.carets) return;
    caretTimer.current = setTimeout(() => {
      caretTimer.current = null;
      const editor = editorRef.current;
      if (!editor || editor.isDestroyed || !editor.view.hasFocus()) return;
      live.current.carets?.onCaret(storedCaretAt(editor.state.doc, sources, editor.state.selection.head));
    }, CARET_SEND_MS);
  };
  const host = useMemo<PageEditorHost>(() => ({
    portals,
    sources,
    render: {
      pageLink: (id, label) => live.current.env.render.pageLink(id, label),
      emoji: (md) => live.current.env.render.emoji(md),
      image: (attachmentId, alt, layout) => live.current.env.render.image(attachmentId, alt, layout),
      embed: (pageId, viewId, setView) => live.current.env.render.embed(pageId, viewId, live.current.env.readOnly() ? undefined : setView),
      bookmark: (url) => live.current.env.render.bookmark(url),
      file: (attachmentId, name) => live.current.env.render.file(attachmentId, name),
      inlineMath: (tex) => <InlineMathView tex={tex} />,
      // M233: the chip's words (the reader's day, zone and language) and a bell when I have a reminder on it.
      date: (value) => <DateChipLabel value={value} reminders={live.current.env.dateReminders ?? null} />,
      math: (tex) => (tex.trim() ? <MathView tex={tex.trim()} display /> : <span className="text-xs text-muted">{t("docs.wysiwyg.mathEmpty")}</span>),
      calloutIcon: (icon) => live.current.env.render.calloutIcon(icon),
    },
    // M156: an image with its caption field, handles and alignment; `[[toc]]` of the document as it is edited.
    imageBlock: (attrs, getPos) => (
      <ImageBlock
        attrs={attrs}
        editable={!live.current.env.readOnly()}
        image={(layout) => live.current.env.render.image(attrs.attachmentId, attrs.alt, layout)}
        onChange={(next) => updateImage(getPos, next)}
        onDone={() => caretAfter(getPos)}
      />
    ),
    toc: () => <EditorToc editor={currentEditor} />,
    setEmbedView: (getPos, viewId) => setEmbedView(getPos, viewId),
    copyText: (text) => live.current.env.copyText(text),
    mentionLabel: (md) => {
      const people = live.current.env.people();
      return mentionsToNames(md, people.users, people.groups);
    },
    isEmoji: (name) => !!emojiByShortcode(name) || live.current.env.isCustomEmoji(name),
    pickIcon: (pos, anchor) => setIconPick({ pos, rect: anchor.getBoundingClientRect() }),
    editMath: (pos) => openMath(pos),
    editDate: (pos) => openDate(pos),
    save: () => {
      commitRef.current();
      void saver.flush();
    },
    link: () => openLink(),
    focusTitle: () => live.current.onTitle?.(),
    turnMenu: () => openTurnMenu(),
    text: {
      placeholder: t("docs.wysiwyg.placeholder"),
      editTable: t("docs.wysiwyg.editTable"),
      raw: t("docs.wysiwyg.raw"),
      toggleOpen: t("docs.wysiwyg.toggleOpen"),
      toggleClose: t("docs.wysiwyg.toggleClose"),
      checkbox: t("tasks.dialog.complete"),
      changeIcon: t("docs.wysiwyg.changeIcon"),
      untitledToggle: t("docs.wysiwyg.toggleTitle"),
      codeLanguage: t("docs.code.language"),
      plainText: t("docs.code.plainText"),
      copyCode: t("docs.code.copy"),
      copied: t("docs.code.copied"),
      wrapCode: t("docs.code.wrap"),
    },
    editable: () => !live.current.env.readOnly(),
    // Built once; the latest page is read through `live`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), []);
  /** M226: what an inline atom reads as in a comment's quote (a mention as its @name, a page link as its title). */
  const leafText = useRef<LeafText>((node) => (node.type.name === "mention" ? host.mentionLabel(String(node.attrs.md ?? "")) : node.type.name === "pageLink" ? String(node.attrs.label ?? "") : "")).current;

  useLayoutEffect(() => {
    const element = hostElement.current;
    if (!element) return;
    const started = performance.now();
    const editor = new Editor({
      element,
      extensions: pageExtensions(host),
      content: createPageDocument(saver.text, isEmoji) as JSONContent,
      editable: !env.readOnly(),
      editorProps: {
        attributes: { "aria-label": t("docs.wysiwyg.body"), "aria-multiline": "true", role: "textbox", class: "body page-editor", spellcheck: "false" },
        // The caret is kept clear of the window's edges (the sticky toolbar above, the menus below).
        scrollThreshold: { top: 60, bottom: 120, left: 0, right: 0 },
        scrollMargin: { top: 60, bottom: 120, left: 0, right: 0 },
        handleKeyDown: (view, event) => keyDown(event, view.composing),
        handlePaste: (view, event, slice) => {
          const files = Array.from(event.clipboardData?.files ?? []);
          // M154: on a block selection the clipboard's blocks go after the selected ones.
          if (files.length === 0 && pasteAfterBlocks(view, slice)) return true;
          if (files.length === 0 && view.state.selection.$from.parent.type.name === "tableCell") {
            // M151: a cell holds one line: what is pasted, its lines joined.
            const text = (event.clipboardData?.getData("text/plain") ?? "").replace(/\s*\r?\n\s*/g, " ").trim();
            const slice = markdownSlice(editorRef.current!, text, isEmoji);
            view.dispatch((slice.openStart > 0 && slice.content.childCount === 1 ? view.state.tr.replaceSelection(slice) : view.state.tr.insertText(text)).scrollIntoView());
            return true;
          }
          // M156: a URL alone on an empty line is a bookmark (with 「ブックマーク / リンク」 under it).
          if (files.length === 0 && pasteUrl(event.clipboardData?.getData("text/plain") ?? "")) return true;
          if (files.length === 0) return false;
          void insertDropped(files);
          return true;
        },
        handleDrop: (_view, event) => {
          const files = Array.from(event.dataTransfer?.files ?? []);
          if (files.length === 0) return false;
          event.preventDefault();
          void insertDropped(files);
          return true;
        },
        // Text pasted is read as page Markdown (blocks, marks, links); the editor's own copies keep their HTML.
        clipboardTextParser: (text) => markdownSlice(editorRef.current!, text, isEmoji),
        // What a copy puts on the clipboard as text: the Markdown of what was selected (whole untouched blocks as read).
        clipboardTextSerializer: (slice) => sliceMarkdown(editorRef.current!, slice, sources),
        // M151: Notion, Word, Google Docs and web pages: callouts, toggles, tables, lists, checkboxes (ui/pagePaste.ts).
        transformPastedHTML: (html) => pageHtmlFromPaste(html, containerDepth(editorRef.current)),
        handleDOMEvents: {
          compositionend: () => {
            saver.compositionEnded();
            return false;
          },
          // M155: the toolbar waits for the pointer to finish selecting (document mouseup below) and for a composition to end.
          mousedown: () => {
            pointerDown.current = true;
            setBubble(null);
            return false;
          },
          compositionstart: () => {
            setBubble(null);
            return false;
          },
          focus: () => {
            if (editorRef.current) findBubble(editorRef.current);
            sayCaret.current(); // M228: back on the others' screens
            return false;
          },
          blur: (view, event) => {
            // M154: a block selection ends with the focus (a click elsewhere, the title); the caret goes to its first block.
            if (view.state.selection instanceof BlockSelection) view.dispatch(view.state.tr.setSelection(clearedSelection(view.state)));
            // M155: the toolbar goes with the focus, unless the focus went into it or into one of the editor's boxes.
            const to = (event as FocusEvent).relatedTarget;
            if (!(to instanceof Element) || !to.closest("[data-selection-toolbar], [data-pe-popover]")) setBubble(null);
            commitRef.current();
            void saver.flush();
            // M228: my caret goes from the others' screens with the focus (the editor stays open: still 「編集中」).
            if (caretTimer.current) clearTimeout(caretTimer.current);
            caretTimer.current = null;
            live.current.carets?.onCaret(null);
            return false;
          },
        },
      },
      onUpdate: ({ transaction }) => {
        if (transaction.getMeta("pageMerge")) return;
        pending.current = true;
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => commitRef.current(), WRITE_DELAY_MS);
      },
      onTransaction: ({ editor: current, transaction }) => {
        // M226: new comment marks change nothing the menus, the toolbar or the handle look at (and must not bring back
        // a toolbar the focus left behind). M228: nor do the others' carets.
        if (transaction.getMeta(commentsKey) !== undefined || transaction.getMeta(caretsKey) !== undefined) return;
        if ((transaction.selectionSet || transaction.docChanged) && current.view.hasFocus()) sayCaret.current();
        findMenu(current);
        findBubble(current);
        live.current.env.onSelection?.(current);
        // The block handle goes with any change (typing, a move); the pointer brings it back. M156: so does the choice
        // under a pasted URL.
        if (transaction.docChanged) {
          setHovered(null);
          setPasteChoice(null);
        }
        const place = cellPlace(current.state);
        const align: unknown = place?.table.child(0).maybeChild(place.col)?.attrs.align ?? null;
        setTableAt((was) => (!place ? null : was?.pos === place.tablePos && was.col === place.col && was.align === align ? was : { pos: place.tablePos, col: place.col, align }));
      },
    });
    sources.add(editor.state.doc);
    editorRef.current = editor;
    // M226: comment marks (decorations only; empty until the page gives some).
    editor.registerPlugin(commentsPlugin((threadId) => live.current.comments?.onOpen(threadId)));
    // M228: the other editors' carets (decorations only; empty until the page gives some).
    editor.registerPlugin(caretsPlugin());
    if (initialLine !== null && initialLine > 0) placeCaretAtLine(editor, sources, initialLine);
    // M153a: a phone's keyboard comes when native asks (`focus`), not with the page.
    if (env.autoFocus !== false) editor.commands.focus(initialLine !== null && initialLine > 0 ? undefined : "start");
    env.onSelection?.(editor);
    element.setAttribute("data-open-ms", String(Math.round(performance.now() - started)));
    if (handle) {
      handle.current = {
        commit: () => commitRef.current(),
        caretLine: () => caretLine(editor, sources),
        focusStart: () => {
          const { doc } = editor.state;
          const first = Selection.findFrom(doc.resolve(0), 1, true) ?? Selection.atStart(doc);
          editor.view.dispatch(editor.state.tr.setSelection(first).scrollIntoView());
          editor.commands.focus();
        },
        // M153b: the caret stays where it was (`load.caretLine`, the last tap). TipTap's focus() focuses the DOM first on
        // a phone and reads the selection back on the next frame, by when Android's WebView has put its caret at the start.
        focus: () => {
          const { view } = editor;
          if (view.hasFocus()) return;
          const kept = editor.state.selection;
          view.focus(); // ProseMirror: the DOM focused with its observer paused, then its selection written to the DOM
          view.dispatch(view.state.tr.setSelection(kept).scrollIntoView());
          // Should the WebView still have moved the caret to the start as it took the focus: back where it was.
          requestAnimationFrame(() => {
            const now = view.state.selection;
            if (editor.isDestroyed || view.state.doc !== kept.$anchor.doc || now.eq(kept) || now.from > Selection.atStart(view.state.doc).from) return;
            view.dispatch(view.state.tr.setSelection(kept).scrollIntoView());
          });
        },
        blur: () => editor.view.dom.blur(),
        insertImage: (attachmentId, alt) => putBlockRef.current({ type: "image", attrs: { attachmentId, alt } }),
        command: (name) => commandRef.current(name),
        revealCaret: () => editor.commands.scrollIntoView(),
      };
    }
    // The loop must not put a merged body in while a composition is open or an edit waits to be written.
    saver.canReplace = () => {
      const ok = !editor.view.composing && !pending.current;
      if (!ok) refused.current = true;
      return ok;
    };
    const onHide = () => {
      if (document.visibilityState !== "hidden") return;
      commitRef.current();
      void saver.flush();
    };
    // M155: the pointer finished selecting (wherever it was let go): the toolbar for what it selected.
    const onUp = () => {
      if (!pointerDown.current) return;
      pointerDown.current = false;
      findBubble(editor);
    };
    document.addEventListener("visibilitychange", onHide);
    document.addEventListener("mouseup", onUp);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      document.removeEventListener("mouseup", onUp);
      commitRef.current();
      saver.canReplace = () => true;
      if (handle) handle.current = null;
      editorRef.current = null;
      editor.destroy();
    };
    // Built once per page (DocPage keys it by the page); the body is followed below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // M226: the marks follow the page's threads (and which one is open); typing maps them in between.
  const commentMarks = comments?.marks;
  const activeThread = comments?.active ?? null;
  useEffect(() => {
    const editor = editorRef.current;
    if (editor) setCommentMarks(editor, sources, commentMarks ?? [], activeThread, leafText);
  }, [commentMarks, activeThread, sources, leafText]);

  // M228: the others' carets follow their frames; typing and merges map them in between.
  const caretMarks = carets?.marks;
  useEffect(() => {
    const editor = editorRef.current;
    if (editor && !editor.isDestroyed) setRemoteCarets(editor.view, sources, caretMarks ?? []);
  }, [caretMarks, sources]);
  useEffect(
    () => () => {
      if (caretTimer.current) clearTimeout(caretTimer.current);
    },
    [],
  );

  // The loop replaced the body (a merge, someone else's version, a tick elsewhere): only the blocks it changed.
  useEffect(() => {
    const editor = editorRef.current;
    if (!editor || saver.text === emitted.current) return;
    emitted.current = saver.text;
    applyMerge(editor, sources, saver.text, isEmoji);
  }, [saver.textRevision]); // eslint-disable-line react-hooks/exhaustive-deps

  // --- the menus (`/`, `[[`, `@`) -----------------------------------------------------------------------------------------

  function findMenu(editor: Editor) {
    const { selection } = editor.state;
    const { $from } = selection;
    if (!selection.empty || !$from.parent.isTextblock || $from.parent.type.spec.code || editor.isActive("code")) {
      setMenu(null);
      return;
    }
    const before = $from.parent.textBetween(0, $from.parentOffset, "\n", "￼");
    const inCell = $from.parent.type.name === "tableCell";
    const link = LINK_AT.exec(before);
    if (link) {
      const length = link[0].length;
      setMenu({ kind: "link", from: $from.pos - length, to: $from.pos, query: link[2] ?? "", embed: link[1] === "!" && !!links.lookupDatabases && !inCell });
      return;
    }
    // A table's cell holds a line: no blocks there.
    const slash = inCell ? null : SLASH_AT.exec(before);
    if (slash) {
      const length = (slash[1] ?? "").length + 1;
      setMenu({ kind: "slash", from: $from.pos - length, to: $from.pos, query: slash[1] ?? "" });
      return;
    }
    const mention = mentionQuery(before, before.length);
    if (mention) {
      setMenu({ kind: "mention", from: $from.pos - (before.length - mention.start), to: $from.pos, query: mention.query });
      return;
    }
    setMenu(null);
  }

  const menuKey = menu ? `${menu.kind}:${menu.from}:${menu.query}` : null;
  const [linkResults, setLinkResults] = useState<{ key: string; pages: PageRef[] } | null>(null);
  useEffect(() => {
    // The pages `[[` links (databases for `![[`); M155: `@` looks them up too (shown after the people).
    if (!menu || (menu.kind !== "link" && menu.kind !== "mention") || dismissed === menuKey) return;
    const key = menuKey!;
    const query = menu.query.trim();
    // M153a: a phone's native side may have more people for this query.
    if (menu.kind === "mention") env.onMentionQuery?.(query);
    const timer = setTimeout(() => {
      void (menu.kind === "link" && menu.embed && links.lookupDatabases ? links.lookupDatabases(query) : links.lookup(query)).then((pages) => setLinkResults({ key, pages }), () => setLinkResults({ key, pages: [] }));
    }, 120);
    return () => clearTimeout(timer);
  }, [menuKey]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => setSelected(0), [menuKey]);

  const open = !!menu && dismissed !== menuKey;
  const depth = containerDepth(editorRef.current);
  // M155: the `/` menu in sections (「最近使ったもの」 first); its rows flat for the keys. M153a: what the app around the
  // editor cannot do (a child page, a database, an embed on a phone) is not offered.
  const sections = open && menu.kind === "slash" ? slashSections(menu.query, recents, (item) => slashAvailable(item.key, depth)) : [];
  const slashList = sections.flatMap((section) => section.items);
  const pageList = open && menu.kind === "link" && linkResults?.key === menuKey ? linkResults.pages : [];
  // M155: `@` offers pages after the people and groups (three of the pages `[[` finds).
  const people = env.people();
  // M233: the dates first with nothing typed (or a date typed), else after the people (Enter keeps picking the person).
  const dates = open && menu.kind === "mention" ? dateRows(menu.query, new Date()) : [];
  const datesFirst = open && menu.kind === "mention" && (menu.query.trim() === "" || dates[0]?.key === "typed");
  const personRows: MentionRow[] = open && menu.kind === "mention"
    ? mentionCandidates(menu.query, [...people.users.values()], [...people.groups.values()], 8, people.aiBotIds, { me: people.me }).filter((c) => c.kind !== "all").map((candidate): MentionRow => ({ kind: "mention", candidate }))
    : [];
  const mentionList: MentionRow[] = open && menu.kind === "mention"
    ? [
        ...(datesFirst ? [...dates, ...personRows] : [...personRows, ...dates]),
        ...(linkResults?.key === menuKey ? linkResults.pages.slice(0, 3) : []).map((page): MentionRow => ({ kind: "page", page })),
      ]
    : [];
  const listLength = slashList.length || pageList.length || mentionList.length;
  const active = Math.min(selected, Math.max(listLength - 1, 0));
  const state = useRef({ listLength, active, slashList, pageList, mentionList, menu, menuKey, bubble });
  state.current = { listLength, active, slashList, pageList, mentionList, menu, menuKey, bubble };
  // A long menu: the active row kept in view.
  const menuList = useRef<HTMLUListElement>(null);
  useEffect(() => {
    const row = menuList.current?.querySelector<HTMLElement>('[aria-selected="true"]');
    row?.scrollIntoView?.({ block: "nearest" });
  }, [active, menuKey]);

  /** A key before the editor's own handling; true when a menu took it. Never during an IME composition. */
  /** M226: 「コメント」 (the toolbar, ⌘⇧M): the selection, or the caret's block, to the page as a new thread. */
  function commentOnSelection(): boolean {
    const editor = editorRef.current;
    const target = live.current.comments;
    if (!editor || !target) return false;
    const anchor = selectionAnchor(editor, sources, leafText);
    if (!anchor) return false;
    setBubble(null);
    target.onComment(anchor);
    return true;
  }

  function keyDown(event: KeyboardEvent, composing: boolean): boolean {
    if (composing || isImeKeyEvent(event)) return false;
    if ((event.metaKey || event.ctrlKey) && event.shiftKey && !event.altKey && event.key.toLowerCase() === "m" && live.current.comments) {
      event.stopPropagation();
      return commentOnSelection();
    }
    // M151: ⌘K in the editor is its link box (pages too); the app's own ⌘K (the switcher) is for outside it.
    // M155: ⌘/ is the 「変換」 list here, not the app's shortcuts dialog.
    if ((event.metaKey || event.ctrlKey) && !event.shiftKey && !event.altKey && (event.key.toLowerCase() === "k" || event.key === "/")) event.stopPropagation();
    const current = state.current;
    if (current.listLength > 0) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        setSelected((current.active + (event.key === "ArrowDown" ? 1 : current.listLength - 1)) % current.listLength);
        return true;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        if (current.pageList.length > 0) pickPage(current.pageList[current.active]!);
        else if (current.slashList.length > 0) pickSlash(current.slashList[current.active]!.key);
        else if (current.mentionList.length > 0) pickMention(current.mentionList[current.active]!);
        return true;
      }
      if (event.key === "Escape") {
        setDismissed(current.menuKey);
        return true;
      }
    }
    if (event.key === "Escape") {
      event.stopPropagation();
      if (current.bubble) {
        // M155: the first Esc hides the toolbar (until the selection changes); the next selects the block (M154).
        bubbleDismissed.current = `${current.bubble.place.from}:${current.bubble.place.to}`;
        setBubble(null);
        return true;
      }
      // M154: selects the block (the extension: once more its container, then leaves the editor). Never the screen's Esc
      // (that would switch back to the messages).
      return false;
    }
    return false;
  }

  /** M155: the toolbar's place for the selection now (none while the pointer selects, during a composition, after Esc). */
  function findBubble(editor: Editor) {
    const place = pointerDown.current ? null : toolbarState(editor.state, editor.view.composing);
    if (!place || bubbleDismissed.current === `${place.from}:${place.to}`) {
      setBubble(null);
      return;
    }
    bubbleDismissed.current = null;
    setBubble({
      place,
      marks: { bold: editor.isActive("bold"), italic: editor.isActive("italic"), strike: editor.isActive("strike"), highlight: editor.isActive("highlight"), code: editor.isActive("code"), color: selectionColors(editor).text },
      mathEnabled: place.kind !== "code" && mathSelectable(editor.state),
    });
  }

  /** M230 (WIKI.md §34.26): the colour menu under `anchor` (else at the caret) for the selection. */
  function openColorMenu(anchor: DOMRect | null = null) {
    const editor = editorRef.current;
    if (!editor) return;
    let rect = anchor;
    if (!rect) {
      try {
        const coords = editor.view.coordsAtPos(editor.state.selection.from);
        rect = new DOMRect(coords.left, coords.top, 1, coords.bottom - coords.top);
      } catch {
        rect = editor.view.dom.getBoundingClientRect();
      }
    }
    setColorMenu({ rect, ...selectionColors(editor) });
  }

  function pickColor(pick: PickedColor) {
    const editor = editorRef.current;
    setColorMenu(null);
    if (!editor) return;
    applyColor(editor, pick);
    rememberColor(pick);
  }

  /** M155: 「コピー」 in a code block's toolbar: the selected text. */
  function copySelection() {
    const editor = editorRef.current;
    if (!editor) return;
    const { from, to } = editor.state.selection;
    env.copyText(editor.state.doc.textBetween(from, to, "\n", "￼"));
  }

  /** M155: the 「変換」 list (⌘/, the toolbar's 「変換 ▾」) for the caret's block or the selected blocks; `anchor`: under it, else at the caret. */
  function openTurnMenu(anchor: DOMRect | null = null) {
    const editor = editorRef.current;
    if (!editor) return;
    const { selection, doc } = editor.state;
    const range = turnRange(editor.state);
    if (!range) return;
    let rect = anchor;
    if (!rect) {
      try {
        const coords = editor.view.coordsAtPos(selection.from);
        rect = new DOMRect(coords.left, coords.top, 1, coords.bottom - coords.top);
      } catch {
        rect = editor.view.dom.getBoundingClientRect();
      }
    }
    const keep = selection instanceof BlockSelection ? null : { from: selection.from, to: selection.to };
    setTurnMenu({ rect, range, keep, current: kindOf(doc.nodeAt(range.from)), canWrap: containerDepthAt(editor, range.from, range.to) < 2 });
  }

  /** The list's pick: the blocks it was opened for, as they still are. */
  function pickTurn(key: TurnKey) {
    const session = turnMenu;
    setTurnMenu(null);
    const editor = editorRef.current;
    if (!editor || !session || session.range.to > editor.state.doc.content.size) return;
    turnBlocks(editor, session.range.from, session.range.to, key, session.keep);
  }

  /** `[[query` (or `![[query`) replaced by a page's link (or a database's embed, on a line of its own). */
  function pickPage(page: PageRef) {
    const editor = editorRef.current;
    const current = state.current.menu;
    if (!editor || !current || current.kind !== "link") return;
    if (current.embed) {
      editor.chain().focus().deleteRange({ from: current.from, to: current.to }).run();
      void embedDatabase(page);
      return;
    }
    editor.chain().focus().deleteRange({ from: current.from, to: current.to }).insertContent([{ type: "pageLink", attrs: { id: page.id, label: linkLabel(page.title) } }, { type: "text", text: " " }]).run();
  }

  async function embedDatabase(page: PageRef) {
    setBusy(true);
    const viewId = links.embedView ? await links.embedView(page.id) : null;
    setBusy(false);
    putBlock({ type: "embed", attrs: { pageId: page.id, viewId, label: linkLabel(page.title) } });
  }

  function pickMention(row: MentionRow) {
    const editor = editorRef.current;
    const current = state.current.menu;
    if (!editor || !current || current.kind !== "mention") return;
    if (row.kind === "page") {
      // M155: a page from `@`: the chip `[[` makes.
      editor.chain().focus().deleteRange({ from: current.from, to: current.to }).insertContent([{ type: "pageLink", attrs: { id: row.page.id, label: linkLabel(row.page.title) } }, { type: "text", text: " " }]).run();
      return;
    }
    if (row.kind === "date") {
      // M233: a date chip; 「日付を選ぶ…」 puts today's and opens its panel to change it.
      editor.chain().focus().deleteRange({ from: current.from, to: current.to }).insertContent([{ type: "dateMention", attrs: { value: row.value, md: `<@date:${row.value}>` } }, { type: "text", text: " " }]).run();
      if (row.key === "pick") openDate(current.from);
      return;
    }
    const { candidate } = row;
    const known = env.people();
    const md = encodeMentions(`@${candidate.username}`, known.users.values(), known.groups.values());
    const user = /^<@([0-9a-f-]{36})>$/.exec(md);
    const group = /^<@group:([0-9a-f-]{36})>$/.exec(md);
    const atom = user ? { md, kind: "user", id: user[1] } : group ? { md, kind: "group", id: group[1] } : null;
    const chain = editor.chain().focus().deleteRange({ from: current.from, to: current.to });
    if (atom) chain.insertContent([{ type: "mention", attrs: atom }, { type: "text", text: " " }]).run();
    else chain.insertContent(`@${candidate.username} `).run();
  }

  /**
   * A block put in for the `/` menu or a dialog: in place of the empty line the caret is on, else after the caret's
   * block. An atom gets a line after it when nothing follows; the caret goes into the block (or after the atom).
   */
  function putBlock(json: JSONContent, caretAt: "inside" | "after" = "inside"): number | null {
    const editor = editorRef.current;
    if (!editor) return null;
    const { state: editorState } = editor;
    const { $from } = editorState.selection;
    const node = editor.schema.nodeFromJSON(json);
    const tr = editorState.tr;
    const textblock = $from.parent;
    let pos: number;
    if (editorState.selection instanceof BlockSelection) {
      // M154: after the selected blocks.
      pos = editorState.selection.to;
      tr.insert(pos, node);
    } else if (textblock.type.name === "paragraph" && textblock.content.size === 0) {
      pos = $from.before();
      tr.replaceWith(pos, $from.after(), node);
    } else {
      pos = $from.depth > 0 ? $from.after() : editorState.selection.to;
      tr.insert(pos, node);
    }
    const after = pos + node.nodeSize;
    if (node.isAtom || caretAt === "after") {
      if (!tr.doc.resolve(after).nodeAfter) tr.insert(after, editor.schema.nodes.paragraph!.create());
      tr.setSelection(TextSelection.near(tr.doc.resolve(after + 1)));
    } else tr.setSelection(TextSelection.near(tr.doc.resolve(pos + 1)));
    editor.view.dispatch(tr.scrollIntoView());
    editor.commands.focus();
    return pos;
  }
  const putBlockRef = useRef(putBlock);
  putBlockRef.current = putBlock;

  /** M156: an image's caption, width or alignment changed in its block: one step (⌘Z takes it back). */
  function updateImage(getPos: () => number | undefined, next: Partial<ImageAttrs>) {
    const editor = editorRef.current;
    const pos = getPos();
    const node = pos === undefined ? null : editor?.state.doc.nodeAt(pos);
    if (!editor || pos === undefined || node?.type.name !== "image" || live.current.env.readOnly()) return;
    editor.view.dispatch(editor.state.tr.setNodeMarkup(pos, undefined, { ...node.attrs, ...next }));
  }

  /** M222 (WIKI.md §34.3-3): the embed points at a page-only view (or back at the database's first view). */
  function setEmbedView(getPos: () => number | undefined, viewId: string | null) {
    const editor = editorRef.current;
    const pos = getPos();
    const node = pos === undefined ? null : editor?.state.doc.nodeAt(pos);
    if (!editor || pos === undefined || node?.type.name !== "embed" || live.current.env.readOnly() || node.attrs.viewId === viewId) return;
    editor.view.dispatch(editor.state.tr.setNodeMarkup(pos, undefined, { ...node.attrs, viewId }));
  }

  /** M156: a callout's colour (`tone=<name>` after its icon; null: the icon's). */
  function setCalloutColor(pos: number, color: CalloutTone | null) {
    const editor = editorRef.current;
    const node = editor?.state.doc.nodeAt(pos);
    if (editor && node?.type.name === "callout" && !live.current.env.readOnly() && node.attrs.color !== color) editor.view.dispatch(editor.state.tr.setNodeMarkup(pos, undefined, { ...node.attrs, color }));
    editor?.commands.focus();
  }

  /** M156: the caret on the line under a block (Enter in an image's caption). */
  function caretAfter(getPos: () => number | undefined) {
    const editor = editorRef.current;
    const pos = getPos();
    const node = pos === undefined ? null : editor?.state.doc.nodeAt(pos);
    if (!editor || pos === undefined || !node) return;
    const tr = editor.state.tr;
    const after = pos + node.nodeSize;
    if (!tr.doc.resolve(after).nodeAfter) tr.insert(after, editor.schema.nodes.paragraph!.create());
    tr.setSelection(TextSelection.near(tr.doc.resolve(after + 1)));
    editor.view.dispatch(tr.scrollIntoView());
    editor.commands.focus();
  }

  /**
   * M156 (WIKI.md §32): a URL pasted alone on an empty line is a bookmark (its card), with Notion's choice under it:
   * 「ブックマーク」 (kept) or 「リンク」 (the URL as a link in a line of text). True when it was taken.
   */
  function pasteUrl(text: string): boolean {
    const editor = editorRef.current;
    if (!editor || text.includes("\n")) return false;
    const url = loneUrl(text.trim());
    const { selection } = editor.state;
    const parent = selection.$from.parent;
    if (!url || !selection.empty || parent.type.name !== "paragraph" || parent.content.size > 0) return false;
    const pos = putBlock({ type: "bookmark", attrs: { url } });
    if (pos === null) return true;
    const dom = editor.view.nodeDOM(pos);
    const rect = dom instanceof HTMLElement ? dom.getBoundingClientRect() : editor.view.dom.getBoundingClientRect();
    setPasteChoice({ pos, url, rect: new DOMRect(rect.left, rect.top, 1, Math.min(rect.height, 40)) });
    return true;
  }

  /** M156: 「リンク」 for the URL just pasted: the bookmark becomes a line with the link (it stays a link, never a card). */
  function pastedAsLink() {
    const session = pasteChoice;
    setPasteChoice(null);
    const editor = editorRef.current;
    const node = session ? editor?.state.doc.nodeAt(session.pos) : null;
    if (!editor || !session || node?.type.name !== "bookmark" || node.attrs.url !== session.url) {
      editor?.commands.focus();
      return;
    }
    const line = editor.schema.nodes.paragraph!.create(null, editor.schema.text(session.url, [editor.schema.marks.link!.create({ href: session.url })]));
    const tr = editor.state.tr.replaceWith(session.pos, session.pos + node.nodeSize, line);
    tr.setSelection(TextSelection.create(tr.doc, session.pos + line.nodeSize - 1));
    editor.view.dispatch(tr.scrollIntoView());
    editor.commands.focus();
  }

  /** Which `/` items the app around the editor can serve (callouts and toggles nest two deep). */
  function slashAvailable(key: SlashKey, depth: number): boolean {
    if (key === "callout" || key === "toggle" || key === "toggleH1" || key === "toggleH2" || key === "toggleH3") return depth < 2;
    if (key === "childPage") return !!links.createChild;
    if (key === "database") return !!links.createDatabase;
    if (key === "embedDatabase") return !!links.lookupDatabases;
    // M223: uploads as file blocks where the app around the editor can upload (not the phones' bundle).
    if (key === "file" || key === "video" || key === "pdf") return !!live.current.env.uploadFile;
    return true;
  }

  /** M223: the file picker for 「ファイル」 (any type), 「動画」 or 「PDF」. */
  function openFilePicker(key: "file" | "video" | "pdf") {
    if (isPickBusy(filePicker.current)) {
      env.showError(t("canvasEditor.stillReading"));
      return;
    }
    const accept = key === "video" ? "video/*" : key === "pdf" ? "application/pdf,.pdf" : "";
    setFileAccept(accept);
    const input = filePicker.current;
    if (!input) return;
    input.accept = accept; // now, before the click (the state's render comes after it)
    input.click();
  }

  /** M223: the 「埋め込み」 URL box at the caret. */
  function openEmbedBox() {
    const editor = editorRef.current;
    if (!editor) return;
    const coords = editor.view.coordsAtPos(editor.state.selection.from);
    setEmbedAsk(new DOMRect(coords.left, coords.top, 1, coords.bottom - coords.top));
  }

  /** M223: the URL given to 「埋め込み」 as its block (a bookmark: an allowed provider's draws as its embed). */
  function insertEmbedUrl(text: string) {
    const url = loneUrl(text.trim());
    setEmbedAsk(null);
    if (!url) {
      editorRef.current?.commands.focus();
      return;
    }
    putBlock({ type: "bookmark", attrs: { url } });
  }

  /** The image picker: native's on a phone (the image comes back through the handle), else the file input. */
  function openImagePicker() {
    if (env.pickImage) env.pickImage();
    else if (isPickBusy(picker.current)) env.showError(t("canvasEditor.stillReading"));
    else picker.current?.click();
  }

  function pickSlash(key: SlashKey) {
    const editor = editorRef.current;
    const current = state.current.menu;
    if (!editor || !current || current.kind !== "slash") return;
    setRecents(rememberSlashKey(key));
    const chain = editor.chain().focus().deleteRange({ from: current.from, to: current.to });
    if (setKind(chain, key)) return;
    switch (key) {
      case "callout":
        chain.run();
        putBlock({ type: "callout", attrs: { icon: "💡" }, content: [{ type: "paragraph" }] });
        return;
      case "toggle":
        chain.run();
        putBlock({ type: "toggle", content: [{ type: "toggleTitle" }, { type: "paragraph" }] });
        return;
      // M156: a toggle heading (its title is the heading), the table of contents.
      case "toggleH1":
      case "toggleH2":
      case "toggleH3":
        chain.run();
        putBlock({ type: "toggle", attrs: { heading: Number(key.slice(-1)) }, content: [{ type: "toggleTitle" }, { type: "paragraph" }] });
        return;
      case "toc":
        chain.run();
        putBlock({ type: "toc" });
        return;
      case "divider":
        chain.run();
        putBlock({ type: "horizontalRule" });
        return;
      case "pageLink":
        chain.insertContent("[[").run();
        return;
      case "embedDatabase":
        chain.insertContent("![[").run();
        return;
      case "table":
        chain.run();
        setTableEdit({ table: newTableFor(), isNew: true, pos: null });
        return;
      case "image":
        chain.run();
        openImagePicker();
        return;
      // M223: a file block from an upload; an outside provider's URL.
      case "file":
      case "video":
      case "pdf":
        chain.run();
        openFilePicker(key);
        return;
      case "embed":
        chain.run();
        openEmbedBox();
        return;
      case "childPage":
      case "database": {
        chain.run();
        const create = key === "database" && links.createDatabase ? links.createDatabase() : links.createChild ? links.createChild() : Promise.resolve(null);
        setBusy(true);
        void create.then((page) => {
          setBusy(false);
          if (!page) return;
          // M149: a new database is embedded where the `/` was; a page is linked.
          if (key === "database" && links.embedView) void embedDatabase(page);
          else editorRef.current?.chain().focus().insertContent([{ type: "pageLink", attrs: { id: page.id, label: linkLabel(page.title) } }, { type: "text", text: " " }]).run();
        });
        return;
      }
    }
  }

  // --- images, tables, icons, links ------------------------------------------------------------------------------------------

  /**
   * M223: files pasted or dropped — the pictures as images, the others as file blocks where the app can upload them
   * (before, anything but a picture was refused).
   */
  async function insertDropped(list: readonly File[]) {
    const others = list.filter((file) => !file.type.startsWith("image/"));
    if (others.length === 0 || !env.uploadFile) return insertImages(list);
    const pictures = list.filter((file) => file.type.startsWith("image/"));
    if (pictures.length > 0) await insertImages(pictures);
    await insertFiles(withUploadNames(others));
  }

  /** M223: files uploaded one by one, each a file block `[name](attachment:<id>)` at the caret. */
  async function insertFiles(list: readonly File[], picked?: { release: () => void }) {
    const release = picked?.release ?? (() => {});
    const upload = env.uploadFile;
    if (!upload || list.length === 0) {
      release();
      return;
    }
    if (attachmentRefs(saver.text).size + list.length > MAX_CANVAS_IMAGES) {
      release();
      env.showError(env.imageLimitError());
      return;
    }
    const refusal = refusePicked(list, { maxFiles: MAX_CANVAS_IMAGES, maxBytes: ATTACHMENT_MAX_BYTES });
    if (refusal) {
      release();
      env.showError(refusal);
      return;
    }
    setUploading((n) => n + list.length);
    const insert = async (file: File) => {
      const uploaded = await upload(file);
      setUploading((n) => n - 1);
      if (uploaded) putBlock({ type: "file", attrs: { attachmentId: uploaded.id, name: uploaded.filename || file.name } });
    };
    if (!picked) {
      for (const file of list) await insert(file);
      return;
    }
    await forEachPicked(list, insert, release, (error) => {
      setUploading((n) => n - 1);
      env.showError(error);
    });
  }

  async function insertImages(list: readonly File[], picked?: { release: () => void }) {
    const release = picked?.release ?? (() => {});
    const pictures = list.filter((file) => file.type.startsWith("image/"));
    // A pasted or dropped 「image.png」 gets a time name (platform/uploadNames.ts); picked ones keep theirs.
    const images = picked ? pictures : withUploadNames(pictures);
    if (images.length === 0) {
      release();
      if (list.length > 0) env.showError(t("canvasEditor.imagesOnly"));
      return;
    }
    if (attachmentRefs(saver.text).size + images.length > MAX_CANVAS_IMAGES) {
      release();
      env.showError(env.imageLimitError());
      return;
    }
    const refusal = refusePicked(images, { maxFiles: MAX_CANVAS_IMAGES, maxBytes: ATTACHMENT_MAX_BYTES });
    if (refusal) {
      release();
      env.showError(refusal);
      return;
    }
    setUploading((n) => n + images.length);
    const insert = async (file: File) => {
      const uploaded = await env.uploadImage(file);
      setUploading((n) => n - 1);
      if (uploaded) putBlock({ type: "image", attrs: { attachmentId: uploaded.id, alt: "" } });
    };
    if (!picked) {
      for (const file of images) await insert(file);
      return;
    }
    await forEachPicked(images, insert, release, (error) => {
      setUploading((n) => n - 1);
      env.showError(error);
    });
  }

  /** 「表を編集」: the caret's table in the table dialog (its cells as Markdown). */
  function openTable() {
    const editor = editorRef.current;
    const place = editor ? cellPlace(editor.state) : null;
    if (!editor || !place) return;
    const markdown = editorMarkdown(editor.schema.topNodeType.create(null, place.table), new SourceMap()).text;
    setTableEdit({ table: parseTable(markdown.split("\n")), isNew: false, pos: place.tablePos });
  }

  function finishTable(table: Table | null) {
    const session = tableEdit;
    setTableEdit(null);
    const editor = editorRef.current;
    if (!session || !editor || !table) {
      editor?.commands.focus();
      return;
    }
    const fresh = markdownSlice(editor, serializeTable(table).join("\n"), isEmoji).content.firstChild;
    if (!fresh || fresh.type.name !== "table") return;
    if (session.isNew) {
      putBlock(fresh.toJSON() as JSONContent);
      return;
    }
    if (session.pos === null || sameTable(table, session.table)) return;
    const node = editor.state.doc.nodeAt(session.pos);
    if (!node || node.type.name !== "table") return;
    editor.view.dispatch(editor.state.tr.replaceWith(session.pos, session.pos + node.nodeSize, fresh));
  }

  /** M151: the inline math at `pos` in its TeX box (a live preview under the field). */
  function openMath(pos: number) {
    const editor = editorRef.current;
    const node = editor?.state.doc.nodeAt(pos);
    if (!editor || node?.type.name !== "inlineMath") return;
    const dom = editor.view.nodeDOM(pos);
    const rect = dom instanceof HTMLElement ? dom.getBoundingClientRect() : new DOMRect();
    setMathEdit({ pos, tex: String(node.attrs.tex), rect });
  }

  /** M233: the date chip at `pos`, its panel (on the next frame when it was just put in: its element is drawn then). */
  function openDate(pos: number) {
    const show = () => {
      const editor = editorRef.current;
      const node = editor?.state.doc.nodeAt(pos);
      if (!editor || node?.type.name !== "dateMention") return;
      const dom = editor.view.nodeDOM(pos);
      const rect = dom instanceof HTMLElement ? dom.getBoundingClientRect() : new DOMRect();
      setDateEdit({ pos, value: String(node.attrs.value), rect });
    };
    if (editorRef.current?.view.nodeDOM(pos)) show();
    else requestAnimationFrame(show);
  }

  /** M233: the panel changed the chip's date (or time): the same atom with the new value, written with the next save. */
  function changeDate(value: string) {
    const session = dateEdit;
    const editor = editorRef.current;
    if (!editor || !session) return;
    const node = editor.state.doc.nodeAt(session.pos);
    if (node?.type.name !== "dateMention" || node.attrs.value === value) return;
    editor.view.dispatch(editor.state.tr.setNodeMarkup(session.pos, undefined, { ...node.attrs, value, md: `<@date:${value}>` }));
    setDateEdit({ ...session, value });
  }

  /** M233: the panel closed: the caret after the chip. */
  function closeDate() {
    const session = dateEdit;
    setDateEdit(null);
    const editor = editorRef.current;
    if (!editor || !session) return;
    const node = editor.state.doc.nodeAt(session.pos);
    if (node?.type.name === "dateMention") editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, session.pos + node.nodeSize)));
    editor.commands.focus();
  }

  /** M233: my reminders from the chip's panel; the edits saved first (the server needs the date in the page's head). */
  const panelReminders = useMemo<DateReminders | null>(() => {
    const own = env.dateReminders;
    if (!own) return null;
    return {
      ...own,
      set: async (value, at) => {
        commitRef.current();
        await saver.flush();
        return own.set(value, at);
      },
    };
  }, [env, saver]);

  /** The TeX box closed (Enter, Esc, a click outside): the formula changed, or gone when emptied; the caret after it. */
  function closeMath(tex: string) {
    const session = mathEdit;
    setMathEdit(null);
    const editor = editorRef.current;
    if (!editor || !session) return;
    const node = editor.state.doc.nodeAt(session.pos);
    if (node?.type.name !== "inlineMath") return;
    const tr = editor.state.tr;
    const value = tex.replace(/\s*\n\s*/g, " ").trim();
    if (!value) tr.delete(session.pos, session.pos + node.nodeSize);
    else if (value !== node.attrs.tex) tr.setNodeMarkup(session.pos, undefined, { ...node.attrs, tex: value });
    tr.setSelection(TextSelection.create(tr.doc, value ? session.pos + node.nodeSize : session.pos));
    editor.view.dispatch(tr);
    editor.commands.focus();
  }

  function openLink() {
    const editor = editorRef.current;
    if (!editor) return;
    const { from } = editor.state.selection;
    const coords = editor.view.coordsAtPos(from);
    setLinkEdit({ href: editor.isActive("link") ? String(editor.getAttributes("link").href ?? "") : "", rect: new DOMRect(coords.left, coords.top, 1, coords.bottom - coords.top) });
  }

  function applyLink(href: string) {
    setLinkEdit(null);
    const editor = editorRef.current;
    if (!editor) return;
    const url = href.trim();
    if (!url) {
      editor.chain().focus().extendMarkRange("link").unsetLink().run();
      return;
    }
    if (!/^https?:\/\//i.test(url)) return;
    if (editor.state.selection.empty && !editor.isActive("link")) {
      editor.chain().focus().insertContent({ type: "text", text: url, marks: [{ type: "link", attrs: { href: url } }] }).run();
      return;
    }
    editor.chain().focus().extendMarkRange("link").setLink({ href: url }).run();
  }

  /**
   * M151: ⌘K's page: the selected text as a link to it (`[text](page:id)`, the chip `[[` makes), or the page's title
   * where nothing is selected.
   */
  function applyPageLink(page: PageRef) {
    setLinkEdit(null);
    const editor = editorRef.current;
    if (!editor) return;
    const { from, to, empty } = editor.state.selection;
    const selected = empty ? "" : editor.state.doc.textBetween(from, to, " ", " ");
    const chip = { type: "pageLink", attrs: { id: page.id, label: linkLabel(selected.trim() ? selected : page.title) } };
    if (empty) editor.chain().focus().insertContent([chip, { type: "text", text: " " }]).run();
    else editor.chain().focus().insertContentAt({ from, to }, chip).run();
  }

  // --- block handles (M151) ---------------------------------------------------------------------------------------------------

  /** The block under a point of the window (its position), with the element that draws it. */
  function blockAtPoint(editor: Editor, x: number, y: number): { pos: number; dom: HTMLElement } | null {
    const box = editor.view.dom.getBoundingClientRect();
    if (y < box.top || y > box.bottom) return null;
    // From the handle's gutter too: the point is looked up a little inside the text.
    const at = editor.view.posAtCoords({ left: Math.min(Math.max(x, box.left + 40), box.right - 8), top: y });
    if (!at) return null;
    const pos = blockPosAt(editor.state.doc, at.inside >= 0 ? at.inside : at.pos);
    const dom = pos === null ? null : (editor.view.nodeDOM(pos) as HTMLElement | null);
    return pos === null || !(dom instanceof HTMLElement) ? null : { pos, dom };
  }

  /** Where the handle of the block drawn by `dom` goes (beside its first line; a list line's marker). */
  function handlePlace(dom: HTMLElement): { top: number; left: number } | null {
    const box = wrapper.current?.getBoundingClientRect();
    if (!box) return null;
    const rect = dom.getBoundingClientRect();
    const marker = dom.matches("[data-list-line]") ? dom.querySelector(".pe-marker")?.getBoundingClientRect() : null;
    const scroller = wrapper.current?.closest("[data-wysiwyg-page]")?.getBoundingClientRect();
    const left = Math.max((marker?.left ?? rect.left) - 46, (scroller?.left ?? box.left - 46) + 2);
    return { top: rect.top - box.top + Math.min(rect.height, 28) / 2 - 12, left: left - box.left };
  }

  function hover(event: ReactMouseEvent) {
    const editor = editorRef.current;
    if (!editor || dragging.current || blockMenu) return;
    const found = blockAtPoint(editor, event.clientX, event.clientY);
    if (!found) return;
    const place = handlePlace(found.dom);
    if (!place) return;
    if (hovered?.pos !== found.pos || hovered.top !== place.top || hovered.left !== place.left) setHovered({ pos: found.pos, ...place });
  }

  /** Where the block being dragged would go for a point: a place between blocks and the line that shows it. */
  function dropTarget(editor: Editor, unit: BlockUnit, x: number, y: number): { target: number; line: { top: number; left: number; width: number } } | null {
    const box = wrapper.current?.getBoundingClientRect();
    const doc = editor.state.doc;
    if (!box) return null;
    const found = blockAtPoint(editor, x, y);
    if (!found) {
      // Under the last block: the end of the page.
      const last = doc.lastChild ? (editor.view.nodeDOM(doc.content.size - doc.lastChild.nodeSize) as HTMLElement | null) : null;
      if (!last || y < last.getBoundingClientRect().bottom || !canPlace(doc, unit, doc.content.size)) return null;
      const rect = last.getBoundingClientRect();
      return { target: doc.content.size, line: { top: rect.bottom - box.top, left: rect.left - box.left, width: rect.width } };
    }
    let pos = found.pos;
    let dom = found.dom;
    // Inside the dragged blocks, or deeper than containers may go: the block that holds that place.
    for (let guard = 0; guard < 4; guard++) {
      const rect = dom.getBoundingClientRect();
      const after = y > rect.top + rect.height / 2;
      const target = after ? pos + doc.nodeAt(pos)!.nodeSize : pos;
      if (target === unit.from || target === unit.to) return { target, line: { top: (after ? rect.bottom : rect.top) - box.top, left: rect.left - box.left, width: rect.width } };
      if (canPlace(doc, unit, target)) return { target, line: { top: (after ? rect.bottom : rect.top) - box.top, left: rect.left - box.left, width: rect.width } };
      const $pos = doc.resolve(pos);
      if ($pos.depth === 0) return null;
      pos = $pos.before($pos.depth);
      const outer = editor.view.nodeDOM(pos);
      if (!(outer instanceof HTMLElement)) return null;
      dom = outer;
    }
    return null;
  }

  /** The ⋮⋮ handle pressed: a drag moves the block (and a list line's children); a click opens the block's menu. */
  function grab(event: ReactMouseEvent<HTMLButtonElement>) {
    const editor = editorRef.current;
    if (!editor || !hovered || event.button !== 0) return;
    event.preventDefault();
    if (event.shiftKey) {
      // M154: Shift and the handle extend a block selection to this block (or start one on it).
      const next = extendTo(editor.state, hovered.pos) ?? BlockSelection.create(editor.state.doc, hovered.pos);
      editor.view.dispatch(editor.state.tr.setSelection(next));
      editor.commands.focus();
      return;
    }
    const unit = unitAt(editor.state.doc, hovered.pos);
    const start = { x: event.clientX, y: event.clientY };
    const button = event.currentTarget;
    let target: number | null = null;
    const move = (e: MouseEvent) => {
      if (!dragging.current && Math.hypot(e.clientX - start.x, e.clientY - start.y) < 4) return;
      dragging.current = true;
      const drop = dropTarget(editor, unit, e.clientX, e.clientY);
      target = drop?.target ?? null;
      setDropLine(drop?.line ?? null);
    };
    const up = () => {
      document.removeEventListener("mousemove", move);
      document.removeEventListener("mouseup", up);
      setDropLine(null);
      if (!dragging.current) {
        setBlockMenu({ pos: unit.from, rect: button.getBoundingClientRect() });
        return;
      }
      dragging.current = false;
      setHovered(null);
      if (target === null || target === unit.from || target === unit.to) return;
      const tr = moveUnit(editor.state, unit, target, sources, { emoji: isEmoji });
      if (tr) editor.view.dispatch(tr);
      editor.commands.focus();
    };
    document.addEventListener("mousemove", move);
    document.addEventListener("mouseup", up);
  }

  /** ＋ beside the handle: an empty line under the block with the `/` menu open in it. */
  function addBelow() {
    const editor = editorRef.current;
    if (!editor || !hovered) return;
    const node = editor.state.doc.nodeAt(hovered.pos);
    if (node?.type.name === "paragraph" && node.content.size === 0) {
      editor.chain().focus().setTextSelection(hovered.pos + 1).insertContent("/").run();
      return;
    }
    editor.view.dispatch(lineAfter(editor.state, unitAt(editor.state.doc, hovered.pos), "/"));
    editor.commands.focus();
  }

  /** What the handle's menu does with its block. */
  function blockAction(action: BlockMenuAction) {
    const editor = editorRef.current;
    const session = blockMenu;
    setBlockMenu(null);
    if (!editor || !session) return;
    const node = editor.state.doc.nodeAt(session.pos);
    if (!node) return;
    const unit = unitAt(editor.state.doc, session.pos);
    if (action === "select") editor.view.dispatch(editor.state.tr.setSelection(BlockSelection.create(editor.state.doc, session.pos)));
    else if (action === "duplicate") editor.view.dispatch(duplicateUnit(editor.state, unit, untied));
    else if (action === "delete") editor.view.dispatch(deleteUnit(editor.state, unit));
    else if (action === "up" || action === "down") {
      editor.view.dispatch(editor.state.tr.setSelection(Selection.near(editor.state.doc.resolve(session.pos + 1))));
      const tr = stepBlocks(editor.state, action === "up" ? -1 : 1, sources, { emoji: isEmoji });
      if (tr) editor.view.dispatch(tr);
    } else turnBlocks(editor, session.pos, session.pos + node.nodeSize, action);
    editor.commands.focus();
  }

  const run = (action: (editor: Editor) => void) => () => {
    const editor = editorRef.current;
    if (editor) action(editor);
  };
  const lineKind = (kind: string, attrs: Record<string, unknown> = {}) => run((editor) => {
    if (editor.isActive("listLine", { kind })) editor.chain().focus().setNode("paragraph").run();
    else editor.chain().focus().setNode("listLine", { kind, level: 0, ...attrs }).run();
  });
  const tools: ToolbarTool[] = [
    { icon: <Heading1 size={16} />, label: t("canvasEditor.heading", { n: 1 }), run: run((e) => e.chain().focus().toggleHeading({ level: 1 }).run()) },
    { icon: <Heading2 size={16} />, label: t("canvasEditor.heading", { n: 2 }), run: run((e) => e.chain().focus().toggleHeading({ level: 2 }).run()) },
    { icon: <Heading3 size={16} />, label: t("canvasEditor.heading", { n: 3 }), run: run((e) => e.chain().focus().toggleHeading({ level: 3 }).run()) },
    { icon: <Heading4 size={16} />, label: t("canvasEditor.heading", { n: 4 }), run: run((e) => e.chain().focus().toggleHeading({ level: 4 }).run()) },
    { group: true, icon: <Bold size={16} />, label: t("composer.format.boldKey", { key: `${modKey()}+B` }), run: run((e) => e.chain().focus().toggleBold().run()) },
    { icon: <Italic size={16} />, label: t("composer.format.italicKey", { key: `${modKey()}+I` }), run: run((e) => e.chain().focus().toggleItalic().run()) },
    { icon: <Strikethrough size={16} />, label: t("composer.syntax.strike"), run: run((e) => e.chain().focus().toggleStrike().run()) },
    { icon: <Highlighter size={16} />, label: t("docs.wysiwyg.highlightKey", { key: `${modKey()}+Shift+H` }), run: run((e) => e.chain().focus().toggleMark("highlight").run()) },
    { icon: <Baseline size={16} />, label: t("docs.color.menu"), run: () => openColorMenu() },
    { group: true, icon: <List size={16} />, label: t("composer.format.bullets"), run: lineKind("bullet") },
    { icon: <ListOrdered size={16} />, label: t("composer.format.numbered"), run: lineKind("ordered", { number: 1 }) },
    { icon: <ListChecks size={16} />, label: t("canvasEditor.checklist"), run: lineKind("task") },
    { icon: <TextQuote size={16} />, label: t("composer.format.quote"), run: run((e) => (e.isActive("blockquote") ? e.chain().focus().lift("blockquote").run() : e.chain().focus().wrapIn("blockquote").run())) },
    { icon: <Code size={16} />, label: t("canvasEditor.code"), run: run((e) => e.chain().focus().toggleCode().run()) },
    { group: true, icon: <LinkIcon size={16} />, label: t("composer.syntax.link"), run: openLink },
    { icon: <AtSign size={16} />, label: t("nav.mentions"), run: run((e) => e.chain().focus().insertContent(/\S$/.test(e.state.selection.$from.parent.textBetween(0, e.state.selection.$from.parentOffset)) ? " @" : "@").run()) },
    { icon: <Minus size={16} />, label: t("canvasEditor.rule"), run: () => putBlock({ type: "horizontalRule" }) },
    { icon: <TableIcon size={16} />, label: t("canvasEditor.table"), run: () => setTableEdit({ table: newTableFor(), isNew: true, pos: null }) },
    { icon: <ImagePlus size={16} />, label: t("canvasEditor.image"), run: openImagePicker },
  ];

  /** M153a: a native toolbar's button (the bridge's `command`), the same actions as the row above / below the body. */
  function runCommand(name: EditorCommand): boolean {
    const editor = editorRef.current;
    if (!editor) return false;
    switch (name) {
      case "bold": return editor.chain().focus().toggleBold().run();
      case "italic": return editor.chain().focus().toggleItalic().run();
      case "strike": return editor.chain().focus().toggleStrike().run();
      case "code": return editor.chain().focus().toggleCode().run();
      case "h1": case "h2": case "h3": return editor.chain().focus().toggleHeading({ level: Number(name[1]) as 1 | 2 | 3 }).run();
      case "bullet": lineKind("bullet")(); return true;
      case "ordered": lineKind("ordered", { number: 1 })(); return true;
      case "task": lineKind("task")(); return true;
      case "quote": return editor.isActive("blockquote") ? editor.chain().focus().lift("blockquote").run() : editor.chain().focus().wrapIn("blockquote").run();
      case "codeBlock": return editor.chain().focus().toggleCodeBlock().run();
      case "divider": putBlock({ type: "horizontalRule" }); return true;
      case "link": openLink(); return true;
      case "mention": return editor.chain().focus().insertContent(/\S$/.test(editor.state.selection.$from.parent.textBetween(0, editor.state.selection.$from.parentOffset)) ? " @" : "@").run();
      case "slash": return editor.chain().focus().insertContent(/\S$/.test(editor.state.selection.$from.parent.textBetween(0, editor.state.selection.$from.parentOffset)) ? " /" : "/").run();
      case "image": openImagePicker(); return true;
      case "table": setTableEdit({ table: newTableFor(), isNew: true, pos: null }); return true;
      case "undo": return editor.chain().focus().undo().run();
      case "redo": return editor.chain().focus().redo().run();
      case "indent": return editor.commands.keyboardShortcut("Tab");
      case "outdent": return editor.commands.keyboardShortcut("Shift-Tab");
      // M153b: the 「変換」 list (⌘/) for the caret's block; `[[` at the caret (its page menu).
      case "turnInto": openTurnMenu(); return true;
      case "pageLink": return editor.chain().focus().insertContent("[[").run();
      default: return false;
    }
  }
  const commandRef = useRef(runCommand);
  commandRef.current = runCommand;

  const menuAt = (() => {
    const editor = editorRef.current;
    if (!editor || !open || listLength === 0 || !menu) return null;
    // M155: the `/` menu's rows are two lines under section headings; `@` has a heading before its pages.
    const headings = menu.kind === "slash" ? sections.length : (mentionList.some((row) => row.kind === "page") ? 1 : 0) + (mentionList.some((row) => row.kind === "date") ? 1 : 0);
    const height = Math.min(menu.kind === "slash" ? 400 : 320, listLength * (menu.kind === "slash" ? 46 : 34) + headings * 26 + 10);
    try {
      const coords = editor.view.coordsAtPos(menu.from);
      // Under the line, or above it when the window (what the keyboard leaves of it, on a phone) ends first.
      const bottomEdge = viewportHeight();
      return coords.bottom + 4 + height > bottomEdge && coords.top - 4 - height > 0
        ? { left: coords.left, top: coords.top - 4 - height, height }
        : { left: coords.left, top: Math.min(coords.bottom + 4, bottomEdge - height - 8), height };
    } catch {
      // No layout to measure (a hidden pane): under the editor's top.
      const box = editor.view.dom.getBoundingClientRect();
      return { left: box.left, top: box.top + 24, height };
    }
  })();

  // M153a: on a phone the formatting row is fixed at the bottom of the screen, above the keyboard (mobile.css).
  const formatting = env.toolbar === "bottom"
    ? <OverflowToolbar tools={tools} label={t("composer.formatting")} className="pe-toolbar-bottom fixed inset-x-0 z-10 border-t border-line bg-canvas px-2 py-1" buttonClassName="h-9 w-9 shrink-0 text-muted hover:text-ink" />
    : <OverflowToolbar tools={tools} label={t("composer.formatting")} className="sticky top-0 z-10 shrink-0 border-b border-line bg-canvas px-2 py-1" buttonClassName="h-7 w-7 shrink-0 text-muted hover:text-ink" />;

  return (
    <div className={cn("relative flex min-h-0 flex-col", className)} data-page-editor="" data-toolbar={env.toolbar}>
      {env.toolbar === "top" && formatting}
      <div ref={wrapper} className="relative" onMouseMove={hover} onMouseLeave={(event) => { if (!dragging.current && !blockMenu && !(event.relatedTarget instanceof globalThis.Node && wrapper.current?.contains(event.relatedTarget))) setHovered(null); }}>
        <div ref={hostElement} className="page-editor-host min-h-[40vh] px-0 pb-3" />
        {hovered && (
          <div className="pe-handle absolute z-10 flex items-center" style={{ top: hovered.top, left: hovered.left }} data-block-handle="">
            <button type="button" tabIndex={-1} aria-label={t("docs.wysiwyg.addBelow")} title={t("docs.wysiwyg.addBelow")} onMouseDown={(event) => event.preventDefault()} onClick={addBelow} className="grid h-6 w-5 place-items-center rounded text-muted hover:bg-panel hover:text-ink">
              <Plus size={15} />
            </button>
            <button type="button" tabIndex={-1} aria-label={t("docs.wysiwyg.blockHandle")} title={t("docs.wysiwyg.blockHandleHint")} onMouseDown={grab} className="grid h-6 w-5 cursor-grab place-items-center rounded text-muted hover:bg-panel hover:text-ink active:cursor-grabbing">
              <GripVertical size={15} />
            </button>
          </div>
        )}
        {tableAt && <TableTools editor={editorRef.current} pos={tableAt.pos} wrapper={wrapper.current} onEdit={(edit) => {
          const editor = editorRef.current;
          const tr = editor ? editTable(editor.state, edit) : null;
          if (editor && tr) editor.view.dispatch(tr);
          editor?.commands.focus();
        }} onDialog={openTable} />}
        {dropLine && <div className="pointer-events-none absolute z-20 h-0.5 rounded bg-accent" style={{ top: dropLine.top - 1, left: dropLine.left, width: dropLine.width }} data-drop-line="" />}
        {bubble && editorRef.current && wrapper.current && !env.readOnly() && (
          <SelectionToolbar
            editor={editorRef.current}
            wrapper={wrapper.current}
            place={bubble.place}
            marks={bubble.marks}
            mathEnabled={bubble.mathEnabled}
            turnOpen={!!turnMenu}
            colorOpen={!!colorMenu}
            onToggle={(mark) => run((e) => e.chain().focus().toggleMark(mark).run())()}
            onMath={() => run((e) => wrapMath(e))()}
            onLink={openLink}
            onTurn={(anchor) => openTurnMenu(anchor)}
            onColor={(anchor) => openColorMenu(anchor)}
            onCopy={copySelection}
            onComment={comments ? () => void commentOnSelection() : undefined}
          />
        )}
      </div>
      {env.toolbar === "bottom" && formatting}
      {portals.entries().map(([key, { dom, node }]) => createPortal(node, dom, key))}
      <input
        ref={picker}
        type="file"
        accept="image/*"
        multiple
        hidden
        aria-label={t("canvasEditor.imageInput")}
        onChange={(event) => {
          const picked = takePicked(event.target);
          void insertImages(picked.files, picked);
        }}
      />
      {/* M223: 「ファイル」「動画」「PDF」 (`accept` set before each click). */}
      <input
        ref={filePicker}
        type="file"
        accept={fileAccept || undefined}
        multiple
        hidden
        aria-label={t("docs.slash.file")}
        data-file-picker=""
        onChange={(event) => {
          const picked = takePicked(event.target);
          void insertFiles(picked.files, picked);
        }}
      />
      {menuAt && (
        <ul
          ref={menuList}
          role="listbox"
          aria-label={pageList.length > 0 ? t("docs.linkSuggestions") : slashList.length > 0 ? t("docs.slash.menu") : t("canvasEditor.mentionSuggestions")}
          className={cn("fixed z-50 max-h-80 overflow-y-auto rounded-xl border border-line bg-canvas p-1 shadow-xl", slashList.length > 0 ? "w-80" : "w-72")}
          style={{ left: Math.max(8, Math.min(menuAt.left, window.innerWidth - (slashList.length > 0 ? 332 : 300))), top: menuAt.top, maxHeight: menuAt.height }}
        >
          {pageList.map((page, index) => (
            <MenuRow key={page.id} active={index === active} onPick={() => pickPage(page)}>
              {env.render.pageIcon(page.icon, 14)}
              <span className="truncate">{page.title || t("docs.untitled")}</span>
            </MenuRow>
          ))}
          {pageList.length === 0 && sections.map((section, s) => {
            // M155: a heading, then the rows (an icon, the label, a line of help); the index counts across the sections.
            const offset = sections.slice(0, s).reduce((n, before) => n + before.items.length, 0);
            return (
              <li key={section.group} role="presentation">
                <div className="px-2.5 pb-0.5 pt-1.5 text-[11px] font-semibold text-muted">{t(section.label)}</div>
                <ul role="group" aria-label={t(section.label)}>
                  {section.items.map((item, k) => (
                    <MenuRow key={item.key} active={offset + k === active} onPick={() => pickSlash(item.key)}>
                      <span className="grid h-7 w-7 shrink-0 place-items-center rounded-md border border-line bg-panel text-muted" aria-hidden="true">{slashIcon(item.key)}</span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate">{t(item.label)}</span>
                        <span className="block truncate text-xs text-muted">{t(item.hint)}</span>
                      </span>
                    </MenuRow>
                  ))}
                </ul>
              </li>
            );
          })}
          {pageList.length === 0 && slashList.length === 0 && mentionList.map((row, index) => row.kind === "date" ? (
            <Fragment key={`d:${row.key}`}>
              {(index === 0 || mentionList[index - 1]!.kind !== "date") && <li role="presentation" className="px-2.5 pb-0.5 pt-1.5 text-[11px] font-semibold text-muted">{t("dateMention.section")}</li>}
              <MenuRow active={index === active} onPick={() => pickMention(row)}>
                <CalendarDays size={14} className="shrink-0 text-muted" />
                <span className="truncate">{dateRowLabel(row)}</span>
                {row.key !== "pick" && <span className="ml-auto shrink-0 pl-2 text-xs text-muted">{dateTitle(row.value, localZone(), getLocale())}</span>}
              </MenuRow>
            </Fragment>
          ) : row.kind === "mention" ? (
            <MenuRow key={`u:${row.candidate.username}`} active={index === active} onPick={() => pickMention(row)}>
              <strong>@{row.candidate.username}</strong> <span className="truncate text-muted">{row.candidate.label}</span>
            </MenuRow>
          ) : (
            <Fragment key={`p:${row.page.id}`}>
              {(index === 0 || mentionList[index - 1]!.kind !== "page") && <li role="presentation" className="px-2.5 pb-0.5 pt-1.5 text-[11px] font-semibold text-muted">{t("docs.wysiwyg.mentionPages")}</li>}
              <MenuRow active={index === active} onPick={() => pickMention(row)}>
                {env.render.pageIcon(row.page.icon, 14)}
                <span className="truncate">{row.page.title || t("docs.untitled")}</span>
              </MenuRow>
            </Fragment>
          ))}
        </ul>
      )}
      {(busy || uploading > 0) && (
        <div role="status" className="pointer-events-none fixed bottom-4 right-4 z-50 inline-flex items-center gap-1.5 rounded-full border border-line bg-canvas px-3 py-1 text-xs text-muted shadow">
          <Loader2 size={12} className="animate-spin" /> {uploading > 0 ? t("canvasEditor.uploading", { count: uploading }) : t("docs.creatingChild")}
        </div>
      )}
      {tableEdit && (
        <CanvasTableDialog initial={tableEdit.table} isNew={tableEdit.isNew} onDone={(table) => finishTable(table)} onCancel={() => finishTable(null)} onClosed={() => editorRef.current?.commands.focus()} />
      )}
      {iconPick && (
        <FloatingBox rect={iconPick.rect} onClose={() => setIconPick(null)} width={340}>
          {/* M156: the callout's colour above its icons. */}
          <CalloutColors
            current={(editorRef.current?.state.doc.nodeAt(iconPick.pos)?.attrs.color as CalloutTone | null | undefined) ?? null}
            onPick={(color) => {
              setCalloutColor(iconPick.pos, color);
              setIconPick(null);
            }}
          />
          {env.render.emojiPicker((entry) => {
            const icon = entry.category === "custom" || !entry.glyph ? `:${entry.shortcode}:` : entry.glyph;
            const editor = editorRef.current;
            const node = editor?.state.doc.nodeAt(iconPick.pos);
            if (editor && node?.type.name === "callout") editor.view.dispatch(editor.state.tr.setNodeMarkup(iconPick.pos, undefined, { ...node.attrs, icon }));
            setIconPick(null);
            editor?.commands.focus();
          })}
        </FloatingBox>
      )}
      {blockMenu && (
        <FloatingBox rect={blockMenu.rect} onClose={() => { setBlockMenu(null); editorRef.current?.commands.focus(); }} width={240}>
          <BlockMenu
            node={editorRef.current?.state.doc.nodeAt(blockMenu.pos) ?? null}
            canWrap={containerDepthAt(editorRef.current, blockMenu.pos) < 2}
            onPick={blockAction}
            onColor={(color) => {
              const pos = blockMenu.pos;
              setBlockMenu(null);
              setCalloutColor(pos, color);
            }}
          />
        </FloatingBox>
      )}
      {turnMenu && (
        <FloatingBox rect={turnMenu.rect} onClose={() => { setTurnMenu(null); editorRef.current?.commands.focus(); }} width={240}>
          <TurnIntoList current={turnMenu.current} canWrap={turnMenu.canWrap} onPick={pickTurn} />
        </FloatingBox>
      )}
      {colorMenu && (
        // M230: Notion's colour menu.
        <FloatingBox rect={colorMenu.rect} onClose={() => { setColorMenu(null); editorRef.current?.commands.focus(); }} width={304}>
          <ColorMenu current={{ text: colorMenu.text, background: colorMenu.background }} recent={recentColor()} onPick={pickColor} />
        </FloatingBox>
      )}
      {pasteChoice && (
        // M156: Notion's choice under a URL pasted alone on a line.
        <FloatingBox rect={pasteChoice.rect} onClose={() => setPasteChoice(null)} width={200}>
          <div role="menu" aria-label={t("docs.bookmark.pasteAs")} className="flex flex-col">
            <div className="px-2 pb-0.5 pt-1 text-[11px] font-semibold text-muted">{t("docs.bookmark.pasteAs")}</div>
            <button type="button" role="menuitemradio" aria-checked="true" className="flex items-center gap-2 rounded-md px-2 py-1 text-left text-sm hover:bg-panel" onMouseDown={(event) => event.preventDefault()} onClick={() => setPasteChoice(null)}>
              <Bookmark size={14} className="text-muted" /> {t("docs.bookmark.asBookmark")}
            </button>
            <button type="button" role="menuitemradio" aria-checked="false" className="flex items-center gap-2 rounded-md px-2 py-1 text-left text-sm hover:bg-panel" onMouseDown={(event) => event.preventDefault()} onClick={pastedAsLink}>
              <LinkIcon size={14} className="text-muted" /> {t("docs.bookmark.asLink")}
            </button>
          </div>
        </FloatingBox>
      )}
      {mathEdit && <MathBox key={mathEdit.pos} rect={mathEdit.rect} tex={mathEdit.tex} onClose={closeMath} />}
      {dateEdit && (
        <FloatingBox key={dateEdit.pos} rect={dateEdit.rect} onClose={closeDate} width={300}>
          <DateChipPanel value={dateEdit.value} onChange={env.readOnly() ? undefined : changeDate} reminders={panelReminders} />
        </FloatingBox>
      )}
      {embedAsk && (
        <FloatingBox rect={embedAsk} onClose={() => { setEmbedAsk(null); editorRef.current?.commands.focus(); }} width={380}>
          <EmbedBox onSubmit={insertEmbedUrl} />
        </FloatingBox>
      )}
      {linkEdit && (
        <FloatingBox rect={linkEdit.rect} onClose={() => { setLinkEdit(null); editorRef.current?.commands.focus(); }} width={340}>
          <LinkBox env={env} href={linkEdit.href} lookup={links.lookup} onUrl={applyLink} onPage={applyPageLink} />
        </FloatingBox>
      )}
    </div>
  );
}

/**
 * M151: ⌘K's box: one field that takes a URL (a link as before) or finds a page (the pages `[[` finds); ↑↓ and Enter
 * pick a page, Enter on a URL links it, an empty field takes the link away.
 */
function LinkBox({ env, href, lookup, onUrl, onPage }: { env: PageEditorEnv; href: string; lookup: (q: string) => Promise<PageRef[]>; onUrl: (href: string) => void; onPage: (page: PageRef) => void }) {
  const [query, setQuery] = useState(href);
  const [pages, setPages] = useState<PageRef[]>([]);
  const [active, setActive] = useState(0);
  const url = /^https?:\/\//i.test(query.trim());
  useEffect(() => {
    if (url) {
      setPages([]);
      return;
    }
    let live = true;
    const timer = setTimeout(() => void lookup(query.trim()).then((found) => live && (setPages(found), setActive(0)), () => live && setPages([])), 120);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [query, url, lookup]);
  return (
    <form className="flex flex-col gap-1 p-1" onSubmit={(event) => {
      event.preventDefault();
      if (!url && pages[active]) onPage(pages[active]!);
      else if (url || !query.trim()) onUrl(query);
    }}>
      <div className="flex gap-1.5">
        <input
          autoFocus
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if ((event.key === "ArrowDown" || event.key === "ArrowUp") && pages.length > 0) {
              event.preventDefault();
              setActive((active + (event.key === "ArrowDown" ? 1 : pages.length - 1)) % pages.length);
            }
          }}
          placeholder={t("docs.wysiwyg.linkPlaceholder")}
          aria-label={t("docs.wysiwyg.linkTarget")}
          role="combobox"
          aria-expanded={pages.length > 0}
          aria-autocomplete="list"
          className="min-w-0 flex-1 rounded-md border border-line bg-canvas px-2 py-1 text-sm outline-none focus:border-accent"
        />
        <button type="submit" className="rounded-md bg-accent px-2.5 py-1 text-sm font-medium text-white">{t("docs.wysiwyg.linkApply")}</button>
      </div>
      {pages.length > 0 && (
        <ul role="listbox" aria-label={t("docs.linkSuggestions")} className="max-h-60 overflow-y-auto">
          {pages.map((page, index) => (
            <MenuRow key={page.id} active={index === active} onPick={() => onPage(page)}>
              {env.render.pageIcon(page.icon, 14)}
              <span className="truncate">{page.title || t("docs.untitled")}</span>
            </MenuRow>
          ))}
        </ul>
      )}
    </form>
  );
}

/**
 * M223: 「埋め込み」's box — a URL; under it what it will be (an allowed provider's embed, or a link card), and the
 * providers. Enter puts the URL in as its block (the bookmark: the reader draws the embed).
 */
function EmbedBox({ onSubmit }: { onSubmit: (url: string) => void }) {
  const [text, setText] = useState("");
  const url = loneUrl(text.trim());
  const match = url ? embedFor(url) : null;
  return (
    <form className="flex flex-col gap-1.5 p-1" data-embed-box="" onSubmit={(event) => {
      event.preventDefault();
      onSubmit(text);
    }}>
      <div className="flex gap-1.5">
        <input
          autoFocus
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder="https://"
          aria-label={t("docs.embed.prompt")}
          className="min-w-0 flex-1 rounded-md border border-line bg-canvas px-2 py-1 text-sm outline-none focus:border-accent"
        />
        <button type="submit" disabled={!url} className="rounded-md bg-accent px-2.5 py-1 text-sm font-medium text-white disabled:opacity-50">{t("docs.embed.insert")}</button>
      </div>
      <div className="px-0.5 text-xs text-muted" role="status" data-embed-verdict={match ? match.provider.id : url ? "card" : ""}>
        {match ? t("docs.embed.willEmbed", { provider: providerName(match.provider) }) : url ? t("docs.embed.notEmbeddable") : t("docs.embed.providers")}
      </div>
    </form>
  );
}

function MenuRow({ active, onPick, children }: { active: boolean; onPick: () => void; children: ReactNode }) {
  return (
    <li
      role="option"
      aria-selected={active}
      className={cn("flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-sm", active ? "bg-accent-soft" : "hover:bg-panel")}
      onMouseDown={(event) => {
        event.preventDefault();
        onPick();
      }}
    >
      {children}
    </li>
  );
}

/** A small box under a point of the page (the icon picker, the link field); Esc or a click outside closes it. */
function FloatingBox({ rect, onClose, width, children }: { rect: DOMRect; onClose: () => void; width: number; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const down = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as globalThis.Node)) onClose();
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
      }
    };
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key, true);
    return () => {
      document.removeEventListener("mousedown", down);
      document.removeEventListener("keydown", key, true);
    };
  }, [onClose]);
  const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
  const top = Math.min(rect.bottom + 6, viewportHeight() - 120);
  return (
    <div ref={box} data-pe-popover="" className="fixed z-50 rounded-xl border border-line bg-canvas p-2 shadow-xl" style={{ left, top, width }}>
      {children}
    </div>
  );
}

/** The tools of the table the caret is in, above it: rows, columns, a column's alignment, the table dialog. */
function TableTools({ editor, pos, wrapper, onEdit, onDialog }: { editor: Editor | null; pos: number; wrapper: HTMLElement | null; onEdit: (edit: TableEdit) => void; onDialog: () => void }) {
  const dom = editor?.view.nodeDOM(pos);
  if (!editor || !wrapper || !(dom instanceof HTMLElement)) return null;
  const box = wrapper.getBoundingClientRect();
  const rect = dom.getBoundingClientRect();
  const place = cellPlace(editor.state);
  const align = place ? place.table.child(0).maybeChild(place.col)?.attrs.align ?? null : null;
  const tools: Array<{ icon: ReactNode; label: string; edit?: TableEdit; pressed?: boolean; run?: () => void }> = [
    { icon: <BetweenHorizontalStart size={15} />, label: t("table.addRowAbove"), edit: "rowAbove" },
    { icon: <BetweenHorizontalEnd size={15} />, label: t("table.addRowBelow"), edit: "rowBelow" },
    { icon: <Rows3 size={15} />, label: t("table.deleteRow"), edit: "deleteRow" },
    { icon: <BetweenVerticalStart size={15} />, label: t("table.addColumnLeft"), edit: "columnLeft" },
    { icon: <BetweenVerticalEnd size={15} />, label: t("table.addColumnRight"), edit: "columnRight" },
    { icon: <Columns3 size={15} />, label: t("docs.wysiwyg.deleteColumn"), edit: "deleteColumn" },
    { icon: <AlignLeft size={15} />, label: t("docs.wysiwyg.alignLeft"), edit: { align: align === "left" ? null : "left" }, pressed: align === "left" },
    { icon: <AlignCenter size={15} />, label: t("docs.wysiwyg.alignCenter"), edit: { align: align === "center" ? null : "center" }, pressed: align === "center" },
    { icon: <AlignRight size={15} />, label: t("docs.wysiwyg.alignRight"), edit: { align: align === "right" ? null : "right" }, pressed: align === "right" },
    { icon: <Pencil size={14} />, label: t("docs.wysiwyg.editTable"), run: onDialog },
  ];
  return (
    <div role="toolbar" aria-label={t("docs.wysiwyg.tableTools")} className="absolute z-10 flex items-center gap-0.5 rounded-lg border border-line bg-canvas p-0.5 shadow-sm" style={{ top: Math.max(0, rect.top - box.top - 34), left: Math.max(0, rect.left - box.left) }} data-table-tools="">
      {tools.map((tool) => (
        <button
          key={tool.label}
          type="button"
          tabIndex={-1}
          aria-label={tool.label}
          title={tool.label}
          aria-pressed={tool.pressed}
          className={cn("grid h-7 w-7 place-items-center rounded-md text-muted hover:bg-panel hover:text-ink", tool.pressed && "bg-accent-soft text-ink")}
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => (tool.edit !== undefined ? onEdit(tool.edit) : tool.run?.())}
        >
          {tool.icon}
        </button>
      ))}
    </div>
  );
}

/** M151: inline math in a line: KaTeX, or its TeX in the error colour when KaTeX cannot read it (never throws). */
function InlineMathView({ tex }: { tex: string }) {
  const [katex, setKatex] = useState<Awaited<ReturnType<typeof loadKatex>> | null>(null);
  useEffect(() => {
    let live = true;
    loadKatex().then((module) => live && setKatex(() => module), () => {});
    return () => {
      live = false;
    };
  }, []);
  let html: string | null = null;
  let failed = !tex.trim();
  if (katex && !failed) {
    try {
      html = katex.renderToString(tex, { displayMode: false, throwOnError: true, trust: false, strict: "ignore", maxSize: 20, maxExpand: 300, output: "htmlAndMathml" });
      if (!mathFits(html)) throw new Error("too tall"); // a negative \raisebox (MathView.tsx mathFits)
    } catch {
      failed = true;
    }
  }
  if (html) return <span className="math-inline" dangerouslySetInnerHTML={{ __html: html }} />;
  return <code className={cn("pe-math-source", failed && katex && "text-danger")} data-math={failed && katex ? "error" : "loading"}>{tex || "TeX"}</code>;
}

/** M151: the TeX of an inline formula, with its drawing under the field; Enter, Esc or a click outside closes it. */
function MathBox({ rect, tex, onClose }: { rect: DOMRect; tex: string; onClose: (tex: string) => void }) {
  const [value, setValue] = useState(tex);
  const latest = useRef(value);
  latest.current = value;
  return (
    <FloatingBox rect={rect} onClose={() => onClose(latest.current)} width={320}>
      <form className="flex flex-col gap-1.5 p-1" onSubmit={(event) => { event.preventDefault(); onClose(value); }}>
        <input autoFocus value={value} onChange={(event) => setValue(event.target.value)} placeholder="x^2 + y^2" aria-label={t("docs.wysiwyg.mathTex")} spellCheck={false} className="min-w-0 rounded-md border border-line bg-canvas px-2 py-1 font-mono text-sm outline-none focus:border-accent" />
        <div className="min-h-7 overflow-x-auto px-1 text-sm" aria-live="polite">{value.trim() ? <InlineMathView tex={value} /> : <span className="text-xs text-muted">{t("docs.wysiwyg.mathEmptyRemoves")}</span>}</div>
      </form>
    </FloatingBox>
  );
}

type DateRowKey = "today" | "tomorrow" | "nextMonday" | "pick" | "typed";

/** M233: what the `@` menu's date rows answer to (their words in the three languages and in kana / romaji). */
const DATE_WORDS: Record<Exclude<DateRowKey, "typed">, readonly string[]> = {
  today: ["今日", "きょう", "kyou", "today", "今天"],
  tomorrow: ["明日", "あした", "ashita", "tomorrow", "明天"],
  nextMonday: ["来週", "らいしゅう", "raishuu", "next", "monday", "月曜", "下周"],
  pick: ["日付", "ひづけ", "hiduke", "date", "日期"],
};

/**
 * M233 (WIKI.md §34.24): the `@` menu's dates — all four with nothing typed, those whose words start with what is typed
 * (two letters at least in the Latin alphabet: `@h` is someone's name being typed), or the date typed (`@2026-12-04`,
 * `@2026-12-04 15:00`).
 */
function dateRows(query: string, now: Date): Array<Extract<MentionRow, { kind: "date" }>> {
  const typed = typedDate(query);
  if (typed) return [{ kind: "date", key: "typed", value: typed }];
  const q = query.trim().toLowerCase();
  if (/^[a-z]$/.test(q)) return [];
  const values: Record<Exclude<DateRowKey, "typed">, string> = {
    today: localValue(now, false),
    tomorrow: localValue(new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1), false),
    nextMonday: localValue(nextMonday(now), false),
    pick: localValue(now, false),
  };
  return (Object.keys(DATE_WORDS) as Array<Exclude<DateRowKey, "typed">>)
    .filter((key) => q === "" || DATE_WORDS[key].some((word) => word.startsWith(q)))
    .map((key) => ({ kind: "date", key, value: values[key] }));
}

function dateRowLabel(row: Extract<MentionRow, { kind: "date" }>): string {
  switch (row.key) {
    case "today":
      return t("dateMention.today");
    case "tomorrow":
      return t("dateMention.tomorrow");
    case "nextMonday":
      return t("dateMention.nextMonday");
    case "pick":
      return t("dateMention.pick");
    case "typed":
      return t("dateMention.typed", { date: dateTitle(row.value, localZone(), getLocale()) });
  }
}

/** How tall the window is for the boxes and menus: what the keyboard leaves of it on a phone (the visual viewport). */
function viewportHeight(): number {
  return window.visualViewport?.height ?? window.innerHeight;
}

/** A page's title as a link or embed label (brackets would end the link). */
function linkLabel(title: string): string {
  return title.replace(/[[\]]/g, (c) => (c === "[" ? "［" : "］")).replace(/\s*\n\s*/g, " ").trim() || t("docs.untitled");
}

/** How deep in callouts and toggles the caret is (they nest two deep). */
function containerDepth(editor: Editor | null): number {
  if (!editor) return 0;
  const { $from } = editor.state.selection;
  let depth = 0;
  for (let d = $from.depth; d > 0; d--) if ($from.node(d).type.name === "callout" || $from.node(d).type.name === "toggle") depth++;
  return depth;
}

/** ⌘⇧ (macOS) or Ctrl+Shift+ (the others), before an arrow. */
const moveKeys = () => (modKey() === "⌘" ? "⌘⇧" : "Ctrl+Shift+");

type BlockMenuAction = "select" | "duplicate" | "delete" | "up" | "down" | TurnKey;

/**
 * The ⋮⋮ handle's menu: turn into (lines; M155: with the `/` menu's icons; M156: toggles and toggle headings too),
 * M156 a callout's colour, select (M154), duplicate, delete, move up / down.
 */
function BlockMenu({ node, canWrap, onPick, onColor }: { node: PMNode | null; canWrap: boolean; onPick: (action: BlockMenuAction) => void; onColor: (color: CalloutTone | null) => void }) {
  const kinds = turnOptions(node, canWrap);
  const item = "flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-sm hover:bg-panel focus-visible:bg-panel focus-visible:outline-none";
  const menu = useRef<HTMLDivElement>(null);
  useEffect(() => menu.current?.querySelector<HTMLButtonElement>("button")?.focus(), []);
  return (
    <div ref={menu} role="menu" aria-label={t("docs.wysiwyg.blockMenu")} className="max-h-[70vh] overflow-y-auto" onKeyDown={(event) => stepMenuFocus(menu.current, event)}>
      {kinds.length > 0 && (
        <>
          <div className="px-2 pb-0.5 pt-1 text-[11px] font-semibold text-muted">{t("docs.wysiwyg.turnInto")}</div>
          {kinds.map((kind) => (
            <button key={kind.key} type="button" role="menuitem" className={item} onClick={() => onPick(kind.key)}>
              <span className="text-muted" aria-hidden="true">{slashIcon(kind.key, 14)}</span> {t(kind.label)}
            </button>
          ))}
          <div className="my-1 border-t border-line" />
        </>
      )}
      {node?.type.name === "callout" && (
        <>
          <CalloutColors current={(node.attrs.color as CalloutTone | null) ?? null} onPick={onColor} />
          <div className="my-1 border-t border-line" />
        </>
      )}
      <button type="button" role="menuitem" className={item} onClick={() => onPick("select")}><BoxSelect size={14} /> {t("docs.wysiwyg.select")}<span className="ml-auto text-xs text-muted">Esc</span></button>
      <button type="button" role="menuitem" className={item} onClick={() => onPick("duplicate")}><Copy size={14} /> {t("docs.wysiwyg.duplicate")}<span className="ml-auto text-xs text-muted">{modKey()}D</span></button>
      <button type="button" role="menuitem" className={item} onClick={() => onPick("up")}><ArrowUp size={14} /> {t("docs.wysiwyg.moveUp")}<span className="ml-auto text-xs text-muted">{moveKeys()}↑</span></button>
      <button type="button" role="menuitem" className={item} onClick={() => onPick("down")}><ArrowDown size={14} /> {t("docs.wysiwyg.moveDown")}<span className="ml-auto text-xs text-muted">{moveKeys()}↓</span></button>
      <button type="button" role="menuitem" className={cn(item, "text-danger")} onClick={() => onPick("delete")}><Trash2 size={14} /> {t("docs.wysiwyg.deleteBlock")}</button>
    </div>
  );
}

/** M156: each colour's name (keys written out: the phones' bundle keeps only the keys its modules name). */
const TONE_LABELS: Record<CalloutTone, MessageKey> = {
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

/**
 * M156 (WIKI.md §32): a callout's colours (Notion's palette, `tone=<name>`): 「既定」 (the icon's) and nine swatches, the
 * current one checked.
 */
function CalloutColors({ current, onPick }: { current: CalloutTone | null; onPick: (color: CalloutTone | null) => void }) {
  return (
    <div role="group" aria-label={t("docs.callout.color")} className="px-1 pb-1">
      <div className="px-1 pb-1 pt-1 text-[11px] font-semibold text-muted">{t("docs.callout.color")}</div>
      <div className="flex flex-wrap gap-1">
        {[null, ...CALLOUT_TONES].map((tone) => (
          <button
            key={tone ?? "default"}
            type="button"
            role="menuitemradio"
            aria-checked={tone === current}
            aria-label={t(tone ? TONE_LABELS[tone] : "docs.callout.toneDefault")}
            title={t(tone ? TONE_LABELS[tone] : "docs.callout.toneDefault")}
            data-callout-color={tone ?? ""}
            className={cn("callout grid h-6 w-6 place-items-center rounded-md text-[10px] text-muted", tone === current && "ring-2 ring-accent")}
            data-tone={tone ?? "gray"}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => onPick(tone)}
          >
            {tone ? "" : "A"}
          </button>
        ))}
      </div>
    </div>
  );
}

function newTableFor(): Table {
  return { align: [null, null, null], header: [1, 2, 3].map((n) => t("table.newColumn", { n })), rows: [["", "", ""], ["", "", ""]] };
}
