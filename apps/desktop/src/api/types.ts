// Domain types come from the shared OpenAPI document (openapi/openapi.json → src/api/schema.d.ts).
import type { components } from "./schema";

export type UserPublic = components["schemas"]["UserPublic"];
/**
 * M142 (docs/ROLES.md §2.1): `capabilities` is missing from a server before M142 (ui/roles.ts capabilitiesOf);
 * `times_notification_default` from one before 2026-10-30 (sync/notifications.ts timesLevel: "mentions").
 */
export type UserMe = Omit<components["schemas"]["UserMe"], "capabilities" | "times_notification_default" | "notify_digest"> & {
  capabilities?: string[];
  times_notification_default?: components["schemas"]["UserMe"]["times_notification_default"] | null;
  /** M192: a server before it sends none (the settings do not offer the summary). */
  notify_digest?: boolean;
};
export type TokenResponse = Omit<components["schemas"]["TokenResponse"], "user"> & { user: UserMe };
export type ChannelOut = components["schemas"]["ChannelOut"];
export type ChannelMergeOut = components["schemas"]["ChannelMergeOut"];
/** M49: a member's conversation's newest message as one line (MOBILE_UI.md §7.1). */
export type LastMessageOut = components["schemas"]["LastMessageOut"];
/** L9 (REVIEWS.md §2.2): a shared task made from a message (its chip). */
export type MessageTaskOut = components["schemas"]["MessageTaskOut"];
export type MessageOut = components["schemas"]["MessageOut"];
export type ReactionOut = components["schemas"]["ReactionOut"];
export type ReadStateOut = components["schemas"]["ReadStateOut"];
export type AttachmentOut = components["schemas"]["AttachmentOut"];
export type NotificationPreferenceOut = components["schemas"]["NotificationPreferenceOut"];
export type NotificationLevel = NotificationPreferenceOut["level"];
/** message.created / message.deleted payloads for thread replies (SYNC_PROTOCOL.md §6). */
export interface ParentThread {
  id: string;
  reply_count: number;
  last_reply_at: string | null;
  /** C3: the parent's repliers after the change (absent from older servers). */
  reply_user_ids?: string[];
  updated_seq: number;
  participant_ids?: string[];
}
export type HistoryOut = components["schemas"]["HistoryOut"];
export type DeltaOut = components["schemas"]["DeltaOut"];
/**
 * The calls fields; a server before M117 sends none of them, one before M130 no `in_app_calls` (calls off). M117's
 * `calls_enabled` / `meeting_base_url` are always false / null since M130 (docs/CALLS.md §11). CF1's
 * `channel_files_to_drive` (docs/CHANNEL_FILES.md §9) is missing from a server before CF1 too, and M195-1's
 * `mcp_enabled` / `mcp_allow_private` (docs/MCP.md) from a server before it (MCP off).
 */
type CallSettingsFields = "calls_enabled" | "meeting_base_url" | "in_app_calls" | "channel_files_to_drive" | "mcp_enabled" | "mcp_allow_private";
type ServerWorkspaceSettings = components["schemas"]["WorkspaceSettingsOut"];
type ServerAdminWorkspaceSettings = components["schemas"]["AdminWorkspaceSettingsOut"];
/** M88 (docs/MEMBERSHIP.md §3): the workspace switches every client follows; the admin form adds who changed them. */
export type WorkspaceSettingsOut = Omit<ServerWorkspaceSettings, CallSettingsFields> & Partial<Pick<ServerWorkspaceSettings, CallSettingsFields>>;
/** M241's `ai_member_tasks_enabled` (docs/AI.md §15.14) is missing from a server before it. */
type NewAdminSettingsFields = "in_app_calls_enabled" | "ai_member_tasks_enabled";
export type AdminWorkspaceSettingsOut = Omit<ServerAdminWorkspaceSettings, CallSettingsFields | NewAdminSettingsFields> &
  Partial<Pick<ServerAdminWorkspaceSettings, CallSettingsFields | NewAdminSettingsFields>>;
/**
 * M118: a server before it sends no `dm_pins` (no pins, and the pin actions are not offered); M130: one before it no
 * `active_calls`.
 */
export type BootstrapOut = Omit<components["schemas"]["BootstrapOut"], "dm_pins" | "closed_dms" | "workspace_settings" | "active_calls" | "me" | "channel_files_timezone"> & {
  /** CF5 (docs/CHANNEL_FILES.md §26): the zone of the 「投稿のファイル」 month folders; none before it (Asia/Tokyo). */
  channel_files_timezone?: string;
  /** M142: UserMe with `capabilities` optional (older servers). */
  me: UserMe;
  dm_pins?: string[];
  /** M141: a server before it sends none (nothing closed, and the close action is not offered). */
  closed_dms?: string[];
  workspace_settings?: WorkspaceSettingsOut | null;
  active_calls?: CallOut[];
};
/** M130 (docs/CALLS.md §5.2): an in-app call and who is in it. */
export type CallOut = components["schemas"]["CallOut"];
/** M117's POST /channels/{id}/calls answer (retired by M130: the server now always answers 409 calls_disabled). */
export type LegacyCallOut = { url: string; message: MessageOut };
/** `message.call`: an M117 server sends no `kind` (a meeting link, as `kind: "link"`). */
export type MessageCallOut = Omit<components["schemas"]["MessageCallOut"], "kind"> & { kind?: "livekit" | "link" };
export type WorkspaceSettingsUpdate = components["schemas"]["WorkspaceSettingsUpdate"];
/** M90 (docs/MEMBERSHIP.md §6): 「今いる人も全員入れる」, counted (dry run) or done. */
export type DefaultChannelsApplyOut = components["schemas"]["DefaultChannelsApplyOut"];
export type MemberOut = components["schemas"]["MemberOut"];
/** L4 (M31): owner / member, set by an owner or an admin. */
export type MemberRole = MemberOut["role"];
export type AckPendingOut = components["schemas"]["AckPendingOut"];
export type AckRemindOut = components["schemas"]["AckRemindOut"];
export type ChannelType = ChannelOut["type"];
export type ChannelUpdate = components["schemas"]["ChannelUpdate"];
/** M15a: "owners" = an announcement channel. */
export type PostingPolicy = ChannelOut["posting_policy"];

export type SearchHit = components["schemas"]["SearchHit"];
export type SearchOut = components["schemas"]["SearchOut"];
export type SearchFilters = components["schemas"]["SearchFilters"];
export type ReadMode = components["schemas"]["ReadMark"]["mode"];

/** Followed threads (THREADS.md §3). */
export type ThreadState = components["schemas"]["ThreadState"];
export type ThreadItem = components["schemas"]["ThreadItem"];
export type ThreadListOut = components["schemas"]["ThreadListOut"];
export type ThreadSummary = components["schemas"]["ThreadSummary"];
export type ThreadFilter = "all" | "unread";
/** POST /threads/read-all's answer and the threads.read_all payload (THREADS.md §3.2). */
export type ThreadsReadAllOut = components["schemas"]["ThreadsReadAllOut"];
/** thread.updated payload: the state plus why it changed (SYNC_PROTOCOL.md §6). */
export type ThreadUpdated = ThreadState & { reason: "reply" | "deleted" | "read" | "follow" };

