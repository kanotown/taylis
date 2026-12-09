# SIGN_IN（個人の Google・Sign in with Apple・パスワード、M214〜M219）

**状態（2026-12-03）**：M48（docs/SSO.md）の「Google でログイン」を、招待した人の個人の Google アカウントと
iPhone / iPad の Sign in with Apple に広げ、パスワードと並べて使えるようにする。§12 の 11 項目は利用者がすべて推奨どおりに決定
（2026-12-03）。**M214（サーバ、移行 0144）と M218（中継の取り消し）は実装済み**（§14）。**M215（Desktop / Web、§14.8）・
M216（iOS / iPadOS、§15）・M217（Android、§14.10）も実装済み**。開発者ポータルの Capability と中継の鍵は 2026-12-03 に用意した。
実機での Apple・Google の確かめと M219（ほかの端末での承認）はこれから。本番の `SSO_GOOGLE_PERSONAL_ACCOUNTS` は、M216 の iOS が
App Store に出るまで `off`（§12 の 1）。**2026-12-09 更新**：Sign in with Apple の入った iOS 1.1.0 が審査を通り、
研究室の本番（Google の組織のログインがあるサーバ）を `invite` にした（OAuth 同意画面は外部・本番環境）。パスワードで入っていた人は
「ログイン方法」で自分の Google を連携して切り替える（管理者・メールでの結び付けは無い、§2）。

## 0. 利用者の決定（2026-12-03）と要点

卒業生（OB・OG）は大学の Google Workspace のアカウントを持たない。利用者の決定：

- **招待した人は個人の Google アカウント（Gmail など）でもログインできる**。自由登録はしない：個人のアカウントが入れるのは
  招待リンクから、またはログイン中の本人が設定から連携したときだけ。結び付けはメールアドレスではなく provider の `sub`。
- **iPhone / iPad には Sign in with Apple** を置き、App Store の審査ガイドライン 4.8 を満たす。iOS では個人のアカウントの
  Google を出すところに必ず Apple も出す。ほかの端末は Google（Apple は無理なく出せるときだけ）。
- **ユーザー名とパスワードのログインは残す**（管理者、Google・Apple を使わない人、今の利用者）。

| 問い | 答え | 節 |
|---|---|---|
| データ | `user_identities` に `kind`（`organization` / `personal`）などを足し、provider に `apple`。チケットに用途（`login` / `claim`）。招待に `target_user_id`（復帰リンク）。セッションに `auth_method`・`reauth_at` | §4 |
| 組織と個人の見分け | ID トークンの `hd` が許可ドメインで、アドレスのドメインとも一致すれば組織。ほかはすべて個人。個人は `SSO_GOOGLE_PERSONAL_ACCOUNTS=invite` のときだけ受け、メールで結び付けず、自動で作らない | §2・§5.4 |
| 招待・連携の運び方 | 招待トークンや「誰に結ぶか」をブラウザ・Google に通さない。Google・Apple の結果は「claim チケット」（誰の外部アカウントかの証明だけ。10 分・1 回・verifier 付き）にし、結び付けはチケットを使う API（招待の受諾・設定の連携）の中だけで行う | §5.2〜§5.7 |
| Apple（iOS） | `ASAuthorizationAppleIDProvider`。サーバは Apple の JWKS で ID トークンを確かめる（`aud` = bundle ID、既定 `jp.chikuwachat.ios`）。nonce はサーバが出し、サーバの URL と結んで別のサーバでの使い回しを防ぐ。サーバに Apple の鍵・登録は要らない | §5.3 |
| Apple の取り消し | 削除のときアプリがもう一度 Apple で確かめて authorization code を得て、開発者の中継に直接渡す。中継が Sign in with Apple の鍵で client secret を作り、code → refresh token → `/auth/revoke`。何も保存しない。できないときは TN3194 の手順（本人に手で止めてもらう） | §6 |
| ほかの端末の Apple | Android・Desktop・Web に Apple のボタンは出さない。「ほかの端末で承認してログイン」（コード・QR）と、本人が決めるパスワードで代える | §7 |
| 4.8 | 個人の Google を受けるサーバは必ず Apple も受ける（設定の不変条件）。Apple を出さない古い iOS アプリでは個人のアカウントを断る | §8 |
| パスワード | 残す。設定「ログイン方法」で連携・解除・パスワードの設定・削除。最後の 1 つは外せない。2 要素認証はパスワードのログインだけ（今のまま） | §5.7・§9.3 |

## 1. 方針

- **招待制のまま**。個人の Google・Apple のアカウントが新しいアカウントになるのは招待の受諾だけ。管理者の「復帰リンク」（§5.6）と
  本人の連携（§5.7）は、今あるアカウントにログイン方法を足すだけ。
- **証明と結び付けを分ける**。Google（ブラウザ）・Apple（ネイティブのシート）の結果は、どちらも `sso_tickets` の 1 行（チケット）になる。
  ログインはチケットを今の `POST /auth/sso/exchange` で、招待・連携・再確認はそれぞれの API で使う。callback では結び付けない
  ので、攻撃者が始めたサインインに被害者が Google でログインしても、チケットは被害者の端末に戻り、verifier を持つ攻撃者には
  渡らず、何も結び付かない（スキームの横取りという残る弱さは §10.1）。
- **最後の 1 つを外させない**。本人の操作では、使えるログイン方法（§2）が 0 になる解除・削除を断る。
- **Apple はネイティブだけ**（iOS / iPadOS）。Apple の Web の流れ（Services ID と戻り先のドメインの登録）は、任意のセルフホストの
  サーバには使えない（§7）。
- **今のアプリ・API はそのまま動く**。`GET /auth/methods` と招待の応答は項目を足すだけ。古いアプリは今までどおりパスワードと
  組織の Google を使う（iOS の 4.8 のための制限だけ §8）。

## 2. アカウントの種類

| 種類（`provider` / `kind`） | 見分け方 | ログイン | 新しいアカウント | メールでの結び付け |
|---|---|---|---|---|
| 組織の Google（`google` / `organization`） | `hd` が `SSO_GOOGLE_ALLOWED_DOMAINS` のどれかで、アドレスのドメインと一致、`email_verified` | 今までどおり | 招待、または `SSO_AUTO_PROVISION=true` の自動作成 | する（今までどおり。`email_domain_reserved` も） |
| 個人の Google（`google` / `personal`） | 上に当たらない Google アカウント（Gmail、ほかの組織の Workspace、大学のアドレスで作った個人のアカウント）。`email_verified` は求める | 結び付いた `sub` だけ。`SSO_GOOGLE_PERSONAL_ACCOUNTS=invite` の間だけ | 招待だけ | しない |
| Apple（`apple` / `personal`） | Apple の ID トークン | 結び付いた `sub` だけ。iOS / iPadOS のアプリから | 招待だけ | しない |
| パスワード | `users.password_hash` | 今までどおり（2 要素認証も） | 招待（パスワードを決めて参加）、管理者の作成 | — |

- 1 つのアカウントに、パスワード 1 つと外部のアカウント 5 つまで（例：大学の Google・個人の Google・Apple）。同じ外部のアカウントは
  1 人にしか結び付かない（今の一意の索引（`provider`, `subject`））。
- 個人の Google・Apple のアドレスは `user_identities.email`（記録用）にだけ置き、`users.email`（プロフィール）には写さない。Taylis は
  メールを送らないので、Apple の「メールを非公開」（`…@privaterelay.appleid.com`）でも困らない。
- **使えるログイン方法**：パスワード、または今このサーバで有効な外部アカウント（組織の Google は Google が有効でそのドメインが
  許可されている間、個人の Google は `SSO_GOOGLE_PERSONAL_ACCOUNTS=invite` の間、Apple は Apple が有効な間）。卒業で消えた大学の
  アカウントはサーバには分からないので使えるものとして数え、画面の注意（§9.3）と卒業前の案内（§5.8）で補う。

## 3. 設定（環境変数、サーバごと）

| 変数 | 既定 | 意味 |
|---|---|---|
| `SSO_GOOGLE_PERSONAL_ACCOUNTS` | `off` | `invite`：個人の Google アカウントを、招待・復帰リンク・本人の連携で結び付けたものに限って受け付ける。`off`：今までどおり組織のアカウントだけ |
| `SSO_APPLE` | `auto` | `auto`：`SSO_GOOGLE_PERSONAL_ACCOUNTS=invite` のときだけ有効。`on`：いつも有効（個人の Google なしで Apple だけ）。`off`：無効 |
| `SSO_APPLE_AUDIENCES` | `jp.chikuwachat.ios` | 受け付ける ID トークンの `aud`（アプリの bundle ID、カンマ区切り）。自分でビルドしたアプリ（別の bundle ID）を使うサーバはそれを足す |

- Google が有効になる条件を「ID・secret・`PUBLIC_BASE_URL` と、許可ドメイン **または** `SSO_GOOGLE_PERSONAL_ACCOUNTS=invite`」に変える
  （卒業生だけのサーバのように、ドメインを持たないサーバもありうる）。
- Apple は `PUBLIC_BASE_URL` が要る（nonce に結ぶ発行元、§5.3）。Apple に登録するもの・秘密は無い。サーバから
  `https://appleid.apple.com/auth/keys` に出られること。
- **不変条件（4.8、§8）**：`SSO_GOOGLE_PERSONAL_ACCOUNTS=invite` なのに Apple が無効（`SSO_APPLE=off`、または `PUBLIC_BASE_URL` が無い）
  なら、起動時にログへ理由を出し、個人の Google を `off` として動く。
- Google Cloud の OAuth 同意画面：個人のアカウントを受けるには種類「外部」・公開ステータス「本番環境」にする（「内部」は組織の
  アカウントしか Google の画面を通さず、「テスト」は登録したテストユーザーしか通さない）。スコープは機密でない `openid email profile`
  だけなので機密スコープの審査は要らない。同意画面にロゴ・アプリ名を出すならブランドの確認が要る（有効にするときに Google の今の
  決まりを確かめる）。
- 有効にした後で `off` に戻すと、個人の Google だけの人はログインできなくなる。管理のユーザーの一覧に「ログインできない」を出す（§5.8）。

## 4. データ（移行 0144）

```sql
ALTER TABLE user_identities                      -- provider: 'google' | 'apple'（CHECK は付けない。ロールと同じく値はコードで確かめる）
  ADD COLUMN kind varchar(16) NOT NULL DEFAULT 'organization',  -- organization | personal（既存の行はすべて組織）
  ADD COLUMN hosted_domain citext,                -- Google の hd（ログインのたびに更新）。既存の行は email のドメインで埋める
  ADD COLUMN is_private_email boolean NOT NULL DEFAULT false,   -- Apple の「メールを非公開」
  ADD COLUMN linked_via varchar(16) NOT NULL DEFAULT 'sso';     -- sso（M48 の結び付け・自動作成）| invite | recovery | settings

ALTER TABLE sso_requests
  ADD COLUMN provider varchar(16) NOT NULL DEFAULT 'google',
  ADD COLUMN purpose varchar(16) NOT NULL DEFAULT 'login',      -- login | claim
  ADD COLUMN apple_shown boolean NOT NULL DEFAULT false,        -- 開始した iOS アプリが Apple のボタンを出している（§8）
  ALTER COLUMN code_verifier DROP NOT NULL;                     -- Apple は Google との PKCE が無い（state 列 = request_id）

ALTER TABLE sso_tickets
  ALTER COLUMN user_id DROP NOT NULL,                           -- claim は人に結ばない
  ADD COLUMN provider varchar(16) NOT NULL DEFAULT 'google',
  ADD COLUMN purpose varchar(16) NOT NULL DEFAULT 'login',
  ADD COLUMN subject varchar(255), ADD COLUMN email citext, ADD COLUMN kind varchar(16),
  ADD COLUMN hosted_domain citext, ADD COLUMN is_private_email boolean, ADD COLUMN name varchar(80),
  ADD CONSTRAINT sso_tickets_purpose_ck CHECK (
    (purpose = 'login' AND user_id IS NOT NULL) OR (purpose = 'claim' AND subject IS NOT NULL));

ALTER TABLE invites                              -- 復帰リンク（§5.6）。NULL = ふつうの招待
  ADD COLUMN target_user_id uuid REFERENCES users(id) ON DELETE CASCADE;

ALTER TABLE sessions
  ADD COLUMN auth_method varchar(16),            -- password | google | apple | device（NULL = 0144 より前）
  ADD COLUMN reauth_at timestamptz;              -- 本人と最後に確かめた時刻（ログイン・再確認）。10 分の窓（§5.7）
```

- claim チケットの有効は 10 分（招待のフォームを埋める時間）。login チケットは今のまま 2 分。どちらも 1 回だけ、DB には SHA-256 だけ。
  期限切れは今の 1 時間ごとの掃除で消える。
- 匿名化（`anonymize_in_tx`）は今の `user_identities` と未使用のチケットに加え、その人の未使用の復帰リンクを取り消す。
- M219 の `device_login_requests` は別の移行（0144 の次、§7.2）。
- **0144 を戻して進め直すとき**（レビュー v0.1.105-main）：戻すと `user_identities` の `kind`・`hosted_domain`・`is_private_email`・
  `linked_via` が消える。戻すときにこの 4 つを `user_identities_0144_kept`（古いサーバは読まない）に残し、進め直すときに残っている行へ
  戻してから表を消す。原因：以前は進め直しで全行を最初の移行と同じに分類し直したため、招待した個人の Google が `organization`
  （`hosted_domain` はアドレスのドメイン）になり、組織の許可ドメインで判定された（Apple は非公開アドレスの印を失った）。戻している間に
  古いサーバが作った行は最初の移行と同じに分類する（古いサーバが結び付けるのは組織のアカウントだけ）。
- **外した Google の記録**（移行 0150、レビュー v0.1.105-main、§5.4 の 2）：

```sql
CREATE TABLE sso_link_exclusions (                -- 本人・管理者が外した Google のアカウント
  id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  provider varchar(16) NOT NULL,                  -- google
  subject varchar(255) NOT NULL,
  email citext,                                   -- 外したときのアドレス（同じアドレスの別のアカウントも結び付けない）
  created_by uuid REFERENCES users(id) ON DELETE SET NULL,  -- 外した人（本人か管理者）
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, provider, subject));
```

  戻すと表を消す（古いサーバは、外したアカウントもアドレスで結び付け直す）。

**監査ログ**（チケット・トークン・code は載せない）：

| action | いつ | details |
|---|---|---|
| `auth.sso_login`（今の） | 交換でセッションを開いた | 今の `platform` に `provider`・`kind` を足す |
| `auth.sso_linked`（今の） | 組織の Google をメールで結び付けた | 今のまま |
| `auth.identity_linked` | 招待・復帰リンク・設定で結び付けた | `provider`・`kind`・`email`・`via`（`invite` / `recovery` / `settings`） |
| `auth.identity_unlinked` / `admin.identity_removed` | 本人 / 管理者が外した | `provider`・`kind`・`email` |
| `auth.password_set` / `auth.password_removed` | パスワードの無い人が設定した / 本人が消した | なし |
| `admin.recovery_invite_created` | 復帰リンクを作った（取り消しは今の `admin.invite_revoked`） | `target_user_id`・`expires_at` |
| `auth.recovered` | 復帰リンクを使った | `method`（`password` / `google` / `apple`） |
| `admin.user_created`（今の） | 招待で作られた | 今の `invite_id` に `method` を足す |
| `auth.device_login_approved`（M219） | ほかの端末を承認した | `platform`・新しいセッションの id |
| `admin.user_merged`（M242） | 新しいアカウントを昔のアカウントにまとめた（target = 昔のアカウント） | `source_id`・`identities`（`provider`・`kind`）・`password`・`channels_joined` / `channels_left`（id）・`dms_moved` / `dms_kept`・`messages`・`reactions`（§16.5 8） |
| `admin.user_merged_away`（M242） | まとめた新しいアカウントを匿名化した（target = 新しいアカウント） | なし |

## 5. API

すべて `/api/v1` の下。OpenAPI（`openapi/`）を更新する。

### 5.1 `GET /auth/methods`

```json
{"password": true,
 "google": {"enabled": true, "domains": ["example.ac.jp"], "label": "茨城大学", "personal": "invite"},
 "apple": {"enabled": true},
 "device_approval": true}
```

- `google.personal`：`off` | `invite`。M214 より前のサーバには無い（= `off`）。
- `apple`・`device_approval`（M219）：古いサーバには無い（= 無効）。古いアプリは知らない項目を読み飛ばす（今のまま）。

### 5.2 Google：開始と callback（SSO.md §3 の変更）

`GET /auth/sso/google/start?platform=…&challenge=…&purpose=login|claim&apple_shown=1`

- `purpose`：省略は `login`（今のアプリ）。`claim` は「このブラウザで Google にログインした人が誰か」の証明だけを作る（招待・連携・
  再確認の前段）。招待トークンや連携する人をブラウザに通さない（ブラウザの履歴・同期・アクセスログに残らない）。
- `apple_shown=1`：iOS のアプリが同じ画面に Apple のボタンを出している印（§8）。行の `apple_shown` に写す。
- `hd=<ドメイン>` は、個人を受けない（`personal = off`）で許可ドメインが 1 つのときだけ付ける（個人を受けるなら Google のアカウント
  選択を絞らない）。

callback の 3（ID トークンの検証）の後を次のように変える。戻り先・`iss`・Cookie・`state` の扱いは今のまま。

1. 種類を決める（§2）。個人で `personal = off` → `domain_not_allowed`（今と同じ）。
2. `login`：ユーザーを決め（§5.4）、login チケット（今と同じ）。
3. `claim`：ユーザーを探さない・作らない・結び付けない。claim チケットに `subject`・`email`・`kind`・`hosted_domain`・`name` を持たせる。

