# 在室状況（attendance、M140）

メンバーが「在室」「学内」「学外」「帰宅」のような今いる場所をワンタップで切り替え、ワークスペースの全員がボード（誰がどこにいるか）で
見られる機能。外のシステム（研究室や会社の Web サイトの在室ボードなど）と、送信 Webhook と受信 API で双方向に同期できる。

研究室の要望（2026-10-07）から作るが、**汎用の機能**として作る：リポジトリに特定のサイト・人・状態の名前は持たない。既定は
**オフ**で、管理者が有効にする。

**状態**：設計（本書）と、サーバ・Desktop / Web を実装（2026-10-07、移行 0100）。iOS・Android も §9 のとおり実装（2026-10-07）。
マイルストーンの番号 M140 は仮
（並行する作業と重なれば振り直す）。

## 0. 名前（presence と attendance）

`presence` は M11b からオンライン表示（online / away / offline、WS の揮発フレーム `presence`、bootstrap の `presence`）の名前として
使っている。混ざらないよう、この機能はコード・API・イベント・テーブル・ナビの鍵で **`attendance`** と呼ぶ（表示名は「在室状況」）。
本書のファイル名だけ依頼のとおり PRESENCE.md にした。

| 呼び方 | 意味 |
| --- | --- |
| 在席（presence） | 今アプリを開いているか。自動（M11b） |
| 在室状況（attendance） | 本人が選ぶ「今どこにいるか」。本書 |
| ステータス（status_emoji / status_text） | 本人が書く一言と絵文字（M11d）。在室状況とは別に残す |
| ステータスのメニュー（presence の手動の選択） | 本人が選ぶ「オンライン（自動）/ 離席中 / 取り込み中 / オフライン表示」。在席の見え方を変える（§11） |

## 1. 方針

- **1 人 1 行**：今の状態は人ごとに 1 行（`attendance_current`）。変更の履歴は追記だけの記録（`attendance_log`）。
- **状態は 2 種類**：
  - **ワークスペースの状態**：管理者が作る。全員のボタンに出る。
  - **個人の状態**：許された人が自分用に足す（「会議」「出張」など）。本人のボタンにだけ出て、ボードではその人の行に出る。
- **状態の分類 `kind`** は固定の 4 つ。グループ分けと「在室 n 人」の数に使う。名前・絵文字・色はワークスペースのデータ。

  | kind | 意味 | 既定の状態（有効にした管理者の言語で作る） | アイコン | 絵文字 | 色 |
  | --- | --- | --- | --- | --- | --- |
  | `in_room` | その部屋にいる（数える対象） | 在室 / In the room / 在室 | `in_room` | 🟢 | green |
  | `on_site` | 部屋にはいないが敷地内（学内・社内） | 学内 / On site / 校内 | `on_site` | 🏫 | blue |
  | `off_site` | 外出・外で仕事中 | 学外 / Off site / 校外 | `off_site` | 🚶 | purple |
  | `gone` | 今日は終わり・不在 | 帰宅 / Gone home / 已回家 | `gone` | 🏠 | red |

  既定の 4 つは、最初に有効にしたとき状態が 1 つも無ければ作る。そのあとの名前・アイコン・色は管理者が自由に変えられる（翻訳は既定の
  作成のときだけ）。色は 2026-10-07 に学外 orange → purple、帰宅 gray → red に変えた（4 つの色をはっきり分けるため）。**すでに有効に
  したワークスペースの色は変えない**（管理の「在室状況」タブの色の見本で変えられる）。
- **見られる人**：ゲストでない有効なアカウント（ボットを除く）。ゲスト（MEMBERSHIP.md）には見せない（ボードの API は `403 guest_restricted`、
  イベントも届かず、bootstrap は null）。ゲストは自分の在室状況も持たない。ボードに載るのもゲストでない有効な人だけ。
- **変えられる人**：アプリからは本人だけ。管理者は他人のを変えられる（監査 `attendance.set_by_admin`）。外のシステムからは連携の
  トークン（§6）。
- **オフのとき**：データ（状態・今の値・記録・連携）は残すが、ボード・ボタン・Webhook・受信 API は止まる（受信は `409 attendance_disabled`）。
  もう一度有効にすると元の値で戻る。オフにした時点で送っていない配送は取り消し（`cancelled`）、有効に戻しても送らない（§5.1）。

## 2. データ（移行 0100）

```sql
CREATE TABLE attendance_settings (            -- 1 行（無ければ既定値として読む）
  singleton           boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  enabled             boolean NOT NULL DEFAULT false,
  personal_rule       text NOT NULL DEFAULT 'nobody',  -- nobody | everyone | admins | groups
  personal_group_ids  uuid[] NOT NULL DEFAULT '{}',   -- rule = groups のとき（グループのメンバー）
  log_retention_days  integer NOT NULL DEFAULT 365,   -- 0 = 消さない
  updated_at, updated_by
);

CREATE TABLE attendance_states (
  id          uuid PRIMARY KEY,
  owner_id    uuid REFERENCES users(id) ON DELETE CASCADE,  -- NULL = ワークスペースの状態
  label       varchar(40) NOT NULL,
  icon        varchar(32),          -- §2.1 のアイコンの鍵（移行 0101）。無くてもよい
  emoji       varchar(32),          -- Unicode の絵文字か :custom: の名前。無くてもよい（アイコンを出せない端末の代わり）
  color       text NOT NULL,        -- apps/shared/text-emoji.json の色の鍵（gray red orange yellow green blue purple pink）
  kind        text NOT NULL,        -- in_room | on_site | off_site | gone
  position    integer NOT NULL,     -- 並び（ワークスペース・人ごと）
  archived_at timestamptz,          -- 消した状態（使っている人がいても壊さないため、行は残す）
  created_at, updated_at
);
-- 名前は、消していない同じ範囲（ワークスペース全体 / その人）で大文字小文字を区別せず重ならない。
-- 個人の状態の名前はワークスペースの状態の名前とも重ならない（受信 API の名前での対応を一意にするため）。

CREATE TABLE attendance_current (
  user_id        uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  state_id       uuid NOT NULL REFERENCES attendance_states(id),
  since          timestamptz NOT NULL,   -- この状態になった時刻（メモだけの変更では動かない）
  changed_at     timestamptz NOT NULL,   -- 最後に受け付けた変更（状態・メモ）の時刻（移行 0104。§6 の古さの比較に使う）
  note           varchar(100),
  source         text NOT NULL,          -- app | admin | integration | auto
  actor_id       uuid,                   -- 変えた人（本人 / 管理者。連携なら NULL）
  integration_id uuid,                   -- source = integration のとき
  updated_at     timestamptz NOT NULL
);

CREATE TABLE attendance_log (           -- 追記だけ。保持期間（log_retention_days）を過ぎたら消す
  id bigint PRIMARY KEY, user_id, from_state_id, to_state_id, note, at, source, actor_id, integration_id
);

CREATE TABLE attendance_integrations (  -- 外のシステムとの連携（§5・§6）
  id uuid PRIMARY KEY, name varchar(80),
  url text,                 -- 送信先（NULL = 送らない）
  secret_name text,         -- 署名の鍵のファイル名（§5.3。NULL = 送らない）
  token_hash bytea UNIQUE,  -- 受信のトークンの SHA-256（NULL = 受け付けない）
  enabled boolean, created_by, created_at, updated_at, last_inbound_at
);

CREATE TABLE attendance_deliveries (    -- 送信 Webhook の 1 回の配送（outbox の後段）
  id uuid PRIMARY KEY,                  -- = delivery_id（再送でも同じ）
  integration_id uuid REFERENCES attendance_integrations(id) ON DELETE CASCADE,
  log_id bigint,                        -- どの変更か（テスト送信は NULL）
  user_id uuid,
  outbox_event_id bigint,               -- UNIQUE (outbox_event_id, integration_id)：二重に作らない
  body jsonb NOT NULL,                  -- 送る JSON（作った時点の名前で固定。再送も同じ本文）
  status text,                          -- pending | delivered | failed | superseded | cancelled（オフにした。§5.1）
  attempts integer, next_attempt_at, last_status_code, last_error, delivered_at, created_at
);
```

人数は数十人なので、ボードは表を丸ごと読む（1 人 1 行）。

### 2.1 アイコン（2026-10-07、移行 0101）

絵文字は端末で見た目が違い、粗く見えるので、状態には **アイコン** を付ける。`icon` は意味の鍵で、各端末が自分の標準のアイコンで描く。
一覧は **apps/shared/attendance-icons.json**（鍵の順 = 選ぶ画面の並び。サーバの `ICON_KEYS` と各端末の写しはテストで突き合わせる）：

| 鍵 | 意味（ja） | Desktop / Web（lucide-react） | iOS（SF Symbols） | Android（`Icons.Outlined.*`） |
| --- | --- | --- | --- | --- |
| `in_room` | 在室 | DoorOpen | door.left.hand.open | MeetingRoom |
| `on_site` | 建物内 | Building2 | building.2 | Business |
| `off_site` | 外出 | MapPin | mappin.and.ellipse | Place |
| `gone` | 帰宅 | House | house | Home |
| `meeting` | 会議 | Users | person.2 | Groups |
| `class` | 授業・発表 | Presentation | rectangle.inset.filled.and.person.filled | CoPresent |
| `remote` | リモート | Laptop | laptopcomputer | Laptop |
| `lunch` | 食事 | Utensils | fork.knife | Restaurant |
| `trip` | 出張・移動 | Plane | airplane | Flight |
| `away` | 少し離席 | Clock | clock | Schedule |
| `busy` | 取り込み中 | CircleMinus | minus.circle | RemoveCircleOutline |
| `sick` | 体調不良 | Thermometer | thermometer.medium | Thermostat |
| `vacation` | 休暇 | TreePalm | beach.umbrella | BeachAccess |
| `lab` | 実験 | FlaskConical | flask | Science |
| `library` | 図書館 | Library | books.vertical | LocalLibrary |
| `other` | その他 | Circle | circle | Circle |

- API では enum ではなく文字列（後から鍵を足しても古い端末のデコードが壊れない）。サーバは一覧の鍵だけを受け付ける（ほかは 422）。
- 端末は、知らない鍵・`icon` が null のときは絵文字を、それも無ければ名前だけを出す。テキストだけの場所（選択肢・記録の行）は、
  アイコンを描ける状態なら名前だけ、描けなければ「絵文字 名前」。
- 見た目は **塗りつぶしの角丸のバッジ**（§2.2）：背景は状態の色の濃い色、アイコンと名前は白。ライトでもダークでも同じ。
- 新しく状態を作る画面では、アイコンは選ぶまで分類（kind）の既定のアイコンに従う。
- **移行 0101 の補い**：ワークスペースの状態（`owner_id` NULL）で、まだ分類の既定の絵文字のまま（🟢 in_room・🏫 on_site・🚶 off_site・
  🏠 gone）のものに既定のアイコンを付ける。名前ではなく分類と絵文字で見る（名前を変えた既定・ほかの言語で作った既定も見つかり、
  管理者が絵文字を変えた・消した状態はそのまま）。個人の状態と色は変えない。

### 2.2 バッジの色（2026-10-07）

研究室の要望で、バッジは **テーマによらず塗りつぶし**（濃い色の背景に白い文字と白いアイコン）にした。それまでは text-emoji の
淡い背景に濃い色の文字で、ダークでは暗い背景に淡い文字だったが、遠目に状態を見分けにくかった。

