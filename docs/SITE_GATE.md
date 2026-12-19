# 外部サイトの門番（site gate、M255）

Taylis の **外** にある Web サイト（研究室の Web サーバーに置いた、メンバーそれぞれの Hugo などの静的サイト）を、**Taylis の
アカウントを持つ人だけが読める** ようにする。各サイトの持ち主は、自分のサイトを **外部にも公開** するかどうかを Taylis の設定で
切り替えられる。

サイトは Taylis のサーバーには置かない。サイトのあるサーバーに **門番**（PHP のファイル 1 つと `.htaccess`、`infra/site-gate/`）を
置き、門番が Taylis のサインインを確かめてからファイルを返す。

**状態**：設計（本書）と、サーバ・Desktop / Web・門番（PHP）を実装（2026-12-19、移行 0159）。
テスト：server `tests/test_site_gate.py`、desktop `tests/siteGate.test.tsx`。門番の PHP は WebAssembly の PHP（7.4・8.1・8.3・8.4）で
動かして確かめた（§10）。

## 1. 問題

- メンバーが自分のサイトを運用する（共用のレンタルサーバーに、フォルダごとの FTP アカウントで自分のサイトを上げる。Web の技術を
  身につける練習も兼ねる）。週報などをそこに書き、その RSS を Taylis のチャンネルにフィード（docs/FEEDS.md）でつないでいる。
- いまはサイトを誰でも読める。研究室の中の人（Taylis のアカウントがある人）だけに見せたい。
- ただし、公開してよいサイトは本人が外部にも出したい。その切り替えを管理者に頼まずに本人ができるようにしたい。
- サイトの運用（自分で HTML・Hugo を扱い、自分のフォルダに上げる）はそのまま残したい。

## 2. 決めたこと（2026-12-19、利用者の決定。★ が選んだもの）

| # | 論点 | 選んだもの ★ | ほかの案と、選ばなかった理由 |
| --- | --- | --- | --- |
| D1 | サイトをどこに置くか | ★ いまの Web サーバーのまま。その前に門番を置く | Taylis のドライブや Taylis のサーバーに置く：各自がサーバーにファイルを上げて運用する練習がなくなる。Taylis のサーバーに外のサイトの配信を持ち込むことになる |
| D2 | 読める人 | ★ Taylis のアカウントがある人（既定でゲストも。管理者が切れる） | 大学のメールアドレスの Google アカウント：Taylis に入れる人と別の名簿を持つことになる。Taylis のサインイン（Google を含む）をそのまま使う |
| D3 | 公開の切り替え | ★ サイトの持ち主が Taylis の設定で（管理者も） | `.htaccess` を各自が書く：書き間違いで全部見える・全部見えないが起きやすい。管理者に頼む：本人が切り替えられない |
| D4 | 誰のサイトか | ★ 管理者がフォルダと持ち主を登録する | 本人が登録する：他人のフォルダを自分のものとして公開できてしまう |
| D5 | 門番の作り | ★ PHP 1 ファイル + `.htaccess`。共用のレンタルサーバーで動く（PHP 7.4 以上、DB なし。選ぶのはサポート中の版、§9） | リバースプロキシ（nginx の auth_request など）：共用のレンタルサーバーでは置けない。Basic 認証：Taylis のアカウントと別のパスワードになる |
| D6 | 門番と Taylis のやりとり | ★ 共有の鍵（HMAC-SHA256）。Taylis が署名した短いチケットをブラウザが門番に運ぶ。門番は公開中のフォルダの一覧だけを Taylis に尋ねる | OAuth / OpenID Connect のクライアントにする：PHP 1 ファイルには重い。Taylis のセッションを門番が直に確かめる：別ドメインなのでクッキーが届かない |
| D7 | フィード | ★ Taylis のフィードの取得に門番の署名ヘッダーを付ける | `index.xml` だけ誰でも読めるようにする：記事の中身が RSS から漏れる。フィードの URL に鍵を入れる：URL の userinfo は受け付けない（FEEDS.md）し、URL が漏れれば読める |

## 3. 流れ

