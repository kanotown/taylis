# DATA_MODEL

PostgreSQL 17 上のデータモデル。DDL は設計上のスケッチであり、実際のマイグレーションは
Alembic で段階的に作る (IMPLEMENTATION_PLAN.md の各マイルストーン参照)。

CLAUDE.md が挙げるエンティティとの対応:
User → `users`、Session → `sessions`、Device → `devices`、Channel → `channels`、ChannelMember → `channel_members`、
Message → `messages`、MessageReaction → `reactions`、ReadState → `read_states`、
NotificationPreference → `notification_preferences`、OutboxEvent → `outbox_events`、Attachment → `attachments`。

前提拡張: `citext` (大文字小文字を無視する一意制約)、`pgroonga` (全文検索、M9)。

## 1. ER 概要

```
users 1---* devices 1---* sessions
users 1---* user_identities   (M48 Google でログイン。sso_requests / sso_tickets は短命)
users 1---* channel_members *---1 channels
users 1---* read_states *---1 channels
users 1---* notification_preferences *---1 channels
channels 1---* messages 1---* reactions
                        1---* attachments
                        1---* messages (parent_id: スレッド返信)
channels 1---* canvases 1---* canvas_revisions   (M41。canvas_templates は独立)
channels 0..1---* calendar_events 1---* calendar_event_alarms *---1 users   (M51。channel_id NULL = 自分用)
channels 0..1---* tasks 1---* task_assignees / task_due_alarms *---1 users   (M55。channel_id NULL = 自分用)
outbox_events (独立。channel_id / audience で配信先を持つ)
push_deliveries *---1 devices   (event_id は outbox_events.id を参照するが FK は張らない)
users 1---* notification_digest_items *---1 messages   (M192。止めていた間のメンション・DM)
audit_logs *---1 users (actor)
users 1---* mcp_tokens   (M195-1。MCP の入口 /mcp でだけ使うアクセストークン。M195-2: OAuth の接続も)
mcp_oauth_clients 1---* mcp_tokens (kind 'oauth') 1---* mcp_oauth_tokens   (M195-2。OAuth のクライアントと発行したトークン)
mcp_oauth_clients 1---* mcp_oauth_requests *---0..1 users   (M195-2。同意を待つ要求と使い捨てのコード)
provider_keys *---0..1 users (set_by)   (M197。管理画面で入れた外のサービスの API キー。暗号化して事業者ごとに 1 行。M212 で Notion のトークンも)
notion_sync 0..1---0..1 wiki_pages (parent_page_id)   (M212。Notion からの同期の設定。1 行だけ)
notion_sync_runs *---0..1 users (requested_by)   (M212。同期の回ごとの報告。最近 20 回)
messages 1---0..1 message_embeddings   （M204。意味検索のベクトル。オンのサーバだけ）
```

## 2. ID とシーケンスの役割

このシステムには 3 種類の識別子がある。役割を混ぜないこと。

| | `messages.id` (UUIDv7) | `seq` (チャンネル内シーケンス) | `client_msg_id` (UUIDv4) |
| --- | --- | --- | --- |
| 生成者 | サーバ (作成時) | サーバ (`channels.last_seq` を +1) | クライアント (送信前) |
| 一意性 | グローバル | チャンネル内 | 送信者内 (`UNIQUE (sender_id, client_msg_id)`) |
| 性質 | 時刻順だが順序保証なし。隙間だらけ | 隙間なし、厳密単調 (1, 2, 3, ...) | 意味なし |
| 用途 | 参照 (URL、リアクション / 添付の FK、編集・削除の対象指定) | 並び順、履歴ページング (カーソル)、差分同期カーソル、既読位置、未読数 | 再送の重複排除、楽観的 UI の突き合わせ |
| クライアントの扱い | 主キー | ソートキー・カーソル | 送信キューのキー |

メッセージの順序はクライアントの時刻に依存しない。`created_at` は表示専用。

### seq の採番

```sql
UPDATE channels SET last_seq = last_seq + 1 WHERE id = $1 RETURNING last_seq;
```

- この UPDATE がチャンネル行をロックするので、同一チャンネルへの書き込みはコミットまで直列化される。
  → コミット順 = seq 順。差分取得時に「後から小さい seq が現れる」ことがない。
- トランザクションがロールバックすればカウンタも戻るので、seq は隙間なく連続する。
- seq を消費する操作 = チャンネルのタイムラインに影響する操作:
  メッセージ作成・編集・削除、リアクション追加・削除、スレッド返信の作成 (返信自身の seq)。
- seq を消費しない操作: 既読更新、通知設定、チャンネル名変更、メンバー追加・削除、ユーザー情報変更。

### 不変条件

1. `channels.last_seq` = そのチャンネルで採番した最大の seq。`1..last_seq` はすべて使われている。
2. **seq を 1 つ消費するたびに、その seq を持つ outbox イベントがちょうど 1 つ作られる**。
   クライアントはこれを使って WS イベントの欠落を検知する (SYNC_PROTOCOL.md §7)。
3. `messages.updated_seq >= messages.seq`。`updated_seq` は単調増加。
4. `read_states.last_read_seq <= channels.last_seq` (サーバ側で clamp)。
5. `messages` の `(channel_id, seq)` は一意。`updated_seq` は一意でない
   (スレッド返信作成時に親の `updated_seq` も同じ値に更新する)。

## 3. テーブル定義

### users

```sql
CREATE TABLE users (
  id                    uuid PRIMARY KEY,                 -- UUIDv7
  username              citext NOT NULL UNIQUE,           -- 3..32 文字, [a-z0-9._-]
  display_name          text NOT NULL,
  email                 citext UNIQUE,                    -- 任意
  password_hash         text,                             -- argon2id。NULL = Google でログインする人 (M48、パスワードでは入れない)
  must_change_password  boolean NOT NULL DEFAULT true,    -- 管理者が設定した仮パスワードの間は true
  role                  text NOT NULL DEFAULT 'member',   -- 'admin' | 'manager' (M142 「運営」、docs/ROLES.md) | 'member' | 'guest' | 'bot'。CHECK 制約なし (値は API で検査)
  timezone              text,
  title                 text,                             -- M11d: 肩書 (プロフィールカード)
  status_text           text,                             -- M11d: カスタムステータス。期限切れは無いものとして返す
  status_emoji          text,
  status_expires_at     timestamptz,
  dnd_until             timestamptz,            -- M12c 通知を一時停止 (過ぎたら無いものとして返す)。= ステータスのメニューの「取り込み中」。9999-12-31T00:00:00Z は「解除するまで」(PRESENCE.md §11)
  quiet_hours_start     smallint,               -- M12c 分 (0-1439)、start > end なら日をまたぐ
  quiet_hours_end       smallint,
  quiet_hours_days      smallint[],             -- 0 = 月 … 6 = 日 (NULL = 毎日)
  quiet_hours_tz        text,                   -- IANA タイムゾーン。API では quiet_hours {start, end, days, tz}
                                                -- 2026-10-13 (移行 0117) 既定は 22:00〜7:00・毎日・Asia/Tokyo。人の新しいアカウントはこれで作り、
                                                -- 移行で窓の無い人（bot 以外）にも入れた。本人が外せば NULL
  notify_keywords       text[],                 -- M12g 通知キーワード (本文に含まれればメンション扱い、20 個まで)
  presence_hidden       boolean NOT NULL DEFAULT false,  -- L4 (M31) 在席を隠す: 他の人には常に offline に見える。ステータスのメニューの「オフライン表示」(PRESENCE.md §11)
  presence_manual       varchar(16) CHECK (presence_manual IN ('away')),  -- 移行 0111、PRESENCE.md §11: 'away' = 自分で選んだ「離席中」(つながっている間 hub が away と配る)。NULL = 自動。UserMe だけに載る
  notification_default  text NOT NULL DEFAULT 'mentions', -- M35 通知の全体設定 'all' | 'mentions' | 'none' (UserMe と PATCH /users/me)
  times_notification_default text NOT NULL DEFAULT 'mentions', -- 2026-10-30 (0129) 他の人の times の既定 'mentions' | 'all'。'all' は静かな未読も外す (PUSH_NOTIFICATIONS.md §4、SYNC_PROTOCOL.md §10.5)
  activity_read_at      timestamptz NOT NULL DEFAULT now(), -- M39 アクティビティの既読位置 (「すべて既読にする」。進むだけ)。メンション・スレッドの返信は read_states / thread_follows の last_read_seq で読んだものも既読 (2026-10-06)。開いた項目は activity_item_reads (2026-10-07、MOBILE_UI.md §6.4)
  notify_reactions      boolean NOT NULL DEFAULT false,   -- M39 自分の投稿へのリアクションをプッシュする (アクティビティには常に出る)
  notify_tasks          boolean NOT NULL DEFAULT true,    -- M55 タスクの割り当てと期限をプッシュする (TASKS.md §5)
  notify_digest         boolean NOT NULL DEFAULT true,    -- M192 (移行 0133) 止めていた間のメンション・DM を、止めている状態が終わったら 1 件にまとめてプッシュする (PUSH_NOTIFICATIONS.md §18)。オフなら記録しない
  quick_reactions       text[],                 -- M50 長押しの「リアクションの候補」1〜6 個 (重複なし・普通の絵文字。2026-10-13 からカスタム絵文字の `:name:` も)。NULL = クライアントの規則 (最近使った順、足りなければ既定)
  nav_items             jsonb,                  -- M111 サイドバーの項目 / ホームのタイルの順と表示 [{key, visible}] (64 個まで、key は ^[a-z][a-z0-9-]{0,31}$ で重複なし、知らない key もそのまま保存)。NULL = 既定 (apps/shared/nav-items.json、MOBILE_UI.md §14)
  desktop_places        jsonb,                  -- 2026-10-12 (移行 0115) Desktop / Web の場所の置き場所 {rail: bool, items: [{key, place}], times_before}、place は 'rail'（場所のレール）| 'sidebar'（サイドバーの上の行）| 'hidden'（「その他」だけ）。times_before はサイドバーの Times の節がその前に立つセクション（favorites・channels・dms・自分のセクションの id・末尾の end、NULL = 既定の「チャンネル」の上。消えたセクションの id も既定。TIMES_FEED.md §7）。NULL = 既定 (MOBILE_UI.md §18.2)。nav_items とは別で、スマホのタイルの表示は変わらない。スマホは読まない
  locale                text,                   -- M115 UI の言語 'ja' | 'en' | 'zh-Hans'。NULL = 端末に合わせる (Accept-Language)。1 人向けのサーバの文 (エラー・プッシュ・知らせ) もこれ (I18N.md §1)
  composer_mode         text,                   -- 2026-10-06 Desktop / Web の入力欄 'rich' (リッチ: 見たまま編集、同じ Markdown を書く) | 'markdown' (記号を打つ)。NULL = 選んでいない = リッチ。PATCH /users/me で設定し、別の端末へは user.updated で揃う。スマホはまだ読まない
  docs_editor_mode      text,                   -- M150 (2026-10-08, 移行 0110) Desktop / Web のドキュメントのページの編集 'wysiwyg' (見たまま: 同じ Markdown を書く、WIKI.md §22.6・§27) | 'markdown' (エディタ + プレビュー)。NULL = 選んでいない = 見たまま。PATCH /users/me で設定し、別の端末へは user.updated で揃う。スマホは読まない (M153 まで Markdown)
  avatar_key         text,                          -- プロフィール画像のオブジェクトキー (avatars/<user_id>/<uuid>、M14a)
  avatar_updated_at  timestamptz,                   -- 画像の版。UserPublic に載り、クライアントはこれでキャッシュする
  bot_kind              varchar(16),            -- M98 bot の用途。'feed' = チャンネルのフィードのボット (UserPublic.bot_kind、リンクプレビューを自動で取る。SECURITY.md §14)、'reservation' = 予約の記録のチャンネルのボット (M99、M112、RESERVATIONS.md)、'ai' = AI のボット (`ai_agents` のボット。作るときに付け、移行 0093 で今あるもの (削除したものも) に付けて `updated_at` を進めた。@ メンションの候補に出すボットはこれだけ、AI.md §2.1)。それ以外の bot と人は NULL
  created_at            timestamptz NOT NULL DEFAULT now(),
  updated_at            timestamptz NOT NULL DEFAULT now(),
  deactivated_at        timestamptz,                      -- 無効化 (ログイン不可、表示は残す)
  last_login_at         timestamptz,            -- M116 最終ログイン (新しいセッションを作った時刻。refresh は数えない)。管理者だけが見る (docs/ANALYTICS.md §2.1)
  last_active_at        timestamptz             -- M116 最終利用 (認証付きの要求・WS の接続と active な ping。5 分に 1 回まとめて書く、ANALYTICS.md §2.2)
);
```

**user_activity_hours (M116、docs/ANALYTICS.md §2.2)**: `(user_id → users ON DELETE CASCADE, hour timestamptz)` が主キー、
`hour` に索引。その人がアプリを使った UTC の 1 時間ごとに 1 行 (最終利用と同じまとめ書きで `ON CONFLICT DO NOTHING`)。
管理者のアナリティクスの「1 日の利用メンバー数」だけが読む。120 日 (`ACTIVITY_RETENTION_DAYS`) で消す。

自由登録は無い。管理者が CLI または `POST /admin/users` で作成し、仮パスワードを本人に渡す。
削除は無効化のみ。メッセージの `sender_id` 参照を保つ。「削除」(本人の「アカウントを削除」M104、管理者の匿名化 M10) は
行を消さずに匿名化する: `username = deleted-<id の先頭 12 桁>`、`display_name = 退会したユーザー`、個人情報の列を NULL、
`deactivated_at` を付ける (docs/MODERATION.md §2)。

**ユーザー名の変更 (M96)**: ユーザー名は作った後も変えられる (移行なし、`server/app/modules/users/username.py`)。

- 誰が: 本人は `PATCH /users/me {username}` (ゲストも。ほかの欄と同じトランザクションで、どれかが拒まれれば何も変わらない)、
  管理者は `PATCH /admin/users/{id} {username}` (人もボットも、自分も。AI のボットの名前もここで変える)。ボットはログイン
  しないので本人の変更は無い。