色は **apps/shared/attendance-badge-colors.json**（状態の `color` の 8 つの鍵 → 1 つの濃い色。ライトとダークで同じ）。各端末は写しを
持ち、テストで JSON と突き合わせ、白との対比を数えて確かめる（Web：tests/attendance.test.tsx、iOS：`AttendanceIconsTests`、
Android：`AttendanceBadgeColorsTest`）：

| 鍵 | 背景 | 白との対比 |
| --- | --- | --- |
| `gray` | `#4B5563` | 7.56 |
| `red` | `#DC2626` | 4.83 |
| `orange` | `#C2410C` | 5.18 |
| `yellow` | `#A16207` | 4.92 |
| `green` | `#15803D` | 5.02 |
| `blue` | `#2563EB` | 5.17 |
| `purple` | `#7C3AED` | 5.70 |
| `pink` | `#BE185D` | 6.04 |

- どれも WCAG AA を満たす：名前（小さな文字）は 4.5 : 1 以上、アイコンは 3 : 1 以上（JSON の `min_text_contrast` /
  `min_icon_contrast`）。黄色と橙は明るい色では白が読めないので、琥珀・焦げ橙の濃さにした。
- 塗りつぶすところ：ボードの見出し、自分用の状態の行、プロフィール・メンバー一覧のチップ、編集のプレビュー、素早い切り替えのピル
  （Web のサイドバー・ホームの見出し、スマホのホームと「自分」）、そのメニュー・シートの行の色つきの四角、アイコンの選択の選んだ
  見本、色の見本。
- **自分の状態のボタン**：今の状態は塗りつぶしのバッジ（白い文字とアイコン、太字、読み上げは「選択中」）。ほかは枠線だけの白地
  （ダークは暗い地）で、**アイコンだけ状態の色**（ライトは上の濃い色、ダークは text-emoji のダークの文字色。濃い色は暗い背景では
  見えにくいため）。塗りと枠線の違いで今の状態がひと目で分かる。
- アイコンが無く絵文字で出す状態も、同じ塗りのバッジの上に絵文字を置く（絵文字は自分の色のまま）。
- 状態を切り替えても、名前の長さが同じならピルの幅も位置も変えない（iOS はアイコンを決まった幅の箱に入れ、切り替えはアニメーション
  なしで描き直す。§9.1）。

## 3. API（すべて `/api/v1`）

### 3.1 ボード（ゲストでない人）

- `GET /attendance` → `AttendanceBoardOut`：

  ```json
  {
    "enabled": true,
    "states": [ { "id", "owner_id": null, "label": "在室", "icon": "in_room", "emoji": "🟢", "color": "green", "kind": "in_room", "position": 0, "archived": false } ],
    "entries": [ { "user_id", "state_id", "since", "note", "source" } ],
    "can_personalize": true
  }
  ```

  `states` はワークスペースの状態（`owner_id` null）と全員の個人の状態。消した状態は、誰かが今使っているものだけ `archived: true` で
  入る（ボードの表示のため。ボタンには出さない）。`entries` は在室状況を持つ人だけ（持たない人は端末が「未設定」に出す）。
  `can_personalize` は自分が個人の状態を足せるか。オフのときは `enabled: false` で、ほかは空。
- `PUT /attendance/me {state_id, note?}` → `AttendanceEntryOut`。自分の状態を変える（ワークスペースの状態か自分の個人の状態。
  ほかは `422 attendance_state_invalid`）。`note` は 100 文字まで（省略 = 空）。状態もメモも今と同じなら何もしない（200、イベントなし）。
  人ごとに 1 分 30 回（`429`）。
- `GET /attendance/log?user_id=&before_id=&limit=50` → `{ items: [AttendanceLogOut], next_before_id }`。自分の記録は誰でも、
  ほかの人のは管理者だけ（`403 admin_required`）。`user_id` を省くと、管理者は全員分、ほかの人は自分の分。

### 3.2 個人の状態（`can_personalize` の人）

- `POST /attendance/my-states {label, icon?, emoji?, color?, kind}` → `AttendanceStateOut`（201）。1 人 10 個まで（`409 attendance_state_limit`）。
  許されていなければ `403 attendance_personal_not_allowed`。名前の重なりは `409 attendance_label_taken`。
- `PATCH /attendance/my-states/{id}`（送った項目だけ変わる。`icon: null`・`emoji: null` で外す）、`DELETE /attendance/my-states/{id}`（消すと `archived`。今その状態の人（本人）はそのまま）。
- 許されなくなった人の個人の状態は残る（表示は続く）が、新しく選べず、足せない。

### 3.3 管理（管理者）

- `GET /admin/attendance/settings` / `PATCH {enabled?, personal_rule?, personal_group_ids?, log_retention_days?}` →
  `AttendanceAdminSettingsOut`（設定 + ワークスペースの状態）。初めて有効にしたとき状態が無ければ §1 の 4 つを作る。
- `POST /admin/attendance/states {label, icon?, emoji?, color?, kind}`、`PATCH /admin/attendance/states/{id}`（個人の状態と同じ）、`DELETE /admin/attendance/states/{id}`（archived）、
  `PUT /admin/attendance/states/order {ids}`。ワークスペースの状態は 20 個まで。最後の 1 つは消せない（`409 attendance_last_state`）。
- `PUT /admin/attendance/users/{user_id} {state_id, note?}`：ほかの人の状態を変える（監査 `attendance.set_by_admin`、source `admin`）。
- 連携：`GET /admin/attendance/integrations`、`POST`（作成。受信を使うなら `inbound: true` で作るとトークンを 1 回だけ返す）、
  `PATCH /{id} {name?, url?, secret_name?, enabled?}`、`DELETE /{id}`、`POST /{id}/token`（トークンを作り直す。前のものはすぐ無効なので、画面は押したときに確かめる）、
  `DELETE /{id}/token`（受信をやめる）、`POST /{id}/test`（テスト送信。その場で送り、結果を返す。1 分 6 回）、
  `GET /{id}/deliveries`（最近の 50 件）。設定・状態・連携の変更はすべて監査に残す（秘密の値は残さない）。

## 4. イベントと bootstrap

| type | audience | seq | data |
| --- | --- | --- | --- |
| `attendance.updated` | all（ゲストを除く） | — | `{ user_id, state_id, since, note, source, log_id }`（`log_id` は Webhook の計画に使う。端末は無視する）。ある人の在室状況が変わった。端末は `user_id` の行を置き換える。`state_id` を知らなければ `GET /attendance` を読み直す |
| `attendance.config_updated` | all（ゲストを除く） | — | `{}`。設定（有効・無効、個人の状態の規則）か状態（ワークスペース・個人）が変わった。中身は人ごとに違う（`can_personalize`）ので載せない。端末は `GET /attendance` を読み直す（続けて届いたものは 300 ms でまとめる） |

- bootstrap の `attendance: AttendanceBoardOut | null`。ゲストと、オフのときは null。再接続のあとも bootstrap（か `GET /attendance`）で
  正しい値に戻る（イベントは取りこぼしうる）。
- ナビの鍵 `attendance`（apps/shared/nav-items.json、desktop と mobile）。端末は **有効なときだけ** 実装済みとして数える（オフなら出さない）。

## 5. 送信 Webhook

### 5.1 流れ（transactional outbox）

1. 状態が変わると、同じトランザクションで `attendance_current` の更新、`attendance_log` の追記、outbox の `attendance.updated` を書く。
2. outbox の relay のハンドラ（`AttendanceWebhookPlanner`）が、有効で送信先と鍵の名前がある連携ごとに `attendance_deliveries` の行を
   作る（`(outbox_event_id, integration_id)` が一意なので、relay がやり直しても 2 つにならない）。**変更が連携 X から来たときは X には
   作らない**（ループ防止）。本文はこの時点で作って保存する（名前は作った時点のもの）。
3. ワーカー（`attendance-webhooks` のループ）が期限の来た行を取り（`FOR UPDATE SKIP LOCKED`、次の試行の時刻を先に進めてコミット）、
   DB のトランザクションの外で送り、結果を書く。

- 送る前に取った行は 2 分のあいだ順番から外す（送っている途中でサーバが落ちたら 2 分後にやり直す。受け手は
  `delivery_id` で重複を捨てる）。
- 2xx：`delivered`。408・429・5xx・接続の失敗・タイムアウト：再送（30 秒、1 分、2 分、5 分、10 分、30 分、1 時間、2 時間。8 回で `failed`）。
  ほかの 4xx・3xx（リダイレクトは追わない）：すぐ `failed`。
- 同じ連携・同じ人について、もっと新しい配送が届いた後に古い配送の番が来たら、送らずに `superseded` にする（古い状態で上書きしない）。
- **オフにしたら送らない**（2026-10-07、レビュー v0.1.43 #3）：管理者が在室状況をオフにすると、同じトランザクションで送っていない配送
  （`pending`。初回待ち・再送待ちとも）を `cancelled`（`last_error = attendance_disabled`）にする。ワーカーも、行を取るときと
  **1 件ずつ送る直前**に全体の `enabled` を読み直し、オフなら送らずに `cancelled` にする（行を取った後にオフにされた分も止まる）。
  送っている途中でオフにされて失敗した配送も再送せず `cancelled` のまま。有効に戻しても取り消した分は送らない：オフのあいだも
  人は動いており、遅れて届く古い状態は外のサイトを誤らせるため（次の変更から送る）。テスト送信もオフのあいだは送らない。
- 送信の部品（署名・SSRF の検査・全体のタイムアウト・応答の上限）は操作ボタン（docs/ACTIONS.md）と共通の
  `app/modules/outbound/signed.py`（2026-10-07 に移した。振る舞いは変えていない）。
- 1 回の送信は 10 秒まで（`ATTENDANCE_WEBHOOK_TIMEOUT_SECONDS`）。この上限は DNS の確認・接続・送信・応答の **全体** にかかる
  （`asyncio.timeout`。httpx の timeout は読み 1 回ごとなので、1 バイトずつ遅れて届く応答では切れない。レビュー v0.1.43 #4）。
  超えたら `timeout` の失敗（再送の対象）として次の配送へ進む。応答は流して読み、2xx は本文を読まない。ほかは本文の先頭
  （800 バイトまで）だけ読み、先頭 200 文字を記録する。
- 配送の行は 30 日で消す。管理画面は連携ごとに最近の 50 件（時刻・人・状態・HTTP の番号・エラー・回数）を出す。

### 5.2 本文（`Content-Type: application/json`）

```json
{
  "event": "attendance.changed",
  "delivery_id": "0192f0c2-…",
  "workspace": { "id": "0192…", "name": "○○研究室" },
  "user": { "id": "0192…", "email": "taro@example.ac.jp", "username": "taro", "display_name": "山田 太郎" },
  "from": { "id": "…", "label": "学内", "kind": "on_site" },
  "to": { "id": "…", "label": "在室", "kind": "in_room" },
  "note": "",
  "at": "2026-10-07T09:15:00.123Z",
  "source": "app",
  "integration_id": null
}
```

- `from` は初めて設定したとき null。メモだけ変えたときは `from` と `to` が同じ。
- `source` は `app`（本人）/ `admin`（管理者）/ `integration`（受信 API。`integration_id` にその連携の id）/ `auto`（予約。今は使わない）。
- テスト送信は `"event": "attendance.test"`、`user` は押した管理者、`from` は null、`to` はその人の今の状態（無ければ最初の状態）。
- **送るのは突き合わせに要るものだけ**：外のサイトの名簿と人を対応させるのにメールアドレス（とユーザー名）が要るので入れる。
  ほかのプロフィール（電話・肩書・ステータス）は入れない（SECURITY.md §16）。

