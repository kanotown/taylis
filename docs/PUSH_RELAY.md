# プッシュの中継（PUSH_RELAY）

APNs と FCM は、**アプリを配っている人の鍵** で署名したプッシュしか受け付けない。鍵を持たない Taylis サーバ
（セルフホストのサーバ、同じ研究室の 2 台目のサーバ）は、鍵を持つ Taylis サーバ（**中継**）にプッシュを
送ってもらう。プッシュは「新しいデータがあるかもしれない」という合図にすぎない（PUSH_NOTIFICATIONS.md §1）ので、
中継が止まっても遅れるだけで、メッセージは失われない（アプリは開いたときに同期する）。

## 1. 段階

| 段階 | 内容 | 状態 |
| --- | --- | --- |
| 1 | 中継を使う側が **端末のトークンそのもの** と本文を中継に送る。中継は依頼元を確かめ、自分の APNs / FCM で送り、結果を返す。アプリは変えない | **実装（2026-10-13）**。研究室の 2 台のサーバのあいだで試験 |
| 2 | **第三者への試験提供**：申し込み不要・保証なし。通知の文は中継が決める固定文で、本文は中継に渡さず、端末のトークンは第三者のサーバに渡さない（§4） | **サーバと iOS / Android を実装（2026-12-22、M266）**。既定はオフで、まだ提供していない（中継は 2026-12-22 から動いていて、デモサーバから iPhone の実機に届くことを確かめた。Android の実機・ストア版・案内の公開が残る。§4.8 の順番） |
| 3 | 通知に本文を出す（端末ごとの鍵で暗号化するか、端末が自分のサーバから取りに行く）、中継を専用の小さなサーバへ | 要望と利用の量を見て決める（§4.9） |

2026-11-17 には「公開は第三者のサーバから公式アプリへのプッシュなしで行い、段階 2 以降は当面作らない」と決めた。App Store と
Google Play での公開が済んだので、2026-12-22 に見直し、段階 2 を申し込み不要の試験提供として設計し直した（利用者の決定）。
段階 2 を公開するまでは、第三者のサーバでの公式アプリの通知は今までどおり（開いている間だけ。
website/docs/self-hosting/push.md）。

段階 1 は **信頼できる自分たちのサーバどうし** のためのもの。依頼元は端末のトークンと本文を中継に見せるので、
第三者には使わせない。段階 2 は別の口で、段階 1 の口と設定は変えない。

## 2. 段階 1 の仕組み

- **中継を使う側**：`PUSH_RELAY_URL`（中継の `https://…/api/v1/push-relay/send`）と `PUSH_RELAY_CLIENT_ID` を設定し、
  鍵を `infra/secrets/push-relay/client_secret` に置く。設定すると APNs も FCM も中継経由になり（`RelayPushProvider`）、
  自分の APNs / FCM の設定は使わない。プッシュの計画・送信の待ち行列・やり直し・無効なトークンの削除は今までどおり
  自分の DB で行い、1 件の送信だけを中継に頼む。
- **中継する側**：`PUSH_RELAY_SERVE=true`。使うサーバごとの鍵を `infra/secrets/push-relay/clients/<クライアント ID>` に置く
  （ファイルを消せばそのサーバは止まる。DB には入れない：バックアップに秘密を混ぜないため、PRESENCE.md §5.3 と同じ）。
  オフのときは 404。
- **依頼**：`POST /api/v1/push-relay/send`（OpenAPI には載せない。サーバどうしの口）。本文は
  `{provider: apns|fcm, token, environment: sandbox|production|null, base_url, payload}`（JSON、32 KB まで）。
  `base_url` は送り主の写真の URL（PUSH_NOTIFICATIONS.md §16）を、端末が届く依頼元の住所で作るため。
