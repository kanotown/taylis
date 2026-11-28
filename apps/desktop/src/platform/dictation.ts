import { isTauri, isWindows } from "./env";
import { t } from "../i18n";

/**
 * M194 (docs/MOBILE_UI.md §31): the composer's microphone starts the operating system's own dictation, which types what
 * is said into the focused field (src-tauri/src/dictation.rs: macOS' startDictation:, Windows' Win+H). Only the desktop
 * app on macOS and Windows: a page in a browser cannot start the OS's dictation (and Chrome's Web Speech API sends the
 * audio to Google, not for a lab's conversations), Linux has no system dictation, and a phone's keyboard has its own
 * microphone key.
 */
export type DictationOs = "mac" | "windows";

/** The OS whose dictation the button starts here; null where the button is not shown. */
export function dictationOs(): DictationOs | null {
  if (!isTauri() || typeof navigator === "undefined") return null;
  if (/Mac/.test(navigator.platform)) return "mac";
  if (isWindows()) return "windows";
  return null;
}

/** The button's name and tooltip: what it does, and the OS's own shortcut for the same. */
export function dictationLabel(os: DictationOs): string {
  return os === "mac" ? t("composer.dictation.mac") : t("composer.dictation.windows");
}

/** Starts the OS's dictation into the field that has focus (the caller focuses it first); rejects with the reason. */
export async function startDictation(): Promise<void> {
  const core = await import("@tauri-apps/api/core");
  await core.invoke("dictation_start");
}