### 5.3 署名

- ヘッダ：`X-Taylis-Event`、`X-Taylis-Delivery`（= `delivery_id`）、`X-Taylis-Timestamp`（送った時刻の UNIX 秒）、
  `X-Taylis-Signature: sha256=<hex>`。`<hex>` = HMAC-SHA256（鍵、`timestamp + "." + 本文のバイト列`）の 16 進（小文字）。
- 再送では本文と `delivery_id` は同じで、時刻と署名は新しくする。
- 受け手は：(1) 時刻が今から 5 分以内か、(2) 署名が合うか（定数時間で比べる）、(3) `delivery_id` を見たことがないか（重複を捨てる）、
  (4) `at` が手元の値より新しいか（古い変更で上書きしない）を確かめる。
- 確かめるための例（テスト `test_attendance.py` が同じ値を確かめる）：
  鍵 `test-secret-0123456789`、時刻 `1760000000`、本文 `{"event":"attendance.test"}` →
  `sha256=b9a576549822b5bacf6f6676ed58759787609f141356628a2b14a37f582c255e`。

**鍵の置き場所**：秘密の値は DB に入れない（AI の API キーと同じ、SECURITY.md §7）。連携には **鍵のファイル名** `secret_name`
（英小文字・数字・`_` `-`、64 文字まで）だけを保存し、サーバは送るたびに `ATTENDANCE_WEBHOOK_SECRETS_DIR`（既定 `/run/secrets/attendance`、
compose は `infra/secrets/attendance/` を読み取り専用でマウント）の `<secret_name>` を読む（前後の空白を除いて 16 バイト以上）。
ファイルが無い・短いときは送らず、配送は `failed`（`secret_missing`）。DB にはこのリポジトリで暗号化して秘密を入れる仕組みが無く
（TOTP の鍵は平文、AI のキーはファイル）、バックアップに秘密を含めないためファイルにした。作り方は
`openssl rand -hex 32 > infra/secrets/attendance/<名前> && chmod 644 …`（コンテナのアプリ uid 10001 が読む。フォルダは 700 の `secrets/` の中）。

### 5.4 送信先の制限（SSRF）

リンクプレビュー・フィードと同じ検査（`link_previews.fetcher.validate_public_url`、SECURITY.md §14）：保存するときに形（https、資格情報なし、
`localhost`・`.local`・私的な IP の直書きは不可）を、送るたびに DNS の結果（すべて公開のアドレス）を確かめる。**https だけ**。
リダイレクトは追わない。開発のときだけ `ATTENDANCE_WEBHOOK_ALLOW_PRIVATE=true` で、私的なアドレス・`http`・`localhost` を許す
（`ENVIRONMENT=production` では効かない）。手元の受け手（127.0.0.1 の小さな HTTP サーバ）で試すため。

## 6. 受信 API（外のシステム → Taylis）

`POST /api/v1/integrations/attendance`、`Authorization: Bearer <連携のトークン>`（連携を作るときに 1 回だけ表示。DB には SHA-256 だけ）。

```json
{ "email": "taro@example.ac.jp", "state": "在室", "at": "2026-10-07T09:15:00Z", "note": "" }
```

- 人：`user_id`・`email`・`username` のどれか 1 つ（ゲスト・ボット・無効の人は `404 attendance_user_not_found`）。
- `state`：状態の id か名前（前後の空白を除き、大文字小文字を区別しない）。探す順は、ワークスペースの状態、その人の個人の状態
  （消したものは対象外）。見つからなければ `422 attendance_state_unknown`。**個人の状態は作らない**（打ち間違いでごみが増えるため。
  本人がアプリで足す）。
- `at`（省略可）：その変更が起きた時刻。未来は今にそろえ、24 時間より前は `422`。**最後に受け付けた変更**（`changed_at`）より古い変更は
  反映しない（`200 {applied: false, reason: "stale"}`。受け手と送り手が行き違ったときに古い値で上書きしない）。
  - 比べるのは `since` ではない（2026-10-07、レビュー v0.1.43 #8）：`since` は状態が変わったときしか動かないので、同じ状態のまま
    メモだけ変えた後に、それより古いメモの変更が遅れて届くと上書きしてしまっていた。`changed_at` は状態・メモどちらの変更でも、
    アプリ・管理者・受信 API のどの変更でも進む（アプリと管理者の変更は受け付けた時刻）。移行 0104 は、その人の記録の最後の
    `at`（`since` より前にはしない）で埋める。
  - 今と同じ状態・メモの再送（下の `unchanged`）は何も書かないが、その `at` が `changed_at` より新しければ `changed_at` だけ進める
    （その時刻にもその値だったので、それより前の変更が遅れて届いても戻さない）。古い再送は何も動かさない。
- `note`（省略可）：100 文字まで。省略すると空。
- 今と同じ状態・メモなら何もしない（`200 {applied: false, reason: "unchanged"}`）。これで、Taylis から送った変更を外のサイトが
  送り返してきても止まる（同じ連携へはそもそも送り返さない。§5.1）。
- 反映すると `200 {applied: true, user_id, state_id, since}`。source は `integration`、記録に連携の id。
- トークンは `tya_` で始まる。無効なトークン・無効にした連携・受信をやめた連携は `401 invalid_token`（無ければ
  `401 missing_token`）。24 時間より前の `at` は `422 attendance_change_too_old`。機能がオフなら `409 attendance_disabled`。
  連携ごとに 1 分 60 回（まとめて 30 回）。

## 7. 画面（Desktop / Web）

- **ナビの「在室状況」**（有効なときだけ）：
  - 上に自分のボタン（ワークスペースの状態、続けて自分の個人の状態。アイコンと名前）。押すとすぐ変わる（今の状態は色つきで押された見た目）。
    メモの欄（Enter で保存）。
  - ボード：kind の順（`in_room` → `on_site` → `off_site` → `gone` → 未設定）に状態ごとの見出し（状態のバッジ・人数）と、
    アバター・名前・メモ・「9:15 から」。見出しの上に「在室 n 人」。
  - 個人の状態の編集（`can_personalize` のとき）：名前・見た目のプレビュー・色（8 色の見本）・アイコン（§2.1 の 16 個と「なし」の
    見本。名前はツールチップと読み上げ）・絵文字（代わり）・分類、足す・直す・消す。管理のタブも同じ画面。
  - キーボード：ボタンは Tab で選び Enter / Space。ボードの人は Enter でプロフィールカード。
- **小さなチップ**：プロフィールカードとチャンネルのメンバー一覧の名前の横に、状態の小さなバッジ（アイコンと名前）。オフなら出さない。
- **管理 →「在室状況」タブ**：有効・無効、ワークスペースの状態（名前・絵文字・色・分類・並び・消す）、個人の状態の規則（誰も /
  全員 / 管理者 / グループ）、記録の保持日数、他人の状態を変える（ユーザーを選んで状態）、連携（作成・URL・鍵の名前・有効・トークンの
  作り直し・テスト送信・配送の記録）、最近の記録。
- 文言は ja / en / zh-Hans。

### 7.1 素早い切り替え（ピル、2026-10-07）

- **置き場所**：広い画面では、サイドバーの上のワークスペース名の行の右端（その行は名前の右が空いていることが多い）。スマホ幅の Web では
  ホームの見出しのワークスペース名のすぐ右と、「自分」タブの見出しの右。**有効でゲストでないときだけ**。
- **見た目**：今の状態のバッジの形の丸いピル（塗りつぶしの色に白いアイコンと名前（§2.2）、名前は 8 文字ほどで切る）。状態が無いときは点線の丸と「在室状況」の
  枠線だけのピル。
- **狭いとき**：折り返さず、ワークスペース名を押し出さない。行の幅で決める（`pillMode`）：名前を全部出してピル全体が入れば全体、
  入らなければアイコンだけ（ツールチップに「在室状況：学外」）。それでも入らなければ名前の後ろを削って（**最低 4 文字ぶん**は残す）
  アイコンを出し、それも無理ならピルを隠す（サイドバーを最小の 200 px にしたときなど。ナビの「在室状況」と ⌘⇧Y は使える）。
  4 文字にしたのは、研究室・会社の名前は頭の 4 文字で見分けられることが多く、最小幅でもアイコンが入るため。
- **メニュー**：押すと小さなポップオーバー。「在室状況を変える」の見出し、自分の状態（ワークスペースの状態、続けて自分用）を
  1 行ずつ（色つきの四角にアイコン、名前、自分用の印、今の状態にチェック）。押すとすぐ変わって閉じる（同じ状態ならメモは残し、別の
  状態ならメモは空）。下にメモの欄（Enter か「保存」で保存して閉じる。状態があるときだけ）、区切り、「在室状況を開く」。
- **キーボード**：Tab で選び Enter / Space（か ↓）で開く。開くと今の状態（無ければ先頭）にフォーカス。↑ / ↓ / Home / End で移り、
  Enter で選ぶ、Tab でメモへ、Esc で閉じる。**⌘⇧Y / Ctrl+Shift+Y** でどこからでも開く（Slack の「ステータスを設定」と同じキー。
  アプリ内のほかのショートカットと重ならない。ダイアログが開いている間は効かない）。ショートカット一覧（⌘/）にも載せる。

## 8. セキュリティのまとめ（SECURITY.md §16 にも）

- アプリからは本人だけが変える。管理者の変更は監査に残る。外からは連携のトークン（ハッシュで保存、作り直せる、連携ごとに止められる）。
- ゲストには見せない（在室は「いつ部屋にいるか」なので、外部の人に出さない）。
- Webhook はメールアドレスを含む（突き合わせに要る）。送信先は管理者が決めた https の公開の URL だけ。署名つき。
- 記録は保持日数で消える（既定 365 日）。アカウントを匿名化（管理者の操作・本人のアカウント削除）すると、その人の今の値・記録・個人の状態・Webhook の配送（本文にメールアドレスがある）を同じトランザクションで消す（`attendance.forget_in_tx`）。無効化だけならボードから外れるだけで行は残る。
- 外へ送る失敗は管理画面の配送の記録に出る（黙って捨てない）。

## 9. iOS / Android

- bootstrap の `attendance` を持ち、`attendance.updated` で行を置き換え、`attendance.config_updated` で `GET /attendance` を読み直す。
- ホームのタイル `attendance`（有効なときだけ）：自分のボタンとボード（§7 と同じ並び）。個人の状態の編集は後でもよい。
- プロフィールカードのチップ。
- 管理の画面はスマホには作らない（Desktop / Web で）。

**iOS（2026-10-07）**：

- ストアの `attendance` は bootstrap の値（`enabled: false` は null と同じに扱う）。`attendance.updated` は `user_id` の行を
  置き換え、知らない `state_id` なら `GET /attendance` を読み直す。`attendance.config_updated` は 300 ms でまとめて 1 回読み直す
  （オフになれば null）。読み直しが重なっても、先に始めた読みの答えで後の答えを上書きしない。ゲスト（とボット）は読まない。
- ホームのタイル「在室状況」（数字は「在室 n 人」、赤にしない）は有効なときだけ実装済みに数える：オフのときはタイルも
  「ホームのタイル」の設定の行も出ない。既定の並びでは最後。
