/**
 * 2026-12-10 (docs/DRIVE.md §13.4): the browser's address of a place in 「ドライブ」, by names, and back.
 *
 *   /drive                         「ドライブ」 as the rail opens it
 *   /drive/lab/<folder>/…/<file>   研究室ドライブ
 *   /drive/my/…                    マイドライブ
 *   /drive/c/<channel>/…           a channel's drive (its name)
 *
 * Each segment is a stored name (encodeURIComponent; `/` never is one). The server finds the item by names as they clash
 * (NFC, case folded: GET /drive/locations/{id}/lookup). A rename or a move changes the address: `/d/<id>` stays the
 * link that follows the item.
 */
import type { DriveLocationOut } from "../api/types";

export type DriveAddressPlace = { place: "lab" } | { place: "my" } | { place: "channel"; name: string };
export type DriveAddressTarget = DriveAddressPlace & { path: string[] };

/** The address of a folder (`names`: below the location's root) or, with `file`, of a file in it. */
export function driveAddress(location: Pick<DriveLocationOut, "kind" | "name">, names: readonly string[], file: string | null = null): string {
  const prefix = location.kind === "workspace" ? ["lab"] : location.kind === "user" ? ["my"] : ["c", location.name];
  return "/drive/" + [...prefix, ...names, ...(file ? [file] : [])].map(encodeURIComponent).join("/");
}

/** The place and the names an address (its segments after `/drive`, decoded) asks for; null for an unknown place. */
export function parseDriveAddress(segments: readonly string[]): DriveAddressTarget | null {
  const [head, ...rest] = segments;
  switch (head?.toLowerCase()) {
    case "lab":
      return { place: "lab", path: rest };
    case "my":
      return { place: "my", path: rest };
    case "c":
      return rest[0] ? { place: "channel", name: rest[0], path: rest.slice(1) } : null;
    default:
      return null;
  }
}

/** The location an address's place stands for, among those listed (a channel by its name, case aside). */
export function addressLocation(target: DriveAddressPlace, locations: readonly DriveLocationOut[]): DriveLocationOut | null {
  if (target.place === "lab") return locations.find((loc) => loc.kind === "workspace") ?? null;
  if (target.place === "my") return locations.find((loc) => loc.kind === "user") ?? null;
  const name = target.name.toLowerCase();
  return locations.find((loc) => loc.kind === "channel" && loc.name.toLowerCase() === name) ?? null;
}