- **署名**：在室状況の Webhook と同じ形（`X-Taylis-Signature: sha256=HMAC(鍵, 時刻 + "." + 本文)`、
  `X-Taylis-Timestamp` は前後 300 秒まで）に、鍵の名前の `X-Taylis-Relay-Client` を足す。違えば 401。
- **答え**：`{outcome: sent|retry|invalid_token|failed, detail, retry_after}`。依頼元は自分で送ったときと同じに扱う
  （`invalid_token` なら端末のトークンを消す）。中継が 401 / 403 / 404 を返す・届かない・5xx・429 のときは `retry`
  （運用者が直すまで、プッシュは期限まで待ち行列に残る。端末は消さない）。
- **鍵のないプラットフォーム**：中継が APNs / FCM の鍵を持たない方の依頼は、何も送らず・中身をログに出さず `503`
  （`Retry-After: 300`）。依頼元は `retry` として待ち行列に残し、鍵を置いたあとに送られる（開発用の「ログに出して成功」や、
  別の中継を経由する送り方は中継では使わない。REVIEW-v0.1.62 #7）。
- **上限**：クライアントごとに 1 分 `PUSH_RELAY_RATE_PER_MINUTE` 件（既定 1200、プロセスごと）。超えると 429 と Retry-After。
- **中継に残るもの**：何も保存しない（トークンも本文も）。ログには依頼元・結果・種類だけを出す。

## 3. 試験の手順（2 台の研究室サーバ）

1. 鍵を作る：`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`。
2. 中継（APNs / FCM の鍵を持つサーバ）：`infra/secrets/push-relay/clients/<ID>` にその鍵（権限 644）、`infra/.env` に
   `PUSH_RELAY_SERVE=true`、`docker compose … up -d app`。
3. 使う側：`infra/secrets/push-relay/client_secret` に同じ鍵、`infra/.env` に `PUSH_RELAY_URL` と `PUSH_RELAY_CLIENT_ID`、
   `up -d app`。`python -m app.cli push-test --user <名前>` が `sent` になれば通っている。
4. 戻すとき：使う側の `PUSH_RELAY_URL` を消して `up -d app`（自分の APNs / FCM の設定で直接送る）。

## 4. 段階 2：第三者への試験提供（2026-12-22 設計・実装。提供はまだ）

### 4.1 約束すること・しないこと

- 第三者の管理者は `infra/.env` の設定を 1 つオンにするだけで、公式の iOS / Android アプリに通知を送れる。申し込みも鍵の受け渡しもない。
- 届くのは「何か新しいものがある」という合図だけ。文は中継が決め、題・本文・送った人・会話の名前は出ない。
- **試験提供・保証なし**。遅れる・届かないことがあり、予告なく制限・終了することがある。通知が届かなくても、アプリを開けば
  同期する（PUSH_NOTIFICATIONS.md §1）。
- 本文つきの通知が要る人は、今までどおり自分でアプリをビルドし、自分の鍵で送る。

### 4.2 しくみ

許可を出すのは運営者ではなく **端末** である。アプリが中継に端末を登録して「そのサーバ専用の合言葉」（handle）を受け取り、
つないだサーバにだけ渡す。サーバは起動時に自分で作った鍵で依頼に署名し、中継は handle の中の公開鍵で確かめる。
中継にサーバの名簿は要らない。

```mermaid
sequenceDiagram
  participant App as アプリ
  participant Relay as 中継
  participant Srv as 第三者のサーバ
  Srv-->>App: GET /server に中継の住所とサーバの公開鍵
  App->>Relay: 端末のトークンとサーバの公開鍵
  Relay-->>App: handle と tag
  App->>Srv: 端末の登録（トークンの代わりに handle と tag）
  Srv->>Relay: handle・種類・バッジの数（サーバの鍵で署名）
  Relay->>Relay: 署名・期限・停止の記録・上限を確かめる
  Relay-->>App: APNs / FCM で固定文の通知
```