/** Volatile WebSocket frames (SYNC_PROTOCOL.md §5.2, M11b). */
export type PresenceStatus = "online" | "away" | "offline";
/** What an avatar shows (PRESENCE.md §11): the frame's status, or 取り込み中 while the person's dnd_until is ahead. */
export type PresenceLook = PresenceStatus | "dnd";
export interface PresenceEntry {
  user_id: string;
  status: PresenceStatus;
}

/** Saved messages (M11c). */
export type BookmarkStateOut = components["schemas"]["BookmarkStateOut"];
export type BookmarkItem = components["schemas"]["BookmarkItem"];
export type BookmarkListOut = components["schemas"]["BookmarkListOut"];

/** L8 (TIMES_FEED.md): the Times feed's page and what 「すべて既読にする」 reads. */
export type TimesFeedOut = components["schemas"]["TimesFeedOut"];
export type ReadAllScope = components["schemas"]["ReadAllIn"]["scope"];

/**
 * Administration (M11e). M242 (docs/SIGN_IN.md §16.6): `joined_by_invite` (made with an invite link, not a recovery
 * link; null for a manager) is missing from a server before it.
 */
export type AdminUserOut = components["schemas"]["AdminUserOut"];
/** M116 (docs/ANALYTICS.md §4): the administrators' analytics. */
export type AnalyticsOverviewOut = components["schemas"]["AnalyticsOverviewOut"];
export type AnalyticsMemberOut = components["schemas"]["AnalyticsMemberOut"];
export type AnalyticsMembersOut = components["schemas"]["AnalyticsMembersOut"];
export type AnalyticsMemberSort = "name" | "role" | "status" | "created_at" | "last_login_at" | "last_active_at" | "messages_30d";
export interface AnalyticsMembersQuery {
  sort?: AnalyticsMemberSort;
  order?: "asc" | "desc";
  status?: "active" | "deactivated";
  inactive_days?: number;
  q?: string;
  limit?: number;
  offset?: number;
}
export type AdminUserCreate = components["schemas"]["AdminUserCreate"];
export type AdminUserCreated = components["schemas"]["AdminUserCreated"];
export type AdminUserUpdate = components["schemas"]["AdminUserUpdate"];
export type TemporaryPasswordOut = components["schemas"]["TemporaryPasswordOut"];

/** Link previews (M11g). */
export type LinkPreviewOut = components["schemas"]["LinkPreviewOut"];
/** M185 (docs/LINK_PREVIEWS.md §3): a linked message as the reader may see it (`POST /messages/previews`). */
export type MessagePreviewOut = components["schemas"]["MessagePreviewOut"];
export type MessagePreviewsOut = components["schemas"]["MessagePreviewsOut"];

/** Recent mentions (M11h). */
export type MentionListOut = components["schemas"]["MentionListOut"];

/** Files list (M11i). */
export type FileItem = components["schemas"]["FileItem"];
export type FileListOut = components["schemas"]["FileListOut"];

/** Starred channels and 「すべて既読にする」 (M12a). */
export type FavoriteStateOut = components["schemas"]["FavoriteStateOut"];
/** M118: PUT / DELETE /channels/{id}/dm-pin. */
export type DmPinStateOut = components["schemas"]["DmPinStateOut"];
/** M141: PUT / DELETE /channels/{id}/close (「会話を閉じる」). */
export type DmCloseStateOut = components["schemas"]["DmCloseStateOut"];
export type ChannelReadStateOut = components["schemas"]["ChannelReadStateOut"];

/** Moderation (M104, docs/MODERATION.md): blocks, message reports, account deletion. */
export type BlockStateOut = components["schemas"]["BlockStateOut"];
export type BlockOut = components["schemas"]["BlockOut"];
export type ReportCreate = components["schemas"]["ReportCreate"];
export type ReportReason = ReportCreate["reason"];
export type ReportAck = components["schemas"]["ReportAck"];
/** M142: `snapshot_hidden` (docs/ROLES.md §4.3) is missing from older servers. */
export type AdminReportOut = Omit<components["schemas"]["AdminReportOut"], "snapshot_hidden"> & { snapshot_hidden?: boolean };
/** M119 (docs/MODERATION.md §3.1): a report of a person or of anything else, or feedback (POST /reports). */
export type GeneralReportCreate = components["schemas"]["GeneralReportCreate"];
export type ReportCategory = GeneralReportCreate["category"];
export type GeneralReportAck = components["schemas"]["GeneralReportAck"];
export type AccountDeletion = components["schemas"]["AccountDeletion"];

/** PATCH /users/me body (M11d, M12c). */
export type UserUpdate = components["schemas"]["UserUpdate"];
/** PUT /users/me/presence (docs/PRESENCE.md §11): the quick status menu's choice. */
export type PresenceUpdate = components["schemas"]["PresenceUpdate"];
export type PresenceChoice = PresenceUpdate["status"];
export type DndDuration = NonNullable<PresenceUpdate["duration"]>;

/** Scheduled messages (M12d). */
export type ScheduledOut = components["schemas"]["ScheduledOut"];
export type ScheduledCreate = components["schemas"]["ScheduledCreate"];

/** Recurring posts and collections (L6, M59, RECURRING.md). */
export type RecurringPostOut = components["schemas"]["RecurringPostOut"];
export type RecurringPostCreate = components["schemas"]["RecurringPostCreate"];
export type RecurringPostUpdate = components["schemas"]["RecurringPostUpdate"];
export type RecurringRunOut = components["schemas"]["RecurringRunOut"];
export type WeeklySchedule = components["schemas"]["WeeklySchedule"];
export type MonthlySchedule = components["schemas"]["MonthlySchedule"];
export type RecurringSchedule = WeeklySchedule | MonthlySchedule;
export type CollectSpec = components["schemas"]["CollectSpec"];
export type CollectionOut = components["schemas"]["CollectionOut"];

/** Channel feeds: RSS / Atom posted into a channel by its 「RSS」 bot (M97, docs/FEEDS.md). */
export type FeedOut = components["schemas"]["FeedOut"];
export type FeedCreate = components["schemas"]["FeedCreate"];
export type FeedUpdate = components["schemas"]["FeedUpdate"];
export type FeedBotOut = components["schemas"]["FeedBotOut"];
export type FeedBotUpdate = components["schemas"]["FeedBotUpdate"];

/** Reservation pools: the workspace's shared seats, booked by the hour or queued for (M99, M112, docs/RESERVATIONS.md). */
export type PoolOut = components["schemas"]["PoolOut"];
export type PoolCreate = components["schemas"]["PoolCreate"];
export type PoolUpdate = components["schemas"]["PoolUpdate"];
export type ReservationOut = components["schemas"]["ReservationOut"];
export type TodoOut = components["schemas"]["TodoOut"];
/** `reservation.notice` (ws-events.json): a new activity item about reservations for me. */
export interface ReservationNotice {
  item_id: string;
  pool_id: string;
  reservation_id: string | null;
  text: string;
  operator: boolean;
  at: string;
}

