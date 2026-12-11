/** M115: the tests read the Japanese texts (the source language), whatever the machine's language is. */
import { afterEach } from "vitest";
import { setLocale } from "../src/i18n";

setLocale("ja");

// ui/ime.ts treats the keydown right after a compositionend as the IME's until the next keyup (or a short grace): a test
// that ends just after a compositionend must not hand that to the next test.
afterEach(() => {
  if (typeof document !== "undefined") document.dispatchEvent(new KeyboardEvent("keyup"));
});

// 2026-12-11 (MOBILE_UI.md §19.5): the main screen keeps its last screen for the next start, one tab too: a test's must not
// open the next test's screen (a test that restarts within itself keeps it).
afterEach(() => {
  if (typeof localStorage === "undefined") return;
  try {
    for (const key of Object.keys(localStorage)) if (key.startsWith("chikuwa.tabs.")) localStorage.removeItem(key);
  } catch {
    /* no storage */
  }
});