新しい `sso_error`：`identity_not_linked`、`app_update_required`。

### 5.3 Apple（iOS / iPadOS）

```mermaid
sequenceDiagram
  participant App as iOS アプリ
  participant Srv as Taylis サーバ
  participant Apple
  App->>Srv: POST /auth/sso/apple/nonce {platform, challenge, purpose}
  Srv-->>App: {request_id, nonce, iss, expires_in: 600}
  App->>App: iss が接続中のサーバ URL と同じか確かめる。raw = "taylis-apple-v1|" + iss + "|" + nonce
  App->>Apple: ASAuthorizationAppleIDRequest（nonce = hex(SHA-256(raw))）
  Apple-->>App: identityToken・authorizationCode・user・fullName
  App->>Srv: POST /auth/sso/apple/verify {request_id, identity_token, full_name?}
  Srv-->>App: {ticket}（login または claim）
  App->>Srv: POST /auth/sso/exchange（login）/ 招待・連携・再確認の API（claim）
```

- `POST /auth/sso/apple/nonce`：`sso_requests` に `provider = 'apple'` の行（`state` 列 = `request_id`、10 分・1 回）。Cookie は使わない
  （ブラウザを通らない）。Apple が無効なら 404 `apple_sign_in_disabled`。
- `POST /auth/sso/apple/verify`：行を使用済みにして commit してから（今の callback と同じ）、ID トークンを確かめる：署名（Apple の JWKS、
  RS256、`PyJWKClient` で鍵の集合を 1 時間キャッシュ。鍵ごとの期限の無いキャッシュ（`cache_keys`）は使わない：レビュー v0.1.105-main、§14.11）、`iss = https://appleid.apple.com`、`aud ∈ SSO_APPLE_AUDIENCES`、`exp`・`iat`、`sub`、
  `nonce = hex(SHA-256("taylis-apple-v1|" + PUBLIC_BASE_URL（末尾の / なし）+ "|" + 行の nonce))`。どれかが違えば
  `401 apple_token_invalid`。`email`・`is_private_email` は記録用（文字列の `"true"` も受ける）。
- **発行元との結び付け**：悪意のあるサーバ A が別のサーバ B の nonce をアプリに渡しても、アプリは raw に A の URL を入れるので、A が
  ID トークンを B に送っても B の計算と合わない（SECURITY.md §6.2、SSO.md §3 の `iss` と同じ「取り違え」への守り）。アプリの側でも
  `iss` が接続中のサーバと違えば断る（「別のサーバからの応答です」）。Google と同じく、アプリのサーバ URL が `PUBLIC_BASE_URL` と
  同じであること。
- **名前**：Apple は `fullName` と `email` を最初の許可のときだけ渡す。アプリは `PersonNameComponentsFormatter` で整えて `full_name`
  （80 文字まで）として送り、サーバは claim チケットの `name`（表示名の初期値）にだけ使う。2 回目以降（ほかのサーバで先に許可した人を
  含む）は名前が無いので、表示名は本人が入れる。
- 要求する scope：招待・連携（claim）は `[.fullName, .email]`、ログイン・再確認・削除は `[]`。
- login の verify では、ID トークンの `sub` で §5.4 の 1 と 3 を行う（Apple には組織の種類が無い）。

### 5.4 ログインでユーザーを決める（SSO.md §4 の変更）

1. `user_identities (provider, subject)` があればその人。ただし：
   - 個人の Google で `personal = off` → `domain_not_allowed`。
   - 個人の Google で `platform = ios` かつ `apple_shown` が無い → `app_update_required`（§8）。
   - 無効化された人・ボット → `account_disabled`（今と同じ）。
   - `last_login_at` と（Google は）`hosted_domain`・`kind` を更新する（同じ `sub` の Workspace が外れた等）。
2. 組織の Google：メールアドレスでの結び付け、自動作成、`not_registered`（今と同じ）。ただし、本人か管理者がこのアカウント（同じ
   `sub`、または同じアドレス）を外した人には結び付けず `identity_not_linked`（`sso_link_exclusions`。自動作成もしない）。結び付け直す
   のは本人の「ログイン方法」からの連携か復帰リンクだけで、そのとき記録を消す（レビュー v0.1.105-main：以前は外しても次のログインで
   アドレスから結び付け直され、「外す」が次のログインまでしか効かなかった）。
3. 個人：`identity_not_linked`（メールでも探さず、`SSO_AUTO_PROVISION` があっても作らない）。

2 要素認証（TOTP）は今までどおり外部アカウントのログインでは求めない（§12 の 3）。

### 5.5 チケットを使う API

| API | 認証 | 受け付けるチケット | 結果 |
|---|---|---|---|
| `POST /auth/sso/exchange`（今の） | なし | login（Google・Apple） | トークン |
| `POST /invites/{token}/accept` | 招待トークン | claim | アカウントを作って結び付け、トークン（§5.6） |
| `POST /invites/{token}/recover` | 復帰リンクのトークン | claim | 結び付けてトークン（§5.6） |
| `POST /users/me/identities` | Bearer + 再確認 | claim | 結び付け（§5.7） |
| `POST /auth/reauth` | Bearer | claim（自分に結び付いた外部アカウント） | 再確認の窓（§5.7） |
| `POST /auth/sso/ticket-info` | なし（verifier） | claim（使用済みにしない） | `{provider, kind, email, is_private_email, name}`：招待の画面に「Google（taro@gmail.com）で参加します」と表示名の初期値を出すため |

- 共通の確かめ：チケットは最初の使用で使用済み（失敗しても。`ticket-info` を除く）、期限内、`SHA-256(verifier) = challenge`、
  `platform` が端末（招待・復帰は `device.platform`、連携・再確認は今のセッションの端末）と同じ。どれかが違えば、用途の違いも含めて
  `401 invalid_ticket` だけを返す（ただし Bearer のある連携・再確認は、セッションを捨てさせないよう `422 invalid_ticket`、SECURITY.md
  §2.7 のセッション中の誤りと同じ）。
- 結び付ける外部アカウントがほかの人に結び付いていれば `409 identity_in_use`（どの人かは言わない）。同じ人に結び付いていれば何もしない。
- 交換（`exchange`）の「Google が無効なら 404」を「Google も Apple も無効なら 404」に変える。レートリミットは今の `sso` の枠（§10.2）。

### 5.6 招待：参加と復帰リンク

`GET /invites/{token}`（今の応答に足す）：`kind`（`join` | `recover`）、`account`（`recover` だけ `{username, display_name}`）、
`methods`（`{password: true, google: bool, apple: bool}`：このサーバで参加に使える方法。Apple を出すのは iOS だけ）。

**参加**（`POST /invites/{token}/accept`）：

```json
{"username": "taro", "display_name": "山田 太郎", "password": "…", "device": {…}}
{"username": "taro", "display_name": "山田 太郎", "sso": {"ticket": "…", "verifier": "…"}, "device": {…}}
```

- `password` と `sso` はどちらか 1 つ（両方・どちらも無しは 422）。`password` は今のまま。
- `sso`：claim チケットを確かめ（§5.5）、招待の行を `FOR UPDATE` で読み直し、1 つのトランザクションで：アカウントの作成
  （`create_user_in_tx`：既定のチャンネル・招待のチャンネル・名簿のプリセットは今と同じ）、`user_identities` の行
  （`linked_via = invite`）、招待の `use_count` と `used_by`。パスワードは無し（`password_hash` NULL）。
- 組織の Google はアドレスを `users.email` に入れる（使われていれば `409 email_taken`：そのアカウントでログインしてもらう）。個人は入れない。
- 応答は今と同じ `TokenResponse`（その場でセッションを開く。`auth_method` は provider、`reauth_at` は今）。ユーザー名の重複は今と同じ
  `409 username_taken`（チケットは使用済みになるので、もう一度 Google / Apple から。まれ）。
- 復帰リンクに `accept` → `409 invite_kind_mismatch`（逆も同じ）。

**復帰リンク**（卒業して大学のアカウントを失い、パスワードも無い人のため）：

- 管理者（`users.manage`）が `POST /admin/users/{id}/recovery-invite {expires_in_hours?}`（1〜168、既定 72）で作る → `{invite, token}`
  （トークンは応答に 1 回だけ）。回数は 1、ロール・チャンネル・名簿は持たない。リンクの形は招待と同じ `<server>/invite/<token>`
  （アプリの貼り付けと Web の画面をそのまま使う）。同じ人の未使用の復帰リンクは取り消す。招待の一覧には「復帰：@taro」と出す。
- `POST /invites/{token}/recover {password? | sso?, device}`：`password`（`password_min_length` 以上）なら本人のパスワードにする
  （`must_change_password = false`。2 要素認証はそのまま）。`sso` なら claim チケットの外部アカウントを結び付ける（`linked_via = recovery`。
  仮パスワードのままの人は SSO.md §4 と同じく仮パスワードを消す）。どちらも `TokenResponse`、本人に DM（§5.7）、監査 `auth.recovered`。
- 無効化された人のリンクは `account_disabled`。今の「パスワードのリセット」（仮パスワード）も代わりに使えるが、仮パスワードを別の経路で
  渡す手間が無く、個人の Google・Apple を直接結べる。

### 5.7 ログイン方法（本人）

`GET /users/me/sign-in-methods`：

```json
{"password": {"set": true, "totp": false},
 "identities": [
   {"id": "…", "provider": "google", "kind": "organization", "email": "taro@example.ac.jp",
    "created_at": "…", "last_login_at": "…", "usable": true},
   {"id": "…", "provider": "apple", "kind": "personal", "email": "x7y@privaterelay.appleid.com",
    "is_private_email": true, "subject": "001234.ab…", "created_at": "…", "last_login_at": null, "usable": true}],
 "reauth_until": "2026-12-03T05:10:00Z"}
```

`subject` は Apple だけ返す（iOS が削除のとき、端末の Apple ID と同じか確かめる。§6.2）。

| API | 再確認 | 内容 |
|---|---|---|
| `POST /users/me/identities {ticket, verifier}` | 要 | claim チケットの外部アカウントを結び付ける（`linked_via = settings`）。ほかの人 → `409 identity_in_use`、6 つ目 → `409 too_many_identities`。個人の Google は `personal = invite` のときだけ |
| `DELETE /users/me/identities/{id}` | 要 | 外す。使えるログイン方法が残らなくなるなら `409 last_sign_in_method`。外した Google はアドレスでは結び付け直さない（§5.4 の 2。もう一度使うにはここから連携する） |
| `PUT /users/me/password` | パスワードのある人は今までどおり `current_password`。無い人は再確認 | 無い人は `{new_password}` で設定する（今の `409 password_not_set` をやめる）。ほかのセッションは失効させない（漏れの後始末ではないため） |
| `DELETE /users/me/password {current_password, totp_code?}` | パスワード自体で確かめる | パスワードを消し、2 要素認証も外す。最後の 1 つなら `409 last_sign_in_method` |
| `POST /auth/reauth` | Bearer | `{password, totp_code?}` か `{sso: {ticket, verifier}}`。sso は自分に結び付いた外部アカウントだけ（違えば `422 identity_not_linked`）。パスワード・コードの誤りは今の `422 invalid_password` / `invalid_totp` |

- **再確認の窓**：`sessions.reauth_at` から 10 分。ログイン・招待の受諾・復帰リンクで開いたセッションは開いた時刻。端末の承認（M219）で
  開いたセッションは無し（その端末で本人が確かめていない）。窓の外は `403 reauth_required`（`details.methods`：このアカウントで使える
  確かめ方 `password` / `google` / `apple`）。今のパスワードの変更・アカウントの削除の確かめは変えない。
- **本人への知らせ**：連携・解除・パスワードの設定と削除・復帰リンクの使用・端末の承認（M219）・管理者の引き継ぎ（M242、§16.5 8、`merged`）のコミットの後、モデレーションのボット
  （MODERATION.md §5）から本人に DM。例「ログイン方法に Google（taro@gmail.com）を追加しました（iPhone、12 月 3 日 14:05）。心当たりが
  なければ、すぐに管理者に連絡してください」。本人の `locale` の言語で。DM が送れなくても操作は残る（ログに出す）。
- `UserMe.has_password` は残す（古いアプリが使う）。

### 5.8 管理者

- `GET /admin/users` の行に `sign_in_methods`（`password` / `google_organization` / `google_personal` / `apple` の並び）と `can_sign_in`
  （使えるログイン方法があるか）。`users.manage` の人にだけ返す（運営には出さない：個人のアドレスにつながるため）。
- `GET /admin/users/{id}/sign-in-methods`（本人の一覧と同じ形、`subject` 抜き）、`DELETE /admin/users/{id}/identities/{identity_id}`
  （最後の 1 つでも外せる。画面で注意し、復帰リンクを勧める。外した Google はアドレスでは結び付け直さない：§5.4 の 2。画面の「@… はこのアカウントでログインできなくなります」はこれで正しくなった）。復帰リンクの作成（§5.6）。
- 管理者ができないこと：ほかの人の外部アカウントを結び付ける（本人のログインが要る）、チケット・トークンを見る。
- **卒業前の案内**（年度更新、LAB.md L7）：年度更新の確かめの応答に `graduates_org_only`（卒業する人のうち、使えるログイン方法が組織の
  Google だけの人）を足し、画面に人数・名前と「ログイン方法を追加するよう DM で知らせる」ボタン（モデレーションのボットから 1 人 1 通、
  押した回だけ）。

## 6. Apple のトークンの取り消し（M218・M216）

### 6.1 Apple が求めること（2026-12-03 に確かめた文面）

| 項目 | Apple の文面 | 区分 | Taylis |
|---|---|---|---|
| アプリ内でアカウントを削除できる | 審査ガイドライン 5.1.1(v)、「Offering account deletion in your app」 | 必須 | M104 で済み |
| 削除のとき Sign in with Apple のトークンを REST API で取り消す | 2022 年の告知「If your app offers Sign in with Apple, you'll need to use the Sign in with Apple REST API to revoke user tokens when deleting an account」。今の案内は「should use … to revoke user tokens」 | 求められている（審査で問われうる） | M218 の中継 + 削除のときの再認可（§6.2） |
| トークンを持っていないとき | TN3194：削除は必ず行い、本人に手で取り消すよう案内し、取り消しの通知に応じる | 代わりの手順として認められている | 中継が使えない・取り消せないときの案内（§6.4） |
| サインインのときトークンを保存し、refresh token を 1 日 1 回まで確かめる | TN3194「Securely store user tokens」 | 推奨 | しない：Apple の鍵を各サーバに置けない。Taylis のセッションは Apple のトークンに頼らない |
| サーバ間通知（`consent-revoked` など） | 「Processing changes for Sign in with Apple accounts」 | 推奨（韓国の開発者が Services ID を作るときだけ必須） | 使わない：通知先は開発者の 1 つの URL で、中継はどのサーバの人か知らない（PUSH_RELAY.md R3） |
| 端末の `credentialRevokedNotification`・`getCredentialState` に応じる | TN3194 | 推奨 | M216（§6.5） |
| 連携の解除（削除ではない）・管理者の削除 | 記述なし（対象はアプリでの本人の削除） | 求められていない | 取り消さない（§6.3） |

取り消し（`POST https://appleid.apple.com/auth/revoke`）には `client_id`（ネイティブのアプリは bundle ID）、`client_secret`、有効な
refresh token か access token が要る。トークンは authorization code（5 分・1 回）を `/auth/token` で交換して得る。`client_secret` は
開発者の Sign in with Apple の鍵（.p8）で署名した ES256 の JWT（`kid` = 鍵の ID、`iss` = Team ID、`aud = https://appleid.apple.com`、
`sub` = client_id、`exp` は 6 か月（15777000 秒）まで）。この鍵を研究室のサーバに配ることはできない。

### 6.2 設計：削除のときに再認可し、中継が取り消す

```mermaid
sequenceDiagram
  participant App as iOS アプリ
  participant Apple
  participant Srv as 研究室のサーバ
  participant Relay as 開発者の中継
  App->>Srv: GET /users/me/sign-in-methods（Apple の identity と subject）
  App->>Apple: ASAuthorizationAppleIDRequest（scope なし）
  Apple-->>App: authorizationCode（5 分・1 回）、user
  App->>Srv: POST /users/me/delete-account（今までどおりの確かめ）
  Srv-->>App: 204
  App->>Relay: POST /api/v1/apple/revoke {client_id, authorization_code}
  Relay->>Apple: POST /auth/token（client_secret = ES256 の JWT）
  Apple-->>Relay: refresh_token
  Relay->>Apple: POST /auth/revoke（refresh_token）
  Relay-->>App: {outcome: "revoked"}
```

- **アプリの順序**：①今の確かめ（パスワード / ユーザー名）→ ② Apple のシート（「Apple との連携を解除するため、Apple で確認します」）
  → ③ `POST /users/me/delete-account` → ④中継。②を閉じた、`credential.user` が結び付いた `subject` と違う、アプリに中継の URL が
  無い、④が失敗した → 削除は終えて §6.4 の案内を出す。②を③の前に置くのは、削除の後ではセッションが無く、何の Apple ID かを
  確かめられないため。
- **一覧を読めないとき・Apple が 2 つ以上のとき**（レビュー v0.1.105-main #2・#3、§15.6）：一覧が 404（M214 より前のサーバ）なら
  Apple は無いものとする。それ以外の失敗（通信・5xx）は「分からない」で、照らす `subject` が無いので②を開かず、削除の後に §6.4 の
  案内を出す。結び付いた Apple が複数なら `credential.user` をその `subject` の集合と照らし、一致したものの code を中継へ送る。
  ほかの Apple が残るなら、それを手で止める案内を出す。