/** Workflows: forms that post a message (M94, docs/WORKFLOWS.md). */
export type WorkflowOut = components["schemas"]["WorkflowOut"];
export type WorkflowCreate = components["schemas"]["WorkflowCreate"];
export type WorkflowUpdate = components["schemas"]["WorkflowUpdate"];
export type WorkflowField = components["schemas"]["WorkflowField"];
export type WorkflowFieldType = WorkflowField["type"];
export type FieldDefault = components["schemas"]["FieldDefault"];
export type WorkflowTemplateOut = components["schemas"]["WorkflowTemplateOut"];
export type WorkflowSubmit = components["schemas"]["WorkflowSubmit"];
export type MessageWorkflowOut = components["schemas"]["MessageWorkflowOut"];

/** Reminders (M12e). */
export type ReminderOut = components["schemas"]["ReminderOut"];
export type ReminderCreate = components["schemas"]["ReminderCreate"];
/** M233 (WIKI.md §34.24): a reminder on a page's date mention. */
export type PageReminderCreate = components["schemas"]["PageReminderCreate"];

/** Custom emoji (M12f). */
export type CustomEmojiOut = components["schemas"]["CustomEmojiOut"];
/** M100 (docs/EMOJI.md): packs with their own picker tab, text emoji, the pack import. */
export type EmojiPackOut = components["schemas"]["EmojiPackOut"];
export type EmojiPackImportOut = components["schemas"]["EmojiPackImportOut"];
export type TextEmojiCreate = components["schemas"]["TextEmojiCreate"];
export type CustomEmojiUpdate = components["schemas"]["CustomEmojiUpdate"];
export type TextEmojiColor = NonNullable<CustomEmojiOut["color"]>;

/** Invite links (M12h). M214: `kind` (join / recover) is missing from a server before it (= join). */
export type InviteKind = components["schemas"]["InviteOut"]["kind"];
export type InviteOut = Omit<components["schemas"]["InviteOut"], "kind"> & { kind?: InviteKind };
export type InviteCreate = components["schemas"]["InviteCreate"];
export type InviteCreated = Omit<components["schemas"]["InviteCreated"], "invite"> & { invite: InviteOut };
/** M214 (docs/SIGN_IN.md §5.6): `kind`, `account` (recover) and `methods`; a server before it sends none (a join with a password). */
export type InvitePreviewOut = Omit<components["schemas"]["InvitePreviewOut"], "kind"> & { kind?: InviteKind };
export type InviteMethodsOut = components["schemas"]["InviteMethodsOut"];
export type InviteAccept = components["schemas"]["InviteAccept"];
export type InviteRecover = components["schemas"]["InviteRecover"];

/**
 * Sign-in methods and Google sign-in (M48, docs/SSO.md). M214: `google.personal` and `apple` are missing from a server
 * before it (= off).
 */
type ServerProviderMethod = components["schemas"]["ProviderMethod"];
export type AuthMethodsOut = Omit<components["schemas"]["AuthMethodsOut"], "google"> & {
  google: Omit<ServerProviderMethod, "personal"> & { personal?: ServerProviderMethod["personal"] };
};
/** M214 (docs/SIGN_IN.md §5.5 and §5.7): a claim ticket with this app's verifier, and what it proves. */
export type SsoClaim = components["schemas"]["SsoClaim"];
export type TicketInfoOut = components["schemas"]["TicketInfoOut"];
/** 「ログイン方法」: my password and external accounts, and until when this session may change them. */
export type SignInMethodsOut = components["schemas"]["SignInMethodsOut"];
export type IdentityOut = components["schemas"]["IdentityOut"];
export type ReauthRequest = components["schemas"]["ReauthRequest"];
export type ReauthOut = components["schemas"]["ReauthOut"];
/** The administrators' list's summary of someone's methods (docs/SIGN_IN.md §5.8). */
export type SignInMethodKind = NonNullable<components["schemas"]["AdminUserOut"]["sign_in_methods"]>[number];
/** M242 (docs/SIGN_IN.md §16.6): what merging a new invited account (source) into an old one (target) would do. */
export type MergeChannelRef = components["schemas"]["MergeChannelOut"];
export type AccountMergePreviewOut = components["schemas"]["AccountMergePreviewOut"];
export type SignInReminderOut = components["schemas"]["SignInReminderOut"];

/** Two-factor authentication (M12i). */
export type TotpStatusOut = components["schemas"]["TotpStatusOut"];
export type TotpSetupOut = components["schemas"]["TotpSetupOut"];
export type TotpEnabledOut = components["schemas"]["TotpEnabledOut"];
/** M40: GET /auth/sessions — my signed-in devices, `current` = this one. */
export type SessionOut = components["schemas"]["SessionOut"];

/** User groups (M12k). */
export type GroupOut = components["schemas"]["GroupOut"];
export type GroupCreate = components["schemas"]["GroupCreate"];
export type GroupUpdate = components["schemas"]["GroupUpdate"];

/** The lab roster (M23). */
export type LabProfileOut = components["schemas"]["LabProfileOut"];
export type LabProfilePut = components["schemas"]["LabProfilePut"];
export type MyLabProfileUpdate = components["schemas"]["MyLabProfileUpdate"];
export type Affiliation = LabProfileOut["affiliation"];
export type FacultyRank = NonNullable<LabProfileOut["rank"]>;
export type Grade = NonNullable<LabProfileOut["grade"]>;
/** L7 (M32): the roster line an invite link gives, and what the acceptance screen shows of it. */
export type LabPreset = components["schemas"]["LabPreset"];
export type InviteLabPreview = components["schemas"]["InviteLabPreview"];
/** L7 (M32): the yearly rollover. */
/** M214: `org_google_only` is missing from a server before it (no reminder offered). */
export type RolloverPreviewItem = Omit<components["schemas"]["RolloverPreviewItem"], "org_google_only"> & { org_google_only?: boolean };
export type RolloverPreviewOut = Omit<components["schemas"]["RolloverPreviewOut"], "items"> & { items: RolloverPreviewItem[] };
export type RolloverApply = components["schemas"]["RolloverApply"];
export type RolloverItem = components["schemas"]["RolloverItem"];
export type RolloverAction = RolloverItem["action"];
export type RolloverOut = components["schemas"]["RolloverOut"];

/** Incoming webhooks (M13a). */
export type WebhookOut = components["schemas"]["WebhookOut"];
export type WebhookCreate = components["schemas"]["WebhookCreate"];
export type WebhookUpdate = components["schemas"]["WebhookUpdate"];
export type WebhookCreated = components["schemas"]["WebhookCreated"];