```text
ブラウザ ──GET /bob/2026/w51/──▶ 門番（sites.example.org）
   │                               bob/ は公開？ → はい：そのまま返す
   │                               いいえ：門番のクッキーがある？ → はい：返す
   │◀── 302 taylis.example.org/site-gate?return=<その URL>&nonce=<n> ──┘（nonce はクッキーにも）
   │
   ├──▶ Taylis の Web（/site-gate）：サインインしていなければいつものサインイン（Google でも）
   │      └─ POST /api/v1/site-gate/tickets {return_url, nonce} → {redirect_url}
   │◀── redirect_url = sites.example.org/__taylis/callback?ticket=<チケット>
   │
   └──▶ 門番 /__taylis/callback：署名・期限（1 分）・nonce がクッキーと同じ・戻り先が自分のサイト
          → 門番のクッキー（既定 24 時間）を付けて return へ 302
```

- `/site-gate` は Web 版の入口（`ui/siteGate.ts`）。サインインの前に開かれたときは要求をタブの sessionStorage に覚え（15 分）、
  Google のサインインから戻ってきても続ける（MCP の同意画面 `/connect/<id>` と同じ形、MCP.md §11.5）。ログイン画面には
  「サインインすると〈ホスト〉に戻ります」と出る。チケットを出せないとき（門番がオフ・ゲストは読めない・サイトの外の
  アドレス）は理由を出し、「Taylis を開く」で通常の画面へ。
- 門番の nonce はログインの CSRF（他人のアカウントでブラウザを入れさせる）を防ぐ。2 つのタブから同時に始めても同じ nonce を
  使い回す（有効な nonce のクッキーがあればそれを使う）。

## 4. データ（移行 0159、DATA_MODEL.md）

- `site_gate_settings`（1 行。無ければ既定：オフ・鍵なし）：`enabled`、`base_url`（門番のアドレス。https、末尾の `/` なし。
  `localhost` だけ http 可）、`key_id`・`key_created_at`（鍵を導く id。**鍵そのものは保存しない**、§5）、`allow_guests`（既定 true）、
  `session_hours`（1〜336 時間＝14 日、既定 24。移行 0160 で 168 から広げた）、`updated_at`・`updated_by`。
- `sites`：`folder`（門番の下の最初の階層。英数字と `.` `_` `-`、英数字で始まる 64 文字まで。**大文字小文字を無視して重複不可**）、
  `owner_id`（人。ボットは不可。ON DELETE CASCADE）、`public`（既定 false）、時刻・`updated_by`。
- 登録していないフォルダは「Taylis のアカウントがある人だけ」。門番のサイトの一番上のファイル（どのフォルダにも入っていないもの）も
  既定で同じ（門番の設定 `root_public` で公開にできる）。

## 5. 鍵と署名

- **鍵**：`SECRET_KEY` から HKDF-SHA256（ラベル `taylis/site-gate/hmac-sha256/v1/` + `key_id`）で導く 32 バイトを base64url（43 文字）に
  したもの。DB には `key_id` しか無いので、DB の写しだけでは鍵が分からない。管理者が「鍵を作る」と新しい `key_id` になり（古い鍵は
  すぐ使えなくなる）、鍵はその応答で **1 回だけ** 見せる。`SECRET_KEY` を変えると鍵も変わる（作り直して門番に貼る）。
- 鍵の 43 文字（UTF-8）をそのまま HMAC-SHA256 の鍵にする。署名する文字列には用途の接頭辞を付け、ある用途の署名を別の用途に
  使えないようにする：
  - **チケット**（Taylis → 門番、ブラウザのアドレスで運ぶ）：`base64url(JSON {v:1, u, n, r, exp, s})` + `.` + `base64url(HMAC("ticket." + 本体))`。
    `u` は人の id、`n` は nonce、`r` は戻り先、`exp` は 60 秒後、`s` はクッキーの秒数。門番は時計のずれを 30 秒まで許す。
  - **門番のクッキー** `taylis_gate`（門番が自分で付ける）：同じ形で `"cookie."`、中身は `{u, exp}`。HttpOnly・Secure・SameSite=Lax・Path=門番の一番上。
  - **フィードのヘッダー** `X-Taylis-Gate: <unix 時刻>.<sig>`、sig = `base64url(HMAC("feed.<時刻>.<門番のホスト>"))`。門番は前後 5 分を受け付ける。

## 6. API（`/api/v1`、openapi）

### 6.1 管理者（`integrations.manage`）