- **中継の住所はアプリに組み込む**（iOS は Info.plist、Android は BuildConfig。`TaylisAppleRevokeURL` と同じ形）。`GET /server` の
  住所がこれと違うときは何も登録しない。悪いサーバが、端末のトークンを別の場所へ送らせることを防ぐ。
- **サーバの鍵**：Ed25519。`SECRET_KEY` から HKDF で導く（ファイルも設定も増えない。`secrets` はコンテナに読み取り専用で
  入るので、起動時に作って置くこともできない）。`SECRET_KEY` を替えて鍵が変わったらアプリは handle を作り直す。他人の公開鍵を名乗っても、その handle を使えるのは鍵の持ち主だけ。
- **handle**：中継だけが開ける暗号文（AES-GCM）。中身は `{v, server_key, provider, token, environment, ref, lang, iat, exp}`。
  `ref` はアプリが作る乱数で、通知にそのまま入って戻る。アプリはこれで、どのワークスペースの通知かを見分ける。
- **handle の期限**：90 日。アプリは 7 日ごと、および端末のトークン・サーバの鍵・言語が変わったときに作り直す。90 日アプリを開かない
  端末には届かなくなる。
- **tag**：`HMAC(中継の鍵, server_key + token)`。handle は作るたびに変わるので、「同じ端末の古い登録」を見つけるために使う。
  使う側のサーバは同じ tag のほかの端末の行から handle を外す（今の `release_push_token` と同じ役目。無いと、同じ端末で別の人が
  サインインし直したときに、前の人宛ての通知が届く）。
- **中継の鍵**：handle の暗号と tag で鍵を分け、`infra/secrets/push-relay/` の `public_handle_keys`（1 行に 1 つ、新しいものが先頭）と
  `public_tag_key` に置く（§4.11）。handle の鍵を替えるときは新しい鍵を先頭に足し、古い行は 90 日残す。tag の鍵は替えない。
  鍵が読めないときは 503（「無効な handle」と答えると、すべてのサーバが端末を外してしまう）。

### 4.3 口

OpenAPI の扱い：下の 3 つは中継の口なので載せない（段階 1 と同じ）。`GET /server` と `PUT /devices/current` の追加は載せる。

| 口 | 呼ぶ人 | 認証 | 内容 |
| --- | --- | --- | --- |
| `POST /api/v1/push-relay/public/handles` | アプリ | なし | `{server_key, provider, token, environment, ref, lang}` → `{handle, tag, expires_at}` |
| `POST /api/v1/push-relay/public/send` | 第三者のサーバ | サーバの鍵の署名（時刻 + "." + 本文、前後 300 秒） | `{handle, kind, badge}` → 段階 1 と同じ `{outcome, detail, retry_after}` |
| `POST /api/v1/push-relay/public/revoke` | アプリ | handle そのもの | `{handle}` → その tag の、この handle とそれより前に作った handle を止める（§4.5） |

登録の口に認証は付けられない（配ったアプリに秘密は置けない）。他人のトークンを知っている人は handle を作れてしまうが、
端末のトークンは公開されるものではなく、送れるのも上限つきの固定文だけである。

`send` の答え：

| 場合 | 答え | サーバの扱い |
| --- | --- | --- |
| 送れた | 200 `sent` | 送信済み |
| handle が開けない・期限切れ・停止済み、APNs / FCM が無効と答えた | 200 `invalid_token` | 端末から handle を外す。次にアプリが作り直した handle で復活する |
| 署名が違う・時刻がずれている | 401 | `retry`。管理画面に理由を出す |
| 止められたサーバ | 403 | 同上 |
| 上限 | 429 と `Retry-After` | `retry`（期限の 10 分を過ぎたら捨てる） |
| 一時停止 | 503 | `retry` |
| 提供の終了 | 410 | 送るのをやめ、管理画面に「提供が終わりました」と出す |

### 4.4 通知の中身

