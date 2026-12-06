# 審査への説明（Apple の App Review メモ / Google Play の「アプリのアクセス権」）

`<…>` を埋めて貼る。審査は公開のサーバに接続して確かめるので、審査用のワークスペース（本番とは別のサーバか、
本番の中の審査用チャンネルだけに入った普通のユーザ）を用意し、架空の会話をいくつか入れておく
（ローカルの開発 DB の demo.* ユーザのような内容。docs/store/README の「デモデータ」）。
審査用アカウントは管理者ではなく普通のメンバー（`member`）で作り、2 要素認証は付けない。

## 1. Apple：App Review に関する情報

`apps/ios/scripts/asc-metadata.py` が入れる（STORE_RELEASE.md §3.1）。メモは `docs/store/appstore.json` の `review.notes`
（`{server_url}` と `{demo_user}` は実行時に埋める）。電話番号・審査用ユーザ・パスワード・サーバ URL はリポジトリに入れず
`~/.config/taylis/asc-review.env` に置く。

- サインイン情報：ユーザ名 `<reviewer>` / パスワード `<password>`
- 連絡先：Toru Kano / kanotown@gmail.com / `<電話番号>`
- メモ（英語で貼る）：

```text
Taylis is a chat client for self-hosted Taylis servers. Each organization (for example a university
research lab) runs its own server and its administrator creates the accounts. There is no public
sign-up and the app is not a general social network: people only talk with members of their own
organization.

How to sign in for review:
1. On the first screen, enter the server URL: {server_url}
2. Username: {demo_user}   Password: see the Sign-In Information above.
3. Tap "ログイン" (Log in).
The demo workspace contains fictional channels (#お知らせ, #研究ミーティング, ...), a thread, a poll
and direct messages.

Sign-in options. Each organization runs its own Taylis server and there is no public sign-up.
Depending on the server, the sign-in screen offers:
- Username and password: the organization's own accounts (the review account uses this).
- "<organization> のアカウントでログイン" ("Log in with your <organization> account", with a building
  icon): the organization's Google Workspace accounts only (an existing education/enterprise account).
- On servers that also let invited people (for example alumni) use a personal Google account:
  "Appleでサインイン" (Sign in with Apple) above "Google でログイン" (Sign in with Google), the same
  size, offered as an equivalent option (Guideline 4.8). The same two choices appear when joining
  with an invitation ("Appleで続ける" / "Google で続ける", Continue with Apple / Google) and in
  自分 (You) > アカウント (Account) > ログイン方法 (Sign-in methods).
Personal Google and Apple accounts cannot create an account by themselves: they join through an
invitation link from the organization, or a signed-in user links them in Sign-in methods.

To try Sign in with Apple on the review server:
1. On the first screen tap "招待リンクをお持ちの方はこちら" (Have an invite link?), paste:
   {invite_url} and tap "リンクを確認" (Check link).
2. Under "参加のしかた" (How to join) tap "Appleで続ける" (Continue with Apple) and continue with
   your Apple Account.
3. Choose a username and a display name and tap "参加する" (Join).
After this, "Appleでサインイン" on the sign-in screen (server URL: {server_url}) signs in to the same
account.

User-generated content safeguards (Guideline 1.2):
- Report a problem or send feedback: 自分 (You) tab > "問題を報告・ご意見" (Report a problem /
  Feedback). Choose a category (for example "子どもの安全" = Child safety, or "ご意見・要望" =
  Feedback), write the details and tap "送信" (Send). No message or person needs to be selected.
- Report a person: open their profile and choose "報告する" (Report).
- Report a message: long-press it and choose "報告する" (Report).
- Reports stay in the app and go to the server administrators at once; they can delete messages
  and deactivate accounts.
- Block: open a person's profile and choose "ブロック" (Block); their messages are hidden.
- Users can edit and delete their own messages.
- Only members created or invited by the organization's administrator can post.
- Contact: kanotown@gmail.com

Account deletion (Guideline 5.1.1(v)): 自分 (You) > アカウント (Account) > アカウントを削除
(Delete account). The profile and sign-in data are erased and the user's messages remain as
"退会したユーザー" (deleted user). For an account that uses Sign in with Apple, the app asks the
user to confirm with Apple once more and revokes the user's tokens with the Sign in with Apple REST
API (through the developer's server, which stores nothing). If that cannot be done, the account is
still deleted and the app explains how to stop using Sign in with Apple in Settings.

Push notifications: the app asks for permission after sign-in. To check delivery, open Settings
and tap "テスト通知を送る" (Send test notification).

Networking: NSAllowsArbitraryLoads is set because each organization enters its own server URL, and
servers on a local network may not have TLS. Production servers use HTTPS.

Optional AI features (summaries, a bot) are server-side and only appear when the server
administrator enables them; they are disabled on the review server.
```