- `GET /admin/site-gate` → `SiteGateSettingsOut`（鍵は返さない。`has_key`）。
- `PATCH /admin/site-gate` `{enabled?, base_url?, allow_guests?, session_hours?}`。`base_url: ""` でアドレスを消す（門番もオフになる）。
  アドレスと鍵が無いままオンにすると `409 site_gate_not_ready`。
- `POST /admin/site-gate/key` → `{secret, key_created_at}`（1 回だけ）。
- `GET /admin/sites`、`POST /admin/sites` `{folder, owner_id, public?}`（`409 site_folder_taken`、`404 user_not_found`）、
  `DELETE /admin/sites/{id}`（登録を外す。サイトのファイルはそのまま、読めるのはアカウントがある人だけに戻る）。
- 変更はすべて監査ログ（`site_gate.settings_updated`・`site_gate.key_created`・`site.created`・`site.updated`・`site.deleted`。鍵は書かない）。

Desktop / Web：管理 → 「外部サイト」（`ui/SitesAdminTab.tsx`）。鍵を作ると、このサーバーのアドレス・門番のアドレス・鍵を入れた
`config.php` の中身を 1 回だけ見せ、コピーできる。

### 6.2 持ち主

- `GET /sites/mine` → `{enabled, sites}`（自分が持ち主のサイト。`url` は門番のアドレスとフォルダ）。
- `PATCH /sites/{id}` `{public}`：持ち主は `public` だけ（`folder`・`owner_id` を送ると `403 site_owner_only_visibility`）。管理者は
  3 つとも変えられる。持ち主でも管理者でもなければ `404 site_not_found`。

Desktop / Web：設定 → プロフィール → 「自分のサイト」（`ui/MySites.tsx`。サイトが無ければ出ない）。スイッチ「外部にも公開」。

### 6.3 門番と入口

- `POST /site-gate/tickets` `{return_url, nonce}` → `{redirect_url}`（サインインしている人。ボットは使えない）。門番がオフ・設定が
  足りない `409 site_gate_off`、ゲストで `allow_guests` が false `403 site_gate_guests_not_allowed`、戻り先が門番のアドレスの下でない
  （スキーム・ホスト・ポート・パスの前方一致、userinfo・空白・制御文字・`\` を含まない）`400 site_gate_return_invalid`。人ごとに 1 分 30 回。
- `GET /site-gate/config`（`Authorization: Bearer <鍵>`、アカウントは要らない）→ `{enabled, public_folders, session_hours}`。鍵が違う・
  鍵が無い `401`。門番がオフでも答える（公開中のサイトは公開のまま）。接続元ごとに 1 分 60 回。

## 7. フィード

フィードの取得（`build_feed_fetcher`、FEEDS.md §4）は、リダイレクトの **ホップごと** に `hop_headers` を尋ね、門番のアドレスの下への
要求にだけ §5 のヘッダーを付ける（`sites.gate.FeedSigner`。設定は 60 秒覚え、管理者が変えたら忘れる）。門番から別のホストへ
リダイレクトされたら付けない。門番がオフ・鍵が無いときは付けない。論文のしごと（AI.md §15）の取得も同じ取得器を通るが、門番の
ホスト以外には何も付かない。

フィードの記事がチャンネルに流れたあと、記事を開くと門番がサインインを求め、Taylis のアカウントで読める。

## 8. 設置（`infra/site-gate/README.md`）

1. 管理 → 外部サイトで、門番のアドレス（例：`https://sites.example.org`）を保存し、「鍵を作る」。出てきた `config.php` をコピーする。
2. サイトの一番上（ドキュメントルート）に `infra/site-gate/.htaccess` と `__taylis/gate.php` を置き、`__taylis/config.php` を
   1 の中身で作る（`__taylis/cache/` は門番が作る。書けないときは作って書き込みを許す）。
3. `https://sites.example.org/__taylis/status` を開く：「Taylis とつながっています」と出れば鍵と Taylis のアドレスは合っている。
4. フォルダと持ち主を登録し、門番をオンにする。プライベートウィンドウで公開していないサイトを開き、Taylis のサインインに
   回されることを確かめる。

## 9. 守ること・限界

- **読むことだけ**：`.htaccess` が GET と HEAD 以外の要求を PHP に渡す前に断り（403）、門番も 405 を返す。要求の本文を PHP に
  読ませないので、本文の解析・アップロード・内部リダイレクトの途中で起きる種類の PHP の脆弱性に当たりにくい。門番は
  `exec` などのシェル・`mail()`・データベース・`unserialize`・アップロードを使わない。
