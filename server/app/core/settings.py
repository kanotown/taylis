"""Application settings loaded from environment variables (and a local .env file)."""

from functools import lru_cache
from typing import Any, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Taylis"
    # Shown in the clients' workspace switcher (WORKSPACES.md); empty means app_name.
    workspace_name: str = ""
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"
    log_json: bool = True

    database_url: str = "postgresql+asyncpg://chikuwa:chikuwa@localhost:5432/chikuwa"
    # M19: database connections per process (the pool) and how many more a burst may open.
    db_pool_size: int = 20
    db_max_overflow: int = 10

    # Empty means "not configured". In development an ephemeral key is generated at startup;
    # in production the application refuses to start (see app.main).
    secret_key: str = ""
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_days: int = 30
    refresh_token_max_days: int = 180
    refresh_grace_seconds: int = 30

    password_min_length: int = 8  # NIST SP 800-63B minimum; raise via PASSWORD_MIN_LENGTH
    login_rate_limit_per_ip: int = 10  # attempts per minute
    login_rate_limit_per_account: int = 5  # attempts per minute
    # M12h: the public invite endpoints (preview / accept), per client IP.
    invite_rate_limit_per_ip: int = 20
    # M68: GET /calendar/ical/{token}.ics (calendar apps poll it; CALENDAR.md §10.6).
    ical_rate_limit_per_ip: int = 60
    # M13a: posts through one incoming webhook, per minute.
    webhook_rate_limit_per_hook: int = 60

    # Object storage (S3 API, versitygw). Used from M9; only the readiness check touches it in M1.
    s3_endpoint: str | None = None
    s3_bucket: str = "chikuwa"
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_region: str = "us-east-1"

    run_background_tasks: bool = True

    # Google sign-in (M48, docs/SSO.md §2). Enabled only when the client id, the secret (inline or
    # in a file), at least one allowed domain and PUBLIC_BASE_URL are all set.
    sso_google_client_id: str = ""
    sso_google_client_secret: str = ""
    sso_google_client_secret_file: str = ""
    sso_google_allowed_domains: str = ""  # comma separated Workspace domains
    # The organisation's name for the login button (「<label> のアカウントでログイン」); empty: the
    # first allowed domain. Up to 40 characters are shown.
    sso_google_label: str = ""
    # Option B: a verified address of an allowed domain without an account gets a member account.
    sso_auto_provision: bool = False
    # Public channels (names, comma separated) such an account joins; unknown names are skipped.
    sso_default_channels: str = ""
    # The start, callback and exchange requests per client IP per minute (one sign-in is three).
    sso_rate_limit_per_ip: int = 30
    # This server's public URL (https://chat.example.ac.jp): the callback and the web return page.
    public_base_url: str = ""
    # M214 (docs/SIGN_IN.md §3): "invite" also takes personal Google accounts (Gmail …), but only
    # those an invite, a recovery link or the person's settings linked; never on without Sign in
    # with Apple (App Store guideline 4.8: a server that cannot offer Apple keeps them off).
    sso_google_personal_accounts: Literal["off", "invite"] = "off"
    # Sign in with Apple (iOS / iPadOS): auto = on exactly when personal Google accounts are.
    sso_apple: Literal["auto", "on", "off"] = "auto"
    # The `aud` of the Apple ID tokens taken (the app's bundle ID; comma separated). A server used
    # by an app built with another bundle ID adds it.
    sso_apple_audiences: str = "jp.chikuwachat.ios"
    # Linking, unlinking, setting and removing a password (「ログイン方法」), per person per hour.
    sign_in_methods_rate_limit_per_hour: int = 10
    # M218 (docs/SIGN_IN.md §6.2, PUSH_RELAY.md §6): this server revokes Sign in with Apple tokens
    # for the apps (POST /api/v1/apple/revoke) with the developer's Sign in with Apple key. Only
    # the server of whoever distributes the app turns it on; the key never goes to a lab server.
    apple_revoke_serve: bool = False
    apple_siwa_team_id: str = ""
    apple_siwa_key_id: str = ""
    # The .p8 key; empty: /run/secrets/apple-siwa/AuthKey_<APPLE_SIWA_KEY_ID>.p8.
    apple_siwa_key_file: str = ""
    apple_siwa_client_ids: str = "jp.chikuwachat.ios"
    apple_revoke_rate_per_ip_per_minute: int = 10
    apple_revoke_rate_per_hour: int = 600

    @property
    def sso_allowed_domains(self) -> list[str]:
        return [d.strip().lower() for d in self.sso_google_allowed_domains.split(",") if d.strip()]

    @property
    def sso_apple_audience_list(self) -> list[str]:
        return [a.strip() for a in self.sso_apple_audiences.split(",") if a.strip()]

    @property
    def apple_siwa_client_id_list(self) -> list[str]:
        return [c.strip() for c in self.apple_siwa_client_ids.split(",") if c.strip()]

    @property
    def sso_label(self) -> str | None:
        return self.sso_google_label.strip()[:40] or None

    @property
    def sso_default_channel_names(self) -> list[str]:
        return [n.strip() for n in self.sso_default_channels.split(",") if n.strip()]

    # Browser-like clients (the Tauri WebView and the Vite dev server) need CORS. Comma separated.
    # Tokens travel in the Authorization header, never in cookies, so credentials stay disabled.
    cors_allow_origins: str = (
        "tauri://localhost,http://tauri.localhost,http://localhost:1420,http://localhost:1421"
    )

    @property
    def workspace_display_name(self) -> str:
        return self.workspace_name.strip() or self.app_name

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allow_origins.split(",") if o.strip()]

    # Push notifications (PUSH_NOTIFICATIONS.md)
    push_apns_enabled: bool = False
    push_apns_key_path: str = "/run/secrets/apns_key.p8"
    push_apns_key_id: str = ""
    push_apns_team_id: str = ""
    push_apns_bundle_id: str = ""
    push_fcm_enabled: bool = False
    push_fcm_service_account_path: str = "/run/secrets/fcm_service_account.json"
    push_include_content: bool = True
    push_alert_ttl_seconds: int = 600
    push_active_window_seconds: int = 60
    push_poll_interval_seconds: float = 1.0
    push_batch_size: int = 50
    push_concurrency: int = 10
    push_lease_seconds: int = 60
    push_retention_days: int = 7
    # docs/PUSH_RELAY.md (2026-10-13): send this server's pushes through another Taylis server that
    # holds the APNs / FCM keys (PUSH_RELAY_URL, its full /api/v1/push-relay/send address, and
    # PUSH_RELAY_CLIENT_ID; the key is the file client_secret in PUSH_RELAY_SECRETS_DIR). Empty URL:
    # send directly (or log, when no keys).
    push_relay_url: str = ""
    push_relay_client_id: str = ""
    push_relay_secrets_dir: str = "/run/secrets/push-relay"
    # This server relays for others: one key file per asking server in
    # PUSH_RELAY_SECRETS_DIR/clients.
    push_relay_serve: bool = False
    push_relay_rate_per_minute: int = 1200
    # docs/PUSH_RELAY.md §4, the open relay. A server without its own keys turns on
    # PUSH_RELAY_PUBLIC and nothing else (not together with the settings above, APNs or FCM).
    # The apps only take the address they were built with.
    push_relay_public: bool = False
    push_relay_public_url: str = "https://push.kano-lab.com"
    # Repeated pushes to one phone are merged to one per this many seconds.
    push_relay_public_merge_seconds: float = 10.0
    # The relay's side, for whoever distributes the app: off (404) | on | paused (503) | ended
    # (410). Its keys are the files public_handle_keys, public_tag_key and (optional)
    # public_blocked in PUSH_RELAY_SECRETS_DIR.
    push_relay_public_serve: Literal["off", "on", "paused", "ended"] = "off"
    # Keys for third parties' pushes only; empty: this server's own.
    push_relay_public_apns_key_path: str = ""
    push_relay_public_apns_key_id: str = ""
    push_relay_public_fcm_service_account_path: str = ""
    push_relay_public_device_per_minute: int = 10
    push_relay_public_device_per_day: int = 500
    push_relay_public_server_per_minute: int = 300
    push_relay_public_server_per_day: int = 20_000
    push_relay_public_ip_per_minute: int = 600
    push_relay_public_total_per_minute: int = 1200
    push_relay_public_total_per_day: int = 100_000
    push_relay_public_handles_per_ip_per_hour: int = 60
    push_relay_public_concurrency: int = 3
    attachment_max_bytes: int = 100 * 1024 * 1024
    attachment_pending_ttl_hours: int = 24
    attachment_gc_interval_seconds: int = 3600
    attachment_thumbnail_px: int = 512
    # M79 (SECURITY.md §4 「動画」): a video's shape, length and poster frame, read at upload with
    # ffprobe / ffmpeg (subprocesses with a timeout, at most this many at once). Without the tools
    # (or disabled) videos upload as before and `app.cli probe-videos` fills them in later.
    video_probe_enabled: bool = True
    ffprobe_path: str = "ffprobe"
    ffmpeg_path: str = "ffmpeg"
    video_probe_timeout_seconds: float = 20.0
    video_probe_max_concurrent: int = 2
    # M108 (docs/PREVIEWS.md): previews of documents. A PDF's first page and page count are read
    # by pypdfium2 in a subprocess; an Office file is first converted to PDF by the converter
    # service (Gotenberg, compose service `converter`) at this URL. Empty URL: Office files get no
    # preview (PDFs still do while previews_enabled). A background loop does the work, never the
    # upload request.
    previews_enabled: bool = True
    preview_converter_url: str = ""
    preview_max_input_bytes: int = 50 * 1024 * 1024
    preview_max_output_bytes: int = 100 * 1024 * 1024
    preview_convert_timeout_seconds: float = 100.0
    preview_render_timeout_seconds: float = 30.0
    preview_thumbnail_width: int = 800
    preview_max_attempts: int = 3
    preview_worker_interval_seconds: float = 30.0
    upload_rate_limit_per_user: int = 20
    search_rate_limit_per_user: int = 30
    # M19: a search running longer is cancelled (503 search_timeout, the client may retry), and at
    # most this many run at once per process (a search waiting longer than the timeout for a turn
    # gets 503 search_busy): searches never hold every database connection while posts and syncs
    # wait.
    search_timeout_ms: int = 5000
    search_max_concurrent: int = 4
    # M204 (docs/SEMANTIC_SEARCH.md): semantic search with a small embedding model run on this
    # server's CPU (ONNX), never an outside API. Off by default: a server that leaves it off never
    # downloads, loads or imports the model's runtime. When on, the model's pinned files are
    # downloaded once from Hugging Face into SEMANTIC_MODEL_DIR (a volume; SHA-256 checked, or
    # put there by hand with `app.cli semantic-fetch-model`), and the indexing loop embeds the
    # messages with at most SEMANTIC_THREADS CPU threads. Changing SEMANTIC_MODEL re-embeds
    # everything (the catalogue of models: app/modules/semantic/catalog.py).
    semantic_search_enabled: bool = False
    semantic_model: str = "cl-nagoya/ruri-v3-30m"
    semantic_model_dir: str = "/data/models"
    semantic_threads: int = Field(default=2, ge=1, le=64)
    # Link previews (M11g, SECURITY.md §14): bounded fetches of public pages, cached.
    link_preview_rate_limit_per_user: int = 60
    # M185 (docs/LINK_PREVIEWS.md §3): POST /messages/previews per user per minute (each up to 20
    # ids; the database only, nothing fetched outside).
    message_preview_rate_limit_per_user: int = 120
    # SECURITY.md §5: posts per user per minute, and WebSocket sockets / attempts.
    message_rate_limit_per_user: int = 60
    # CANVAS.md §4.3: canvas saves (and creates, restores) per user per minute.
    canvas_save_rate_limit_per_user: int = 120
    # CANVAS.md §4.14 (M42): days a canvas stays in the trash before it is purged for good.
    canvas_trash_retention_days: int = 30
    ws_max_connections_per_user: int = 10
    ws_connect_rate_limit_per_ip: int = 30
    # M195-1 (docs/MCP.md §6): tool calls per MCP token per minute (429 past it), requests with a
    # missing or unknown token per client address per minute, and live tokens per person.
    mcp_rate_limit_per_token: int = 60
    mcp_auth_failure_rate_limit_per_ip: int = 30
    mcp_max_tokens_per_user: int = 10
    # Origins a browser-based MCP client may call /mcp from (comma separated), besides this server
    # and CORS_ALLOW_ORIGINS. claude.ai calls from its servers, without an Origin.
    mcp_allowed_origins: str = "https://claude.ai,https://claude.com"

    @property
    def mcp_origins(self) -> list[str]:
        return [o.strip() for o in self.mcp_allowed_origins.split(",") if o.strip()]

    # M195-2 (docs/MCP.md §11): OAuth for the MCP endpoint. The hosts an OAuth client may send the
    # person back to (comma separated): an https URL on one of these hosts; `loopback` for
    # http://localhost, 127.0.0.1 and [::1] on any port (Claude Code and other native apps);
    # `*` for any https host.
    mcp_oauth_redirect_hosts: str = "claude.ai,claude.com,loopback"
    # Lifetimes: an access token, a refresh token (renewed at each refresh), and a connection at
    # most (the person approves again after it).
    mcp_oauth_access_token_minutes: int = 60
    mcp_oauth_refresh_token_days: int = 90
    mcp_oauth_connection_max_days: int = 365
    # Live OAuth connections a person may have at once (apart from the personal tokens).
    mcp_max_oauth_connections_per_user: int = 20
    # Per client address: /oauth/authorize and /oauth/token (+ /oauth/revoke) per minute, and
    # registrations (/oauth/register) per hour.
    mcp_oauth_authorize_rate_limit_per_ip: int = 30
    mcp_oauth_token_rate_limit_per_ip: int = 60
    mcp_oauth_register_rate_limit_per_ip_per_hour: int = 20
    # A Client ID Metadata Document fetch: each I/O and the whole fetch, in seconds.
    mcp_oauth_cimd_timeout_seconds: float = 5.0

    @property
    def mcp_oauth_redirect_host_list(self) -> list[str]:
        return [h.strip().lower() for h in self.mcp_oauth_redirect_hosts.split(",") if h.strip()]

    link_preview_timeout_seconds: float = 5.0  # each connect / read
    # The whole fetch (DNS, redirects, body): a server dripping bytes cannot hold it longer.
    link_preview_deadline_seconds: float = 10.0
    link_preview_max_bytes: int = 512 * 1024
    link_preview_ttl_hours: int = 168
    link_preview_negative_ttl_hours: int = 24
    link_preview_user_agent: str = "ChikuwaChat-LinkPreview/1.0 (+https://github.com/chikuwachat)"
    # Channel feeds (docs/FEEDS.md, M97): RSS / Atom fetched with the previews' SSRF guard.
    feed_poll_interval_minutes: int = 30
    feed_check_interval_seconds: float = 60.0
    feed_timeout_seconds: float = 10.0  # each connect / read
    feed_deadline_seconds: float = 30.0  # the whole fetch (Review v0.1.37 #3)
    feed_max_bytes: int = 2 * 1024 * 1024
    feed_max_posts_per_fetch: int = 5
    feed_failure_notify_after: int = 6
    feed_user_agent: str = "Taylis-Feeds/1.0 (+https://github.com/chikuwachat)"
    # 在室状況 (M140, docs/PRESENCE.md §5): outgoing webhooks. The signing keys are files in this
    # folder, named by the integration's secret_name (never in the DB). Private targets (and http)
    # only with the dev flag, and never when ENVIRONMENT=production.
    attendance_webhook_secrets_dir: str = "/run/secrets/attendance"
    attendance_webhook_allow_private: bool = False
    attendance_webhook_timeout_seconds: float = 10.0
    attendance_webhook_interval_seconds: float = 5.0
    attendance_delivery_retention_days: int = 30
    # Changes per person per minute from the app; per integration per minute from outside.
    attendance_rate_limit_per_user: int = 30
    attendance_inbound_rate_limit_per_integration: int = 60
    # 操作ボタン (M143, docs/ACTIONS.md): the relays' signing keys are files in this folder, named
    # by the button's secret_name (never in the DB). One call per press, bounded as a whole; no
    # retries. Private targets (and http) only with the dev flag, never in production.
    action_secrets_dir: str = "/run/secrets/actions"
    action_allow_private: bool = False
    action_timeout_seconds: float = 10.0
    # One press per person per button every this many seconds.
    action_invoke_min_interval_seconds: float = 3.0
    # The state a status button's relay reports (docs/ACTIONS.md §12): kept this long per button
    # (however many people look, the relay is asked once per period), a refresh that skips it at
    # most once per person every this many seconds, and asked again this long after a press.
    action_status_cache_seconds: float = 30.0
    action_status_refresh_min_interval_seconds: float = 5.0
    action_status_after_invoke_seconds: float = 4.0
    session_retention_days: int = 30
    device_retention_days: int = 90
    # M116 (docs/ANALYTICS.md): users.last_active_at and the hourly activity rows are written at
    # most once per this many seconds per person (an in-memory throttle), in batches every
    # activity_flush_interval_seconds; the hourly rows are kept for activity_retention_days.
    activity_write_interval_seconds: float = 300.0
    activity_flush_interval_seconds: float = 60.0
    activity_retention_days: int = 120

    # AI (docs/AI.md, M65): the Anthropic API key from a secret file, or (M197, docs/AI.md §16)
    # entered by an administrator in 管理 → AI → API キー and stored encrypted with a key derived
    # from SECRET_KEY; a non-empty file wins. Never on the clients. Without a key the AI features
    # report unavailable. Budget per calendar month (UTC) and runs per person per rolling 24 hours
    # (mentions and summaries together).
    ai_api_key_file: str = "/run/secrets/anthropic_api_key"
    # docs/AI.md §12: the OpenAI key, for bots whose model is an OpenAI one (same rules).
    ai_openai_api_key_file: str = "/run/secrets/openai_api_key"
    ai_monthly_budget_usd: float = 30.0
    ai_user_daily_runs: int = 50
    ai_worker_interval_seconds: float = 2.0
    # docs/AI.md §4: the prompt text of a run is dropped after this many days (cost stays).
    ai_input_retention_days: int = 90
    # Scheduled tasks of AI bots (docs/AI.md §15, M196): the loop that carries out their runs
    # (planned by the scheduled loop) looks for work this often.
    ai_task_interval_seconds: float = 5.0
    # M212 (docs/NOTION_SYNC.md): the loop of the sync from Notion looks at its schedule this
    # often (「今すぐ同期」 wakes it at once).
    notion_sync_interval_seconds: float = 30.0
    # The paper sources (arXiv, OpenAlex, Crossref, PubMed, J-STAGE, journal feeds) need no key.
    # PAPERS_CONTACT_EMAIL (optional): sent as Crossref's `mailto` and PubMed's `email`, nowhere
    # else. The key files are optional too (a missing or empty file: keyless use, or the key an
    # administrator entered, docs/AI.md §16): OpenAlex's free key raises its daily allowance,
    # NCBI's raises PubMed's rate from 3 to 10 requests a second.
    papers_contact_email: str = ""
    papers_user_agent: str = "Taylis-Papers/1.0 (+https://github.com/chikuwachat)"
    papers_openalex_api_key_file: str = "/run/secrets/openalex_api_key"
    papers_ncbi_api_key_file: str = "/run/secrets/ncbi_api_key"

    # In-app calls on LiveKit (M130, docs/CALLS.md §3.4). Calls work only when the URL clients
    # connect to, the URL the app reaches RoomService on, the key and the secret are all set. The
    # secret is read from LIVEKIT_API_SECRET_FILE (production) or LIVEKIT_API_SECRET (local dev
    # only: LiveKit's --dev secret).
    livekit_url: str = ""
    livekit_api_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    livekit_api_secret_file: str = ""
    livekit_max_participants: int = 50
    livekit_token_ttl_seconds: int = 600
    # RoomService calls give up after this long (LiveKit is then "unavailable").
    livekit_api_timeout_seconds: float = 5.0
    # §3.3: the reconcile loop's period while a call is open.
    livekit_reconcile_interval_seconds: float = 60.0
    # §5.2: starts per person per minute, joins (and rejoins) per person per minute.
    call_start_rate_limit_per_user: int = 10
    call_join_rate_limit_per_user: int = 30

    # Realtime (SYNC_PROTOCOL.md §5)
    ws_auth_timeout_seconds: float = 5.0
    ws_heartbeat_interval_seconds: int = 30
    ws_idle_timeout_seconds: float = 90.0
    ws_max_lifetime_seconds: float = 86_400.0
    ws_send_queue_size: int = 1000
    # Presence (SYNC_PROTOCOL.md §5.2): online while a ping with active=true (or the connection
    # itself) is younger than this; announced as away afterwards by the sweep.
    presence_away_seconds: float = 300.0
    presence_sweep_interval_seconds: float = 30.0
    # M12d: how often the worker looks for scheduled messages whose time has come.
    scheduled_send_interval_seconds: float = 15.0
    # M12f: custom emoji images (PNG / GIF / JPEG / WebP, at most 512px).
    emoji_max_bytes: int = 256 * 1024
    # M102 (docs/EMOJI.md §8): a folder whose subfolders (each with a pack.json) are imported as
    # emoji packs at startup and by `app.cli import-emoji-presets`. Empty = off.
    emoji_presets_dir: str = ""
    # M14a: profile pictures (any common image; stored as a 256px PNG).
    avatar_max_bytes: int = 5 * 1024 * 1024
    # typing frames from one connection are relayed at most this often.
    typing_min_interval_seconds: float = 2.0

    # M160 (docs/DRIVE.md): the drive. Files up to DRIVE_MAX_FILE_BYTES, sent in parts of
    # DRIVE_PART_BYTES (S3 multipart: at least 5 MiB except the last, at most 10,000 parts; Caddy's
    # body limit for the part route is 17 MB, infra/Caddyfile). An upload session lives
    # DRIVE_UPLOAD_TTL_HOURS after its last part; the trash keeps items DRIVE_TRASH_DAYS.
    drive_max_file_bytes: int = 5 * 1024 * 1024 * 1024
    drive_part_bytes: int = 16 * 1024 * 1024
    drive_upload_ttl_hours: int = 24
    drive_trash_days: int = 30
    # Quotas (§11): the whole drive (all locations, versions and trash; NULL: none) and a My
    # Drive without a quota of its own. A location's own quota is drive_locations.quota_bytes.
    drive_total_quota_bytes: int | None = None
    drive_user_default_quota_bytes: int | None = None
    # §6.4: the media loop makes thumbnails of images up to this size and posters of videos up to
    # this size (each is first copied to a temporary file).
    drive_image_thumb_max_bytes: int = 100 * 1024 * 1024
    drive_video_probe_max_bytes: int = 2 * 1024 * 1024 * 1024
    drive_media_interval_seconds: float = 30.0
    # §29 (2026-10-24): the text inside files for the full-text search, read by the media loop
    # when it has no media to do: PDFs and plain text files up to DRIVE_TEXT_MAX_INPUT_BYTES,
    # legacy Office files (doc / xls / ppt / rtf) through their PDF preview. At most
    # DRIVE_TEXT_MAX_BYTES of text (UTF-8) a file are kept; a PDF is read in a child process
    # killed after DRIVE_TEXT_TIMEOUT_SECONDS.
    drive_text_enabled: bool = True
    drive_text_max_bytes: int = 1024 * 1024
    drive_text_max_input_bytes: int = 100 * 1024 * 1024
    drive_text_timeout_seconds: float = 120.0
    # §29.6 (2026-10-25): Word / Excel / PowerPoint (OOXML) and OpenDocument files are read
    # straight from the package, whatever their size (ranged reads of the object: the central
    # directory and the text parts only, never the media). At most this many uncompressed bytes
    # of XML are parsed a file (a zip bomb stops here; the text cap usually stops it earlier).
    drive_text_max_xml_bytes: int = 64 * 1024 * 1024
    drive_housekeeping_interval_seconds: int = 600
    # §6.2: per person per minute, upload sessions (a folder upload makes hundreds) and parts
    # (16 MiB x 4/s), and active sessions at once.
    drive_upload_rate_limit_per_user: int = 600
    drive_part_rate_limit_per_user: int = 240
    drive_max_active_uploads: int = 1000
    # §2: CompleteMultipartUpload's read timeout (the join copies the object), how long a
    # complete request waits for it before answering 202 completing, and when the housekeeping
    # takes over a completion that has not finished.
    drive_complete_timeout_seconds: float = 600.0
    drive_complete_wait_seconds: float = 20.0
    drive_completing_stale_minutes: int = 10
    # M162 (docs/DRIVE.md §10.2): older versions kept, the newest DRIVE_VERSIONS_MAX per file and
    # each at most DRIVE_VERSIONS_DAYS after a newer one replaced it (the current one always).
    drive_versions_max: int = 10
    drive_versions_days: int = 30
    # §10.3: a copy made inside the request (bytes of the current versions, files and folders).
    drive_copy_max_bytes: int = 1024 * 1024 * 1024
    drive_copy_max_items: int = 500
    # §7.2: one ZIP holds at most this many entries and bytes; ZIPs streaming at once per person and
    # in the whole process (more: 429).
    drive_zip_max_entries: int = 10_000
    drive_zip_max_bytes: int = 20 * 1024 * 1024 * 1024
    drive_zip_per_user: int = 2
    drive_zip_total: int = 4
    # M163 (docs/DRIVE.md §9, phase D4): external share links. A new link's expiry when none is
    # chosen (the longest is the workspace's setting), how long an unlocked password stays
    # unlocked in one browser, how long the public side's events are kept, and the rate limits
    # of §9.4 (per IP per minute: every public request, and unknown or stopped links; per link
    # per minute: downloads; passwords: per link in 10 minutes and per IP per minute; per person
    # per minute: new links).
    drive_share_default_days: int = 7
    drive_share_unlock_hours: int = 12
    drive_share_events_days: int = 180
    drive_share_rate_limit_per_ip: int = 120
    drive_share_bad_rate_limit_per_ip: int = 20
    drive_share_download_rate_limit_per_link: int = 60
    drive_share_password_attempts_per_link: int = 10
    drive_share_password_rate_limit_per_ip: int = 20
    drive_link_create_rate_limit_per_user: int = 30
    # M236 (docs/WIKI.md §34.25): Docs pages' public links. A new link's expiry when none is chosen
    # (U5: 30 days; the longest is the workspace's setting), how long an unlocked password stays
    # unlocked in one browser, how long the public side's events are kept, how long a picture's or
    # a file's signed address works, the public files' rate per IP per minute and new links per
    # person per minute. The other limits of the public side (every request, unknown or stopped
    # links, passwords) are the drive's: one budget per address for both kinds of link.
    wiki_share_default_days: int = 30
    wiki_share_unlock_hours: int = 12
    wiki_share_events_days: int = 180
    wiki_share_file_url_seconds: int = 3600
    wiki_share_file_rate_limit_per_ip: int = 600
    wiki_link_create_rate_limit_per_user: int = 30
    # CF1 (docs/CHANNEL_FILES.md §3.3): the zone (an IANA name) of the month folders
    # 「投稿のファイル > 2026-10」 that files posted in a channel go to.
    channel_files_tz: str = "Asia/Tokyo"
    # Outbox relay (ARCHITECTURE.md §6)
    outbox_poll_interval_seconds: float = 1.0
    outbox_batch_size: int = 100
    outbox_max_attempts: int = 10
    outbox_retention_days: int = 7


@lru_cache
def get_settings() -> Settings:
    return Settings()


def build_settings(**overrides: Any) -> Settings:
    """Settings that ignore any .env file (tests and CLI tools)."""
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]