/** 在室状況 (M140, docs/PRESENCE.md). */
export type AttendanceBoardOut = components["schemas"]["AttendanceBoardOut"];
export type AttendanceStateOut = components["schemas"]["AttendanceStateOut"];
export type AttendanceEntryOut = components["schemas"]["AttendanceEntryOut"];
export type AttendanceKind = AttendanceStateOut["kind"];
export type AttendanceColor = AttendanceStateOut["color"];
export type AttendanceStateCreate = components["schemas"]["AttendanceStateCreate"];
export type AttendanceStateUpdate = components["schemas"]["AttendanceStateUpdate"];
/** M240 (docs/PRESENCE.md §12): an administrator's state takes a place (「日立」) too. */
export type AttendanceWorkspaceStateCreate = components["schemas"]["AttendanceWorkspaceStateCreate"];
export type AttendanceWorkspaceStateUpdate = components["schemas"]["AttendanceWorkspaceStateUpdate"];
export type AttendanceHomePlaceOut = components["schemas"]["AttendanceHomePlaceOut"];
export type AttendanceLogPage = components["schemas"]["AttendanceLogPage"];
export type AttendanceLogOut = components["schemas"]["AttendanceLogOut"];
export type AttendanceAdminSettingsOut = components["schemas"]["AttendanceAdminSettingsOut"];
export type AttendanceSettingsUpdate = components["schemas"]["AttendanceSettingsUpdate"];
export type AttendancePersonalRule = AttendanceAdminSettingsOut["personal_rule"];
export type AttendanceIntegrationOut = components["schemas"]["AttendanceIntegrationOut"];
export type AttendanceIntegrationCreate = components["schemas"]["AttendanceIntegrationCreate"];
export type AttendanceIntegrationUpdate = components["schemas"]["AttendanceIntegrationUpdate"];
export type AttendanceIntegrationCreated = components["schemas"]["AttendanceIntegrationCreated"];
export type AttendanceTokenOut = components["schemas"]["AttendanceTokenOut"];
export type AttendanceDeliveryOut = components["schemas"]["AttendanceDeliveryOut"];

/** M143 (docs/ACTIONS.md): 操作ボタン, buttons that send one signed request to an outside relay. */
export type ActionListOut = components["schemas"]["ActionListOut"];
export type ActionOut = components["schemas"]["ActionOut"];
export type ActionInvokeOut = components["schemas"]["ActionInvokeOut"];
export type ActionAdminOut = components["schemas"]["ActionAdminOut"];
export type ActionCreate = components["schemas"]["ActionCreate"];
export type ActionUpdate = components["schemas"]["ActionUpdate"];
export type ActionSettingsOut = components["schemas"]["ActionSettingsOut"];
export type ActionSettingsUpdate = components["schemas"]["ActionSettingsUpdate"];
export type ActionInvocationOut = components["schemas"]["ActionInvocationOut"];
export type ActionPressRole = ActionAdminOut["allowed_roles"][number];
export type ActionStatusOut = components["schemas"]["ActionStatusOut"];
export type ActionStatusListOut = components["schemas"]["ActionStatusListOut"];
export type ActionStatusValue = components["schemas"]["ActionStatusValue"];
export type ActionStatusTone = ActionStatusValue["tone"];
// M255 (docs/SITE_GATE.md §6): 外部サイトの門番.
export type SiteGateSettingsOut = components["schemas"]["SiteGateSettingsOut"];
export type SiteGateSettingsUpdate = components["schemas"]["SiteGateSettingsUpdate"];
export type SiteGateKeyOut = components["schemas"]["SiteGateKeyOut"];
export type SiteOut = components["schemas"]["SiteOut"];
export type SiteCreate = components["schemas"]["SiteCreate"];
export type SiteUpdate = components["schemas"]["SiteUpdate"];
export type MySitesOut = components["schemas"]["MySitesOut"];
export type SiteTicketOut = components["schemas"]["SiteTicketOut"];
// M256 (docs/SITE_GATE.md §11): share links.
export type SiteLinkOut = components["schemas"]["SiteLinkOut"];
export type SiteLinkCreate = components["schemas"]["SiteLinkCreate"];

/** Workspace roles (M13e adds guest). */
export type Role = components["schemas"]["AdminUserCreate"]["role"];

/**
 * Polls (M14b). `anonymous`, `counts` and `mine` came with M27: a server before it sends none of them, and rows stored
 * here before it lack them, so they are optional when read (ui/PollCard.tsx pollCounts / pollMine fall back).
 */
type ServerPoll = components["schemas"]["PollOut"];
/** M53 (SCHEDULING.md): a scheduling poll's fields; a server before M53 and rows stored before it have none. */
type SchedulePollFields = "kind" | "slots" | "tz" | "decided" | "answers" | "respondents" | "comments" | "my_answers" | "my_comment";
export type PollOut = Omit<ServerPoll, "anonymous" | "counts" | SchedulePollFields> & { anonymous?: boolean; counts?: number[] } & Partial<Pick<ServerPoll, SchedulePollFields>>;
export type PollCreate = components["schemas"]["PollCreate"];
/** M53: one candidate of a scheduling poll (a time, or a whole day) and the answers to it. */
export type ScheduleSlotIn = components["schemas"]["ScheduleSlotIn"];
export type ScheduleSlotOut = components["schemas"]["ScheduleSlotOut"];
export type SlotAnswersOut = components["schemas"]["SlotAnswersOut"];
export type PollAnswer = components["schemas"]["PollAnswerIn"]["answer"];
export type PollAnswersIn = components["schemas"]["PollAnswersIn"];
export type PollDecidedOut = components["schemas"]["PollDecidedOut"];

/** Edit history (M14c). */
export type MessageRevisionOut = components["schemas"]["MessageRevisionOut"];

/** Custom sidebar sections (M14f). */
export type SidebarSectionOut = components["schemas"]["SidebarSectionOut"];
/** The default sections' sorts (DATA_MODEL.md sidebar_sections 「並べ替え」). */
export type SidebarDefaultOut = components["schemas"]["SidebarDefaultOut"];
export type SidebarSort = SidebarDefaultOut["sort"];
export type DefaultSectionKey = SidebarDefaultOut["key"];

/** Links pinned to the top of a conversation (M15f). */
export type ChannelLinkOut = components["schemas"]["ChannelLinkOut"];

/** Message priority and acknowledgements (M15e). */
export type Priority = NonNullable<MessageOut["priority"]>;
export type AckOut = components["schemas"]["AckOut"];

/** Drafts shared by my devices (M15d); draft.updated adds `deleted` (then `body` is empty). */
export type DraftOut = components["schemas"]["DraftOut"];
export interface DraftUpdated extends DraftOut {
  deleted: boolean;
}
export type ServerInfoOut = components["schemas"]["ServerInfoOut"];
export type UnreadSummaryOut = components["schemas"]["UnreadSummaryOut"];

/** Post templates (M30); template.updated carries `{ template, deleted }`. */
export type TemplateOut = components["schemas"]["TemplateOut"];
export type TemplateCreate = components["schemas"]["TemplateCreate"];
export type TemplateUpdate = components["schemas"]["TemplateUpdate"];

/**
 * Activity, stage B (M39, MOBILE_UI.md §6.4 / §7.2): mentions of me, reactions to my messages (one item per message) and
 * replies in threads I follow, newest first, with one read position per person (`read_at`, only moves forward).
 */
export type ActivityItem = Omit<components["schemas"]["ActivityItem"], "id"> & {
  /** 2026-10-07: what PUT /activity/items/read takes; absent from a server before it (the item cannot be opened as read). */
  id?: string;
};
export type ActivityKind = ActivityItem["kind"];
export type ActivityListOut = Omit<components["schemas"]["ActivityListOut"], "items"> & { items: ActivityItem[] };
export type ActivitySummaryOut = components["schemas"]["ActivitySummaryOut"];
export type ActivityFilter = "all" | "mentions" | "reactions" | "threads";
/** reaction.added (audience = the message's author): someone reacted to my message. */
export interface ReactionAdded {
  channel_id: string;
  message_id: string;
  user_id: string;
  emoji: string;
  at: string;
}

