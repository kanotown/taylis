/**
 * M153a (WIKI.md §30.3): the page editor's environment on Desktop / Web — the controller and the store behind the
 * PageEditorEnv interface (ui/pageEditorEnv.tsx). The components that need the controller (page chips, images, embeds,
 * custom emoji, the emoji picker) are drawn here, so PageEditor.tsx itself imports none of them and the same editor can
 * be bundled for the phones without the app.
 */
import { ApiError } from "../api/errors";
import type { AppController } from "../state/app";
import { BookmarkCard } from "./BookmarkCard";
import { DatabaseEmbed } from "./CanvasBody";
import { CanvasFile } from "./CanvasFile";
import { CanvasImage } from "./CanvasImage";
import { CustomEmojiImage } from "./customEmoji";
import { replaceShortcodes } from "./emoji";
import { EmojiPicker } from "./EmojiPicker";
import { aiBotIds } from "./mentions";
import { inline } from "./MessageBody";
import type { PageEditorEnv } from "./pageEditorEnv";
import { PageIcon } from "./PageIcon";
import { PageLinkChip } from "./PageLinkChip";
import type { DateReminders } from "./DateChip";

/**
 * M233 (WIKI.md §34.24): my reminders on a page's date chips (the reader's chips and the editor's). `flush`: the page's
 * edits saved first (the server needs the date in the head).
 */
export function pageDateReminders(controller: AppController, pageId: string, flush?: () => Promise<void> | void): DateReminders {
  const store = controller.store;
  return {
    subscribe: (listener) => store.subscribe(listener),
    version: () => store.version,
    mine: (value) => controller.pageReminders(pageId, value),
    set: async (value, at) => {
      await flush?.();
      return controller.setPageReminder(pageId, value, at);
    },
    remove: async (id) => {
      const row = store.reminders.get(id);
      if (row) await controller.closeReminder(row);
    },
  };
}

/** `pageId`: the page being edited (M222: the page an embed's page-only view belongs to). */
export function desktopPageEditorEnv(controller: AppController, pageId: string | null = null): PageEditorEnv {
  const store = controller.store;
  return {
    subscribe: (listener) => store.subscribe(listener),
    version: () => store.version,
    isCustomEmoji: (name) => store.customEmoji.has(name),
    people: () => ({ users: store.users, groups: store.groups, aiBotIds: aiBotIds(store), me: store.me?.id ?? null }),
    render: {
      pageLink: (id, label) => <PageLinkChip controller={controller} pageId={id} label={label || undefined} />,
      emoji: (md) => {
        const name = md.slice(1, -1);
        const custom = store.customEmoji.get(name);
        if (custom) return <CustomEmojiImage controller={controller} emoji={custom} size="1.375em" inline />;
        return <span>{replaceShortcodes(md)}</span>;
      },
      image: (attachmentId, alt, layout) => <CanvasImage controller={controller} attachmentId={attachmentId} alt={alt} width={layout?.width ?? null} align={layout?.align ?? null} caption={layout?.caption ?? true} />,
      bookmark: (url) => <BookmarkCard controller={controller} url={url} />,
      file: (attachmentId, name) => <CanvasFile controller={controller} attachmentId={attachmentId} name={name} />,
      embed: (databaseId, viewId, setView) => <DatabaseEmbed controller={controller} pageId={databaseId} viewId={viewId} hostPageId={pageId} onView={setView} />,
      calloutIcon: (icon) => (icon ? <span aria-hidden="true">{inline([{ kind: "text", text: icon }], store.users, { customEmoji: store.customEmoji, controller })}</span> : <span className="text-muted" aria-hidden="true">＋</span>),
      pageIcon: (icon, size) => <PageIcon controller={controller} icon={icon} size={size} />,
      emojiPicker: (onPick) => <EmojiPicker controller={controller} custom={[...store.customEmoji.values()]} onPick={onPick} />,
    },
    copyText: (text) => void controller.copyMessageText(text),
    showError: (error) => controller.setError(error),
    imageLimitError: () => new ApiError(400, "too_many_canvas_images", "Too many images"),
    uploadImage: async (file) => {
      const uploaded = await controller.uploadCanvasImage(file);
      return uploaded ? { id: uploaded.id } : null;
    },
    // M223: the same upload (pending until the save that names it binds it to the page, §4.10), any type.
    uploadFile: async (file) => {
      const uploaded = await controller.uploadCanvasImage(file);
      return uploaded ? { id: uploaded.id, filename: uploaded.filename } : null;
    },
    toolbar: "top",
    readOnly: () => false,
    // M233: the chips' 「リマインダー」 (the phones' bundle has no API: none there).
    dateReminders: pageId ? pageDateReminders(controller, pageId) : undefined,
  };
}
