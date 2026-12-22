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
Taylis is a chat app for self-hosted Taylis servers. Each organization, such as a university research lab, runs its own server, and its administrator creates the accounts. There is no public sign-up. People only talk with members of their own organization.

How to sign in for review
1. On the first screen, enter the server URL: {server_url}
2. Username: {demo_user}. The password is in the Sign-In Information above.
3. Tap "ログイン" (Log in).

The review server holds a fictional demo lab, "Taylis デモ研究室". The review account is an ordinary member of every channel. You can post, reply in threads, react, answer the weekly report, vote in polls and book a time slot.

Sign-in options
What the sign-in screen shows depends on the server:
- Username and password, for accounts the organization creates. The review account uses this.
- "<organization> のアカウントでログイン", for the organization's own Google Workspace accounts.
- On servers that let invited people (for example graduates) use a personal Google account, "Appleでサインイン" (Sign in with Apple) appears above "Google でログイン" at the same size. The same two buttons appear when joining with an invitation and in 自分 (You) > アカウント (Account) > ログイン方法 (Sign-in methods).
A personal Google or Apple account cannot create an account on its own. It joins through an invitation link, or a signed-in user links it. The review server shows Sign in with Apple and no Google button.

To try Sign in with Apple on the review server
1. On the first screen, tap "招待リンクをお持ちの方はこちら" (Have an invite link?), paste {invite_url} and tap "リンクを確認" (Check link).
2. Under "参加のしかた" (How to join), tap "Appleで続ける" (Continue with Apple).
3. Choose a username and display name, then tap "参加する" (Join).
From then on, "Appleでサインイン" on the sign-in screen signs in to this account.

Reporting and blocking
- Report a problem or give feedback: 自分 (You) > "問題を報告・ご意見". Pick a category such as "子どもの安全" (Child safety), write the details and tap "送信" (Send).
- Report a person: open their profile and tap "報告する" (Report).
- Report a message: long-press it and tap "報告する" (Report).
- Reports go straight to the server's administrators, who can delete messages and deactivate accounts.
- Block a person: open their profile and tap "ブロック" (Block). Their messages are then hidden.
- Only members the administrator creates or invites can post.
- Contact: kanotown@gmail.com

Deleting an account
自分 (You) > アカウント (Account) > アカウントを削除 (Delete account). The profile and sign-in data are erased. Messages stay, shown as "退会したユーザー" (deleted user). For an account that uses Sign in with Apple, the app asks the user to confirm with Apple once more, then revokes the Apple tokens through the developer's server, which keeps nothing. If revoking fails, the account is still deleted, and the app explains how to stop using Sign in with Apple in Settings.

Push notifications
To test, open 自分 (You) > 通知 (Notifications) and tap "テスト通知を送る" (Send test). The text is fixed: this server sends through the developer's relay, which gets no message text.

Networking
NSAllowsArbitraryLoads is set because each organization types in its own server URL, and servers on a local network may not use TLS. Production servers use HTTPS.

Background audio
The "audio" background mode is for recording, not playback. In a conversation, + > "録音して文字起こし" (Record and transcribe) > "録音を開始" (Start recording) records a meeting and turns the speech into text on the device. Recording goes on when the screen locks or on the Home Screen. The attached screen recording shows this on an iPhone.

AI features
Ask AI, summaries and meeting minutes are optional. The server administrator turns them on with the organization's own API key. They are on for the review server, with a small usage limit. In 検索 (Search), type a question such as "GPU サーバの決まりは？" and tap "AI に聞く" (Ask AI). The AI minutes are in the thread of the "録音" (recording) post in #研究ミーティング.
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
- **Background audio（ガイドライン 2.5.4、1.1.0 の審査 2026-12-07）**：`UIBackgroundModes` の `audio` は録音のため（M209 の「録音して
  文字起こし」、画面のロック・ホーム画面でも続ける。RECORDING.md §5.3）。審査は再生しか試さず「バックグラウンドで音が出ない」と
  指摘したので、メモの「Background audio」の段と、実機（iPhone）の画面収録を添付に置く（`review.attachments`、ファイルは
  リポジトリの外の `~/Downloads/Taylis-store-screens/review/background-recording-iphone.mov`：録音を始め → ホーム画面で話し →
  戻って終えると、その間の話が文字になっている）。録音の画面や手順を変えたら撮り直す。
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