- `kind` は 2 つだけ。`message` は「新しいメッセージがあります」、`other`（予定・タスク・コメント・テスト通知など）は
  「新しいお知らせがあります」。文は中継が持ち、`lang`（ja / en / zh-Hans）で選ぶ。知らない項目が入った依頼は 422 で断る。
- サーバから中継に渡るのは handle・`kind`・`badge`（0〜9999）だけ。会話の id・ワークスペースの id・住所・写真の URL は渡さない。
- 端末ごとに 1 つに畳む（`apns-collapse-id` / `collapse_key` / Android の `tag` は `ref` から作る）。
- 文が同じ通知を続けて送っても意味がないので、**サーバの側で端末ごとに 10 秒に 1 回へまとめる**（最後のバッジの数で送る）。
  送る前に計画されていた分は `skipped / merged`、後の分は次の番まで待つ（待つ間は再試行の回数に数えない）。
- タップすると、そのワークスペースを開いて同期する。会話までは開けない。
- ワークスペースの名前は、端末の中にある名前を `ref` で引いて出す（iOS は Notification Service Extension、Android は通知を作る
  とき）。中継もサーバも送らない。引けないとき、iOS は名前なしで出し（出すのを止められない）、Android は出さない。
- 前面で開いているワークスペースの `message` は出さない（画面で見える）。`other` は出す。ワークスペースを開くと、その中継の通知は消える。

### 4.5 止める方法

- **利用者**：サインアウト（ワークスペースを外す）と、アプリは `revoke` を呼ぶ。サーバの側の停止（§3 の `enabled = false`）だけに
  頼らないのは、相手のサーバが止めるとは限らないため。圏外などで失敗したら、届くまで後でやり直す。
- **停止の記録**：中継の DB に `{tag のハッシュ, 止めた時刻, 消す時刻}` だけを残す。止めた時刻は「届いた時刻」ではなく、
  渡された handle を作った時刻。その時刻までに作られた handle は使えず、サインインし直した端末の新しい handle は、停止の連絡が
  遅れて届いても使える。91 日で消す。トークン・公開鍵・IP は書かない。
- **運営者**：公開鍵か IP の範囲を書いた拒否のファイル（`infra/secrets/push-relay/public_blocked`）、第三者向け全体の一時停止（503）と
  終了（410）。鍵は作り直せるので拒否は決め手にならず、頼りにするのは §4.6 の上限である。

### 4.6 上限と、研究室の通知の優先

数は仮の値で、設定で変えられる。利用が始まったら実際の量を見て決め直す。

| 対象 | 上限（仮） | 理由 |
| --- | --- | --- |
| 端末（tag）ごと | 10 回 / 分、500 回 / 日 | サーバが暴走しても、利用者が受ける通知を抑える |
| サーバ（公開鍵）ごと | 300 回 / 分、20,000 回 / 日 | 数十人の研究室には十分な量 |
| 送り元の IP ごと | 600 回 / 分 | 鍵を作り直しながら送る相手への備え |
| 第三者全体 | 1,200 回 / 分、100,000 回 / 日 | 研究室の通知を守る最後の線 |
| handle の登録（IP ごと） | 60 回 / 時 | 大学の NAT の内側で何十人が同時に始めても足りる量 |

- 数えるのはメモリの中だけ（アプリは 1 プロセス）。再起動で 0 に戻るが、試験提供では許す。
- 研究室のサーバ自身の通知と段階 1 の中継は、この上限にかからず、今までどおりの道で送る。第三者の分は同時に 3 件までにし、
  5 秒待っても空かなければ 429 で返す。研究室の送信（同時 10 件）を待たせない。
- 第三者の分の失敗（429 / 5xx・届かない）が 20 回続いたら、第三者向けだけを 10 分止め（503）、記録に error を残す。APNs の
  `TooManyRequests` は 1 台の端末の話なので数えない。

**各社の上限との比べ**（2026-12-22 に確認。実装の前に規約とあわせて見直す）：