- **PHP はサポート中の版で**：門番は PHP 7.4 以上で動くが、サーバーで選ぶ PHP は開発元のセキュリティサポート中の版にする
  （https://www.php.net/supported-versions.php）。共用のレンタルサーバーでは事業者が PHP を更新するので、利用者は版を選ぶだけ。
- **門番が配るのは静的なファイルだけ**：`.php` などは実行も配信もしない（404）。`.` で始まる名前（`.htaccess`・`.git` など）、
  `..`・制御文字・`\` を含むアドレス、`__taylis/` の下は配らない。実体のパス（`realpath`）がサイトの一番上の外なら配らない。
  シンボリックリンクで公開のサイトから非公開のサイトへつないでも、行き先のフォルダで判断する。ディレクトリの一覧は出さない
  （`index.html` が無ければ 404）。サイトの `404.html` があればそれを返す（Hugo が作る）。
- **非公開のファイルは共有キャッシュに残さない**：`Cache-Control: private, no-cache`（公開は `public, no-cache`）。ETag と
  Last-Modified で 304 を返す。Range には答えない（大きな動画には向かない）。
- **Taylis に届かないとき**：公開中のフォルダの一覧は門番が `__taylis/cache/` に 60 秒（`config_ttl`）覚える。Taylis が答えなければ
  最後の答えを使い続け（15 秒ごとに尋ね直す）、一度も答えを得ていなければ **全部非公開** として扱う。サインイン済みのクッキーは
  Taylis が止まっていても有効。
- **各自の `.htaccess`**：Apache では、サブフォルダに `RewriteEngine` を書いた `.htaccess` を置くと親の書き換えが効かなくなり、
  そのフォルダは門番を通らず誰でも読める。各自が自分のフォルダについてだけ起こせることなので、運用で伝える（README）。
- **アカウントを止めても**、門番のクッキーは期限（既定 24 時間）まで有効。すぐ締め出すには鍵を作り直して門番に貼る（全員が
  サインインし直しになる）。
- **公開・非公開はサイト単位**：記事ごとには分けられない。外に出したくない記事は別のサイト（フォルダ）に置く。
- **リンクのプレビュー**：非公開のページの URL をチャットに貼ると、プレビューは門番のサインインへの転送になり、中身は出ない。
- 門番の鍵を知っている人は誰でも通れる：`config.php` は Web からは読めない（門番を通るので `__taylis/` は 404、PHP として
  実行されても何も出力しない）が、FTP の権限で他人が読めないようにする（各自の FTP アカウントは自分のフォルダだけに絞る）。

## 10. テスト

- server `tests/test_site_gate.py`：設定と鍵（1 回だけ見せ、保存しない・監査に書かない）、サイトの登録と持ち主の切り替え・
  他人は 404、チケット（署名・期限・nonce・戻り先の検査・ゲスト）、門番の設定取得（鍵・作り直し）、フィードのヘッダーと
  ホップごとの付け外し。
- desktop `tests/siteGate.test.tsx`：入口のアドレスと記憶、チケットを取って戻る・断られたとき、管理の画面（アドレス・鍵と
  config.php・スイッチ・サイト）、自分のサイト。
- 門番の PHP：WebAssembly の PHP（`@php-wasm/node`、7.4・8.1・8.3・8.4）で gate.php を実行し、サーバーの Python が作った
  チケット・ヘッダーで、公開・非公開・転送・nonce・クッキー・チケットの改ざん・期限切れ・別のサイトへの戻り先・フィードの
  ヘッダー・`.php` などの拒否・`..`・シンボリックリンク・304・HEAD・サインアウト・Taylis に届かないとき・設定の取得（curl と
  ストリームの両方）・GET と HEAD 以外の拒否・14 日のサインインまでの受け付けを確かめた（58 項目）。`.htaccess` の書き換えは Apache が要るので、設置したサーバーで §8 の 3・4 を確かめる。

## 11. 残り

- スマホのアプリ：「自分のサイト」の切り替えは Desktop / Web だけ（スマホはブラウザでサイトを開く。門番のサインインは
  ブラウザの Taylis で行う）。
- 記事ごとの公開・非公開、アクセスの記録は作らない。