- 画面（`AttendanceView`）：上に自分のボタン（ワークスペースの状態、続けて自分用。高さ 48 pt 以上、今の状態は色つきで
  VoiceOver の「選択中」）。押すとすぐ変わり、同じ状態を押せばメモは残り、別の状態ではメモは空になる（Web と同じ）。
  メモの欄（Return か「保存」、100 文字まで）。`can_personalize` なら「自分用の状態」（追加・編集・削除。名前・絵文字・色・分類）。
  ボードは §7 の並び（kind 順、同じ kind ではワークスペースの状態が先、空の状態は出さない、最後に「未設定」）で、見出しに
  状態のチップと人数、行にアバター・名前・メモ・「9:15 から」（前の日は「10/6 18:02 から」）。行を押すとプロフィールカード。
  右上に「在室 n 人」。引っ張って更新。
- チップ：プロフィールカード（メモと「から」も）とチャンネルのメンバー一覧の名前の横。色は text emoji の色（ライト / ダーク）。
- 規則は `UI/Attendance.swift`（Web の ui/attendance.ts と同じ）。テスト：`AttendanceTests`（並び・ボタン・イベント・オフ・ゲスト）。

**Android（2026-10-07 実装）**：

- データ：bootstrap の `attendance` を Store に持つ（保存しない。オフ・ゲストなら null）。`attendance.updated` でその人の行を置き換え、
  知らない状態の id なら `GET /attendance` を読み直す。`attendance.config_updated` は 300 ms でまとめて 1 回読み直す（読み直しが
  重なったら、後に始めた答えだけを使う）。オフになると Store から消え、タイルも消える。ゲストは読みに行かない。
- ホームのタイル「在室状況」（ナビの鍵 `attendance`）：有効でゲストでないときだけ実装済みに数える（タイルと、設定の「ホームの
  タイル」の行）。開くと `GET /attendance` を読む。
- 画面：上に「在室 n 人」、自分のボタン（ワークスペースの状態、続けて自分の状態。高さ 48 dp 以上、今の状態は色で塗り、
  TalkBack は「選択済み」と読む。押すとすぐ変わり、別の状態に変えるとメモは空になる）、メモの欄（完了キーか「保存」）、
  自分用の状態（`can_personalize` のとき。名前・絵文字・色・分類で追加・編集、削除は確認してから）、ボード（§7 と同じ並び。
  アバター・名前・メモ・「9:15 から」、押すとプロフィールカード）。タブレットなど広い画面では人を複数の列に並べる。
- チップ：プロフィールカード（状態のチップ・メモ・時刻）と、チャンネルの詳細のメンバー一覧の名前の横（名前に譲る、§9.2）。
- 文言は ja / en / zh-Hans（`strings_attendance.xml`）。管理の画面は作らない。

### 9.1 アイコン・新しい既定の色・素早い切り替え（2026-10-07、iOS・Android とも実装済み）

Web（§2.1・§7.1）と同じ規則で作る：

- **アイコン**：`AttendanceStateOut.icon`（文字列、null 可）を読む。apps/shared/attendance-icons.json の写しを持ち（iOS は `sf`、Android は
  `material` を `Icons.Outlined.<name>` で。テストで JSON と突き合わせる）、知らない鍵・null は絵文字、それも無ければ名前だけ。
  バッジ（塗りつぶしの角丸に白いアイコンと名前、§2.2）をボタン・ボードの見出し・チップで使う。チップは小さなアイコンと名前。
- **自分用の状態の編集**：アイコンの選択（16 個と「なし」の格子。各見本に意味の名前を VoiceOver / TalkBack で）と色の 8 色の見本を
  足す。新しい状態のアイコンは選ぶまで分類の既定に従う。`icon` を作成・変更で送る（`null` で外す）。絵文字の欄は「代わり」として残す。
- **ピル**：
  - **ホーム**：見出しのワークスペース名のすぐ右に状態のチップ（アイコン・色・短い名前。無いときは枠線の「在室状況」）。名前が長く
    幅が足りないときはアイコンだけにし、名前は最低 4 文字残す（Web と同じ）。
  - **「自分」タブ**：一番上（見出しの右）に同じチップ。
  - 押すと **ボトムシート**：状態のボタン（高さ 48 pt / dp 以上、今の状態に印、読み上げは「選択中」）、メモの欄（状態があるとき）、
    「在室状況を開く」。状態を押すとすぐ変わってシートを閉じる（メモの規則は Web と同じ）。
  - 有効でゲストでないときだけ。オフになったら消える。
- 既定の色（学外 purple・帰宅 red）はサーバが作るので端末の変更は要らない。

**iOS（2026-10-07 実装）**：

- 写しは `UI/AttendanceIcons.swift`（鍵・SF Symbols・ja / en / zh-Hans の意味の名前・`defaults`）。`AttendanceIconsTests` が JSON と
  突き合わせ、どの SF Symbol もこの OS にあることも見る。知らない鍵・null は絵文字（カスタム絵文字は画像）、無ければ名前だけ。
  テキストだけの読み上げ（`stateText`）は、アイコンを描ける状態なら名前だけ。
- バッジ：ボタン（選んでいない状態はアイコンだけ状態の色、選んだ状態は全体を塗る）、ボードの見出し、「自分用の状態」の行、
  プロフィールカードとメンバー一覧のチップ。色は `AttendancePalette`（§2.2 の写し。`solid` と白の `onSolid`、ボタンのアイコンの `tint`）。
  アイコンと名前の色は `AttendanceStateLabel` が両方とも決めて渡す（塗りつぶしなら白、そうでなければアイコンは `tint`・名前は primary）。
  アイコンに `.foregroundStyle(.foreground)` を付けていたときは、外側の白ではなく既定の前景色（ライトで黒）になり、チップ・ボードの
  見出し・選んだボタンでアイコンだけ黒かった（2026-10-08）。`AttendanceIconsTests` が描いた画素でアイコンが白いことを見る。
- メンバー一覧の行（チャンネル詳細、2026-11-09）：規則は §9.2（Android と同じ）。置き方は `NameChipLayout`、規則は
  `AttendanceRules.nameChipPlacement`（2 行目のチップの最低の幅はチップの高さの 4 倍）。右端のラベルは文字の大きさが XXXL 以上なら
  縦に重ねる（行はもともと 2 行）。前はチップ（`AttendanceChip`）の大きさを縦横とも固定していたので、名前が 1 文字ずつ折り返したり
  行から消えたりした（オーナーの iPhone、ダークモード）。プロフィールカードでは、メモと「から」がチップの横に 1 行で入らなければ
  チップの下に出す（チップは切らない）。`AttendanceIconsTests` が置き方と、実際のビューで 2 行に収まることを見る。
- アイコンは決まった幅の箱（`AttendanceIcons.boxWidth`、高さの 1.2 倍）に置く。SF Symbols は記号ごとに幅が違い、ホームの見出しの
  ピルが「在室 → 学内 → 学外 → 帰宅」の切り替えで 61.7〜68.3 pt と伸び縮みして揺れて見えた（2026-10-07）。ピルは切り替えを
  アニメーションしない（`.transaction { $0.animation = nil }`、名前は `.contentTransition(.identity)`）。テストで同じ長さの名前の
  状態どうしのピルの大きさが同じことを見る。
- 自分用の状態の編集：「見た目」（バッジの見本）、名前、「アイコン」（「なし」と 16 個の格子、各セルに意味の名前、VoiceOver も）、
  「色」（8 色の丸、選んだ色に印）、絵文字（「アイコンを表示できない古いアプリでの代わり」）、分類。新しい状態のアイコンは選ぶまで
  分類の既定に従う。
- ピル：ホームの見出し（`HomeHeaderTitle`、ワークスペース名のすぐ右。幅は測って `pillMode`：全体 → アイコンだけ（名前は最低 4 文字）
  → 出さない）と「自分」の見出しの右（設定がシートのときは左）。名前は 8 文字ほどで切る。読み上げは「在室状況：学外」。押すと
  ボトムシート（高さは中身に合わせる：開くときに一覧の高さを 1 回測り、`.height(測った高さ)` と large。medium では状態 4 つと
  メモで「在室状況を開く」が下に隠れていた（2026-10-07）。画面より高い（状態が多い、iPhone SE、大きな文字）ときは large で、
  中がスクロールする。iOS 17 は medium / large のまま）：状態の行（高さ 48 pt 以上、色つきの四角にアイコン、自分用の印、今の状態にチェックと「選択中」）、
  メモ（状態があるとき、Return か「保存」で保存して閉じる）、「在室状況を開く」（ホームのタブに画面だけを出す。iPad は詳細の列）。
  行を押すとすぐ変わって閉じる（失敗したらシートは開いたままでバナー）。有効でゲストでないときだけ、オフになればシートも閉じる。

**Android（2026-10-07 実装）**：

- 一覧の写しは `ui/AttendanceIcons.kt`（鍵・`material` の名前・`Icons.Outlined.*` を書き並べる。リフレクションを使わないので R8 でも消えない）。
  意味の名前は `strings_attendance.xml` の `attendance_icon_<鍵>`。`AttendanceIconsTest` が鍵の順・名前・ベクターの名前（`Outlined.<名前>`）・
  3 言語の名前・`defaults` を JSON と突き合わせる。
- バッジ（`StatePill`）：塗りつぶしの角丸に白いアイコンと名前（ボードの見出し・自分用の状態・チップ・編集のプレビュー。色は
  `AttendanceBadgeColors`、§2.2 の写し）。ボタンは押されていなくてもアイコンは状態の色（`attendanceTint`）。アイコンの色はどこでも
  `attendanceTint(color, solid)`（規則は `AttendanceBadgeColors.glyphTint`：塗りつぶしの上ならライトでもダークでも白。テストあり）から取る。Material のアイコンは
  どれも同じ正方形の大きさなので、ピルは同じ長さの名前どうしで幅が変わらない（エミュレータで確かめた）。知らない鍵・null は絵文字（`SectionIcon`、カスタム絵文字も）、無ければ名前だけ。
- 編集：名前の下に見た目のプレビュー、色の 8 色の見本、アイコンの格子（「なし」と 16 個、各 48 dp、TalkBack は意味の名前と選択状態）、
  絵文字（「代わり」の説明つき）、分類。新しい状態のアイコンは選ぶまで分類の既定。
- チップ（`AttendanceQuickSwitch`）：ホームの見出しのワークスペース名の右（`WorkspaceTitle`。名前と幅を測り `AttendanceRules.chipMode`
  で全体 / アイコンだけ / 隠す。名前は最低 4 文字）と、「自分」タブの見出しの右端。名前は 8 文字で「…」。TalkBack は「在室状況：学外」。
  押すとボトムシート（行は 52 dp、ラジオの並びで今の状態にチェック、メモの欄、「在室状況を開く」はホームのタブに在室状況を開く）。

### 9.2 名前の横のチップは名前に譲る（2026-11-09、利用者の報告。iOS・Android 共通）

チャンネルの詳細のメンバー一覧で、少し長い自分用の状態（赤に印の「スーパーぷりぷりタイム」など）と右の「オンライン」「離席中」
「オーナー」が並ぶと、表示名が押しつぶされた（iOS では名前が消えた行と、「オネンネiOS27」が 1 文字ずつ折り返した行があった。
Android でも大きな文字では「オネ…」、オーナーの ⋮ がある行では「…」だけになった）。チップが先に幅を取り、名前は残りしか
もらえなかったため。規則（2 つのスマホで同じ）：