- 検証: `^[a-z0-9._-]{3,32}$` (422)、大文字小文字を無視して一意 (citext、`409 username_taken`。2 人が同じ空いた名前を同時に
  取ると、後の方は一意制約で待ってから違反し、トランザクションごと戻して同じ `409 username_taken`: REVIEW-v0.1.30 #7)、グループ名と同じ名前空間
  (`409 username_taken`)、予約語 `here` / `channel` / `everyone` / `all` / `group` (groups の `RESERVED_NAMES`) と
  `deleted-` で始まる名前 (匿名化した人の形) は `409 username_reserved`。今と同じ名前は変更なし (数えない)。
- 本人の変更は 24 時間に 3 回まで (`429 username_change_limited`、`Retry-After`・`details.retry_after_seconds` / `limit` /
  `window_hours`)。数えるのは監査ログの `user.username_changed` で本人が actor の行 (管理者による変更は数えない)。
  管理者は制限なし。
- 同じトランザクションで: `user.updated` (全員へ。クライアントはディレクトリ・`@` の補完・自分の表示を更新)、監査
  `user.username_changed` (`from`・`to`・`by: self | admin`、actor)。管理者の変更は `admin.user_updated` にも残る。
- times: 本人の times の名前が古い名前から作った形 (`times-{古い名前}`、または `-2` … `-20`) のままなら
  `times-{新しい名前}` (使われていれば `-2` …) に変え、`channel.updated` をメンバーへ。手で付けた名前は変えない。
  空きが無ければ名前はそのまま (確かめた後に同時に作られたチャンネルに取られたときも。改名そのものは成功する)。監査の `times_channel {from, to}`。
- 変わらないもの: セッションと refresh token (トークンは user id)、保存されたメンション (`<@id>`、メッセージ・キャンバス・
  タスクの本文)、Google でログイン (アドレスで結び付け)、取り込み (import_refs)、名簿 (並べ替えに今の名前を使うだけ)。
- **古い名前はすぐに解放する** (SECURITY.md §2.9 のなりすましの注意と監査)。古い名前が残る場所 (直さない): 本文に手で打った
  `@古い名前` (補完を使わずに送った字そのもの)、TOTP の認証アプリのラベル (`otpauth://` は設定時の名前)、以前の
  `cli export-channel` の書き出し、取り込みの結果の表、監査の過去の行、端末の資格情報ストアと端末の DB の名前
  (`server|username`。サインインし直すまで古い名前のまま。表示とログイン画面の初期値は今の名前、WORKSPACES.md §4)。

### devices (端末)

```sql
CREATE TABLE devices (
  id                       uuid PRIMARY KEY,
  user_id                  uuid NOT NULL REFERENCES users(id),
  platform                 text NOT NULL,                     -- 'ios' | 'android' | 'desktop'
  push_provider            text NOT NULL DEFAULT 'none',      -- 'apns' | 'fcm' | 'none'
  push_token               text,                              -- 無効になったら NULL に戻す
  push_relay_tag           text,                              -- 0163 公開の中継の handle を push_token に入れているときの、端末の印 (PUSH_RELAY.md §4.2)。端末のトークンのときは NULL
  push_environment         text,                              -- apns: 'sandbox' | 'production'
  push_token_invalid_reason text,                             -- 'unregistered' | 'invalid_token' (再登録で消す)
  base_url                 text,                              -- 2026-10-06 (0088) この端末がサーバに届くアドレス (PUT /devices/current の PUBLIC_BASE_URL か要求の URL)。iOS のプッシュの署名つきアイコン URL の前半 (PUSH_NOTIFICATIONS.md §16)
  device_name              text,
  app_version              text,
  locale                   text,                              -- M115 アプリの言語 (ログイン・更新・SSO・PUT /devices/current の Accept-Language)。users.locale が NULL の時のプッシュの言語 (I18N.md §1)
  enabled                  boolean NOT NULL DEFAULT true,     -- ログアウト / セッション失効 / 管理者操作で false
  disabled_reason          text,
  last_seen_at             timestamptz,
  created_at               timestamptz NOT NULL DEFAULT now(),
  updated_at               timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX devices_push_token_uniq ON devices (push_provider, push_token) WHERE push_token IS NOT NULL;
CREATE INDEX devices_user_enabled_idx ON devices (user_id) WHERE enabled;
```

- ログインのたびに 1 行作る (クライアントが `platform` / `device_name` / `app_version` を送る)。
  `app_version` は Desktop がタグの版（`0.1.112`）、iOS が「版 (ビルド)」（`1.1.1 (159)`）、Android が「versionName (versionCode)」
  （`1.1.2 (62)`）、ブラウザは送らない（null。2026-12-09 までは `0.1.0`、iOS ビルド 159 までは固定の `0.1.0`）。どれもセッションが
  始まるたびに `PUT /devices/current` で送り直す（PUSH_NOTIFICATIONS.md §3）。
  ログアウトやセッション失効で `enabled = false`。セッションは静かに期限切れになるので、有効な (失効も期限切れも
  していない) セッションが 1 つも無い端末は 1 時間ごとの掃除 (app.main の purge ループ) が
  `disabled_reason = 'session_expired'` で無効にし、プッシュの送信直前にも有効なセッションを確かめる
  (`skipped / session_expired`)。以前は期限切れの端末が有効なままで、本文入りのプッシュを受け取り続けていた (M28a)。
- プッシュトークンは後から `PUT /devices/current` で登録・更新する。同じ `(push_provider, push_token)` が
  別の行にあれば、その行のトークンを NULL にしてから付け替える (端末を別ユーザーが使い始めた場合)。
- `push_relay_revocations`（0163、公開の中継をするサーバだけが使う）：`tag_hash`（bytea、主キー）、`revoked_at`、`expires_at`。
  サインアウトで止めた handle の記録で、トークンも持ち主も分からない。91 日で消す（PUSH_RELAY.md §4.5）。
- 1 ユーザーが複数端末・複数トークンを持つ前提。Desktop は `push_provider = 'none'`。

### sessions (refresh token)

```sql
CREATE TABLE sessions (
  id                  uuid PRIMARY KEY,
  user_id             uuid NOT NULL REFERENCES users(id),
  device_id           uuid NOT NULL REFERENCES devices(id),
  refresh_token_hash  bytea NOT NULL UNIQUE,   -- sha256(現在の refresh token)
  prev_token_hash     bytea UNIQUE,            -- 直前のトークン。ローテーション直後の再送を許容するため
  rotated_at          timestamptz,
  last_ip             text,                    -- 文字列で保持 (最大 45 文字)
  created_at          timestamptz NOT NULL DEFAULT now(),
  last_used_at        timestamptz NOT NULL DEFAULT now(),
  expires_at          timestamptz NOT NULL,    -- sliding: 最終ローテーション + 30 日。絶対上限は created_at + 180 日
  revoked_at          timestamptz,
  revoke_reason       text,                    -- 'logout' | 'reuse_detected' | 'admin' | 'password_changed' | 'expired' | 'anonymized' | 'merged'（M242：まとめ先の古いセッション）
  auth_method         varchar(16),             -- M214：password | google | apple | device（NULL = 0144 より前）
  reauth_at           timestamptz              -- M214：本人と最後に確かめた時刻（開いたとき・POST /auth/reauth）
);
CREATE INDEX sessions_user_active_idx ON sessions (user_id) WHERE revoked_at IS NULL;
```

1 行 = 1 端末のログイン。access token (JWT) は `sid` にこの id を持つ。ローテーションと再利用検知の
手順は SECURITY.md §2。

- M214（移行 0144、docs/SIGN_IN.md §5.7）：`reauth_at` から 10 分の間だけ、そのセッションはログイン方法の連携・解除と
  （パスワードの無い人の）パスワードの設定ができる。ログイン・招待の受諾・復帰リンクで開いたセッションは開いた時刻、
  0144 より前のセッションは NULL（先に `POST /auth/reauth`）。M219 の端末の承認で開くセッションは NULL のまま。

### channels

```sql
CREATE TABLE channels (
  id               uuid PRIMARY KEY,
  type             text NOT NULL,              -- 'public' | 'private' | 'dm' | 'group_dm'
  name             citext,                     -- public / private のみ。1..80 文字
  topic            text,
  purpose          text,
  dm_key           text,                       -- dm / group_dm のみ。ソート済み user_id を ',' で結合し sha256 hex
  created_by       uuid REFERENCES users(id),
  last_seq         bigint NOT NULL DEFAULT 0,  -- チャンネル内シーケンスの現在値
  last_message_at  timestamptz,                -- 一覧の並び替え用
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  archived_at      timestamptz,
  posting_policy   varchar(16) NOT NULL DEFAULT 'everyone', -- M15a: 'everyone' | 'owners' (アナウンス)
  times_owner_id   uuid REFERENCES users(id),  -- M24: この人の times (1 人 1 つ、DM には付けない)
  files_to_drive   boolean,                    -- CF1 (0126): 投稿したファイルをチャンネルのドライブに入れるか。NULL = workspace_settings.channel_files_to_drive に従う
  guest_joinable   boolean NOT NULL DEFAULT false, -- M244 (0154): ゲストが一覧から探して自分で参加できる。公開のときだけ効く（M249 から times も）(SECURITY.md §3.1)
  merged_into_id   uuid REFERENCES channels(id) ON DELETE SET NULL, -- M245 (0155): このチャンネルを統合した先 (アーカイブ済み。戻すと NULL、MEMBERSHIP.md §7)
  CHECK ((type IN ('public', 'private')) = (name IS NOT NULL)),
  CHECK ((type IN ('dm', 'group_dm')) = (dm_key IS NOT NULL)),
  CHECK (posting_policy IN ('everyone', 'owners'))
);
CREATE UNIQUE INDEX channels_name_uniq   ON channels (name)   WHERE name IS NOT NULL;
CREATE UNIQUE INDEX channels_dm_key_uniq ON channels (dm_key) WHERE dm_key IS NOT NULL;
CREATE UNIQUE INDEX channels_times_owner_uniq ON channels (times_owner_id) WHERE times_owner_id IS NOT NULL;
```

**times (M24)**: 一人ひとりの作業ログ用のチャンネル (Slack の times 文化)。研究室以外でも使える汎用機能。

- `POST /times` で自分の times を作る (冪等: あればそれを返す 200、作れば 201)。公開チャンネル `times-{username}`
  (名前が使われていれば `-2`, `-3` …)。ユーザー名を変えると、その形のままの名前は新しい名前に付いていく (M96、users
  「ユーザー名の変更」)。作った本人が owner。名簿 (M23) の指導教員は自動でメンバーになる。
  後から指導教員が付いたときも、その学生の times に加える。
- admin は既存のチャンネル (Mattermost から取り込んだ times など) を誰かの times に指定・解除できる
  (`PATCH /channels/{id}` の `times_owner_id`。DM は不可、1 人 1 つで重なれば 409 `times_exists`、guest は不可)。
- 誰でも書き込める。owner は「他の人はスレッドだけ」(`posting_policy = owners`、M15a と同じ) に切り替えられる。
- **静かな未読** (SYNC_PROTOCOL.md §10.5): 他人の times は、その人が通知レベルを `all` にしていない限り、
  未読があっても太字にせず「未読あり」にも数えない (メンションのときだけ未読・バッジ・プッシュ)。自分の times と、
  `all` にした他人の times は普通のチャンネルと同じ。

**最後のメッセージ (M49、MOBILE_UI.md §7.1)**: 列は足さない。会員への応答の `ChannelOut.last_message`
(`{id, sender_id, type, seq, excerpt, has_attachments, created_at}`) は、その都度 messages から求める:
会話ごとに `uq_messages_channel_seq` を逆順にたどり、削除済みでなくタイムラインに出る行 (トップレベルか
`also_in_channel`) の最初の 1 件 (LATERAL、1 クエリ)。編集は seq を変えないので、編集された最後の行は最後のまま。
数十会話で 1 ms 前後 (chikuwa_perf、103 会話・47 万件、温まった状態)。重くなったら `channels.last_message_id` を
`last_message_at` と同じトランザクションで持つ (削除時の付け替えが要る)。

### DM と通常チャンネルの違い

| | public | private | dm | group_dm |
| --- | --- | --- | --- | --- |
| 名前 | あり (一意) | あり (一意) | なし (相手の名前を表示) | なし (メンバー名を列挙) |
| 作成 | 誰でも | 誰でも | `POST /dms {user_ids:[u]}`。`dm_key` で既存を返す (冪等) | `POST /dms {user_ids:[...]}` 3..9 人 |
| メンバー変更 | join / leave / 招待 / 除外 | 招待 / 除外 / leave | 不可 (固定 2 人。自分宛ては 1 人) | 不可 (別の組み合わせは別チャンネル) |
| 一覧 | ブラウズ可 | メンバーのみ | メンバーのみ | メンバーのみ |
| アーカイブ | 可 | 可 | 不可 | 不可 |
| 投稿制限 (M15a) | 可 | 可 | 不可 | 不可 |
| 種類の変換 (M15b) | → private (owner / admin) | → public (admin) | 不可 | 不可 |
| 通知の既定 | mentions | mentions | all | all |
| times (M24) | 可 | 可 | 不可 | 不可 |
| メッセージ / 既読 / 同期 / 検索 | すべて共通 | | | |

`dm_key` は `sha256(",".join(sorted(user_ids)))` の hex。作成は `INSERT ... ON CONFLICT (dm_key) DO NOTHING`
の後に `SELECT` で解決し、同時作成でも 1 つに収束させる。

### channel_members (メンバーシップ)

```sql
CREATE TABLE channel_members (
  channel_id  uuid NOT NULL REFERENCES channels(id),
  user_id     uuid NOT NULL REFERENCES users(id),
  role        text NOT NULL DEFAULT 'member',   -- 'owner' | 'member'
  joined_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (channel_id, user_id)
);
CREATE INDEX channel_members_user_idx ON channel_members (user_id);
```

メンバーシップはチャンネルから独立した行で表す。すべての閲覧・投稿・添付・検索の権限判定はこの表で行う。
ロールは後から追加できるよう text にしておく (複雑な RBAC は作らない)。

### read_states (既読位置)

```sql
CREATE TABLE read_states (
  user_id        uuid NOT NULL REFERENCES users(id),
  channel_id     uuid NOT NULL REFERENCES channels(id),
  last_read_seq  bigint NOT NULL DEFAULT 0,        -- 「seq <= この値は既読」
  updated_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, channel_id)
);
```

- メッセージごとの既読行は作らない。ユーザー × チャンネルで 1 行。
- 参加時に `last_read_seq = channels.last_seq` で作る (参加前のメッセージは未読にしない)。退出しても残す。
  再参加 (join / メンバー追加) でも残った行を同じ値まで進める (`ON CONFLICT DO UPDATE` で `GREATEST`)。
  以前は残った行がそのまま使われ、離れていた間の投稿が全部未読になっていた (M28a)。
- 更新は常に `GREATEST(last_read_seq, $new)` で、後退しない。複数端末は `read.updated` イベントで揃える
  (SYNC_PROTOCOL.md §10)。行がまだ無いときの最初の書き込みは `INSERT ... ON CONFLICT DO UPDATE` (thread_follows の
  既読位置も同じ): 2 端末が同時に最初の 1 行を作っても主キーで衝突しない (M28a)。
- 一覧・要約・プッシュのバッジは、チャンネルごとではなく利用者のチャンネル全部を 1 つのクエリ
  (`VALUES` の位置表と messages の結合を channel_id で集計) で数える (`reads.counts_for_user`、M28a)。
- 未読数はカウンタを持たず、seq の範囲から導出する (数十チャンネル × 数十人なら十分速い)。
  `channels.last_seq - last_read_seq` の引き算ではなく COUNT を使うのは、編集・リアクション・スレッド返信も
  seq を消費するため引き算では過大になるから。

```sql
SELECT count(*)                                                              AS unread_count,
       count(*) FILTER (WHERE $me = ANY (mentioned_user_ids) OR $me = ANY (keyword_user_ids) OR mention_all)  AS mention_count
FROM messages m
WHERE m.channel_id = $channel AND m.seq > $last_read_seq
  AND m.sender_id <> $me
  AND (m.parent_id IS NULL OR m.also_in_channel) AND m.deleted_at IS NULL AND m.type = 'user';
```

スレッドの返信は数えない。ただし「チャンネルにも送信」した返信 (`also_in_channel`、M15c) はチャンネルの
タイムラインに並ぶので数える。
自分の投稿は数えない (スレッドの返信を送ってもチャンネルの既読位置は進まないため、位置より後に自分の投稿が残りうる)。

自分の送信は同一トランザクションで `last_read_seq` を進めるので、自分のメッセージは未読にならない。

### thread_follows (フォロー中スレッドと、その既読位置)

```sql
CREATE TABLE thread_follows (
  parent_id      uuid NOT NULL REFERENCES messages(id),   -- parent_id IS NULL の行
  user_id        uuid NOT NULL REFERENCES users(id),
  following      boolean NOT NULL DEFAULT true,           -- false = フォローしていない (読んだだけ、または手動で外した)
  unfollowed_at  timestamptz,                             -- 手動で外した時刻。これがある行は自動フォローで戻さない
  last_read_seq  bigint NOT NULL DEFAULT 0,               -- このスレッドで読んだ最後の返信の seq
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (parent_id, user_id)
);
CREATE INDEX thread_follows_user_idx ON thread_follows (user_id, following);
```

- 親メッセージ × ユーザーで 1 行。返信の作成時に親の投稿者・返信者・スレッド内でメンションされた人のうち
  **チャンネルのメンバー**を自動でフォローする (`ON CONFLICT DO UPDATE … WHERE unfollowed_at IS NULL`: 読んだだけの行は
  フォローに変わり、手動で外した行は戻さない)。スレッドを既読にしただけではフォローしない (`following=false` の行を作る)。
- フォロワー・一覧・件数は、そのチャンネルのメンバーである行だけを数える (メンションされた部外者や、抜けた人には
  スレッドの本文や状態を見せない)。
- 返信もチャンネルの `seq` を消費するので、スレッド内の位置も `seq` で表せる。未読数は `read_states` と同じく
  導出する (THREADS.md §2 のクエリ)。チャンネルの未読 (`read_states`) とは独立で、返信はそちらに数えない。
- `message.created` の `parent_thread.participant_ids` と `thread.updated` の宛先はこの表の `following=true`。
- `POST /threads/read-all` (2026-10-09) は自分の `following=true`・参加中のチャンネル・親が削除されていない行の
  `last_read_seq` を 1 つの `UPDATE` で最新の返信の `seq` へ進める (進むだけ。THREADS.md §3.2)。

### bookmarks (保存したメッセージ、M11c)

```sql
CREATE TABLE bookmarks (
  user_id     uuid NOT NULL REFERENCES users(id),
  message_id  uuid NOT NULL REFERENCES messages(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, message_id)
);
CREATE INDEX bookmarks_user_idx ON bookmarks (user_id, created_at);
```

- 個人データなのでチャンネルの `seq` を消費しない。端末間は `bookmark.updated` (audience=user) で揃え、
  bootstrap には id の一覧 (`bookmarks`) だけを入れる。一覧は `GET /bookmarks` (保存した順、カーソル)。
- ピン留め (`messages.pinned_at`) はチャンネル全員に見えるので `seq` を消費し、`message.updated (change=pin)`
  で配る。両方ともメッセージの削除で消える (一覧から外れる)。

### scheduled_messages (予約送信、M12d)

```sql
CREATE TABLE scheduled_messages (
  id               uuid PRIMARY KEY,
  user_id          uuid NOT NULL REFERENCES users(id),
  channel_id       uuid NOT NULL REFERENCES channels(id),
  parent_id        uuid REFERENCES messages(id),        -- スレッドへの返信なら親
  client_msg_id    uuid NOT NULL UNIQUE,                 -- 投稿時の冪等キーになる
  body             text NOT NULL,
  attachment_ids   uuid[],
  send_at          timestamptz NOT NULL,
  also_in_channel  boolean NOT NULL DEFAULT false,       -- 返信の「チャンネルにも送信」(0130)
  priority         varchar(16),                          -- important | urgent (トップレベルだけ、0130)
  ack_requested    boolean NOT NULL DEFAULT false,       -- 「確認を求める」(トップレベルだけ、0130)
  status           varchar(16) NOT NULL DEFAULT 'pending', -- pending | sent | failed | cancelled
  error            text,                                 -- failed の理由 (エラーコード)
  sent_message_id  uuid REFERENCES messages(id),
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX scheduled_messages_due_idx  ON scheduled_messages (status, send_at);
CREATE INDEX scheduled_messages_user_idx ON scheduled_messages (user_id, send_at);
```

- ワーカー (`scheduled_send_interval_seconds`、既定 15 秒) が `status = pending AND send_at <= now()` を
  `FOR UPDATE SKIP LOCKED` で取り、通常のメッセージ作成 (`client_msg_id` が冪等キー) で投稿してから `sent` にする。
  投稿と `sent` の間で落ちても、次回は同じ `client_msg_id` で既存メッセージが返るので二重投稿にならない。
- 投稿できない (退出済み、アーカイブ、添付が無効) ときは `failed` + `error`。本人の各端末には `scheduled.updated`
  (audience=user) で pending / sent / failed / cancelled の変化が届く。一覧は `GET /scheduled` (pending のみ)。
- 本文は投稿と同じ検証 (制御文字を除いて空なら `422`)。ワーカーは行ごとにあらゆる例外を捕まえ、送れない行を
  `failed` (`error` は `invalid_body` / `send_failed` など) にして次の行へ進む。以前は予約時にだけ通る本文
  (制御文字だけ) が送信時に例外になり、時刻順に取るワーカーがその行で毎回止まって以降の全員の予約が送られなかった (M28a)。
  同じ `client_msg_id` の同時再送は一意制約で片方が負け、先に入った行を返す。
- 1 人あたり pending + failed は 100 件まで (`409 too_many_scheduled`)。
- **入力欄の選択を保つ (機能レビュー v0.1.84 #1、2026-10-31、マイグレーション 0130)**：以前は「重要 / 緊急」「確認を求める」と返信の
  「チャンネルにも送信」が予約の API・行・送信のどこにも無く、予約は成功するのに投稿からは黙って落ちていた。今は `ScheduledCreate` と
  `ScheduledOut` に `also_in_channel` / `priority` / `ack_requested` (省略可、既定は false / null / false。古いクライアントは今までどおり
  ふつうの投稿を予約する) があり、行に保存し、時刻の送信と「今すぐ送信」で `MessageCreate` にそのまま渡す。検証は通常の送信と同じ
  (`also_in_channel` は返信だけ、重要度と確認はトップレベルだけ、不正な組み合わせは 422)。お知らせチャンネル (`posting_policy = owners`)
  でオーナー・管理者以外がトップレベルか「チャンネルにも送信」の返信を予約すると、時刻に失敗するのではなく予約の時点で
  `403 posting_restricted`。3 端末は通常の送信と同じ選択を予約にも送り、予約が成功したら選択を外す。「下書き」の予約の行には
  スレッド・添付と並べて「チャンネルにも送信」「重要 / 緊急」「確認を求める」を出す。Desktop / Web は選択も再送キーの内容に含める
  (選択を変えた予約は別の予約)。
- 添付は予約時に `attachments.status = 'scheduled'` に予約し、未送信アップロードの GC から外す。取消 / 失敗で
  `deleted` に戻し、GC が実体を消す。

### custom_emoji (カスタム絵文字、M12f)

```sql
CREATE TABLE custom_emoji (
  id            uuid PRIMARY KEY,
  name          varchar(32) NOT NULL UNIQUE,   -- a-z 0-9 _ + - の 2〜32 文字、本文では :name:
  created_by    uuid NOT NULL REFERENCES users(id),
  kind          varchar(8) NOT NULL DEFAULT 'image' CHECK (kind IN ('image', 'text')),  -- M100
  content_type  text NOT NULL,                 -- png / gif / jpeg / webp、512px 以下、256 KB 以下 (text は '')
  size_bytes    integer NOT NULL,
  width         integer NOT NULL,              -- 縦横比はここから (M100、横長は 3:1 まで広く描く。text は 0)
  height        integer NOT NULL,
  storage_key   text NOT NULL,                 -- versitygw の emoji/<id> (text は '')
  label         varchar(32),                   -- M100: 表示名 (ピッカーの名前)、text ではピルの文字 (12 文字まで)
  color         varchar(16),                   -- M100: text の色 (パレットのキー、NULL = gray)
  keywords      text[] NOT NULL DEFAULT '{}',  -- M100: 検索語 (日本語も)、20 個・32 文字まで
  pack_id       uuid REFERENCES emoji_packs(id) ON DELETE SET NULL,  -- M100: セット (NULL = なし)
  position      integer NOT NULL DEFAULT 0,    -- M100: セットの中の順
  preset_key    varchar(255),                  -- M102: 取り込んだプリセットのフォルダ名 (NULL = 手で追加)
  preset_hash   varchar(64),                   -- M102: 最後に取り込んだ画像ファイルの SHA-256
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);

-- M100: ピッカーのタブ 1 つになる絵文字のセット (docs/EMOJI.md §3)
CREATE TABLE emoji_packs (
  id                uuid PRIMARY KEY,
  name              varchar(64) NOT NULL UNIQUE,
  position          integer NOT NULL DEFAULT 0,      -- タブの順
  tab_content_type  text,                            -- タブのアイコン (なければ最初の絵文字)
  tab_storage_key   text,                            -- emoji-packs/<id>/tab-<uuid> (差し替えで変わる)
  preset_key        varchar(255) UNIQUE,             -- M102: プリセットのフォルダ名 (NULL = 手で作った)
  preset_tab_hash   varchar(64),                     -- M102: 最後に取り込んだタブのアイコンの SHA-256
  created_by        uuid NOT NULL REFERENCES users(id),
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now()
);

-- M102: 管理者が消したプリセット (docs/EMOJI.md §8)。次の起動で戻さない
CREATE TABLE emoji_preset_removals (
  preset_key  varchar(255) NOT NULL,
  shortcode   varchar(32) NOT NULL DEFAULT '',   -- '' = セットごと、ほかは消した絵文字 1 つ
  removed_by  uuid REFERENCES users(id) ON DELETE SET NULL,
  removed_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (preset_key, shortcode)
);
```

- 画像は添付と同じオブジェクトストアに置き、`GET /emoji/{id}/image` (要ログイン、1 日キャッシュ) で配る。
  2026-10-15：API の `image_version`（`storage_key` の SHA-256 の先頭 16 桁、列は増えない）を `?v=` に付けると
  ずっとキャッシュしてよい（docs/EMOJI.md §2.1）。
- 誰でも追加でき、作成者か admin が削除できる。削除しても本文の `:name:` は文字のまま残る (クライアントは
  未知の名前を文字で表示する)。一覧は bootstrap の `custom_emoji` と `emoji.updated` (audience=all) で揃える。
- リアクションの `emoji` 列は `:name:` 形式も受け付ける (DATA_MODEL.md `message_reactions` の注記どおり)。
- M100 (docs/EMOJI.md、移行 0079): 文字の絵文字 (`kind = 'text'`、`POST /emoji/text`)、表示名・キーワード・セット
  (`PATCH /emoji/{id}`)、`emoji_packs` (管理者が作成・変更・削除・取り込み、監査ログ)。セットを消しても絵文字は
  残る (`pack_id` が NULL になる)。一覧は bootstrap の `emoji_packs` と `emoji_pack.updated` (audience=all)。
- M102 (docs/EMOJI.md §8、移行 0080): サーバのフォルダ (`EMOJI_PRESETS_DIR`) のセットを起動時に取り込む。
  `preset_key` / `preset_hash` / `preset_tab_hash` は API には出さない。管理者がプリセットのセットや絵文字を消すと
  `emoji_preset_removals` に残り、次の起動で戻らない (戻すのは CLI の `--restore`)。

### reminders (リマインダー、M12e)

```sql
CREATE TABLE reminders (
  id          uuid PRIMARY KEY,
  user_id     uuid NOT NULL REFERENCES users(id),
  message_id  uuid REFERENCES messages(id),           -- M233 (0148) から NULL 可：ページの日付のリマインダーは NULL
  channel_id  uuid REFERENCES channels(id),           -- 同上
  page_id     uuid REFERENCES wiki_pages(id) ON DELETE CASCADE, -- M233：日付のメンションのあるページ
  mention     varchar(32),                            -- M233：`<@date:…>` の値（`2026-12-04`・`2026-12-04T15:00+09:00`）
  mention_state varchar(16),                          -- M233：ok（head にある）| orphaned（本文から消えた。発火はする）
  note        varchar(200),
  preview     text,                                   -- 使わない (空)。表示・通知の文面は元のメッセージから毎回作る
  remind_at   timestamptz NOT NULL,
  status      varchar(16) NOT NULL DEFAULT 'pending', -- pending | fired | done | cancelled
  fired_at    timestamptz,
  kind        varchar(16) NOT NULL DEFAULT 'personal', -- personal (本人が設定) | ack (確認のお願い、L4) | collect (提出のお願い、L6)
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX reminders_due_idx  ON reminders (status, remind_at);
CREATE INDEX reminders_user_idx ON reminders (user_id, status, remind_at);
CREATE INDEX reminders_message_kind_idx ON reminders (message_id, kind, created_at);
CREATE INDEX reminders_page_idx ON reminders (page_id, status) WHERE page_id IS NOT NULL; -- M233
-- M233: ck_reminders_target — メッセージ（message_id・channel_id）かページ（page_id・mention・mention_state）のどちらか一方
```

- **ページの日付のリマインダー（M233、移行 0148、WIKI.md §34.24）**：ページの日付のチップの「リマインダー」で、本人だけのものを
  `POST /wiki/pages/{id}/reminders {mention, remind_at, note?}` で作る（読める人なら誰でも。head にその日付が無ければ
  `409 date_mention_not_found`、日付でない値は `400 invalid_date_mention`、同じ日付・時刻の pending があればそれを 200）。**本文には
  書かない**（Markdown からは誰が置いたか分からない）。ページの head が変わるたび（保存・マージ・版の復元・テンプレート・Notion の
  上書き）同じトランザクションで pending のものを動かす（`reminders/page_anchors.py`）：新しい head に同じ値があればそのまま（orphaned
  なら ok に戻す）、ちょうど 1 つの値が消えて 1 つの値が増えたなら（日付を直した）その差だけ `remind_at` をずらして値を替える（両方に
  時刻があれば時刻の差、ほかは日の差）、それ以外は `orphaned`（消さず、時刻になれば発火する）。読めなくなったページ（ゴミ箱・共有を
  外された）のものは一覧に出さず、時刻に `cancelled`。ページを完全に消すと CASCADE。一覧は `GET /reminders?include=page` のときだけ
  （M233 より前の端末は `message_id` を必ずあるものとして読むため）、イベントは `wiki.reminder.updated`（同じ形）、プッシュは
  `kind = page`。上限 200 件・バッジの数え方はメッセージのものと同じ。レビュー v0.1.105-main：イベントは持ち主が読めるときだけ題名と
  行を載せて届き（書く時と送る時）、作成は人とページごとの advisory lock の下で既存の pending を探す（同時の 2 件で 2 行にならない）。
  追う日付は描画と同じ行内の優先順のチップだけ（強調・リンクなどの中の `<@date:…>` は文字）。WIKI.md §34.24.8。

- 個人データ。時刻になるとワーカー (予約送信と同じループ) が `fired` にして `reminder.updated` (audience=user)
  を書き、PushPlanner がその行から本人の端末へ `kind = reminder` のプッシュを作る (DND 中は出さない)。
- 一覧 `GET /reminders` は fired (新しい順) → pending (時刻順)。`DELETE /reminders/{id}` は pending なら
  `cancelled`、fired なら `done`。fired の件数はアプリのバッジに足す。バッジに数えるのは一覧に出る fired だけ
  （メッセージが消えた・チャンネルを抜けた・確認済み・提出済みの行は一覧から開けず完了もできないので、数えると
  バッジが消えなくなる。2026-10-17）。
- 1 人あたり pending + fired は 200 件まで (`409 too_many_reminders`、M28a)。一覧はこの上限で抑えられるので
  ページングは持たない (done / cancelled は一覧にも上限にも数えない)。
- **確認のお願い (`kind = ack`、L4、LAB.md H)**: 確認を求めた投稿 (M15e) の投稿者か admin が
  `POST /messages/{id}/ack/remind` すると、未確認の人それぞれに本人だけのリマインダーを `fired` で作る
  (`reminders.create_system_in_tx`。一覧・プッシュ・バッジは本人が設定したものと同じ経路。プッシュの題は「確認のお願い」、
  note は「(投稿者名) さんから確認のお願い」)。同じ投稿へのお願いは 1 時間に 1 回まで (`429 ack_remind_too_soon`、
  `details.retry_after_seconds`)。前のお願いが開いたままの人には重ねない。応答は `{ reminded: 人数 }`。確認した後の
  お願いは `GET /reminders` に出さない。`PUT /messages/{id}/ack` で確認すると、その投稿への本人の `ack` リマインダーを
  サーバが `done` にして `reminder.updated` を出す（端末の一覧とバッジからすぐ消える）。回収の催促（`collect`、L6）も、
  そのスレッドへ返信した時点で同じく `done` になる。
- **未確認の人**: `GET /messages/{id}/ack/pending` → `{ user_ids }` (表示名順)。チャンネルのメンバーから、投稿者・bot・
  無効化された人・確認済みの人を除いたもの。メンバーなら誰でも見られる (確認した人の一覧が見えるのと同じ)。
  確認を求めていない投稿は `409 ack_not_requested`。

- **提出のお願い (`kind = collect`、L6、M59)**: 回収のある定期投稿 (recurring_posts) の締切を過ぎると、worker が未提出の対象者
  それぞれに `fired` で作る (`create_system_in_tx`。プッシュの題は「提出のお願い」、note は「(定期投稿の名前) の提出をお願いします
  (締切 10/9 (金) 18:00)」)。そのスレッドに返信した後は `GET /reminders` に出さない。

### recurring_posts / collections (定期投稿と提出の回収、M59、RECURRING.md)

```sql
CREATE TABLE recurring_posts (
  id           uuid PRIMARY KEY,                       -- UUIDv7
  channel_id   uuid NOT NULL REFERENCES channels(id),  -- 公開・非公開チャンネル (DM は不可)
  created_by   uuid NOT NULL REFERENCES users(id),
  bot_user_id  uuid NOT NULL REFERENCES users(id),     -- role = bot。この定期投稿専用 (表示名 = name)。チャンネルのメンバー
  name         varchar(40) NOT NULL,                   -- 1〜40 文字 (空白は 1 つにまとめる)
  body         text NOT NULL,                          -- 1〜4000 文字。{date} {weekday} {week} を投稿日で置き換える
  schedule     jsonb NOT NULL,                         -- {"kind":"weekly","weekdays":[0,3],"time":"09:00"} | {"kind":"monthly","day":31,"time":"09:00"}
  tz           varchar(64) NOT NULL,                   -- schedule と締切を読むゾーン (作った端末の)
  collect      jsonb,                                  -- NULL | {"targets":{"group_ids":[],"user_ids":[],"all_members":false},"due":{"after_days":3,"time":"18:00"}}
  enabled      boolean NOT NULL DEFAULT true,          -- false = 停止中 (アーカイブで自動的にも)
  next_run_at  timestamptz NOT NULL,                   -- schedule と tz から計算 (作成・予定の変更・再開のとき今から)
  last_run_at  timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  deleted_at   timestamptz,                            -- 論理削除 (ボットは抜けて無効化。投稿と回収は残る)
  CHECK (char_length(name) BETWEEN 1 AND 40),
  CHECK (char_length(body) BETWEEN 1 AND 4000)
);
CREATE INDEX recurring_posts_due_idx     ON recurring_posts (next_run_at) WHERE enabled AND deleted_at IS NULL;
CREATE INDEX recurring_posts_channel_idx ON recurring_posts (channel_id) WHERE deleted_at IS NULL;

CREATE TABLE collections (
  message_id         uuid PRIMARY KEY REFERENCES messages(id),   -- 定期投稿が立てたメッセージ (スレッドの親)
  recurring_post_id  uuid NOT NULL REFERENCES recurring_posts(id),
  channel_id         uuid NOT NULL REFERENCES channels(id),
  target_user_ids    uuid[] NOT NULL DEFAULT '{}',               -- 投稿の時点で固定した対象者 (表示名順)
  due_at             timestamptz NOT NULL,                       -- 投稿日 + after_days の time (tz)
  reminded_at        timestamptz,                                -- 催促を作った時 (1 回だけ)
  created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX collections_due_idx ON collections (due_at) WHERE reminded_at IS NULL;
```

- **予定**: 毎週 (曜日は複数可、0 = 月曜) か毎月 (1〜31 日。その日のない月は末日)、時刻は tz の壁時計。次の予定は「今より厳密に後の
  最初の該当時刻」。夏時間で飛ばされる時刻 (02:30) は切り替え後の同じ間隔 (03:30)、2 回ある時刻は 1 回目。
- **投稿** (worker、リマインダーと同じ周期): `next_run_at <= now` の有効な行ごとに 1 件。止まっていた間の分はまとめて 1 件にし、
  `next_run_at` を今より後の予定へ進める (投稿と同じトランザクション)。`client_msg_id` は行と予定時刻から作る (UUIDv5)。
  ボットがチャンネルから外されていたら入り直す。チャンネルがアーカイブ (か消滅) なら投稿せず `enabled = false`。投稿に失敗した行は
  ログに残し、次の予定へ進める (同じ行が数秒ごとに失敗し続けないように)。今すぐ投稿 (`POST /recurring-posts/{id}/run`) は
  停止中でも投稿し、`next_run_at` を変えない。投稿者の既読位置は動かさない。
- **回収**: `collect` のある投稿は `collections` の行を作る。対象 = (グループのメンバー ∪ 指定した人、または `all_members` なら全員)
  ∩ 投稿の時点のチャンネルのメンバー (bot・無効化された人を除く)。締切 = 投稿日 (tz) + after_days の time。それが投稿の時刻以前
  (今すぐ投稿や遅れた投稿で、当日の締切が過ぎている) なら 1 日ずつ後ろへ。投稿の `message.created` には載らないので、同じ
  トランザクションで親が別の seq を取って `message.updated (change = collection)` を出す。
- **提出**: 対象者のうち、そのスレッドに消されていない返信 (チャンネルにも送信した返信を含む) がある人。表には持たず読むときに数える
  (`MessageOut.collection` は履歴・差分などのページごとに 2 クエリ)。対象者の最初の返信・最後の返信の削除で提出状況が変わると、親が
  別の seq を取って `message.updated (change = collection)` (返信の `message.created` / `message.deleted` の後)。
- **催促**: `due_at <= now` で `reminded_at` が空の行に、未提出でまだメンバーの対象者それぞれの `reminders (kind = collect)` を作り、
  `reminded_at` を入れて親の `message.updated (change = collection)`。投稿が消されている、チャンネルがアーカイブされている場合は
  作らずに `reminded_at` だけ入れる。定期投稿を消しても、それまでの投稿の回収と催促は続く。
- チャンネルの seq は投稿 (と上の親の更新) でだけ使う。定期投稿の一覧の変更はイベントを出さない (開くたびに読む)。

### channel_feeds (チャンネルのフィード、RSS / Atom、M97、FEEDS.md)

```sql
CREATE TABLE channel_feeds (
  id                    uuid PRIMARY KEY,                       -- UUIDv7
  channel_id            uuid NOT NULL REFERENCES channels(id),  -- 公開・非公開チャンネル (DM は不可)
  owner_id              uuid NOT NULL REFERENCES users(id),     -- 追加したメンバー (投稿の本文に名前が出る)
  bot_user_id           uuid NOT NULL REFERENCES users(id),     -- role = bot。チャンネルに 1 つ「RSS」、そのチャンネルのフィードが共有
  url                   varchar(2048) NOT NULL,
  title                 varchar(200),                           -- フィードの題名 (取るたびに更新)
  site_url              varchar(2048),
  enabled               boolean NOT NULL DEFAULT true,
  needs_baseline        boolean NOT NULL DEFAULT false,         -- 次の取得は記録だけ (再開・アーカイブや登録者不在の後)
  etag                  varchar(512),                           -- 条件付き GET
  last_modified         varchar(128),
  seen_keys             varchar(32)[] NOT NULL DEFAULT '{}',    -- 見た記事の印 (guid / id / link の SHA-256 の先頭 32 桁)、最大 500
  next_fetch_at         timestamptz NOT NULL,
  last_fetched_at       timestamptz,
  last_success_at       timestamptz,
  last_error_code       varchar(32),                            -- not_a_feed / unsafe_xml / http_error / timeout / …
  last_error            varchar(300),
  consecutive_failures  integer NOT NULL DEFAULT 0,
  failure_notified_at   timestamptz,                            -- 続けて失敗した DM を送った時 (成功で NULL に戻る)
  post_count            integer NOT NULL DEFAULT 0,
  last_post_at          timestamptz,
  created_at            timestamptz NOT NULL DEFAULT now(),
  updated_at            timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT channel_feeds_channel_url_uniq UNIQUE (channel_id, url)
);
CREATE INDEX channel_feeds_due_idx   ON channel_feeds (next_fetch_at) WHERE enabled;
CREATE INDEX channel_feeds_owner_idx ON channel_feeds (owner_id);
```

- 見た記事は別の表にせず配列 1 つに持つ (今のフィードに載っている印を先頭に、古いものから捨てて 500 個まで)。1 回の取得で
  1 行を書き換えるだけで、載っている記事は必ず覚えている。
- 削除は行ごと (投稿は残る)。チャンネルの最後のフィードを消すとボットは抜けて無効化 (M98: 管理者が既存のボットを選んだもの
  (`adopted`) はそのまま)。ボットの投稿は誰の既読位置も動かさない。
- 一覧の変更はイベントを出さない (開くたびに読む)。取得と投稿の規則は FEEDS.md §4。

### channel_feed_bots (チャンネルのフィードのボット、M98、FEEDS.md §1)

```sql
CREATE TABLE channel_feed_bots (
  channel_id   uuid PRIMARY KEY REFERENCES channels(id) ON DELETE CASCADE,
  bot_user_id  uuid NOT NULL UNIQUE REFERENCES users(id),   -- role = bot、bot_kind = 'feed'
  adopted      boolean NOT NULL DEFAULT false,              -- 管理者が既存のボット (Slack から移行した RSS のボットなど) を選んだ
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
```

- チャンネルのフィードが投稿するボット。最後のフィードを消しても行は残り、次のフィードで同じボット (付けた名前のまま) が
  有効に戻ってチャンネルに入る。`channel_feeds.bot_user_id` はこのボットと同じ (選び直すと全部書き換える)。
- 移行 0077 で今あるフィードのボットから作り、それらの `users.bot_kind` を `'feed'` にした (`updated_at` も進める)。

### reservation_pools / reservation_bots / reservations / reservation_notices (共有枠の予約、M99 → M112、RESERVATIONS.md)

```sql
CREATE TABLE reservation_pools (                       -- M112: ワークスペースの枠 (チャンネルのものではない、20 個まで)
  id                     uuid PRIMARY KEY,
  name                   varchar(80) NOT NULL,                 -- 例「Claude Premium シート」
  capacity               integer NOT NULL CHECK (capacity >= 1),  -- 枠の数 (1〜100)
  min_hours              integer NOT NULL,                     -- 今すぐ (walk-in) の割り当てからの保証 (0〜720 時間、既定 6)
  max_hours              integer NOT NULL DEFAULT 6 CHECK (max_hours >= 1),  -- M112 予約の最長 (1〜24 時間)
  grace_minutes          integer NOT NULL,                     -- 保証を過ぎた今すぐの人への猶予 (0〜1440 分、既定 15)
  tz                     varchar(64) NOT NULL,                 -- 予約の格子 (毎時 0 分) と知らせの時刻のゾーン (作った端末の)
  operator_ids           uuid[] NOT NULL DEFAULT '{}',         -- 担当者 (有効なメンバー、ゲスト・ボット不可、20 人まで)
  enabled                boolean NOT NULL DEFAULT true,        -- false: 新しい予約・待ちを受け付けない (今の人はそのまま)
  walkins_enabled        boolean NOT NULL DEFAULT false,       -- 2026-10-24 (移行 0120): 「今すぐ」(順番待ち) を受け付けるか。false: 予約だけ
                                                               --   (既定。移行の時点の枠は true)。false にすると順番待ちを取り消す (利用中はそのまま)
  log_channel_id         uuid REFERENCES channels(id) ON DELETE SET NULL,  -- M112 記録のチャンネル (任意。NULL: どこにも書かない)
  visibility             varchar(16) NOT NULL DEFAULT 'all'    -- M112 all / channel / group
                         CHECK (visibility IN ('all', 'channel', 'group')),
  visibility_channel_id  uuid REFERENCES channels(id) ON DELETE SET NULL,    -- channel: このチャンネルのメンバーに見える
  visibility_group_id    uuid REFERENCES user_groups(id) ON DELETE SET NULL, -- group: このグループのメンバーに見える
  created_by             uuid NOT NULL REFERENCES users(id),   -- 作った人 (管理者と同じく設定を変えられる)
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE reservation_bots (                        -- 記録のチャンネルのボット (チャンネルに 1 つ)
  channel_id   uuid PRIMARY KEY REFERENCES channels(id) ON DELETE CASCADE,
  bot_user_id  uuid NOT NULL UNIQUE REFERENCES users(id),   -- role = bot、bot_kind = 'reservation'、名前「予約」
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE reservations (
  id                 uuid PRIMARY KEY,
  pool_id            uuid NOT NULL REFERENCES reservation_pools(id) ON DELETE CASCADE,
  user_id            uuid NOT NULL REFERENCES users(id),
  kind               varchar(8) NOT NULL DEFAULT 'walkin',  -- M112 walkin (今すぐの順番待ち) / booking (時間の予約)
  status             varchar(16) NOT NULL,   -- waiting / booked / holding / returning / done / cancelled
  requested_at       timestamptz NOT NULL,   -- 順番待ちはこの順 (同じなら id)
  start_at           timestamptz,            -- M112 予約の開始 (毎時 0 分)
  end_at             timestamptz,            -- M112 予約の終わり (延長で動く)
  assigned_at        timestamptz,            -- 「割り当てた」
  assigned_by        uuid REFERENCES users(id),
  guarantee_until    timestamptz,            -- 今すぐ: min(assigned_at + min_hours, 予約がその枠を必要とする時刻)。予約: end_at
  returned_at        timestamptz,            -- 「返却する」
  evict_notice_at    timestamptz,            -- 今すぐの人に「外す」と知らせた時刻
  evict_at           timestamptz,            -- 外す時刻 (待つ人のため: 知らせ + 猶予、予約のため: その開始)
  ended_at           timestamptz,
  ended_by           uuid REFERENCES users(id),
  end_reason         varchar(16),            -- cancelled / returned / removed / expired (予約が割り当てられないまま終わった)
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  CHECK (status IN ('waiting', 'booked', 'holding', 'returning', 'done', 'cancelled')),
  CHECK (kind IN ('walkin', 'booking') AND (kind = 'walkin' OR (start_at IS NOT NULL AND end_at > start_at)))
);
CREATE UNIQUE INDEX reservations_walkin_uniq ON reservations (pool_id, user_id)
  WHERE kind = 'walkin' AND status IN ('waiting', 'holding', 'returning');   -- 順番待ちは 1 人 1 枠に 1 つ
CREATE INDEX reservations_pool_active_idx ON reservations (pool_id, status)
  WHERE status IN ('waiting', 'booked', 'holding', 'returning');
CREATE INDEX reservations_pool_end_idx ON reservations (pool_id, end_at);
CREATE INDEX reservations_user_idx ON reservations (user_id);

CREATE TABLE reservation_notices (                     -- M112 アクティビティの項目 (種類 reservation)
  id              uuid PRIMARY KEY,
  user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  pool_id         uuid NOT NULL REFERENCES reservation_pools(id) ON DELETE CASCADE,
  reservation_id  uuid REFERENCES reservations(id) ON DELETE CASCADE,
  key             varchar(200) NOT NULL,     -- 担当者: assign:<id> / swap:<id>:<id> / remove:<id> / booking:<id>、本人: <id>/assigned など
  operator        boolean NOT NULL DEFAULT false,  -- 担当者の作業 (全員に同じ key で送り、片付いたら全員の分を済みに)
  text            text NOT NULL,             -- 日本語の 1 行 (サーバが書く。プッシュの本文も同じ)
  at              timestamptz NOT NULL,
  done_at         timestamptz,               -- 担当者の作業が済んだ (誰かが押した、またはもう要らない)
  done_by         uuid REFERENCES users(id) ON DELETE SET NULL,  -- 押した人 (NULL: ひとりでに)
  UNIQUE (user_id, key)                      -- 1 人に同じ知らせは 1 回
);
CREATE INDEX reservation_notices_user_idx ON reservation_notices (user_id, at DESC);
CREATE INDEX reservation_notices_open_idx ON reservation_notices (pool_id) WHERE operator AND done_at IS NULL;
```

- 1 人 1 枠につき待ち・予約中・利用中・返却中の行は 1 つ (2026-10-06、サービスが枠の行のロックの中で検査、`409
  reservation_already_active`。今すぐだけは部分一意索引 `reservations_walkin_uniq` もある)。枠の数の検査は 1 時間ごと
  (予約 + 保証のかかる今すぐの人 < 枠の数、RESERVATIONS.md §4)。
- 記録のチャンネルのボットはチャンネルに 1 つで、そのチャンネルを初めて記録先にしたときに作り、外しても残る。
- 終わった行 (done / cancelled) は履歴として残す。枠を消すと行と知らせも消える (ボットの投稿は残る)。
- 変更はすべて枠の行を `FOR UPDATE` でロックしてから行う (同時の予約・担当者の同時の操作、worker)。
- 変更は `reservation.updated` (all) で知らせ、端末は `GET /reservation-pools` を読み直す (中身は人ごとに違う)。知らせは
  `reservation_notices` の行と `reservation.notice` (user) を同じトランザクションで書く。済みは `activity.updated`。
- 移行 0084: 枠の `channel_id` は消え、非公開チャンネルの枠は `visibility = channel` (そのチャンネル)、ほかは `all`。記録の
  チャンネルは空。`reservations.channel_id` と `ready_notified_at` は消え、今ある行は `kind = walkin`。

### channel_favorites (お気に入りチャンネル、M12a)

```sql
CREATE TABLE channel_favorites (
  user_id     uuid NOT NULL REFERENCES users(id),
  channel_id  uuid NOT NULL REFERENCES channels(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, channel_id)
);
CREATE INDEX channel_favorites_user_idx ON channel_favorites (user_id, created_at);
```

- サイドバーの「お気に入り」節。個人データなので `seq` を消費せず、端末間は `favorite.updated` (audience=user)
  で揃え、bootstrap には id の一覧 (`favorites`) を入れる。星を付けられるのはメンバーだけ。
- 退出しても行は残すが、bootstrap は現在のメンバーシップと結合して返すので表示からは消える (再参加で戻る)。
- 星を付けた会話は自分のセクションから外れる（sidebar_sections の「1 つの会話は 1 か所」）。

### conversation_pins（DM の固定、M118）

```sql
CREATE TABLE conversation_pins (
  user_id     uuid NOT NULL REFERENCES users(id),
  channel_id  uuid NOT NULL REFERENCES channels(id),   -- type が dm / group_dm のものだけ
  created_at  timestamptz NOT NULL DEFAULT now(),      -- 固定の順番（古い固定が先）
  PRIMARY KEY (user_id, channel_id)
);
CREATE INDEX conversation_pins_user_idx ON conversation_pins (user_id, created_at);
```

- 決まった DM・グループ DM（自分だけの DM も）を DM の一覧の先頭に固定する（利用者の要望 2026-10-06）。個人データ
  なので `seq` を消費せず、端末間は `dm_pin.updated`（audience=user、`{channel_id, pinned, at}`）で揃え、bootstrap には
  id の一覧（`dm_pins`、固定の古い順）を入れる。チャンネルの「お気に入り」と同じ形（移行 0092）。
- `PUT /channels/{id}/dm-pin`（固定。201、すでに固定なら 200 で順番はそのまま）、`DELETE /channels/{id}/dm-pin`（外す。
  いつも 200）。固定できるのはメンバー（`403 not_a_member`）の DM とグループ DM だけ（公開・非公開チャンネルは
  `409 dm_pin_not_dm`。チャンネルにはお気に入りがある）。外してからもう一度固定すると最後に付く。数の上限は無い（参加して
  いる DM の数まで）。
- メンバーでなくなっても行は残すが、bootstrap は現在のメンバーシップと結合して返すので表示からは消える（お気に入りと同じ）。
- 並び順の規則は sidebar_sections の「セクションの中の並び順」の「DM の固定」。

### conversation_closes（閉じた DM、M141）

```sql
CREATE TABLE conversation_closes (
  user_id     uuid NOT NULL REFERENCES users(id),
  channel_id  uuid NOT NULL REFERENCES channels(id),   -- type が dm / group_dm のものだけ
  closed_seq  bigint NOT NULL,                          -- 閉じたときの channels.last_seq
  closed_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, channel_id)
);
```

- Slack の「会話を閉じる」（利用者の要望 2026-10-07）。自分の DM の一覧から DM・グループ DM（自分だけの DM も）を
  隠す。何も消さず、ほかのメンバーには何も見えない。個人データなので `seq` を消費しない（移行 0102）。
- **閉じている** ＝ 行があり、その会話に `closed_seq` より後のタイムラインの行（トップレベルと `also_in_channel` の
  返信。§7.8 の `last_message` と同じ対象）が無いこと。読むときに求めるので、新しいメッセージ（誰のものでも、自分の
  別の端末からでも、system の行でも）が来れば書き込みなしで開く。編集・削除・リアクション・スレッドだけの返信では
  開かない。比べるのは時刻でなく seq（`last_message_at` はトランザクションの開始時刻なので前後しうる）。
- `PUT /channels/{id}/close`（閉じる。いつも 200 `{channel_id, closed: true, closed_at}`。閉じたものをもう一度
  閉じると閉じた位置を今に動かす）、`DELETE /channels/{id}/close`（開く。行を消す。いつも 200
  `{channel_id, closed: false, closed_at: null}`）。メンバー（`403 not_a_member`）の DM とグループ DM だけ（公開・
  非公開チャンネルは `409 dm_close_not_dm`。チャンネルには「退出」がある）。
- 閉じると同じトランザクションで **最後まで既読にし**（`read.updated`。Slack と同じ。隠れた会話がバッジに数えられない
  ように）、**固定を外す**（`conversation_pins` の行を消し `dm_pin.updated {pinned: false}`。固定は「いつも見える所に
  置く」で、閉じるのと逆の意味なので）。**お気に入りの星と自分のセクションはそのまま**（どこにしまったかの記録なので、
  開いたときに元の場所に戻る。閉じているあいだはそこでも隠れる）。
- 明示的に開く：クライアントは閉じた会話を開いたとき（検索・ジャンプ・プロフィールの「メッセージを送る」・リンク・
  通知）に `DELETE` を呼ぶ。サーバも `POST /dms` が既にある DM を返すとき（その人と DM を始め直した）に呼んだ本人の
  行を消す（channels は dm_closes に依存しないので、dm_closes が import 時に `channels.set_dm_resolved_hook` で登録する）。
- 閉じる位置は、メッセージの採番と同じチャンネル行のロック（`messages.lock_last_seq_in_tx`）の中でコミット済みの
  `last_seq` を読み直して決め、既読・固定の解除・通知までコミットまで持つ（Review v0.1.43 #6）。閉じる間に送られた
  メッセージはロックを待ってその後の seq を取るので、閉じた会話を開き、その `message.created` は閉じた通知の後になる。
- 端末間は `dm_close.updated`（audience=user、`{channel_id, closed, at, closed_seq}`。`closed_seq` は閉じた位置、開いた
  ときは null。閉じた / 開いた状態が変わったときだけ）で
  揃え、bootstrap には閉じている会話の id の一覧（`closed_dms`、閉じた古い順）を入れる。新しいメッセージで開いたことは
  知らせない（どの端末にも `message.created` が届く）。
- メンバーでなくなっても行は残すが、bootstrap は現在のメンバーシップと結合して返すので出ない（固定と同じ）。
- 表示の規則は sidebar_sections の「1 つの会話は 1 か所」の「閉じた DM」と SYNC_PROTOCOL.md §7.9。

### user_blocks (ブロック、M104、MODERATION.md §4)

```sql
CREATE TABLE user_blocks (
  blocker_id  uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  blocked_id  uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (blocker_id, blocked_id),
  CHECK (blocker_id <> blocked_id)
);
CREATE INDEX user_blocks_blocked_idx ON user_blocks (blocked_id);  -- 「この送信者をブロックしたのは誰か」(プッシュ、DM の拒否)
```

- 本人だけのもの。`seq` を消費せず、端末間は `block.updated` (audience=user、ブロックした本人だけ) で揃え、bootstrap に
  `blocked_user_ids` を入れる。ブロックされた人には何も配らない。
- 読むのは `moderation/blocks.py` だけ (messages・channels の 1 対 1 の DM の拒否、notifications のプッシュの除外、
  activity の一覧の除外)。本人のアカウントを削除 (匿名化) すると、本人がブロックした行は消える (された側の行は残す)。

### message_reports (メッセージの報告、M104、MODERATION.md §3。M119 から人の報告・ご意見も §3.1)

```sql
CREATE TABLE message_reports (
  id                uuid PRIMARY KEY,                        -- UUIDv7
  kind              varchar(16) NOT NULL DEFAULT 'message',  -- M119: message / user / general
  message_id        uuid REFERENCES messages(id) ON DELETE CASCADE,   -- kind = message だけ
  channel_id        uuid REFERENCES channels(id) ON DELETE CASCADE,   -- kind = message だけ
  reporter_id       uuid NOT NULL REFERENCES users(id),
  reported_user_id  uuid REFERENCES users(id),               -- メッセージの送信者 / 報告した相手 (general は NULL)
  reason            varchar(16) NOT NULL CHECK (reason IN ('spam', 'harassment', 'inappropriate',
                                                           'child_safety', 'feedback', 'other')),
  client_report_id  uuid,                                    -- M119: POST /reports の再送をまとめる
  note              text,                                    -- 補足 (メッセージ 1,000 文字・それ以外 4,000 文字まで)
  body_snapshot     text NOT NULL DEFAULT '',                -- 報告した時の本文 (4,000 文字まで)
  status            varchar(16) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
  created_at        timestamptz NOT NULL DEFAULT now(),
  resolved_at       timestamptz,
  resolved_by       uuid REFERENCES users(id) ON DELETE SET NULL,
  CONSTRAINT message_reports_once UNIQUE (message_id, reporter_id),
  CONSTRAINT message_reports_client_id UNIQUE (reporter_id, client_report_id),
  CONSTRAINT message_reports_kind_check CHECK (
       (kind = 'message' AND message_id IS NOT NULL AND channel_id IS NOT NULL
        AND reported_user_id IS NOT NULL AND reason <> 'feedback')
    OR (kind = 'user' AND message_id IS NULL AND channel_id IS NULL AND reported_user_id IS NOT NULL)
    OR (kind = 'general' AND message_id IS NULL AND channel_id IS NULL AND reported_user_id IS NULL))
);
CREATE INDEX message_reports_status_idx ON message_reports (status, created_at);
```

- 同じ人が同じメッセージを報告できるのは 1 回 (2 回目は最初の行を返す)。読むのは管理者だけ (`GET /admin/reports`)。
- 本文の写しは、投稿者が後で編集・削除しても何が報告されたかを確かめるため (メッセージ本体はソフト削除なので行は残る)。
  イベントは無い (管理者にはモデレーションのボットの DM で知らせる)。
- M119（移行 0094）：メッセージによらない報告（`POST /reports`）も同じ表に入れる。`kind = 'user'` は人の報告、
  `'general'` はそれ以外の報告とご意見（`reason = 'feedback'` はこの 2 つだけ）。別の表にしないのは、管理画面の
  一覧・対応済み・未対応の操作を 1 つのまま使うため。`client_report_id` は同じ人の再送を最初の行にまとめる
  （NULL どうしは重複にならない）。

### invites (招待リンク、M12h)

```sql
CREATE TABLE invites (
  id           uuid PRIMARY KEY,
  token_hash   bytea NOT NULL UNIQUE,          -- SHA-256(token)。トークン自体は発行応答に 1 回だけ載せる
  created_by   uuid NOT NULL REFERENCES users(id),
  role         varchar(16) NOT NULL DEFAULT 'member',  -- 参加した人のシステムロール
  channel_ids  uuid[] NOT NULL,                -- 参加時に加わるチャンネル (public か、発行者が入っている private)
  note         varchar(80),                    -- 誰向けか (管理画面の表示用)
  max_uses     integer,                        -- NULL = 期限内なら何度でも
  use_count    integer NOT NULL DEFAULT 0,
  used_by      uuid[] NOT NULL,                -- このリンクで作られたアカウント
  expires_at   timestamptz NOT NULL,           -- 発行から 1 時間〜30 日
  revoked_at   timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now(),
  target_user_id uuid REFERENCES users(id) ON DELETE CASCADE  -- M214：復帰リンクの相手。NULL = ふつうの招待
);
CREATE INDEX invites_created_idx ON invites (created_at);
CREATE INDEX invites_target_user_idx ON invites (target_user_id) WHERE target_user_id IS NOT NULL;
```

- **復帰リンク（M214、移行 0144、docs/SIGN_IN.md §5.6）**：`target_user_id` のある行は、管理者（`users.manage`）が
  `POST /admin/users/{id}/recovery-invite` で作る、その人のログイン方法を設定するためのリンク（回数 1、1〜168 時間、既定 72）。
  ロール・チャンネル・名簿は使わない（`role` は形だけ `member`）。同じ人の未使用のリンクは新しいものを作ると取り消し、無効化・
  匿名化でも取り消す。`accept` には使えず、ふつうの招待は `recover` に使えない（`409 invite_kind_mismatch`）。
  `GET /admin/invites` の `kind`（`join` / `recover`）と `target_user_id` で一覧に「復帰：@taro」と出す。

- 状態は行から導く: `revoked_at` あり → revoked、`expires_at` 経過 → expired、`use_count >= max_uses` → exhausted、
  それ以外が active。active でないトークンは公開エンドポイントで `410 invite_<状態>`、未知のトークンは 404。
- 受諾は 1 トランザクション: 行を `FOR UPDATE` で取り、`users` を挿入 (`must_change_password = false`、
  監査行に `invite_id`)、`channel_ids` のうち残っている (アーカイブされていない) チャンネルに参加、
  `use_count` / `used_by` を更新。その後は通常の login と同じ経路でセッションを作る。
- イベントは出さない (管理画面は都度取得)。新しいアカウントは既存の `user.created` で全端末に届く。
- **研究室のプリセット (`lab_preset jsonb`、L7 / M32)**: `{affiliation, rank, grade, supervisor_id, times}` (名簿の行と同じ
  規則。times はゲストには付けられない `400 guest_restricted`、指導教員は名簿の教員 `422 invalid_supervisor`)。受諾の
  トランザクションで、times を作り (指導教員が参加)、名簿の行を入れ、管理グループを揃える。受諾までに指導教員が教員で
  なくなっていたら、指導教員なしで入れる (受諾は失敗させない)。`GET /invites/{token}` の `lab` (身分・職位・学年・
  指導教員の名前・times) を受諾画面に出す。例: 「2027 年度 B4」、10 回まで、7 日。

### user_totp (2 要素認証、M12i)

```sql
CREATE TABLE user_totp (
  user_id          uuid PRIMARY KEY REFERENCES users(id),
  secret           bytea NOT NULL,          -- 20 バイトの乱数 (RFC 6238、SHA-1 / 6 桁 / 30 秒)
  enabled_at       timestamptz,             -- NULL の間は設定途中 (コードで確認するまでログインには効かない)
  recovery_hashes  bytea[] NOT NULL,        -- 未使用の回復コードの SHA-256。使うと取り除く
  last_used_step   bigint,                  -- 受け付けた最後の 30 秒ステップ (同じコードは 2 度使えない)
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now()
);
```

- 秘密は平文で置く (DB を読める人はパスワードハッシュも読める前提。SECURITY.md §2.7)。
- `users` には列を足さない。有効かどうかは `GET /auth/totp` と admin のユーザー一覧 (`totp_enabled`) で見る。
- 無効化 / admin のリセットは行を消す。

### user_identities / sso_requests / sso_tickets (Google でログイン、M48)

仕様は docs/SSO.md。

```sql
CREATE TABLE user_identities (          -- 外部のアカウント (Google の sub) → ユーザー
  id             uuid PRIMARY KEY,
  user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  provider       varchar(16) NOT NULL,  -- 'google'
  subject        varchar(255) NOT NULL, -- ID トークンの sub (メールアドレスが変わっても同じ)
  email          citext,                -- 結び付けたときのアドレス (記録用)
  created_at     timestamptz NOT NULL DEFAULT now(),
  last_login_at  timestamptz
);
CREATE UNIQUE INDEX user_identities_provider_subject_uniq ON user_identities (provider, subject);
CREATE INDEX user_identities_user_idx ON user_identities (user_id);

CREATE TABLE sso_requests (             -- 始めたサインイン (10 分、1 回だけ)
  state          text PRIMARY KEY,      -- Cookie chikuwa_sso と同じ値
  nonce          text NOT NULL,
  code_verifier  text NOT NULL,         -- Google との PKCE
  challenge      text NOT NULL,         -- アプリの base64url(SHA-256(verifier))。チケットに写す
  platform       varchar(16) NOT NULL,  -- web | desktop | ios | android (戻り先を決める)
  created_at     timestamptz NOT NULL DEFAULT now(),
  expires_at     timestamptz NOT NULL,
  used_at        timestamptz
);

CREATE TABLE sso_tickets (              -- アプリがトークンに交換するチケット (2 分、1 回だけ)
  ticket_hash    bytea PRIMARY KEY,     -- SHA-256 だけ。チケットそのものは戻りの URL にしか無い
  user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  challenge      text NOT NULL,
  platform       varchar(16) NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  expires_at     timestamptz NOT NULL,
  used_at        timestamptz
);
```

- `sso_requests` と `sso_tickets` は、使った時点 (失敗でも) で `used_at` を入れて commit してから検査する。
  期限から 1 時間過ぎた行は 1 時間ごとの掃除が消す。
- 匿名化 (admin) は `user_identities` と未使用のチケットを消す (Google でその人として入れなくなる)。

**M214（移行 0144、docs/SIGN_IN.md §4）で足した列**：

```sql
ALTER TABLE user_identities                  -- provider: 'google' | 'apple'（CHECK は付けない。値はコードで確かめる）
  ADD COLUMN kind varchar(16) NOT NULL DEFAULT 'organization',  -- organization | personal（既存の行はすべて組織）
  ADD COLUMN hosted_domain citext,           -- Google の hd（ログインのたびに更新）。既存の行は email のドメインで埋めた
  ADD COLUMN is_private_email boolean NOT NULL DEFAULT false,   -- Apple の「メールを非公開」
  ADD COLUMN linked_via varchar(16) NOT NULL DEFAULT 'sso';     -- sso | invite | recovery | settings

ALTER TABLE sso_requests                     -- Apple の nonce の行も同じ表（state 列 = request_id、Cookie なし）
  ADD COLUMN provider varchar(16) NOT NULL DEFAULT 'google',
  ADD COLUMN purpose varchar(16) NOT NULL DEFAULT 'login',      -- login | claim
  ADD COLUMN apple_shown boolean NOT NULL DEFAULT false,        -- 開始した iOS アプリが Apple のボタンを出している
  ALTER COLUMN code_verifier DROP NOT NULL;                     -- Apple は NULL

ALTER TABLE sso_tickets                      -- claim チケットは人に結ばず、外部のアカウントを持つ（10 分）
  ALTER COLUMN user_id DROP NOT NULL,
  ADD COLUMN provider varchar(16) NOT NULL DEFAULT 'google',
  ADD COLUMN purpose varchar(16) NOT NULL DEFAULT 'login',
  ADD COLUMN subject varchar(255), ADD COLUMN email citext, ADD COLUMN kind varchar(16),
  ADD COLUMN hosted_domain citext, ADD COLUMN is_private_email boolean, ADD COLUMN name varchar(80),
  ADD CONSTRAINT ck_sso_tickets_purpose CHECK (
    (purpose = 'login' AND user_id IS NOT NULL) OR (purpose = 'claim' AND subject IS NOT NULL));
```

- 個人の Google・Apple のアドレスは `user_identities.email`（記録用）にだけ置き、`users.email` には写さない。組織の Google で
  招待から参加したときだけ、今までどおりアドレスを `users.email` に入れる。
- 1 人に外部のアカウントは 5 つまで（`409 too_many_identities`）。同じ外部のアカウントは 1 人にだけ（今の一意の索引）。
- login チケットにも `kind` を入れる（交換の監査 `auth.sso_login` の `provider`・`kind`）。
- 移行を戻すと、claim チケットと Apple の要求を消し、未使用の復帰リンクを取り消す（`target_user_id` が無いと、ふつうの招待に
  見えて新しいアカウントを作れてしまうため）。レビュー v0.1.105-main：戻すときに `user_identities` の 4 つの列を
  `user_identities_0144_kept (identity_id, kind, hosted_domain, is_private_email, linked_via)` に残し、進め直すときに残っている行へ
  戻して表を消す（以前は進め直しで全行が組織の Google になった。SIGN_IN.md §4）。

**外した Google の記録（移行 0150、レビュー v0.1.105-main、SIGN_IN.md §5.4 の 2）**：

```sql
CREATE TABLE sso_link_exclusions (           -- 本人・管理者が外した Google のアカウント：アドレスでは結び付け直さない
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  provider varchar(16) NOT NULL,             -- google
  subject varchar(255) NOT NULL,
  email citext,                              -- 外したときのアドレス（同じアドレスの別の sub も結び付けない）
  created_by uuid REFERENCES users(id) ON DELETE SET NULL,  -- 外した人（本人か管理者）
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX sso_link_exclusions_user_provider_subject_uniq
  ON sso_link_exclusions (user_id, provider, subject);
```

- 本人の解除（`DELETE /users/me/identities/{id}`）・管理者の解除で書き（同じ `sub` ならアドレスと時刻を上書き）、本人の「ログイン方法」
  からの連携・復帰リンクでの結び付け（`claims.link_in_tx`）で消す。人を消せば CASCADE。

### user_groups / user_group_members (ユーザーグループ、M12k)

```sql
CREATE TABLE user_groups (
  id           uuid PRIMARY KEY,
  name         citext NOT NULL UNIQUE,   -- [a-z0-9][a-z0-9._-]{1,31}。ユーザー名と同じ名前空間 (@name が一意になるよう互いに衝突を拒否)
  description  varchar(200),
  created_by   uuid NOT NULL REFERENCES users(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE user_group_members (
  group_id  uuid NOT NULL REFERENCES user_groups(id) ON DELETE CASCADE,
  user_id   uuid NOT NULL REFERENCES users(id),
  added_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (group_id, user_id)
);
CREATE INDEX user_group_members_user_idx ON user_group_members (user_id);
```

- admin が作成・編集・削除する (`/admin/groups`)。全員が一覧を見る (bootstrap の `groups`、`group.updated` は
  audience=all)。本文の `<@group:{group_id}>` は投稿 / 編集時に (無効化されていない) メンバー全員 (送信者を除く) に
  展開して `messages.mentioned_user_ids` に足すので、未読のメンション数・`GET /mentions`・プッシュはそのまま効く。
  グループの id は本文に残るだけで messages には列を足さない。削除されたグループのトークンは誰にも展開されない。
- **管理グループ** (M23): `managed_key text UNIQUE` (null = 手で作るグループ) を持つグループは名簿 (`lab_profiles`) から
  メンバーを自動で保つ。admin が編集・削除・メンバー変更をしようとすると 409 `group_managed`。`GroupOut.managed` で
  クライアントは読み取り専用に表示する。作成者 (`created_by`) は最初に名簿を変えた admin。

### lab_profiles (名簿、M23)

研究室の名簿: 身分・学年・指導教員・研究テーマ。表示とグループ分けにだけ使い、**権限には使わない** (ロールは
admin / member / guest のまま)。学籍番号・成績・出欠は保存しない。研究室専用のものは `lab` モジュールに閉じ込め、
`users` には列を足さない。

```sql
CREATE TABLE lab_profiles (
  user_id        uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  affiliation    text NOT NULL,        -- faculty | student | alumni | other (身分)
  rank           text,                 -- 教員だけ: professor | associate_professor | lecturer | assistant_professor
  grade          text,                 -- 学生だけ: B3 | B4 | M1 | M2 | D1 | D2 | D3
  supervisor_id  uuid REFERENCES users(id) ON DELETE SET NULL,   -- 指導教員 (教員の名簿にいる人)
  research_topic varchar(200),         -- 研究テーマ (本人も編集できる)
  reading        varchar(80),          -- よみ (名簿の並び順。本人も編集できる)
  updated_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (rank IS NULL OR affiliation = 'faculty'),
  CHECK (grade IS NULL OR affiliation = 'student')
);
```

- 名簿に載せる・身分・職位・学年・指導教員を変えるのは admin (`PUT /lab/roster/{user_id}`、`DELETE` で外す)。本人は
  自分の行の研究テーマとよみだけ変えられる (`PATCH /lab/roster/me`、名簿にいなければ 404 `roster_entry_not_found`)。
- 全員が一覧を持つ (bootstrap の `roster`、`GET /lab/roster`、変化は `roster.updated`)。guest には見える人の行だけ
  (bootstrap / GET)、`roster.updated` は届けない (group.updated と同じ)。
- **名簿順** (3 端末と `GET /lab/roster` で同じ): 教員 (教授 → 准教授 → 講師 → 助教 → 職位なし) → 学生 (D3 → D2 →
  D1 → M2 → M1 → B4 → B3 → 学年なし) → その他 → 卒業生。同じ段の中はよみ (無ければ表示名)、次にユーザー名。
  名簿にいない人はその後ろ。
- **管理グループ** (`user_groups.managed_key`): `faculty` (教員)、`students` (学生)、`alumni` (卒業生)、`b4`、`m1`、
  `m2` (その学年の学生)、`d` (D1〜D3)。名簿が変わるたびに同じトランザクションでメンバーを計算し直し、変わった
  グループだけ `group.updated` を出す。まだ無いグループはメンバーが 1 人以上になったときに作る。同じ名前の手作りの
  グループがあれば管理グループにする (メンバーは名簿で置き換わる。監査ログに残す)。同じ名前のユーザーがいれば
  作らない (`@name` が一意でなくなるため)。無効化されたユーザーは名簿に残るが、メンションの展開は従来どおり
  有効なユーザーだけ。
- 匿名化 (admin) は名簿の行も消す。

### lab_rollovers (年度更新、L7 / M32、LAB.md I)

```sql
CREATE TABLE lab_rollovers (
  academic_year smallint PRIMARY KEY,
  applied_by    uuid NOT NULL REFERENCES users(id),
  applied_at    timestamptz NOT NULL DEFAULT now(),
  before        jsonb NOT NULL,   -- 人ごとの適用前: 名簿の行、ロール、外したチャンネルとそのロール、加えたチャンネル、アーカイブした times
  undone_at     timestamptz       -- 取り消した時刻 (取り消した年度は適用し直せる)
);
```

- `POST /lab/rollover/preview {academic_year}` (admin): 名簿の学生全員について、今の学年、既定の案 (B3・B4・M1・D1・D2 は
  進級、M2・D3 は卒業)、進級後の学年、times、卒業したら外れるチャンネル (自分の times 以外の公開・非公開) を返す。
  その年度が適用中なら `applied_at`。
- `POST /lab/rollovers {academic_year, items: [{user_id, action: advance | stay | graduate, guest, keep_channel_ids}],
  stay_channel_ids, alumni_channel_id}` (admin)。`stay_channel_ids` (20 個まで) は卒業生全員が入って残るチャンネル
  (OB・OG 用、全体連絡など。`alumni_channel_id` は 1 つだけの古い書き方で、同じ扱い)。研究室の既定の運用は「ゲストにする」を
  オンにし、卒業生にはこれらのチャンネルと DM だけが見えるようにする (2026-09-29 の利用者の決定): 1 トランザクションで適用する。適用中の年度は `409 rollover_applied`、学生でない人は
  `422 rollover_not_student`、D3 の進級は `422 rollover_cannot_advance`。
  - advance は学年を 1 つ上げる、stay は何もしない (記録だけ)。
  - graduate: 名簿を alumni に (学年と職位を外す。指導教員は残す)、自分の times をアーカイブ (本人はオーナーのまま)、
    `keep_channel_ids` と `stay_channel_ids` 以外の公開・非公開チャンネルから外す (DM は残す)、`stay_channel_ids` に加える、
    `guest` ならロールを guest にする (その人の接続は張り直させ、見える範囲がすぐ狭まる)。自分自身はゲストにできない。
  - 名簿の変化は人ごとに `roster.updated`、管理グループは最後に 1 回揃える。監査ログ `lab.rollover_applied`。
- `GET /lab/rollovers`: 年度の新しい順 (進級・据え置き・卒業の人数、取り消し済みか)。
- `POST /lab/rollovers/{year}/undo`: `before` から名簿の行・ロール・外したチャンネル (元のロールで)・times のアーカイブを
  戻し、加えた卒業生のチャンネルから外す。取り消し済みは `409 rollover_undone`。監査ログ `lab.rollover_undone`。

### webhooks (受信 Webhook、M13a)

```sql
CREATE TABLE webhooks (
  id            uuid PRIMARY KEY,
  name          varchar(80) NOT NULL,           -- bot ユーザーの表示名にもなる
  channel_id    uuid NOT NULL REFERENCES channels(id),   -- 投稿先 (public / private。DM は不可)
  bot_user_id   uuid NOT NULL REFERENCES users(id),      -- role = bot。この Webhook 専用
  token_hash    bytea NOT NULL UNIQUE,          -- SHA-256(URL のトークン)。トークンは発行応答に 1 回だけ
  created_by    uuid NOT NULL REFERENCES users(id),
  enabled       boolean NOT NULL DEFAULT true,
  post_count    integer NOT NULL DEFAULT 0,
  last_post_at  timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
```

- `POST /hooks/{token}` (認証なし、トークンごとに 60 回 / 分) が `{"text": "..."}` (JSON、または Slack 互換の
  `payload=` フォーム) を受け、bot ユーザーとして通常の投稿経路 (seq、outbox、メンション、プッシュ、検索) で
  メッセージを作る。任意の `id` (UUID) は `client_msg_id` になり、再送しても二重投稿にならない。
- bot は作成時に投稿先チャンネルのメンバーになり、投稿先を変えると移る。`users.role = 'bot'` はログインできず、
  管理画面のロール変更の対象にもならない。Webhook を削除すると bot は無効化され、投稿は bot 名義のまま残る。
- 無効化 (`enabled = false`) と未知のトークンはどちらも 404 (存在を漏らさない)。

### sidebar_sections / sidebar_section_channels (サイドバーのセクション、M14f)

```sql
CREATE TABLE sidebar_sections (
  id          uuid PRIMARY KEY,
  user_id     uuid NOT NULL REFERENCES users(id),
  name        varchar(40) NOT NULL,
  emoji       varchar(64),                   -- M26: アイコン。絵文字 1 つかカスタム絵文字 `:name:` (null = なし)。M114: 文字のバッジ `letter:M:blue`
  collapsed   boolean NOT NULL DEFAULT false, -- M26: 折りたたみ (自分の全端末で同じ)
  position    integer NOT NULL,              -- 0 から。並べ替えで詰め直す
  sort        varchar(10) NOT NULL DEFAULT 'name', -- 2026-10-07: 中の並べ替え name / recent / manual
  manual_order uuid[] NOT NULL DEFAULT '{}',  -- 2026-10-07: manual のときの順番 (会話の id の並び)
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sidebar_sections_user_idx ON sidebar_sections (user_id, position);

-- 2026-10-07: 既定のセクション (お気に入り / チャンネル / ダイレクトメッセージ) の並べ替え。行が無ければ既定
-- (お気に入り・チャンネルは name、ダイレクトメッセージは recent)
CREATE TABLE sidebar_default_sections (
  user_id      uuid NOT NULL REFERENCES users(id),
  key          varchar(16) NOT NULL CHECK (key IN ('favorites', 'channels', 'dms')),
  sort         varchar(10) NOT NULL,
  manual_order uuid[] NOT NULL DEFAULT '{}',
  PRIMARY KEY (user_id, key)
);

CREATE TABLE sidebar_section_channels (
  user_id     uuid NOT NULL REFERENCES users(id),
  channel_id  uuid NOT NULL REFERENCES channels(id),
  section_id  uuid NOT NULL REFERENCES sidebar_sections(id) ON DELETE CASCADE,
  added_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, channel_id)          -- 1 つの会話は自分のセクションのどれか 1 つにだけ入る
);
```

- 個人データ (channel seq なし)。1 人 20 セクションまで。参加中の会話 (チャンネルと DM) だけを入れられる。
- 抜けた会話の行は残すが、クライアントは参加中のものだけ出す。
- **1 つの会話は 1 か所（2026-10-07）**：会話はサイドバーの「お気に入り」か自分のセクションのどれか 1 つか、
  どちらでもなければ種類ごとの既定のセクション（チャンネル・Times・ダイレクトメッセージ）に出る。Slack と同じく
  お気に入りも 1 つのセクションとして扱い、両方には入らない。
  - 星の付いた会話をセクションへ入れる（`PUT /sidebar/sections/{id}/channels/{channel_id}`、作るときの
    `channel_ids`、ドラッグ）と星が外れる（同じトランザクションで `channel_favorites` の行を消し、`favorite.updated
    {favorite: false}` を出す）。
  - 星を付ける（`PUT /channels/{id}/favorite`）とセクションから外れる（行を消し、`sidebar.updated` を出す）。
    favorites は sidebar に依存しないので、sidebar が import 時に `favorites.set_starred_hook` で登録する。
  - 「チャンネル」「Times」「ダイレクトメッセージ」の見出しへ落とすと、セクションからも星からも外れる。
  - クライアントは成功したらその場で同じ規則を当てる（イベントを待たずに行が動く）。失敗はエラーを出し、元に戻す。
  - 以前は両方に入れられ、クライアントはお気に入りを優先して出していたので、星の付いた会話をセクション（新しい
    セクションも）へ移しても何も起きないように見えた（利用者の報告 2026-10-07）。移行 0096 は星の付いた会話の
    セクションの行を消す（見た目は変わらない）。古いサーバのために、クライアントは今もお気に入りを優先して出し、
    星の付いた会話の「セクションに移動」では「現在」を出さない。
  - **閉じた DM（M141、conversation_closes）**：閉じた DM・グループ DM は、それが入っている場所（お気に入り・自分の
    セクション・既定の「ダイレクトメッセージ」）のどこにも出さない（スマホの DM タブ・ホームの「ダイレクトメッセージ」・
    iPad / タブレットの一覧も）。星とセクションの行は残すので、開くと元の場所に戻る。
- 変更はすべて `sidebar.updated` (audience=user) で自分の全端末へ、ペイロードはセクションの一覧全体。
- **M26 (Slack のようなセクション)**: 作るときに名前・アイコン・入れる会話をまとめて決められる
  (`POST /sidebar/sections {name, emoji, channel_ids}`、ほかのセクションにあった会話はこちらへ移る)。名前とアイコンは
  あとから変えられる (`PATCH` の `emoji: null` で外す)。折りたたんだセクションも、未読のある会話と開いている会話は
  出す (Slack と同じ)。組み込みの節 (お気に入り、チャンネル、Times、ダイレクトメッセージ) の折りたたみは端末ごと。
  Desktop は会話をセクションの見出しへドラッグして移せる (「チャンネル」「ダイレクトメッセージ」の見出しへ落とすと
  セクションから外す)。
- **M114 (文字のアイコン)**: 研究室の要望 (修論指導 / 卒論指導に「M」「B」のような分かりやすい印)。`emoji` は
  `letter:<文字>:<色>` も取る。文字は ASCII の英数字 1〜2 文字 (大文字・小文字はそのまま) か、日本語 1 文字
  (ひらがな U+3041–309F、カタカナ U+30A0–30FF、漢字 U+3400–4DBF / U+4E00–9FFF、々)。色はテキスト絵文字の
  パレットのキー (`gray` `red` `orange` `yellow` `green` `blue` `purple` `pink`、apps/shared/text-emoji.json)。
  サーバは `letter:` で始まる値をこの規則で確かめ、外れれば 422 (列と API の型は変えない、移行なし)。クライアントは
  角の丸い正方形に、そのパレットの背景色と文字色 (ライト / ダーク) で描く (サイドバー・ホーム・iPad / タブレットの
  一覧、セクションの操作)。アイコンの選択は「絵文字」「文字」の切り替え: 入力欄 (全角英数字と半角カナは NFKC で
  直す)・8 色の見本・その場のプレビュー。規則のケースは `apps/shared/section-icons.json` (サーバと 3 クライアントの
  テストが通す)。M114 より前のクライアントは `letter:M:blue` を文字のまま出す。カスタム絵文字のテキスト絵文字
  (M100) もアイコンにでき、ラベルの幅のピルで描く。
- **セクションの中の並び順（2026-10-06、日本語の照合と並べ替え 2026-10-07）**：サーバはセクションの中の順番を
  並べない（`channel_ids` の順に意味は無い）。持つのは各セクションの「並べ替え」（下）だけで、並べるのはクライアント、
  3 端末とも同じ規則にする。ケースは `apps/shared/sidebar-order.json`（3 クライアントのテストが通す）。
  - **名前順のキー**：Slack と同じく日本語の辞書順にする（以前の「NFKC して UTF-16 のコード単位で比べる」では、
    漢字がコードポイント順になり「2026修論指導」（修 U+4FEE）が「2026院ゼミ」（院 U+9662）の前に来ていた）。
    比べるのは 3 段階：
    1. 名前を NFKD にし、結合文字（U+0300〜U+036F）と濁点・半濁点（U+3099・U+309A）を落として、1 文字ずつ
       （数字は続く分をまとめて）次の種類と重みにして比べる。種類の順は、記号・空白など（U+3040 より前の残り、
       ゛゜ゝゞ・ーヽヾ、U+FF00〜U+FFEF。コードポイント順）→ 数字（数として比べる：先頭の 0 を落とし、桁数、
       それから数字の並び。「2」は「10」の前）→ 英字（A〜Z は大文字・小文字を区別しない）→ かな（カタカナは
       ひらがなに、小さいかなは大きいかなに寄せる。ひらがなのコードポイント順が五十音順）→ 漢字（JIS X 0208 の
       漢字を JIS の順に：第 1 水準は音読み順で「院（イン）」が「修（シュウ）」の前、第 2 水準は部首・画数順。
       表は `apps/shared/gen_jis_kanji.py` が Python の EUC-JP コーデックから作り、3 クライアントに同じ文字列で
       入れる。JIS にない漢字はそのあとにコードポイント順）→ その他（ハングル・絵文字など、コードポイント順）。
       片方がもう片方の先頭部分なら短いほうが前。
    2. 同じなら、名前を NFKC にし A〜Z を小文字に、カタカナをひらがなに寄せたもの（以前のキー）を UTF-16 の
       コード単位で比べる（清音が濁音の前、「02」が「2」の前）。
    3. 同じなら元の名前を UTF-16 のコード単位で（大文字が小文字の前、ひらがなが同じカタカナの前）、さらに id で。

    端末の照合（Intl.Collator・Foundation・java.text.Collator）は使わない：ICU の ja（Node と macOS の Foundation）
    は実際のチャンネル名 80 余りで第 1 段の順が上と同じだったが、大文字・小文字やかなの種類の同順の扱いと ASCII 記号の
    順が違い、Android の単体テストが動く JVM の java.text.Collator は数字を数として比べず半角カナを最後にするなど
    大きく違う。iOS は NFKC を NFKD → NFC で作る（Foundation の `precomposedStringWithCompatibilityMapping` は
    半角の「ﾌﾟ」を合成しない）。
  - **並べ替え（Mattermost のように）**：自分のセクションと既定の「お気に入り」「チャンネル」「ダイレクトメッセージ」
    ごとに `sort` を選ぶ。`name`（名前順）＝チャンネル（public / private）を名前順、そのあとに DM・グループ DM を
    その端末の表示名（相手の名前）で名前順、`recent`（最近の活動順）＝すべての会話を新しい順（`last_message_at`、
    無ければ `created_at` をサーバの文字列のまま比べ、同じなら id の昇順）、`manual`（手動）＝`manual_order` の
    順に並べ（セクションに無い id は飛ばす）、そこに無い会話（あとから入った会話など）はそのあとに名前順。既定は
    お気に入り・チャンネル・自分のセクションが `name`、ダイレクトメッセージが `recent`（以前と同じ）。
    ダイレクトメッセージの自分の DM は `name` と `recent` では先頭、`manual` では置いた場所。Times は常に名前順
    （自分の times が先頭）、「チャンネルを探す」も名前順。以前のお気に入りと自分のセクションは DM を新しい順に
    していたが、`name` では表示名順になった。ミュートしても位置は変わらない。アーカイブしたチャンネルは出さない。
  - **DM の固定（M118、conversation_pins）**：固定した DM・グループ DM は、それが出るセクション（既定の「ダイレクト
    メッセージ」、それを入れた自分のセクションやお気に入り）と DM の一覧（スマホの DM タブ・ホームの「ダイレクト
    メッセージ」）の **先頭に、固定の古い順（bootstrap の `dm_pins` の順）** に並べる。そのあとに残りの会話をその
    セクションの `sort` の規則で並べる（`name` と `recent` では自分だけの DM が固定しない会話の先頭、という今の規則も
    そのまま）。`manual` でも固定が先（`manual_order` は固定しない会話の順として使う）。固定はチャンネル（public /
    private）には付かない。固定した会話は未読が無くても「未読だけ」の絞り込みでは今までどおり隠れる。固定の印（📌）を
    行に出し、長押し / 右クリックのメニューに「上に固定」/「固定を外す」を置く（`PUT` / `DELETE /channels/{id}/dm-pin`）。
    `dm_pins` を送らないサーバ（M118 より前）では固定の操作を出さない。
  - **保存と同期**：自分のセクションは `PATCH /sidebar/sections/{id} {sort?, manual_order?}`、既定のセクションは
    `PATCH /sidebar/defaults/{favorites|channels|dms} {sort?, manual_order?}`（最初の変更で
    `sidebar_default_sections` の行ができる）、`GET /sidebar/defaults` とブートストラップの `sidebar_defaults` は
    いつも 3 つ。`manual_order` は重複を落として最大 1000 件。`sidebar.updated` のペイロードは
    `{sections, defaults}`（`defaults` を知らない古いクライアントは無視する）。「手動」を選ぶとクライアントは
    いま見えている順を `manual_order` として送るので、並びは動かない。
  - **操作**：Desktop / Web はセクションの「…」→「並べ替え」（名前順 / 最近の活動順 / 手動）。「手動」では会話を
    同じセクションの別の行へドラッグすると、その行の上か下（ポインタのある半分）に線が出て、そこへ入る
    （ほかのセクションへのドラッグは以前どおりセクションへの移動。未読だけを出しているあいだは並べ替えない）。
    iOS と Android はセクションの「…」に同じ 3 つ、「手動」のときは「順番を編集」：iOS はそのセクションだけ
    List の編集モードの移動ハンドル、Android は各行の ↑ / ↓、見出しの「完了」で終わる（セクションを畳んでいる
    とき・「未読をまとめる」のときは使えない）。

### channel_links (会話の上部に並べるリンク、M15f)

```sql
CREATE TABLE channel_links (
  id          uuid PRIMARY KEY,
  channel_id  uuid NOT NULL REFERENCES channels(id),
  title       varchar(80) NOT NULL,
  url         text NOT NULL,                 -- http / https のみ、2000 文字まで
  position    integer NOT NULL,              -- 0 から。並べ替えで詰め直す
  created_by  uuid NOT NULL REFERENCES users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX channel_links_channel_idx ON channel_links (channel_id, position);
```

- 会話ごとに 30 件まで。メッセージではないので channel seq は消費しない。
- 変更はすべて `channel.links_updated` (audience=channel) でメンバーへ、ペイロードはリンク全体。
  クライアントは会話を開いたとき (と再接続後に開いている会話) に `GET /channels/{id}/links` で読み直す。

### message_templates (投稿テンプレート、M30、LAB.md C / G)

```sql
CREATE TABLE message_templates (
  id          uuid PRIMARY KEY,
  scope       text NOT NULL,              -- 'workspace' (admin が編集) | 'user' (本人だけが見て編集)
  owner_id    uuid REFERENCES users(id) ON DELETE CASCADE,  -- scope='user' の持ち主。workspace は NULL
  name        varchar(20) NOT NULL,       -- `/name` の name。1〜20 文字の文字 (どの文字でも)・数字・_・-
  body        text NOT NULL,              -- 1〜4,000 文字。空白だけは不可
  suggest_in  varchar(8) NOT NULL DEFAULT 'any',  -- 'times' | 'any'
  position    int NOT NULL DEFAULT 0,     -- 選ぶ画面での並び
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  CHECK ((scope = 'workspace' AND owner_id IS NULL) OR (scope = 'user' AND owner_id IS NOT NULL))
);
CREATE UNIQUE INDEX message_templates_workspace_name ON message_templates (lower(name)) WHERE scope = 'workspace';
CREATE UNIQUE INDEX message_templates_user_name ON message_templates (owner_id, lower(name)) WHERE scope = 'user';
```

- 入力欄に本文を挿入するための雛形。サーバは保存と配布だけで、投稿はしない (置き換えも挿入も端末が行う)。
- **名前**: 大文字と小文字を区別せずに一意 (ワークスペース共通の中で、個人の中では本人の分の中で)。共通と個人は同じ名前でもよい
  (`/name` では個人が優先)。端末の組み込みコマンド (status dnd topic invite leave join dm mute unmute me shrug poll help
  日程) の名前は付けられない (400 `template_name_reserved`)。数の上限は共通 100、個人 1 人 50 (409 `template_limit`)。
- **権限**: 共通は admin だけが作成・変更・削除 (403 `admin_required`)。個人は本人だけ。他人の個人テンプレートは見えず、
  操作は 404。ゲストも個人テンプレートは作れる。
- **API**: `GET /templates` (共通 → 自分の、それぞれ position → 名前の順)、`POST /templates` (`scope` の既定は user、
  position を省くと末尾)、`PATCH /templates/{id}` (name / body / suggest_in / position。scope は変えられない)、
  `DELETE /templates/{id}`。bootstrap の `templates` と `template.updated` で揃える (共通は audience all、個人は本人)。
- **初期データ**: マイグレーション 0041 が共通の「日報」(`suggest_in` = times) と「週報」を入れる (admin が変更・削除してよい)。

**端末の規則** (3 端末で同じ。検証ベクタは `apps/shared/templates.json`。日付は端末のローカルの日付):

- **置き換え** (挿入する時に 1 回だけ。置き換えた結果は再び置き換えない):
  `{date}` → `2026/09/28 (月)` (年は 4 桁、月日は 2 桁)、`{weekday}` → `月`、`{week}` → ISO 8601 の週 `2026-W40`
  (年は ISO 週の年: 2027/01/01 は `2026-W53`)。ほかの `{…}` (大文字違いを含む) はそのまま残す。
- **挿入**: 入力欄の「テンプレート」ボタンで一覧から選ぶか、`/name` (大文字と小文字は区別しない) を入れて送信の操作をすると、
  送らずに入力欄へ本文を入れる。入力欄が空 (または `/name` だけ) なら本文にする。`/name 文` なら本文の後に改行を挟んで
  「文」を続ける。ボタンからの挿入で入力欄に何か書いてあれば、その後ろに空行を挟んで足す。`/` の候補の一覧にも、組み込み
  コマンドの後にテンプレートを出す (選ぶとすぐ挿入)。`/help` の一覧にも名前を出す。
- **並び**: 共通 → 個人、それぞれ position → 名前。times のチャンネル (M24) では `suggest_in = times` のものを先に出す。
- **`/日程`** (LAB.md G。サーバの変更なし、既存の投票 (M14b、`POST /channels/{id}/messages` の `poll`) を複数選択で作る。
  **M53 から Web は日程調整 (SCHEDULING.md) のフォームを開き、下の書き方の日付を候補として入れる**。iOS / Android は M54 まで下のまま):
  - `/日程 ゼミ 10/3 10/4 10/6` → 質問「ゼミ」、選択肢「10/3 (土)」「10/4 (日)」「10/6 (火)」。空白で区切り、先頭から
    日付でない語を質問にする (無ければ「日程調整」)。最初の日付より後ろは日付の書き方だけ。
  - 日付: `M/D` または `YYYY/M/D`。範囲 `A-B` / `A〜B` / `A~B` (B は日付か、同じ月の日 `D`。14 日まで)。日付の直後の
    `H:MM` または `H:MM-H:MM` (〜 でも可) はその日付 (範囲なら毎日) の時刻。
  - 年を省いた日付は今年。それが今日より 30 日より前なら来年。範囲の終わりが始まりより前の月日なら翌年。
  - ラベル: `M/D (曜)`、今年でなければ `YYYY/M/D (曜)`、時刻は ` 13:00` / ` 13:00〜14:30`。同じラベルは 1 つにする。
  - 選択肢が 2〜10 個にならない、日付として読めない (2/30、13/1)、日付の後に日付でない語がある、範囲が逆・長すぎる、
    時刻が読めない・終わりが先、のどれかなら何も作らずに使い方を出す。
  - `/日程` だけなら投票の作成画面を開き、質問「日程調整」、複数選択、今日の翌日からの平日 5 日を選択肢に入れておく。

### workflows (ワークフロー、M94、WORKFLOWS.md §3)

```sql
CREATE TABLE workflows (
  id                   uuid PRIMARY KEY,
  name                 varchar(40) NOT NULL,              -- 1〜40。/名前 で開く
  emoji                varchar(34),                       -- NULL なら ⚡。カスタム絵文字は `:名前:`（名前は 32 文字まで。0113 で 32 → 34）
  description          text NOT NULL DEFAULT '',          -- 200 文字まで
  channel_id           uuid NOT NULL REFERENCES channels(id),  -- 送り先 (公開・非公開)
  offered_channel_ids  uuid[] NOT NULL DEFAULT '{}',      -- メニューに出すチャンネル (送り先を含む、最大 10)
  fields               jsonb NOT NULL DEFAULT '[]',       -- [{key, label, type, required, help, options, multiple, default}]、最大 20
  template             text NOT NULL,                     -- 1〜4000。{{key}} を値で置き換える
  enabled              boolean NOT NULL DEFAULT true,
  confirm              boolean NOT NULL DEFAULT true,     -- 実行するときに確認する（false：項目の無いワークフローは選んだらすぐ投稿。移行 0112、WORKFLOWS.md §11）
  request_ack          boolean NOT NULL DEFAULT false,    -- 投稿で確認を求める（投稿の messages.ack_requested。移行 0116、WORKFLOWS.md §12）
  priority             varchar(16),                       -- 投稿の重要度 'important' | 'urgent' | NULL（messages.priority。CHECK priority_values。移行 0116）
  created_by           uuid NOT NULL REFERENCES users(id),
  created_at, updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at           timestamptz                        -- 論理削除 (投稿の workflow_id が残る)
);
CREATE UNIQUE INDEX workflows_name_uniq ON workflows (lower(name)) WHERE deleted_at IS NULL;
CREATE INDEX workflows_offered_idx ON workflows USING gin (offered_channel_ids) WHERE deleted_at IS NULL;
```

送信 (`POST /workflows/{id}/submit`) は値を確かめて雛形を描き、出した人のふつうのメッセージとして投稿する
(`messages.workflow_id` / `workflow_name`)。`request_ack` と `priority` はその投稿の `ack_requested` と `priority`
(M15e) になる (ワークフローの投稿はいつもトップレベル)。提出の表は無い (メッセージが記録)。描き方と値の規則の検証ベクタは
`apps/shared/workflows.json`。

### canvases / canvas_revisions / canvas_templates (キャンバス、M41・M42、CANVAS.md §4)

```sql
CREATE TABLE canvases (
  id               uuid PRIMARY KEY,                        -- UUIDv7
  channel_id       uuid NOT NULL REFERENCES channels(id),   -- 所属する会話。権限はすべてここから
  title            varchar(200) NOT NULL,
  body             text NOT NULL DEFAULT '',                -- キャンバス用 markdown。100,000 文字まで。改行は \n に揃える
  version          bigint NOT NULL DEFAULT 1,               -- 本文・題名・設定・ゴミ箱の出し入れごとに +1 (大きい方が勝つ)
  head_rev_id      uuid NOT NULL,                           -- 現在の本文の版 (次の保存の base_rev_id)
  is_channel_tab   boolean NOT NULL DEFAULT false,          -- 会話の「キャンバス」タブ (1 会話 1 つ)
  edit_policy      varchar(16) NOT NULL DEFAULT 'members',  -- 'members' | 'owners' (DM では無視)
  template_key     varchar(40),                             -- 作成に使ったテンプレート
  share_message_id uuid REFERENCES messages(id),            -- 会話に共有したメッセージ (そのスレッドがコメント、M42)
  task_total       integer NOT NULL DEFAULT 0,              -- 保存時に数える (一覧の「3/8」)
  task_done        integer NOT NULL DEFAULT 0,
  created_by       uuid NOT NULL REFERENCES users(id),
  updated_by       uuid NOT NULL REFERENCES users(id),
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  deleted_at       timestamptz,                             -- ゴミ箱 (30 日後に完全削除、M42)
  deleted_by       uuid REFERENCES users(id),
  CHECK (edit_policy IN ('members', 'owners'))
);
CREATE INDEX canvases_channel_idx ON canvases (channel_id, updated_at DESC) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX canvases_tab_uniq ON canvases (channel_id) WHERE is_channel_tab AND deleted_at IS NULL;
-- M42 (0047): 題名と本文を 1 つの式で。`title &@~ q OR body &@~ q` の形は索引を使わない (CANVAS.md §7、§4.8)
-- M80 (0068): 本文からタスクの印 (` <!--task:<id>-->`、CANVAS.md §22) を除いた式に作り直した (検索が印に当たらないように)
CREATE INDEX canvases_search_idx ON canvases USING pgroonga
  ((ARRAY[title::text, regexp_replace(body, ' ?<!--task:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-->', '', 'g')]));

CREATE TABLE canvas_revisions (
  id              uuid PRIMARY KEY,                         -- UUIDv7
  canvas_id       uuid NOT NULL REFERENCES canvases(id) ON DELETE CASCADE,
  version         bigint,                                   -- この版で canvases.version がいくつになったか。side は NULL
  kind            varchar(16) NOT NULL,                     -- create | save | merge | side | restore | erased | task (M80: タスクに合わせてサーバが作った版、CANVAS.md §22)
  parent_rev_id   uuid,                                     -- save / side: 元にした版。merge / restore: その時点の head
  author_id       uuid NOT NULL REFERENCES users(id),
  title           varchar(200) NOT NULL,                    -- その時点の題名
  body            text NOT NULL,                            -- erased は ''
  client_save_id  uuid,                                     -- 冪等キー (create・直接の save・side・restore)
  label           varchar(80),                              -- 名前付きの版 (「提出版」)
  lines_added     integer NOT NULL DEFAULT 0,               -- 親との差 (行の多重集合の差)。履歴の一覧に本文なしで出す
  lines_removed   integer NOT NULL DEFAULT 0,
  created_at      timestamptz NOT NULL DEFAULT now(),
  CHECK (kind IN ('create', 'save', 'merge', 'side', 'restore', 'erased', 'task'))  -- 'task' は 0068
);
CREATE INDEX canvas_revisions_canvas_idx ON canvas_revisions (canvas_id, created_at);
CREATE UNIQUE INDEX canvas_revisions_save_uniq ON canvas_revisions (author_id, client_save_id) WHERE client_save_id IS NOT NULL;

-- M76 (CANVAS.md §20、移行 0066): キャンバスでメンションされた人のアクティビティの項目。未読の間は 1 キャンバス 1 行 (動かす)
CREATE TABLE canvas_mentions (
  id          uuid PRIMARY KEY,
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  canvas_id   uuid NOT NULL REFERENCES canvases(id) ON DELETE CASCADE,  -- 完全削除で消える。ゴミ箱の間は返さない
  rev_id      uuid NOT NULL,                 -- メンションを足した版 (外部キーなし: 版は間引かれる)
  actor_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  excerpt     text NOT NULL DEFAULT '',      -- メンションの前後の 1 行 (名前に置き換え、200 文字)
  at          timestamptz NOT NULL DEFAULT now(),  -- activity_read_at と比べる
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX canvas_mentions_user_idx ON canvas_mentions (user_id, at DESC);
CREATE INDEX canvas_mentions_canvas_idx ON canvas_mentions (canvas_id, user_id);

-- 2026-10-07 (MOBILE_UI.md §6.4、移行 0099): 開いたアクティビティの項目。項目は at ≦ read_at のあいだ既読
-- (リアクションの項目は新しいリアクションで at が進み、未読に戻る)。users.activity_read_at より後の項目のためだけの行で、
-- 既読位置を進めたとき (PUT /activity/read) その位置以前の行を消す。item_id は GET /activity の項目の id
-- (mention / thread_reply / reaction はメッセージの id、ほかは canvas_mentions / wiki_notices / reservation_notices の id。外部キーなし)
CREATE TABLE activity_item_reads (
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_id     uuid NOT NULL,
  read_at     timestamptz NOT NULL DEFAULT now(),   -- 開いた時刻 (進むだけ)
  PRIMARY KEY (user_id, item_id)
);

CREATE TABLE canvas_templates (
  id          uuid PRIMARY KEY,
  key         varchar(40) NOT NULL UNIQUE,  -- 組み込み: weekly_report | minutes | research_plan | conference_checklist | thesis_schedule。admin が足したものは custom_…
  name        varchar(80) NOT NULL,
  description varchar(200),
  title       varchar(200) NOT NULL,        -- 例: '週報 {{week}} {{me_name}}'
  body        text NOT NULL,
  position    integer NOT NULL,
  builtin     boolean NOT NULL DEFAULT false,   -- 組み込みは編集・非表示はできるが削除できない
  hidden      boolean NOT NULL DEFAULT false,
  created_by  uuid REFERENCES users(id) ON DELETE SET NULL,
  updated_at  timestamptz NOT NULL DEFAULT now()
);
```

- **会話に属する**: チャンネル / DM / グループ DM / 自分との DM。権限は `channel_members` から (SECURITY.md §3.2)。
  会話あたり 200 件まで (ゴミ箱を除く、`409 too_many_canvases`)。編集は channel の seq を消費しない (未読を増やさない)。
- **版**: 本文が変わるたびに 1 行 (create / save / merge / restore)。マージした保存では、送られた本文そのものを side 版として
  残す。これがその端末の次の保存の base になる (CANVAS.md §4.4、SYNC_PROTOCOL.md §14)。履歴の一覧 (`GET
  /canvases/{id}/revisions`) は side を出さない。消去 (`DELETE …/revisions/{rev}`) は本文を '' にして kind を erased にする。
  現在の版は消去できない (`409 canvas_revision_is_head`)。erased の版は base にも復元元にもならない。
- **版の整理** (M42、1 時間ごとの `_purge_loop`、CANVAS.md §4.9): 24 時間以内の版はすべて残す。24 時間を過ぎたら side を消し、
  同じ作者の連続した save / merge は 10 分ごと (`date_bin('10 minutes', created_at)`) の最後の 1 つだけ残す。create・restore・
  erased・ラベル付き・現在の版は常に残し、連続を区切る (別の作者の版も区切る)。読み直すのは 24 時間〜8 日前の版だけ
  (整理は版が 24 時間を過ぎた直後の 1 回で済む。サーバが 7 日以上止まっていたら、その間の版が少し多く残るだけ)。
- **ゴミ箱の完全削除** (M42、同じ周期ジョブ): ゴミ箱に 30 日 (`canvas_trash_retention_days`) あったキャンバスは、画像を deleted に
  してから行ごと消す (版は ON DELETE CASCADE)。1 件ごとに監査 `canvas.purge` (actor なし。会話・題名・削除者・版の数)。
  共有メッセージは会話に残る (リンクは「表示できないキャンバス」になる)。
- **画像** (M42、CANVAS.md §4.10): 本文の `attachment:<uuid>` (大文字・小文字どちらも) が指す、保存した本人の pending の
  アップロードを、作成・保存・版の復元のたびに bind する (`attachments.canvas_id`、下記)。他人の添付・別のキャンバスの添付・
  メッセージの添付は bind しない (本文には残り、端末は「表示できない画像」)。1 キャンバス 100 件まで (`400 too_many_canvas_images`)。
  本文から消しても版が参照しているあいだは残す。bind から 24 時間を過ぎ、本文にも残っている版のどれにも id が無くなった
  画像 (整理された版・消去された版にだけあったもの) は、同じ周期ジョブが deleted にする。バイト列は添付の GC が消す。
- **共有** (M42、CANVAS.md §4.13): `share_to_channel` (作成時) と `POST /canvases/{id}/share` は、題名とパーマリンク
  `<server>/c/<id>` だけの**普通のメッセージ** (`📄 題名\n<URL>`) を同じトランザクションで投稿し、`share_message_id` に入れる。
  URL の `<server>` は要求の届いた先 (Host と X-Forwarded-Proto)。題名の `<` は全角の `＜` に替える (題名で `<!channel>` などの
  メンションが起きないように)。共有メッセージが残っていれば何もしない (冪等)。消されていれば新しく投稿する。
- **検索** (M42、CANVAS.md §4.8): 下の「代表的なクエリ」。
- **タスク**: `- [ ] 項目` / `- [x] 項目` (`*` も、先頭の空白による入れ子も) を保存時に数える。``` の囲みの中は数えない。
- **テンプレート**: 組み込みの 5 つはマイグレーション 0046 が入れ、起動時に欠けていれば入れ直す (削除はできないので、通常は何も
  しない)。作成 API の中でサーバが `tz` の日付で `{{date}}` (`2026-10-01 (木)`)、`{{week}}` (ISO 週 `2026-W40`、投稿テンプレート
  と同じ)、`{{me}}` (本文では `<@id>`、題名では表示名)、`{{me_name}}`、`{{channel}}` (チャンネル名。DM は相手の表示名を「、」で
  つないだもの、自分との DM は自分の表示名) を 1 回だけ置き換える。ほかの `{{…}}` はそのまま。
- **エクスポート**: `cli export-channel` の JSONL は、メッセージの後にキャンバスを 1 行ずつ `{"type": "canvas", …}` で出す
  (ゴミ箱を除く)。

### wiki_pages ほか（ドキュメント、M120、docs/WIKI.md §11.1）

ワークスペースに 1 つのページの木。権限は会話と無関係で、`wiki/access.py` だけが判定する（D27）。

```sql
CREATE SEQUENCE wiki_change_seq;                            -- 木の変更のフィード (1 つの変更に 1 つの番号)

CREATE TABLE wiki_pages (
  id              uuid PRIMARY KEY,                         -- UUIDv7
  parent_id       uuid REFERENCES wiki_pages(id) ON DELETE SET NULL,  -- NULL = 最上位 (親が完全に消えたゴミ箱のページも)
  path            uuid[] NOT NULL DEFAULT '{}',              -- 根から親までの id (パンくず、部分木の問い合わせ)。深さは 20 まで
  position        text COLLATE "C" NOT NULL,                -- 兄弟の中の分数の索引 (サーバが作る。wiki/ordering.py)
  kind            varchar(16) NOT NULL DEFAULT 'page',      -- page | database | row (database / row は M123 から)
  title           varchar(200) NOT NULL DEFAULT '',
  icon            varchar(64),                              -- 絵文字 1 つか :custom:
  body            text NOT NULL DEFAULT '',                 -- キャンバスの方言 + `[題名](page:<uuid>)`。100,000 文字まで
  version         bigint NOT NULL DEFAULT 1,                -- 本文・題名・アイコン・場所・ゴミ箱・権限の変更ごとに +1
  head_rev_id     uuid NOT NULL,
  meta_seq        bigint NOT NULL,                          -- 木に見える変更 (題名・アイコン・親・並び・ゴミ箱・権限) の番号。本文の保存では進めない
  vis_seq         bigint NOT NULL,                          -- 見える人が変わりうる変更 (作成・権限・移動・ゴミ箱・復元) の番号
  created_seq     bigint NOT NULL,                          -- 作成の番号 (作ってから見える人が変わっていないページは removed に出さない)
  inherit_access  boolean NOT NULL DEFAULT true,
  props           jsonb,                                    -- 行だけ (M123)
  props_text      text,                                     -- 行だけ (検索用)
  task_total      integer NOT NULL DEFAULT 0,
  task_done       integer NOT NULL DEFAULT 0,
  is_template     boolean NOT NULL DEFAULT false,           -- M145 (移行 0108)：ページのテンプレート (最上位、木・検索・バックリンクに出さない) か行のテンプレート (問い合わせ・件数・CSV・候補に出さない)
  cover_attachment_id uuid REFERENCES attachments(id) ON DELETE SET NULL,  -- M157 (移行 0142)：カバー。このページに付いた画像 (attachments.page_id = id)
  cover_offset    smallint NOT NULL DEFAULT 50,             -- M157：カバーを切り出す縦の位置 (0 上端 … 100 下端。CSS の object-position の y)
  full_width      boolean NOT NULL DEFAULT false,           -- M157：全幅 (全員に同じ)
  small_text      boolean NOT NULL DEFAULT false,           -- M157：小さな文字
  font            varchar(8) NOT NULL DEFAULT 'default',    -- M157：default | serif | mono
  locked          boolean NOT NULL DEFAULT false,           -- M157：ロック (フルアクセスの人が外すまで、ページ自身の変更は 409 wiki_page_locked)
  locked_by       uuid REFERENCES users(id) ON DELETE SET NULL,  -- M157：ロックした人
  locked_at       timestamptz,                              -- M157：ロックした時刻
  created_by      uuid NOT NULL REFERENCES users(id),
  updated_by      uuid NOT NULL REFERENCES users(id),
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  deleted_at      timestamptz,                              -- ゴミ箱 (部分木ごと、30 日で完全削除)
  deleted_by      uuid REFERENCES users(id),
  trash_root_id   uuid,                                     -- 一緒にゴミ箱に入った部分木の根 (戻す・消すのはこのまとまり)
  CHECK (kind IN ('page', 'database', 'row')),
  CHECK ((kind = 'row') = (props IS NOT NULL)),
  CHECK (NOT is_template OR kind IN ('page', 'row')),        -- M145
  CHECK (cover_offset BETWEEN 0 AND 100),                   -- M157
  CHECK (font IN ('default', 'serif', 'mono'))              -- M157
);
CREATE INDEX wiki_pages_cover_idx ON wiki_pages (cover_attachment_id) WHERE cover_attachment_id IS NOT NULL;  -- M157
CREATE INDEX wiki_pages_templates_idx ON wiki_pages (parent_id, created_at) WHERE is_template AND deleted_at IS NULL;  -- M145
CREATE INDEX wiki_pages_children_idx ON wiki_pages (parent_id, position) WHERE deleted_at IS NULL;
CREATE INDEX wiki_pages_path_idx ON wiki_pages USING gin (path);
CREATE INDEX wiki_pages_meta_seq_idx ON wiki_pages (meta_seq);
CREATE INDEX wiki_pages_trash_idx ON wiki_pages (trash_root_id) WHERE trash_root_id IS NOT NULL;
CREATE INDEX wiki_pages_search_idx ON wiki_pages USING pgroonga
  ((ARRAY[title::text, regexp_replace(body, '<タスクの印>', '', 'g'), coalesce(props_text, '')]));

CREATE TABLE wiki_page_revisions (...);                     -- canvas_revisions と同じ形 + props。kind: create | save | merge | side | restore | erased | props | import
CREATE TABLE wiki_grants (                                  -- ページの自前の項目
  id uuid PRIMARY KEY, page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  principal_type varchar(16) NOT NULL,                      -- workspace (principal_id NULL) | group | user
  principal_id uuid, level varchar(8) NOT NULL,             -- view | edit | full
  created_by uuid NOT NULL REFERENCES users(id), created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE NULLS NOT DISTINCT (page_id, principal_type, principal_id)
);
CREATE TABLE wiki_effective_grants (                        -- 受け継ぎを計算した結果 (同じトランザクションで部分木を書き換える)
  page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  principal_type varchar(16) NOT NULL, principal_id uuid,
  level_rank smallint NOT NULL,                             -- 1 view / 2 edit / 3 full
  source_page_id uuid NOT NULL,                             -- どのページの自前の項目から来たか
  UNIQUE NULLS NOT DISTINCT (page_id, principal_type, principal_id)
);
CREATE INDEX wiki_effective_principal_idx ON wiki_effective_grants (principal_type, principal_id, page_id);
CREATE TABLE wiki_links (src_page_id, dst_page_id, PRIMARY KEY (src_page_id, dst_page_id));  -- バックリンク。保存のたびに入れ直す
CREATE TABLE wiki_notices (                                 -- アクティビティ (page_mention / page_shared / M226 page_comment / M228 page_update)
  id uuid PRIMARY KEY, user_id uuid NOT NULL, page_id uuid NOT NULL, kind varchar(16) NOT NULL,  -- mention | shared | comment | update
  rev_id uuid, actor_id uuid, excerpt varchar(200) NOT NULL DEFAULT '', level varchar(8), at timestamptz NOT NULL, …,
  thread_id uuid, comment_id uuid,                          -- M226 (移行 0146)：comment の開くスレッドと抜粋の元 (消すと抜粋を空に)
  actor_ids uuid[], lines_added integer, lines_removed integer, from_rev_id uuid
                                                            -- M228 (移行 0147)：update (フォローしているページを人が保存した) の
                                                            --   保存した人 (新しい順、20 人まで)・足した / 消した行 (保存ごとに足す)・
                                                            --   最初の保存の前の head (差分の左。rev_id は新しい版)。ページごとに未読の間・
                                                            --   その人の同じ日 (静かな時間の帯、無ければ Asia/Tokyo) は 1 つにまとめる。90 日で消す
);
CREATE INDEX wiki_notices_update_idx ON wiki_notices (page_id, user_id, at DESC) WHERE kind = 'update';  -- M228
CREATE TABLE wiki_tombstones (page_id uuid PRIMARY KEY, seq bigint NOT NULL, purged_at timestamptz NOT NULL);  -- 30 日
CREATE TABLE wiki_feed_state (id smallint PRIMARY KEY CHECK (id = 1), purged_through bigint NOT NULL DEFAULT 0);
-- M123 (移行 0098、docs/WIKI.md §5・§18): データベース。行は wiki_pages (kind = 'row'、親はデータベース、props に値)
CREATE TABLE wiki_databases (
  page_id uuid PRIMARY KEY REFERENCES wiki_pages(id) ON DELETE CASCADE,
  schema jsonb NOT NULL,          -- {"properties": [{"id","name","type","options":[{"id","name","color"}],"number_format","relation":{"database_id","pair_id","primary"}}]}
                                  -- M229 (docs/WIKI.md §34.16。移行なし)：type に rollup | unique_id | files。
                                  --   ステータス = "type": "select","status": true、選択肢ごとに "group": todo | doing | done (選択肢はグループの順)
                                  --   "rollup": {"relation_prop_id","target_prop_id","fn"} (値は保存しない。読むたびに計算)
                                  --   "unique_id": {"prefix","next"} (next は行を作るたびにこの行を FOR UPDATE で +1。schema_version は上げない)
                                  --   行の props：unique_id は番号 (整数)、files は添付 (attachments.page_id = 行) の id の配列。
                                  --   ハウスキーピングは props・版の props・wiki_props_legacy にある添付を消さない
  views jsonb NOT NULL,           -- [{"id","name","type": table | calendar | board | list | gallery | timeline,"columns","sort","filter","date_prop_id",
                                  --   M231 (docs/WIKI.md §34.22。移行なし): timeline だけが "end_prop_id" (終わりの日付のプロパティ | null),
                                  --   "zoom": day | week | month | quarter (既定 month), "arrows_by" (このデータベース自身への関係 | null) を持つ。
                                  --   ほかの種類には鍵が無い (M222 の指紋が変わらないように)。"date_prop_id" は帯の始まり、"group_by" は段、
                                  --   "columns" の見せるものが帯に出る,
                                  --   M147: "group_by": {"prop_id","date_unit","hidden":[group key],"hide_empty"} | null,"cover": body | none,"card_size",
                                  --   M229: "group_by"."status_group" (ステータスのグループでまとめる)、"cover": files と "cover_prop_id",
                                  --   M221: "calcs": {prop_id: fn},
                                  --   M222: "host_page_id": uuid (ページだけのビュー。データベースのビューには鍵が無い),
                                  --   API に出さない鍵: "saved_at" (ページだけのビューを最後に保存した時刻。片付け),
                                  --   "source_hash" (Notion の同期が書いた設定の指紋)}]  (docs/WIKI.md §34.9・§34.12。移行なし)
                                  -- M222: ページだけのビューは GET …/databases/{id} の views に出さない (?view= で 1 つ)。
                                  --   データベースのビュー 20 とは別に 100。ページを完全に消すと JSON から外す
                                  -- "filter": {"combinator": and | or,"conditions":[{"prop_id","op","value"}],
                                  --   M221: "groups":[{"combinator","conditions":[…]}]}  (1 段だけ、条件は合わせて 20 まで。無いものは [])
                                  -- M221: 日付の条件の "value" は "YYYY-MM-DD" か {"relative": today | … | past_days | next_days,"n"?}
                                  --   (保存は印のまま、問い合わせのたびに要求の tz の今日から計算)
                                  -- M147: ボードのカードの手での並びは行の wiki_pages.position (列を足さない。移行なし)
  schema_version bigint NOT NULL DEFAULT 1,  -- スキーマ・ビューの変更ごとに +1 (古い版を元にした変更は 409)
  default_template_id uuid REFERENCES wiki_pages(id) ON DELETE SET NULL  -- M145：「新規」が使う行のテンプレート (ゴミ箱にあれば無いものとして扱う)
);
CREATE TABLE wiki_relations (     -- 関係のつながり 1 つ。双方向の逆のプロパティは同じ行を dst の側から読む
  src_page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  prop_id varchar(24) NOT NULL,
  dst_page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  src_database_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  position integer NOT NULL,      -- 元のマスの中の並び
  seq bigint NOT NULL DEFAULT nextval('wiki_relation_seq'),  -- 逆のマスの並び (作った順)
  PRIMARY KEY (src_page_id, prop_id, dst_page_id)
);
CREATE INDEX wiki_relations_dst_idx ON wiki_relations (dst_page_id, src_database_id, prop_id);
CREATE TABLE wiki_props_legacy (  -- 型の変更で変換できなかった値 (30 日。元の型に戻すと戻る)
  id uuid PRIMARY KEY, page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  prop_id varchar(24) NOT NULL, prop_type varchar(16) NOT NULL, value jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX wiki_pages_rows_idx ON wiki_pages (parent_id, position, id) WHERE kind = 'row' AND deleted_at IS NULL;
-- M157 (移行 0142、docs/WIKI.md §33)：一人ひとりの「お気に入り」。一覧に出すのは今読める生きたページだけ (行は残る)
CREATE TABLE wiki_favorites (
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  page_id    uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  position   text COLLATE "C" NOT NULL,                     -- その人の中の分数の索引 (wiki/ordering.py。サーバが作る)
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, page_id)
);
CREATE INDEX wiki_favorites_order_idx ON wiki_favorites (user_id, position);
CREATE INDEX wiki_favorites_page_idx ON wiki_favorites (page_id);
-- M224 (移行 0145、docs/WIKI.md §34.10)：一人ひとりが開いたページ (その人の「最近」)。GET /wiki/pages/{id} (304 も) が書く。
-- 同じ人・同じページは 10 分に 1 回だけ。90 日で消す (新しい 100 ページより後ろで 30 日より古いものも)。匿名化で消す
CREATE TABLE wiki_page_visits (
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  page_id    uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  visited_at timestamptz NOT NULL,                          -- 最後に開いた時 (書いた時)
  visits     integer NOT NULL DEFAULT 1,                    -- 開いた回数 (10 分に 1 回まで)
  PRIMARY KEY (user_id, page_id)
);
CREATE INDEX wiki_page_visits_recent_idx ON wiki_page_visits (user_id, visited_at);
CREATE INDEX wiki_page_visits_page_idx ON wiki_page_visits (page_id, visited_at);   -- ページの情報の「直近 30 日の人数」
-- M224：ページの日ごと (UTC) の閲覧の回数。人の id を持たない (「直近 30 日の回数」)。visits を書いた時だけ +1。90 日で消す
CREATE TABLE wiki_page_view_days (
  page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  day     date NOT NULL,
  views   integer NOT NULL,
  PRIMARY KEY (page_id, day)
);
CREATE INDEX wiki_page_view_days_day_idx ON wiki_page_view_days (day);
-- M228 (移行 0147、docs/WIKI.md §34.19)：一人ひとりがフォローしているページ。作った (ページ・行・複製・テンプレート)・
-- コメントしたページは自動 (auto、U8。編集しただけではフォローしない)、⋯ の「フォロー」は manual。「フォローをやめる」で消す
-- (後でコメントすればまた auto)。読めなくなっても行は残し、読める間だけ「更新」(活動 page_update、プッシュなし) とコメントが届く。
-- 移行で、Taylis で作ったページ (版の kind = 'create'。取り込みは除く) の作成者とコメントを書いた人を auto で入れた (ボット・停止した人は除く)。
-- 匿名化で消す
CREATE TABLE wiki_follows (
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  page_id    uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  reason     varchar(8) NOT NULL CHECK (reason IN ('auto', 'manual')),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, page_id)
);
CREATE INDEX wiki_follows_page_idx ON wiki_follows (page_id);  -- 保存のときのフォロワー
-- M236 (移行 0149、docs/WIKI.md §34.25)：ページの公開リンク「リンクで公開」。トークン (`p.` + 32 バイトの base64url) は作成の応答に
-- だけ返し、SHA-256 だけを持つ。働くかは毎回決める：workspace_settings.wiki_links_enabled、取り消し・期限、ページが生きている
-- ページ (データベース・行・テンプレート・ゴミ箱でない)、作った人が有効な人で今フルアクセスを持つ。subtree は下のページのうち作った人が
-- フルアクセスを持つもの (途中もすべて) を見せる。匿名化で取り消し、ページの完全削除で消える
CREATE TABLE wiki_share_links (
  id            uuid PRIMARY KEY,
  page_id       uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  created_by    uuid NOT NULL REFERENCES users(id),
  token_hash    bytea NOT NULL UNIQUE,
  password_hash text,                              -- Argon2id、NULL はパスワードなし
  expires_at    timestamptz,                       -- NULL は期限なし (wiki_link_max_days が NULL のときだけ作れる)
  subtree       boolean NOT NULL DEFAULT false,     -- 子ページも含める
  note          varchar(80),                       -- 誰向けか
  revoked_at    timestamptz,
  revoked_by    uuid REFERENCES users(id),
  last_used_at  timestamptz,                       -- 公開側でページが読まれた最後
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX wiki_share_links_page_idx ON wiki_share_links (page_id) WHERE revoked_at IS NULL;
CREATE INDEX wiki_share_links_created_by_idx ON wiki_share_links (created_by);
-- M236：公開側の使われ方。180 日 (WIKI_SHARE_EVENTS_DAYS) で Docs の周期ジョブが消す。フルアクセスの人には IP の上位 2 つだけ
CREATE TABLE wiki_share_events (
  id         bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  link_id    uuid NOT NULL REFERENCES wiki_share_links(id) ON DELETE CASCADE,
  page_id    uuid,                                 -- 読まれたページ (子ページのこともある)
  kind       varchar(16) NOT NULL CHECK (kind IN ('open', 'password_failed', 'refused')),
  ip         inet,
  user_agent varchar(200),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX wiki_share_events_link_idx ON wiki_share_events (link_id, created_at);
CREATE INDEX wiki_share_events_created_idx ON wiki_share_events (created_at);
-- M241 (0153)：workspace_settings に ai_member_tasks_enabled (既定 true)。メンバーが AI の定期の仕事を作れるか (docs/AI.md §15.14)。
-- M236：workspace_settings に wiki_links_enabled (既定 true)・wiki_link_max_days (既定 90、NULL は期限なしを許す)・
-- wiki_link_password_required (既定 false)。ドライブの 3 つと同じ意味で別に持つ
-- M226 (移行 0146、docs/WIKI.md §34.11)：ページのコメント。スレッドの最初のコメント (id = thread_id) だけが位置と解決の印を持つ。
-- 位置は本文の外 (本文はコメントで変わらない)。head が変わるたびサーバが同じトランザクションで未解決のスレッドの位置を付け替える
CREATE TABLE wiki_comments (
  id          uuid PRIMARY KEY,
  page_id     uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  thread_id   uuid NOT NULL,                                -- スレッド (= 最初のコメントの id)
  author_id   uuid NOT NULL REFERENCES users(id),
  body        text NOT NULL,                                -- メッセージと同じ書き方 (<@id> のメンション)、4,000 字まで。消すと ''
  anchor      jsonb,                                        -- 最初のコメントだけ。NULL はページ全体。
                                                            -- {line_start, line_end, quote (500 字), prefix, suffix (64 字),
                                                            --  state: ok | orphaned, by: text | lines, rev_id (行がどの版のものか)}
  resolved_at timestamptz,                                  -- 最初のコメントだけ
  resolved_by uuid REFERENCES users(id) ON DELETE SET NULL,
  client_id   uuid NOT NULL,                                -- 再送で 2 つ作らない (書いた人ごと)。M227 の Notion の同期は
                                                            -- Notion のコメントの id の UUIDv5 (時刻は Notion のもの、import_refs)
  created_at  timestamptz NOT NULL DEFAULT now(),
  edited_at   timestamptz,
  deleted_at  timestamptz,                                  -- 生きたコメントが残る間は「削除されました」。全部消えたスレッドは無い扱い
  UNIQUE (author_id, client_id),
  CHECK (char_length(body) <= 4000),
  CHECK (id = thread_id OR (anchor IS NULL AND resolved_at IS NULL AND resolved_by IS NULL))
);
CREATE INDEX wiki_comments_thread_idx ON wiki_comments (page_id, thread_id, created_at);
CREATE INDEX wiki_comments_open_idx ON wiki_comments (page_id) WHERE id = thread_id AND resolved_at IS NULL;  -- 付け替える相手 (200 まで)
CREATE INDEX wiki_comments_author_idx ON wiki_comments (author_id);
-- M226：一人ひとりがそのページのコメントをどこまで読んだか (未読の点。全端末で同じ。前にだけ進む)
CREATE TABLE wiki_comment_reads (
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  read_at timestamptz NOT NULL,
  PRIMARY KEY (user_id, page_id)
);
CREATE SEQUENCE wiki_rows_seq;    -- wiki.rows.changed の seq
ALTER TABLE attachments ADD COLUMN page_id uuid REFERENCES wiki_pages(id) ON DELETE SET NULL;
```

- **判定**：`wiki_effective_grants` の、本人に当たる行（`workspace` と本人のグループの `group` は admin / member だけ、`user` は
  本人。ゲストとボットは名前を挙げた行だけ）の `max(level_rank)`。読めなければ 404 `page_not_found`。
- **書き換え**：作成・移動・権限の変更・復元・引き取り・完全削除は、`pg_advisory_xact_lock` 1 つの下で部分木を Python で根から
  計算し直し、同じトランザクションで消して入れ直す。`cli wiki-acl --verify` は全部を根から計算して表と比べる（`path` も）。
- **フィードの番号**：木のロックの中で `nextval('wiki_change_seq')` を 1 回取り、その変更で触ったページの `meta_seq`（見える人が
  変わりうるなら `vis_seq` も）に入れる。
- **ゴミ箱**：部分木ごと（`trash_root_id`）、30 日で完全削除（版・項目・リンク・通知は CASCADE、ファイルは deleted、`wiki_tombstones`
  に id と番号）。別に先にゴミ箱に入っていた子は、最上位に移して実効の項目を自前の項目に写す。
- **ファイル**：本文の `attachment:<uuid>` が指す保存した本人の pending のアップロードを bind（`attachments.page_id`、1 ページ 200 件
  まで）。読むのはページを読める人だけ。どの版も参照しなくなって 24 時間後に deleted。
- **カバー（M157）**：`cover_attachment_id` はそのページに付いた画像（png・jpeg・gif・webp）だけ。本人の pending のアップロードを
  渡せば、その場でページに bind する。本文に無くても、カバーである間は整理（上の 24 時間）で消さない。複製・テンプレートから作った
  ページには、カバーの写し（オブジェクトストアの中で複製）と位置・全幅・小さな文字・フォントが付く（ロックは付かない）。
- **閲覧の記録（M224）**：`wiki_page_visits` はその人の「最近」（`GET /wiki/recent`、今読める生きたページだけ）のため。ページの情報
  （`GET /wiki/pages/{id}/info`）は「最後の閲覧が 30 日以内の人の数」と `wiki_page_view_days` の回数だけを返し、**誰が読んだかは
  どの API にも出さない**。MCP の道具と AI の読み取りは数えない。
- **コメント（M226）**：書けるのはページを読める人すべて（ゲストは名前で共有されたページだけ）。直すのは書いた人、消すのは書いた人と
  full、解決・再開は edit 以上かスレッドを始めた人。位置は本文の外に持ち、head が変わるすべての所（保存・マージ・版の復元・
  テンプレート・Notion の取り込みと同期）で同じトランザクションの中で付け替える（`app/core/doctext/anchors.py`）。言葉が消えれば
  `orphaned`（消さない）。ゴミ箱のページのコメントは読めず、戻すと戻る。完全に消すと CASCADE。ロックしたページにも書ける。
- **ロック（M157）**：`locked` の間、本文・題名・アイコン・カバー・体裁・テンプレートの印・行の値・移動・ゴミ箱・版の復元は
  409 `wiki_page_locked`（ロック・解除は full、監査 `wiki.lock` / `wiki.unlock`）。データベースではスキーマ・ビュー・既定の
  テンプレートも。行はデータベースがロックされていても変えられる（行自身のロックは別）。

### calendar_events / calendar_event_alarms (カレンダー、M51、CALENDAR.md §2)

```sql
CREATE TABLE calendar_events (
  id              uuid PRIMARY KEY,                          -- UUIDv7
  channel_id      uuid REFERENCES channels(id),              -- NULL = 自分用 (owner_id の人だけ)。公開・非公開チャンネルだけ (DM は不可)
  owner_id        uuid NOT NULL REFERENCES users(id),        -- 作った人
  title           text NOT NULL,                             -- 1〜200 文字
  all_day         boolean NOT NULL,
  starts_at       timestamptz,                               -- 時刻の予定: [starts_at, ends_at)、最長 14 日
  ends_at         timestamptz,
  start_date      date,                                      -- 終日の予定: start_date..end_date (end を含む)、最長 60 日
  end_date        date,
  location        text,                                      -- ≤ 200
  description     text,                                      -- ≤ 4000 (Markdown)
  client_event_id uuid,                                      -- POST の冪等キー (再送は同じ予定を返す)
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  deleted_at      timestamptz,                               -- 論理削除 (calendar.event.deleted で端末に伝える)
  CHECK (char_length(title) BETWEEN 1 AND 200),
  CHECK (location IS NULL OR char_length(location) <= 200),
  CHECK (description IS NULL OR char_length(description) <= 4000),
  CHECK ((all_day AND starts_at IS NULL AND ends_at IS NULL AND start_date IS NOT NULL AND end_date IS NOT NULL
          AND end_date >= start_date AND end_date - start_date < 60)
      OR (NOT all_day AND start_date IS NULL AND end_date IS NULL AND starts_at IS NOT NULL AND ends_at IS NOT NULL
          AND ends_at > starts_at AND ends_at - starts_at <= interval '14 days'))
);
CREATE INDEX calendar_events_channel_idx      ON calendar_events (channel_id, starts_at)  WHERE channel_id IS NOT NULL AND NOT all_day AND deleted_at IS NULL;
CREATE INDEX calendar_events_personal_idx     ON calendar_events (owner_id, starts_at)    WHERE channel_id IS NULL AND NOT all_day AND deleted_at IS NULL;
CREATE INDEX calendar_events_channel_day_idx  ON calendar_events (channel_id, start_date) WHERE channel_id IS NOT NULL AND all_day AND deleted_at IS NULL;
CREATE INDEX calendar_events_personal_day_idx ON calendar_events (owner_id, start_date)   WHERE channel_id IS NULL AND all_day AND deleted_at IS NULL;
CREATE UNIQUE INDEX calendar_events_client_uniq ON calendar_events (owner_id, client_event_id) WHERE client_event_id IS NOT NULL;

CREATE TABLE calendar_event_alarms (
  event_id        uuid NOT NULL REFERENCES calendar_events(id) ON DELETE CASCADE,
  user_id         uuid NOT NULL REFERENCES users(id),        -- 通知を受ける人 (共有の予定でも、付けた人だけ)
  minutes_before  integer NOT NULL,                          -- 0/5/10/15/30/60/1440。終日は 1440 (前日 8:00) か -480 (当日 8:00)
  tz              varchar(64) NOT NULL,                      -- 付けた端末の IANA ゾーン (終日の 8:00 と、通知文の時刻を読む)
  fire_at         timestamptz NOT NULL,                      -- 計算した送る時刻
  status          varchar(16) NOT NULL DEFAULT 'pending',    -- pending → fired、または cancelled
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (event_id, user_id),
  CHECK (minutes_before IN (0, 5, 10, 15, 30, 60, 1440, -480)),
  CHECK (status IN ('pending', 'fired', 'cancelled'))
);
CREATE INDEX calendar_event_alarms_due_idx  ON calendar_event_alarms (fire_at) WHERE status = 'pending';
CREATE INDEX calendar_event_alarms_user_idx ON calendar_event_alarms (user_id) WHERE status = 'pending';

-- M68 (移行 0063、CALENDAR.md §10): 繰り返し、この予定だけの変更、iCal の購読 URL
ALTER TABLE calendar_events
  ADD COLUMN rrule      text,                                -- 正規化した RRULE の一部 (NULL = 単発)
  ADD COLUMN tz         varchar(64),                         -- 繰り返しの壁時計のゾーン
  ADD COLUMN series_end timestamptz,                         -- 最後の回の終わりの上限 (NULL = 終わりなし)。期間の検索で親を絞る
  ADD CONSTRAINT rrule_tz CHECK (rrule IS NULL OR tz IS NOT NULL);
CREATE INDEX calendar_events_recurring_idx ON calendar_events (owner_id, channel_id) WHERE rrule IS NOT NULL AND deleted_at IS NULL;

CREATE TABLE calendar_event_overrides (
  series_id        uuid NOT NULL REFERENCES calendar_events(id) ON DELETE CASCADE,
  occurrence_start varchar(32) NOT NULL,                     -- 回の元の開始: '2030-01-10T05:00:00Z' / 終日 '2030-01-10'
  cancelled        boolean NOT NULL DEFAULT false,           -- この回は無い (iCal の EXDATE)
  changed          varchar(16)[] NOT NULL DEFAULT '{}',      -- title / time / location / description
  title text, location text, description text,               -- changed にあるときの値
  all_day boolean, starts_at timestamptz, ends_at timestamptz, start_date date, end_date date,  -- time のときの日時
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (series_id, occurrence_start)
  -- CHECK: 長さは calendar_events と同じ。日時は全部 NULL か calendar_events と同じ形
);

ALTER TABLE calendar_event_alarms ADD COLUMN occurrence_start varchar(32);  -- 繰り返しでどの回の fire_at か (NULL: 単発か目覚まし)

CREATE TABLE calendar_feeds (
  id           uuid PRIMARY KEY,
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash   bytea NOT NULL UNIQUE,                        -- トークン (32 バイトの乱数) の SHA-256。トークンは保存しない
  scope        varchar(16) NOT NULL CHECK (scope IN ('all', 'personal')),
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_used_at timestamptz                                   -- 1 時間に 1 回だけ書く
);
CREATE INDEX calendar_feeds_user_idx ON calendar_feeds (user_id);
```

- **繰り返し** (M68): 単発の索引と検索は `rrule IS NULL` の行だけ。繰り返しの親は、期間に始まりが来ていて `series_end` が期間の前に
  終わっていないものと、動かした回 (`calendar_event_overrides` の日時) が期間に重なるものを読み、サーバが期間の中で展開する。

- **期間の読み出し** (`GET /calendar/events`): 時刻の予定は `starts_at < to AND ends_at > from`、終日は `from` の日付と `to` の
  直前の日付 (どちらも渡された offset で読む) に重なるもの。予定の長さに上限があるので、開始の下限 (`from - 14 日` / `first - 59 日`)
  を付けて索引の範囲で読む。1 回 1000 件まで。
- **通知の時刻**: 時刻の予定は `starts_at - minutes_before`。終日は `tz` の 8:00 (1440 は前日、-480 は当日)。予定の時刻が変わると
  全員の分を計算し直し (終日 ↔ 時刻の切り替えでは 1440 はそのまま、ほかは -480 / 60 に置き換える)、時刻が過ぎていれば cancelled
  (送らない)。予定を消すと pending は cancelled。チャンネルから抜けると、その人の通知の行を消す (outbox の channel.member_removed を
  受ける CalendarLeaveHandler)。worker は送る直前にも、予定が残っているか・まだ見られるか・終わっていないかを確かめる。
- 予定はチャンネルの seq を使わない (メッセージの同期規則に影響しない)。

### tasks / task_assignees / task_due_alarms (タスクとカンバン、M55、TASKS.md §1)

```sql
CREATE TABLE tasks (
  id                 uuid PRIMARY KEY,                       -- UUIDv7
  channel_id         uuid REFERENCES channels(id),           -- NULL = 自分用 (owner_id の人だけ)。公開・非公開チャンネルだけ (DM は不可)
  owner_id           uuid NOT NULL REFERENCES users(id),     -- 作った人
  title              text NOT NULL,                          -- 1〜200 文字 (空白は 1 つにまとめる)
  notes              text,                                   -- ≤ 4000 (Markdown)
  status             varchar(8) NOT NULL DEFAULT 'todo',     -- 列: todo / doing / done
  kind               varchar(8) NOT NULL DEFAULT 'task',     -- task / review (L9、0056) / deadline (M85 締切、0070。DEADLINES.md)
  position           double precision NOT NULL,              -- 列の中の並び (小さいほど上)
  due_on             date,                                   -- 期限の日。時刻付きなら due_at の due_tz での日付
  due_at             timestamptz,                            -- M81: 時刻付きの期限 (分まで)。NULL = 日付だけ (0069)
  due_tz             varchar(64),                            -- M81: due_at の壁時計のゾーン (due_at と一緒)
  subtasks           jsonb NOT NULL DEFAULT '[]',            -- M81: サブタスク [{id, title, done}] の並び (50 個まで)
  rrule              text,                                   -- M81: 繰り返し (CALENDAR.md §10.1 の RRULE の一部、正規化)。due_on が要る
  next_task_id       uuid,                                   -- M81: 完了で作った次の回 (冪等の印)
  column_id          uuid REFERENCES task_columns(id) ON DELETE SET NULL,  -- M81: 足した列。NULL = status の組み込みの列
  notice_days        smallint[],                             -- M85: 締切の事前の通知 (何日前、大きい順、0〜60 を 6 個まで)。締切だけ
  notice_tz          varchar(64),                            -- M85: 通知の 9:00 を読むゾーン (時刻付きなら due_tz)。締切だけ
  source_message_id  uuid REFERENCES messages(id) ON DELETE SET NULL,  -- メッセージから作ったとき
  source_channel_id  uuid,                                   -- そのメッセージのチャンネル
  source_excerpt     text,                                   -- 作った時の 1 行の抜粋 (DM の一覧・通知と同じ規則、140 文字)
  source_canvas_id   uuid REFERENCES canvases(id) ON DELETE SET NULL,  -- M72: キャンバスのチェックリストの行から作ったとき (0065)
  source_canvas_excerpt text,                                -- M72: その行の文 (1 行、200 文字)。作った時の写し (一方向のリンク)
  completed_at       timestamptz,                            -- done の間だけ入る
  completed_by       uuid REFERENCES users(id),
  client_task_id     varchar(64),                            -- POST の冪等キー (作った人ごとに一意)
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  deleted_at         timestamptz,                            -- 論理削除 (task.deleted で端末に伝える)
  CHECK (char_length(title) BETWEEN 1 AND 200),
  CHECK (notes IS NULL OR char_length(notes) <= 4000),
  CHECK (status IN ('todo', 'doing', 'done')),
  CHECK ((status = 'done') = (completed_at IS NOT NULL)),
  CHECK ((due_at IS NULL) = (due_tz IS NULL)),               -- M81
  CHECK (due_at IS NULL OR due_on IS NOT NULL),
  CHECK (rrule IS NULL OR due_on IS NOT NULL),
  CHECK (kind IN ('task', 'review', 'deadline')),
  CHECK ((kind = 'deadline') = (notice_days IS NOT NULL)),  -- M85
  CHECK ((notice_days IS NULL) = (notice_tz IS NULL)),
  CHECK (kind <> 'deadline' OR (channel_id IS NOT NULL AND due_on IS NOT NULL))
);
CREATE INDEX tasks_column_idx ON tasks (column_id) WHERE column_id IS NOT NULL;  -- M81
CREATE INDEX tasks_deadline_idx ON tasks (channel_id, due_on) WHERE kind = 'deadline' AND deleted_at IS NULL;  -- M85 「締切」

-- M85 (DEADLINES.md §3): a deadline's advance notices, one row per planned time. The key holds the time: moving the
-- deadline plans new rows (posted again for the new date), a time already posted is never posted twice.
CREATE TABLE task_deadline_notices (
  task_id      uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  days_before  smallint NOT NULL,                           -- 7 / 3 / 1 / 0 …
  fire_at      timestamptz NOT NULL,                        -- その日の 9:00 (notice_tz)
  status       varchar(16) NOT NULL DEFAULT 'pending',      -- pending → fired (投稿した)、または cancelled
  message_id   uuid REFERENCES messages(id) ON DELETE SET NULL,  -- ボットが投稿したメッセージ
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (task_id, days_before, fire_at),
  CHECK (status IN ('pending', 'fired', 'cancelled'))
);
CREATE INDEX task_deadline_notices_due_idx ON task_deadline_notices (fire_at) WHERE status = 'pending';

-- M85: bot accounts the server posts as by itself (key "deadlines": 「締切」, made the first time it is needed;
-- also "actions", "moderation" and "calendar": 「予定」, the new channel events' line, CALENDAR.md §11).
CREATE TABLE system_bots (
  key         varchar(32) PRIMARY KEY,
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at  timestamptz NOT NULL DEFAULT now()
);

-- M81 (TASKS.md §11.2): a channel board's columns. The three built-in ones (builtin, one per status) have ids
-- uuid5(namespace, "<channel_id>:<status>") and get rows the first time the layout changes.
CREATE TABLE task_columns (
  id          uuid PRIMARY KEY,
  channel_id  uuid NOT NULL REFERENCES channels(id),
  name        text NOT NULL,                                -- 1〜50
  status      varchar(8) NOT NULL,                          -- その列のカードの状態 (done = 完了)
  builtin     boolean NOT NULL DEFAULT false,
  position    double precision NOT NULL,                    -- 左からの並び
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  CHECK (char_length(name) BETWEEN 1 AND 50),
  CHECK (status IN ('todo', 'doing', 'done'))
);
CREATE INDEX task_columns_board_idx ON task_columns (channel_id, position);
CREATE UNIQUE INDEX task_columns_builtin_uniq ON task_columns (channel_id, status) WHERE builtin;
CREATE INDEX tasks_board_idx    ON tasks (channel_id, status, position) WHERE channel_id IS NOT NULL AND deleted_at IS NULL;
CREATE INDEX tasks_personal_idx ON tasks (owner_id, status, position)   WHERE channel_id IS NULL AND deleted_at IS NULL;
CREATE INDEX tasks_source_canvas_idx ON tasks (source_canvas_id) WHERE source_canvas_id IS NOT NULL;  -- M72: 完全削除の SET NULL 用
CREATE INDEX tasks_due_idx      ON tasks (due_on) WHERE due_on IS NOT NULL AND deleted_at IS NULL;
CREATE UNIQUE INDEX tasks_client_uniq ON tasks (owner_id, client_task_id) WHERE client_task_id IS NOT NULL;

CREATE TABLE task_assignees (
  task_id     uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  user_id     uuid NOT NULL REFERENCES users(id),           -- そのチャンネルのメンバーだけ。自分用のタスクには付けない
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (task_id, user_id)
);
CREATE INDEX task_assignees_user_idx ON task_assignees (user_id);

CREATE TABLE task_due_alarms (
  task_id     uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  user_id     uuid NOT NULL REFERENCES users(id),           -- 知らせる人 (担当者。自分用は持ち主)
  tz          varchar(64) NOT NULL,                         -- 8:00 を読むゾーン
  fire_at     timestamptz NOT NULL,                         -- due_on の 8:00 (tz)。M81: 時刻付きなら due_at
  status      varchar(16) NOT NULL DEFAULT 'pending',       -- pending → fired、または cancelled
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (task_id, user_id),
  CHECK (status IN ('pending', 'fired', 'cancelled'))
);
CREATE INDEX task_due_alarms_due_idx ON task_due_alarms (fire_at) WHERE status = 'pending';
```

- **並び**: 新しいカードと、位置を指定しない移動は todo / doing の一番下、done の一番上 (端から 1024 離す)。位置を指定した移動は
  前後のカードの真ん中。間が 1e-6 より狭いときは、その列を 1024 おきに振り直してから入れる (振り直したカードにも task.updated)。
  同じ位置になったら id 順。
- **期限の通知**: 知らせる人 (未完了で期限のあるタスクの担当者、自分用は持ち主) ごとに 1 行。期限・担当・状態・削除のたびに行を
  合わせる: 外れた人と done は cancelled、時刻 (`due_on` の 8:00) が変わった行は計算し直し (過ぎていれば cancelled)、done から
  戻せば pending に戻す。時刻の変わらない fired の行はそのまま (同じ通知を 2 度送らない)。tz は、変更した本人の行なら端末の
  `tz`、ほかの人はおやすみ時間のゾーン、無ければ Asia/Tokyo (作った後は行に残す)。チャンネルから抜けた人は担当から外し、通知を
  cancelled にする (outbox の channel.member_removed を受ける TaskLeaveHandler)。
- タスクはチャンネルの seq を使わない。

### ai_agents / ai_runs (AI のボットと要約、M65、docs/AI.md)

```sql
CREATE TABLE ai_agents (
  id            uuid PRIMARY KEY,
  bot_user_id   uuid NOT NULL UNIQUE REFERENCES users(id),   -- role = bot
  name          varchar(80) NOT NULL,                        -- users.display_name と同じ
  character     text NOT NULL DEFAULT '',                    -- ≤ 4000 字。システムプロンプトに入れる
  model         varchar(32) NOT NULL,                        -- claude-opus-5-5 / claude-sonnet-5-5 / claude-haiku-4-5
  effort        varchar(8) NOT NULL DEFAULT 'medium',        -- low / medium / high
  allow_private boolean NOT NULL DEFAULT false,              -- 非公開チャンネルと DM に入れるか
  enabled       boolean NOT NULL DEFAULT true,
  created_by    uuid REFERENCES users(id),
  created_at, updated_at timestamptz NOT NULL, deleted_at timestamptz
);

CREATE TABLE ai_runs (
  id uuid PRIMARY KEY, kind varchar(16) NOT NULL,            -- mention / summary
  status varchar(16) NOT NULL DEFAULT 'pending',             -- pending / running / done / failed
  agent_id uuid REFERENCES ai_agents(id), requester_id uuid NOT NULL REFERENCES users(id),
  channel_id uuid NOT NULL REFERENCES channels(id),
  thread_id uuid REFERENCES messages(id),                    -- 返事を書くスレッド / 要約したスレッド
  source_message_id uuid REFERENCES messages(id),            -- メンションのメッセージ
  scope varchar(16), days smallint,                          -- 要約の範囲
  input text,                                                -- 送った本文。90 日で NULL
  output text, error text, omitted_count int NOT NULL DEFAULT 0,
  attempts smallint NOT NULL DEFAULT 0, next_attempt_at timestamptz, locked_until timestamptz,
  input_tokens, output_tokens, cache_read_tokens, cache_write_tokens int NOT NULL DEFAULT 0,
  cost_usd numeric(12, 6) NOT NULL DEFAULT 0, model varchar(64),
  created_at timestamptz NOT NULL, started_at timestamptz, finished_at timestamptz
);
CREATE UNIQUE INDEX ai_runs_source_uniq ON ai_runs (kind, source_message_id) WHERE source_message_id IS NOT NULL;
CREATE INDEX ai_runs_open_idx      ON ai_runs (created_at) WHERE status IN ('pending', 'running');
CREATE INDEX ai_runs_created_idx   ON ai_runs (created_at);                      -- 月の合計
CREATE INDEX ai_runs_requester_idx ON ai_runs (requester_id, created_at DESC);   -- 人ごとの回数・一覧
CREATE INDEX ai_runs_input_idx     ON ai_runs (created_at) WHERE input IS NOT NULL;
```

- run は送る本文 (`input`) を作ってから入れる (要約は頼んだ時点で本人が読めるメッセージ、メンションはその時点の会話)。worker は
  `pending` (と `next_attempt_at` を過ぎたもの) と、リースの切れた `running` を拾う。
- ボットの削除は論理削除 (ボットのユーザーは無効化、投稿はそのまま)。ai_runs はチャンネルの seq を使わない。
- （M196、移行 0136）`ai_runs.kind` に `paper_digest`（定期の仕事のモデルの呼び出し。`requester_id` はボットのユーザー、
  `input` は保存しない）。AI の worker はこの種類を拾わない（タスクのループが自分で呼ぶ）。
- （M202、移行 0138）`ai_runs.doc_sources`（jsonb）：「AI に聞く」で送ったページとドライブのファイル（`[{n, kind, title, path,
  page_id, file_id, location_id, page_number, updated_at, excerpt, private}]`、番号はメッセージの `sources` の続き）。`private` は
  送った時点でゲスト以外の全員が読めなかったか（API には出さない。docs/AI.md §17.5）。
- （M208、移行 0140）`ai_runs.kind` に `minutes`（録音の議事録。`thread_id` は文字起こしのメッセージ、返事はボットがその
  スレッドに投稿する。`source_message_id` は使わない）と `ai_runs.attachment_id uuid REFERENCES attachments(id) ON DELETE
  SET NULL`（読んだ `.md` / `.txt`）、`CREATE INDEX ai_runs_attachment_idx ON ai_runs (attachment_id) WHERE attachment_id IS
  NOT NULL`（添付の GC が行を消すとき）。docs/RECORDING.md §4。

### ai_tasks / ai_task_runs / ai_task_items（AI のボットの定期の仕事、M196、docs/AI.md §15）

```sql
CREATE TABLE ai_tasks (
  id uuid PRIMARY KEY,
  agent_id uuid NOT NULL REFERENCES ai_agents(id) ON DELETE CASCADE,
  kind varchar(16) NOT NULL,                       -- paper_digest / job（M252 (0158)：AI の仕事、AI.md §18。instructions が頼む文）
  name varchar(80) NOT NULL,
  channel_id uuid NOT NULL REFERENCES channels(id) ON DELETE CASCADE,   -- 投稿先
  instructions text NOT NULL DEFAULT '',           -- 研究室の関心（≤ 4000 字）。モデルに送る
  keywords jsonb NOT NULL DEFAULT '[]',            -- 検索の語（10 個まで）
  schedule jsonb NOT NULL,                         -- {"kind": "daily", "time"} / {"kind": "weekly", "weekdays", "time"}（job は "once" {"at"} と "monthly" {"day", "time"} も）
  tz varchar(64) NOT NULL,
  max_items smallint NOT NULL DEFAULT 5,           -- 1〜10
  sources jsonb NOT NULL,                          -- {arxiv, openalex, crossref, pubmed, jstage, web_search}
  arxiv_categories jsonb NOT NULL DEFAULT '[]',
  venues jsonb NOT NULL DEFAULT '[]',              -- 注目の雑誌・会議 [{name, issn, openalex_id}]
  feeds jsonb NOT NULL DEFAULT '[]',               -- 雑誌のフィード [{url, name}]
  language varchar(8) NOT NULL DEFAULT 'ja',       -- ja / en / zh-Hans
  post_when_empty boolean NOT NULL DEFAULT false,
  enabled boolean NOT NULL DEFAULT true,
  next_run_at timestamptz NOT NULL, last_run_at timestamptz,
  last_status varchar(16), last_error text, last_run_id uuid,   -- posted / empty / failed（試しの回は数えない）
  covered_until timestamptz,                       -- 前の成功した回が見た期間の終わり
  created_by uuid REFERENCES users(id) ON DELETE SET NULL,
  owner_id uuid REFERENCES users(id) ON DELETE CASCADE,  -- M241 (0153)：チャンネルの画面から作った人。NULL = 管理画面の管理者の仕事
  database_id uuid REFERENCES wiki_pages(id) ON DELETE SET NULL,  -- M248 (0156)：投稿した論文も足すデータベース（AI.md §15.15）
  post_to_channel boolean NOT NULL DEFAULT true,  -- M250 (0157)：false = 投稿せず、データベースにだけ足す（AI.md §15.16）
  can_write boolean NOT NULL DEFAULT false,       -- M252 (0158)：job がタスク・予定・リマインダーを作ってよいか（AI.md §18.3）
  created_at, updated_at timestamptz NOT NULL
);
CREATE INDEX ai_tasks_due_idx ON ai_tasks (next_run_at) WHERE enabled;
CREATE INDEX ai_tasks_agent_idx ON ai_tasks (agent_id);
CREATE INDEX ai_tasks_channel_idx ON ai_tasks (channel_id);           -- M241：チャンネルの一覧
CREATE INDEX ai_tasks_owner_idx ON ai_tasks (owner_id) WHERE owner_id IS NOT NULL;  -- M241：1 人 3 件

CREATE TABLE ai_task_runs (
  id uuid PRIMARY KEY,
  task_id uuid NOT NULL REFERENCES ai_tasks(id) ON DELETE CASCADE,
  trigger varchar(16) NOT NULL,                    -- schedule / manual（今すぐ投稿）/ preview（今すぐ試す）
  slot timestamptz NOT NULL,                       -- 予定の時刻（手で頼んだ回は頼んだ時刻）
  status varchar(16) NOT NULL DEFAULT 'pending',   -- pending / running / posted / empty / preview / failed
  requested_by uuid REFERENCES users(id) ON DELETE SET NULL,
  attempts smallint NOT NULL DEFAULT 0, next_attempt_at timestamptz, locked_until timestamptz,
  ai_run_id uuid REFERENCES ai_runs(id) ON DELETE SET NULL,
  since timestamptz, until timestamptz,            -- 見た期間
  candidates jsonb,                                -- 実行中だけ（やり直しで取り直さない）。終わると NULL
  candidate_count int NOT NULL DEFAULT 0, source_counts jsonb, picked_count int NOT NULL DEFAULT 0,
  body text, picks jsonb,                          -- 投稿する本文 / 試しの「投稿される内容」と覚える論文。終わって 1 日で NULL
  message_id uuid REFERENCES messages(id) ON DELETE SET NULL,
  error text, created_at timestamptz NOT NULL, started_at timestamptz, finished_at timestamptz,
  database_state varchar(16),                     -- M248 (0156)：pending / done / failed（データベースに足す行）
  database_rows jsonb,                            -- M248：足す行（書き終えたら NULL、J-STAGE は入れない）
  database_added int, database_merged int, database_error text, -- M248：作った行・チャンネルを足した既存の行・理由
  actions jsonb,                                  -- M252 (0158)：job の回が作ったもの [{tool, kind, title, when, link, dry_run, error}]。1 日で NULL
  tool_calls int NOT NULL DEFAULT 0               -- M252：job の回が使った道具の数
);
CREATE UNIQUE INDEX ai_task_runs_slot_uniq ON ai_task_runs (task_id, slot) WHERE trigger = 'schedule';  -- 1 つの予定に 1 回
CREATE INDEX ai_task_runs_open_idx ON ai_task_runs (created_at) WHERE status IN ('pending', 'running');
CREATE INDEX ai_task_runs_task_idx ON ai_task_runs (task_id, created_at DESC);
CREATE INDEX ai_task_runs_database_pending_idx ON ai_task_runs (finished_at) WHERE database_state = 'pending';  -- M248

CREATE TABLE ai_task_items (
  id uuid PRIMARY KEY,
  task_id uuid NOT NULL REFERENCES ai_tasks(id) ON DELETE CASCADE,
  key varchar(300) NOT NULL,                       -- 最初の ID（doi:… / arxiv:… / pmid:… / title:<hash>）
  keys jsonb NOT NULL,                             -- すべての ID（どれかが同じ候補は二度と出さない）
  source varchar(16) NOT NULL,                     -- arxiv / openalex / crossref / pubmed / jstage / feed / web
  title text, url text,                            -- J-STAGE のものは NULL（規約：24 時間以上保存しない）
  message_id uuid REFERENCES messages(id) ON DELETE SET NULL,
  posted_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX ai_task_items_key_uniq ON ai_task_items (task_id, key);
```

- M252（移行 0158）：`job` の行は `owner_id` が必ずある（CHECK `kind <> 'job' OR owner_id IS NOT NULL`）。`channel_id` は届け先
  （自分あては作った人とボットの DM）。1 回だけの `job` は run を入れたときに `enabled` を false にする。`ai_runs.kind` に
  `job`（`requester_id` は作った人）。
- scheduled ループがタスクの行をロックして予定の run を入れ、同じトランザクションで `next_run_at` を進める（止まっていた間の
  予定は 1 回）。`ai-tasks` ループが run をリース付きで実行し、投稿・`ai_task_items`・run の終わりを 1 つのトランザクションで
  書く。投稿の `client_msg_id` はタスクと予定から作る（UUIDv5）。

### provider_keys（管理画面で入れた API キー、M197、docs/AI.md §16、移行 0137）

```sql
CREATE TABLE provider_keys (
  provider varchar(16) PRIMARY KEY,                -- anthropic / openai / openalex / ncbi / notion（M212）
  ciphertext bytea NOT NULL,                       -- AES-256-GCM（タグ付き）。鍵は SECRET_KEY から HKDF-SHA256、AAD は provider
  nonce bytea NOT NULL,                            -- 12 バイト。保存のたびに新しい乱数
  key_hint varchar(4) NOT NULL,                    -- 最後の 4 文字（平文で残すのはこれだけ）
  set_by uuid REFERENCES users(id) ON DELETE SET NULL,
  set_at timestamptz NOT NULL DEFAULT now(),
  last_checked_at timestamptz, last_check_ok boolean,
  last_check_error varchar(32),                    -- invalid_key / forbidden / rate_limited / server_error / timeout / network / http_<状態>
  CONSTRAINT ck_provider_keys_provider_values CHECK (provider IN ('anthropic', 'openai', 'openalex', 'ncbi', 'notion')),
  CONSTRAINT ck_provider_keys_nonce_length CHECK (octet_length(nonce) = 12)
);
```

- 読むのは `ProviderKeys`（解決。空でない秘密ファイルが優先、60 秒覚えて変更で消す）と管理の API だけ。キーはどの応答にも
  出さない。復号できない行（`SECRET_KEY` が違う）は「読めない」で、キーは無いのと同じ。
- 置き換えると確かめの結果（`last_*`）は空になる。消すと行ごと消える。バックアップ（`pg_dump`）には暗号文のまま入り、読めるのは
  同じ `SECRET_KEY` のサーバだけ。
- M212（移行 0141）：`notion` を足した（Notion のインテグレーションのトークン。docs/NOTION_SYNC.md N4）。戻すと Notion の行は消える。

### notion_sync・notion_sync_runs（Notion からの同期、M212、docs/NOTION_SYNC.md、移行 0141）

```sql
CREATE TABLE notion_sync (                         -- 1 行だけ。無ければ既定（毎日 04:00・最上位・全員が編集）
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  parent_page_id uuid REFERENCES wiki_pages(id) ON DELETE SET NULL,   -- Notion の最上位のページを置くページ（NULL：最上位）
  root_access varchar(16) NOT NULL DEFAULT 'workspace-edit',          -- workspace-edit / workspace-view / private
  schedule_kind varchar(8) NOT NULL DEFAULT 'daily',                  -- daily / hourly / off
  schedule_time varchar(5) DEFAULT '04:00',                           -- daily の HH:MM（tz の時刻）
  tz varchar(64) NOT NULL DEFAULT 'Asia/Tokyo',                       -- ワークスペースの時間帯の設定が無いので固定
  next_run_at timestamptz,                                            -- 次の予定（off は NULL）
  workspace_name varchar(200), shared_count integer, shared_more boolean NOT NULL DEFAULT false,
  checked_at timestamptz,                                             -- トークンの確かめ（か最後の回）が読んだもの
  failures integer NOT NULL DEFAULT 0,                                -- 続けて失敗した回数（3 で管理者へ知らせる）
  actor_id uuid REFERENCES users(id) ON DELETE SET NULL,              -- 設定を最後に保存した管理者（予定の回の作者）
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE notion_sync_runs (
  id uuid PRIMARY KEY,
  trigger varchar(8) NOT NULL CHECK (trigger IN ('schedule', 'manual')),
  status varchar(8) NOT NULL CHECK (status IN ('running', 'done', 'failed')),
  requested_by uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz,
  locked_until timestamptz,                         -- リース（running で NULL は待ち。期限切れはプロセスが止まった）
  attempts integer NOT NULL DEFAULT 0,
  added / updated / skipped_edited / deleted_in_notion / failed integer NOT NULL DEFAULT 0,
  incomplete boolean NOT NULL DEFAULT false,        -- 30 分で打ち切った（続きは次の回）
  items jsonb NOT NULL DEFAULT '[]',                -- [{kind, title, notion_id, page_id, result, reason}]（1,000 件まで）
  error varchar(64)                                 -- notion_unauthorized などの短い符号（Notion の文は入れない）
);
CREATE UNIQUE INDEX notion_sync_runs_one_running ON notion_sync_runs (status) WHERE status = 'running';  -- 同時に 1 つ
CREATE INDEX notion_sync_runs_created_idx ON notion_sync_runs (created_at DESC);
```

- 回が終わるたびに最近 20 回を残して古いものを消す。トークンそのものは `provider_keys`（暗号化）にあり、ここには無い。
- 戻すと 2 つの表は消える（同期で作ったページはそのまま残る）。

### drafts (端末間で共有する下書き、M15d)

```sql
CREATE TABLE drafts (
  id          uuid PRIMARY KEY,
  user_id     uuid NOT NULL REFERENCES users(id),
  channel_id  uuid NOT NULL REFERENCES channels(id),
  parent_id   uuid REFERENCES messages(id) ON DELETE CASCADE,  -- スレッドの入力欄なら親。会話の入力欄は NULL
  body        text NOT NULL,                                   -- 空にはしない (空になったら行を消す)
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX drafts_user_composer_uniq ON drafts (user_id, channel_id, parent_id) NULLS NOT DISTINCT;
```

- 個人データ (channel seq なし)。入力欄 1 つにつき 1 行、1 人 500 件まで。本文だけを共有し、添付は端末に残す。
- 抜けた会話の行は残るが、一覧 (`GET /drafts` と bootstrap) には参加中の会話の分だけを出す。
- 保存 / 削除は `draft.updated` (audience=user) で自分の全端末へ。競合の扱いはクライアント側 (SYNC_PROTOCOL.md §8)。

### notification_preferences (チャンネルごとの通知設定)

```sql
CREATE TABLE notification_preferences (
  user_id      uuid NOT NULL REFERENCES users(id),
  channel_id   uuid NOT NULL REFERENCES channels(id),
  level        text,                             -- 'all' | 'mentions' | 'none'。NULL = 本人の全体設定 (M35)
  muted_until  timestamptz,                      -- 一時ミュート
  muted        boolean NOT NULL DEFAULT false,   -- M35 解除するまでミュート
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, channel_id)
);
```

行が無い、または `level` が NULL なら本人の全体設定 `users.notification_default` に従う (M35。解決の規則は
PUSH_NOTIFICATIONS.md §4)。M35 の移行で、種別の旧既定と同じ `level` (dm / group_dm の `all`、public / private の
`mentions`) は NULL にした (全体設定の初期値 `mentions` と結果は同じ)。API の `level` は解決後の値を返し、
`follows_default` が全体設定に従っているかを、`muted` が解除するまでのミュートかを表す。

### messages

```sql
CREATE TABLE messages (
  id                  uuid PRIMARY KEY,                    -- UUIDv7 (サーバ生成)
  channel_id          uuid NOT NULL REFERENCES channels(id),
  sender_id           uuid REFERENCES users(id),           -- system メッセージ (M88) は操作した人
  parent_id           uuid REFERENCES messages(id),        -- スレッド返信。1 段のみ (返信の返信は不可)
  also_in_channel     boolean NOT NULL DEFAULT false,      -- M15c: 返信をチャンネルのタイムラインにも出す。parent_id 必須 (CHECK)
  seq                 bigint NOT NULL,                     -- 作成時に採番 (チャンネル内シーケンス)
  updated_seq         bigint NOT NULL,                     -- 最終変更時の seq。作成時は seq と同じ
  client_msg_id       uuid,                                -- クライアント生成 idempotency key
  type                text NOT NULL DEFAULT 'user',        -- 'user' | 'system'
  body                text NOT NULL DEFAULT '',            -- 最大 20,000 文字。削除時は ''
  mentioned_user_ids  uuid[] NOT NULL DEFAULT '{}',        -- 本文の <@uuid> とグループ (<@group:…>) のメンバー
  keyword_user_ids    uuid[] NOT NULL DEFAULT '{}',        -- 通知キーワード (M12g) が本文に含まれるメンバー。クライアントに送らない (0035)
  mention_all         boolean NOT NULL DEFAULT false,      -- <!channel> / <!here>
  reply_count         integer NOT NULL DEFAULT 0,          -- スレッド親のみ
  last_reply_at       timestamptz,
  reply_user_ids      uuid[] NOT NULL DEFAULT '{}',        -- スレッド親のみ。返信した人 (削除されていない返信の送信者、最近の返信順、重複なし、最大 5)。C3 (0049)
  created_at          timestamptz NOT NULL DEFAULT now(),  -- サーバ時刻
  edited_at           timestamptz,
  deleted_at          timestamptz,                         -- トゥームストーン
  pinned_at           timestamptz,                         -- M11c: ピン留め (メンバーなら誰でも)。外すと NULL
  pinned_by           uuid REFERENCES users(id),
  system_event        jsonb,                               -- M88: type = 'system' の中身 {kind, actor_id, user_ids} (0071)。人の投稿は NULL
  workflow_id         uuid REFERENCES workflows(id),       -- M94: ワークフローのフォームから投稿した (0075)。ほかは NULL
  workflow_name       varchar(40),                         -- M94: その時のワークフローの名前 (MessageOut.workflow = {id, name})
  call_url            text,                                -- M117 (0091): 通話を始めたメッセージの会議の部屋の URL。M130 からは LiveKit の通話の `/call/<id>` のページ (MessageOut.call、docs/CALLS.md)。ほかは NULL
  call_id             uuid REFERENCES calls(id) ON DELETE SET NULL, -- M130 (0097): このメッセージが知らせる通話 (MessageOut.call.kind = 'livekit')。ほかは NULL
  hidden_previews     text[] NOT NULL DEFAULT '{}',        -- M185（0131）：送った人（か管理者）が消したリンクのカードのキー（正規化した URL、docs/LINK_PREVIEWS.md §4）。MessageOut.hidden_previews。削除で空。0132 で 2026-11-05 より前のリンクの読み方のキーを今の読み方のキーに書き換え（LINK_PREVIEWS.md §4.1）
  UNIQUE (channel_id, seq)
);
CREATE UNIQUE INDEX messages_client_msg_id_uniq ON messages (sender_id, client_msg_id) WHERE client_msg_id IS NOT NULL;
CREATE INDEX messages_channel_updated_seq_idx  ON messages (channel_id, updated_seq);
CREATE INDEX messages_parent_idx               ON messages (parent_id, seq) WHERE parent_id IS NOT NULL;
CREATE INDEX messages_pinned_idx               ON messages (channel_id, pinned_at) WHERE pinned_at IS NOT NULL;
-- M9: CREATE INDEX messages_body_pgroonga_idx ON messages USING pgroonga (body);
-- M19 (検索と一覧): 語の無い検索 (on: / after: / before: / from:) と /mentions
CREATE INDEX messages_created_idx         ON messages (created_at) WHERE deleted_at IS NULL;
CREATE INDEX messages_sender_created_idx  ON messages (sender_id, created_at) WHERE deleted_at IS NULL;
CREATE INDEX messages_mentioned_gin       ON messages USING gin (mentioned_user_ids);
CREATE INDEX messages_keyword_hits_gin    ON messages USING gin (keyword_user_ids);
CREATE INDEX messages_mention_all_idx     ON messages (created_at) WHERE mention_all AND deleted_at IS NULL;
-- attachments: CREATE INDEX attachments_listing_idx ON attachments (attached_at DESC, id)
--              WHERE status = 'attached' AND deleted_at IS NULL;   -- GET /files の並び
```

本文の形式: プレーンテキスト。メンションは `<@{user_id}>`、グループは `<@group:{group_id}>` (M12k)、全体メンションは `<!channel>` / `<!here>` の
トークンで埋め込む (表示名の変更に追従するため)。軽量 markdown の解釈はクライアント側で行い、サーバは
解釈しない。
絵文字の `:shortcode:` (例 `:tada:`) も本文にはそのまま入り、表示時にクライアントが `apps/shared/emoji.json` の表で
絵文字に置き換える (M11f。表に無いものはそのまま表示、コードの中は置き換えない)。表は 2026-10-04 から Unicode の絵文字
(17.0) の全部 (肌の色の違いと数字の囲み・ℹ️ など、リアクションにできないものを除く 1,901 個)。shortcode は以前の表の
ものを保ち、無ければ Slack の名前、キーワードは英語と日本語の CLDR の注釈 (`gen_emoji.py --update`)。対応範囲 (M3 で確定、2026-09-26 に拡張。3 クライアントで同じ字句解析):

- インライン: `**太字**` と `*太字*`、`_斜体_`、`~~取り消し~~`、`` `code` ``、`[表示名](https://…)`、
  `https?://` のリンク自動検出。自動検出の URL は空白・`<` `>`・全角や CJK の記号（、。「」（）など）の手前で終わり、
  末尾の句読点（`.` `,` `!` `?` など）と URL の中で開いていない `)` `]` を含めない。`/m/` などのこのサーバのリンクは
  UUID の後に `/` `?` `#` が続かなければそこで終わる（2026-11-05、SYNC_PROTOCOL.md §7.10。サーバの `notification_text`
  は URL を文字のまま残すので、範囲の違いは URL の直後の記号を強調として読むかどうかだけ）。
- `_` の強調と文字どおりの記号 (M107、2026-10-05): `_斜体_` は CommonMark と同じく単語の境目だけ。開きの `_` の
  前と閉じの `_` の後が文字 (日本語・中国語の文字も文字)・数字・`_` なら強調にしない。中身の両端は空白 (全角空白も)
  でないこと。よって `snake_case_name`・`first_middle_last@example.com`・`__init__` は文字どおり、`これは _強調_ です`
  (空白)・`「_強調_」` (記号) は斜体、`これは_強調_です` は斜体にしない (Slack も同じ)。中に単語の途中の `_` を含めて
  よい (`_use snake_case here_`)。リンク自動検出の URL とメールアドレス (`英数字._%+-@ドメイン`、リンクにはしない)
  の中の `_` `*` `~` は読まない。`\_` `\*` `\~` `` \` `` はその記号の文字 (強調の中でも。コードの中とそれ以外の
  `\` はそのまま。`¯\_(ツ)_/¯` は `\` を残す)。`*` / `**` / `~~` の規則は変えない (単語の途中でも効く)。強調は
  入れ子にしない (`*_x_*` は太字の「_x_」)。通知・プレビューの 1 行 (サーバの `notification_text`、クライアントの
  `plainText`) も同じ字句解析で記号を落とす。4 か所のケースは `apps/shared/inline-format.json`。
- 強調の中のメンション（2026-11-16、M188）：強調は入れ子にしないが、太字・斜体・取り消し線の中のメンションの記号
  （`<@id>`・`<@group:id>`・`<!channel>`・`<!here>`、外と同じ形）はメンションとして描く（強調の体裁のまま。押せば
  外と同じくその人のカード）。以前は中身を文字のまま描いていたので `<@…>` が見えていた。チャンネルのトピックも名前に
  する。クライアントは強調の中身を文字とメンションに分け（`emphasisPieces`）、ケースは `apps/shared/inline-format.json`
  の `emphasis_mentions`。サーバの `notification_text` は本文全体のメンションを先に名前にするので変わらない。
- 入力の `@name` をメンションの記号に戻す規則（2026-11-16、M189）：送信・編集の保存・キャンバスの保存のとき、クライアントが
  欄の `@ユーザー名` / `@グループ名` / `@channel` / `@here` を上の記号にする（`encodeMentions` / `Mentions.encode`）。`@` の
  後は ASCII の英数字と `.` `_` `-`、`@` の前は行頭かそれら・`@`・`<` 以外（メールアドレスと `<@id>` はそのまま。
  「まとめます。@kano」はメンション）。斜体を開く `_` を挟んでもよい（`_@kano 確認_`。文字・数字の直後の `_` は斜体を
  開かないので含めない）。名前は大文字小文字を区別せず、いちばん長い既知の名前を取る：全体が誰の名前でもなければ末尾の
  `.` `_` `-` を 1 つずつ外して探し、外したものは記号の後に残す（文末の `@kano.`、斜体を閉じる `_確認 @kano_`。以前は
  これを名前の一部として読み、斜体の中のメンションを編集して保存するとただの文字になっていた）。英字・数字は外さない。
  ケースは `apps/shared/mention-encode.json`（3 クライアントが読む）。
- コード（2026-10-06）：`` `code` `` のほか、バッククォートを含むときは ``` ``a ` b`` ```（二重のバッククォート。
  中身の両端がどちらも空白なら 1 つずつ落とす。`` `` ` `` `` はバッククォート 1 文字。CommonMark と同じ）。コードの中の
  `\` はそのまま。キーボードが曲げた引用符（iOS のスマート句読点や日本語キーボードの ‘ ’ “ ”）は、インラインコードと
  コードブロックの中では表示のときにまっすぐな ' " に戻す（本文は変えない。通知の 1 行も同じ）。ケースは
  `apps/shared/inline-format.json`（`code_blocks` も）。
- 数式（2026-10-06）：TeX の `$…$`（行の中）と `$$…$$`。`$` の規則は Pandoc と同じで、開きの `$` の直後と閉じの
  `$` の直前は空白でなく、閉じの `$` の直後は数字でない（ここでは英字も不可。`$HOME and $PATH` を数式にしないため）。
  よって `$5 と $10`・`$100-$200` は文字どおり。行の途中の `$$…$$` も数式（行の中に表示）。`$$` で始まる行から `$$` で
  終わる行まで（前後の空白は無視、間に空行と別の `$$` が無いこと。1 行の `$$式$$` も）は独立した式のブロック。
  `\$` は `$` の文字（数式の中では TeX の `\$` のまま）。コード・コードブロック・URL の中は読まず、強調の中も
  読まない（強調は入れ子にしない）。閉じない `$` は文字どおり。1 つの式は 2,000 文字まで（長いものと空のものは文字の
  まま）。描画は Desktop / Web が KaTeX（数式のある本文で初めて読み込む別のチャンク。`trust: false`・`maxSize`・
  `maxExpand` で大きさと展開を制限、HTML と MathML を出力、選んでコピーすると `$…$`）、iOS が SwiftMath、Android が
  AndroidMath（どちらも iosMath 系。式を画像にして文字の色で塗り、行の中の式は文字のベースラインにそろえる）。
  描けない式は書いたとおりの文字をコード風・薄い色で出す。通知・プレビュー・検索の抜粋の 1 行（サーバの
  `notification_text`、クライアントの `plainText`）は `$` を含めて式を書いたとおりに残す（複数行の式のブロックは
  行ごとに読み、改行は空白になる）。キャンバスも同じ（同じ解析と描画）。ケースは `apps/shared/math.json`
  （4 か所の字句解析とブロックの区切り。描画の画素は比べない）。iOS と Android の入力欄は送信・編集の保存・予約送信の前に、
  閉じたインラインコードと閉じたコードブロックの中の ‘ ’ → '、“ ” → "、— → --、– → - を戻す（iOS の TextField の
  スマート句読点は切れない。コードの外と閉じていないバッククォートはそのまま。ケースは
  `apps/shared/composer-code-punctuation.json`。ブラウザは置き換えないので Desktop / Web はしない）。表示の書体：Desktop / Web は同梱の JetBrains Mono
  （可変、合字なし。日本語は UI の Noto Sans JP に落ちる。「フォント」をシステムにすると OS の等幅）、iOS は
  システムの等幅（SF Mono）、Android は同梱の JetBrains Mono（Latin のみ、Regular / Bold）。
- ブロック (行頭で判定): `# ` 〜 `#### ` の見出し（4 段階。2026-10-16 に `####` を足した。h4 は本文と同じ大きさの太字。`#####` 以上と `#` 直後に空白が無いものは文字どおり）、
  ```` ``` ```` 〜 ```` ``` ```` のコードブロック (開始行に言語名を書ける。閉じない場合は文字どおり)、
  `> ` の引用 (連続行をひとまとめ)、`- ` / `* ` の箇条書き、`1. ` の番号付き。
- リスト（2026-10-06、3 クライアントで同じ）：リスト行（`- ` `* ` `• ` か、3 桁までの番号と `. `）が続く範囲が 1 つの
  リストで、それ以外の行（空行も）で終わる。前の項目より 2 桁以上深く字下げした項目は 1 段深い入れ子（2〜4 スペース
  かタブ。タブは 4 桁と数える）、浅くすると合う段に戻る。3 段まで（それより深くても 3 段目）。番号は
  1 段目 1. 2. 3.、2 段目 a. b. c.（z. の次は aa.）、3 段目 i. ii. iii.、箇条書きは • ◦ ▪。同じ親の下の同じ種類・
  同じ段の項目の並びがそれぞれ 1 つのリストで、最初の項目に書いた番号から数え（`3. ` で始めれば 3 から）、
  あとの番号は読まずに 1 つずつ進める（`1. 1. 1.` は 1, 2, 3）。入れ子のリストは親の項目ごとに数え直し、同じ段で
  種類が変われば（番号の中の箇条書き）数え直し、1 段目で種類が変われば別のリスト。段落や空行をはさんだリストは
  そこから数え直す（書いた番号から）。以前は入れ子が 1 段だけで、Desktop / Web では入れ子の a. b. が外側の番号の
  続きから数え、iOS / Android では入れ子の番号が 1. 2. だった。ケースは `apps/shared/lists.json`。
- 引用の中のリスト（2026-10-08、3 クライアントで同じ）：`>` で始まる行の連続が 1 つの引用（`>` の直後の空白 1 つは
  読み飛ばすので `>- a` も可）。`>` の無い行で引用は終わる（遅延継続はしない：引用のすぐ下の行に返信を書くため）。
  引用の中の行は段落とリストだけを読み、リスト行の並びは上と同じ規則のリスト（入れ子・番号・描いた行頭記号）、
  それ以外の行（`>` だけの空行も）は段落の行。以前は引用の中の `- ` がそのまま文字で出ていた。ケースは
  `apps/shared/lists.json` の `quoted`。
- 表 (M15g、GFM と同じ): `|` を含む見出し行の直後に、同じ列数の区切り行 (`---`、`:--` 左寄せ、`:-:` 中央、`--:` 右寄せ。
  外側の `|` は省略可) が来たら表。続く `|` を含む行が本体 (空行か `|` の無い行で終わる)。セルの中はインライン記法を解釈し、
  `\|` は文字の `|`。列が足りない行は空セルで埋め、多い分は捨てる。区切り行が合わなければ文字どおり。
  通知・プレビューの 1 行表示ではセルの文字を空白でつなぐ。
- 画像と HTML は解釈しない。それ以外の記法は文字どおり表示する。
- 改行と空行 (2026-10-05): 1 つの改行はそのまま改行。1 行以上の空行 (空白だけの行も) は**段落の間隔**
  (本文 1 行の約 0.4: Desktop / Web 10px、iOS 10pt、Android 10dp) で、空の 1 行としては描かない。空行が何行
  続いても間隔は 1 つ (Slack・markdown と同じ)。段落の端の空行は前後のブロック (見出し・箇条書き・引用・表・
  コード) との間の同じ間隔になり、ブロックどうしの間の空行だけの段落も 1 つの間隔。コードブロックの中の空行は
  そのまま。見出し・引用・箇条書き・表・コードブロック自身の余白は変えない。入力欄のプレビューとキャンバスも
  同じ描き方。絵文字だけの大きな表示 (EMOJI.md §7) は対象外 (改行はそのまま)。3 クライアントのケースは
  `apps/shared/body-paragraphs.json`。
- リッチ入力（2026-10-06、Desktop / Web、`users.composer_mode`）：見たまま編集する入力欄も本文はこの Markdown で
  書き、編集・下書きはこの Markdown から開く（保存の形式は変えない）。太字は `**`、斜体は `_`（前後が文字なら
  `_` の外側にゼロ幅スペース U+200B を入れて単語の境目にする）、取り消し `~~`、コード `` ` ``（中にバッククォートが
  あれば二重）、リンクは `[表示名](URL)`（表示名が URL そのものなら URL だけ）。強調は入れ子にできないので入力欄でも
  1 つずつ。打った記号が書式にならないよう、そのままでは書式に読まれる `_` `*` `~` `` ` `` `$` だけを `\` で逃がす
  （`snake_case` や URL・メールアドレスの中は逃がさない）。段落の行頭が見出し・引用・リスト・コードブロック・表の
  区切り・`$$` に読まれるときは行頭に U+200B を置く。入力欄の 1 段落は本文の 1 行、空の段落は空行。表はその Markdown を
  そのまま編集するブロック。数式は書いたとおりの TeX を保つ：行の中の `$…$` / `$$…$$` は入力欄で「数式」の印の付いた
  文字（ドルの間を書いたまま書き戻し、中は逃がさない。`$x$` と打つとその場で数式になる。閉じの `$` の直後が英数字なら
  U+200B を挟む）、ディスプレイ数式のブロックは表と同じく Markdown のまま編集するブロック（1 行の式は `$$式$$` に
  まとめる）。文字として打った `$` が数式に読まれるときは `\$`。
  M254（2026-12-19）：メンションは送ったときと同じ見た目のチップ（人は表示名、グループと `@channel` / `@here` はその名前。
  ポインタを合わせると `@ユーザー名`）。入力欄の Markdown・下書き・Markdown のモードは今までどおり `@ユーザー名` を持ち
  （チップは `@ユーザー名` として書き戻す）、送るときに `<@id>` にするのも同じ（encodeMentions）。チップになるのは、
  @ の候補から選んだものと、下書き・編集で開いた本文の中で encodeMentions がメンションにする所（同じ判定 `findMentions`、
  apps/shared/mention-encode.json。コード・リンク・数式の中は文字のまま）。チップに英数字が続くなどで名前でなくなったら
  その場で文字に戻すので、チップのある所と送られるメンションはいつも一致する。手で打った `@ユーザー名` は文字のまま
  （送るとメンションになるのは今までどおり）。
- 表の貼り付け（2026-10-14、Desktop / Web）：Excel・Numbers・Google スプレッドシート・LibreOffice Calc の範囲を入力欄・
  編集欄に貼ると、この記法の表（1 行目が見出し、`| --- |`、セルは 1 行で `|` は `\|`、結合は空のセル）にする。範囲の
  画像は添付しない。200 行・30 列・本文の上限を超えるときと ⌘⇧V / Ctrl+Shift+V は文字のまま。規則の詳細は
  apps/desktop/README.md「入力欄：表の貼り付け」。保存の形式は変えない（スマホは今までどおり文字のまま貼る）。
- キャンバスとドキュメントのページだけの方言（CANVAS.md §4.2、WIKI.md §22.5・§26。メッセージでは文字どおり）：タスク・
  キャンバスの画像・区切り線・`page:` / `attachment:` のリンクに加え、M149（2026-10-08）から**コールアウト**
  （`::: callout 💡` の行から `:::` の行まで。アイコンは行の残り、省略可。アイコンで色が決まる：黄・赤・緑・青、
  ほかは灰）、**トグル**（`::: toggle 見出し` から `:::` まで。開閉は端末ごとで本文に書かない）、**データベースの埋め込み**
  （1 行だけの `![表示名](page:<データベースの id>#view=<ビューの id>)`。`#view=` を省くと最初のビュー）。囲みの中は
  ふつうのブロック（リスト・引用・コード・タスク・画像・埋め込み。タスクの行番号は本文全体の行）。閉じは開きの下で
  開き（+1）と閉じ（−1）を数えて探し、コードブロックの中は読まない。閉じの無い開きの行は文字どおり。囲みの入れ子は
  2 段まで（コールアウトの中のトグルは可、その中の開きと閉じは文字）。キーワードは小文字だけ（`::: Callout`・
  `::: note` は文字）。検索の索引・抜粋・メンションの抜粋からは開きの `::: callout` / `::: toggle` と閉じの行を外す
  （アイコンとトグルの見出しは残す。移行 0109）。ケースは `apps/shared/canvas_markdown.json` の `containers`。
  M156（2026-12-03、WIKI.md §32、ケースは同じファイルの `m156` と `inline-format.json` の `highlight`）：コールアウトの開きの
  末尾の `tone=<色>`（Notion の 9 色。知らない名前は無視してアイコンの色）、**トグル見出し** `::: toggle ## 見出し`（`#`〜`###`）、
  画像の行の id の後の `#w=60&align=center`（幅 10〜100 % と揃え。古いアプリではその行が文字に見える）、**ブックマーク**（段落の
  中で前後に文字の行の無い、素の URL だけの行）、**目次** `[[toc]]`（1 行だけ）、**ハイライト** `==文字==`（`\=` は `=`）。
  検索の索引からは色の語・トグル見出しの `#`・`[[toc]]` の行・画像の `#…` を外す（移行 0143）。抜粋・AI の読む本文からは
  それに加えて `==` も外す（`app/core/doctext/blocks.py` の `reading_text`）。
  M223（2026-12-04、WIKI.md §34.13、ケースは同じファイルの `m223`）：書き方は変えない。1 行が `[名前](attachment:<id>)` だけの
  行は**ファイルのブロック**（画像の行と同じく段落とリストを終わらせ、種類で描く）、ブックマークの URL が
  `apps/shared/embed-providers.json` の提供元のものなら押すと読み込む**埋め込み**として描く。検索の索引・抜粋は変わらない。
  M233（2026-12-04、WIKI.md §34.24、ケースは `inline-format.json` の `date_mention`）：**日付のメンション** `<@date:2026-12-04>`・
  `<@date:2026-12-04T15:00+09:00>`（ASCII の数字、時刻にはいつもオフセット。本当の日付でなければ文字、強調とハイライトの中は文字）。
  読む人の日・時間帯・言語のチップ（「明日」「12月25日（金）」「明日 15:00」）。読む文字（検索の抜粋・AI・MCP）は `2026-12-04` /
  `2026-12-04 15:00`、検索の索引（移行 0148）は `<@date:`・オフセット・`>` を外す。メッセージでは文字。古いアプリは文字のまま見せる。
  リマインダーは本文に書かない（下の `reminders` の `page_id`・`mention`）。
  M230（2026-12-06、WIKI.md §34.26、ケースと色の値は `inline-format.json` の `color`）：**文字の色** `{red}文字{/}`（Notion の
  9 色の名前。間の文字は行内としてもう一度読む＝太字・リンク・メンション・チップを含められる。入れ子にしない）と**背景の色**
  `=={red}文字==`（M156 のハイライトの中の文字の頭の `{名前}`。中は文字だけ）。`\{` は名前と `}`・`/}` の前でだけ `{`。読む文字
  （検索の抜粋・AI・MCP）は色の記号を外した文字、検索の索引（移行 0151）は `{名前}` と `{/}` を外す（「red」でページが当たらない）。
  メッセージでは文字。古いアプリは `{red}` と `{/}` を文字として見せ、中は今までどおり描く。
プレーンテキスト保存は将来の全文検索・意味検索・要約の前提でもある (ARCHITECTURE.md §10)。

### 各操作と seq / updated_seq

| 操作 | seq 消費 | 変更内容 | outbox イベント |
| --- | --- | --- | --- |
| 作成 | 1 | `seq = updated_seq = 新 seq` | `message.created` |
| 編集 | 1 | `body`, `edited_at`, `updated_seq = 新 seq` | `message.updated (change=body)` |
| 削除 | 1 | `deleted_at`, `body = ''`, `updated_seq = 新 seq`、添付を `deleted` に | `message.deleted` |
| リアクション追加 / 削除 | 1 | `reactions` 行、`updated_seq = 新 seq` | `message.updated (change=reactions)` |
| スレッド返信作成 | 1 | 返信行 (`seq = updated_seq = 新 seq`) と親の `reply_count`, `last_reply_at`, `reply_user_ids` (返信者を先頭へ), `updated_seq = 新 seq` | `message.created` (data に親のスレッド情報を含む) |
| 回収の提出状況の変化 (L6) | 1 | 親の `updated_seq = 新 seq` (返信の作成・削除の seq の次)。投稿直後に回収が付いたとき・締切後の催促も | `message.updated (change=collection)` |
| リンクのカードの削除・戻す（M185） | 1 | `hidden_previews`, `updated_seq = 新 seq`（変わったときだけ。同じ状態なら何もしない） | `message.updated (change=previews)` |

### message_revisions (編集履歴、M14c)

```sql
CREATE TABLE message_revisions (
  id           uuid PRIMARY KEY,
  message_id   uuid NOT NULL REFERENCES messages(id),
  body         text NOT NULL,          -- 編集で置き換えられた本文
  written_at   timestamptz NOT NULL,   -- その本文が書かれた時刻 (created_at か直前の edited_at)
  replaced_at  timestamptz NOT NULL    -- 置き換えた編集の時刻
);
CREATE INDEX message_revisions_message_idx ON message_revisions (message_id, replaced_at);
```

- `PATCH /messages/{id}` で本文が変わったときだけ 1 行足す (同じ本文の編集は記録しない)。
- `GET /messages/{id}/revisions` は古い順。**投稿者本人だけ** (他のメンバーは `403 not_message_owner`)。
  うっかり貼ったパスワードなどを編集で消した場合に、他人から読めてはいけないため (Mattermost と同じ扱い)。
- メッセージの削除で履歴も消す。検索・エクスポート・プッシュは現在の本文だけを扱う。
- 編集で外したファイル (M186、CHANNEL_FILES.md §7.6) は履歴に残さない (本文だけの履歴。外したファイルはすぐ 404)。

### message_embeddings（意味検索のベクトル、M204、docs/SEMANTIC_SEARCH.md §4.5、移行 0139）

メッセージ 1 件につき 0 か 1 行。書くのは索引のループ（`semantic/indexer.py`）だけで、`SEMANTIC_SEARCH_ENABLED` のサーバだけに行がある。

```sql
CREATE TABLE message_embeddings (
  message_id  uuid PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
  model       text NOT NULL,          -- モデルの id（SEMANTIC_MODEL、例 'cl-nagoya/ruri-v3-30m'）
  vec         bytea,                  -- 長さ 1 のベクトル × 127 を丸めた int8（次元の数のバイト、ruri は 256）。
                                      -- NULL = 見たが短すぎて埋め込まない（メンションを名前にして 6 字未満）
  updated_at  timestamptz NOT NULL    -- 埋め込んだ本文の版：メッセージの edited_at（無ければ created_at）。書いた時刻ではない
);
```

- 「今の行」= `model` が今のモデル、かつ `updated_at >= coalesce(messages.edited_at, messages.created_at)`。それ以外（行が無い・別の
  モデル・古い版）をループが埋め込み直す。削除したメッセージ（`deleted_at`）の行はループが消し、起動時にも消す（止めていた間の
  削除）。完全に消えたメッセージは CASCADE。
- 人のメッセージ（`type = 'user'`）だけ。ベクトルから本文は戻せないが、本文と同じ扱い（サーバの外に出さない、SECURITY.md §20）。
- 探すのは表ではなくアプリのメモリの索引（起動時に今のモデルの行を読む）。索引は主キーだけ。
- 移行 0139 の downgrade は表を消す（次の upgrade で全部を埋め込み直すだけ）。

### 投票 (polls、M14b)

`messages.poll jsonb` に `{ "question", "options": [..], "multiple", "anonymous", "closed_at" }` を持ち、票は別テーブルに置く
(`anonymous` は M27。無い行は記名)。

```sql
CREATE TABLE poll_votes (
  message_id    uuid NOT NULL REFERENCES messages(id),
  user_id       uuid NOT NULL REFERENCES users(id),
  option_index  smallint NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (message_id, user_id, option_index)
);
```

- 作成は `POST /channels/{id}/messages` の `poll` (質問 200 文字、選択肢 2〜10 個・各 80 文字・重複不可、`multiple`)。
  本文が空なら `📊 質問` を本文にするので、プレビュー・プッシュ・検索は本文だけで済む。
  クライアントは本文がこの `📊 質問` のままなら本文を出さない (投票のカードが質問を出すので、同じ質問が 2 回続いていた)。
- `PUT/DELETE /messages/{id}/poll/votes/{index}` は reactions と同じ扱い: 変化があれば seq を 1 つ消費して
  `updated_seq` を進め、`message.updated` (`change = poll`) で全員に届く。単一選択は前の票を動かす。
  投票は先にチャンネル行をロックしてから今の票を読む (`allocate_seq` と同じロック順なので返信と行き違わない)。
  2 端末の同時投票が互いの票を見ずに単一選択に 2 票残していた (M28a)。
- `POST /messages/{id}/poll/close` (投稿者だけ。admin も他人の投票は締め切れない、2026-09-29 テスターの要望) で `closed_at` を入れ、以後の投票は `409 poll_closed`。
- 匿名 (M27、作成時の `poll.anonymous`、後から変えない): 誰が投票したかを誰にも見せない (投稿者・admin にも)。
  `PollOut.votes` は選択肢ごとに空の配列、`counts` が件数。票のテーブルは記名と同じ (同じ人が 2 回投票しないため)。
- `PollOut.counts` は選択肢ごとの件数 (記名・匿名とも)。`PollOut.mine` はその応答を受け取る人が投票した選択肢の
  番号で、本人宛ての応答 (履歴・差分・前後・スレッド・単体・投票と締め切りの応答・検索・保存済み・スレッド一覧) にだけ入る。
  `message.updated` などのイベントはメンバー全員に同じものを配るので `mine = null`。クライアントは null なら前に知っていた
  値を保つ (SYNC_PROTOCOL.md §8)。記名の投票でも `mine` は入るが、クライアントは記名の投票の自分の票を `votes` から
  導く (イベントにも毎回入るので常に新しい。保った `mine` は別の端末で取り消した票のことがある)。
  匿名の投票で同じ人の別の端末は、次に履歴か差分を取るまで自分の票の表示が古いことがある。

#### 日程調整 (M53、SCHEDULING.md)

`messages.poll` に `"kind": "schedule"`、`"slots"` (`{"starts_at", "ends_at"}` (UTC) か `{"date"}`)、`"tz"`、`"decided"`
(`{"index", "event_id", "by", "at"}` か null) を足す。`kind` の無い行は `"choice"`。`options` は候補の見出し (サーバが
`tz` で作る)。回答は `poll_votes` に 1 人 1 候補 1 行で、`answer` 列が ○ △ × (移行 0052):

```sql
ALTER TABLE poll_votes ADD COLUMN answer varchar(8) NOT NULL DEFAULT 'yes';   -- CHECK answer IN ('yes','maybe','no')

CREATE TABLE poll_comments (
  message_id  uuid NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  user_id     uuid NOT NULL REFERENCES users(id),
  text        text NOT NULL,                                   -- CHECK char_length(text) BETWEEN 1 AND 100
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (message_id, user_id)
);
```

- choice の投票の行は全部 `yes`。schedule の `PollOut.votes` / `counts` / `mine` は ○ だけを数える (古いアプリはそれを見る)。
- `PUT /messages/{id}/poll/answers` (自分の回答の置き換えとコメント)、`POST` / `DELETE /messages/{id}/poll/decide` (決定と
  取り消し、作成者・チャンネルのオーナー・管理者)。変化は投票と同じく seq を 1 つ取り `message.updated` (`change = poll`)。
  回答の変更で行の `created_at` は変えない (表の人の並びが動かない)。
- 決定は poll の更新・チャンネルのカレンダーの予定 (DM と `create_event: false` は作らない)・スレッドへの返信を 1 つの
  トランザクションで行う。取り消しても予定は消さない。
- `PollOut` の追加 (`answers`、`respondents`、`comments`、`my_answers`、`my_comment` など) は SCHEDULING.md §7。
  `my_answers` / `my_comment` は `mine` と同じく本人宛ての応答だけ (イベントでは null)。

### message_acks と messages.priority (重要度と確認、M15e)

```sql
ALTER TABLE messages ADD COLUMN priority varchar(16);                 -- 'important' | 'urgent' | NULL
ALTER TABLE messages ADD COLUMN ack_requested boolean NOT NULL DEFAULT false;
-- CHECK: どちらもトップレベルの投稿だけ (parent_id IS NULL OR (priority IS NULL AND NOT ack_requested))

CREATE TABLE message_acks (
  message_id  uuid NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  user_id     uuid NOT NULL REFERENCES users(id),
  acked_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (message_id, user_id)
);
```

- 重要度と「確認を求める」は投稿時にだけ付けられ、後から変えない (Mattermost と同じ)。
- 確認は投稿者以外のメンバーが `PUT / DELETE /messages/{id}/ack` で付け外しする。`MessageOut.acks` は古い順。
  変化は `message.updated` (`change = ack`) で配り、seq を消費する。メッセージを削除すると確認も消す。
- `MessageOut.poll.votes` は選択肢ごとの投票者 id の配列 (投票順、匿名なら空)。件数は `counts`、自分の票は `mine`
  (上の「投票」)。3 端末とも記名の投票は選択肢ごとに投票した人の名前を出す (M27)。

### reactions

```sql
CREATE TABLE reactions (
  message_id  uuid NOT NULL REFERENCES messages(id),
  user_id     uuid NOT NULL REFERENCES users(id),
  emoji       text NOT NULL,      -- unicode 絵文字、または ':shortcode:'
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (message_id, user_id, emoji)
);
```

追加は `INSERT ... ON CONFLICT DO NOTHING`、削除は `DELETE`。どちらも変化があった時だけ seq を消費する。

### attachments

```sql
CREATE TABLE attachments (
  id             uuid PRIMARY KEY,                  -- UUIDv7 (アップロード時。ファイル一覧の同時刻の並びはこの順)
  uploader_id    uuid NOT NULL REFERENCES users(id),
  message_id     uuid REFERENCES messages(id),      -- bind 時に設定
  channel_id     uuid REFERENCES channels(id),      -- bind 時に設定。アクセス制御はこの列で判定
  page_id        uuid REFERENCES wiki_pages(id) ON DELETE SET NULL,  -- M120: ページの画像・ファイル (message_id・channel_id・canvas_id は NULL。ページの view で読む)
  lending_item_id uuid REFERENCES lending_items(id) ON DELETE SET NULL,  -- M167: 備品の写真 (ほかの参照は NULL。機能が有効な間、人なら読める。docs/LENDING.md §4.3)
  status         text NOT NULL DEFAULT 'pending',   -- 'pending' | 'scheduled' | 'attached' | 'deleted' | 'purged' (CF1: 投稿のファイルの墓石)
  drive_state    varchar(12),                       -- CF1 (0126): 投稿のファイルのチャンネルから見た状態 'available' | 'moved' | 'trashed' | 'deleted'。ほかの行は NULL (下の「投稿のファイル」)
  filename       text NOT NULL,                     -- 元のファイル名 (表示用。パス区切りは除去)
  content_type   text NOT NULL,                     -- サーバ側で sniff した値
  size_bytes     bigint NOT NULL,
  sha256         bytea,
  storage_key    text NOT NULL,                     -- 'attachments/{id}'
  width          integer,                           -- 画像、M79 から動画も (回転を当てた表示上の縦横)
  height         integer,
  thumbnail_key  text,                              -- 'attachments/{id}.thumb.jpg' (画像のサムネイル、動画のポスター。透明な画像は名前のまま WebP: PREVIEWS.md §17)
  duration_ms    integer,                           -- M79: 動画の長さ
  video_probed_at timestamptz,                      -- M79: サーバが動画を調べた時刻 (結果の有無によらず)。NULL は未調査
  preview_status text NOT NULL DEFAULT 'none',      -- M108: 'none' | 'pending' | 'ready' | 'failed' (文書のプレビュー)
  preview_pages  integer,                           -- M108: ページ数
  preview_pdf_key text,                             -- M108: 'attachments/{id}.preview.{n}.pdf' (Office を変換した PDF。PDF のアップロードは NULL = 元のファイル。0086 より前は番号なし)
  preview_thumb_key text,                           -- M108: 'attachments/{id}.preview.{n}.webp' (1 ページ目、幅 800 px)
  preview_width  integer,                           -- M108: サムネイルの縦横 (画素)
  preview_height integer,
  preview_attempts integer NOT NULL DEFAULT 0,      -- M108: 試行回数 (claim ごとに +1、上限 PREVIEW_MAX_ATTEMPTS)
  preview_generation integer NOT NULL DEFAULT 0,    -- 0086: claim 番号 n (claim のたびに +1。結果を書けるのは n の試行だけ、生成物のキーにも n。レビュー v0.1.37 #4・#9)
  preview_next_at timestamptz,                      -- M108: 次に取ってよい時刻 (再試行の待ち、処理中のリース)
  preview_error  text,                              -- M108: 最後の失敗の理由 (300 文字まで)
  display_key    text,                              -- AL1 (0127): 'attachments/{id}.display.webp' (ドライブの画像の表示サイズ。長い辺 2048 px、メタデータなし。下の「アルバム」)
  display_width  integer,                           -- AL1: 表示サイズの縦横 (向きを当てた後)
  display_height integer,
  display_bytes  integer,                           -- AL1: 表示サイズのバイト数 (公開側の表示サイズの ZIP の長さを先に決めるため)
  taken_at       timestamptz,                       -- AL1: 撮影日時 (EXIF の DateTimeOriginal + OffsetTimeOriginal、動画の creationdate / creation_time)。並びと表示だけ
  taken_at_local boolean,                           -- AL1: true = ゾーンが無くワークスペースのゾーン (CHANNEL_FILES_TZ) で読んだ
  has_location   boolean,                           -- AL1: 元のファイルに位置情報 (GPS の緯度経度、動画の location の tag) がある。値は持たない
  photo_probed_at timestamptz,                      -- AL1: 写真・動画として読んだ時刻 (結果によらず)。NULL = まだ (app.cli drive-photos)
  created_at     timestamptz NOT NULL DEFAULT now(),
  attached_at    timestamptz,
  deleted_at     timestamptz
);
CREATE INDEX attachments_message_idx ON attachments (message_id);
CREATE INDEX attachments_gc_idx      ON attachments (status, created_at);
CREATE INDEX attachments_preview_queue_idx ON attachments (preview_next_at) WHERE preview_status = 'pending';  -- M108
```

メタデータは PostgreSQL、バイト列はオブジェクトストレージ (versitygw)。
ライフサイクル: `pending` (アップロード済み、未添付。アップローダーのみ参照可) → `attached`
(メッセージに紐付け。チャンネルメンバーが参照可) → `deleted` (メッセージ削除。GC がバイト列を消す)。
`pending` のまま 24 時間経過したものは GC が削除する。1 メッセージあたり最大 10 件。

M42: `canvas_id uuid REFERENCES canvases(id) ON DELETE SET NULL` (部分索引 `attachments_canvas_idx`)。キャンバスの本文の画像は
`message_id` が NULL、`channel_id` がキャンバスの会話、`canvas_id` がそのキャンバス。`canvas_id` のある添付は、公開チャンネルでも
**会話のメンバーだけ**が読める (キャンバスと同じ。メッセージの添付の「参加前のプレビュー」(M27) は当てはまらない)。
ファイル一覧 (`GET /files`) とメッセージ検索のファイル名の枝は messages と結合するので、キャンバスの画像を含まない。
キャンバスの完全削除では deleted にしてから行を消す (SET NULL は行を消せるようにするためだけ)。1 キャンバス最大 100 件。

M79 (migration 0067): **動画の縦横・長さ・ポスター**。`video/*` のアップロードをサーバが ffprobe / ffmpeg で調べ、
`width` / `height` (回転と画素の縦横比を当てた、送った人が見た向きの縦横。画像と同じ列)、`duration_ms`、ポスター
(1 秒目、2 秒未満の動画は最初のフレーム。画像のサムネイルと同じ 512 px の JPEG を同じ `thumbnail_key` に置き、
同じ `GET /attachments/{id}/thumbnail` で返す) を入れる。手順と制限は SECURITY.md §4 「動画」。
`AttachmentOut` では、画像のサムネイルは `has_thumbnail`、動画のポスターは `has_poster` (動画では `has_thumbnail` は
常に false。M82 より前の Android はサムネイルのある添付をすべて写真として出すため) と `duration_ms`。
調べられなかった動画 (壊れている、対応しない形式、時間切れ) は縦横もポスターも無く、`video_probed_at` だけ入る。
ffmpeg の無いサーバや M79 より前の動画は `video_probed_at` が NULL のままで、`app.cli probe-videos` (infra/README.md の
運用コマンド) が後から埋める。メッセージに付いた動画はそのメッセージの `updated_seq` を進めて `message.updated`
(`change = "attachments"`) を出すので、端末は差分で受け取る (SYNC_PROTOCOL.md §7.3)。

M82 iOS (build 75): `AttachmentOut` は `has_poster` (無ければ false) と `duration_ms` (無ければ nil) を読む。動画のタイル
(`VideoTileModel`) はサーバの `width` / `height` で最初から最終の箱 (逆さのリストの行の高さが後から変わらない)、`has_poster`
なら `/thumbnail` のポスターを出して動画本体は開いたときだけ落とす。端末で動画を読む (ヘッダの縦横、`AVAssetImageGenerator`
のフレーム) のはポスターが無いか取得に失敗したときだけで、それも端末に既にある複製か開くために落とした複製だけ (タイルの
ために落とさない)。タイルの左下に「0:42 · 1.9 MB」、プレーヤーは最初のフレームが出るまでポスターを
`contentOverlayView` に重ねる。送信前のタイルとファイル一覧にもポスター (ファイル一覧は長さも)。`message.updated` は
change で分岐せずメッセージ全体を置き換える (`attachments` も知らない値も)。タイルの task は `has_poster` が変わると
やり直すので、backfill の後のポスターもそのまま出る。

M82 Android: 動画の判定は `content_type` (`video/`) で、写真の判定も `content_type` が `image/` かつ `has_thumbnail`
(出荷版の `isImage = hasThumbnail` を直した。動画は `has_thumbnail` が立っていても写真にならない)。`has_poster` /
`duration_ms` は省略可 (false / null) でデコードし、端末の保存も同じ形。メッセージの動画は `width` / `height` から
最初から最終の大きさ (280 × 240 dp 以内、拡大しない) のタイルで、`has_poster` なら `/thumbnail` のポスター、再生マーク、
左下に「0:42 · 1.9 MB」。動画の本体はタップして開いたときだけ、キャッシュの `downloads/` に流し込んで (メモリに全体を
持たない) アプリ内のプレーヤー (プラットフォームの VideoView と MediaController。ライブラリは足さない) で再生し、
最初のフレームが出るまでポスターと読み込み中を重ねる。ツールバーから他のアプリでも開ける (同じキャッシュを渡す)。
ポスターが無い・読めないときは映画のアイコンのタイル、縦横もポスターも無い (M79 より前のサーバ、未調査の動画) ときは
今までどおりのファイル行で、端末で動画からフレームや縦横を読むことはしない。送信前のタイルとファイル一覧にも
ポスター (と長さ)。`message.updated` は `change` で分岐せずメッセージを置き換えるだけなので、`"attachments"` も
知らない値もそのまま効く (`VideoAttachmentsTest`)。

M108 (migration 0082): **文書のプレビュー** (docs/PREVIEWS.md)。PDF と Office の文書 (doc / docx / xls / xlsx / ppt / pptx /
odt / ods / odp / rtf) のアップロードは `preview_status = 'pending'` で保存し、app の preview loop が converter
(Gotenberg) で PDF にして (PDF はそのまま) 1 ページ目を WebP にし、`preview_*` を埋めて `ready` にする。失敗は
`failed` と `preview_error`。メッセージに付いていればそのメッセージの `updated_seq` を進めて `message.updated`
(`change = "attachments"`)。GC と `verify-attachments` はプレビューのオブジェクトも扱う。既存の行は `none` のまま
(列の追加だけ)、`app.cli generate-previews` が作る。`AttachmentOut.preview` = `{status, pages, width, height}`
(`none` は null)。送信 (bind) は自分の pending の添付を `FOR UPDATE` で読む (プレビューの記録と順序をそろえる、
PREVIEWS.md §3)。

### drive_*（ドライブ、M160、docs/DRIVE.md §4、移行 0118）

段階 D1 の表。定義は DRIVE.md §4.2 のとおりで、D1 で足した・変えたものは次のとおり（外部共有リンクの `drive_share_links`・
`drive_share_events` と `workspace_settings` の 3 列は段階 D4 の移行 0119 で足した。下の「drive_share_*」）。

- `drive_locations`：研究室ドライブ（1 行、移行 0118 が根のフォルダと一緒に作る。古いバックアップを戻して無ければ最初の読み出しで
  作り直す）、チャンネルのドライブ・マイドライブ（初めて `POST /drive/locations/resolve` したとき）。`root_id` と
  `drive_items.current_version_id` の外部キーは `DEFERRABLE INITIALLY DEFERRED`。**足した列** `deleted_at`：匿名化した人のマイドライブ
  （周期ジョブがゴミ箱を経ずに中身と行を消す）。`used_bytes`（今の版・古い版・ゴミ箱）と `item_count`（根を除くファイルとフォルダ、
  ゴミ箱を含む）は版・項目を足す・消すトランザクションで場所の行を `FOR UPDATE` で取って増減する。
- `drive_items`：根は `parent_id` NULL・名前が空（表示は場所の名前）。`name_key` = NFC + casefold（同じフォルダで重複しない、部分一意索引
  `WHERE trashed_at IS NULL`）、`name_sort` = サイドバーの名前順のキー（`core/collation`）をバイト列にしたもの（memcmp の順がキーの順と
  一致、`drive/names.py`）。一覧の索引は `(parent_id, kind DESC, name_sort, id)`（フォルダが先）。**足した列** `client_op_id`
  （`POST /drive/folders {name, client_op_id}` の再送で同じフォルダを返す、`(created_by, client_op_id)` の部分一意索引）と、ゴミ箱を
  含む部分木をたどる `drive_items_parent_idx`。ゴミ箱は部分木の行すべてに `trashed_at`・`trash_root_id`（まとまりの根）、根に
  `trash_parent_id`。
- `drive_file_versions`：版 1 つ = `attachments` の行 1 つ。**足した列** `process_next_at`・`process_attempts`（media loop のリースと
  試行回数、3 回まで）。`processed_at` が入れば SHA-256・サムネイル・ポスターの処理は済み。
- `drive_uploads` / `drive_upload_parts`：アップロードのセッション（§6）。`(user_id, client_upload_id)` で 1 つ、`status` は
  `active` → `completing` → `completed`（取りやめ `aborted`、期限切れ `expired`）。完了できなかった理由は `error`（コード）に残り、
  状態は `active` に戻る。空のファイルは `s3_upload_id` が空（マルチパートを作らない）。`parent_id`・`target_item_id` は CASCADE
  （フォルダの完全削除でセッションも消え、S3 側は孤児の掃除が拾う）。終わったセッションは 7 日で消す。
- `attachments.drive_item_id`（`ON DELETE SET NULL`、部分索引）：ドライブの版の行は `status = 'attached'`、`message_id`・`channel_id`・
  `canvas_id`・`page_id` は NULL。版を消すときは `deleted` にしてから項目の行を消す（今の GC がバイト列・サムネイル・プレビューを消す）。
  CF1：**チャンネルに投稿したファイル**は `message_id`・`channel_id` と `drive_item_id` を両方持つ（1 行が添付と版 1 を兼ねる。
  下の「投稿のファイル」）。
- 順序：`drive_change_seq`（項目のメタデータの変更ごと、`drive.changed` の `seq`）。

### drive_texts（ドライブのファイルの中身、2026-10-24、docs/DRIVE.md §29、移行 0121）

ファイルの版 1 つにつき 0 か 1 行。中身の全文検索のため、PDF（Office は変換したプレビューの PDF）・テキスト・Markdown・CSV の文字を持つ。
読むのは **今の版** だけ。

```sql
CREATE TABLE drive_texts (
  version_id    uuid PRIMARY KEY REFERENCES drive_file_versions(id) ON DELETE CASCADE,
  item_id       uuid NOT NULL REFERENCES drive_items(id) ON DELETE CASCADE,
  status        varchar(12) NOT NULL,   -- 'working'（取った・再試行待ち）| 'ready' | 'skipped' | 'failed'
  reason        varchar(32),            -- encrypted / no_text（スキャン）/ too_large / not_text / no_preview / unreadable / read_failed / gave_up
  body          text NOT NULL DEFAULT '',  -- NFKC に正規化、DRIVE_TEXT_MAX_BYTES（既定 1 MiB、UTF-8）まで
  page_starts   integer[],              -- PDF：各ページの文字が body の何文字目から始まるか（検索の結果のページ）
  pages         integer,                -- PDF のページ数
  page_unit     varchar(8),             -- 移行 0122（§29.6）：page_starts の数え方。'slide' | 'sheet'、null は PDF のページ
  truncated     boolean NOT NULL DEFAULT false,
  attempts      integer NOT NULL DEFAULT 0,  -- 試行の番号（結果を書けるのは同じ番号の試行だけ）
  next_at       timestamptz,            -- working のリース・再試行の時刻
  extracted_at  timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (status IN ('working', 'ready', 'skipped', 'failed'))
);
CREATE INDEX drive_texts_item_idx ON drive_texts (item_id);
CREATE INDEX drive_texts_working_idx ON drive_texts (next_at) WHERE status = 'working';
CREATE INDEX drive_texts_body_pgroonga_idx ON drive_texts USING pgroonga (body);  -- メッセージと同じトークナイザ
```

- 行が無い：まだ読んでいない、または読むものが無い（画像・動画・ZIP など、行は作らない）。古い Office（doc / xls / ppt / rtf）は
  プレビューが `ready` になるまで行を作らない（待つ）。ただしプレビューが来ないもの（converter の上限より大きい・プレビューが
  切ってある）は待たず `skipped`（`too_large` / `no_preview`）。
- 2026-10-25（§29.6、移行 0122）：Word / Excel / PowerPoint（OOXML）と OpenDocument はパッケージから直に読む（プレビューを待たない）。
  PowerPoint・プレゼンテーションはスライドごと（`page_unit = 'slide'`）、Excel・表計算はシートごと（`'sheet'`）に `page_starts` を残す。
  Word は `page_starts` 無し。移行 0122 は `no_preview` で飛ばした行を消し、loop が読み直す。
- 新しい版・版を戻すと、同じトランザクションで前の版の行を消す（`drive.texts.forget_replaced_in_tx`）。完全削除・版の整理は CASCADE。
  検索は `drive_items.current_version_id = drive_texts.version_id` の行だけを見る（二重の守り）。ゴミ箱の項目は検索で除く（行は残し、
  戻せばそのまま探せる）。
- 将来の意味検索（RAG）では、この `body` を区切って `drive_text_embeddings` を足せる（`message_embeddings` と同じ考え方、§6）。

### drive_share_*（外部共有リンク、M163、docs/DRIVE.md §9・§23、移行 0119）

- `drive_share_links`：リンク 1 本。`token_hash`（トークンの SHA-256、一意。トークン自体は持たない）、`password_hash`（Argon2id、NULL = なし）と
  `password_version`（変えるたびに +1、解錠の cookie を無効にする）、`expires_at`（NULL = 期限なし、ワークスペースが許すときだけ）、
  `max_downloads`（NULL = 上限なし、`> 0` の CHECK）と `download_count`（条件付きの UPDATE で数える）、`note`（80 文字）、`revoked_at` /
  `revoked_by`、`last_used_at`。`item_id` と `location_id`（作った時の場所。項目が別の場所へ移れば止まる）は `ON DELETE CASCADE`
  （完全削除・匿名化した人のマイドライブの削除で消える）。索引：取り消していないものの `item_id`・`location_id`（部分索引）、`created_by`。
- `drive_share_events`：公開側の使われ方（`open`・`download`・`zip`・`password_failed`・`refused`、項目、バイト数、IP（`inet`）、User-Agent
  200 文字）。リンクと一緒に消え（CASCADE）、drive の周期ジョブが 180 日（`DRIVE_SHARE_EVENTS_DAYS`）で消す。
- `workspace_settings`：`drive_external_links_enabled`（既定 true、切ると既存のリンクもすべて止まる）、`drive_link_max_days`（既定 90、
  NULL = 期限なしを許す）、`drive_link_password_required`（既定 false）。

### 投稿のファイル（CF1、M174、docs/CHANNEL_FILES.md §3、移行 0126）

公開・非公開チャンネルのメッセージに付けたファイルは、送った時にそのチャンネルのドライブの「投稿のファイル › 2026-10」に入る。
**行は 1 つ**：`attachments` の行がそのまま新しい項目のバージョン 1（`drive_file_versions.attachment_id` = 添付の id、`source = 'message'`、
`uploaded_by` = 送った人）。バイト列も容量（場所の `used_bytes`）も 1 回分。

- `attachments.drive_state`（CHECK：NULL か、4 つの値で `message_id` があるとき。部分索引 `attachments_drive_state_idx ON (drive_item_id)
  WHERE drive_state IS NOT NULL`）：**表示のための値**（見る人によらない）。権限は毎回項目の場所・ゴミ箱・メッセージから求める
  （`attachments.get_for_access` と `drive/posted.py`）。`available`（そのチャンネルのドライブにありゴミ箱に無い）・`moved`（別の場所）・
  `trashed`（項目か上のフォルダがゴミ箱）・`deleted`（完全に消えた。墓石）。変わるのは送る・場所をまたぐ移動・ゴミ箱・戻す・完全削除で、
  どれも同じトランザクションでメッセージの `updated_seq` を進めて `message.updated`（`change = "attachments"`）を書く。
- メッセージの削除：行はメッセージから外れる（`message_id`・`channel_id`・`drive_state` を NULL、`status` は `attached` のまま = ふつうの
  ドライブのバージョン）。`drive_files` の決まりで項目をゴミ箱に入れることがある（CHANNEL_FILES.md §7.3）。墓石は `deleted` に戻り GC が消す。
- 完全削除：`status = 'deleted'`・`drive_state = 'deleted'`。GC はバイト列と派生物を消して行を `status = 'purged'` で残す（メッセージが
  生きている間。`verify-attachments`・`GET /files`・検索・使用量は `purged` を見ない）。項目の行が消えるので `drive_item_id` は NULL。
- 投稿が指すバージョンは整理（DRIVE.md §10.2）で消さず「新しい 10 版」にも数えない。手での削除は 409 `drive_version_posted`。
- `drive_items.system_role varchar(16)`（CHECK：NULL か、フォルダの `'channel_posts'`。部分一意索引 `drive_items_system_role_uniq ON
  (location_id, system_role) WHERE system_role IS NOT NULL AND trashed_at IS NULL`）：「投稿のファイル」。名前の変更・移動・ゴミ箱は 409
  `drive_folder_system`。年月のフォルダ（`CHANNEL_FILES_TZ` のゾーン）はふつうのフォルダ。移行 0128（ALBUMS.md §23）で CHECK に
  `'albums'`（「アルバム」フォルダ。守らない。ゴミ箱かほかの場所への移動で NULL に）。
- `drive_file_versions.source` に `'message'`（CHECK は無い）。
- 切り替え：`workspace_settings.channel_files_to_drive boolean NOT NULL DEFAULT true` と `channels.files_to_drive boolean`（NULL = 従う）。
  変えて効くのはそれからの投稿だけ。前の添付は `app.cli channel-files-backfill`（写さずに行を足す、`message.updated` は出さない）。

### アルバム（AL1、M180、docs/ALBUMS.md §4、移行 0127）

アルバムは**ドライブのフォルダ + 少しのメタデータ**。題名はフォルダの名前、写真はそのフォルダの直下の画像（`image/*`）と動画（`video/*`）。
見える人・書ける人はフォルダの場所の規則のまま（DRIVE.md §3.2）。

```sql
CREATE TABLE drive_albums (
  folder_id      uuid PRIMARY KEY REFERENCES drive_items(id) ON DELETE CASCADE,   -- フォルダだけ (根と「投稿のファイル」は 422 drive_album_invalid)
  description    text NOT NULL DEFAULT '',          -- NFC、2,000 文字まで
  cover_item_id  uuid REFERENCES drive_items(id) ON DELETE SET NULL,  -- 表紙。直下の写真・動画でなくなれば並びの最初を使う
  sort           varchar(8) NOT NULL DEFAULT 'taken',                 -- 'taken' | 'name' | 'added'
  sort_order     varchar(4) NOT NULL DEFAULT 'asc',                   -- 'asc' | 'desc'
  starts_on      date,                               -- 任意：行事の日付
  ends_on        date,                               -- CHECK: ends_on >= starts_on
  created_by     uuid REFERENCES users(id),
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_by     uuid REFERENCES users(id),
  updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX drive_albums_description_pgroonga_idx ON drive_albums USING pgroonga (description);
CREATE INDEX drive_albums_cover_idx ON drive_albums (cover_item_id);

ALTER TABLE drive_items ADD COLUMN taken_at timestamptz;   -- 今のバージョンの attachments.taken_at の写し
CREATE INDEX drive_items_taken_idx ON drive_items (parent_id, taken_at, id) WHERE trashed_at IS NULL AND kind = 'file';
ALTER TABLE drive_share_links ADD COLUMN originals boolean NOT NULL DEFAULT true;  -- false = 公開側は表示サイズだけ
```

- 撮影日の並びは `COALESCE(taken_at, content_modified_at, created_at)`、同じ値は id で。カーソルはその値と id。
- `drive_items.taken_at` は新しい版（アップロード・取り込み）で NULL にし、media loop が写真を読んだ後に別の短いトランザクションで
  書く（添付の行の後に項目の行を待たないため）。コピー・版を戻す・会話の添付の保存は元の値を写す（`clone_object` が表示サイズの
  オブジェクトと写真の情報も写す）。
- 枚数・撮影日の範囲・表紙・カードの 4 枚は読むときに直下から求める（`drive/album_cards.py`）。
- `attachments.display_*`・`taken_*`・`has_location`・`photo_probed_at` を持つのはドライブのバージョン（投稿のファイルを含む）だけ。
  表示サイズは派生物（サムネイルと同じ）：GC が消し、`verify-attachments` が確かめ、容量に数えない。
- フォルダをゴミ箱に入れても行は残り（一覧から消える）、戻せば戻る、別の場所へ移せばついていく、完全削除で CASCADE。フォルダの
  コピーはふつうのフォルダになる（アルバムの行は写さない）。

### outbox_events

```sql
CREATE TABLE outbox_events (
  id             bigserial PRIMARY KEY,
  event_type     text NOT NULL,        -- 'message.created' など (SYNC_PROTOCOL.md §6)
  channel_id     uuid,                 -- チャンネル系イベント
  seq            bigint,               -- seq を消費したイベントのみ
  audience_type  text NOT NULL,        -- 'channel' | 'user' | 'session' | 'all' | 'page' (M120: ページを読める人、送る時点で解決) | 'action' (M143) | 'drive' (M160: audience_id の場所を読める人、送る時点で解決)
  audience_id    uuid,                 -- user / session の場合
  payload        jsonb NOT NULL,       -- クライアントに送る data そのもの
  created_at     timestamptz NOT NULL DEFAULT now(),
  processed_at   timestamptz,
  attempts       integer NOT NULL DEFAULT 0,
  last_error     text
);
CREATE INDEX outbox_events_pending_idx ON outbox_events (id) WHERE processed_at IS NULL;
```

- 書き込みは必ずドメイン変更と同じトランザクション内で `write_outbox(session, event)` を使う。
- `payload` にはクライアントへ送る完全な状態 (メッセージなら reactions・attachments 込み) を入れる。
  Relay が後から読み直すと、その間の変更で状態が変わり得るため。
- 処理済み行は 7 日後に周期ジョブが削除する (デバッグ用に短期間残す)。
- `attempts` が 10 を超えた行はスキップしてログに出す (poison event でリレーが止まらないようにする)。
  そうした行は処理済みと同じ保持期間 (7 日) の後に削除し、`/readyz` では `outbox_pending` に数えず
  `outbox_failed` として別に出す (以前は永遠に残り、pending として数えられ続けた。M28a)。

### push_deliveries

```sql
CREATE TABLE push_deliveries (
  id               bigserial PRIMARY KEY,
  event_id         bigint NOT NULL,                  -- outbox_events.id (FK なし。outbox は purge される)
  device_id        uuid NOT NULL REFERENCES devices(id),
  user_id          uuid NOT NULL REFERENCES users(id),
  kind             text NOT NULL,                    -- 'alert' | 'silent'
  collapse_key     text,                             -- channel_id。端末側で同一チャンネルの通知をまとめる
  channel_id       uuid,
  message_id       uuid,
  message_seq      bigint,                           -- 送信直前の「既読済みならスキップ」判定に使う
  payload          jsonb NOT NULL,
  status           text NOT NULL DEFAULT 'pending',  -- 'pending' | 'sent' | 'failed' | 'skipped'
  attempts         integer NOT NULL DEFAULT 0,
  next_attempt_at  timestamptz NOT NULL DEFAULT now(),
  expires_at       timestamptz NOT NULL,             -- 既定 created_at + 10 分
  last_error       text,
  created_at       timestamptz NOT NULL DEFAULT now(),
  sent_at          timestamptz,
  UNIQUE (event_id, device_id)                       -- outbox 再処理時の二重計画を防ぐ
);
CREATE INDEX push_deliveries_pending_idx ON push_deliveries (next_attempt_at) WHERE status = 'pending';
```

M192 のまとめ（`kind = digest`、PUSH_NOTIFICATIONS.md §18）は outbox のイベントを持たず、`event_id` は取った
`notification_digest_items` の最大の `id` の負の値（ほかのまとめとも outbox の id とも重ならない）。`channel_id` / `message_id` /
`message_seq` は NULL。

### notification_digest_items（止めていた間のメンション、M192、移行 0133）

```sql
CREATE TABLE notification_digest_items (
  id          bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,  -- 並びと、まとめの push_deliveries.event_id (の負の値)
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  message_id  uuid NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  created_at  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT notification_digest_items_user_message_uniq UNIQUE (user_id, message_id)  -- outbox の処理し直しでも 1 行
);
```

- PushPlanner が、止めている状態（`dnd_until` かおやすみ時間）**だけ** が理由で送らなかった本人宛てのメッセージ（メンション・
  `@channel` / `@here`・グループ・キーワード、または DM / グループ DM）を、`notify_digest` がオンでプッシュを受け取れる端末のある
  人について記録する。メンションか DM かは会話の種類から送るときに決めるので列にしない。
- worker が止めている状態の終わった人の行を `DELETE … RETURNING` で取り、同じトランザクションでまとめのプッシュを計画する。
  行は止めている間（ふつうは一晩）だけあり、`UNIQUE (user_id, message_id)` の索引が人ごとの取り出しにも使われる。

### link_previews (M11g)

```sql
CREATE TABLE link_previews (
  url_hash     text PRIMARY KEY,       -- sha256(URL、フラグメント除去後)
  url          text NOT NULL,
  status       text NOT NULL,          -- 'ok' | 'failed'
  title        text,
  description  text,
  image_url    text,
  site_name    text,
  fetched_at   timestamptz NOT NULL
);
```

メッセージ本文の URL に対する Open Graph 情報のキャッシュ (SECURITY.md §14)。メッセージとは結び付けず URL 単位で
持つので、同じリンクが何度貼られても取得は 1 回。成功は 7 日、失敗は 1 日で取り直す。クライアントは表示時に
`GET /link-previews?url=` で取り、端末内でも URL 単位にキャッシュする。iOS はアカウントの端末内 DB (meta
`preview:<url>`、新しい 500 件) に残し、会話を開き直しても (再起動後も) カードを最初から描く。まだ無いリンクの行は
カードと同じ高さの枠を先に出す (カードは中身によらず同じ高さ)。カードが後から来て上の行が動き、開いた会話の
位置が飛んでいた (テスター、2026-10-01)。

M185（docs/LINK_PREVIEWS.md）から、外部のリンクのカードは「メッセージ・ドライブのリンクでない最初のリンク」に出し、送った人が
消したカード（`messages.hidden_previews` にキー）は出さない。このサーバのメッセージのリンク（`/m/<id>`）のカードは
`link_previews` を使わず、`POST /messages/previews` が読む人の権限でメッセージの抜粋を返す（キャッシュは端末だけ）。

### audit_logs (M10)

```sql
CREATE TABLE audit_logs (
  id           bigserial PRIMARY KEY,
  actor_id     uuid REFERENCES users(id),
  actor_role   varchar(16),        -- M142 (移行 0103): 記録した時点の actor のロール (actor なしは NULL)
  action       text NOT NULL,      -- 'user.create' | 'user.deactivate' | 'user.reset_password' | 'session.revoke' | ...
  target_type  text,
  target_id    uuid,
  details      jsonb,
  ip           inet,
  created_at   timestamptz NOT NULL DEFAULT now()
);
```

### calls / call_participants (アプリ内通話、M130、docs/CALLS.md)

```sql
CREATE TABLE calls (
  id                 uuid PRIMARY KEY,                    -- UUIDv4。LiveKit の部屋の名前 (推測されても入れない。入るのはトークン)
  channel_id         uuid NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  message_id         uuid UNIQUE REFERENCES messages(id) ON DELETE SET NULL, -- 「🎧 通話を始めました」のメッセージ (始めたトランザクションで入れる)
  started_by         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  started_at         timestamptz NOT NULL DEFAULT now(),
  ended_at           timestamptz,                         -- NULL = 通話中
  end_reason         text,                                -- 'empty' (LiveKit が部屋を閉じた) | 'reconciled' (突き合わせで無かった) | 'archived' | 'admin'
  peak_participants  integer NOT NULL DEFAULT 0,          -- 同時に居た最大の人数
  participant_count  integer NOT NULL DEFAULT 0           -- 一度でも入った人の数 (重複なし)
);
CREATE UNIQUE INDEX calls_channel_open_uidx ON calls (channel_id) WHERE ended_at IS NULL;  -- 会話ごとに通話中は 1 つ
CREATE INDEX calls_open_idx ON calls (started_at) WHERE ended_at IS NULL;

CREATE TABLE call_participants (
  id           uuid PRIMARY KEY,                          -- UUIDv7
  call_id      uuid NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  livekit_sid  text NOT NULL UNIQUE,                      -- LiveKit の参加者の sid。webhook の重複・順序の入れ替わりを吸収する
  joined_at    timestamptz NOT NULL,
  left_at      timestamptz,                               -- NULL = 通話の中
  left_reason  text CHECK (left_reason IN ('left', 'reconciled', 'ended'))
                                                          -- 移行 0105。閉じた理由（CALLS.md §3.3。0105 より前に閉じた行は NULL）
);
CREATE INDEX call_participants_open_idx ON call_participants (call_id) WHERE left_at IS NULL;
CREATE INDEX call_participants_call_idx ON call_participants (call_id, user_id);
```

`call_participants` は LiveKit の接続ごとに 1 行 (同じ人が抜けて戻ると 2 行)。通話が終わると、通話のメッセージに
`message.updated` (change `call`、新しい seq) で終わった時刻・長さ・人数が載る。

### workspace_identity (デプロイの識別子、WORKSPACES.md)

```sql
CREATE TABLE workspace_identity (
  singleton   boolean PRIMARY KEY DEFAULT true CHECK (singleton),  -- 常に 1 行
  id          uuid NOT NULL,          -- migration 0034 で gen_random_uuid()
  created_at  timestamptz NOT NULL DEFAULT now()
);
```

`GET /api/v1/server` とプッシュのペイロードで `workspace_id` として返す。クライアントはこの値で
通知をワークスペースに振り分ける。データなのでバックアップ / 復元で保たれる。行が無ければ起動時に作る。

### workspace_settings (ワークスペースの設定、M88、docs/MEMBERSHIP.md §3)

```sql
CREATE TABLE workspace_settings (
  singleton                 boolean PRIMARY KEY DEFAULT true CHECK (singleton),  -- 常に 1 行 (0071 で作る)
  show_membership_messages  boolean NOT NULL DEFAULT true,   -- 「参加・退出の表示」
  preview_before_join       boolean NOT NULL DEFAULT true,   -- 「参加前にチャンネルの中を見られる」(M27 のプレビュー)
  default_channel_ids       uuid[],                          -- M90 (0073) 「既定のチャンネル」、順序付き。NULL = 一度も保存していない
  icon_key                  text,                            -- M93 (0074) ワークスペースのアイコン (オブジェクトストアの `workspace-icon/<uuid7>`、256 px の PNG)。NULL = 無し (頭文字のタイル)
  meeting_base_url          text,                            -- M117 (0091) 通話の会議サービス。M130 (0097) で既定を外し、値をすべて NULL にした (使わない。M136 で列を消す)
  in_app_calls_enabled      boolean NOT NULL DEFAULT true,   -- M130 (0097) 「アプリ内通話」。サーバに LiveKit の設定がある時だけ効く (docs/CALLS.md)
  mcp_enabled               boolean NOT NULL DEFAULT false,  -- M195-1 (0134) 「AI とつなぐ（MCP）」。false: /mcp とトークンの作成を断る (docs/MCP.md §2)
  mcp_allow_private         boolean NOT NULL DEFAULT false,  -- M195-1 (0134) 非公開チャンネル・DM・グループ DM も MCP の道具に出す
  default_desktop_places    jsonb,                           -- M258 (0162) Desktop / Web のアイコン列の既定 {items: [{key, place}]}。NULL = アプリの既定 (docs/MOBILE_UI.md §35.6)
  updated_at                timestamptz NOT NULL DEFAULT now(),
  updated_by                uuid REFERENCES users(id) ON DELETE SET NULL
);
```

行が無ければ既定値 (両方 true) として読む (古いバックアップの復元)。`PATCH /admin/workspace-settings` が無ければ作る。
変更は監査ログと `workspace.settings_updated` イベント。bootstrap の `workspace_settings` で全員に返す。
`default_channel_ids` は管理者の GET / PATCH だけに出る (bootstrap には入れない)。外部キーは無く (配列)、使う時に
公開・未アーカイブでないものを飛ばす (MEMBERSHIP.md §6)。
`icon_key` はキーの最後の部分 (アップロードごとの uuid7) を版 `icon_version` として、`GET /server` (認証不要)・bootstrap・
イベントに出す。画像は `GET /server/icon` (認証不要。WORKSPACES.md §3.4)。
`default_desktop_places` (M258) は bootstrap・イベントの `workspace_settings` にそのまま出す (全員。読めない形の値は null)。
各人の `users.desktop_places` で置いていない項目だけがこれに従う (docs/MOBILE_UI.md §35.6)。
`in_app_calls_enabled` (M130) は bootstrap・イベントの `workspace_settings` に `in_app_calls: {enabled, video, screen_share}`
として出す (`enabled` = この値 かつ サーバに LiveKit の設定がある)。M117 の `calls_enabled` はいつも false、
`meeting_base_url` はいつも null で出す (公開済みの M117 のクライアントのため。docs/CALLS.md §11)。
`mcp_enabled` / `mcp_allow_private` (M195-1) は bootstrap・イベント・管理者の GET / PATCH に出す (端末の設定の一覧が
「AI とつなぐ（MCP）」を出し入れする)。変えられるのは管理者だけ (`workspace.settings`)。

### mcp_tokens（MCP のアクセストークンと OAuth の接続、M195-1・M195-2、docs/MCP.md §4・§11、移行 0134・0135）

```sql
CREATE TABLE mcp_tokens (
  id             uuid PRIMARY KEY,                       -- UUIDv7
  user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind           varchar(16) NOT NULL DEFAULT 'personal' CHECK (kind IN ('personal', 'oauth')),  -- 0135 で oauth
  name           varchar(80) NOT NULL,                   -- personal: 本人が付けた名前。oauth: クライアントの名前
  scope          varchar(16) NOT NULL CHECK (scope IN ('read', 'read_write')),
  token_hash     bytea UNIQUE,                           -- personal: SHA-256(`tlp_…`)。oauth: NULL (mcp_oauth_tokens)
  created_at     timestamptz NOT NULL DEFAULT now(),     -- oauth: 接続した (コードを交換した) 時刻
  expires_at     timestamptz NOT NULL,                   -- personal: 作成 + 30 / 90 / 365 日。oauth: リフレッシュのたびに +90 日、作成 + 365 日まで
  last_used_at   timestamptz,                            -- 最後の要求 (1 分に 1 回まで進める)
  revoked_at     timestamptz,
  revoke_reason  varchar(32),                            -- user | password_changed | admin | anonymized | merged (M242) | client | refresh_reuse | code_reuse
  client_pk      uuid REFERENCES mcp_oauth_clients(id) ON DELETE CASCADE,  -- 0135。oauth: どのクライアント
  resource       varchar(512),                           -- 0135。oauth: 発行した対象 (`<base>/mcp`、RFC 8707)
  CHECK ((kind = 'personal' AND token_hash IS NOT NULL AND client_pk IS NULL)
      OR (kind = 'oauth' AND token_hash IS NULL AND client_pk IS NOT NULL AND resource IS NOT NULL))
);
CREATE INDEX mcp_tokens_user_active_idx ON mcp_tokens (user_id) WHERE revoked_at IS NULL;
```

取り消した行は残す（監査ログの `target_id` が指す）。1 人が同時に持てるのは期限内で取り消していない個人のトークン 10 個
（`MCP_MAX_TOKENS_PER_USER`）と OAuth の接続 20 個（`MCP_MAX_OAUTH_CONNECTIONS_PER_USER`）。道具の呼び出しの記録は
`audit_logs`（`action = mcp.tool_call`、本文なし）。取り消し（`revoke_all_in_tx`）は種類を問わずその人の行すべて。

### mcp_oauth_clients / mcp_oauth_requests / mcp_oauth_tokens（MCP の OAuth、M195-2、docs/MCP.md §11、移行 0135）

```sql
CREATE TABLE mcp_oauth_clients (
  id                   uuid PRIMARY KEY,                -- UUIDv7
  client_id            varchar(512) NOT NULL UNIQUE,    -- cimd: 文書の https の URL。dcr: `tlc_…` (こちらが発行)
  kind                 varchar(8) NOT NULL CHECK (kind IN ('cimd', 'dcr')),
  name                 varchar(80) NOT NULL,            -- クライアントの自己申告 (制御文字を除く)
  redirect_uris        jsonb NOT NULL,                  -- 文字列の配列 (cimd: 文書から、dcr: 登録から)
  created_at           timestamptz NOT NULL DEFAULT now(),
  last_used_at         timestamptz,                     -- 最後に接続が作られた時刻。dcr で NULL のまま 30 日で消す
  metadata_expires_at  timestamptz                      -- cimd: 文書を取り直す時刻 (5 分〜1 日)
);
CREATE INDEX mcp_oauth_clients_unused_idx ON mcp_oauth_clients (created_at) WHERE kind = 'dcr';

CREATE TABLE mcp_oauth_requests (                       -- /oauth/authorize の要求と、許可されたらそのコード
  id               uuid PRIMARY KEY,                    -- uuid4 (同意の画面の URL /connect/<id>)
  client_pk        uuid NOT NULL REFERENCES mcp_oauth_clients(id) ON DELETE CASCADE,
  redirect_uri     text NOT NULL,
  state            text,                                -- 1024 字まで。そのまま返すだけ
  code_challenge   varchar(64) NOT NULL,                -- PKCE S256
  resource         varchar(512) NOT NULL,               -- `<base>/mcp`
  scope            varchar(16) NOT NULL,                -- 求められた範囲: read | read_write
  created_at       timestamptz NOT NULL DEFAULT now(),  -- 1 日で消す
  expires_at       timestamptz NOT NULL,                -- 答える期限 (10 分)
  decided_at       timestamptz,
  decision         varchar(8),                          -- approved | denied
  user_id          uuid REFERENCES users(id) ON DELETE CASCADE,
  granted_scope    varchar(16),                         -- 本人が許した範囲
  code_hash        bytea UNIQUE,                        -- SHA-256(コード)
  code_expires_at  timestamptz,                         -- 許可 + 2 分
  code_used_at     timestamptz,                         -- 1 回だけ
  token_id         uuid REFERENCES mcp_tokens(id) ON DELETE SET NULL  -- コードで作った接続 (2 回目で取り消す)
);
CREATE INDEX mcp_oauth_requests_created_idx ON mcp_oauth_requests (created_at);

CREATE TABLE mcp_oauth_tokens (                         -- 発行したアクセスとリフレッシュの組 (1 回の発行に 1 行)
  id                 uuid PRIMARY KEY,                  -- UUIDv7
  token_id           uuid NOT NULL REFERENCES mcp_tokens(id) ON DELETE CASCADE,  -- 接続 (kind 'oauth')
  access_hash        bytea NOT NULL UNIQUE,             -- SHA-256(`tla_…`)
  access_expires_at  timestamptz NOT NULL,              -- 発行 + 1 時間 (接続の期限まで)
  refresh_hash       bytea NOT NULL UNIQUE,             -- SHA-256(`tlr_…`)。有効なのは接続の expires_at まで
  refresh_used_at    timestamptz,                       -- 交換した時刻。また来たら再利用 (30 秒の再送だけ例外)
  created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX mcp_oauth_tokens_token_idx ON mcp_oauth_tokens (token_id);
```

使用済みの組は、作ってから 90 日を過ぎたらその接続のリフレッシュのときに消す（それより古いリフレッシュトークンは
どのみち期限切れ）。クライアントにはユーザーへの外部キーが無い（テストの TRUNCATE の一覧に入れる）。

### attendance_*（在室状況、M140、docs/PRESENCE.md §2）

移行 0100。`attendance_settings`（1 行。`enabled` 既定 false、`personal_rule` nobody / everyone / admins / groups と
`personal_group_ids`、`log_retention_days` 既定 365・0 = 消さない）、`attendance_states`（`owner_id` NULL = ワークスペースの
状態、ほかはその人の状態。`label` 40 文字、`icon`（移行 0101。apps/shared/attendance-icons.json の鍵、NULL 可）、`emoji`（アイコンを出せない
端末の代わり）、`color` は text-emoji.json の色の鍵、`kind` in_room / on_site / off_site /
gone、`position`、消すと `archived_at`）、`attendance_current`（1 人 1 行：`state_id`・`since`（この状態になった時刻）・`changed_at`（移行 0104。最後に受け付けた変更の時刻。
メモだけの変更でも進み、受信 API の古さの比較に使う）・`note`・`source` app / admin /
integration / auto・`actor_id`・`integration_id`）、`attendance_log`（追記だけ。保持日数を過ぎたら毎日の整理で消す）、
`attendance_integrations`（`url`・`secret_name`（鍵のファイル名。秘密そのものは DB に入れない）・`token_hash`（受信トークンの
SHA-256）・`enabled`）、`attendance_deliveries`（送信 Webhook の配送。id = `delivery_id`、`(outbox_event_id, integration_id)`
が一意、`status` pending / delivered / failed / superseded、30 日で消す）。

- 変更は `attendance_current` の更新・`attendance_log` の追記・outbox の `attendance.updated` を 1 トランザクションで書く。
  同じ人の変更は `pg_advisory_xact_lock` で順に並べる。状態もメモも同じなら何も書かない。
- 状態の名前は、消していない同じ範囲で大文字小文字を区別せず一意（個人の名前はワークスペースの名前とも重ならない）。
- 匿名化（`admin.anonymize`）でその人の今の値・記録・個人の状態・配送を消す（`attendance.forget_in_tx`）。無効化だけなら行は残り、ボードから外れる。
  M240 から普段の部屋（`attendance_prefs` の行）も消す。
- **場所（M240、移行 0152、docs/PRESENCE.md §12）**：`attendance_states.place varchar(20)`（ワークスペースの状態の部屋・キャンパスの
  短い名前（「日立」）。前後の空白を落とし、空は NULL。個人の状態は常に NULL）。分類 `in_room` の消していない状態の場所が 2 種類以上の
  とき、端末が「在室 n 人」を場所ごとに分ける。`attendance_prefs`（`user_id` PK → users ON DELETE CASCADE、`home_place varchar(20)`
  （普段の部屋。ワークスペースの状態の場所に大文字小文字を区別せず合わせ、その状態の書き方で保存。NULL = 指定なし）、`updated_at`）。
  行が無い人は指定なし。状態の場所が後で変わっても `home_place` は残る（端末はどの場所にも無い名前なら管理者の並びのまま）。

### action_*（操作ボタン、M143、docs/ACTIONS.md §3）

移行 0106。`action_settings`（1 行。`enabled` 既定 false、`show_on_attendance` 既定 false、`log_retention_days` 既定 365・0 = 消さない）、
`actions`（`name`・`group_label` 40 文字、`icon`（attendance-icons.json の鍵）・`emoji`、`action_key`（中継に送る鍵）、`url`（https の公開の
URL）、`secret_name`（署名の鍵のファイル名。秘密そのものは DB に入れない）、`confirm`・`confirm_text`、押せる人 `allowed_roles`（admin /
manager / member）・`allowed_group_ids`・`allowed_user_ids`（配列。どれかに当てはまる人。ゲストとボットはいつも不可）、`notice_channel_id`
（成功を知らせる会話、ON DELETE SET NULL）、`enabled`、`position`）、`action_invocations`（押した 1 回とテスト送信。id = `invoke_id`、
`UNIQUE (user_id, client_invoke_id)`、`kind` invoke / test、`status` pending / succeeded / failed、`status_code`・`error`・`message`・`latency_ms`。
ボタンを消すと一緒に消え、保持日数を過ぎたら定期の整理で消す）。

- 押すと `pending` の行を書いてコミットし、トランザクションの外で中継を 1 回呼び、結果・監査（`action.invoked`）・任意の通知を 1 トランザクションで書く。outbox は使わない（再送しないため）。
- 匿名化（`admin.anonymize`）でその人を全ボタンの `allowed_user_ids` から外す（`actions.forget_in_tx`）。押した記録は残る。
- 移行 0107：`actions.provides_status`（boolean、既定 false）。組（`group_label`、無ければボタン自身）の状態をこのボタンの中継に尋ねる。組に 1 つまでをサーバが確かめる（`409 action_status_source_taken`）。状態の答えは DB に残さない（プロセスの中で 30 秒覚えるだけ。ACTIONS.md §12）。

### site_gate_settings / sites / site_links（外部サイトの門番、M255・M256、docs/SITE_GATE.md §4、移行 0159・0161）

`site_gate_settings`（1 行。無ければ既定：オフ）：`enabled`、`base_url`（門番のアドレス。https、末尾の `/` なし）、`key_id`・
`key_created_at`（門番の鍵を `SECRET_KEY` から導く id。**鍵そのものは保存しない**）、`allow_guests`（既定 true）、`session_hours`
（1〜336 時間＝14 日、既定 24）、`updated_at`・`updated_by`（ON DELETE SET NULL）。`sites`：`folder`（門番の下の最初の階層。一意で、サービスが
大文字小文字を無視しても重ならないことを確かめる）、`owner_id`（ON DELETE CASCADE）、`public`（既定 false）、`created_at`・`updated_at`・
`updated_by`。登録の無いフォルダは非公開（Taylis のアカウントがある人だけ）。`site_links`（共有リンク、M256、移行 0161）：`site_id`
（ON DELETE CASCADE）、`label`（誰あてか、60 文字まで）、`expires_at`（null で期限なし）、`created_at`・`created_by`（ON DELETE SET NULL）。
リンクそのもの（行の id への門番の鍵の署名）は保存しない。止めると行を消す。1 サイト 50 本まで（サービスが確かめる）。

### lending_*（備品の台帳と貸し出し、M167〜M169、docs/LENDING.md §4、移行 0123〜0125）

移行 0123（L1）と 0124（L2、貸し出し `lending_loans`）と 0125（L3、知らせ `lending_notices` と見守り `lending_watches`）。列と制約は LENDING.md §4.1 のとおり。

- `lending_settings`：1 行（無ければ既定値でオフ）。`enabled`（既定 false）、`keeper_ids`（備品係、uuid の配列 20 人まで。外部キーは無く、
  使うときに有効な人（admin・manager・member）だけを数える）、`default_max_days` 14（1〜365）、`max_extensions` 2（0〜10）、
  `keeper_overdue_days` 3（1〜30）、`notice_minute` 540（0〜1439）、`tz` 'Asia/Tokyo'、`updated_at`・`updated_by`。
- `lending_categories`：50 個まで。`name`（40 文字）と `name_key`（NFC + casefold、UNIQUE）、`position`（0 から詰めて並べ直す）、
  `requires_permission`（分類の備品の既定）、`max_days`（NULL = 設定の既定）。外部キーで users を指さないので、テストの TRUNCATE に名前で入れる。
- `lending_items`：2,000 個まで（廃棄を含む）。`category_id`（ON DELETE RESTRICT：備品が 1 つでも残る分類は消せない）、`code` と `code_key`
  （NFC + casefold、前後の空白を除く。部分一意索引 `lending_items_code_uniq` は廃棄していないものの中だけ）、`location`、`notes`（2,000 字）、
  `photo_attachment_id`（ON DELETE SET NULL）、`status`（available / on_loan / in_repair / retired、CHECK）と `status_note`（200 字。
  貸出可に戻すと空にする）、`requires_permission`・`max_days`（NULL = 分類 → 設定の既定）、`current_loan_id`（`status = 'on_loan'` のときだけ。
  CHECK。0124 から `lending_loans(id)` への外部キー、DEFERRABLE INITIALLY DEFERRED）。
- `lending_item_events`：備品ごとの履歴（id は UUIDv7 で、`GET /lending/items/{id}/history?before=` のカーソル）。`kind` は L1 で
  created・updated（`details.fields` と、短い項目の `changes {from, to}`。メモと写真は項目名だけ）・status（`details {from, to, note}`）。
  L2 で borrowed（`details {due_on}`、教員が自分で借りたら `self_approved: true`）・extended と due_changed（`details {from, to}`。
  due_changed は備品係が変えたもの）・returned（`details {condition, by_keeper}`）。L3 で permission_denied と permission_confirmed
  （`details {from, to}`、教員の判断。一言は貸し出しの行の `permission_note` と監査に）。`loan_id` は 0124 から `lending_loans(id)` への外部キー。
  貸し出しの目的・許可した教員・返却のメモは入れない。備品を消すと一緒に消える（消せるのは貸し出しの行が 1 つも無い備品だけ）。
- `lending_loans`（0124）：貸し出し。`item_id`（ON DELETE RESTRICT）・`borrower_id`・`client_request_id`（端末が作る冪等のキー）・
  `status`（active / returned）・`borrowed_at`・`due_on` と `original_due_on`（`lending_settings.tz` の日付）・`extension_count`（本人の延長だけ
  数える）・`purpose`（200 字）・`permission_required`（借りた時点の値）・`approver_id`・`permission_state`（NULL / claimed / confirmed / denied。
  L3 の `POST /lending/loans/{id}/permission` が confirmed / denied を書く）・`permission_decided_at`・`permission_note`・`returned_at`・`returned_by`・`return_condition`（ok / issue）・`return_note`
  （500 字）。CHECK は §4.1 の 5 つ。部分一意索引 `lending_loans_active_uniq (item_id) WHERE status = 'active'`（貸出中は備品に 1 つ。備品の行の
  `FOR UPDATE` の後ろの最後の守り）、一意索引 `lending_loans_request_uniq (borrower_id, client_request_id)`（送り直しは同じ行）、
  `lending_loans_borrower_idx`・`lending_loans_due_idx`（貸出中の返す日、L3 の worker）・`lending_loans_item_idx`（最近の貸し出し）。消さない。
  users への外部キーは ON DELETE を付けない（匿名化でも行は残る）ので、テストの TRUNCATE に名前で入れる。0124 の downgrade は貸出中の
  備品を available に戻してから表を落とす（履歴の `loan_id` は値だけ残る）。
- `attachments.lending_item_id`（ON DELETE SET NULL、部分索引）：備品の写真（`status = attached`、`message_id`・`channel_id` などは NULL）。
  読めるのは機能が有効な間の人（admin・manager・member）だけ（`get_for_access` の枝、§「attachments」）。写真を替える・外す・備品を消すと
  前の添付は `deleted` になり、添付の GC がバイト列を消す。0123 の downgrade は写真の添付を `deleted` にしてから列を落とす。
- `lending_notices`（0125）：アクティビティの項目（種類 `lending`、`reservation_notices` と同じ形）。`user_id`（ON DELETE CASCADE）・`item_id`・
  `loan_id`（どちらも ON DELETE CASCADE、備品係の朝のまとめは両方 NULL）・`key`（200 字。LENDING.md §8.2 の表のキー：`permission:<loan>`・
  `denied:<loan>`・`due:<loan>:<due_on>:<n>`・`overdue:<日付>`・`issue:<loan>`・`returned_by_keeper:<loan>`・`due_changed:<loan>:<due_on>`・
  `watch:<item>:<loan>`・`watch:<item>:repair:<履歴の id>`）・`role`（borrower / approver / keeper / watcher、CHECK）・`text`（受け取る人の言語、
  M115）・`at`・`done_at`・`done_by`（教員の作業 `permission:<loan>` だけ。判断したとき、返却から 14 日を過ぎたとき）。UNIQUE `(user_id, key)`
  （1 人 1 キー 1 回。worker が 2 つ動いても 1 回）、索引 `lending_notices_user_idx (user_id, at DESC)`。
- `lending_watches`（0125）：「返却されたら知らせる」。主キー `(item_id, user_id)`（どちらも ON DELETE CASCADE）・`created_at`。返却（か修理中 →
  貸出可）で全員に知らせて消す。自分が借りたときに自分の行を消す。
- 匿名化（`admin.anonymize`）でその人を `keeper_ids` から外す（`lending.forget_in_tx`）。

### import_refs (移行元の対応、M18・M87・M125)

```sql
CREATE TABLE import_refs (
  source      varchar(32) NOT NULL,   -- 'mattermost' | 'slack' | 'notion' | 'nextcloud' (M164)
  kind        varchar(16) NOT NULL,   -- 'user' | 'channel' | 'post' | 'file' | 'emoji' | 'bot_as_person' | 'drive_item' (M164) …
  source_id   varchar(64) NOT NULL,   -- 移行元の id (Mattermost の 26 文字の id、Slack は下記)
  target_id   uuid NOT NULL,          -- 作った行 (users / channels / messages / attachments / custom_emoji) の id
  created_at  timestamptz NOT NULL DEFAULT now(),
  source_version varchar(40),         -- M212: Notion の同期が最後に読んだ版（last_edited_time）。'deleted' は Notion から消えたと報告済み
  PRIMARY KEY (source, kind, source_id)
);
```

M212（docs/NOTION_SYNC.md N3・N6）：Notion の zip の取り込み（M125）と API の同期は `source = 'notion'` の行を共有する
（ページ・データベース・行は 32 桁の Notion の id、`kind = 'page'`）。同期はページ・行・データベースの `last_edited_time` を
`source_version` に覚え、変わったものだけ読み直す。取り込みが書いた行（`source_version` が NULL）は次の同期で読み直す。
同期が取ってきたファイルは `kind = 'file'`、`source_id` は「ページの id:f:ブロックと保存先のハッシュ」（64 文字まで）。
M222（WIKI.md §34.12）：同期が作ったビューは `kind = 'view'`（`source_id` は Notion のビューの 32 桁、`target_id` はデータベースの
ページ、`source_version` は Taylis のビューの id。Taylis で消したビューを作り直さないため）、リンクされたデータベースは
`kind = 'linked'`（`source_id` はページの `child_database` の 32 桁、`target_id` は元のデータベース、`source_version` は
ページだけのビューの id か空）。
M227（WIKI.md §34.20、NOTION_SYNC.md §4.12）：同期が移したコメントのスレッドは `kind = 'comment_thread'`（`source_id` は
Notion の `discussion_id` の 32 桁、`target_id` はスレッドの最初のコメント（`wiki_comments.id = thread_id`）、`source_version` は
空か、同期が解決にしたとき `r:<解決の時刻のマイクロ秒>`）、コメントは `kind = 'comment'`（`source_id` は Notion のコメントの
32 桁、`target_id` は `wiki_comments.id`、`source_version` は書いた本文の SHA-256 の先頭 16 桁：Taylis で直されたかの印）。
ページの `source_version` の末尾の `n`（`…#4n`）は「そのページのコメントをまだ全部は読めていない」（コメントを読める回がもう一度読む）。

移行 (`app.cli import-mattermost`、infra/README.md「Mattermost からの移行」) で作った行ごとに 1 行。もう一度
実行すると、ここにある移行元の行は飛ばす (後から増えた投稿だけを足す)。外部キーは張らない (移行元ごとに
指す表が違う)。移行の対応付け:

- **messages**: 作成順に、そのチャンネルの次の seq を振る (`seq = updated_seq`)。返信は親の `reply_count`・
  `last_reply_at`・`updated_seq` を通常の投稿と同じく進める。`id` は移行元の作成時刻の UUIDv7
  (`uuid7_at`)、`client_msg_id` は移行元の id から決まる UUIDv5 (再実行でも同じ)。`created_at`・`edited_at` は
  移行元の時刻、ピン留めは `pinned_at = created_at`、`pinned_by = 投稿者`。本文の `@名前` は `<@user_id>`、
  `@channel` / `@all` は `<!channel>`、`@here` は `<!here>` に置き換え、`mentioned_user_ids` / `mention_all`
  は置き換えた本文から求める。移行元が削除した投稿とシステムメッセージは読み込まない。
- **attachments**: `status = 'attached'`、id は移行元の id から決まる UUIDv5 (再実行で同じキーに書く)。
  `content_type` はアップロードと同じく中身から判定する。
- **reactions**: カスタム絵文字は `:name:`、標準の絵文字は文字そのもの (クライアントが送る形)。
- **read_states / thread_follows**: 読み込んだメッセージは全メンバーが既読 (`last_read_seq = last_seq`)、
  スレッドの参加者 (親の投稿者と返信した人) はフォローして既読。
- **users**: 移行元の人は、指定・前回の移行・同じメールアドレスの順で既存のアカウントに対応付け、それ以外で
  投稿かリアクションのある人は無効化済みのアカウント (bot は `role = 'bot'`) を作る。M91 (Slack): メールアドレスは
  `--email-domain-map FROM=TO` で替えてから照合・保存する (移行元のアドレスは結果の表にだけ出し、アカウントにも
  import_refs にも残さない。作成の監査ログの `details.source_id` で移行元の人が分かる)。`--activate-domain` の
  ドメインのふつうのメンバー (ゲスト・bot・削除済みでない) は**有効**でパスワード無しのアカウント (Google でログインが
  アドレスで結び付ける。投稿が無くても読み込むチャンネルのメンバーなら作る)、Slack のゲスト (`is_restricted` /
  `is_ultra_restricted`) は `role = 'guest'` の無効化済み。新しい人のユーザー名はアドレスの @ の前 (学籍番号)。

Nextcloud (M164、`app.cli import-nextcloud`、docs/DRIVE.md §15・§24) は `source = 'nextcloud'`、`kind = 'drive_item'`、
`source_id` は「Nextcloud の人・Nextcloud のパス全体・対応表の規則の target」の SHA-256 (16 進 64 文字)、`target_id` は
`drive_items.id` (フォルダとファイル)。取り込んだ版は `drive_file_versions.source = 'import'`。

Slack (M87、`app.cli import-slack`、infra/README.md「Slack からの移行」) も同じ表と同じ規則で、`source = 'slack'`。
Slack のメッセージには全体で一意の id が無いので、`source_id` は次の形にする (スキーマは変えない):

| kind | source_id |
| --- | --- |
| user | Slack のユーザー id (`U…` / `W…`)。users.json に無い bot は `bot:<bot_id>` (bot_id も無ければ `bot:name:<表示名>`) |
| user / bot_as_person | `--bot-as` の bot: `bot-as:<名前>` → 投稿を受け持つ人。`user` はどの「先」でも (M92 は `new:` だけだった)、`bot_as_person` は既存の人・Slack の人のとき (`new:` で作った人と区別する)。再実行で「先」が別の人になると止まる (REVIEW-v0.1.30 #2、infra/README.md) |
| channel | Slack のチャンネル id (`C…`、非公開 `G…`、DM `D…`) |
| post | `<チャンネル id>:<ts>` (ts は `1714521600.000100` の形) |
| file | `<post の source_id>:<ファイル id>` (同じファイルが複数のチャンネルに共有されても別の添付になる) |
| emoji | 絵文字名 (`--emoji-dir` から作ったカスタム絵文字) |

`created_at` は `ts` (秒.マイクロ秒) をそのまま使い、並びも `ts` 順。`thread_broadcast` は `also_in_channel = true` の
返信、ピン留めの `pinned_by` は channels.json の `pins` にある人 (無ければ投稿者)。リアクションの時刻は Slack の
書き出しに無いので、メッセージの時刻。

Notion（M125、`app.cli import-notion`、docs/WIKI.md §6・§21）も同じ表で `source = 'notion'`。作るのはドキュメントの
ページ（`wiki_pages`、版は `kind = 'import'`、作者は実行した管理者）と添付（`attachments.page_id`）。

| kind | source_id | target_id |
| --- | --- | --- |
| page | ページ・データベース・行の Notion の id（32 桁の 16 進）。長い本文の続きのページは `<id>:cont:<n>` | wiki_pages |
| row | ページの無い CSV の行：`<データベースの id>:csv:<題名のハッシュ>:<同じ題名の何番目か>` | wiki_pages |
| file | `<ページの source_id>:<ファイルのパスのハッシュ>` （埋め込み画像は `…:data:<中身のハッシュ>`。同じファイルを 2 つのページがリンクすると別の添付） | attachments |

## 4. 代表的なクエリ

履歴 (上スクロール。カーソルは `seq`。トゥームストーンは含めない):

```sql
SELECT * FROM messages
WHERE channel_id = $1 AND (parent_id IS NULL OR also_in_channel) AND deleted_at IS NULL AND seq < $before_seq
ORDER BY seq DESC LIMIT $limit;
```

差分同期 (トゥームストーンを含める):

```sql
SELECT * FROM messages
WHERE channel_id = $1 AND updated_seq > $since_seq
ORDER BY updated_seq ASC LIMIT $limit;
```

差分の応答には reactions と attachments を JOIN して埋める。履歴・差分どちらも、応答に含める
`channel.last_seq` は **メッセージより先に読む** (SYNC_PROTOCOL.md §4.3)。

検索 (M9、M19 で書き換え。権限フィルタは必ず付ける)。本文と添付のファイル名は別々の枝で、それぞれの PGroonga
索引で探し、UNION ALL でまとめる (1 つの条件 `body &@~ q OR EXISTS (filename &@~ q)` ではどちらの索引も使えず、
46.5 万件で 1.4〜6 秒かかり、点数が常に 0 で「関連度順」が新しい順になっていた。書き換え後は 7〜140 ms):

```sql
SET LOCAL enable_seqscan = off;              -- PGroonga は索引で見つけた行にしか点数を付けない
SET LOCAL statement_timeout = 5000;          -- 設定 search_timeout_ms。超えたら 503 search_timeout
WITH body_hits AS MATERIALIZED (             -- 本文の語だけを条件に、messages の PGroonga 索引で
  SELECT id, channel_id, sender_id, created_at, deleted_at, type, pgroonga_score(tableoid, ctid) AS score
  FROM messages WHERE body &@~ $q
), named_files AS MATERIALIZED (             -- ファイル名だけを条件に、attachments の PGroonga 索引で
  SELECT message_id, status, pgroonga_score(tableoid, ctid) AS score
  FROM attachments WHERE filename &@~ $q
)
SELECT m.*, hits.score FROM (
  SELECT id, max(score) AS score FROM (
    (SELECT b.id, b.score, b.created_at
       FROM body_hits b WHERE <範囲 (b の列で)>  -- has: / is:thread があるときだけ messages を JOIN し直す
       ORDER BY b.score DESC, b.created_at + interval '0' DESC LIMIT $offset + $limit)
    UNION ALL
    (SELECT m.id, max(f.score), m.created_at
       FROM named_files f JOIN messages m ON m.id = f.message_id
       WHERE f.status = 'attached' AND <範囲> GROUP BY m.id, m.created_at
       ORDER BY 2 DESC, m.created_at + interval '0' DESC LIMIT $offset + $limit)
  ) both_hits GROUP BY id
) hits JOIN messages m ON m.id = hits.id
ORDER BY hits.score DESC, m.created_at DESC, m.id      -- sort=newest なら m.created_at DESC
LIMIT $limit OFFSET $offset;
-- <範囲> = m.channel_id IN (自分のチャンネル) AND m.deleted_at IS NULL AND m.type = 'user'
--          AND 修飾子 (from / after / before / has / is:thread)
```

- 各枝は語だけを条件にした MATERIALIZED の段から始める。範囲の条件を語と並べると、行の少ない表 (始めたばかりの
  ワークスペース) ではチャンネルや送信者の索引から読んで語を後から確かめる計画になることがあり、点数がすべて 0 に
  なった (CI で一度起きた)。本文の段は範囲に使う列を持ち、ヒットを id で読み直さない (読み直すと 5 万件ヒットの語で
  時間が倍になった)。46.5 万件でよくある語が 76 → 100 ms、132 → 159 ms になったほかは変わらず、結果は同じ。
- 各枝は 1 ページ分 (`offset + limit` 件) だけ取る。よくある語は数万件に当たるが、使うのは 1 ページか件数の
  上限 (1,000 + 1) まで。件数も各枝を 1,001 件で打ち切って数える。
- 並べ替えは `created_at` そのものではなく式で行う。`messages_created_idx` を使って新しい順に 1 件ずつ語を
  試す計画になると、まれな語ほど遅くなり点数も 0 になるため (まれな語で 174 ms → 67 ms)。
- 同時に走る検索は 1 プロセスあたり `search_max_concurrent` (既定 4) まで。順番を `search_timeout_ms` 待っても
  取れなければ 503 `search_busy`。遅い検索が DB 接続を使い切って投稿や同期を待たせないため (接続は
  `db_pool_size` 20 + `db_max_overflow` 10)。

検索語の修飾子 (Slack / Mattermost と同じ書き方) はサーバが解釈する: `from:@user`、`in:#channel`、
`before:YYYY-MM-DD`、`after:YYYY-MM-DD`、`on:YYYY-MM-DD`。日付は呼び出し側のタイムゾーン
(`tz_offset_minutes`) の 0 時を境にし、Slack と同じく `before` / `after` はその日を含まない。
名前は呼び出し側が見えるユーザー / チャンネルだけに解決し、解決できない修飾子は推測せず
`filters.unresolved` に返して結果を空にする。修飾子だけの検索は新しい順の一覧 (score 0) になる。
M15h で内容の条件を足した (Slack と同じ語): `has:file` (`has:attachment`)、`has:link` (本文に http(s):// を含む)、
`has:pin`、`has:reaction`、`has:poll`、`is:thread` (スレッドの返信と、返信のある親)。複数書くと AND。
理解した条件は `filters.has` / `filters.is_thread` に返し、知らない語 (`has:video` など) は `unresolved` に入れる。
投票の無いメッセージの `poll` は JSON の null (SQL の NULL ではない) なので、`has:poll` は `jsonb_typeof(poll) = 'object'` で判定する。

キャンバスの検索 (`GET /search/canvases`、M42、CANVAS.md §4.8)。メッセージと同じく語だけを条件にした MATERIALIZED の段から入り、
索引 `canvases_search_idx` を必ず使う (テストで EXPLAIN を確かめる):

```sql
WITH canvas_hits AS MATERIALIZED (
  SELECT id, channel_id, created_by, updated_by, updated_at, deleted_at, pgroonga_score(tableoid, ctid) AS score
  FROM canvases WHERE ARRAY[title::text, body] &@~ $q::text     -- 語は text として渡す (配列の隣で配列に化けないように)
)
SELECT c.*, h.score FROM canvases c JOIN (
  SELECT id, score FROM canvas_hits
  WHERE channel_id IN (自分がメンバーの会話。DM を含み、参加していない公開チャンネルは含まない)
    AND deleted_at IS NULL AND 修飾子 (from: = 作成者か最終更新者、after / before / on = updated_at)
) h ON h.id = c.id
ORDER BY h.score DESC, c.updated_at DESC, c.id                -- sort=newest なら c.updated_at DESC
LIMIT $limit OFFSET $offset;
```

抜粋 (`snippet`) は LIMIT の後、返すページの分だけ Python で作る: 本文の空白・改行を 1 つの空白にまとめ、最初に現れる
`keywords` の前後 60 字 (切ったところに「…」)。題名だけに当たったときは本文の先頭 120 字。`has:` / `is:` はキャンバスには
無いので `filters.unresolved` に返す (結果は空)。同時実行数・時間切れ・レート制限はメッセージ検索と共有する。

検索画面の絞り込みメニュー (2026-09-27) は語を書き換えずに構造化パラメータで送る: `channel_id`、`from_user_id`、
`after` / `before` (タイムゾーン付き)、`has` (繰り返し可: file / link / pin / reaction / poll)、`is_thread`、
`sort` (`relevance` 既定 / `newest`)。語の修飾子と AND で合わさり、`q` は空でもよい (条件が 1 つも無ければ
`400 empty_query`)。応答の `total` は一致件数 (1000 件で数えるのをやめ、超えたら `total_capped: true`)。

## 5. サイズと保持

| データ | 見積り | 保持 |
| --- | --- | --- |
| messages | 1 行 ≈ 300 B + 本文。100 万件で 1 GB 程度 (インデックス込み) | 無期限。削除はトゥームストーン |
| attachments (オブジェクトストレージ) | 数十 GB | メッセージ削除後、GC がバイト列を削除 (行は残す) |
| outbox_events | 1 日数千行 | 処理済みは 7 日で削除 |
| push_deliveries | 1 日数千行 | 7 日で削除 |
| notification_digest_items (M192) | 止めている間の本人宛てのメンション・DM だけ (一晩で 1 人数件〜数十件) | 止めている状態が終わったら worker が消す |
| sessions / devices | ユーザー × 端末 | 失効 / 無効化から 30 日で削除 |
| user_activity_hours (M116) | 1 人 1 日最大 24 行 (50 人 × 120 日で最大 14 万行、実際はずっと少ない) | 120 日で削除 |
| ai_runs | 1 回ごとに 1 行 (入力は最大 6 万字) | 行は無期限 (費用の記録)。入力の本文は 90 日で消す (M65) |
| provider_keys（M197） | 事業者ごとに 1 行（今は 5 行まで。M212 で notion） | 管理者が消すまで |
| notion_sync_runs（M212） | 同期の回ごとに 1 行（items は 1,000 件まで） | 最近 20 回 |
| message_embeddings（M204、意味検索をオンにしたサーバだけ） | 1 行 ≈ 256 B（ruri の int8）+ 約 60 B。10 万件で 30 MB ほど | メッセージと同じ（削除で消える） |
| ai_task_runs / ai_task_items (M196) | タスクの 1 回ごとに 1 行 / 投稿した論文ごとに 1 行 (週 1 回 5 件で年 260 行) | 行は無期限。run の候補は終わったら、本文と覚える論文は 1 日で消す |
| canvases / canvas_revisions | 版 1 つ ≈ 本文の圧縮後 (約 1 万字で 9.6 KB)。1 時間の自動保存で約 700 版 | キャンバスは無期限 (ゴミ箱は 30 日で完全削除)。版は 24 時間後に整理 (M42) |

## 6. 将来の追加候補 (スキーマ上の置き場所だけ決めておく)

- (実装済み M11c) ピン留めは `messages.pinned_at / pinned_by`、ブックマークは `bookmarks` 表。
- カスタム絵文字: `custom_emoji (name, attachment_id)`。
- 意味検索 / RAG：（実装済み M204）`message_embeddings`（上の節。pgvector ではなく int8 の bytea とアプリのメモリの索引、
  ARCHITECTURE.md D33）。ページとドライブの文字の塊は M207 で `doc_embeddings` として足す。要約や抽出結果は
  `channel_summaries` などの派生テーブルに置き、`messages` は変更しない。
- 既読カーソルを端末別にしたくなった場合: `read_states` に `device_id` を加えた別表にする。現時点では不要。
