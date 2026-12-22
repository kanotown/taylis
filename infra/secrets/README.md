# infra/secrets

秘密ファイルの置き場。この README 以外は `.gitignore` で除外され、コミットされない。

| ファイル | 用途 | 参照する設定 |
| --- | --- | --- |
| `AuthKey_<KEYID>.p8` | APNs 認証キー (Apple Developer の Keys で発行。再ダウンロード不可) | `PUSH_APNS_KEY_PATH` (compose で `/run/secrets/apns_key.p8` にマウント) |
| `anthropic_api_key` | Anthropic の API キー (1 行。M65 の AI 機能、docs/AI.md)。無ければ AI は「使えない」と表示されるだけ | `AI_API_KEY_FILE` (既定 `/run/secrets/anthropic_api_key`。compose が `infra/.env` の `ANTHROPIC_API_KEY_FILE` のファイルをマウント) |
| `openai_api_key` | OpenAI の API キー (1 行。docs/AI.md §12)。モデルが OpenAI のボット用。無ければそのボットが「使えない」になるだけ | `AI_OPENAI_API_KEY_FILE` (既定 `/run/secrets/openai_api_key`。compose が `infra/.env` の `OPENAI_API_KEY_FILE` のファイルをマウント) |
| `openalex_api_key` | 任意。OpenAlex の無料の API キー (1 行。M196 の論文のピックアップ、docs/AI.md §15.4)。無くても使える (1 日の上限が鍵なしより小さいだけ) | `PAPERS_OPENALEX_API_KEY_FILE` (既定 `/run/secrets/openalex_api_key`。compose が `infra/.env` の `OPENALEX_API_KEY_FILE` のファイルをマウント。権限 `644`) |
| `ncbi_api_key` | 任意。NCBI (PubMed) の API キー (1 行。docs/AI.md §15.4)。無ければ毎秒 3 回まで、あれば 10 回まで | `PAPERS_NCBI_API_KEY_FILE` (既定 `/run/secrets/ncbi_api_key`。compose が `infra/.env` の `NCBI_API_KEY_FILE` のファイルをマウント。権限 `644`) |
| `livekit_api_secret` | LiveKit の API シークレット (1 行。32 バイト以上の乱数。`openssl rand -base64 48`。M130 のアプリ内通話、docs/CALLS.md §7.4・§8.6)。サーバで通話を使うときだけ | `LIVEKIT_API_SECRET_FILE` (`docker-compose.livekit.yml` が `/run/secrets/livekit_api_secret` にマウント。権限 `644`) |
| `livekit.env` | deploy.sh が `livekit_api_secret` と `.env` の `LIVEKIT_API_KEY` から作る (`LIVEKIT_KEYS=<key>: <secret>`、権限 `600`)。手で書かない | LiveKit のコンテナの `env_file` (LiveKit は他人が読める鍵ファイルを拒むため) |
| `attendance/<名前>` | 在室状況の送信 Webhook の署名の鍵 (M140、docs/PRESENCE.md §5.3)。連携の「鍵の名前」と同じファイル名で 1 行 (16 バイト以上。`openssl rand -hex 32`)。権限 `644`、フォルダは `755` (deploy.sh が作る) | `ATTENDANCE_WEBHOOK_SECRETS_DIR` (既定 `/run/secrets/attendance`。compose がフォルダを読み取り専用でマウント) |
| `actions/<名前>` | 操作ボタンの中継への要求の署名の鍵 (M143、docs/ACTIONS.md §5)。ボタンの「署名の鍵のファイル名」と同じファイル名で 1 行 (16 バイト以上。`openssl rand -hex 32`)。中継にも同じ値を渡す。権限 `644`、フォルダは `755` (deploy.sh が作る) | `ACTION_SECRETS_DIR` (既定 `/run/secrets/actions`。compose がフォルダを読み取り専用でマウント) |
| `apple-siwa/AuthKey_<KEYID>.p8` | Sign in with Apple の鍵 (M218、docs/PUSH_RELAY.md §6)。Apple Developer の Keys で「Sign in with Apple」を有効にして作る (APNs の鍵とは別。再ダウンロード不可)。アプリを配っている開発者の中継だけが置く。権限 `644`、フォルダは `755` (deploy.sh が作る) | `APPLE_SIWA_KEY_FILE` (空なら `/run/secrets/apple-siwa/AuthKey_<APPLE_SIWA_KEY_ID>.p8`。compose がフォルダを読み取り専用でマウント)。`APPLE_REVOKE_SERVE=true`・`APPLE_SIWA_TEAM_ID`・`APPLE_SIWA_KEY_ID` は `infra/.env` |
| `push-relay/public_handle_keys`、`push-relay/public_tag_key`、`push-relay/public_blocked`、`push-relay/fcm_public.json` | 公開のプッシュの中継（M266、docs/PUSH_RELAY.md §4.11）。アプリを配っている開発者の中継だけが置く。作り方と交換のしかたは §4.11。権限 `644`、フォルダは `755` (deploy.sh が作る) | `PUSH_RELAY_SECRETS_DIR`、`PUSH_RELAY_PUBLIC_FCM_SERVICE_ACCOUNT_PATH` |
| `fcm_service_account.json` | FCM のサービスアカウント鍵 (Firebase コンソール → プロジェクトの設定 → サービス アカウント → 新しい秘密鍵の生成) | `PUSH_FCM_SERVICE_ACCOUNT_PATH` (compose で `/run/secrets/fcm_service_account.json` にマウント) |

- ディレクトリは `700` (deploy ユーザーだけ) にする。ファイルは `600` が基本だが、コンテナのアプリ (uid 10001) が読むもの
  (`anthropic_api_key`、`openai_api_key`) は `644` にする。ディレクトリが `700` なので、ほかの利用者からは読めない。
  `600` のままだとアプリが読めず、AI は「使えない」になる (エラーにはならない)。
- AI と論文のピックアップのキー（`anthropic_api_key`・`openai_api_key`・`openalex_api_key`・`ncbi_api_key`）は、M197 から
  管理画面（管理 →「AI」→「API キー」）でも入れられる（DB に `SECRET_KEY` から作った鍵で暗号化して保存。docs/AI.md §16）。
  ここのファイルが空でなければそちらが優先し、管理画面では変えられない。deploy.sh が作る空のファイルは「無い」と同じ。
- Key ID / Team ID / Bundle ID などの識別子は `infra/.env` (これも除外済み) に書く。docs には書かない。
- `.p8` はリポジトリ外 (パスワードマネージャ等) にも控えを置くこと。