/**
 * Canvases (CANVAS.md; the server in M41, this client in M43): Markdown documents of a conversation, saved whole with the
 * version they were written on and merged on the server (§4.4). The canvas.* events carry the metadata only (§4.6).
 */
export type CanvasMeta = components["schemas"]["CanvasMeta"];
export type CanvasOut = components["schemas"]["CanvasOut"];
export type CanvasPage = components["schemas"]["CanvasPage"];
export type CanvasCreate = components["schemas"]["CanvasCreate"];
export type CanvasUpdate = components["schemas"]["CanvasUpdate"];
export type CanvasSaveIn = components["schemas"]["ContentSave"];
export type CanvasSaveOut = components["schemas"]["SaveOut"];
export type CanvasConflict = components["schemas"]["ConflictOut"];
export type CanvasConflictDetails = components["schemas"]["CanvasConflictDetails"];
export type CanvasTemplateOut = components["schemas"]["CanvasTemplateOut"];
export type CanvasEditPolicy = CanvasMeta["edit_policy"];
export type CanvasOnConflict = "fail" | "ours" | "theirs" | "both";
/** M44: the history (§4.9), search (§4.8) and the administrators' templates (§4.12). */
export type CanvasRevisionMeta = components["schemas"]["RevisionMeta"];
export type CanvasRevisionOut = components["schemas"]["RevisionOut"];
export type CanvasRevisionPage = components["schemas"]["RevisionPage"];
export type CanvasSearchHit = components["schemas"]["CanvasSearchHit"];
export type CanvasSearchOut = components["schemas"]["CanvasSearchOut"];
export type CanvasTemplateCreate = components["schemas"]["CanvasTemplateCreate"];
export type CanvasTemplateUpdate = components["schemas"]["CanvasTemplateUpdate"];
/** canvas.updated: the new metadata and what changed ("content" | "title" | "settings" | "restore"). */
export interface CanvasUpdated {
  canvas: CanvasMeta;
  change: string;
}
/** canvas.deleted: moved to the trash. */
export interface CanvasDeleted {
  canvas_id: string;
  channel_id: string;
}
/** canvas.mentioned (M72, to me only): a save of the canvas newly mentions me (CANVAS.md §18.1). */
export interface CanvasMentioned {
  canvas_id: string;
  channel_id: string;
  /** The version that added the mention. */
  rev_id: string;
  title: string;
  by_user_id: string;
}
/**
 * M121 「ドキュメント」 (WIKI.md §14.2; the server in M120): the pages' tree, a page, its sharing, moving, the trash, the
 * history, search and the administrators' list. Code names are `wiki`; the UI says 「ドキュメント」.
 */
export type WikiLevel = "view" | "edit" | "full";
export type WikiPrincipalType = "workspace" | "group" | "user";
export type PageItem = components["schemas"]["PageItem"];
export type PageMeta = components["schemas"]["PageMeta"];
/** M228: `following` is absent from a server before it (read as not following). M236: `public_link` likewise. */
export type PageOut = Omit<components["schemas"]["PageOut"], "following" | "public_link"> & { following?: boolean; public_link?: boolean };
export type PageContent = components["schemas"]["PageContent"];
export type PageCreate = components["schemas"]["PageCreate"];
export type PageUpdate = components["schemas"]["PageUpdate"];
export type PageMove = components["schemas"]["PageMove"];
export type PageSaveIn = components["schemas"]["PageContentSave"];
export type PageSaveOut = components["schemas"]["PageSaveOut"];
export type PageConflictDetails = components["schemas"]["PageConflictDetails"];
export type PageRef = components["schemas"]["PageRef"];
export type PageCrumb = components["schemas"]["Crumb"];
export type WikiTreeOut = components["schemas"]["TreeOut"];
export type WikiChangesOut = components["schemas"]["ChangesOut"];
export type WikiMoveOut = components["schemas"]["MoveOut"];
export type WikiAccessChange = components["schemas"]["AccessChange"];
export type WikiAccessOut = components["schemas"]["AccessOut"];
export type WikiAccessUpdate = components["schemas"]["AccessUpdate"];
export type WikiGrantIn = components["schemas"]["GrantIn"];
export type WikiGrantOut = components["schemas"]["GrantOut"];
export type WikiEffectiveOut = components["schemas"]["EffectiveOut"];
export type PageRevisionMeta = components["schemas"]["PageRevisionMeta"];
export type PageRevisionOut = components["schemas"]["PageRevisionOut"];
export type PageRevisionPage = components["schemas"]["PageRevisionPage"];
export type PageSearchHit = components["schemas"]["PageSearchHit"];
export type PageSearchOut = components["schemas"]["PageSearchOut"];
export type AdminPageOut = components["schemas"]["AdminPageOut"];
// M212 / M213 (docs/NOTION_SYNC.md §2): the sync from Notion, 管理 → ドキュメント.
export type NotionSyncOut = components["schemas"]["NotionSyncOut"];
export type NotionSyncIn = components["schemas"]["NotionSyncIn"];
export type NotionSyncSchedule = components["schemas"]["NotionSyncSchedule"];
export type NotionSyncRunOut = components["schemas"]["NotionSyncRunOut"];
export type NotionSyncItemOut = components["schemas"]["NotionSyncItemOut"];
// M220 (NOTION_SYNC.md §4.9): what a run could not bring over.
export type NotionSyncDroppedOut = components["schemas"]["NotionSyncDroppedOut"];
export type ActivityPage = components["schemas"]["ActivityPage"];
// M123: wiki databases (WIKI.md §5).
export type DatabaseOut = components["schemas"]["DatabaseOut"];