| 各社の上限 | この設計 |
| --- | --- |
| FCM：[プロジェクトごとに 1 分 60 万件（標準）、Android の端末ごとに 1 分 240 件・1 時間 5,000 件](https://firebase.google.com/docs/cloud-messaging/throttling-and-quotas) | 第三者全体で 1 分 1,200 件（0.2 %）、端末ごとに 1 分 10 件 |
| APNs：[同じ端末に続けて送りすぎると 429 `TooManyRequests`、認証トークンを 20 分に 1 回より多く更新すると 429 `TooManyProviderTokenUpdates`](https://developer.apple.com/documentation/usernotifications/handling-notification-responses-from-apns)。全体の上限の数は公式の文書に見つからない | 端末ごとに 1 分 10 件。認証トークンは今の `APNsPushProvider` のものを使い回す |

量で研究室の通知が止まることは考えにくい。残るのは、アプリやアカウントそのものへの措置（規約違反など）で、これは鍵を分けても防げない。

**第三者用の鍵**：

- 第三者用の APNs / FCM の鍵を **別に指定できる** 設定を最初から用意する（空なら研究室と同じ鍵）。
- **FCM は最初から分ける**：同じ Firebase のプロジェクトに、第三者用のサービスアカウントを足す。片方だけを無効にできる。上限は
  プロジェクトごとなので、枠は共通のまま。
- **APNs は、中継を専用のサーバに移すときに分ける**：同じサーバに 2 本置いても、漏れるときは一緒に漏れる。別のサーバで同じ鍵を
  使うと、認証トークンの更新が重なって 429 になりうるので、そのときに分ける。鍵は 1 チーム 2 本までという情報があり（Apple の
  開発者フォーラムの投稿。公式の文書では未確認）、2 本とも使うと鍵を替えるときの空きが無くなる。
- Firebase のプロジェクトごと分けると枠も別になるが、アプリが 2 つのプロジェクトのトークンを扱うことになる。今の量では行わない。

### 4.7 残る危険

| 危険 | 扱い |
| --- | --- |
| 自分でつないだサーバから、上限までの通知を受け取り続ける | サインアウトで止まる。文は固定なので、詐欺や広告の文は出せない |
| 端末のトークンが漏れ、知らない人が handle を作る | 届くのは固定文だけ。`ref` を知らないので、アプリは「知らないワークスペース」と分かる（Android は出さない。iOS は出るのを止められない） |
| 中継が誰の通知かを知る | 中継に見えるのは、端末のトークン・サーバの公開鍵と IP・種類・バッジの数・時刻・言語。本文と名前は見えない |
| 中継が落ちる・終わる | 通知が来なくなるだけで、メッセージは失われない |

### 4.8 変えるところ

| 場所 | 内容 |
| --- | --- |
| サーバ（使う側） | `PUSH_RELAY_PUBLIC=true`（既定は false。外に何かを送るのは管理者が選んだときだけ）、10 秒のまとめ。自分の APNs / FCM の設定や段階 1 と同時には使えない（起動しない）。管理 →「設定」の「スマートフォンのプッシュ通知」に、送り方・届く端末の数・最後に送った時刻・中継の答えの問題を出す（`GET /admin/push-status`、`workspace.settings` の人。問題は起動してからの記憶で、中継がまた受け付ければ消える） |
| サーバ（中継） | `PUSH_RELAY_PUBLIC_SERVE=off / on / paused / ended`、第三者用の APNs / FCM の鍵の設定（空なら共通。§4.6）、上の 3 つの口、上限、停止の記録の表 `push_relay_revocations`（移行 0163） |
| API | `GET /server` に `push_relay {url, server_key}`（使わないサーバは null）、`PUT /devices/current` に `push_relay_handle` と `push_relay_tag` |
| DB（使う側） | `devices.push_relay_tag`（移行 0163）。handle は `push_token` に入れ、tag があれば中継経由。送り方を変えた後の古い登録は `skipped / push_route_changed` |
| iOS / Android | handle の登録・更新・停止（`PushRelay.swift` / `PushRelay.kt`）、固定文の通知の受け取り、`ref` からワークスペースを開く。中継の住所は `TaylisPushRelayURL`（project.yml）と `PUSH_RELAY_URL`（build.gradle.kts）。handle と、まだ届いていない停止は端末に残し、次にワークスペースを開いたときにやり直す |
| 古いアプリ | handle を知らないので、生のトークンを登録する。`PUSH_RELAY_PUBLIC=true` のサーバは、それを **保存せず中継にも送らない**（通知なし。今と同じ） |
| 古いサーバ | `push_relay` が無いので、新しいアプリは今までどおりに動く |
| 文書 | website/docs/self-hosting/push.md、プライバシーポリシー（中継に渡るもの：§4.7）、試験提供の案内、ストアの申告の見直し、SECURITY.md、DATA_MODEL.md |

- **置き場所**：最初は今の研究室のサーバの中で動かす。住所だけは **最初から専用のドメイン名** にする。アプリに組み込むので後から
  変えにくく、専用のサーバに移すときも DNS を変えるだけで済む。
- **順番**：①中継とサーバ（オフのまま本番へ）→ ②iOS / Android のストア版 → ③デモサーバを最初の「第三者」にして実機で試す →
  ④案内を公開してオンにする。
- **試験**：別のサーバの鍵では送れない、期限切れ・停止・サインインし直し、同じ端末の人の入れ替わり、各上限、第三者が上限に達しても
  研究室の通知が送られること、知らない項目を断ること、ログと DB にトークンと handle が残らないこと、住所の違う中継に登録しないこと。

### 4.9 段階 3：本文を出すとき

要望が出たら、次のどちらかを選ぶ。どちらも中継には本文を見せない。

- **暗号化**：アプリが端末ごとの鍵を自分のサーバにだけ渡し、サーバが暗号化した中身を中継が運ぶ。端末が開いて表示する。
- **取りに行く**：通知には id だけを載せ、端末が自分のサーバから中身を取る。暗号は要らないが、通知のたびにサーバへ届く必要があり、
  iOS の拡張がサインインの情報を使うことになる（今の拡張は何も持たない）。

### 4.10 アプリを出す前に決めること

| 項目 | 案 |
| --- | --- |
| 中継のドメイン名 | `push.kano-lab.com`（`PUSH_RELAY_PUBLIC_URL` の既定。アプリに組み込むまでは変えられる） |
| 上限の値 | §4.6 の仮の値で始める |
| 端末ごとの 10 秒のまとめ | 10 秒。長くすると静かになるが、バッジの数が遅れる |

### 4.11 中継を動かす手順（アプリを配る人だけ）

1. 鍵を 2 つ作る（表示せずにファイルへ。権限 644）：
   `python3 -c "import secrets; print(secrets.token_urlsafe(32))" > infra/secrets/push-relay/public_handle_keys`、
   同じ形で `public_tag_key`。無くすとすべての handle が使えなくなる（アプリが 7 日以内に作り直す）。
2. FCM の第三者用のサービスアカウントの鍵を `infra/secrets/push-relay/fcm_public.json` に置き、
   `PUSH_RELAY_PUBLIC_FCM_SERVICE_ACCOUNT_PATH=/run/secrets/push-relay/fcm_public.json`。
3. 専用のドメイン名の DNS をサーバに向け、nginx に `infra/nginx-push-relay.conf.example` のサイトを足して証明書を取る。
   外に出すのは `/api/v1/push-relay/public/` だけ。
4. `infra/.env` に `PUSH_RELAY_PUBLIC_SERVE=on`、`docker compose … up -d app`。止めるときは `paused`、終わるときは `ended`。
5. サーバや IP を拒むときは `infra/secrets/push-relay/public_blocked` に 1 行ずつ（`#` から後は注記）。再起動は要らない。

## 5. 決めたこと

| # | 決めたこと | 理由 |
| --- | --- | --- |
| R1 | 段階 1 の中継は **Taylis サーバそのもの**（設定でオン）。別のサービスにしない | 鍵と送信のコードがすでにある。研究室の 2 台で試すには、新しいサービスを立てて運用するより小さい。段階 3 で別のサーバに切り出すときも、同じコードを使う |
| R2 | 依頼元の認証は鍵ファイルの HMAC | 在室状況・操作ボタンと同じ形で、鍵を DB に入れない。サーバの数は少なく、手で配れる |
| R3 | 中継は何も保存しない | 1 件ごとに結果を返せば、待ち行列・やり直し・トークンの削除は依頼元の今の仕組みのまま。中継に秘密や個人情報が溜まらない |
| R4 | 中継の不調は `retry` | 中継の設定の誤りで端末を消すと、直した後も通知が届かなくなる。待ち行列の期限（`PUSH_ALERT_TTL_SECONDS`）で古い通知は捨てられる |
| R7 | 段階 2 は申し込み制にせず、端末が出す handle を許可とする（2026-12-22、利用者の決定） | 登録と鍵の受け渡しの手間が双方になくなる。送れる相手は、自分のサーバにつないだ端末だけ。連絡先が分からない分は上限で守る |
| R8 | 段階 2 の文は中継が決める固定文にする | 詐欺や広告の文を流せない。本文を預からないので、暗号化もまだ要らない |
| R9 | 段階 2 では停止の記録だけを DB に残す（R3 の例外） | 何も残さないと、悪いサーバからの通知をサインアウトで止められない。残すのは tag のハッシュと時刻だけ |
| R10 | 中継の住所はアプリに組み込み、サーバの言う住所を信じない | サーバの言うままに登録すると、端末のトークンを好きな場所へ集められる |
| R11 | 第三者用の鍵は別に指定できるようにし、FCM は最初から、APNs は専用のサーバに移すときに分ける（2026-12-22） | 鍵を分けて効くのは、漏れたときに片方だけ無効にできること。量の上限はプロジェクトや端末ごとなので、鍵を分けても変わらない |

## 6. Sign in with Apple のトークンの取り消し（M218、2026-12-03 実装）

設計は docs/SIGN_IN.md §6.2。iOS のアプリでアカウントを削除するとき、アプリは Apple でもう一度確かめて（scope なし）
得た authorization code（5 分・1 回）を、アプリを配っている開発者の中継に直接送る。取り消しには開発者の
Sign in with Apple の鍵が要り、その鍵は研究室のサーバに配れないため、プッシュの中継と同じ Taylis サーバが受け持つ（R1 と同じ考え方）。

| 項目 | 内容 |
| --- | --- |
| 設定 | `APPLE_REVOKE_SERVE=true`、`APPLE_SIWA_TEAM_ID`、`APPLE_SIWA_KEY_ID`、`APPLE_SIWA_KEY_FILE`（空なら `/run/secrets/apple-siwa/AuthKey_<APPLE_SIWA_KEY_ID>.p8`。compose が `infra/secrets/apple-siwa` を読み取り専用でマウント）、`APPLE_SIWA_CLIENT_IDS`（既定 `jp.chikuwachat.ios`）、`APPLE_REVOKE_RATE_PER_IP_PER_MINUTE`（既定 10）、`APPLE_REVOKE_RATE_PER_HOUR`（既定 600）。オフなら 404 |
| 鍵 | Apple Developer の Keys で「Sign in with Apple」を有効にした鍵（APNs の鍵と分ける）。App ID `jp.chikuwachat.ios` を primary に。鍵・Team ID・Key ID はリポジトリにも DB にも入れない（`infra/.env` と `infra/secrets/`） |
| 口 | `POST /api/v1/apple/revoke {client_id, authorization_code}`。OpenAPI には載せない（研究室のサーバの API ではない）。認証なし：有効な code は本人がこのアプリで今 Apple で確かめた証で、使えても本人の許可が消えるだけ |
| 手順 | `client_id` が許可の一覧に無ければ `400 {outcome: "invalid_client"}` → client secret（ES256 の JWT：`kid` = Key ID、`iss` = Team ID、`aud = https://appleid.apple.com`、`sub` = client_id、`exp` 1 日。メモリに終わりの 1 時間前まで持つ）→ `https://appleid.apple.com/auth/token`（`grant_type=authorization_code`、`redirect_uri` なし）→ `refresh_token`（無ければ `access_token`）を `token_type_hint` 付きで `https://appleid.apple.com/auth/revoke` |
| 答え | `200 {outcome: "revoked"}`。code が無効・期限切れ・使用済み（Apple の `invalid_grant`）は `400 {outcome: "invalid_code"}`。Apple に届かない・5xx・`invalid_client`（鍵・Team ID・Key ID・App ID の設定の誤り。ログに error）・鍵が読めない は `502 {outcome: "failed"}`。形の誤り `400 {outcome: "invalid_request"}`（本文 4 KB まで） |
| 上限 | IP ごと 10 回 / 分、全体 600 回 / 時（どちらも `429 {outcome: "rate_limited"}` と `Retry-After`。プロセスごと） |
| 残すもの | 何も保存しない（code・トークン・client secret・Apple の `sub` を DB にもログにも出さない）。ログは結果と `client_id` だけ |
| アプリ | Info.plist の `TaylisAppleRevokeURL`（M216）。自分でビルドする人は自分の中継にするか空にする（空なら SIGN_IN.md §6.4 の手で止める案内だけ） |
| テスト | `server/tests/test_apple_revoke.py`：偽の Apple（httpx の MockTransport）と手元で作った P-256 の鍵。client secret の中身、refresh / access token の選び方、`invalid_grant`・`invalid_client`・5xx・届かない、許可の無い client_id、形の誤り、鍵が無いときは Apple に何も送らない、IP ごとの上限、ログに code・トークン・secret が出ないこと |

本番の中継で有効にする手順（M216 の提出より前）：

1. Apple Developer → Certificates, Identifiers & Profiles → Keys で、Sign in with Apple を有効にした鍵を作り（Configure で
   primary App ID に `jp.chikuwachat.ios`）、`.p8` を中継のサーバの `infra/secrets/apple-siwa/AuthKey_<KEY_ID>.p8`（権限 644）に置く。
   `.p8` は再ダウンロードできないので、パスワードマネージャにも控える。
2. App ID `jp.chikuwachat.ios` の Capabilities に Sign in with Apple を足す（M216 と同じ作業）。
3. 中継の `infra/.env` に `APPLE_REVOKE_SERVE=true`、`APPLE_SIWA_TEAM_ID`、`APPLE_SIWA_KEY_ID` を書き、`docker compose … up -d app`。
4. 確かめ：`curl -s -X POST https://<中継>/api/v1/apple/revoke -H 'Content-Type: application/json' -d '{"client_id":"jp.chikuwachat.ios","authorization_code":"x"}'`
   が `{"outcome":"invalid_code"}`（`failed` なら鍵・ID の設定をログで確かめる）。

| # | 決めたこと | 理由 |
| --- | --- | --- |
| R5 | 取り消しの口は認証しない | アプリは中継の鍵を持てない（配ったアプリに秘密は置けない）。有効な code は Apple が本人のこの端末にだけ出すもので、悪用されても本人の Apple の許可が消えるだけ。IP ごと・全体の上限で叩き続けられない |
| R6 | 何も保存しない | refresh token を保存して 1 日 1 回確かめる TN3194 の推奨は、どのサーバの人か分からない中継では意味がなく、溜めれば漏れの的になる。Taylis のセッションは Apple のトークンに頼らない |
