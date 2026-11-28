/**
 * M193 (2026-11-28, 「回線が悪いと画像が読めず、再起動まで戻らない」): the network may be back. The sync engine's
 * connection came up again (AppController calls noteBackOnline) or the window's `online` event fired: what failed on
 * the network meanwhile (custom emoji, thumbnails) is asked for again, without a restart.
 */
const listeners = new Set<() => void>();
let installed = false;

export function onBackOnline(listener: () => void): () => void {
  install();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function noteBackOnline(): void {
  for (const listener of [...listeners]) {
    try {
      listener();
    } catch (err) {
      console.error("could not ask again after the network came back", err);
    }
  }
}

function install(): void {
  if (installed || typeof window === "undefined" || typeof window.addEventListener !== "function") return;
  installed = true;
  window.addEventListener("online", noteBackOnline);
}