- **名前**は 1 行で本来の幅。… で切るのは名前だけでも入らないときだけ（名前の後ろの小さな印：ステータスの絵文字・通知を
  一時停止中のベル・名簿のラベルは名前に付いたまま）。
- **チップ**は、名前の横に**全体が入るときだけ**横に置く。名前の行では切らない。
- 入らなければ 2 行目の `@ユーザー名` の後ろに移す。2 行目ではユーザー名を全部出し、チップは残りの幅に入らなければ … で切る。
  チップには最低の幅（アイコンと状態の名前の数文字と「…」）を残し、それも入らないときだけユーザー名を … で切る。
- 右の「オーナー」は折り返さず 1 行（「オンライン」「離席中」の文字は 2026-12-20 にやめた：§9.3）。`@ユーザー名` の行も 1 行。
- 同じ形（名前の横に状態のチップ）はスマホではメンバー一覧だけ。プロフィールカードはチップが名前の下の自分の行、ボードは見出しにある。

実装：iOS は §9.1 の iOS の項（`AttendanceRules.nameChipPlacement`、最低の幅はチップの高さの 4 倍）。Android は `ui/NamePill.kt`
（`NameWithPill` が名前の行・チップ・2 行目を 1 つの Layout で測って置き、`NamePill.place` が置き場所を決める。最低の幅は
`labelSmall` の 4 文字と「…」・アイコン・余白で、文字の大きさに付いていく。テストは `NamePillTest`）。

### 9.3 メンバー一覧の「オンライン」「離席中」の文字をやめる（2026-12-20、利用者の要望。Desktop / Web・iOS・Android）

利用者の声（2026-12-20）：「チャンネル情報のメンバー一覧のところで「オンライン」とか「離席中」があると在室状況がかなりガタガタする。
アイコン右下のバッジの色でわかるから「オンライン」とかのテキストはなくてもいいかな？」。行ごとに文字があったりなかったり、長さが
違ったりで、右の在室状況のチップ・名簿のラベル・オーナーの位置が行ごとにずれていた。

- チャンネルの詳細のメンバー一覧の行から、接続の状態の文字（オンライン・離席中・取り込み中）を消す。状態はアバターの右下の点で
  わかる（§11）。Desktop / Web は点にマウスを載せると名前が出る（`HoverList`）。
- 読み上げには残す：Desktop / Web は `sr-only` の文字、iOS は行の `accessibilityValue`、Android は行の `stateDescription`。
  オフラインは今までどおり何も読まない。
- プロフィールカード・DM の見出し・DM の一覧・名簿（ディレクトリ）の 2 行目は今までどおり文字を出す（1 人を見る場所で、
  並びがずれないため）。

## 10. やらないこと（今は）

- 自動の切り替え（毎晩「帰宅」に戻す、Wi-Fi・位置での判定）。`source = auto` だけ予約しておく。
- 受信 API の HMAC 署名（トークンで足りる。外のサイトが送るたびに鍵を持つのはトークンと同じ）。
- 在室の通知（「〇〇さんが在室になりました」）。

## 11. ステータスのメニュー（オンライン・離席中・取り込み中・オフライン表示、2026-10-09）

Mattermost のように、**自分のアイコンを押すと 1 回で** 在席の見え方を選べるメニュー。在席（presence、M11b）の自動の判定に、
本人が選ぶ 3 つの状態を重ねる。ステータス（絵文字と一言、M11d）と在室状況（本書 §1〜§10）は別のまま残し、同じメニューから行ける
ようにする。

**状態**：設計（本節）と、サーバ・Desktop / Web・iOS・Android を実装（2026-10-09、移行 0111）。

### 11.1 選べるもの

| 選択（API の `status`） | 表示（ja / en / zh-Hans） | ほかの人の見え方 | 通知 | 保存先 |
| --- | --- | --- | --- | --- |
| `auto` | オンライン（自動）/ Online (automatic) / 在线（自动） | 今までどおり（使っていれば online、5 分使わなければ away、切れたら offline） | 今までどおり | 下の 3 つをすべて消す |
| `away` | 離席中 / Away / 离开 | つながっている間は **使っていても away**。切れたら offline | 今までどおり（止めない） | `users.presence_manual = 'away'`（新しい列、移行 0111） |
| `dnd` | 取り込み中 / Do not disturb / 请勿打扰 | **赤い丸**（つながっていても切れていても。2026-10-13 に中の白い横棒をなくした：拡大率によって中心から少しずれて見え、色だけで区別できるため） | **止まる**（プッシュも Desktop / Web の通知も） | `users.dnd_until`（M12c の「通知を一時停止」と同じ列） |
| `invisible` | オフライン表示 / Appear offline / 显示为离线 | 常に offline（本人以外には何も配らない） | 今までどおり（本人にはすべて届く） | `users.presence_hidden`（L4 の「在席を隠す」と同じ列） |

- **1 度に 1 つ**：メニューで選ぶと、ほかの 2 つの列は消える（`dnd` を選べば `presence_manual` は NULL・`presence_hidden` は false、など）。
- 「取り込み中」と設定の「通知を一時停止」は **同じもの**（どちらも `dnd_until`）。設定で止めればメニューも取り込み中になり、
  メニューで「解除」すれば設定も「オフ」になる。設定の「再開」もメニューの「解除」も `dnd_until` だけを消す
  （`PATCH /users/me {dnd_until: null}`、§11.6）。
  設定の「在席を隠す」も「オフライン表示」と同じ列。設定からは列ごとに変わるので、重なりうる（下の優先順で読む）。
- メニューで取り込み中を選ぶと、設定で入れた「在席を隠す」も消える（上の「1 度に 1 つ」のとおり）。これは意図したもの：
  メニューは 1 つを選ぶ場所で、隠したまま通知だけ止めたい人は設定の「通知を一時停止」を使う。
- **自分の選択の読み方**（列が重なったとき。メニューの見出しとチェックの位置）：
  `dnd_until` が今より後 → `dnd`、そうでなく `presence_hidden` → `invisible`、そうでなく `presence_manual = 'away'` → `away`、ほかは `auto`。
- おやすみ時間（quiet hours、M12c）は取り込み中ではない（通知は止まるが、赤い丸は出さない。今までどおり名前の横の「通知を一時停止中」の印だけ。2026-10-23 からは 🔕 の絵文字ではなくベルに斜線のアイコン、§11.9）。

### 11.2 取り込み中の長さ

`30m`（30 分）・`1h`（1 時間）・`2h`（2 時間）・`4h`（4 時間）・`today`（今日の終わりまで）・`tomorrow`（明日まで）・`forever`（解除するまで）。

- `today` = 今日の 23:59:59、`tomorrow` = 明日の 23:59:59。**サーバが** 決める。日付はリクエストの `tz`（IANA、端末のタイムゾーン）で、
  無ければ本人のおやすみ時間のタイムゾーン、それも無ければ Asia/Tokyo（カレンダー・タスクと同じ）。23:59:59 にしたのは「〜23:59」と
  読めるため（残りの 1 秒は気にしない）。
- **「解除するまで」は `dnd_until = 9999-12-31T00:00:00Z`**（決まった遠い未来の時刻）。NULL と別の旗を足すより、プッシュの判定・
  設定の画面・古い端末がそのまま正しく動くため。端末は **`dnd_until` が 9999-01-01T00:00:00Z 以降なら「解除するまで」** と出す
  （「〜12/31 まで」と出さない）。期限のタイマーも張らない。
- 自分で決めた時刻（`until`）も受け付ける（今より後だけ）。メニューには出さない（設定の「日時を指定」は今までどおり PATCH）。

### 11.3 期限が来たとき

**サーバは何もしない**（定期の処理も、イベントも無い）。`dnd_until` は時刻なので：

- プッシュ：計画のたびに `dnd_active(user, now)` で時刻と比べる（M12c のまま）。
- ほかの人の端末：UserPublic の `dnd_until` を持っているので、描くたびに今と比べる。**一番早い期限に 1 つだけタイマー**を張り、
  来たら描き直す（Web は `Store.noteDndEnd`）。「解除するまで」には張らない。
- 自分の端末：同じ（メニューの見出しも、期限が過ぎれば `auto` などに戻る）。
- `to_user_public` は過ぎた `dnd_until` を null として返す（M12c のまま）ので、再接続・bootstrap でも揃う。
- M192（2026-11-18）：止めていた間に本人宛てのメンション・DM が記録されていれば、worker（15 秒ごと）が期限の後にまとめのプッシュを
  1 件送る（PUSH_NOTIFICATIONS.md §18）。`dnd_until` には触れず、イベントも出さない。

### 11.4 API

`PUT /api/v1/users/me/presence` → `UserMe`（200）。

```json
{ "status": "dnd", "duration": "today", "tz": "Asia/Tokyo" }
{ "status": "dnd", "until": "2026-10-09T15:30:00+09:00" }
{ "status": "away" }
{ "status": "invisible" }
{ "status": "auto" }
```

- `status`：`auto` | `away` | `dnd` | `invisible`。
- `dnd` は `duration`（§11.2 の 7 つ）か `until`（今より後の時刻、タイムゾーン付き）の **どちらか 1 つ** が要る。ほかの `status` は
  どちらも付けない。`tz` は省略可（IANA。知らない名前は 422）。どれに外れても `422 validation_error`。知らない項目も 422。
- 答えの `UserMe` に新しく `presence_manual: "away" | null`。`presence_hidden` と `dnd_until`（過ぎたら null）は今までどおり。
- 変えるたびに `updated_at` が進み、`user.updated`（audience all、`{ user: UserPublic }`）が出る。UserPublic に新しい項目は無い
  （`dnd_until` だけが変わる。`presence_manual`・`presence_hidden` は本人だけのものなので載らない）。
- サーバは同時に hub（在席の配信）を変える：`invisible` なら offline として配り、`away` なら away として配る（ほかの選択で元に戻す）。
  2 つの旗は 1 回で変えて、配るフレームも 1 つ（`RealtimeHub.set_presence_flags`。`invisible` → `away` で online を挟まない）。
- **旗の版**（レビュー v0.1.49 #5、2026-10-10）：hub は人ごとに旗の版（その旗を読んだ行の `users.updated_at`）を持ち、
  **古い版では変えない**。WS は認証のときに読んだ行の旗と `updated_at` を渡して登録するので、認証と登録の間に別の端末が
  `invisible` などへ変えていても、遅れて登録される接続がそれを戻して online を配ることはない（同じ版・新しい版だけが効く）。
  旗を変える処理（この PUT と設定の `PATCH /users/me {presence_hidden}`）は行をロックし、`updated_at` を前の値より必ず後へ進めて
  （時計が戻っても）、コミットした行の 2 つの旗と版で hub を変える。遅れた要求の呼び出しも古い版として無視される。
- 古いサーバ（この API が無い）は 404。端末はエラーを出し、メニューの選択はそのまま（設定の「通知を一時停止」は使える）。

### 11.5 ほかの人の見え方（端末の規則）

人ごとの見た目（`look`）は次の順で決める。3 つの端末で同じ：