export type DbProperty = components["schemas"]["PropertyOut"];
export type DbPropType = DbProperty["type"];
export type DbOption = components["schemas"]["SelectOption"];
export type DbView = components["schemas"]["ViewOut"];
export type DbViewIn = components["schemas"]["ViewIn"];
export type DbViewColumn = components["schemas"]["ViewColumn"];
export type DbSortKey = components["schemas"]["SortKey"];
export type DbFilterGroup = components["schemas"]["FilterGroup"];
export type DbFilterCondition = components["schemas"]["FilterCondition"];
export type DbFilterOp = DbFilterCondition["op"];
export type DbDateValue = components["schemas"]["DateValue"];
export type DbRow = components["schemas"]["RowOut"];
export type DbRowRef = components["schemas"]["RowRef"];
export type DbRowQuery = components["schemas"]["RowQuery"];
export type DbCsvExport = components["schemas"]["CsvExportIn"];
export type DbRowQueryOut = components["schemas"]["RowQueryOut"];
export type DbRowWithRefs = components["schemas"]["RowWithRefs"];
export type DbRowDetail = components["schemas"]["RowDetailOut"];
export type DbSchemaChange = components["schemas"]["SchemaChange"];
export type DbSchemaOp = DbSchemaChange["ops"][number];
export type DbRowCreate = components["schemas"]["RowCreate"];
// M147 (WIKI.md §22.4): board, list, gallery and groups.
export type DbViewType = DbView["type"];
export type DbGroupBy = components["schemas"]["GroupBy"];
export type DbGroupOut = components["schemas"]["RowGroup"];
export type DbRowCover = components["schemas"]["RowCover"];
export type DbRowMove = components["schemas"]["RowMove"];
// M221 (WIKI.md §34.3-2): groups in a filter, relative dates, calculations.
export type DbFilterSubGroup = components["schemas"]["FilterSubGroup"];
export type DbAggregate = components["schemas"]["Aggregate"];
export type DbCalcFn = DbAggregate["fn"];
/** A date condition's value counted from today (the server works it out in the query's `tz`). */
export interface DbRelativeDate {
  relative: "today" | "tomorrow" | "yesterday" | "this_week" | "last_week" | "next_week" | "this_month" | "last_month" | "next_month" | "this_year" | "last_year" | "next_year" | "past_days" | "next_days";
  /** past_days / next_days only: 1 … 365. */
  n?: number;
}
// M229 (WIKI.md §34.3-10): rollups, unique IDs, files cells and statuses.
export type DbRollup = components["schemas"]["RollupOut"];
export type DbRollupFn = DbRollup["fn"];
export type DbRollupValue = components["schemas"]["RollupValue"];
export type DbFileRef = components["schemas"]["FileRef"];
export type DbStatusGroup = NonNullable<DbOption["group"]>;
// M145 (WIKI.md §22.3): templates and copies.
export type WikiTemplatesOut = components["schemas"]["TemplatesOut"];
export type DbTemplateRef = components["schemas"]["TemplateRef"];
export type PageDuplicate = components["schemas"]["PageDuplicate"];
export type PageDuplicateOut = components["schemas"]["PageDuplicateOut"];
export type PageTemplateApply = components["schemas"]["TemplateApply"];
// M157 (WIKI.md §33): 「お気に入り」, the page's font, who is on a page.
export type WikiFavoritesOut = components["schemas"]["FavoritesOut"];
// M224 (WIKI.md §34.3-6): 「最近」, 「ページの情報」 and 「ページの記録」.
export type RecentPage = components["schemas"]["RecentPage"];
export type WikiRecentOut = components["schemas"]["RecentPagesOut"];
export type PageInfoOut = components["schemas"]["PageInfoOut"];
export type PageActivityPage = components["schemas"]["PageActivityPage"];
export type PageActivityItem = components["schemas"]["PageActivityItem"];
export type PageFont = NonNullable<PageMeta["font"]>;
/** wiki.favorites.updated (to me only): my 「お気に入り」 changed on some device; read GET /wiki/favorites again. */
export interface WikiFavoritesUpdated {
  page_id: string;
  favorite: boolean;
}
/** wiki.rows.changed (who can read the database): its rows, values, schema or views changed. */
export interface WikiRowsChanged {
  database_id: string;
  seq: number;
  schema_version: number;
}
/** wiki.changed (everyone): the tree's change feed moved; read GET /wiki/changes?since= (the data differs per person). */
export interface WikiChanged {
  seq: number;
}
/** wiki.page.updated (who can read the page): its metadata (`parent_id` always null: places come from the feed). */
export interface WikiPageUpdated {
  page: PageMeta;
  change: "content" | "meta" | "restore" | string;
}
/** wiki.mentioned (to me, while I can read the page): a save of the page newly mentions me. */
export interface WikiMentioned {
  page_id: string;
  rev_id: string;
  title: string;
  by_user_id: string;
}
/** wiki.shared (to me, while I can read the page): someone shared the page with me by name. */
export interface WikiShared {
  page_id: string;
  title: string;
  level: WikiLevel;
  by_user_id: string;
}
// M226 (WIKI.md §34.11): page comments — threads on a range (an anchor kept outside the body) or on the whole page.
export type WikiCommentsOut = components["schemas"]["CommentsOut"];
export type WikiCommentThread = components["schemas"]["CommentThreadOut"];
export type WikiComment = components["schemas"]["CommentOut"];
export type WikiCommentAnchor = components["schemas"]["CommentAnchorOut"];
export type WikiCommentAnchorIn = components["schemas"]["CommentAnchorIn"];
export type WikiCommentCreate = components["schemas"]["CommentCreate"];
/** wiki.comments.changed (who can read the page): a comment was written, edited, deleted, resolved or reopened
 * (`thread_id`), or a new head moved the threads' lines (`thread_id` null). */
export interface WikiCommentsChanged {
  page_id: string;
  thread_id: string | null;
  open_count: number;
}
/** wiki.commented (to me, while I can read the page): a comment mentions me or answers a thread I wrote in. */
export interface WikiCommented {
  page_id: string;
  thread_id: string;
  comment_id: string;
  title: string;
  by_user_id: string;
  /** M228: `follow` — a new comment on a page I follow. */
  reason: "mention" | "thread" | "follow";
}
// M228 (WIKI.md §34.19): following pages and their updates (activity page_update, never a push).
export type WikiFollowOut = components["schemas"]["FollowOut"];
/** wiki.follow.updated (to me only): I follow a page now, or no longer (another device, or I made it / commented). */
export interface WikiFollowUpdated {
  page_id: string;
  following: boolean;
}
/** wiki.edited (to me, while I can read the page): someone else saved a page I follow — an activity item page_update
 * was made or gained a person. Never a notification: the activity's list and badge only. */
export interface WikiEdited {
  page_id: string;
  item_id: string;
  title: string;
  by_user_id: string;
}
/** POST /users/me/test-notification (PUSH_NOTIFICATIONS.md §15): what happened on each device of mine. */
export type TestNotificationOut = components["schemas"]["TestNotificationOut"];
/** docs/PUSH_RELAY.md §4.8: how the server reaches phones (404 on a server before it). */
export type PushStatusOut = components["schemas"]["PushStatusOut"];
export type TestNotificationDevice = components["schemas"]["TestNotificationDevice"];
/** notification.test (to me only): a test notification was asked for; `device_id` is the device that asked. */
export interface NotificationTest {
  title: string;
  body: string;
  device_id: string | null;
  sent_at: string;
}
/** M72: the canvas (and checklist item) a task was made from. */
export type TaskCanvasSource = components["schemas"]["TaskCanvasSourceOut"];

/**
 * Calendar (CALENDAR.md; M51): one-off events in my own calendar (`channel_id` null) or a channel's shared one. The
 * calendar.* events carry the event without the fields that differ per person: `can_edit` is `editor_ids` holding me,
 * and my alarm travels on calendar.alarm.updated (openapi/ws-events.json).
 */