- **Sign in with Apple（M216、docs/SIGN_IN.md §8・§15）**：上の「Sign-in options」「To try Sign in with Apple」と
  削除の段落は M216 の入ったビルドから。`docs/store/appstore.json` の `review.notes` は、M216 の最初の提出のときに
  同じ文へ差し替える（それまでのビルドは今の「Organization sign-in」の段落のまま）。準備：
  - 審査サーバ（demo）を M214 以降にし、`SSO_APPLE=on` で Apple だけを有効にする（決定 2026-12-06。Google は
    オフのまま）。4.8 は「ほかのログインを出すなら Apple も」という決まりなので、パスワードと Apple だけのサーバは
    当たらず、審査の手順（パスワードのアカウント、招待リンクから「Appleで続ける」）も Google を使わない。上の
    「Sign-in options」は「サーバによって出るボタンが違う」と書いてあるので、そのままでよい。審査で Google の画面を
    求められたら、そのとき `SSO_GOOGLE_PERSONAL_ACCOUNTS=invite` と Google のクライアント（リダイレクト URI
    `https://<審査のサーバ>/api/v1/auth/sso/google/callback`、同意画面は「外部」「本番環境」）を足す。
    `PUBLIC_BASE_URL` は審査のサーバ URL と同じに。
  - 提出ごとに招待リンク（回数 3・期限 30 日、チャンネルは審査用のもの）を作り、`~/.config/taylis/asc-review.env` の
    `ASC_REVIEW_INVITE_URL` に置く（`asc-metadata.py` が `{invite_url}` を埋める。無ければメモは書かない）。
  - 中継（PUSH_RELAY.md §6）で `APPLE_REVOKE_SERVE=true` と Sign in with Apple の鍵を有効にし、`curl` で
    `invalid_code` が返ることを確かめる（アプリの Info.plist `TaylisAppleRevokeURL` の先）。
  - App のプライバシー：Apple・個人の Google のアドレスと名前は今の「メールアドレス」「名前」（ユーザに関連付け・
    App の機能）の範囲（PRIVACY_AND_RATINGS.md §1）。削除のときに中継へ送る一時的なコードは保存しないので「収集」に
    当たらない。プライバシーポリシー（kano.ac）に 1 行足す（PRIVACY_AND_RATINGS.md §1 の文）。Info.plist に足した
    のは `TaylisAppleRevokeURL` だけ（権限の説明文は要らない）。entitlements に `com.apple.developer.applesignin`。
- 審査サーバで AI 機能を切るか、メモの最後の文を消す。
- 報告・ブロック・アカウント削除の場所は M104 の実装（iOS / Android）に合わせて確かめてから貼る。
- 「問題を報告・ご意見」とプロフィールの「報告する」（M119）は iOS に入った。上の Report の行と
  `docs/store/appstore.json` の `review.notes` の両方に書いてある（iOS では「自分」タブの一覧。Google Play の手順（§2）は
  Android の「設定」）。M119 を含まないビルドを審査に出すときは、メッセージの報告だけの書き方に戻す。

## 2. Google Play：アプリのアクセス権（App access）

「一部の機能が制限されている」を選び、手順を追加する：

- 名前：審査用ワークスペースへのログイン
- ユーザ名：`<reviewer>`
- パスワード：`<password>`
- その他の手順：

```text
This app connects to a self-hosted chat server run by an organization; accounts are created by the
administrator (no public sign-up).
1. Open the app. In "サーバ URL" enter: <https://review.example.ac.jp>
2. Enter the username and password above and tap "ログイン".
3. The demo workspace has fictional channels, a thread, a poll and direct messages.
In-app reporting and feedback (Child Safety Standards), without leaving the app:
- Settings: the "自分" (You) tab at the bottom right > "問題を報告・ご意見" (Report a problem /
  Feedback, flag icon): choose a category (for example "子どもの安全" = Child safety, or
  "ご意見・要望" = Feedback), write the details and tap "送信" (Send).
  No message or person needs to be selected.
- A person's profile > "報告する" (Report): report that person.
- Long-press a message > "報告する" (Report): report that message.
Reports reach the server administrators at once. Block a user: profile > "ブロック".
Delete account: 設定 > アカウント > アカウントを削除 (also explained at
https://kano.ac/pages/apps/taylis-account-deletion/).
No 2-step verification is required for this account.
```

## 3. Google Play：そのほかのポリシーの申告

| 項目 | 回答 |
|---|---|
| 広告 | 含まない |
| 対象年齢 | 18 歳以上 |
| ニュースアプリ | いいえ |
| 政府のアプリ | いいえ |
| 金融機能 | なし |
| 健康 | なし |
| アカウントの削除 | アプリ内 + https://kano.ac/pages/apps/taylis-account-deletion/ |
| フォアグラウンド サービス / 正確なアラーム / フルスクリーン インテント などの特別な権限 | 使っていない（要求する権限はインターネット、ネットワーク状態、通知のみ） |
| ユーザ生成コンテンツ（UGC） | あり。報告・ブロック・管理者による削除、利用規約は組織の運用ルール |