1. その人の UserPublic の `dnd_until` が今より後 → **`dnd`**（赤い丸。つながっているかによらない）。
2. そうでなければ `presence` フレーム（と bootstrap の `presence`）の値：`online`（緑）/ `away`（黄、離席中の見た目）/ `offline`（**中の抜けた灰色の輪**。2026-10-13 までは何も描かなかった：利用者の要望「オフラインはオフラインと分かるように」。輪の中と周りは置き場所の背景が見えるので、明るい表示では白い丸に見える。bot には何も描かない）。

- **`presence` フレームと bootstrap の値は今も `online` / `away` / `offline` の 3 つだけ**。手動の離席中は hub が `away` として配り、
  オフライン表示は `offline` として配る（配らない）。取り込み中はフレームに載せない。だから古い端末は何も壊れない：
  - 古い端末は取り込み中の人を online / away / offline の点と 🔕（M12c、今までどおり）で描く。赤い丸は出ないが、通知が止まって
    いることは 🔕 で分かる。
  - 「解除するまで」の `dnd_until`（9999 年）は、古い端末では「〜12/31 9:00 まで」のような日付で出る（ISO 8601 の普通の時刻なので
    読み込みは壊れない。Swift の `ISO8601DateFormatter`・`JSONDecoder` の `.iso8601` と JS の `Date` で読めることを確かめた。Kotlin の `Instant` は年 +1000000000 まで扱う）。
  - 手動の離席中は古い端末でも away に見える。
- 並べ替え（メンバーの一覧の「オンライン → 離席中 → オフライン」など）は、取り込み中でもその下のつながりの状態で並べる
  （Web は `Store.connectionOf`）。
- ボット・Webhook の bot には点を出さない（今までどおり）。
- **メッセージの送り主**（2026-10-13）：会話（チャンネル・DM・グループ DM）・スレッド・チャンネルのプレビュー・Times の
  フィード・スレッドの一覧・検索の結果で、送り主のアイコンの右下にも点を出す（3 つの端末で同じ）。アイコンを描く行
  （まとまりの最初のメッセージ）だけで、続きの行には出ない。bot には出さない（オフラインは輪）。点の輪は行の背景に合わせる
  （ホバー・ジャンプ先の強調・選択中・ダークモード）：iOS と Desktop / Web はアイコンを点の形に切り抜いて後ろを見せ、
  Android は行の色で輪を描く。在席が変わったときは、その人のアイコンだけを描き直す（一覧全体は描き直さない）。
  小さすぎる所（保存・ピン留めの小さなアイコン、「N 件の返信」の顔、アクティビティの行）には出さない
  （端末ごとの細かな違いは各端末の実装のとおり）。
- 文言：取り込み中の人のプロフィールカードは「取り込み中（〜15:30）」/「取り込み中（解除するまで）」。点のツールチップ・読み上げは
  「取り込み中」。

### 11.6 自分の見え方とメニュー（Desktop / Web）

- **置き場所**：サイドバーの上の自分のアイコンと名前（**合わせて 1 つのボタン**で、どこを押してもメニュー。2026-10-10 の要望で、
  名前だけが自分のプロフィールカードを開いていた（M93）のをやめた。自分のカードは自分の投稿の名前・アイコンやメンバーの一覧から
  開けるので、メニューに「プロフィールを見る」は足さない）、スマホ幅の「自分」と設定の一覧の一番上の自分のアイコン。アイコンには
  自分の点も描く（`showOffline`：オフライン表示のときは灰色の輪。自分にも offline に見えることが分かるように）。読み上げは
  「自分のステータスを変える（離席中）」。
- **点の大きさ**（2026-10-12 の要望：小さくて見えない）：サイドバーの上の自分のアイコンは 36 px（前は 34 px）、点は 14 px
  （前は 10 px）で、サイドバーの色の 2 px の輪の内側の色は 10 px（前は 6 px）。角から 3 px はみ出す（点の 5 分の 1、
  ほかのアイコンの点は今までどおり 2 px）。取り込み中の白い線は点の幅の 62 %・高さは点の 0.18 倍（14 px で 3 px）、オフライン
  表示の輪は 2 px（12 px 以上の点）。ほかのアイコンの点は §11.9 の規則（2026-10-23 まではアイコンの 0.3 倍、8 px 以上）。明るい色・暗い色の
  サイドバーの両方で確かめた（`Avatar` の `dotSize`、`HEADER_AVATAR_SIZE` / `HEADER_DOT_SIZE`）。
- **在室状況の一覧の点**（2026-10-12 の要望：右下の印が小さすぎる）：一覧の人のアイコンは 36 px（前は 30 px）、点は 14 px（前は 9 px）
  で、画面の地の色の 2 px の輪。大きさはアイコンのおよそ 5 分の 2（`boardDotSize`：12 px 以上、40 px なら 15 px）。明るい色・暗い色の
  両方で確かめた（`BOARD_AVATAR_SIZE`、`tests/attendance.test.tsx`）。
- **名前の下の 1 行**は自分の今の見え方で、点はアイコンの 1 つだけ：「取り込み中（〜15:30）」「取り込み中（解除するまで）」「離席中」
  「オフライン表示」、自動のときはほかの人に見える状態（「オンライン」、5 分使わなければ「離席中」）。以前はここにサーバとの接続
  （緑の点と「オンライン」）を出していて、取り込み中でも緑の点と「オンライン」が見えて食い違っていた。接続が切れている間だけ、
  この行は接続の状態（「接続中…」「再接続中…」、警告の色、点ではなく圏外のアイコン）になる。
- **メニュー**（Radix のドロップダウン。↑↓・→ で入れ子を開く・← で戻る・Esc で閉じる）：
  1. 見出し：自分のアイコン（点つき）・名前・今の状態（「オンライン（自動）」「離席中」「取り込み中（〜15:30）」
     「取り込み中（解除するまで）」「オフライン表示」）。取り込み中なら右に「解除」。
  2. ステータス（絵文字と一言）があればその行（押すと「ステータスを設定」）。
  3. 4 つの選択（点・名前・説明の 1 行・今の選択にチェック）：オンライン（自動）、離席中、取り込み中 ›（入れ子に「取り込み中にする
     長さ」と §11.2 の 7 つ）、オフライン表示。押すとすぐ変わって閉じる。
  4. 「ステータスを設定」（M11d のダイアログ）、在室状況 ›（有効でゲストでないとき。入れ子に自分の状態と「在室状況を開く」。
     メモの規則は §7.1 と同じ）、「プロフィールを編集」、設定。
- **見出しの「解除」は一時停止だけを終える**：端末は `PATCH /users/me {dnd_until: null}`（設定の「再開」と同じ呼び出し）を送り、
  `status: "auto"` は送らない。別に選んでいた離席中や設定の「在席を隠す」はそのまま残る（§11.1 の優先順で、解除のあとの見出しは
  「離席中」や「オフライン表示」になりうる）。3 端末とも同じ。
- 時刻は端末のタイムゾーンで「15:30」（今日）か「10/10 23:59」（ほかの日）。
- 変更は答えの `UserMe` ですぐ反映し、ほかの端末は `user.updated`（自分についての `updated_at` が新しい）で `GET /users/me` を
  読み直す。読み直す前でも、UserPublic の `dnd_until` は新しいものを使う（`currentMe`）。
- 通知：取り込み中の間、Desktop / Web は自分の通知（OS の通知）も出さない（M12c のまま、`dnd_until` を見る）。テスト通知の
  振る舞いは PUSH_NOTIFICATIONS.md のまま。
- 実装：`ui/presence.ts`（規則）、`ui/MyStatusMenu.tsx`（メニュー）、`Avatar` の点、`Store.presenceOf`（見た目）と
  `Store.connectionOf`（フレームの値）。テスト：`tests/presenceMenu.test.tsx`。

### 11.7 iOS / Android（2026-10-09 に実装）

Web と同じ規則（§11.1〜§11.6）で作った：

- **データ**：`UserMe.presence_manual`（`"away"` か null。知らない値は null と同じに扱う）を読む。`dnd_until` は UserPublic のまま。
  自分の選択は §11.1 の優先順で決める。「解除するまで」は `dnd_until >= 9999-01-01T00:00:00Z`。
- **送る**：`PUT /users/me/presence`。取り込み中は `duration` と `tz`（`TimeZone.current.identifier` / `ZoneId.systemDefault().id`）。
  答えの `UserMe` で自分を置き換える。
- **見た目**：§11.5 の順で、点を描くところすべて（DM の一覧・メンバーの一覧・プロフィールカード・ホーム・メッセージの送り主）。取り込み中は赤い丸
  （Desktop / Web と同じ。2026-10-13 までは白い横棒があった。読み上げは「取り込み中」）。一番早い `dnd_until` に 1 つのタイマーで描き直す。
- **置き場所**：「自分」タブ（または設定）の一番上の自分のアイコンを押すと、ボトムシートかメニュー（§11.6 の並び。取り込み中は
  長さの選択に進む）。見出しの「取り込み中（〜15:30）」と「解除」も。「解除」は §11.6 と同じく `PATCH /users/me {dnd_until: null}`
  （離席中・「在席を隠す」は残る）。
- **拒まれた変更は、その理由をシート／メニューの中に出す**（iOS。通信の失敗や古いサーバの 404 など。シートは閉じず、チェックは
  元の選択のまま）。
- 設定の「通知を一時停止」はそのまま残し、「解除するまで」を正しく出す（「〜12/31 まで」にしない）。
- 文言は ja / en / zh-Hans（§11.1・§11.2 の表のとおり）。
- 取り込み中の間は、アプリの中の通知（バナー）も出さない（今の `dnd_until` の判定のまま）。Android にはこの判定が無かったので
  足した（手動の `dnd_until` だけを見る。おやすみ時間とリマインダーは今まで通り）。
- 実装：
  - iOS：シート（在室状況のピルの `AttendanceQuickSheet` と同じ形。ネイティブの Menu では見出しの「解除」と、長さに進む行の
    チェックが出せないため）。ホームの左上のアイコン（`HomeAvatarButton`、今までは「自分」を開いていた）と「自分」の見出しの
    アイコンから開く。「自分」へは下のタブ（iPad はシートの「設定」）。点は `PresenceDot`、`Store.presenceOf` / `connectionOf`。
    アイコンの上の点は、アイコンに点より 2 pt 大きい穴を開けて（`badgeHole`）その中に描く。縁はアイコンの後ろの色（行・
    グループの行・シート・バー）になり、点はいつも不透明（以前は `systemBackground` の縁を描いていたので、ダークのグループの行では
    黒い縁になり、iOS 26 のガラスのシートとバーでは点が下のアイコンと混ざって透けて見えた。iOS build 111 の報告）。クイックメニューの
    シートは地を塗る（`.presentationBackground`、MOBILE_POLISH.md C4 と同じ）。テスト：`PresenceMenuTests.swift`。
  - Android：Material 3 の `ModalBottomSheet`（在室状況のシートと同じ形）。スマホ幅の上部バーの自分のアイコン（今までは自分タブ）と
    自分タブの見出しのアイコンから開く。規則は `ui/Presence.kt`（`PresenceRules`）、期限は `DndExpiryTimer`。テスト：`PresenceTest`。
  - 共有のベクタ：`apps/shared/presence-rules.json`（自分の選択・見た目・解除するまで・終わりの表示・一番早い期限・送る本文・長さ）。
    今は iOS だけが読む。

### 11.8 やらないこと（今は）