export type CalendarEventOut = components["schemas"]["CalendarEventOut"];
/** `announce` defaults to true on the server and is sent only when false (calendarDates.draftToCreate). */
export type CalendarEventCreate = Omit<components["schemas"]["CalendarEventCreate"], "announce"> & { announce?: boolean };
export type CalendarEventUpdate = components["schemas"]["CalendarEventUpdate"];
export type CalendarAlarmOut = components["schemas"]["CalendarAlarmOut"];
/** M68 (CALENDAR.md §10): a change or delete of a recurring event's occurrence and which ones it touches. */
export type CalendarOccurrenceUpdate = components["schemas"]["CalendarOccurrenceUpdate"];
export type OccurrenceScope = CalendarOccurrenceUpdate["scope"];
/** M68: private iCal feed URLs (the URL itself only in the answer that makes one). */
/** M195-1 (docs/MCP.md §4): the server's MCP and my tokens for it (the token itself only in McpTokenCreated). */
export type McpStatusOut = components["schemas"]["McpStatusOut"];
export type McpTokenOut = components["schemas"]["McpTokenOut"];
export type McpTokenCreate = components["schemas"]["McpTokenCreate"];
export type McpTokenCreated = components["schemas"]["McpTokenCreated"];
export type McpScope = McpTokenOut["scope"];
/** M195-2 (docs/MCP.md §11.5): an AI app's sign-in waiting for the person's answer on the consent page. */
export type McpOAuthRequestOut = components["schemas"]["McpOAuthRequestOut"];
export type McpOAuthClientOut = components["schemas"]["McpOAuthClientOut"];
export type McpOAuthRedirectOut = components["schemas"]["McpOAuthRedirectOut"];
export type CalendarFeedOut = components["schemas"]["CalendarFeedOut"];
export type CalendarFeedCreated = components["schemas"]["CalendarFeedCreated"];
export type CalendarFeedScope = CalendarFeedOut["scope"];
export type CalendarEventData = Omit<CalendarEventOut, "can_edit" | "alarm">;
/** calendar.event.updated: a new or changed event, and who may change it now. */
export interface CalendarEventUpdated {
  event: CalendarEventData;
  editor_ids: string[];
}
/** calendar.event.deleted. */
export interface CalendarEventDeleted {
  id: string;
  channel_id: string | null;
}
/**
 * Tasks (TASKS.md; M55): a channel's board (`channel_id` set) or my personal list (`channel_id` null). task.updated
 * carries the task without `can_delete` (it differs per person): it is `deleter_ids` holding me (openapi/ws-events.json).
 */
export type TaskOut = components["schemas"]["TaskOut"];
export type TaskCreate = components["schemas"]["TaskCreate"];
export type TaskUpdate = components["schemas"]["TaskUpdate"];
export type TaskMove = components["schemas"]["TaskMove"];
export type TaskStatus = TaskOut["status"];
export type TaskData = Omit<TaskOut, "can_delete">;
/** M81 (TASKS.md §11): a board's column (each belongs to a status), a checklist item. */
export type TaskColumnOut = components["schemas"]["TaskColumnOut"];
export type TaskColumnCreate = components["schemas"]["TaskColumnCreate"];
export type TaskColumnUpdate = components["schemas"]["TaskColumnUpdate"];
export type SubtaskOut = components["schemas"]["SubtaskOut"];
export type SubtaskIn = components["schemas"]["SubtaskIn"];
export type SubtaskUpdate = components["schemas"]["SubtaskUpdate"];
/** task.columns.updated (M81): a board's columns, all of them, left to right. */
export interface TaskColumnsUpdated {
  channel_id: string;
  columns: TaskColumnOut[];
}
/** task.updated: a new, changed or moved task, and who may delete it. */
export interface TaskUpdated {
  task: TaskData;
  deleter_ids: string[];
}
/** task.deleted. */
export interface TaskDeleted {
  id: string;
  channel_id: string | null;
}
/** task.assigned (to me only): someone else added me to a shared task's assignees. */
export interface TaskAssigned {
  task_id: string;
  channel_id: string;
  channel_name: string;
  title: string;
  by_user_id: string;
  /** L9: "review" (a review request). Left out by servers before M63. */
  kind?: "task" | "review";
}
/** task.review_done (to the requester only, L9): an assignee completed my review request. */
export interface TaskReviewDone {
  task_id: string;
  channel_id: string;
  channel_name: string;
  title: string;
  by_user_id: string;
}
/** task.due (to me only): one of my open tasks is due today (8:00 in my zone). */
export interface TaskDue {
  task_id: string;
  channel_id: string | null;
  channel_name: string | null;
  title: string;
  due_on: string;
  /** M81: the due time (the notification went out at it) and the zone it is read in. */
  due_at?: string | null;
  tz?: string | null;
}
/** calendar.alarm.updated: my alarm on an event was set, recomputed, fired (status "fired") or removed (null). */
export interface CalendarAlarmUpdated {
  event_id: string;
  channel_id: string | null;
  alarm: CalendarAlarmOut | null;
  /**
   * Review v0.1.22 #9 (CALENDAR.md §10.5): the occurrence the alarm is for, resolved by the server (a changed occurrence's
   * own title and times). Absent from servers before it; null when there is none.
   */
  occurrence?: CalendarEventData | null;
}

