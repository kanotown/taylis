/**
 * 2026-12-21 (docs/MOBILE_UI.md §37): a place's link, `<server>/<key>` (permalink.ts parsePlaceLink): its name and icon
 * where a message shows it as a chip and where the app says it is not there. The same names and icons as the rail.
 */
import { AlarmClock, Bell, BookOpen, Bookmark, CalendarDays, DoorOpen, FileText, Files, GraduationCap, HardDrive, ListTodo, type LucideIcon, MessageCircle, MessagesSquare, Newspaper, NotebookPen, NotebookText, Package, Sparkles, Ticket, Timer, Zap } from "lucide-react";

import { t, type MessageKey } from "../i18n";

const PLACES: Readonly<Record<string, { name: MessageKey; icon: LucideIcon }>> = {
  dms: { name: "places.dms", icon: MessageCircle },
  threads: { name: "nav.threads", icon: MessagesSquare },
  activity: { name: "nav.activity", icon: Bell },
  saved: { name: "nav.saved", icon: Bookmark },
  drafts: { name: "nav.drafts", icon: FileText },
  reminders: { name: "nav.reminders", icon: AlarmClock },
  files: { name: "nav.files", icon: Files },
  drive: { name: "nav.drive", icon: HardDrive },
  canvases: { name: "nav.canvases", icon: NotebookText },
  docs: { name: "nav.docs", icon: BookOpen },
  calendar: { name: "nav.calendar", icon: CalendarDays },
  tasks: { name: "nav.tasks", icon: ListTodo },
  deadlines: { name: "nav.deadlines", icon: Timer },
  reservations: { name: "nav.reservations", icon: Ticket },
  lending: { name: "nav.lending", icon: Package },
  attendance: { name: "nav.attendance", icon: DoorOpen },
  actions: { name: "nav.actions", icon: Zap },
  "times-feed": { name: "sidebar.timesFeed", icon: Newspaper },
  "my-times": { name: "places.myTimes", icon: NotebookPen },
  related: { name: "nav.related", icon: GraduationCap },
  "ai-jobs": { name: "nav.aiJobs", icon: Sparkles },
};

/** The place's name as the rail shows it (the key itself for one this client does not know). */
export function placeName(key: string): string {
  const place = PLACES[key];
  return place ? t(place.name) : key;
}

export function PlaceIcon({ place, size }: { place: string; size: number }) {
  const Icon = PLACES[place]?.icon ?? MessageCircle;
  return <Icon size={size} />;
}