- 離席中の期限（「1 時間後に戻す」）。要るなら `presence_manual_until` を足す（今は解除するまで）。
- 一定時間使わなかったら自動で取り込み中にする、カレンダーの予定で取り込み中にする。
- 取り込み中の人への投稿で「通知が止まっています」と出すこと。

### 11.9 点の大きさの規則と「通知を一時停止中」の印（2026-10-23、3 つの端末）

利用者の要望（2026-10-23）：スマホのホームの「ダイレクトメッセージ」のアイコンの右下の点が小さい。Desktop のスレッドの欄の点も
小さい。ほかの小さすぎる所もそろえて直す。名前の横の 🔕（橙色の絵文字）をもっと落ち着いたアイコンにする。

**点の規則**（アイコンの一辺 `s`。px / pt / dp は同じ数。Desktop / Web は `avatarDotSize`・`presenceRing`・`presenceOverhang`、
iOS は `PresenceDotRule`、Android は `PresenceDotRule`）：

- **点の直径 D**（縁を含む）＝ `s × 0.38` を四捨五入して **10〜20** に収める。10 は読める最小（縁の内側の色が 7）。
  18〜26 → 10、28〜30 → 11、32 → 12、34 → 13、36 → 14、40 → 15、48 → 18、52 以上 → 20。
- **縁 R** ＝ `D × 3 / 10` を四捨五入して 2 で割る（0.5 刻み）：D が 10〜11 → 1.5、12〜14 → 2、15〜18 → 2.5、19〜20 → 3。
  色のある点の縁（後ろの色。Desktop と iOS は切り抜き、Android は行の色で塗る）、オフラインの輪のすき間、輪の灰色の線の太さは
  すべてこの R。取り込み中の赤い丸もほかの点と同じ大きさ。
- **はみ出し O**（点の外側の端がアイコンの角からどれだけ出るか）＝ `D × 0.2` を四捨五入（2 以上）。**アイコンが 20 以下のとき**は
  `D × 0.3`（10 の点で 3）。
- 四捨五入はどの端末も「0.5 は上へ」（Kotlin の `round` は偶数への丸めなので使わない）。

**小さなアイコン（20 以下）**：隠さず、最小の 10 の点を出し、はみ出しを大きくする（3）。アイコンに乗るのは点の左上の 7 ほどで、
真ん中の頭文字（アイコンの 0.42 倍の字）にはほぼかからない。サイドバーの DM（18 px）やジャンプ・検索の候補（20〜24 px）では
点が在席を知る唯一の手がかりなので、隠すより小さくても出す方を選んだ（Slack も同じ大きさの所に点を出す）。

**点の位置の基準**（2026-12-21、利用者の声「スレッド一覧の在室などを表すバッジが、少しずれているような」）：点はアイコンの外枠の
角から、切り抜き（`presenceCutout`）は中の画像の角から置く。Desktop / Web の `Avatar` は呼び出し側のクラスを外枠と中の画像の
両方に付けていたので、スレッドの一覧などが付けた余白（`mt-0.5`）で画像だけが外枠の中で 2 px 下がり、点と切り抜きがずれていた。
今は呼び出し側のクラスは外枠だけに付け、画像は外枠をちょうど埋める（角の丸みは受け継ぐ）。

**わざと決めていた大きさはそのまま**：サイドバーの上の自分のアイコン（36 px に 14 px・縁 2 px、§11.6）と在室状況の一覧
（`boardDotSize`、36 px に 14 px）は規則と同じ数なので定数を残した。iOS のホームの左上の自分のアイコン（30 pt に 9 pt の色＋2 pt の穴、
接続の状態とおやすみ時間のベルも出す `HomeAvatarButton`）も規則より大きいので残した。

**変えた所**（アイコン → 前の点 → 新しい点。点は縁を含む直径）：

| 端末 | 場所 | アイコン | 前 | 後 |
| --- | --- | --- | --- | --- |
| Desktop / Web | サイドバーの DM | 18 | 8（縁 1、はみ出し 2） | 10（縁 1.5、はみ出し 3） |
| Desktop / Web | 検索の候補（人） | 20 | 8 | 10（はみ出し 3） |
| Desktop / Web | ジャンプ・ホームの DM・新しいメッセージの宛先・スレッドの一覧の返信・検索の結果（小） | 24 | 8（縁 1〜2） | 10（縁 1.5） |
| Desktop / Web | スレッドの欄の送り主 | 30 | 9 | 11（縁 1.5） |
| Desktop / Web | 検索の結果の送り主 | 32 | 10 | 12 |
| Desktop / Web | メンバーの一覧（ディレクトリ） | 34 | 10 | 13 |
| Desktop / Web | 会話の送り主・スレッドの一覧の親 | 36 | 11 | 14 |
| Desktop / Web | 自分のメニューの見出し・設定（狭い）・スマホ幅の DM の一覧 | 40 | 12 | 15（縁 2.5） |
| Desktop / Web | プロフィールカード | 56 | 17 | 20（縁 3） |
| Desktop / Web | 設定の自分（ページ） | 64 | 19 | 20（縁 3） |
| iOS | ホームの DM・自分のメモ | 22 | 8.6（色 4.6＋縁 2） | 10（色 7＋縁 1.5） |
| iOS | スレッドの一覧の返信 | 22 | 8.6 | 10 |
| iOS | ジャンプ・移動の候補 | 24 | 9.2 | 10 |
| iOS | 検索の候補（人） | 26 | 9.8 | 10 |
| iOS | チャンネルのメンバー | 28 | 10.4 | 11 |
| iOS | 在室状況の一覧 | 32 | 11.6 | 12 |
| iOS | 検索の結果の送り主 | 34 | 12.2 | 13 |
| iOS | 会話の送り主・DM タブ・スレッドの一覧の親・自分（ほか） | 36 | 12.8 | 14 |
| iOS | メンバーの一覧 | 40 | 14 | 15 |
| iOS | 自分のメニュー | 44 | 15.2 | 17 |
| iOS | プロフィール・自分の見出し | 64 | 21.2 | 20 |
| Android | ホームの DM | 24 | 7.7（色 3.7＋縁 2、角の内側） | 10（色 7＋縁 1.5、角から 2 はみ出す） |
| Android | 検索の候補・結果・チャンネルのメンバー | 28 | 9 | 11 |
| Android | 保存したメッセージの送り主・上部バーの自分（スマホ） | 32 | 10.2 | 12 |
| Android | 会話の送り主・スレッドの一覧・検索の結果・メンバーの一覧・在室状況 | 36 | 11.5 | 14 |
| Android | DM タブ | 40 | 12.8 | 15 |
| Android | 自分のメニュー | 48 | 15.4 | 18 |
| Android | プロフィール | 56 | 17.9 | 20 |
| Android | DM の詳細・「自分」の見出し | 64 | 20.5 | 20 |

Android の点は前はアイコンの角の内側に収めていた。ほかの 2 つと同じく角から O だけはみ出すようにした。

**「通知を一時停止中」の印**（手動の一時停止か、おやすみ時間の間。名前の横：メッセージの見出し、DM の行、サイドバー、メンバーの一覧、
ディレクトリ、プロフィールカード）：🔕 の絵文字（橙色）をやめ、ベルに斜線のベクタのアイコンを、周りの字の大きさで、薄い字の色
（二次の文字色）で描く。

- Desktop / Web：lucide の `BellOff`（`PausedBell`、`text-muted`。サイドバーの行はミュートのベルと同じく行の字の色を薄くしたもの）。
  設定の「通知を一時停止」の「一時停止中」の行も同じアイコン。
- iOS：SF Symbol `bell.slash.fill`（`PausedBell`、`.secondary`）。DM の行にはミュートの `bell.slash`（輪郭）も並ぶので、
  塗りの方で区別する。
- Android：Material の `Icons.Filled.NotificationsOff`（`PausedBell`、`onSurfaceVariant`、14 dp）。
- 読み上げは今までどおり「通知を一時停止中」（言葉が横にある所では印は読まない）。文字列 `profile_dialog_notifications_paused` と
  iOS のカタログから絵文字を外した。
- サーバの作る文やプッシュの本文に 🔕 は無い（`server/app/modules/importer/emoji_names.json` は Slack の絵文字名の対応表、
  絵文字の選び出しの `no_bell` はそのまま）。古い端末は 🔕 のまま（§11.5）。


## 12. 部屋ごとの在室（場所、M240、2026-12-06）

利用者の要望（2026-12-06）：研究室（部屋）が 2 つのキャンパスにある（日立に 15 人ほど、水戸に 4 人ほど）。今でも管理者が
「在室（日立）」「在室（水戸）」のように分類 `in_room` の状態を部屋ごとに作れば、ボードは状態ごとに見出しが分かれる。足りないのは
(1) 上の「在室 n 人」・ホームのチップ・ウィジェットが合計しか出さないこと、(2) 部屋ごとのボタンが並んで押し間違えやすいこと。
「場所」を独立した仕組み（ボタン 1 つ + 部屋を選ぶ、学内もキャンパスごと）にする案は、データの持ち方が変わるので採らない
（2 部屋ならこの形で足りる。利用者の決定「おすすめの改修を」2026-12-06）。

### 12.1 決めたこと

| # | 項目 | 決定 |
| --- | --- | --- |
| P1 | 場所の持ち方 | **ワークスペースの状態に短い名前 `place` を足す**（「日立」「水戸」。20 文字まで、前後の空白を落とし、空は null）。分類は問わない（「学内（日立）」に `place = 日立` も付けられる。付けるかどうかは管理者が決める）。個人の状態には付けない（null のまま。付けようとすると 422） |
| P2 | 内訳を出す条件 | 消していないワークスペースの状態のうち、分類 `in_room` で `place` を持つものの **場所が 2 種類以上** あるとき。場所の並びは、その場所を持つ最初の状態の `position` の順 |
| P3 | 内訳の数え方 | 場所ごとに、その場所の `in_room` の状態にいる人を数える（消した状態にまだいる人も、その状態の場所が内訳の場所なら数える。2026-12-07、Android の実装に合わせた）。場所の無い `in_room` の状態（と個人の `in_room` の状態）にいる人は合計にだけ入る。合計は今までどおり分類 `in_room` の全員 |
| P4 | 内訳の出し方 | ボードの上：「在室 15 人（日立 12・水戸 3）」（0 人の場所も出す）。ホームのチップ（自分の状態）は変えない。ウィジェットの在室の数も同じ内訳。英語は "15 in the room (Hitachi 12 · Mito 3)" の形（場所の名前は管理者の入れたまま） |
| P5 | 普段の部屋 | 各自が **普段の部屋 `home_place`**（場所の名前か null）を決められる。内訳が出るとき（P2）だけ選択肢を出す。ボタン（と素早い切り替え）の並びで、**ほかの場所の状態**（`place` があって普段の部屋と違うもの。分類は問わない）をワークスペースの状態の後ろ（自分の個人の状態の前）へ回す（それぞれの中は `position` の順）。並べ替えるのは、内訳が出て（P2）、普段の部屋がその場所のどれかのときだけ（普段の部屋が無い・消えた名前なら管理者の並び）。ケースは apps/shared/attendance-places.json |
| P6 | 古い端末 | `place`・`home_place` を知らない端末は今までどおり（合計だけ、管理者の並び）。壊れない |
| P7 | 外のシステム | 送信 Webhook の `from`・`to` に `place`（null 可）を足す。受信 API は変えない（状態は今までどおり id か名前で指す） |

### 12.2 データ（移行 0152）