// --- the drive (M160–M161, docs/DRIVE.md) ------------------------------------------------------------------------
export type DriveLocationOut = components["schemas"]["DriveLocationOut"];
/** CF5 (docs/CHANNEL_FILES.md §26): POST /drive/channel-posts — a channel's 「投稿のファイル › 2026-10」 (null with its switch off). */
export type DriveChannelPostsOut = components["schemas"]["DriveChannelPostsOut"];
export type DriveLocationListOut = components["schemas"]["DriveLocationListOut"];
export type DriveItemOut = components["schemas"]["DriveItemOut"];
export type DriveFileOut = components["schemas"]["DriveFileOut"];
export type DriveCrumb = components["schemas"]["DriveCrumb"];
export type DriveItemDetailOut = components["schemas"]["DriveItemDetailOut"];
export type DrivePreviewOut = components["schemas"]["DrivePreviewOut"];
export type DriveChildrenOut = components["schemas"]["DriveChildrenOut"];
export type DriveResultsOut = components["schemas"]["DriveResultsOut"];
export type DriveTrashOut = components["schemas"]["DriveTrashOut"];
export type DriveTrashEntryOut = components["schemas"]["DriveTrashEntryOut"];
export type DriveUploadOut = components["schemas"]["DriveUploadOut"];
export type DriveUploadListOut = components["schemas"]["DriveUploadListOut"];
export type DriveUploadCreate = components["schemas"]["DriveUploadCreate"];
export type DriveUploadPatch = components["schemas"]["DriveUploadPatch"];
export type DriveUploadCompleteOut = components["schemas"]["DriveUploadCompleteOut"];
export type DriveUploadPartOut = components["schemas"]["DriveUploadPartOut"];
export type DriveDownloadTicketOut = components["schemas"]["DriveDownloadTicketOut"];
export type DriveSearchOut = components["schemas"]["DriveSearchOut"];
export type DriveSearchHitOut = components["schemas"]["DriveSearchHitOut"];
export type DriveConflictMode = NonNullable<DriveUploadCreate["on_conflict"]>;
// M162 (docs/DRIVE.md §7.2, §10.2, §10.3, §11): versions, copies, ZIPs, the administrators' usage.
export type DriveVersionOut = components["schemas"]["DriveVersionOut"];
export type DriveVersionListOut = components["schemas"]["DriveVersionListOut"];
export type DriveCopyResultsOut = components["schemas"]["DriveCopyResultsOut"];
export type DriveZipOut = components["schemas"]["DriveZipOut"];
export type DriveUsageOut = components["schemas"]["DriveUsageOut"];
export type DriveLocationUsageOut = components["schemas"]["DriveLocationUsageOut"];
export type DrivePersonUsageOut = components["schemas"]["DrivePersonUsageOut"];
// M163 (docs/DRIVE.md §5.4): external share links.
export type DriveShareLinkOut = components["schemas"]["DriveShareLinkOut"];
export type DriveShareLinkCreate = components["schemas"]["DriveShareLinkCreate"];
export type DriveShareLinkPatch = components["schemas"]["DriveShareLinkPatch"];
export type DriveShareLinkCreatedOut = components["schemas"]["DriveShareLinkCreatedOut"];
export type DriveShareLinkListOut = components["schemas"]["DriveShareLinkListOut"];
export type DriveItemLinksOut = components["schemas"]["DriveItemLinksOut"];
export type DriveLinkPolicyOut = components["schemas"]["DriveLinkPolicyOut"];
export type DriveShareEventOut = components["schemas"]["DriveShareEventOut"];
export type DriveShareEventListOut = components["schemas"]["DriveShareEventListOut"];
export type DriveShareSettingsOut = components["schemas"]["DriveShareSettingsOut"];
export type DriveShareSettingsPatch = components["schemas"]["DriveShareSettingsPatch"];
export type SharedItemOut = components["schemas"]["SharedItemOut"];
export type ShareInfoOut = components["schemas"]["ShareInfoOut"];
export type SharedChildrenOut = components["schemas"]["SharedChildrenOut"];
// M236 (docs/WIKI.md §34.25): Docs pages' public links 「リンクで公開」.
export type WikiShareLinkOut = components["schemas"]["WikiShareLinkOut"];
export type WikiShareLinkCreate = components["schemas"]["WikiShareLinkCreate"];
export type WikiShareLinkCreatedOut = components["schemas"]["WikiShareLinkCreatedOut"];
export type WikiShareLinkListOut = components["schemas"]["WikiShareLinkListOut"];
export type WikiPageLinksOut = components["schemas"]["WikiPageLinksOut"];
export type WikiLinkPolicyOut = components["schemas"]["WikiLinkPolicyOut"];
export type WikiShareEventOut = components["schemas"]["WikiShareEventOut"];
export type WikiShareEventListOut = components["schemas"]["WikiShareEventListOut"];
export type WikiShareSettingsOut = components["schemas"]["WikiShareSettingsOut"];
export type WikiShareSettingsPatch = components["schemas"]["WikiShareSettingsPatch"];
export type SharedWikiInfoOut = components["schemas"]["SharedWikiInfoOut"];
export type SharedPageOut = components["schemas"]["SharedPageOut"];
export type SharedPageRef = components["schemas"]["SharedPageRef"];
export type SharedFileOut = components["schemas"]["SharedFileOut"];
// AL1 / AL2 (docs/ALBUMS.md §5, §18.4): photo albums.
export type AlbumOut = components["schemas"]["AlbumOut"];
export type AlbumCreate = components["schemas"]["AlbumCreate"];
export type AlbumCreatedOut = components["schemas"]["AlbumCreatedOut"];
export type AlbumDetailOut = components["schemas"]["AlbumDetailOut"];
export type AlbumListOut = components["schemas"]["AlbumListOut"];
export type AlbumListEntryOut = components["schemas"]["AlbumListEntryOut"];
export type AlbumPut = components["schemas"]["AlbumPut"];
export type AlbumAddIn = components["schemas"]["AlbumAddIn"];
export type AlbumAddOut = components["schemas"]["AlbumAddOut"];
export type SharedAlbumOut = components["schemas"]["SharedAlbumOut"];
/** M165 (docs/DRIVE.md §13): the drive and the conversations. */
export type DriveReachOut = components["schemas"]["DriveReachOut"];
export type DriveSaveAttachmentIn = components["schemas"]["DriveSaveAttachmentIn"];
/** CF1 (docs/CHANNEL_FILES.md §11.1): a posted file's place in its channel's drive (AttachmentOut.drive). */
export type AttachmentDriveOut = components["schemas"]["AttachmentDriveOut"];
export type DrivePostOut = components["schemas"]["DrivePostOut"];
export type DriveImpactOut = components["schemas"]["DriveImpactOut"];
export type DriveImpactChannelOut = components["schemas"]["DriveImpactChannelOut"];
export type DriveMessageFileOut = components["schemas"]["DriveMessageFileOut"];
export type DriveMessageFilesOut = components["schemas"]["DriveMessageFilesOut"];
export type DriveSearchOrigin = "all" | "uploads" | "posts";
/** drive.changed (SYNC_PROTOCOL.md §18): re-read these folders (and the trash) of the location. No names travel. */
export interface DriveChanged {
  location_id: string;
  folder_ids: string[];
  seq: number;
}
/** drive.upload.updated (to the uploader): a completion finished, failed or the session expired. */
export interface DriveUploadUpdated {
  upload: DriveUploadOut;
}

/** M170 (docs/LENDING.md §5): 「備品」, the workspace's equipment lending. */
export type LendingSettingsOut = components["schemas"]["LendingSettingsOut"];
export type LendingSettingsUpdate = components["schemas"]["LendingSettingsUpdate"];
export type LendingSummaryOut = components["schemas"]["LendingSummaryOut"];
export type LendingCategoryOut = components["schemas"]["LendingCategoryOut"];
export type LendingCategoryCreate = components["schemas"]["LendingCategoryCreate"];
export type LendingCategoryUpdate = components["schemas"]["LendingCategoryUpdate"];
export type LendingItemOut = components["schemas"]["LendingItemOut"];
export type LendingItemDetailOut = components["schemas"]["LendingItemDetailOut"];
export type LendingItemCreate = components["schemas"]["LendingItemCreate"];
export type LendingItemUpdate = components["schemas"]["LendingItemUpdate"];
export type LendingItemStatusIn = components["schemas"]["LendingItemStatusIn"];
export type LendingItemEventOut = components["schemas"]["LendingItemEventOut"];
export type LendingItemHistoryOut = components["schemas"]["LendingItemHistoryOut"];
export type LendingLoanBriefOut = components["schemas"]["LendingLoanBriefOut"];
export type LendingLoanOut = components["schemas"]["LendingLoanOut"];
export type LendingBorrowIn = components["schemas"]["LendingBorrowIn"];
export type LendingReturnIn = components["schemas"]["LendingReturnIn"];
export type LendingPermissionIn = components["schemas"]["LendingPermissionIn"];
export type LendingApproversOut = components["schemas"]["LendingApproversOut"];
export type ActivityLending = components["schemas"]["ActivityLending"];
export type LendingImportOut = components["schemas"]["LendingImportOut"];
export type LendingImportRowOut = components["schemas"]["LendingImportRowOut"];
export type LendingImportErrorOut = components["schemas"]["LendingImportErrorOut"];
export type LendingImportChangeOut = components["schemas"]["LendingImportChangeOut"];
export type LendingItemStatus = LendingItemOut["status"];
export type LendingLoanScope = "mine" | "active" | "overdue" | "approved";
/** `lending.notice` (ws-events.json): a new activity item of kind lending for me. */
export interface LendingNotice {
  item_id: string;
  lending_item_id: string | null;
  loan_id: string | null;
  role: "borrower" | "approver" | "keeper" | "watcher";
  text: string;
  at: string;
}
/** `lending.updated` (ws-events.json): the ledger changed; it carries no content. */
export interface LendingUpdated {
  item_ids?: string[];
  categories?: boolean;
  settings?: boolean;
}