- **中継**（PUSH_RELAY.md の中継と同じ Taylis サーバで、設定でオン）：

| 項目 | 内容 |
|---|---|
| 設定 | `APPLE_REVOKE_SERVE=true`、`APPLE_SIWA_TEAM_ID`、`APPLE_SIWA_KEY_ID`、`APPLE_SIWA_KEY_FILE`（`infra/secrets/apple-siwa/AuthKey_<KEY_ID>.p8`。DB に入れない）、`APPLE_SIWA_CLIENT_IDS`（既定 `jp.chikuwachat.ios`）。オフなら 404 |
| 口 | `POST /api/v1/apple/revoke {client_id, authorization_code}`（OpenAPI には載せない。押し出しの中継と同じく研究室のサーバの API ではない）。認証なし：有効な code は本人がこのアプリで今 Apple で確かめた証で、使えても本人の許可が消えるだけ |
| 手順 | `client_id` が許可の一覧にあること（無ければ 400）→ client secret（`exp` 1 日、メモリに 1 時間前まで保持）→ `/auth/token`（`grant_type=authorization_code`、`redirect_uri` なし）→ `refresh_token` を `token_type_hint=refresh_token` で `/auth/revoke`（無ければ `access_token`） |
| 答え | `200 {outcome: "revoked"}`、code が無効・期限切れ `400 {outcome: "invalid_code"}`、Apple に届かない・5xx `502 {outcome: "failed"}` |
| 残すもの | 何も保存しない。ログは結果と `client_id` だけ（code・トークン・`sub` を出さない） |
| 上限 | IP ごと 10 回 / 分、全体 600 回 / 時（429 と Retry-After） |
| アプリ | Info.plist の `TaylisAppleRevokeURL`（project.yml）。自分でビルドする人は自分の中継にするか空にする（空なら §6.4 の案内だけ） |
| 公開 | プライバシーポリシーと PRIVACY_AND_RATINGS.md に「アカウントの削除のとき、Apple の連携を解除するための一時的なコードを開発者のサーバに送る（保存しない）」 |

- 取り消すのは Apple ID と Taylis のアプリ（bundle ID）の間の許可そのもので、サーバごとではない。ほかのサーバでも Apple でログイン
  していれば、その端末では §6.5 でそのワークスペースからログアウトし、次の Apple のログインで同意の画面がもう一度出る（`sub` は
  変わらないのでアカウントはそのまま）。削除の確かめの文に 1 行書く。

### 6.3 解除・管理者の削除

- 設定の「連携を解除」では取り消さない（求められておらず、取り消すとほかのサーバの Apple のログインにも響く）。解除の後に「Apple 側の
  記録は iPhone の設定から止められます」と §6.4 の道筋を出す。
- 管理者の削除（匿名化）・無効化では取り消さない（code が無く、アプリでの本人の削除ではない）。`user_identities` は今までどおり消える。
- Android・Desktop・Web からの削除では取り消せない（Apple の code を得られない）。Apple が結び付いていたら、削除の後に §6.4 の案内を出す。

### 6.4 手で止める案内（TN3194 の代わりの手順）

「Apple でのサインインの連携は、iPhone・iPad の 設定 → 自分の名前 → サインインとセキュリティ → Apple でサインイン → Taylis →
『Apple でサインインの使用を停止』、または account.apple.com の『サインインとセキュリティ』から止められます」（実装のとき今の iOS の
表記を確かめる）。M216 のアプリの文は「iPhone・iPad の「設定」→ 自分の名前 →「サインインとセキュリティ」→「Appleでサインイン」→
Taylis →「Appleでサインインの使用を停止」、または account.apple.com の「サインインとセキュリティ」から止められます。」（Apple の
表記に合わせて「Appleで」と続ける。`AppleSignIn.manualStopSteps`。iOS 26 の実機の表記はまだ確かめていない、§15.5）。

### 6.5 端末での失効

- iOS は Apple でログインしたワークスペースごとに Apple の user ID を Keychain に覚え、起動・前面に来たとき・`credentialRevokedNotification`
  で `getCredentialState(forUserID:)` を見る。`.revoked` ならそのワークスペースからログアウトし（`POST /auth/logout`、端末の資格情報を
  消す）、「Apple でのサインインが取り消されました。もう一度ログインしてください」と出す。サーバの結び付けは残る。`.notFound`（端末の
  Apple ID が違う）は何もしない。
- パスワード・Google で開いたセッションは Apple の状態に関わらない。

## 7. ほかの端末の Apple

### 7.1 選択肢

| 案 | 内容 | 良い点 | 問題 |
|---|---|---|---|
| A. 出さない | Apple は iOS / iPadOS だけ | 何も足さない | Apple だけの人はほかの端末で入れない（D・E で補う） |
| B. 中継の固定ドメインで Web の Apple | 開発者が Services ID を作り、中継のドメインを戻り先に登録。研究室のサーバ → Apple → 中継 → `form_post` で研究室のサーバへ | 全端末で Apple | 中継がすべてのサーバのサインインの通り道になり、止まればログインできない。第三者のサーバに中継を開かない決定（2026-11-17、PUSH_RELAY.md）と逆。ID トークンが開発者のサーバを通る。戻り先の許可の運用、全サーバに Services ID の `aud` の設定 |
| C. Mac の Desktop でネイティブ | Tauri から AuthenticationServices | Mac では自然 | Developer ID で配るアプリへの entitlement と provisioning profile の埋め込み・Tauri のプラグインの確かめが要る。Windows・Android・Web は残る |
| D. ほかの端末で承認してログイン | ログインしたい端末がコードと QR を出し、ログイン済みの端末で承認 | provider も端末も選ばない。Apple の設定も中継も要らない。共用の PC で Google にログインしたくない人にも使える | コードを使ったフィッシング（§7.2 の対策） |
| E. パスワードを足す | 設定「ログイン方法」で本人がパスワードを決める（§5.7） | M214 で入る | 本人の操作が要る |

**推奨：A + D + E**。B は作らない。C は要望が出たら改めて考える。

### 7.2 ほかの端末で承認してログイン（M219）

| API | 認証 | 内容 |
|---|---|---|
| `POST /auth/device-login {platform, device_name?, challenge}` | なし | `{request_id, user_code, approve_url, expires_in: 300, interval: 3}`。`user_code` は子音 20 文字（`BCDFGHJKLMNPQRSTVWXZ`）から 8 文字（表示は `BCDF-GHJK`。DB は SHA-256）。`approve_url = chikuwachat://approve?server=<PUBLIC_BASE_URL>&code=<code>` |
| `POST /auth/device-login/{request_id}/poll {verifier, device}` | なし | 承認前 `202 {status: "pending"}`、承認後 `200 TokenResponse`（1 回だけ。`SHA-256(verifier) = challenge`）、断られた `403 device_login_denied`、期限切れ・使用済み `410 device_login_expired`。3 秒より短い間隔は 429 |
| `GET /auth/device-login/lookup?code=` | Bearer | 承認の画面に出す `{platform, device_name, created_at}`。無い・期限切れ `404 device_login_not_found` |
| `POST /auth/device-login/approve {code}` / `deny {code}` | Bearer（ボット不可） | 承認：その人のセッションを開ける状態にする。1 回だけ |

- 新しい端末のログイン画面に「ほかの端末で承認してログイン」（`device_approval` のサーバだけ）。大きなコードと QR（`approve_url`）、
  残り時間、キャンセル。
- 承認する端末：「自分」→「アカウント」→「ログイン方法」→「ほかの端末にログイン」でコードを入れる。QR はスマホの標準のカメラで読むと
  `chikuwachat://approve` でアプリが開く（アプリに読み取りの部品は足さない）。`server` がログイン中のワークスペースでなければ
  「このサーバにはログインしていません」。
- 確かめの画面：「Windows（<device_name>）を、あなたのアカウント @taro でログインさせます。いま自分で操作している端末ですか？ ほかの
  人に頼まれたコードは承認しないでください」と「承認」「承認しない」。`device_name` は相手が書ける文字なので引用で出し、64 文字まで。
- 開いたセッションは `auth_method = device`、`reauth_at` は無し（§5.7）。本人への DM と監査 `auth.device_login_approved`。
- テーブル `device_login_requests`：`id`、`code_hash`、`challenge`、`platform`、`device_name`、`created_at`、`expires_at`、`approved_by`、
  `approved_at`、`denied_at`、`consumed_at`。期限切れは 1 時間ごとの掃除で消す。移行は 0144 の次。

## 8. App Store の審査ガイドライン 4.8

- 4.8 は「第三者・ソーシャルのログイン（Google Sign-In など）でアカウントを作る・ログインするアプリは、名前とメールだけを集め、メールを
  隠せて、同意なく広告に使わない別のログインも同等の選択肢として出す」。例外に「既存の教育機関・企業のアカウントでのログインを必須と
  する教育・企業向けのアプリ」がある。今のアプリは組織の Google だけなのでこの例外に当たるとしてきた（REVIEW_NOTES.md）。
- 個人の Google アカウントを受けると例外が効かない。Sign in with Apple は 3 つの条件を満たす（審査の担当者もそう答えている）ので、
  個人の Google を出すところに必ず Apple を出す。
- **不変条件**：
  1. サーバ：個人の Google と Apple の受け付けは同じ版（M214）で入り、設定でも個人の Google は Apple なしに有効にならない（§3）。
  2. iOS：`GET /auth/methods` の `apple.enabled` のサーバでは、ログイン・招待・設定のどれでも Google の隣に Apple を出す（`google.personal`
     が `invite` のサーバは必ず `apple.enabled`）。
  3. 古い iOS：Apple を出さない版（`apple_shown` を送らない）では、個人のアカウントでのログインを `app_update_required` で断る
     （どの版の iOS アプリも、Apple を出さずに個人のソーシャルログインを通さない）。招待・連携の claim は新しい版にしか無い。
- **Apple の準備**（M216）：App ID `jp.chikuwachat.ios`（apps/ios/project.yml の `PRODUCT_BUNDLE_IDENTIFIER`）に Sign in with Apple の
  Capability（primary App ID）を足し、アプリのターゲットの entitlements に `com.apple.developer.applesignin: [Default]`（拡張機能には
  付けない）。中継のための Sign in with Apple の鍵（APNs の鍵と分ける）。ボタンは `SignInWithAppleButton`（文言は OS が各言語で出す）で、
  Google のボタンと同じ大きさにし、上に置く（Human Interface Guidelines）。
- **App のプライバシー**（PRIVACY_AND_RATINGS.md）：Apple・個人の Google のアドレスは運用者のサーバに送るので、今の「メールアドレス：
  ユーザに関連付け・App の機能」の範囲。削除のときの中継（§6.2）を説明に足す。
- **審査メモ**（M216 の提出のとき、REVIEW_NOTES.md §1 の「Organization sign-in」の段落と `docs/store/appstore.json` の `review.notes` を
  差し替える）。審査のサーバは `SSO_APPLE=on` で Apple だけを有効にし（決定 2026-12-06。Google はオフのままで 4.8 に当たらない。
  REVIEW_NOTES.md の準備の行）、提出ごとに招待リンク（3 回・30 日）を作って
  `~/.config/taylis/asc-review.env` の `ASC_REVIEW_INVITE_URL` に置く（`asc-metadata.py` が `{invite_url}` に埋める。M216 で
  ほかの変数とそろえた名前にした）。M216 の画面に合わせた文は docs/store/REVIEW_NOTES.md §1（下の草案から、招待の入り口
  「招待リンクをお持ちの方はこちら」・「リンクを確認」・「参加のしかた」と、削除の後の §6.4 の案内を直した）：

```text
Sign-in options. Each organization runs its own Taylis server and there is no public sign-up.
Depending on the server, the sign-in screen offers:
- Username and password: the organization's own accounts (the review account uses this).
- "<organization> のアカウントでログイン": the organization's Google Workspace accounts only
  (an existing education/enterprise account).
- On servers that also let invited people (for example alumni) use a personal Google account:
  "Google でログイン" together with "Appleでサインイン" (Sign in with Apple), offered as an
  equivalent option (Guideline 4.8). The same two choices appear when joining with an invitation
  ("Appleで続ける" / "Google で続ける", Continue with Apple / Google) and in 自分 (You) > アカウント
  (Account) > ログイン方法 (Sign-in methods).
Personal Google and Apple accounts cannot create an account by themselves: they join through an
invitation link from the organization, or a signed-in user links them in Settings.

To try Sign in with Apple on the review server:
1. On the first screen tap "招待リンクで参加" (Join with an invitation link) and paste: {invite_url}
2. Tap "Appleで続ける" (Continue with Apple) and continue with your Apple Account.
3. Choose a username and tap "参加する" (Join).
After this, "Appleでサインイン" on the sign-in screen signs in to the same account.

Account deletion (Guideline 5.1.1(v)): 自分 (You) > アカウント (Account) > アカウントを削除
(Delete account). For an account that uses Sign in with Apple, the app asks the user to confirm
with Apple once more and revokes the user's tokens with the Sign in with Apple REST API.
```

- Google Play には Sign in with Apple の決まりは無い。Play の「アプリのアクセス権」の手順（パスワード）は変えない。

## 9. クライアント

### 9.1 ログイン画面

| サーバ | iOS / iPadOS | Android・Desktop・Web |
|---|---|---|
| 組織の Google だけ（今） | 今のまま（「<組織> のアカウントでログイン」、建物の印） | 今のまま |
| 個人の Google も（`personal = invite`） | 「Appleでサインイン」（`SignInWithAppleButton(.signIn)`）、「Google でログイン」（G の印。組織のドメインがあれば下に小さく「組織のアカウント、または連携した Google アカウント」）、区切り、ユーザー名・パスワード。`apple_shown=1` を付けて開始 | 「Google でログイン」（同じ文言）、ユーザー名・パスワード。Apple は出さない |
| `device_approval`（M219） | 下に「ほかの端末で承認してログイン」 | 同じ。Apple だけの人に向けて「Apple でログインしている人はこちら」と 1 行 |

- 文言を決める関数は各クライアントに 1 つ（今の `googleButtonText` / `GoogleButtonText` / `Sso.buttonText` に `personal` を足す）。
- `identity_not_linked`：「この Google アカウントはまだこのサーバのアカウントにつながっていません。招待リンクから参加するか、ログインした
  後で 設定 → ログイン方法 から連携してください」。

### 9.2 招待の受諾

```text
<発行者> さんから招待されています（今の内容：ロール・名簿・チャンネル・サーバ）
参加のしかた
  [ Appleで続ける ]                     ← iOS で methods.apple のとき（SignInWithAppleButton(.continue)）
  [ G  Google で続ける ]                ← methods.google のとき（組織のドメインだけなら「<組織> のアカウントで参加」、建物の印）
  [ パスワードを決めて参加 ]            ← いつも
```

- ボタンの文言：Apple（Human Interface Guidelines）は「サインイン / サインアップ / 続ける」の 3 つ、Google のブランドの決まりも
  「ログイン / 登録 / 続ける」の 3 つしか認めない。利用者の言う「Apple で参加」「Google で参加」は、見出し「参加のしかた」と、ボタンの
  「続ける」で表す。設定の「Apple を連携」も同じ `.continue` のボタン。
- Google / Apple を選ぶ → claim のサインイン（§5.2・§5.3）→ `ticket-info` → フォーム（ユーザー名、表示名（初期値は名前）、
  「Google（taro@gmail.com）で参加します ［変更］」）→「参加する」→ `POST /invites/{token}/accept`（`sso`）。
- 「パスワードを決めて参加」は今のフォーム。
- 復帰リンク（`kind = recover`）：「@taro（山田 太郎）のログイン方法を設定します」と、同じ 3 つ（パスワードは「新しいパスワードを決める」）。
  ユーザー名・表示名の欄は無い。
- 待っている claim（招待トークン・用途・verifier）は今の SSO と同じく、Desktop・iOS・Android はメモリ、Web は sessionStorage に持つ。
- サーバに置く静的な招待のページ（Caddy を通さないとき、`server/app/core/templates/invite.html`）はパスワードだけのまま。

### 9.3 設定「ログイン方法」

iOS・Android は「自分」→「アカウント」、Desktop / Web は 設定 →「アカウント」。今の「パスワードを変更」「2 要素認証」をこの中に移す。

| 行 | 表示 | 操作 |
|---|---|---|
| パスワード | 設定済み / 未設定 | 変更・削除 / 「パスワードを設定」 |
| 2 要素認証 | パスワードがあるときだけ（今のまま） | 有効にする・無効にする。注記「パスワードでのログインにだけ効きます。Google・Apple はそれぞれの 2 段階認証で守ってください」 |
| Google（1 つずつ） | アドレス、「組織」/「個人」、最後に使った日 | 連携を解除 |
| Apple | アドレス（非公開なら「非公開のアドレス」）、最後に使った日 | 連携を解除（どの端末からも）。追加は iOS だけ |
| 追加 | 「Google アカウントを連携」（Google が有効で、個人を受けるか組織のドメインがあるとき）、iOS は見出し「Apple を連携」の下に `SignInWithAppleButton(.continue)` | 再確認（§5.7）→ claim → `POST /users/me/identities` |
| ほかの端末にログイン（M219） | — | コードの入力 |

- 最後の 1 つは操作を灰色にし、「ほかのログイン方法を追加してから外せます」。
- 組織の Google だけの人に「大学のアカウントは卒業すると使えなくなります。個人の Google・Apple・パスワードも追加しておくと安心です」。
- `reauth_required` を受けたら、`details.methods` から確かめ方を選ばせ（パスワード、Google のサインイン、iOS は Apple のシート）、
  `POST /auth/reauth` の後に元の操作をやり直す。