```sql
ALTER TABLE attendance_states ADD COLUMN place varchar(20);   -- P1。個人の状態（owner_id あり）は NULL のまま
CREATE TABLE attendance_prefs (                                -- 人ごとの設定（今は普段の部屋だけ）
  user_id    uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  home_place varchar(20),
  updated_at timestamptz NOT NULL
);
```

### 12.3 API（§3 への追加。今までの形は変えない）

- `AttendanceStateOut += { place: string | null }`。`AttendanceBoardOut += { home_place: string | null }`（自分の普段の部屋）。
- 管理：`POST /admin/attendance/states` と `PATCH /admin/attendance/states/{id}` が `place?: string | null` を受ける（`null` か空で外す）。
  個人の状態の `POST` / `PATCH /attendance/my-states` に `place` を送ると `422 validation_error`。
- `PUT /attendance/me/home-place {place: string | null}` → `{ home_place }`。`place` は、消していないワークスペースの状態のどれかの
  `place`（大文字小文字は区別しない比較で、保存はその状態の書き方に合わせる）か null。ほかは `422 attendance_place_invalid`。
  ゲストは `403 guest_restricted`、オフのときは `409 attendance_disabled`。人ごとに 1 分 30 回（`PUT /attendance/me` と同じ枠）。
- イベント：状態の `place` が変わったときは今までどおり `attendance.config_updated`（全員）。自分の普段の部屋が変わったときは
  `attendance.config_updated` を **本人の端末だけ** に送る（ほかの端末が `GET /attendance` を読み直してそろう）。
- 送信 Webhook の本文（§5.2）：`from` と `to` に `"place": "日立" | null`。
- OpenAPI と端末の型を作り直す。エラーコード `attendance_place_invalid` は apps/shared のエラー文言の表に足す（3 端末の文言）。

### 12.4 画面

- **ボード**（Desktop / Web・iOS・Android）：上の「在室 n 人」を P4 の内訳つきに。見出し（状態ごと）は今までどおり。
- **自分のボタン・素早い切り替え**：P5 の並び。
- **普段の部屋の選択**：在室状況の画面の自分のボタンの近く（Desktop は自分のボタンの行の右の「普段の部屋：日立 ▾」、
  スマホは在室状況の画面の ⋯ か自分の状態の欄の下に 1 行）。選択肢は場所の名前と「指定しない」。内訳が出ないときは出さない。
- **管理 →「在室状況」**（Desktop / Web）：ワークスペースの状態の編集に「場所」の欄（任意、20 文字。説明「部屋やキャンパスが複数あるとき、
  在室の人数を場所ごとに数えます」）。スマホに状態の管理の画面があるなら同じ欄を足す。
- **ウィジェット**（iOS・Android の在室状況のウィジェット）：在室の数に P4 の内訳（幅が足りなければ合計だけ）。
- 文言は ja / en / zh-Hans。

### 12.5 テスト

サーバ：`place` の作成・変更・外す・個人の状態での 422、`home_place` の設定・不正な名前・大文字小文字・ゲスト・オフ、本人だけへの
`config_updated`、Webhook の本文の `place`、移行 0152 の上げ下げ。端末：内訳の計算（P2・P3 の境目：場所 1 種類では出さない、場所の
無い在室、個人の在室、0 人の場所）と並べ替え（P5：普段の部屋なし・名前が消えた・ほかの場所が後ろ）を 3 端末で同じケースにする
（apps/shared にケースの JSON を置いて 3 端末のテストが読む）。

### 12.6 実装（サーバ・Desktop / Web、2026-12-07）

上の形のとおり（API の形は変えていない）。決めたこと・細かいところ：

- **スキーマ**：管理の作成・変更は `AttendanceWorkspaceStateCreate` / `AttendanceWorkspaceStateUpdate`（個人の状態の
  `AttendanceStateCreate` / `AttendanceStateUpdate` に `place` を足したもの）。個人の状態の API は今までの形のまま（`extra` を拒むので、
  `place` を送ると 422 `validation_error`）。JSON の名前と中身は §12.3 のとおりで、名前は OpenAPI の上だけの違い。
- **`place` の整え方**：前後の空白を落とし、空と null は無し、20 文字を超えると 422 `validation_error`（中の空白はそのまま）。
  ほかの状態の場所と書き方をそろえることはしない（「Mito」と「mito」は別の場所になる。管理者が直す）。
- **`PUT /attendance/me/home-place`**：本文の `place` は省略できる（省略・null・空 = 指定なし。nil を書かない端末の JSON のため）。
  照らし合わせは消していないワークスペースの状態の `place`（分類は問わない）を `position` の順に見て、大文字小文字を区別せず最初に
  合ったものの書き方で保存する。200 文字を超える本文は 422 `validation_error`、ほかの合わない名前は 422 `attendance_place_invalid`。
  順は：枠（429）→ ゲスト（403）→ オフ（409）→ 名前（422）。今と同じなら何も書かず、イベントも出さない。変わったときだけ
  `attendance.config_updated` を outbox の audience `user`（本人）で書く。
- **ボードの `home_place`**：保存した値をそのまま返す（どの状態の場所でもなくなった名前もそのまま。端末は P5 で並べ替えない）。
  オフのときは null。
- **匿名化**：`attendance.forget_in_tx` が `attendance_prefs` の行も消す。
- **Webhook**：`from` / `to` に `place`（テスト送信の `to` も）。
- **MCP**（docs/MCP.md の在室状況の道具）：場所のある状態は人の行と選べる状態に `place` を足す。
- **Desktop / Web**：
  - P2〜P5 は `src/ui/attendancePlaces.ts`（`attendancePlaces`・`inRoomBreakdown`・`myButtonOrder`）。テスト
    `tests/attendancePlaces.test.tsx` が apps/shared/attendance-places.json のすべてのケースを走らせる。場所の名前は書かれたまま比べる。
  - ボードの上の数は「在室 3 人（日立 2・水戸 1）」/ "3 in the room (日立 2 · 水戸 1)" / 「在室 3 人（日立 2、水戸 1）」。
    サイドバーやホームの数（バッジ）は合計のまま。
  - 自分のボタン・素早い切り替えのピル・ステータスのメニューの在室状況の行は、どれも同じ `myChoices` で P5 の並び。
  - 「普段の部屋：」の選択は、内訳が出るときだけ自分のボタンの行の右（狭い幅では折り返して下）。選択肢は内訳の場所と「指定しない」。
    保存した名前が内訳の場所に無いときは「指定しない」と見える（並べ替えないため）。
  - 管理の状態の編集に「場所（なくても可）」（20 文字、説明は §12.4 の文）。一覧の行の分類の横に場所。自分用の状態の編集には出さない。

### 12.7 実装（Android、2026-12-07）

- 規則は `ui/AttendancePlaces.kt`（P2・P3・P5。名前は書いたまま比べる）。`AttendanceRules.myChoices`（自分のボタン・素早い切り替えの
  シート・ウィジェットのボタン）・`placeCounts`・`inRoomText` がこれを使う。消した状態にいる人は合計に入り、その状態の場所が内訳の
  場所なら内訳にも入る。
- 在室状況の画面：上の「在室 n 人」に内訳。自分の状態の欄の下に 1 行「普段の部屋：日立 ▾」（内訳が出るときだけ。メニューは
  説明・場所・「指定しない」、今の値に印。`PUT /attendance/me/home-place` の答えでその場で並べ替える。ほかの端末は
  `attendance.config_updated` で読み直す。今の値が場所に無い名前なら「指定しない」と出す）。
- ウィジェット：スナップショットに内訳の場所と自分以外の人数を持ち、自分は見せている状態の場所に足す（押した直後も）。在室の数は
  文字の幅を見積もって入るときだけ内訳つき（4×1 は見出しの右、2×2・4×2 はメモの後ろ。入らなければ合計だけ）、読み上げは常に
  内訳つき。2×1・2×2 の切り替えは並びの最初の在室の状態なので、普段の部屋の状態になる。
- スマホに状態の管理の画面は無いので「場所」の欄は無い。文言は ja / en / zh-Hans（`strings_attendance.xml`。区切りは「・」/ " · " /
  「、」）。`attendance_place_invalid` の文言は errors.json から生成する `ErrorMessages.kt` に入る（それまでは 422 の一般の文言）。
- テスト：`AttendancePlacesTest`（共有のケースすべてを純粋な規則・ボードの規則・ウィジェットのスナップショットで。ほかに
  ボードに載らない人、ウィジェットの自分の数え方、文言、幅、M240 より前のスナップショットとサーバの JSON）。

### 12.8 実装（iOS、2026-12-07）

- 規則は `Widget/AttendancePlaces.swift`（P2・P3・P5。名前は書いたまま比べ、空の名前は場所なし）。アプリとウィジェットの両方に入る
  （`AttendancePlaceState` に `AttendanceStateOut` と `AttendanceWidgetState` が従う）。`AttendanceRules.myChoices`（自分のボタン・
  素早い切り替えのシート・「自分」のステータスのシート）と `AttendanceWidgetRules.choices`（ウィジェットのボタン・小さいウィジェットと
  コントロールの切り替え。最初の在室の状態が普段の部屋のものになる）がこれを使う。消した状態にいる人は合計に入り、その状態の
  場所が内訳の場所なら内訳にも入る。
- 在室状況の画面：右上の「在室 n 人」は内訳があれば 2 行（「在室 15 人」の下に小さく「日立 12・水戸 3」。1 行では中央の題と
  ぶつかる）、VoiceOver は「在室 15 人（日立 12・水戸 3）」と 1 文で読む。**普段の部屋**は「自分の状態」の欄のボタンとメモの下の
  1 行（メニューの Picker：「指定しない」と場所。内訳が出るときだけ。画面に ⋯ のメニューは無いので欄の中に置いた）。欄の下に
  「普段の部屋を決めると、ほかの場所の状態はボタンの後ろに並びます」。選ぶとすぐ並べ替え、`PUT /attendance/me/home-place` が
  断れば元に戻してバナー。今の値が場所に無い名前なら「指定しない」と出す。ほかの端末は `attendance.config_updated` で読み直す。
- ウィジェット：スナップショットに `place` と `homePlace`（無い古いファイルも読める）。中（systemMedium）は左の列が狭いので、
  「在室 n 人」の下の行を名前の代わりに内訳（「日立 2・水戸 1」、顔の並びで誰かは分かる）。小（systemSmall）とロック画面の長方形は
  `ViewThatFits` で「在室 3 人（日立 2・水戸 1）」が 1 行に入るときだけ内訳つき（小は顔と並ぶのでふつうは合計だけ、長方形は名前の
  代わりに入る）。円形と 1 行（インライン）は合計のまま。読み上げは内訳つき。
- スマホに状態の管理の画面は無いので「場所」の欄は無い。文言は ja / en / zh-Hans（区切りの鍵「%@・%@」：「・」/ " · " /「、」）。
  `attendance_place_invalid` の文言は errors.json から生成する `ErrorMessages.swift` に入る（それまでは 422 の一般の文言）。
- テスト：`AttendancePlacesTests`（共有のケースすべてを純粋な規則・アプリのボード・ウィジェットのスナップショットで。ほかに
  ボードに載らない人、空の名前、文言、Picker の選択、デコード（古いサーバ）、古いスナップショット、ストア、`PUT` の本文と 422、
  ほかの端末で変えたときの読み直し、2 か所のウィジェットの顔）。
