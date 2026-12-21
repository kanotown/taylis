/** The browser build's entry URLs (M12j): a message permalink, a canvas link (M44), a Docs page (M121), a calendar event (CALENDAR.md §11), a drive item (M165), an equipment item's label (M173, `/eq/`), a task (M198, `/t/`, the MCP tools' link), an invite link opened in a browser, a place (`/<key>`, MOBILE_UI.md §37), or (M195-2) an AI app's sign-in waiting for my answer (`/connect/<id>`). */

import { PLACE_LINK_KEYS } from "./permalink";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const TOKEN = /^[A-Za-z0-9_-]{20,128}$/;

export type EntryRoute =
  | { kind: "message"; id: string }
  | { kind: "canvas"; id: string }
  | { kind: "page"; id: string }
  | { kind: "event"; id: string }
  | { kind: "drive"; id: string }
  | { kind: "driveHome" }
  | { kind: "drivePath"; segments: string[] }
  | { kind: "equipment"; id: string }
  | { kind: "task"; id: string }
  | { kind: "invite"; token: string }
  | { kind: "connect"; id: string }
  | { kind: "place"; key: string };

/** What `location.pathname` asks for; null for the app root or anything unknown. */
export function parseEntryPath(pathname: string): EntryRoute | null {
  const parts = pathname.split("/").filter(Boolean);
  // 2026-12-10 (docs/DRIVE.md §13.4): `<server>/drive`, 「ドライブ」 itself (a bookmark), and `/drive/lab/<folder>/…`, a
  // place in it by names (drive/address.ts); the address stays while the drive is on screen.
  if (parts[0]?.toLowerCase() === "drive") {
    if (parts.length === 1) return { kind: "driveHome" };
    try {
      return { kind: "drivePath", segments: parts.slice(1).map((part) => decodeURIComponent(part)) };
    } catch {
      return { kind: "driveHome" }; // a broken escape: the drive itself
    }
  }
  // 2026-12-21 (docs/MOBILE_UI.md §37): a place's link, `<server>/<key>` (「リンクをコピー」 on a rail icon or a place row).
  if (parts.length === 1 && PLACE_LINK_KEYS.includes(parts[0]!.toLowerCase())) return { kind: "place", key: parts[0]!.toLowerCase() };
  if (parts.length !== 2) return null;
  // 2026-11-05: a link another app (a chat, a mail) linked with the closing mark after it (「…/m/<id>）」, `…/m/<id>.`)
  // asks for the id with that mark, encoded: the id is still the UUID it starts with, unless letters or digits run on.
  if (parts[0] !== "invite" && parts[1]!.length > 36 && /^[^0-9A-Za-z_-]/.test(parts[1]!.slice(36))) parts[1] = parts[1]!.slice(0, 36);
  if (parts[0] === "m" && UUID.test(parts[1]!)) return { kind: "message", id: parts[1]!.toLowerCase() };
  if (parts[0] === "c" && UUID.test(parts[1]!)) return { kind: "canvas", id: parts[1]!.toLowerCase() };
  if (parts[0] === "p" && UUID.test(parts[1]!)) return { kind: "page", id: parts[1]!.toLowerCase() };
  if (parts[0] === "e" && UUID.test(parts[1]!)) return { kind: "event", id: parts[1]!.toLowerCase() };
  // M165 (docs/DRIVE.md §13.1): a drive file or folder.
  if (parts[0] === "d" && UUID.test(parts[1]!)) return { kind: "drive", id: parts[1]!.toLowerCase() };
  // M173 (docs/LENDING.md §13.5): an equipment item, the QR code on its label (`/e/` is a calendar event's).
  if (parts[0] === "eq" && UUID.test(parts[1]!)) return { kind: "equipment", id: parts[1]!.toLowerCase() };
  // M198 (docs/MCP.md §12): a task, the link the MCP task tools give the AI.
  if (parts[0] === "t" && UUID.test(parts[1]!)) return { kind: "task", id: parts[1]!.toLowerCase() };
  if (parts[0] === "invite" && TOKEN.test(parts[1]!)) return { kind: "invite", token: parts[1]! };
  // M195-2 (docs/MCP.md §11.5): an AI app's sign-in, sent here by the server's /oauth/authorize (the consent page).
  if (parts[0] === "connect" && UUID.test(parts[1]!)) return { kind: "connect", id: parts[1]!.toLowerCase() };
  return null;
}