### 9.4 アカウントの削除

- iOS：Apple が結び付いていれば §6.2 の順。文に「Apple との連携も解除します。ほかのサーバで Apple でログインしている場合は、次の
  ログインで Apple の確認がもう一度出ます」。
- Android・Desktop・Web：今のまま削除し、Apple が結び付いていたら §6.4 の案内。

### 9.5 エラーコード（`apps/shared/errors.json` に足す名前）

`identity_not_linked`、`identity_in_use`、`too_many_identities`、`last_sign_in_method`、`reauth_required`、`apple_sign_in_disabled`、
`apple_token_invalid`、`app_update_required`、`invite_kind_mismatch`、（M219）`device_login_not_found`、`device_login_expired`、
`device_login_denied`。

文言だけ直すもの（Google の名前を外す）：`invalid_ticket`、`provider_error`、`password_not_set`。`gen_errors.py` で各クライアントの表を
作り直す。

### 9.6 文言と言語

- 新しい文言はすべて ja・en・zh-Hans（docs/I18N.md）。Apple のボタンは OS が各言語で出す。Google のボタンは Google のブランドの
  決まりの文言（「Google でログイン」/「Sign in with Google」/「使用 Google 账号登录」）と G の印。
- 本人への DM（§5.7）はサーバの i18n で本人の `locale`。
- 「連携」「解除」「ログイン方法」「復帰リンク」「ほかの端末で承認してログイン」を 4 クライアントで同じ言葉にする。

## 10. セキュリティ

### 10.1 経路と対策

| 経路 | 対策 |
|---|---|
| アドレスの先取り（SSO.md §4） | メールで結び付けるのは組織の Google だけ（今の `email_domain_reserved` のまま）。個人の Google・Apple はメールを見ない |
| 盗んだセッションで自分の Google / Apple を結び付けて居座る | 再確認の窓（10 分。端末の承認のセッションは無し）、本人への DM、設定と管理画面の一覧、監査。パスワードの変更や管理者の「セッションを失効」は外部アカウントを外さないので、管理者は一覧から外す（§5.8） |
| 招待リンクの漏れ | 今と同じ（持つ人は誰でも参加できる）。Google・Apple が加わっても広がらない（今もパスワードで参加できる）。既定の 1 回・7 日、取り消し、`used_by` と監査に方法 |
| 復帰リンクの漏れ | そのアカウントの乗っ取りに当たる（仮パスワードの漏れと同じ）。管理者だけ、1 回、既定 72 時間（最長 7 日）、新しいリンクで前のものを取り消し、使えば本人に DM と監査 |
| 招待トークンがブラウザ・Google に残る | 通さない（Google の開始は claim の用途だけ） |
| 他人の claim チケット | verifier・`platform`・10 分・1 回。callback では何も結び付けない。誤りは `invalid_ticket` だけ |
| 外部アカウントの付け替え | ほかの人に結び付いていれば `409 identity_in_use`（どの人かは言わない）。自動で移さない。本人が元のアカウントで外すか、管理者が外す |
| 悪意のあるサーバ（SECURITY.md §6.2）が Apple の ID トークンを別のサーバで使う | nonce はサーバの 1 回きりの値で、発行元の URL と結んだ SHA-256 を Apple に渡す（§5.3）。Google は今の `iss` |
| ID トークンの再送 | nonce は 10 分・1 回、`exp`・`aud` |
| カスタムスキームの横取り | 今と同じ verifier。残る弱さ（M48 から同じ）：攻撃者の作った開始 URL を被害者がブラウザで開き、被害者の端末の偽アプリが `chikuwachat://sso` を受ければ、攻撃者がチケットを使える。claim は人に結ばないので、ログインの用途より軽い |
| 古い iOS アプリ（4.8） | `apple_shown` の無い iOS からの個人のログインは `app_update_required` |
| 列挙 | `identity_not_linked`・`identity_in_use` は本人の外部アカウントのことしか言わない。`GET /auth/methods` はサーバの設定だけ |
| 設定の変更で閉め出される | `off` に戻す前に管理画面の「ログインできない」で確かめる。本人の最後の 1 つの解除は 409 |
| 端末の承認のフィッシング | 5 分・1 回、確かめの画面の注意、QR は同じ場所での使用を前提、本人への DM と監査、承認したセッションは再確認の窓なし（§7.2） |
| 個人のアドレス | 管理者（`users.manage`）だけが見る。運営・メンバーには出さない。監査に入るのはアドレスまで |
| 中継の取り消しの口の悪用 | 有効な code が無ければ何も起きず、起きても本人の Apple の許可が消えるだけ。IP ごと・全体の上限。何も保存しない |

### 10.2 レートリミット

| 口 | 枠 |
|---|---|
| Google の開始・callback・交換、Apple の nonce・verify、`ticket-info` | 今の `sso` の枠（IP ごと 30 回 / 分、`SSO_RATE_LIMIT_PER_IP`） |
| 招待の表示・受諾・復帰 | 今の `invite` の枠（IP ごと 20 回 / 分） |
| 再確認（パスワード） | ログインのアカウントごとの枠（5 回 / 分） |
| 連携・解除・パスワードの設定と削除 | アカウントごと 10 回 / 時 |
| 端末の承認（M219） | 開始 IP ごと 10 回 / 分、poll は 3 秒に 1 回、lookup・承認は人ごと 10 回 / 10 分 |
| 中継の取り消し（M218） | IP ごと 10 回 / 分、全体 600 回 / 時 |

### 10.3 管理者ができること

パスワードのリセット（仮パスワード）・2 要素認証のリセット・セッションの失効・無効化・削除（匿名化）は今のまま。足すもの：外部アカウントを
外す、復帰リンクを作る、ログイン方法の一覧を見る（§5.8）。ほかの人の外部アカウントを結び付けること、トークン・チケットを見ることは
できない。実装のとき SECURITY.md §2.5・§2.8 と §8 を更新し、レビュー用のチェックリストを足す。

## 11. マイルストーン

| # | 範囲 | 移行 | 大きさ | 前提 |
|---|---|---|---|---|
| M214（**実装 2026-12-03**、§14） | サーバ：種類の見分け、claim チケット、`GET /auth/methods`、Google の `purpose`・`apple_shown`、Apple の nonce・verify（JWKS、発行元に結ぶ nonce）、招待の `sso` での参加、復帰リンク、ログイン方法の API（一覧・連携・解除・パスワードの設定と削除・再確認の窓）、管理者の一覧・解除、年度更新の `graduates_org_only`、監査、本人への DM、古い iOS の制限、設定の不変条件、errors.json、OpenAPI、SSO.md・SECURITY.md・DATA_MODEL.md・サイトの管理者向けの説明 | あり（0144） | L | なし |
| M215 | Desktop / Web：ログイン画面の文言、招待の「Google で参加」「パスワードを決めて参加」と復帰リンク、設定「ログイン方法」（Apple は表示と解除だけ）、再確認、管理のユーザーの「ログイン方法」・外す・復帰リンク、年度更新の案内のボタン | なし | M | M214 |
| M216（**実装 2026-12-03**、§15） | iOS / iPadOS：Sign in with Apple（Capability・entitlement・ボタン）、ログイン・招待・設定での Apple と個人の Google、`apple_shown`、再確認、`getCredentialState` の失効、削除のときの再認可と取り消し、審査メモ・App のプライバシー・プライバシーポリシー | なし | L | M214、M218（提出より前に本番の中継で動いていること） |
| M217 | Android：ログイン（個人の Google）、招待の「Google で参加」と復帰リンク、設定「ログイン方法」（Apple は表示と解除だけ）、再確認、削除の後の案内 | なし | M | M214 |
| M218（**実装 2026-12-03**、§14、PUSH_RELAY.md §6） | 中継：`POST /api/v1/apple/revoke`（Sign in with Apple の鍵、client secret、code の交換と取り消し、何も保存しない、上限）、PUSH_RELAY.md に節を足す。偽の Apple でテスト | なし | S | なし |
| M219 | ほかの端末で承認してログイン：サーバ（`device_login_requests`、5 つの API）と 4 クライアント（コード・QR の表示、承認の画面、`chikuwachat://approve`） | あり（0144 の次） | M | M214、M215〜M217 |

順序：M214 → M218 → M215・M216・M217（並べて）→ M219。研究室の本番で `SSO_GOOGLE_PERSONAL_ACCOUNTS=invite` にするのは、M215〜M217 が出て
M216 が App Store に出た後（§12 の 1）。

## 12. 利用者に確かめること（決定 2026-12-03）

11 項目すべて推奨どおりに決定（利用者「１１項目は推奨で」、2026-12-03）。

| # | 問い | 推奨 | 決定 |
|---|---|---|---|
| 1 | 研究室の本番サーバで個人の Google（と Apple）をいつオンにするか | M215〜M217 が出て、M216 の iOS が App Store に出てから。古い iOS は `app_update_required` で守られるが、先にオンにすると古いアプリでは招待で Google を選べず混乱する | 推奨どおり（決定 2026-12-03） |
| 2 | Apple をどのサーバで出すか（`SSO_APPLE`） | 既定の `auto`（個人の Google を受けるサーバだけ）。パスワードだけのサーバでも Apple を使いたいときだけ `on` | 推奨どおり（決定 2026-12-03） |
| 3 | 2 要素認証はパスワードのログインだけ（今のまま）でよいか | はい。Google・Apple・端末の承認には求めない（それぞれの 2 段階認証と承認した端末に任せる）。設定の画面で説明する | 推奨どおり（決定 2026-12-03） |
| 4 | すでに大学のアカウントを失った卒業生のための「復帰リンク」（管理者だけ、1 回、既定 72 時間）を作るか | 作る（M214）。今の仮パスワードのリセットでも代わりになるが、個人の Google・Apple を直接結べる | 推奨どおり（決定 2026-12-03。M214 で実装） |
| 5 | 年度更新の画面に「組織の Google でしかログインできない卒業生」と DM のボタンを出すか | 出す（小さい。M214・M215） | 推奨どおり（決定 2026-12-03。サーバは M214 で実装） |
| 6 | Android・Desktop・Web で Apple をどうするか | ボタンは出さず、「ほかの端末で承認してログイン」（M219）とパスワードの設定で代える。中継の固定ドメインでの Web の Apple は作らない | 推奨どおり（決定 2026-12-03） |
| 7 | Apple の取り消しは削除のときだけでよいか（解除・管理者の削除では取り消さない） | はい。取り消しは Taylis 全体の許可を消し、ほかのサーバの Apple のログインにも響くため | 推奨どおり（決定 2026-12-03） |
| 8 | 取り消しを開発者の中継（プッシュの中継と同じサーバ）で行い、プライバシーポリシーに 1 行足してよいか | はい。中継は一時的な code を受けるだけで何も保存しない | 推奨どおり（決定 2026-12-03。中継は M218 で実装。プライバシーポリシーの 1 行は M216 の提出のとき） |
| 9 | 個人の Google・Apple のアドレスをプロフィール（`users.email`）に写すか | 写さない（記録用に `user_identities` にだけ置く。要る人は本人が入れる） | 推奨どおり（決定 2026-12-03） |
| 10 | ログイン方法の追加・解除・端末の承認を、モデレーションのボットの DM で本人に知らせるか | 知らせる（盗まれたセッションで結び付けられたときに気づける） | 推奨どおり（決定 2026-12-03） |
| 11 | Google Cloud の OAuth 同意画面を「外部」「本番環境」に変えるか（研究室の本番の Google のクライアント） | 変える（「内部」のままでは個人のアカウントが Google の画面で止まる）。ロゴ・名前を出すならブランドの確認が要る | 推奨どおり（決定 2026-12-03。変えるのは 1 のとき） |

## 13. 参考

- [App Store Review Guidelines 4.8・5.1.1(v)](https://developer.apple.com/app-store/review/guidelines/)
- [TN3194: Handling account deletions and revoking tokens for Sign in with Apple](https://developer.apple.com/documentation/technotes/tn3194-handling-account-deletions-and-revoking-tokens-for-sign-in-with-apple)（2025-10-03）
- [Offering account deletion in your app](https://developer.apple.com/support/offering-account-deletion-in-your-app/)、[Account deletion requirement starts June 30](https://developer.apple.com/news/?id=12m75xbj)（2022）
- [Sign in with Apple REST API：Token revocation](https://developer.apple.com/documentation/signinwithapplerestapi/revoke-tokens)、[Token validation](https://developer.apple.com/documentation/signinwithapplerestapi/generate-and-validate-tokens)
- [Processing changes for Sign in with Apple accounts](https://developer.apple.com/documentation/signinwithapple/processing-changes-for-sign-in-with-apple-accounts)
- [Google：Submit for brand verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/brand-verification)
- docs/SSO.md（M48・M105）、SECURITY.md §2、MODERATION.md、PUSH_RELAY.md、ROLES.md、MEMBERSHIP.md §6、LAB.md L7、store/REVIEW_NOTES.md

## 14. 実装（M214・M218、2026-12-03）

### 14.1 作ったもの

サーバ（移行 `0144_sign_in`、`down_revision` 0143）。コードは `server/app/modules/sso/` に足した：

| ファイル | 中身 |
|---|---|
| `config.py` | 設定から「このサーバで使えるもの」（Google・組織のドメイン・個人の Google・Apple・Apple の `aud`）を毎回求める `SignInConfig`。4.8 の不変条件と起動時のログ |
| `apple.py` | Apple の ID トークンの検証（`AppleIdTokens`。JWKS は `PyJWKClient`、テストは手元の鍵）と、発行元に結ぶ nonce（`nonce_for_apple`） |
| `service.py` | 種類の見分け、`purpose`・`apple_shown`、claim チケットの発行、§5.4 のユーザーの決め方、交換（login チケットだけ）、Apple の nonce・verify |
| `claims.py` | claim チケットを使う（先に使用済みにして commit）・覗く（`ticket-info`）、結び付け（`identity_in_use`・`too_many_identities`、監査） |
| `methods.py` | 「ログイン方法」：一覧・連携・解除・パスワードの設定と削除・再確認の窓、使えるログイン方法の数え方、管理者の解除、年度更新の案内 |
| `notices.py` | モデレーションのボットから本人への DM（本人の言語） |
| `apple_revoke.py` | M218 の中継の `POST /api/v1/apple/revoke`（`AppleRevoker`） |

招待（`invites/`）に `sso` での参加・復帰リンク、`auth` にセッションの `auth_method`・`reauth_at`、TOTP にセッション中の 422 の
確かめ、管理者の一覧に `sign_in_methods`・`can_sign_in`、年度更新に `org_google_only`・`graduates_org_only` と案内の口を足した。

### 14.2 API（すべて `/api/v1`）

| API | 内容 |
|---|---|
| `GET /auth/methods` | `google.personal`（`off` / `invite`）、`apple.enabled`。`device_approval` は M219 まで返さない |
| `GET /auth/sso/google/start` | `purpose`（`login` / `claim`）、`apple_shown=1`（`true` も可） |
| `POST /auth/sso/apple/nonce` | `{platform, challenge, purpose}` → `{request_id, nonce, iss, expires_in: 600}` |
| `POST /auth/sso/apple/verify` | `{request_id, identity_token, full_name?}` → `{ticket}` |
| `POST /auth/sso/ticket-info` | `{ticket, verifier}` → `{provider, kind, email, is_private_email, name}`（使用済みにしない） |
| `POST /auth/sso/exchange` | login チケットだけ。Google も Apple も無効なら 404 |
| `POST /auth/reauth` | `{password, totp_code?}` か `{sso: {ticket, verifier}}` → `{reauth_until}` |
| `GET /users/me/sign-in-methods` | §5.7 の形 |
| `POST /users/me/identities` | `{ticket, verifier}` → 201 と一覧 |
| `DELETE /users/me/identities/{id}` | 204 |
| `PUT /users/me/password` | パスワードの無い人は `{new_password}` だけ（窓の中）。`current_password` は省略できる形になった |
| `DELETE /users/me/password` | `{current_password, totp_code?}` |
| `GET /invites/{token}` | `kind`、`account`、`methods` |
| `POST /invites/{token}/accept` | `password` か `sso`（どちらか 1 つ） |
| `POST /invites/{token}/recover` | `{password?, sso?, device}`（`password` か `sso` のどちらか 1 つ） |
| `POST /admin/users/{id}/recovery-invite` | `{expires_in_hours?}` → `{invite, token}`（`users.manage`） |
| `GET /admin/users/{id}/sign-in-methods`・`DELETE /admin/users/{id}/identities/{identity_id}` | `users.manage` |
| `GET /admin/users` | `sign_in_methods`・`can_sign_in`（`users.manage` の人にだけ。ほかは null） |
| `GET /admin/invites` | `kind`（`join` / `recover`）・`target_user_id` |
| `POST /lab/rollover/preview` | 行ごとの `org_google_only` と `graduates_org_only` |
| `POST /lab/rollover/sign-in-reminder` | `{user_ids}` → `{sent, skipped}`（`lab.rollover`） |
| `POST /apple/revoke`（M218） | 中継だけ。OpenAPI に載せない（PUSH_RELAY.md §6） |

### 14.3 設定

| 変数 | 既定 | 意味 |
|---|---|---|
| `SSO_GOOGLE_PERSONAL_ACCOUNTS` | `off` | §3 |
| `SSO_APPLE` | `auto` | §3 |
| `SSO_APPLE_AUDIENCES` | `jp.chikuwachat.ios` | §3（apps/ios/project.yml の `PRODUCT_BUNDLE_IDENTIFIER`） |
| `SIGN_IN_METHODS_RATE_LIMIT_PER_HOUR` | 10 | 連携・解除・パスワードの設定と削除（人ごと） |
| `APPLE_REVOKE_SERVE` | `false` | M218 の中継（開発者のサーバだけ） |
| `APPLE_SIWA_TEAM_ID`・`APPLE_SIWA_KEY_ID` | 空 | Sign in with Apple の鍵の Team ID・Key ID |
| `APPLE_SIWA_KEY_FILE` | 空（= `/run/secrets/apple-siwa/AuthKey_<KEY_ID>.p8`） | 鍵のファイル（DB・リポジトリに入れない） |
| `APPLE_SIWA_CLIENT_IDS` | `jp.chikuwachat.ios` | 取り消しを受けるアプリ |
| `APPLE_REVOKE_RATE_PER_IP_PER_MINUTE`・`APPLE_REVOKE_RATE_PER_HOUR` | 10・600 | 中継の上限 |

infra/.env.example に説明、infra/docker-compose.yml に `infra/secrets/apple-siwa` の読み取り専用のマウント、deploy.sh にそのフォルダの
作成、infra/secrets/README.md に鍵の行を足した。

### 14.4 エラーコード

足したもの：`identity_not_linked`、`identity_in_use`、`identity_not_found`、`too_many_identities`、`last_sign_in_method`、
`reauth_required`、`apple_sign_in_disabled`、`apple_token_invalid`、`app_update_required`、`invite_kind_mismatch`（ja・en・zh-Hans）。
文言を直したもの（Google の名前を外した）：`invalid_ticket`、`provider_error`、`password_not_set`。`gen_errors.py` で 3 つの
クライアントとサーバの表を作り直した（iOS の SsoTests の文字の比較も直した）。

### 14.5 設計からの違いと理由

1. **`ticket-info` は `platform` を見ない**：本文に端末が無いため。verifier は要る。使用済みにしないので、使う口（受諾など）で
   `platform` を確かめる。
2. **Apple の verify の誤り**：要求が無い・使用済み・期限切れは `401 invalid_ticket`（トークンの誤りの `apple_token_invalid` と分けた。
   「もう一度最初から」の文がそのまま合う）。ログインの用途で結び付いていなければ `401 identity_not_linked`、無効化された人は
   `401 account_disabled`（ブラウザを通らないので JSON の誤り）。
3. **古い iOS の制限は結び付けの前**：§5.4 は 1 の中に書いたが、`apple_shown` の無い iOS からの個人の Google は、結び付いていなくても
   `app_update_required` にした（古いアプリには招待・連携の道が無く、`identity_not_linked` の案内に従えないため）。
4. **`SSO_APPLE=auto` の意味**：「個人の Google が実際に有効なとき」（Google の設定がそろい、`invite`、Apple が使える）。`invite` でも
   Google の ID・secret が無ければ Apple も出ない。`on` は Google と関係なく出す。「Apple が使える」には `SSO_APPLE_AUDIENCES` が空で
   ないことも含める（空ではどの ID トークンも断るので、4.8 の不変条件が名ばかりになる）。
5. **claim を使う時点でも設定を確かめる**（受諾・復帰・連携・再確認のどれでも）：claim の後で設定が変わったら、個人の Google と許可から
   外れたドメインの組織のアカウントは `403 domain_not_allowed`、Apple が無効なら `404 apple_sign_in_disabled`、Google が無効なら
   `404 sso_disabled`。連携は、チケットを使った後でセッションが生きていて窓の中かをもう一度確かめる（チケットの commit の間に
   失効・無効化されたら 401）。
6. **復帰リンク**：無効化された人のリンクは表示（`GET /invites/{token}`）も `403 account_disabled`（設計は使うときだけ書いていた）。
   ボットには作れない（`404 user_not_found`）。行の `role` は形だけ `member`（使わない）。復帰は 2 要素認証を求めない（リンク自体が
   管理者の発行した証明。2 要素認証の設定は残る）。ほかのセッションは失効させない。設計に足した守り（実装の後のレビュー）：
   作った管理者が無効化された・`users.manage` を失ったリンクは使えない（`410 invite_revoked`。乗っ取りに当たるリンクなので、名簿の
   プリセットと同じく使うときに発行者の権利を確かめる）。管理者がその人を無効化するとリンクを取り消す（再有効化で生き返らない）。
   新しいリンクが取り消した前のリンクも `admin.invite_revoked`（`details.replaced`）に残す。作るときは相手の行をロックする
   （同時に 2 つ作っても生きるのは 1 つ）。
7. **年度更新**：`graduates_org_only`（提案が卒業の人）に加え、行ごとの `org_google_only` を返す（管理者が行ごとに卒業に変えても画面が
   追える）。案内の口は `POST /lab/rollover/sign-in-reminder {user_ids}` → `{sent, skipped}`。今も組織の Google だけの人にだけ送り、
   ほかは数えて飛ばす（押した回ごとに 1 人 1 通）。
8. **`identity_not_found`（404）を足した**：自分（管理者はその人）のものでない外部アカウントの id。
9. **本人への DM**：場所は決まった言葉（iPhone・iPad / Android / デスクトップ版 / ブラウザ版）だけで、端末名は使わない（盗んだ
   セッションの持ち主が書ける文を本人への警告に載せないため）。時刻は DM の時刻で分かるので本文に入れない。アドレスはコードの書式。
   管理者が外したときも本人に DM（`removed_by_admin`）。
10. **`user_identities.email` はログインのたびには更新しない**（§5.4 のとおり `hosted_domain`・`kind` だけ）。`last_login_at` は招待・
    復帰で結び付けたとき（その場でサインインしている）と、再確認で使ったときにも動く。設定からの連携では動かない。
11. **セッション中の 2 要素のコード**：再確認とパスワードの削除では、コードが無ければ `422 totp_required`、違えば `422 invalid_totp`
    （ログインの 401 と同じコードを 422 で。セッションを捨てさせない）。パスワードの削除はパスワードに加えてコードも求める。
12. **`PUT /users/me/password`**：パスワードのある人が `current_password` を省いたら `422 invalid_password`（今までは形の誤りの 422）。
13. **パスワードで参加したとき**：受諾の後のログインに `Accept-Language` の言語を渡すようにした（端末の言語が覚えられる）。
14. **移行を戻すとき**：未使用の復帰リンクを取り消し（`target_user_id` が無いとふつうの招待に見えて新しいアカウントを作れるため）、
    claim チケットと Apple の要求を消す。
15. **M218 の答え**：`invalid_code`・`failed`・`revoked` のほかに、許可の無い `client_id` は `400 invalid_client`、形の誤りは
    `400 invalid_request`、上限は `429 rate_limited`。鍵が無い・読めないときは Apple に何も送らず `502 failed`（ログに error）。
    上限は設定で変えられる。本文は 4 KB を超えたところで読むのをやめる（前のプロキシの上限に頼らない）。

実装の後、別の目で M214・M218 の差分を点検した（認証の迂回・チケットの使い回し・窓の飛ばし・最後の 1 つ・復帰リンク・
トランザクション・漏れ・移行）。重大なものは無く、見つかった中・小の 7 件（年度更新の案内が途中で失敗しうる、連携の 2 度目のロックで
セッションを確かめ直していない、復帰リンクの同時作成と発行者の権利、再確認の claim の設定の確かめ、空の `aud`、中継の答えの形と本文の
大きさ）は上の 4〜6・15 と年度更新の案内（送る相手を DM の前に決める）で直した。

### 14.6 テスト

- `server/tests/test_sign_in.py`（27）：設定（4.8 の不変条件、ドメインの無い Google）、個人のアカウントをメール・自動作成で
  結び付けない、古い iOS、claim チケット（`ticket-info`、交換が断る、verifier・`platform`・期限・1 回）、個人・組織の Google での参加、
  ほかの人に結び付いたアカウント、招待の使い回し、ゲストの招待、個人の Google を `off` にした後の claim、連携・解除と再確認の窓
  （窓の外の `reauth_required`、パスワード・外部アカウントでの再確認、ほかの人の外部アカウントでは `identity_not_linked`、Bearer の口の
  誤りは 422）、最後の 1 つ、ドメインが外れた組織のアカウントは数えない、5 つまで、無効化された人と失効したセッション、管理者の一覧・
  閲覧・解除（運営には出さない）、復帰リンク（作成・前のリンクの取り消し・取り違え・パスワード・Google・仮パスワードの消去・
  無効化・匿名化・発行者の権利）、年度更新の案内、本人への DM と監査。
- `server/tests/test_sign_in_apple.py`（10）：ID トークンの署名・`iss`・`aud`・期限・`sub`、別のサーバに結んだ nonce、要求の 1 回・期限・
  Google の state との取り違え、結び付いていない Apple のログイン、Apple で参加してログイン、Apple の `subject` は本人の一覧だけ、
  Apple を無効にしたときの `usable`、無効化された人、設定からの連携と Apple での再確認、別の端末の種類の claim。
- `server/tests/test_apple_revoke.py`（8）：PUSH_RELAY.md §6 の表。
- 既存の `test_sso.py` は `GET /auth/methods` の新しい項目と、パスワードの無い人のパスワードの設定に合わせて直した。
- サーバ全体：pytest 2237（`-n auto`）、ruff・mypy。Desktop：型を作り直し（`npm run gen:api`）、テストの固定値に新しい項目を足して `tsc` と
  vitest（4199）。iOS・Android はエラーの表を作り直しただけ（ビルドはクライアントのマイルストーンで）。
- 本物の Google（個人のアカウント）と Apple（M216 のアプリ、中継の鍵）での確かめはまだ。

### 14.7 クライアント（M215〜M217）への申し送り

- **ログイン画面**：`GET /auth/methods` の `google.personal == "invite"` なら「Google でログイン」（G の印）。iOS は `apple.enabled` なら
  `SignInWithAppleButton(.signIn)` を Google の上に同じ大きさで出し、Google の開始 URL に `apple_shown=1` を付ける（付けないと個人の
  Google は `app_update_required`）。古いサーバには `personal`・`apple` が無い（= off）。生成した型では `personal` は必須に見えるが、
  古いサーバでは `undefined` になる。
- **Apple（iOS だけ）**：`POST /auth/sso/apple/nonce` → 答えの `iss` が接続中のサーバ URL（末尾の / なし）と同じか確かめる（違えば
  「別のサーバからの応答です」）→ `request.nonce = hex(SHA-256("taylis-apple-v1|" + iss + "|" + nonce))`、scope は claim なら
  `[.fullName, .email]`、login・再確認なら `[]` → `POST /auth/sso/apple/verify {request_id, identity_token, full_name?}`（`full_name` は
  `PersonNameComponentsFormatter` で 80 字まで）→ login なら `POST /auth/sso/exchange`、claim なら下の API。
- **claim の流れ**：Google は `GET /auth/sso/google/start?purpose=claim&platform=…&challenge=…`（戻り方は今の SSO と同じ。
  Web は `#sso_ticket=`、アプリは `chikuwachat://sso?ticket=…&iss=…`）。待っている claim（招待トークン・用途・verifier）は今の SSO と同じく
  メモリ（Web は sessionStorage）。チケットは 10 分・1 回で、どの口でも一度使えば（失敗しても）使えない。招待の画面は
  `POST /auth/sso/ticket-info` で「Google（taro@gmail.com）で参加します」と表示名の初期値を出す（これは使用済みにしない）。
- **招待**：`GET /invites/{token}` の `kind`（`join` / `recover`）と `methods`。参加は `POST /invites/{token}/accept` に `password` か
  `sso: {ticket, verifier}` のどちらか 1 つ（`device.platform` は claim を始めた端末と同じに）。復帰リンクは `account` を出し、
  `POST /invites/{token}/recover`（`password` か `sso` と `device`、`TokenResponse`）。`409 invite_kind_mismatch`、
  `409 identity_in_use`、`409 email_taken`（組織の Google のアドレスが使用中）、`403 account_disabled`、`401 invalid_ticket`
  （もう一度 Google / Apple から）。
- **設定「ログイン方法」**：`GET /users/me/sign-in-methods`。`reauth_until` が null か過ぎていたら、先に `POST /auth/reauth`
  （パスワードとコード、または自分に結び付いた Google / Apple の claim）。操作が `403 reauth_required` を返したら
  `details.methods`（`password` / `google` / `apple`）から選ばせ、再確認の後でやり直す。連携 `POST /users/me/identities`、解除
  `DELETE /users/me/identities/{id}`、パスワードの設定（無い人）`PUT /users/me/password {new_password}`、削除
  `DELETE /users/me/password {current_password, totp_code?}`。`409 last_sign_in_method` は操作を灰色にして「ほかのログイン方法を
  追加してから外せます」。`usable: false` の行（ドメインが外れた組織のアカウント、無効にされた個人の Google・Apple）は数えない。
  Bearer の口の誤りはすべて 422（セッションを捨てない）。
- **iOS の削除（M216）**：一覧の Apple の行の `subject` と `ASAuthorizationAppleIDCredential.user` を比べてから、中継の
  `POST <TaylisAppleRevokeURL> {client_id: "jp.chikuwachat.ios", authorization_code}`。答えの `outcome` が `revoked` 以外（`invalid_code`・
  `failed`・`rate_limited`・届かない）なら §6.4 の案内。中継の URL は開発者の本番の中継の `https://…/api/v1/apple/revoke`。
- **管理（M215）**：一覧の `sign_in_methods`・`can_sign_in`（null なら出さない：運営）、「ログイン方法」の表示と外す（最後の 1 つは注意と
  復帰リンクの勧め）、`POST /admin/users/{id}/recovery-invite`（リンクは招待と同じ `<server>/invite/<token>`）、招待の一覧の
  `kind = recover` は「復帰：@<target_user_id の名前>」。年度更新の画面は `org_google_only`（管理者の選択で卒業の人）の人数・名前と
  `POST /lab/rollover/sign-in-reminder`。
- **エラーの文言**：新しいコードは apps/shared/errors.json から生成済み（クライアントの表は作り直した）。

### 14.8 M215（Desktop / Web、2026-12-03）

**作ったもの**（apps/desktop。サーバは変えていない）：

| 画面 | 内容 |
|---|---|
| ログイン | `google.personal = invite` のサーバは「Google でログイン」（G の印）。組織のドメインがあれば下に小さく「組織のアカウント、または連携した Google アカウント」。Apple のボタンは出さない（§12 の 6）。`personal`・`apple` の無い古いサーバは今までどおり。文言は `ui/sso.ts` の `googleButtonText` の 1 か所 |
| 招待（`InviteScreen.tsx`） | 「参加のしかた」に「Google で続ける」と「パスワードを決めて参加」。組織のドメインだけのサーバでは「<組織> のアカウントで参加」と建物の印（`googleContinueText`）。Google は claim（`purpose=claim`）→ `ticket-info` →「Google（taro@gmail.com）で参加します ［変更］」とユーザー名・表示名（初期値は Google の名前）→ `accept` に `sso` |
| 復帰リンク（`kind = recover`） | 見出し「復帰リンク」、「@taro（山田 太郎）のログイン方法を設定します」、「これからのログイン方法」に「Google で続ける」と「新しいパスワードを決める」。名前の欄は無い。`POST /invites/{token}/recover` の答えのアカウントでログインする |
| 設定「ログイン方法」（`SignInMethods.tsx`） | 設定 →「アカウント」の先頭。パスワード（設定済み：「変更する」「削除」／未設定：「パスワードを設定」）、2 要素認証（パスワードのあるときだけ。注記「パスワードでのログインにだけ効きます…」）、Google・Apple の行（アドレス、Apple の非公開は「非公開のアドレス」、「組織」/「個人」、最後に使った日、`usable: false` は「このサーバでは使えません」、「連携を解除」）、「Google アカウントを連携」（個人を受けないサーバでは下に「連携できるのは <組織> のアカウントだけです」）、Apple が有効なら「Apple は iPhone・iPad のアプリの『ログイン方法』から連携できます」。組織の Google だけの人に卒業の注意 |
| アカウントの削除 | Apple が結び付いていれば、確かめのダイアログに §6.4 の止め方を 1 行（§9.4） |
| 管理 →「ユーザー」 | 行に「ログイン：パスワード・Google（組織）・Apple」と「ログインできない」（`sign_in_methods`・`can_sign_in` が null の運営には出さない）。⋯ →「ログイン方法…」：一覧、外部アカウントの「外す」（最後の 1 つなら注意と復帰リンクの勧め）、「復帰リンクを作る」（1 日・3 日（既定）・7 日）とコピー |
| 管理 →「招待」 | 復帰リンクの行は「復帰：@taro」。ロール・回数・参加者は出さない |
| 年度更新 | 行に「組織の Google だけ」。卒業・修了（画面で選んだもの）のうち組織の Google だけの人の人数・名前と「案内を送る」（`POST /lab/rollover/sign-in-reminder`）。答えの `sent`・`skipped` を出す |

**claim の運び方**：

- Web：今の SSO と同じ sessionStorage の `chikuwa.sso` に、verifier と用途（`claim`：招待のトークン / 連携 / 再確認とその次の操作）を置く。
  戻ると起動のときに読む。招待はログイン画面のまま招待の画面へ。連携・再確認はセッションを戻してから設定の「アカウント」を開き
  （広い画面は設定のダイアログ、スマホの幅は「自分」→「アカウント」）、その画面がチケットを使う。読めない用途は捨てる（login の
  チケットとして交換しない）。claim は交換しない（`/auth/sso/exchange` に送らない）。
- Desktop：今の SSO と同じ deep link。待っている claim は 1 つでメモリだけ。ログインの SSO とは同時に待たない（あとから始めた方が
  前を取りやめる）。`iss` の確かめも同じ（違えば「別のサーバからの応答なので、中止しました」）。待つ間は「ブラウザでログインを
  続けてください」とキャンセル。

**決めた細部（設計に書いていなかったこと）**：

1. 招待で Google を使えない（`methods.google = false`、または M214 より前のサーバ）ときは「参加のしかた」を出さず、今のパスワードの
   フォームを直接出す（選べるものが 1 つだけの画面を挟まない）。
2. 「<組織> のアカウントで参加」の文言は招待の `methods` からは決まらないので、`methods.google` のときだけ `GET /auth/methods` も読む。
3. 再確認：窓の外の連携・解除・パスワードの設定は、先に「本人の確認」（パスワードと 2 要素のコード、または「Google で確認」）。
   パスワードで確かめたら元の操作を続ける（連携はそのまま Google へ）。Google で確かめた後の連携はもう一度 Google へ行くことになるので
   自動では行かず、「本人の確認ができました。続けて、連携する Google アカウントを選んでください」と「Google で続ける」を出す。解除と
   パスワードの設定は Google での確認の後も続ける（Web は戻ってから。用途に次の操作（解除する id）を入れる。新しいパスワードは
   どこにも置かない）。`403 reauth_required` は `details.methods` で同じダイアログ。Apple でしか確かめられない人には「iPhone・iPad の
   アプリで操作してください」。
4. パスワードの変更は「変更する」からのダイアログに移した（今のフォームと同じ。ほかの端末はログアウト）。パスワードの設定・削除の
   後は手元の `has_password` も直す（削除の確かめの欄が変わる）。M214 より前のサーバ（ログイン方法の口が `404 not_found`）では今の
   「パスワードの変更」「2 要素認証」のまま。
5. 最後の 1 つは手元でも数え（パスワードと `usable` の外部アカウント）、灰色にして「ほかのログイン方法を追加してから外せます」。
   `usable: false` の行は数えず、いつでも外せる。サーバの `409 last_sign_in_method`・`404 identity_not_found` では一覧を読み直す。
6. 削除の Apple の案内は、削除の後ではなく確かめのダイアログに出す（削除するとすぐログイン画面に戻り、出す場所が無いため）。
7. 年度更新の案内の相手は、サーバの `graduates_org_only`（提案が卒業の人）ではなく、行の `org_google_only` と画面で選んだ
   「卒業・修了」から決める（§14.5 の 7）。
8. 招待の画面は、Web の戻りの claim を取り出さずに読む（`ticket-info` は使用済みにしない）。使ったとき・別の方法や別のリンクに
   したときに捨てる。同じリンクを 2 回読んだとき（開発版の React の StrictMode など）は後の答えだけを出す。手での確かめで、
   2 回目の読み込みが claim を消して選択の画面に戻る不具合を見つけて直した。

**テスト**：vitest の `inviteClaim.test.tsx`（10：Web の claim の開始と戻り、`ticket-info`・`sso` での参加、断られたら選択に戻る、
組織だけの文言、Google の無いサーバと古いサーバ、復帰リンクのパスワード、`invite_kind_mismatch`・`account_disabled`、Desktop の
deep link での復帰リンクと Google、別のサーバの答え・キャンセル）、`signInMethods.test.tsx`（18：数え方・窓、一覧、最後の 1 つ、
パスワードとコードでの再確認から解除、誤りの文、窓の中の解除と Apple の案内、`reauth_required`・`last_sign_in_method`、連携・
Google での再確認の開始、パスワードでの再確認から連携、パスワードの設定・削除、古いサーバ、Web の戻り（起動・連携・再確認の後の
解除と連携の続き・誤り））、`adminSignIn.test.tsx`（8：一覧、運営には出さない、ログイン方法・外す・復帰リンク、招待の一覧、
年度更新の案内、削除の Apple の案内）、`sso.test.tsx` に 3 件（個人の文言、claim の開始 URL、用途の保存）。

**手で確かめたこと**：使い捨ての DB（`docker compose -p m215`）と uvicorn・Vite（1422）・ヘッドレスの Chrome（CDP 9444）。Google の
画面は通せない（偽の client ID）ので、Google の callback が作るのと同じ claim チケットを DB に入れ、アプリが sessionStorage に置いた
verifier で `/#sso_ticket=` に戻した。招待での参加（個人の Google、`linked_via = invite`、パスワード無し）、設定でのパスワードの設定 →
窓の外の解除（パスワードの再確認と誤りの文）→ 連携（戻ると設定の「アカウント」が開く。幅 1300 と 390）、管理者の一覧・
「ログイン方法…」・復帰リンクの作成、招待の一覧の「復帰：@taro」、年度更新の案内（DM 1 通）、復帰リンクでのパスワードの設定と
Google の結び付け（`linked_via = recovery`）。

**確かめていないこと・残り**：本物の Google（個人のアカウント）での一巡、Tauri のアプリでの deep link（テストは偽のプラグイン）。
サーバの Desktop の戻りのページ（`_desktop_return_page`）は claim でも見出しが「ログインしました」のまま（文言だけ。変えていない）。

### 14.10 Android（M217、2026-12-03）

**作ったもの**（`apps/android/app/src/main/`）：

| ファイル | 中身 |
|---|---|
| `java/…/app/SignInMethods.kt` | 「ログイン方法」の決まり：使えるログイン方法の数え方（`usable` の行だけ）、最後の 1 つ、再確認の窓と `details.methods`、Android で出せる確かめ方、組織の Google だけの人、「Google アカウントを連携」を出す条件。招待の claim（`InviteClaim`：使える時間、失敗でチケットを捨てるか） |
| `java/…/app/Sso.kt` | 待っている SSO に用途（`SsoUse`：`login` / `invite` / `link` / `reauth`）と招待のトークンを持たせる。`login` 以外の開始 URL は `purpose=claim`（ログインの URL は今のまま）。ボタンの文言（個人の Google のログイン、招待の「Google で続ける」/「<組織> のアカウントで参加」） |
| `java/…/app/AppController.kt` | ブラウザからの戻りを用途で振り分ける、`ticket-info`、参加・復帰（`accept` / `recover` の `password` か `sso`）、連携・再確認・解除・パスワードの設定と削除、削除の後の Apple の案内 |
| `java/…/api/ApiClient.kt`・`Models.kt` | 新しい API と項目（古いサーバの既定値つき：`personal` = `off`、`kind` = `join`、`methods` = パスワードだけ） |
| `java/…/ui/InviteScreen.kt` | 「参加のしかた」、claim のフォーム、復帰リンク |
| `java/…/ui/SignInMethodsScreen.kt` | 「自分」→「アカウント」→「ログイン方法」と、本人の確認・パスワードの設定と削除・解除の確かめの画面 |
| `java/…/ui/SignInUi.kt`・`res/drawable/ic_google_g.xml` | Google のボタン（Google の文言には G の印、組織のログインには建物の印）と Custom Tabs |
| `res/values*/strings_sign_in.xml` | ja・en・zh-Hans |

**流れ**：

- **ログイン画面**：`google.personal == "invite"` のサーバは「Google でログイン」と G の印。組織のドメインもあれば下に小さく「組織のアカウント、
  または連携した Google アカウント」。それ以外は今のまま（古いサーバには `personal` が無い = `off`）。Apple は出さない（§7）。
- **招待**：`methods.google` の招待は「参加のしかた」に「Google で続ける」（`GET /auth/methods` が組織のドメインだけなら「<組織> のアカウントで
  参加」と建物の印）と「パスワードを決めて参加」。Google を選ぶと claim の開始 URL を Custom Tabs で開き、戻ったチケットを `ticket-info` で読んで
  「Google（taro@gmail.com）で参加します ［変更］」と、表示名の初期値（Google の名前）を出す →「参加する」で `accept` の `sso`。「変更」は
  チケットを使わずに選び直す。`methods.google` の無い招待（古いサーバ、Google の無いサーバ）は今のパスワードのフォームだけ。
- **復帰リンク**（`kind = recover`）：見出し「復帰リンク」、「@taro（山田 太郎）のログイン方法を設定します」、「これからのログインのしかた」に
  「Google で続ける」と「新しいパスワードを決める」。ユーザー名・表示名の欄は無い → `recover` →「設定してログイン」でそのままログイン。
- **チケットの扱い**：どの口でも最初の使用で使用済み（失敗しても）なので、届かなかった（通信の誤り）・429・形の誤り（`validation_error`）の
  ときだけ同じチケットを送り直せる。ほかの失敗（`username_taken`、`identity_in_use`、`email_taken`、`invalid_ticket` など）は claim を捨てて
  「もう一度「Google で続ける」からやり直してください」。受け取ってから 9 分を過ぎたチケットは送らない（サーバの 10 分の手前）。
  `device.platform` は開始と同じ `android`。
- **ログイン方法**：「アカウント」に「ログイン方法」の行（パスワードの変更と 2 要素認証もこの中に移した）。パスワード（設定済み：変更・削除 /
  未設定：パスワードを設定）、2 要素認証（パスワードがあるときだけ。注記「パスワードでのログインにだけ効きます。…」）、連携したアカウント
  （Google は「組織」/「個人」、Apple は「非公開のアドレス」、最後に使った日、`usable: false` は「このサーバでは今は使えません」、解除だけ）、
  「Google アカウントを連携」（Google が有効で、個人を受けるか組織のドメインがあるとき）、組織の Google だけの人への注意。古いサーバ
  （一覧が 404）では今までのパスワードと 2 要素認証だけを出す。
- **再確認**：操作の前に `reauth_until` を見て、窓が閉じていれば「本人の確認」（パスワードとコード、または「Google で続ける」→ claim →
  `POST /auth/reauth`）。それでも操作が `403 reauth_required` を返したら `details.methods` から同じ画面。Apple だけで確かめられるアカウントには
  「iPhone・iPad のアプリで操作するか、そちらでパスワードを設定してください」。Google で確かめた後、解除とパスワードの設定はそのまま続け、
  連携は「本人を確認しました。続けて、連携する Google アカウントでログインしてください」を挟んで 2 回目のブラウザを開く。パスワードの削除は窓では
  なくパスワード（とコード）で確かめる。
- **最後の 1 つ**：`usable` の行とパスワードだけを数え、外すと 0 になる操作は灰色にして「ほかのログイン方法を追加してから外せます」。
- **Apple**：表示と解除だけ。解除の後と、Apple が結び付いたアカウントを Android から削除した後（削除の前に一覧を読んで Apple の有無を知る）に
  §6.4 の手順を出す。

**設計からの違いと理由**：

1. 待っている claim（verifier・用途・招待のトークン）は M48 のログインと同じく Keystore で暗号化した保存に置く（§9.2 は Android もメモリ）。
   Custom Tabs を開いている間にプロセスが終わっても、戻りで招待の画面と claim が戻る（10 分で消える。claim の結果そのものはメモリだけ）。
2. 「ログイン方法」は「アカウント」の中の 1 行から開く画面にした（§9.3 の行をすべてここに置く）。
3. 窓が閉じているのが一覧から分かるときは、操作を送る前に本人の確認を出す（403 を受けてからではなく。送るのは 1 回で済む）。
4. 本人の確認の Google のボタンは「Google で続ける」（Google のブランドの決まりの 3 つの文言から選ぶ。「Google で確かめる」とは書けない）。
5. 組織の Google だけの人への注意は §9.3 の文のまま（Apple は Android では足せないが、iPhone・iPad で足せる）。
6. 復帰リンクの画面の見出しは「招待リンクで参加」ではなく「復帰リンク」。

**テスト**：

- `SignInMethodsTest`（24）：claim の開始 URL（`purpose=claim`、ログインは今のまま）、待っている SSO の用途と招待のトークン（古い版の保存は
  ログイン）、claim の使える時間と失敗でチケットを捨てるか、`accept` / `recover` の本文（`sso` と `password` のどちらか、`device.platform`）、
  `ticket-info`（認証なし）、招待の `kind`・`account`・`methods` と古いサーバ、`google.personal` と古いサーバ・知らない値、ボタンの文言、
  一覧の解析、各 API の本文、`403 reauth_required` でセッションを捨てない、再確認の窓と確かめ方、最後の 1 つ、`usable: false` を数えない、
  組織の Google だけの注意、連携のボタンの条件、行の並び。
- Android 全体：JUnit 1725（失敗 0）、`lintDebug`（変えたファイルに指摘なし）、`assembleDebug`。
- エミュレータ（ChikuwaChat_Pixel_9、手元の使い捨てのサーバに `SSO_GOOGLE_PERSONAL_ACCOUNTS=invite` と偽の Google のクライアント。Google の
  代わりに、アプリが開いた claim の要求の challenge で claim チケットを DB に入れ、`chikuwachat://sso?ticket=…&iss=…` を送った）：ログイン画面の
  文言と G の印、招待の「参加のしかた」→ Google の claim →「Google（…）で参加します」→ 参加（個人の Google のアカウントができる）、
  パスワードで参加、Google の誤り（`domain_not_allowed`）の戻り、使用済みのチケット（`username_taken`）で選び直し、Custom Tabs の間に
  アプリを止めても招待の画面と claim が戻る、復帰リンク（見出し・Google での復帰）、ログイン方法（Google だけの人の灰色、窓の外で
  Google での再確認 → パスワードの設定、組織の Google の連携、Apple の行と、パスワードでの再確認（誤りも）→ Apple の解除と手順、
  パスワードの削除、組織の Google だけの注意）、Apple が結び付いたアカウントの削除の後の手順（ja・en）。
- 確かめの中で直したもの：削除の後の Apple の案内が出なかった（削除のダイアログのコルーチンが、サインアウトで画面が変わると止まり、案内の印を
  立てる前に終わっていた。削除をコントローラの scope に移した）。

**残り（本物の Google・実機）**：本物の Google（個人の Gmail と組織の Workspace、同意画面が「外部」「本番環境」のクライアント）での claim の
往復とアカウントの選択、Chrome 以外の既定のブラウザ（Custom Tabs の無い端末）での戻り、M214 より前のサーバでの「ログイン方法」（404 → 今の画面。
古いサーバの項目の既定値は単体テストで確かめたが、画面は動かしていない）、iOS（M216）で連携した本物の Apple の行を Android で見て外す。

### 14.11 レビュー v0.1.105-main（2026-12-05）

1. **0144 をまたぐ戻しと進め直しで、招待した個人の Google が組織のアカウントになった（P2）**：原因は §4 のとおり、進め直しが既存の行を
   すべて組織の Google として分類し直したこと。直し：戻すときに 4 つの列を `user_identities_0144_kept` に残し、進め直すときに戻す（§4）。
   テスト：0149（今は 0150）→ 0137 → head を、個人の Google（`invite`）・Apple（非公開アドレス、`settings`）・組織（`recovery`）の連携と、
   戻している間に古いサーバが作った行で確かめる。
2. **Apple と組織の Google の署名の鍵が、配られなくなっても使われ続けうる（P2、Google は以前から）**：原因は `PyJWKClient(cache_keys=True)`。
   PyJWT 2.15 では鍵の集合のキャッシュ（1 時間）に加えて、鍵 ID ごとの LRU（16 件）が付き、こちらには期限が無い。一度使った鍵は
   プロセスが動く限り受け入れていた。直し：`oidc.jwks_client`（Google と Apple の共通）で `cache_keys=False`。鍵の集合だけを 1 時間
   （`JWKS_LIFESPAN_SECONDS`）持ち、知らない `kid` で取り直す。配られなくなった鍵は、集合を取り直した後（遅くとも 1 時間後）は断る。
   テスト：本物の `PyJWKClient` に配る鍵の集合だけを差し替え（ネットワークなし）、集合の時刻を 1 時間戻して、消えた鍵の ID トークンが
   `OIDCError`（Apple は `apple_token_invalid`）になり、新しい鍵では通ることを Apple と Google で確かめる。
3. **組織の Google の連携の解除が、メールの自動連携で取り消されうる（P2、仕様）**：原因は、解除で連携の行を消すだけで、組織の Google の
   ログインは連携の行が無ければ同じアドレスの人に結び付けていたこと（§5.4 の 2）。**決定**（オーナーのアシスタント、保守的に）：本人・
   管理者の明示の解除は続く。直し：Google のアカウントを外すと `sso_link_exclusions` に（人・`sub`・アドレス）を残し、アドレスでの結び
   付けはその人に対しては `identity_not_linked`（クライアントの文言「…ログインした後で 設定 → ログイン方法 から連携してください」が
   そのまま合う）。本人の「ログイン方法」からの連携と復帰リンク（`claims.link_in_tx`）で記録を消す。ほかの人の初回の結び付けは今まで
   どおり。本人・管理者の画面の文言（「外すと、この Google アカウントではこのサーバにログインできなくなります。あとからもう一度
   連携できます」「@… はこのアカウントでログインできなくなります」）は、これで実際の動きと合ったので変えていない。DM の文言も同じ。
   テスト：本人の解除の後の組織の Google のログイン（同じ `sub`、同じアドレスの別の `sub`）が `identity_not_linked` で連携の行が
   できない、「ログイン方法」からの連携で記録が消えてログインできる、管理者の解除も同じ、ほかの人の初回の結び付けは変わらない。

いずれも `server/tests/test_review_v0105_sign_in.py`（5）。直す前のコードでは 4 件が落ちることを確かめた。

## 15. 実装（M216 iOS / iPadOS、2026-12-03）

### 15.1 作ったもの

| ファイル（apps/ios/） | 中身 |
|---|---|
| `project.yml` | アプリのターゲットだけに `com.apple.developer.applesignin: [Default]`（拡張機能には付けない）。Info.plist に `TaylisAppleRevokeURL`（`https://taylis.kano-lab.com/api/v1/apple/revoke`：プッシュの中継と同じサーバ）。`xcodegen generate` で作り直した |
| `ChikuwaChat/UI/AppleSignIn.swift` | `AppleSignIn`（nonce の計算、用途ごとの purpose と scope、nonce → Apple → verify の流れ、§6.4 の文）、`AppleAuthorizer`（`ASAuthorizationController`。テストは偽物）、`AppleCredentialChecker`（`credentialState(forUserID:)`）、`AppleSessions`（Apple が開いたセッションの Apple の user ID を Keychain に）、`AppleRevocation`・`RelayAppleRevoker`（中継）、`AppleSignInButton`（`ASAuthorizationAppleIDButton`）、`GoogleSignInButton`・`GoogleMark`（Google の G、SVG のアセット `GoogleMark`） |
| `ChikuwaChat/UI/SignInMethods.swift` | `SignInRules`（表示、最後の 1 つ、組織だけ、再確認の方法と窓、連携できるもの）、設定「ログイン方法」（`SignInMethodsView`）、再確認（`ReauthView`）、パスワードの設定・削除 |
| `ChikuwaChat/App/AppController.swift` | `signInWithApple`、Google の `apple_shown`、ticket の交換の共通化、招待の `sso` と復帰（`recoverWithInvite`）、claim（`claim`）、削除の §6.2（`appleDeletionStep`）、§6.5（`checkAppleCredentials`・`credentialRevokedNotification`）、画面が変わった後の知らせ（`signInNotice`） |
| `ChikuwaChat/App/AppController+SignIn.swift` | ログイン方法の API（一覧・再確認・連携・解除・パスワードの設定と削除） |
| `ChikuwaChat/UI/LoginView.swift`・`InviteView.swift`・`YouView.swift`・`ModerationViews.swift`・`App/ChikuwaChatApp.swift` | ログイン画面、招待（参加のしかた・復帰リンク）、「自分」→「アカウント」→「ログイン方法」、削除の文、RootView の知らせのアラート |
| `ChikuwaChat/Api/ApiClient.swift`・`Models.swift` | §14.2 の API（`appleNonce`・`appleVerify`・`ticketInfo`・`signInMethods`・`reauth`・`linkIdentity`・`unlinkIdentity`・`setPassword`・`removePassword`・`acceptInvite(sso:)`・`recoverInvite`）、`403 reauth_required` の `details.methods`（`ReauthRequired`）、`GET /auth/methods` の `personal`・`apple`、招待の `kind`・`account`・`methods` |
| `Resources/Localizable.xcstrings` | 新しい文言 65（en・zh-Hans）。Python で足しただけ（`xcstringstool sync` は使っていない）。「Google でログイン」の訳を §9.6 の「Sign in with Google」「使用 Google 账号登录」に直した |
| `scripts/asc-metadata.py` | 審査メモの `{invite_url}` を `ASC_REVIEW_INVITE_URL` で埋める（§8） |

### 15.2 それぞれの流れ

- **ログイン画面**（§9.1）：`GET /auth/methods` の `apple.enabled` のサーバでは、サーバの欄の下に「Appleでサインイン」と Google のボタン
  （個人を受けるなら「Google でログイン」と G、組織のドメインがあれば下に「組織のアカウント、または連携した Google アカウント」）を
  同じ大きさで並べ、「または」の後にユーザー名・パスワード。組織の Google だけのサーバは今までどおりパスワードの下に建物のボタン。
  Google の開始 URL には、画面に Apple のボタンがあるとき `apple_shown=1` を付ける。
- **Apple**（§5.3）：`POST /auth/sso/apple/nonce {platform: ios, challenge, purpose}` → 答えの `iss` を接続中のサーバ URL と正規化して
  比べる（違えば「別のサーバからの応答なので、ログインを中止しました」で Apple のシートを開かない）→ `request.nonce =
  hex(SHA-256("taylis-apple-v1|" + iss（サーバが送ったまま）+ "|" + nonce))`、scope はログインと再確認で `[]`、参加・復帰・連携で
  `[.fullName, .email]` → `POST /auth/sso/apple/verify {request_id, identity_token, full_name?}`（`full_name` は claim のときだけ、
  `PersonNameComponentsFormatter`、80 字）→ ログインは `POST /auth/sso/exchange`（verifier はそこまでメモリだけ）。Apple が開いた
  セッションは、そのワークスペースのアカウント（`server|username`）に Apple の user ID を Keychain に覚える（ほかの方法で開いたら消す）。
- **招待**（§9.2）：リンクを確かめると `GET /invites/{token}` と（Google があれば）`GET /auth/methods`。`methods` に Google か Apple が
  あれば「参加のしかた」：［Appleで続ける］（`.continue`）、［Google で続ける］（組織だけのサーバは「<組織> のアカウントで参加」と建物）、
  ［パスワードを決めて参加］。Google・Apple は claim → `POST /auth/sso/ticket-info` →「Google（taro@gmail.com）で参加します ［変更］」と
  ユーザー名・表示名（初期値は Apple・Google の名前）→ `POST /invites/{token}/accept {…, sso}`。古いサーバ（`methods` が無い）は今の
  パスワードの画面のまま。**復帰リンク**（`kind = recover`）は「@taro（山田 太郎）のログイン方法を設定します」と同じ 3 つ（パスワードは
  「新しいパスワードを決める」）、Google・Apple は「Apple（非公開のアドレス）でログインできるようにします」で確かめてから
  `POST /invites/{token}/recover`。claim は失敗しても使用済みになるので、受諾・復帰が失敗したら「参加のしかた」に戻す（入れた名前は残す）。
- **ログイン方法**（§9.3）：「自分」→「アカウント」→「ログイン方法」。パスワード（設定済み：変更・削除 / 未設定：「パスワードを設定」）、
  2 要素認証（パスワードがあるときだけ、§12 の 3 の注記）、Google・Apple の一覧（種類・アドレス（非公開なら「非公開のアドレス」）・
  最後に使った日・`usable: false` の注意・「連携を解除」）、「Apple・Google を連携」（Apple は `.continue` のボタン）。最後の 1 つの解除・
  削除は灰色にして「ほかのログイン方法を追加してから外せます」。組織の Google だけの人には卒業の注意。連携・解除・パスワードの設定は
  `reauth_until` が無いか過ぎていれば先に「本人の確認」（パスワードとコード、自分の Google、Apple のシート）、操作が `403
  reauth_required` を返したら `details.methods` で同じ画面を出してやり直す。Apple を外した後は §6.3 の道筋（§6.4 の文）を出す。
  `GET /users/me/sign-in-methods` が 404 のサーバ（M214 より前）は今のパスワードの変更と 2 要素認証だけ。
- **削除**（§6.2・§9.4）：①今の確かめ（パスワード / ユーザー名）→ `GET /users/me/sign-in-methods` に Apple があれば ② Apple のシート
  （scope なし）で `credential.user` と `subject` を比べる → ③ `POST /users/me/delete-account` → ④ 同じ Apple ID で code があれば
  中継へ `{client_id: <bundle ID>, authorization_code}`。②を閉じた・別の Apple ID・code が無い・中継が無い（`TaylisAppleRevokeURL` が
  空か https でない）・`revoked` 以外の答え（`invalid_code`・`failed`・429・404・届かない）は、削除は終えて §6.4 の案内（アラート）を
  出す。③が失敗したら中継に何も送らない。削除の画面には Apple が結び付いているとき §9.4 の文を出す。一覧を読めなかったとき
  （404 以外）と、Apple が 2 つ以上結び付いているときは §15.6。
- **端末での失効**（§6.5）：起動・前面に来たとき・`credentialRevokedNotification` で、Apple の user ID を覚えているワークスペースの
  `credentialState(forUserID:)` を見て、`.revoked` なら `POST /auth/logout` と端末の資格情報の削除（一覧にはサインアウトの状態で残す）、
  「Apple でのサインインが取り消されました」。`.notFound`・`.authorized`・分からないときは何もしない。

### 15.3 設計からの違いと理由

1. **Apple のボタンは `ASAuthorizationAppleIDButton` を包んだもの**：SwiftUI の `SignInWithAppleButton` は押した時点で要求を同期で
   作るので、サーバの nonce を取ってから Apple のシートを開けない。見た目と文言（OS が各言語で出す）は同じ。角は隣のボタンに
   合わせて iOS 26 はカプセル、それより前は 12pt。文言の言語はアプリ内の言語ではなく端末（アプリ）の言語になる。
2. **ログイン画面の位置**：Apple を出すサーバでだけ外部のボタンをパスワードの上に置く（§9.1 の並び）。組織の Google だけのサーバは
   今の画面を変えない。
3. **招待の Google のボタン**：文言を決めるため招待のサーバの `GET /auth/methods` も読む（`methods.google` だけでは個人か組織か
   分からない）。
4. **復帰リンクの Google・Apple**：結び付ける前に、どのアカウントかを見せる確かめの画面を挟む（違うアカウントを結ばないため）。
5. **知らせのアラート**：削除の後の §6.4 と §6.5 の失効は画面（シート・ワークスペース）が変わった後なので、RootView のアラートで
   0.7 秒待って出す（閉じかけのシートと重なると出ないため）。
6. **Google のボタンの色**：G のボタン（個人のアカウント・招待・連携）は Google の決まりに近い灰色（`tint(.primary)`）、組織のボタンは
   今までどおりアプリの色。
7. **`ASC_REVIEW_INVITE_URL`**：§8 の `REVIEW_INVITE_URL` を、asc-review.env のほかの変数（`ASC_REVIEW_*`）とそろえた名前にした。
8. **中継の URL**：プッシュの中継と同じ `taylis.kano-lab.com`（PUSH_RELAY.md）。中継で `APPLE_REVOKE_SERVE` がまだ無効なら 404 →
   §6.4 の案内になる（削除は止まらない）。
9. **削除の画面の文**：§6.2 ② の「Apple で確認します」は Apple のシートに文を足せないので、削除の画面の §9.4 の文に「そのため削除の
   前に Apple でもう一度確認します」を足した（Apple が結び付いているときだけ出す）。

### 15.4 テスト

`ChikuwaChatTests/SignInAppleTests.swift`（30）：nonce（サーバの `nonce_for_apple` と同じ値）、用途ごとの scope、名前の整形、流れ
（nonce・Apple・verify の中身、verifier は残る）、別のサーバの `iss` は Apple を開かずに断る、閉じた・トークンが無い・
`identity_not_linked`・`apple_sign_in_disabled`、コントローラの Apple のログイン（同じサーバで交換）、Google の `purpose`・
`apple_shown`、claim（Google・Apple）、`/auth/methods` からのボタン、招待の `kind`・`methods` とボタンの文言、受諾・復帰の本文
（`password` と `sso` のどちらか 1 つ、`device.platform`）、`ticket-info`、再確認の本文と `reauth_required` の `details.methods`、
最後の 1 つと `last_sign_in_method`、組織だけ・再確認の方法・窓、削除（取り消した / 中継の失敗 4 種 / 別の Apple ID・閉じた・code が
無い / Apple が無い・古いサーバ / 削除の失敗）、中継の呼び出しと答え、中継の URL は https だけ、`.revoked` のワークスペースだけ
ログアウト、Keychain の Apple の user ID、画面（ログイン・招待 3 つ・ログイン方法。`SNAPSHOT_DIR` で書き出す）。
既存の SsoTests・InviteTests・LocalizationTests はそのまま通る。iOS 全体：1740（6 は省略、失敗 0）。`i18n_check.py missing` は 0、`leftovers` に M216 の文は無い。

### 15.5 まだのこと（利用者の作業と実機）

- **開発者ポータル**：Certificates, Identifiers & Profiles → Identifiers → `jp.chikuwachat.ios` → Capabilities で **Sign In with
  Apple** を有効にする（「Enable as a primary App ID」）。`release-ios.sh` の自動署名（`-allowProvisioningUpdates` と ASC の API キー）が
  entitlements から足すこともあるが、確かではないので先に手で足す（足すと今のプロビジョニングプロファイルは作り直しになる。自動署名が
  作り直す）。開発ビルドを実機に入れるときも同じ。
- **中継**：PUSH_RELAY.md §6 の手順（Sign in with Apple の鍵、`APPLE_REVOKE_SERVE=true`、`curl` で `invalid_code`）。M216 の提出より前。
- **プライバシーポリシー**（kano.ac）に 1 行（docs/store/PRIVACY_AND_RATINGS.md §1）。審査メモの差し替え（docs/store/REVIEW_NOTES.md §1）。
- **実機で確かめること**（シミュレータでは Apple ID でのサインインを通していない）：Apple でのログイン（1 回目は同意と名前、2 回目は
  名前なし）、招待で Apple・Google の参加（「メールを非公開」、表示名の初期値）、復帰リンク、設定での連携・解除と再確認（Apple の
  シート）、削除で中継が `revoked` を返し、iPhone の 設定 →「Appleでサインイン」から Taylis が消えること、設定で「使用を停止」した後に
  アプリを前面に戻すとログアウトと知らせが出ること、§6.4 の文の iOS 26 の表記、個人の Google が `apple_shown=1` で通り、古い版
  （build 153 まで）が `app_update_required` になること。

### 15.6 レビュー v0.1.105-main の対応（2026-12-05）

v0.1.102 から 84e55ed2 までのレビュー（`REVIEW-v0.1.105-main.md`）の iOS の 2 件（どちらも P2、配布済み）。

- **#2：ログイン方法の取得だけが失敗すると、Apple の取り消し案内も消える**。原因：`appleDeletionStep` は
  `GET /users/me/sign-in-methods` を `try?` で読み、一時的な失敗（通信・5xx）を「Apple は結び付いていない」と同じにしていた。
  Apple に確かめず、中継も呼ばず、削除の後の §6.4 の案内も出なかった（Apple 側の連携が残りうることが本人に伝わらない）。
  直し：404（M214 より前のサーバ。一覧が無い）だけを「Apple なし」とし、ほかの失敗は `AppleDeletionStep.unknown`。照らす
  `subject` が無いので Apple のシートは開かず（どの Apple ID かを確かめずに中継へ送ると、結び付いていない Apple ID の許可を
  消しうる）、削除が成功したら「Apple との連携を確かめてください」「アカウントは削除しました。Apple でのサインインを連携していたかを
  確かめられなかったため、連携していた場合は自動では解除されていません。」と §6.4 の道筋を出す。削除が失敗したら何も出さない。
- **#3：2 件目の連携済み Apple ID を照合できない**。原因：`first(where:)` で一覧の最初の Apple だけを照らしていたので、端末の
  Apple ID が 2 件目だと「別の Apple ID」になり、中継を呼ばずに案内だけになった。直し：`credential.user` を結び付いた Apple の
  `subject` の集合と照らし、一致すればその code を中継へ送る（`AppleDeletionStep.code(_, othersLinked:)`）。ほかの Apple が残るとき
  （`subject` が `credential.user` と違うものがある）は、取り消せても「アカウントは削除しました。この端末の Apple ID の連携は
  解除しましたが、ほかに連携していた Apple ID は自動では解除できませんでした。」と §6.4 の道筋を出す（ほかの Apple ID の許可は
  その Apple ID の端末か account.apple.com から止める）。取り消せなかったときは今までの文。
- 案内の選び方は `AppController.appleDeletionNotice(_:revoked:)` にまとめた。新しい文言 3 つ（en・zh-Hans。`i18n_check.py missing`
  は 0）。
- テスト（`SignInAppleTests`、30 → 33）：一覧が 503・応答なし（Apple に聞かない・中継なし・削除はする・「確かめてください」の
  案内・ログアウト）、Apple の無い一覧と 404 は案内なし、一覧が読めず削除も失敗したら何も出さない。Apple が 2 つで端末のものが
  2 件目（と 1 件目）：その code が中継へ、ほかの Apple の案内。中継の失敗は今までの文、別の Apple ID は送らない。手順ごとの案内。

## 16. 昔のアカウントにまとめる（引き継ぎ、M242）

**状態**：実装（2026-12-09、サーバと Desktop / Web）。記録は §16.9（サーバ）と §16.10（画面）。利用者の要望（2026-12-09）「招待リンクを作り、入ってきてくれた人を、あとから紐づけることはできる？」
→「引き継ぎの機能を作って」。

### 16.1 なぜ

卒業生（OB・OG）の多くは、Mattermost・Slack の取り込みで作ったアカウント（昔の投稿がその名前で残っている）を持つが、
ログインの方法を持たない（パスワードも外部のアカウントも無い。管理の一覧で赤い「ログインできない」）。今の道は 1 人ずつの
復帰リンク（§5.6）で、リンクはそのアカウントの鍵なので本人だけに個別に送るしかなく、連絡先を集める手間がかかる。

引き継ぎでは、管理者が OB・OG のグループに **招待リンクを 1 本**貼り、入ってきた人（新しいアカウント。Google などで
ログインする）を、管理者があとから **昔のアカウントにまとめる**。本人は次のログインから昔のアカウント（昔の名前と投稿）で
使える。

### 16.2 言葉と向き

- **新しいアカウント**（source、A）：招待リンクで入ってきたアカウント。まとめた後は削除（匿名化、M10）される。
- **昔のアカウント**（target、B）：昔から残っているアカウント。まとめた後に本人が使う。
- 操作は A の側から始める（入ってきた人を見て「この人は昔の @yamada だ」と分かるのは A を見たとき）。

### 16.3 誰が・どこで

- 管理者だけ（`users.manage`）。運営はできない（ログイン方法を動かすため、復帰リンクと同じ）。
- Desktop / Web の 管理 →「ユーザー」の行の ⋯ →「昔のアカウントにまとめる…」。スマートフォンには作らない。

### 16.4 条件（サーバが 2 つの行をロックしてから確かめる）

| 条件 | 違えば |
|---|---|
| A と B が別の人。どちらもボットでない。A は有効（無効化・匿名化されていない）。B は管理者でない。B は A より前に作られた | `409 merge_invalid_pair` |
| A は招待リンク（復帰リンクでない）で作られた：`invites.target_user_id IS NULL` かつ `A.id = ANY(invites.used_by)` の行がある。作ってからの日数は問わない（招待を先に配って、機能ができてからまとめられるように） | `409 merge_source_not_invited` |
| B が使われていない：`B.last_login_at`・`B.last_active_at` が無いか 30 日より前で、取り消されていない B のセッションで 30 日以内に使われたもの（`sessions.last_used_at`）が無い | `409 merge_target_in_use` |
| まとめた後の外部のアカウントが 5 つまで（§2、`MAX_IDENTITIES`） | `409 too_many_identities` |
| 操作する管理者自身は A にも B にもなれない | `409 cannot_modify_self` |

- B は無効化されていてもよい（取り込みの後に無効にした卒業生）。まとめると有効に戻る。
- 「使われていない」の条件は安全のため：いま誰かが使っているアカウントを、管理者が自分の作った招待のアカウントで乗っ取る
  ことはできない。使われていない B には、管理者は今でも復帰リンク（§5.6）で入れるので、引き継ぎで新しい力は増えない。
  どちらも監査ログに残り、本人に DM が届く。

### 16.5 移すもの（1 つのトランザクション）

1. **ログイン方法**：A の `user_identities`（Google・Apple）を B へ。A にパスワードがあれば、B のパスワードを A のものに
   置き換え（`must_change_password` も A のまま）、2 要素認証も A の状態にする（A に無ければ B の分も外す。パスワードと
   2 要素認証は組で動かす）。A にパスワードが無ければ、B のパスワードと 2 要素認証はそのまま。B の未使用の復帰リンクは無効に、
   B の古いセッションはすべて取り消す（`revoke_reason = "merged"`）。
2. **ロール**：B のロールを A のロールにする（招待で決めた立場が新しい意思。ゲストで招けばゲスト）。B は有効にする。
3. **チャンネル**（公開・非公開）：A が入っているチャンネルに B を入れる（B がいなければ A のチャンネルの役割で、既読位置は
   A と B の進んだほう）。「参加しました」の 1 行は出さない（移すだけで、A が入った行は下の 5. で B の行になる）。
   **B のロールがゲストになるとき**は、A が入っていない公開・非公開チャンネルから B を外す（行は出さない。B 自身の times は
   残す）。ゲストに見えるのは参加しているチャンネルなので、取り込みで入っていた研究室のチャンネルが見え続けないように
   （年度更新の卒業生と同じ考え方、LAB.md L7・SECURITY.md）。メンバー・運営のときは外さない（和）。
   スレッドのフォロー（`thread_follows`）は和。
4. **DM・グループ DM**：A の DM の参加者を B に置き換え、`dm_key` を作り直す。同じ顔ぶれの DM が B にもう有るときは移さない
   （A に残り、「退会したユーザー」との DM になる。プレビューに件数を出す）。A と B だけの DM は移さない。
5. **メッセージ**：A の投稿（ふつうの行とシステムの行）の `sender_id` を B に。システムの行の `system_event` の `actor_id` /
   `user_ids` の A も B に（「@A が参加しました」は「@B が参加しました」になる）。A をメンションした投稿は本文の `<@A>` と
   `mentioned_user_ids` を B に。A のリアクション・「確認しました」・アンケートの票・ピン留めした人・添付の `uploader_id` を
   B に（同じものが B にもあれば A の分は捨てる）。変わったメッセージごとに `message.updated` を出す。
6. **グループ**（`user_group_members`）：和。
7. 最後に **A を削除（匿名化）**する（`anonymize_in_tx`、§M10。A のセッション・端末・プッシュのトークンが消え、本人のアプリは
   ログイン画面に戻る）。上で移さなかったもの（下書き・リマインダー・タスク・カレンダー・ドキュメントのページ・ドライブの
   ファイル・在室状況・サイドバーの並びなど）は「退会したユーザー」のまま残る。入ってすぐの人なのでふつうは少ない。
8. 監査ログ `admin.user_merged`（target = B、`details = {source_id, identities, password, channels_joined, channels_left,
   dms_moved, dms_kept, messages, reactions}`）。A の匿名化は `admin.user_merged_away`（target = A）。B に本人への知らせ
   （§5.7、モデレーションのボットの DM、`notices.send(…, "merged", …)`）：「管理者が、新しいアカウント @A をこのアカウントに
   まとめました。ログイン方法：Google（`taro@gmail.com`）。心当たりがなければ、すぐに管理者に連絡してください」。
9. イベント：B の `user.updated`（ロール・有効）、チャンネルの参加・脱退は今の関数のイベント（`channel.member_added` /
   `channel.created` / `channel.member_removed`）、5. の `message.updated`、A の `user.deactivated`（匿名化）。

### 16.6 API

- `GET /admin/users/{source_id}/merge-preview?target_id=…` → `AccountMergePreviewOut`：`source` / `target`（`AdminUserOut`）、
  `role_after`、`sign_in_methods`（移るログイン方法の種類、`SignInMethodKind` の並び）、`password_moves`（bool）、
  `channels_joined` / `channels_left`（`[{id, name}]`）、`dms_moved` / `dms_kept`、`messages`、`reactions`。条件に当たらなければ
  上の表の 409（プレビューでも同じ確かめ）。何も書かない。
- `POST /admin/users/{source_id}/merge` `{target_id}` → `AdminUserOut`（まとめた後の B）。
- `AdminUserOut.joined_by_invite`（bool、管理者だけ。運営には null）：招待リンク（復帰リンクでない）で作られた人。画面はこれが
  true の行にだけ「昔のアカウントにまとめる…」を出す。

### 16.7 画面（Desktop / Web）

1. 行の ⋯ →「昔のアカウントにまとめる…」（`joined_by_invite` の有効な人、管理者だけ）。
2. 昔のアカウントを選ぶ：検索の欄と一覧。候補は、ボット・管理者・A 自身・A より後に作られた人・30 日以内に使われた人を除いた
   全員（無効の人も）。「ログインできない」の人を先に、名前の近い人（表示名・ユーザー名の一致）をその中で先に並べる。各行に
   表示名・@ユーザー名・最後に使った日（無ければ「使ったことなし」）・「無効」「ログインできない」の印。
3. 選ぶとプレビュー：「@A（新しい）→ @B（昔）」、移るログイン方法、まとめた後のロール、入るチャンネル・外れるチャンネル（名前）、
   移る DM・移せない DM、投稿とリアクションの数、注意「新しいアカウント @A は削除（匿名化）されます。本人はもう一度ログイン
   してください（次から @B として入ります）。下書き・タスク・ページ・ファイルなどは移りません」。
4. 「まとめる」（危ない操作の色）。終わったら一覧を読み直し、「@B にまとめました」。

### 16.8 本人から見ると

- 開いていたアプリはログイン画面に戻る（A のセッションが消えるため）。招待のときと同じ方法（Google など）でログインすると
  B として入り、昔の名前・昔の投稿・入っていたチャンネルが見える。モデレーションのボットから「まとめました」の DM が届く。
- 古いアプリでも動く（サーバの変更だけで、ログインし直すだけ）。

### 16.9 実装の記録（2026-12-09、サーバ）

- **API**：`GET /admin/users/{source_id}/merge-preview?target_id=…` → `AccountMergePreviewOut`（`source` / `target`（`AdminUserOut`）、
  `role_after`、`sign_in_methods`、`password_moves`、`channels_joined` / `channels_left`（`[{id, name}]`、名前の順）、`dms_moved` /
  `dms_kept`（件数）、`messages`、`reactions`）。`POST /admin/users/{source_id}/merge` `{target_id}`（`AccountMergeRequest`）→
  `AdminUserOut`（まとめた後の B。管理者の一覧と同じ項目）。どちらも `users.manage`（運営は `403 admin_required`）、知らない id は
  `404 user_not_found`。`AdminUserOut.joined_by_invite` は一覧全体で 1 回の問い合わせ（招待の `used_by` を `unnest`）。
- **作り**：`server/app/modules/admin/merge.py`（確かめ・計画・移す順番）と、各モジュールの `*_in_tx`：`channels.take_place_in_tx` /
  `dm_key_after_merge` / `move_dm_in_tx`、`messages/merge.py`（投稿・システムの行・メンション・リアクション・確認・票・ピン、
  `message.updated`）、`attachments.move_posted_uploader_in_tx`、`threads.move_follows_in_tx`、`groups.replace_member_in_tx`、
  `sso.repository.move_identities_in_tx`、`totp.move_in_tx`、`auth.has_session_used_since`、`invites.repository.joined_by_invite`。
  管理者の行を作るのは `admin/views.py`（一覧と共用）。移行（migration）は要らなかった。
- **確かめの順**：`cannot_modify_self`（操作する管理者が A か B）を最初に（管理者の B を `merge_invalid_pair` より先に断るため）、
  次に `merge_invalid_pair`・`merge_source_not_invited`・`merge_target_in_use`・`too_many_identities`。ロックは `lock_admin_set`
  （A が管理者のこともあり、匿名化する）の後に 2 つの行を id の順に。プレビューはロックせず同じ確かめをする。
- **設計に無かったことの決め方**：
  - **A は移した会話から抜ける**（「移す」なので写しではない）：公開・非公開チャンネルは B が入り（`announce=False`、行は出さない）、
    A は `remove_member_in_tx` で抜ける（`channel.member_removed`）。B がもう入っていたチャンネルの役割は、どちらかが owner なら owner、
    でなければ B のまま。既読位置は A の位置と B の行（前に抜けたときの行も）の進んだほう。グループも同じく A が抜けて B が入る。
  - **移さない DM** は A と B の 1 対 1 だけでなく、B がすでに入っているグループ DM も（B を足すと人数が変わるため）。移さない DM の
    中のもの（A の投稿・リアクション・確認・票・ピン・添付・A へのメンション）は A のまま：B が入っていない会話に B の名前が出ない。
    移す DM には `channel.member_removed` / `channel.member_added`（B に `channel.created`）と、ほかの人に `channel.updated`（新しい
    `member_ids`）。計画の後に同じ顔ぶれの DM が作られていた（`dm_key` の一意）ときは、セーブポイントで戻して移さない側に数える。
  - **アンケート**：B が答えたアンケートでは A の票をすべて捨てる（行ごとに残すと 1 つだけ選ぶアンケートに 2 票残る）。日程調整の
    コメント（`poll_comments`）も票と同じに移す。「確認しました」もメッセージごと（B が確認していれば A の分を捨てる）。
  - **スレッド**：返信の送り手が変わるので、親の `reply_user_ids`（C3）を作り直す。フォローは B に同じスレッドの行があれば B の行。
    B が入っていない会話のスレッドのフォローは、抜けた人と同じく見えない（threads の読み取りがメンバーで絞る）。
  - **グループ**は名簿から作るもの（`managed_key`）を除く。名簿のグループは名簿が決め、A の名簿の行は匿名化で消えて同期し直す。
  - **B が匿名化されたアカウント**（ユーザー名 `deleted-…`）は `merge_invalid_pair`：消したアカウントを別の人の手で戻さない。
  - **ゲストになるとき**（`role_after = guest`）は、B が前からゲストでも、A が入っていないチャンネル（アーカイブ済みも）から外す。
  - **`message.updated` の `change`** は新しい値を足さず、メッセージごとに 1 つ、見えるものの大きい順に選ぶ：送り手・本文
    （メンション）・システムの行・返信した人なら `body`、次に `reactions`・`ack`・`poll`・`pin`・`attachments`。端末はどれでも
    行を置き換える。
  - **数**：`messages` は A の生きているふつうの投稿（システムの行・削除済みを除く。移す DM の分は含む）、`reactions` は B のものに
    なる A のリアクション（B と重なって捨てる分を除く）。監査の `details` も同じ数。
  - **知らせ**：移ったログイン方法をすべて並べる（パスワード、外部のアカウントの順。区切りは `sign_in.method.sep`）。文言は
    `sign_in.notice.merged`（ja / en / zh-Hans）。
  - **移さないもの**（設計の 7. に足す）：A の times の持ち主（`times_owner_id`。B は A の役割＝owner でメンバーになる）、
    `users.email`（B の分のまま。A の組織のアドレスは匿名化で消えるが、外部のアカウントは `sub` で B に入る）、言語などの設定、
    通知のキーワードの当たり（`messages.keyword_user_ids`）、編集前の本文（`message_revisions`。作者だけが読む）、名簿の行。
  - **B の接続**：B のセッションはすべて取り消す（`session.revoked` で WebSocket も切れる）ので、ハブの再接続はしない。
- **テスト**：`server/tests/test_account_merge.py`（18）：プレビューの数と何も書かないこと、まとめの全体（ログイン方法・セッション・
  チャンネルと既読位置・DM の移動と残留・投稿・メンション・返信した人・ピン・リアクションと確認と票の重なり・フォロー・グループ・
  イベント・監査・本人への DM・移った Google でのログイン）、参加の行（`system_event`）と行を出さないこと、パスワードと 2 要素認証の組、
  パスワードの無い A、B の復帰リンクの取り消し、ゲストになる B（times と DM は残る、無効の B が有効に戻る）、owner のまま、招待の
  ロール、途中で作られた DM、添付の `uploader_id`、§16.4 のすべての 409（同じ人・ボット・管理者・新しいほう・匿名化・無効の A、
  管理者の作った人・復帰リンクで戻った人、`last_login_at`・`last_active_at`・使われているセッション（取り消したものは数えない）、
  外部のアカウント 6 つ、A・B が自分）、運営の 403 と `joined_by_invite` が null、管理者の一覧の `joined_by_invite`。サーバ全体：
  pytest 2538（`-n 8`。性能のテスト 1 つは並列の負荷で上限を 1.5 ms 越えたので単独で通した）、ruff・mypy。OpenAPI と
  Desktop の型（`npm run gen:api`）を作り直した。
- **画面**（§16.7、Desktop / Web）は別に作る。

### 16.10 Desktop / Web の実装（2026-12-09）

- 管理 →「ユーザー」の行の ⋯ に「昔のアカウントにまとめる…」（「ログイン方法…」の下）。出すのは `canMergeFrom`
  （`mergeCandidates.ts`）が通る行だけ：`users.manage`、自分でない、有効、ボット・匿名化でない、`joined_by_invite === true`。
  運営の一覧（`null`）と M242 より前のサーバ（欄が無い）では出ない。
- ダイアログ（`AdminMergeAccounts.tsx`）は 2 段。
  1. **選ぶ**：候補は読み込み済みのユーザー一覧から `mergeCandidates` で作る。ボット・管理者・A 自身・匿名化した人
     （`deleted-…`）・A と同時か後に作られた人・`last_login_at` / `last_active_at` のどちらかが 30 日以内の人を除く（無効の人は残す）。
     並びは「ログインできない」（`can_sign_in === false`）→ 検索の文字への近さ（同じ・前方一致・含む）→ A の名前への近さ
     （`nameCloseness`：表示名かユーザー名が同じ 3、片方が片方を含む 2、部分が同じ 1。「山田 太郎」と「山田太郎」、`taro.yamada` と
     `yamada`、`t-yamada` と `h.yamada`）→ 表示名。検索の欄は表示名・ユーザー名だけを見る（メールは見ない）。各行に表示名・
     @ユーザー名・最後に使った日（ログインと利用の遅いほう、無ければ「使ったことなし」）・「無効」「ログインできない」の印。
     セッションの条件（`sessions.last_used_at`）は一覧に無いので、当たる人はプレビューの `409 merge_target_in_use` で分かる。
  2. **確かめる**：選ぶと `merge-preview` を読み、「@A（新しい）→ @B（昔）」、移るログイン方法（`password_moves` なら先頭に
     「パスワード」、その下に「@B のパスワードと 2 要素認証は @A のものに置き換わります」／「そのままです」）、まとめた後のロール
     （変わるときは「（今は メンバー）」、無効の B には「有効に戻ります」）、入るチャンネル、外れるチャンネル（あるときだけ。赤で、
     「ゲストになるため、@A が入っていないチャンネルから @B を外します」）、DM（移る件数と移せない件数）、投稿とリアクションの数、
     §16.7 の注意。「別のアカウントを選ぶ」で 1. に戻る（後から選んだほうの答えだけを使う）。
- 「まとめる」（危ない操作の色。プレビューが読めるまで押せない）→ `POST …/merge`。成功したらダイアログを閉じ、一覧を読み直し、
  「@B にまとめました」（返ってきた B のユーザー名）。409 などの失敗はダイアログの中に共通のエラーの文言で出し、閉じない。
- 型：`AdminUserOut.joined_by_invite` と `AccountMergePreviewOut` は `apps/desktop/src/api/types.ts` に書いた（新しい欄は省略可に
  して、古いサーバやテストのデータに無くても型が通るように）。言葉は `admin.users.merge*` と `admin.merge.*`（ja・en・zh-Hans）。
- テスト：`tests/adminMerge.test.tsx`（項目の出る条件、候補の除外・並び・検索、名前の近さ、最後に使った日、プレビュー（ゲストで
  外れるチャンネルと注意）、まとめた後の読み直しと知らせ、プレビューとまとめるの 409）。
