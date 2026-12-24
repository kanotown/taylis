# infra

デプロイと開発環境。

| ファイル | 内容 |
| --- | --- |
| `docker-compose.yml` | `db` (groonga/pgroonga: PostgreSQL 17)、`objectstore` (versitygw)、`app` (uvicorn 単一プロセス)、`caddy` (`proxy` プロファイル) |
| `docker-compose.prod.yml` | 本番用の上書き (ホストへのポート公開を打ち消す) |
| `Dockerfile` | server のイメージ (`server/Dockerfile`、uv ベース、Debian 13 trixie。2026-10-29 に bookworm から上げた：下の「server のイメージの土台」) |
| `web.Dockerfile` | Caddy + ブラウザクライアント (apps/desktop を `vite build` して `/srv/web` に置く。M12j) |
| `Caddyfile` | TLS 終端、`/api/*` と `/mcp`（AI とつなぐ MCP の入口、M195-1、docs/MCP.md）・`/oauth/*` と `/.well-known/oauth-*`（その OAuth、M195-2）を app へ、本文サイズ制限（パスごと。下の「既存の nginx の後ろで動かす」）、`/s/*`（ドライブの外部共有リンクの公開ページ、M163）は share.html、それ以外は SPA (index.html。OAuth の同意の画面 `/connect/<id>`、外部サイトの門番からのサインイン `/site-gate`（M255）も) |
| `.env.example` | 必要な環境変数の一覧 (SECRET_KEY、DATABASE_URL、S3_*、PUSH_*)。秘密の実値は置かない |
| `docker-compose.livekit.yml` | 本番のアプリ内通話 (M130): LiveKit を app の隣に足す上書き (`deploy.conf` の `EXTRA_COMPOSE_FILES`)。docs/CALLS.md §8 |
| `livekit.yaml` | 本番の LiveKit の設定 (秘密もサーバごとの値も入れない。鍵は `secrets/livekit.env`、ほかは `.env` から) |
| `livekit.dev.yaml` | 開発の LiveKit の設定 (`calls` プロファイル、`--dev` の `devkey` / `secret`、TURN なし) |
| `nginx-livekit.conf.example` | 共用の VPS の nginx で `livekit.<domain>` のシグナリングを 127.0.0.1:7880 へ渡すサイトの例 (`/twirp/` は断る) |
| `backup.sh` / `restore.sh` / `restore-rehearsal.sh` | 毎日のバックアップ (変わらないオブジェクトはハードリンクで SHA-256 も引き継ぐ、M164)・復元・同じサーバの中での復元のリハーサル (下の「デプロイ手順」) |
| `offsite-backup.sh` / `offsite.conf.example` | サーバの外へのバックアップ (restic、M164)。送り先は `offsite.conf` (git に入れない) に書く (下の「サーバの外へのバックアップ」) |
| `site-gate/` | 外部サイトの門番（M255）：Taylis の外の静的なサイトの前に置く PHP 1 ファイルと `.htaccess`。置き方は `site-gate/README.md`、設計は docs/SITE_GATE.md |
| `rotate-secrets.sh` | `SECRET_KEY`・DB パスワード・S3 の秘密の値を新しくする (下の「秘密の値の交換」) |
| `offsite-rehearsal.sh` | 別の機械で、サーバの外のリポジトリから使い捨ての compose に戻して件数を比べるリハーサル (M164) |

## 使い方

```
cp .env.example .env            # 値を埋める (SECRET_KEY, POSTGRES_PASSWORD, S3_SECRET_KEY)
docker compose up -d db objectstore          # 開発: DB とオブジェクトストレージだけ起動し、app はローカルで動かす
docker compose up -d --build app             # app もコンテナで動かす (起動時に alembic upgrade head)
curl http://127.0.0.1:8000/readyz            # {"status":"ok","checks":{"db":"ok","objectstore":"ok"}}

# 本番相当: ポートを公開せず Caddy だけを外に出す
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile proxy up -d --build
```

`docker-compose.yml` は開発向けに PostgreSQL と app を localhost に公開する。`docker-compose.prod.yml` で
それを打ち消し、`proxy` プロファイルの Caddy が TLS 終端と `/api/*` の中継を行う。

ブラウザクライアント (M12j): `caddy` サービスのイメージは `web.Dockerfile` でリポジトリ全体をコンテキストに
ビルドし (`.dockerignore` で apps/desktop と Caddyfile だけを送る)、Desktop と同じ React バンドルを
`https://<CHAT_DOMAIN>/` で配信する。`/m/<id>` や `/invite/<token>` もこの SPA が受ける。フロントを変えたら
`docker compose ... --profile proxy up -d --build caddy`。開発中は `apps/desktop` で `npm run dev` すると
Vite が `/api` を `http://127.0.0.1:8000` (環境変数 `CHIKUWA_API` で変更可) に中継するので、
http://localhost:1420/ をブラウザで開けば同じ cookie セッションで動く。

## オブジェクトストレージ (versitygw)

MinIO のコミュニティ版が終了したため (2026-04 にリポジトリ archive、公式イメージ削除)、S3 互換ストアには
[versitygw](https://github.com/versity/versitygw) (Apache-2.0) の posix バックエンドを使う。
S3 API を通常のディレクトリの上に載せるだけで、バケットはディレクトリ、オブジェクトはファイル
(`/data/<bucket>/<key>`) になる。

compose での構成 (M1 で作成。2026-09-26 に v1.8.0 で S3 API の動作を確認済み):

```yaml
objectstore:
  image: versity/versitygw:v1.8.0
  command: ["posix", "/data"]
  environment:
    ROOT_ACCESS_KEY_ID: ${S3_ACCESS_KEY}
    ROOT_SECRET_ACCESS_KEY: ${S3_SECRET_KEY}
    VGW_REGION: us-east-1
  volumes:
    - objectstore-data:/data
  # ポートは公開しない。app からは http://objectstore:7070 (path-style)
```

app 側の設定: `S3_ENDPOINT=http://objectstore:7070`、`S3_BUCKET=chikuwa`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、
`S3_REGION=us-east-1`、path-style アドレッシング。バケットはアプリ起動時に `BlobStore.ensure_bucket()` で
作る (CreateBucket は既存バケットに対して `409 BucketAlreadyExists` を返すので、これを成功扱いにする)。

注意点:

- posix バックエンドはオブジェクトのメタデータ (ETag、Content-Type) を拡張属性 (xattr) に保存する。
  Docker の named volume (VM 内の ext4) は xattr に対応している。macOS のバインドマウントは非対応の
  場合があるので、開発でも named volume を使う。本番の Linux (ext4 / xfs) は問題ない。
- アプリはメタデータを PostgreSQL に持ち、ストレージ側の xattr に依存しない。xattr が失われても
  ダウンロードは動く。
- WebUI (`--webui`) と admin API (`--admin-port`) は使わない。
- データディレクトリ直下の `.vgwlocks/` とバケット内の `.sgwtmp/` は versitygw の内部作業用ディレクトリ。バックアップに含めても害はないが、復元後に空でよい。

## 文書のプレビュー (converter、M108)

PDF と Office の文書の 1 ページ目のサムネイルと全ページのビューア ([docs/PREVIEWS.md](../docs/PREVIEWS.md))。Office を PDF に
するのは `converter` サービス ([Gotenberg](https://gotenberg.dev/) 8 の LibreOffice だけのイメージ、MIT。中の LibreOffice は
MPL-2.0)。PDF の 1 ページ目とページ数は app が pypdfium2 で作るので、converter が無くても PDF のプレビューはできる。

- **起動**: `docker-compose.yml` に入っているので、開発の `docker compose up -d`、本番の `deploy.sh` (と `docker-compose.prod.yml`
  / `.release.yml` / `.behind-proxy.yml` の組み合わせ) のどれでも一緒に起動する。deploy.sh はイメージを先に pull する。
  既存のサーバでは、このリリースの最初のデプロイで約 440 MB のダウンロードが 1 回増える。
- **設定**: app には `PREVIEW_CONVERTER_URL=http://converter:3000` が既定で入る。`infra/.env` に `PREVIEW_CONVERTER_URL=` (空) と
  書くと Office のプレビューを作らない (PDF は作る)。`PREVIEWS_ENABLED=false` なら一切作らない。入力の上限は
  `PREVIEW_MAX_INPUT_BYTES` (既定 50 MB)。
- **閉じ込め**: converter は `converter` ネットワーク (`internal: true`) だけにつながり、ホストにもインターネットにも出られない
  (ポートの公開も無い)。app だけがこのネットワークにも入る。外部取得と webhook は無効、1 回 90 秒・55 MB・待ち行列 4・
  メモリ 1 GB・CPU 1 (SECURITY.md §4「文書のプレビュー」)。外に出られないことの確認:
  `docker compose exec converter curl -m 5 https://example.com` が名前解決できずに失敗する。
- **資源**: イメージは展開後 1.5 GB。メモリは待機中 100 MB ほど (LibreOffice は 10 分使わなければ止まり、次の変換で
  起動する)、変換中は文書によって増える (上限 1 GB)。app のイメージは pypdfium2 で約 30 MB 増える。小さな文書なら
  変換と描画で 1 件 1 秒未満。
- **古いファイル**: `generate-previews` (下の運用コマンド) で作る。
- **状態の場所**: converter は状態を持たない (バックアップ不要)。プレビューの PDF と WebP は versitygw の
  `attachments/{id}.preview.*` に入り、いつものバックアップに含まれる (`verify-attachments` も見る)。失ったときは、その行の
  `preview_status` を `none` に戻してから `generate-previews` で作り直せる。

## 意味検索（M204）

語が一致しなくても意味の近いメッセージを探す（[docs/SEMANTIC_SEARCH.md](../docs/SEMANTIC_SEARCH.md)）。文をベクトルにする小さな
モデル（`cl-nagoya/ruri-v3-30m`、Apache-2.0）を app の中で CPU で動かし、外の API は使わない。**既定はオフ**。

- **設定**（`infra/.env`）：

  | 変数 | 内容 | 既定 |
  | --- | --- | --- |
  | `SEMANTIC_SEARCH_ENABLED` | `true` でオン。オフのサーバはモデルを取らず、読み込まない | `false` |
  | `SEMANTIC_MODEL` | モデル（`server/app/modules/semantic/catalog.py` の id。ほかに `intfloat/multilingual-e5-small`）。替えると全部のメッセージを埋め込み直す | `cl-nagoya/ruri-v3-30m` |
  | `SEMANTIC_MODEL_DIR` | モデルのファイルの置き場所（compose ではボリューム `models-data`） | `/data/models` |
  | `SEMANTIC_THREADS` | モデルが使う CPU のスレッドの数（1〜64） | `2` |

- **オンにする**：`infra/.env` に `SEMANTIC_SEARCH_ENABLED=true` を足して app を作り直す（`docker compose ... up -d app`）。最初の
  起動で、決めた版のモデル（ONNX 147 MB と tokenizer 7 MB）を Hugging Face から 1 回だけ取り、大きさと SHA-256 を確かめて
  `/data/models/cl-nagoya--ruri-v3-30m/` に置く。そのあと、新しいメッセージを先に、既存のメッセージを新しい順に埋め込む（ログに
  `semantic search ready` と、終わると `the backlog is done`）。進み具合は `GET /api/v1/search/semantic/status`（管理者には
  `indexed` / `total`）。
- **ネットに出られないサーバ**：ほかの機械で `python -m app.cli semantic-fetch-model --dir <フォルダ>` を流し、できた
  `cl-nagoya--ruri-v3-30m/` をサーバのボリュームに写す（`docker compose cp`）。起動時に同じ確かめをする。取れないあいだは
  10 分ごとにやり直し、意味検索だけが「準備中」（`503 semantic_search_not_ready`）になる。
- **資源**：app のメモリが 0.6〜0.8 GB 増える（モデル 0.4 GB、tokenizer 0.16 GB、ベクトルは 10 万件で 30 MB ほど）。CPU は
  `SEMANTIC_THREADS` まで。1 件の埋め込みは手元の Mac（2 スレッド）で約 1.2 ms。メモリに余裕の無いサーバではオンにしない。
- **状態の場所**：ベクトルは PostgreSQL の `message_embeddings`（いつものバックアップに入る）。モデルのボリュームはバックアップ
  不要（消えたら次の起動で取り直す）。オフに戻すと、表は残ったまま使われない（オンに戻せば続きから）。

## アプリ内通話 (LiveKit、M130)

音声・ビデオ通話の SFU ([LiveKit](https://livekit.io/)、Apache-2.0)。設計・ポート・本番の準備は
[docs/CALLS.md](../docs/CALLS.md) §8、手元で試す手順は [docs/DEVELOPMENT.md](../docs/DEVELOPMENT.md) §4。

- **開発**: `docker compose --profile calls up -d` と `.env` の `LIVEKIT_*` の 4 行 (`.env.example`)。無ければ通話はオフ。
- **本番**: `docker-compose.livekit.yml` を足し、`secrets/livekit_api_secret` (32 バイト以上、足りなければ通話はオフ) を置く。
  `deploy.sh` がそこから LiveKit 用の `secrets/livekit.env` (`LIVEKIT_KEYS`、mode 600) を書く。7880 は 127.0.0.1 だけに開け、
  外からの `/api/v1/livekit/webhook` は Caddy が 404 を返す。共用の VPS の変更 (DNS・ファイアウォール・nginx・certbot) は
  CALLS.md §8.6。
- **状態**: LiveKit は状態を持たない (バックアップ不要。通話の記録は PostgreSQL の `calls`・`call_participants`)。

## 方針

- 本番では PostgreSQL / versitygw のポートをホストに公開しない。開発では `localhost` に限定して公開する。
- 状態は PostgreSQL と versitygw のデータディレクトリの 2 か所だけ。バックアップは `pg_dump` と
  ディレクトリのファイルコピー (`restic` または `rsync -aX`)。復元手順と復元リハーサルは M10 で追加する
  ([docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md) §8)。
- 単一プロセス構成の理由と拡張経路は同 §7 / §10。

## APNs の準備 (M5 までに)

1. **App ID の登録**: Apple Developer → Account → Certificates, Identifiers & Profiles → Identifiers → 「+」→
   App IDs → App。Bundle ID は Explicit (例: `jp.example.chikuwachat`) にし、Capabilities で
   Push Notifications にチェックして Register。
2. **認証キーの発行**: 同じ画面の Keys → 「+」→ Key Name を入力 → Apple Push Notifications service (APNs) に
   チェック → Configure は既定 (Environment: Sandbox & Production、Key Restriction: Team Scoped) のまま →
   Continue → Register → Download。
   - `.p8` は **一度しかダウンロードできない** (Apple 側に保存されない)。失くしたら Revoke して作り直す。
   - Key ID (10 桁) を控える。キーはチームで 2 本まで。有効期限は無いが Revoke できる。
   - 1 本のキーで同じチームの全アプリ、sandbox / production の両方に使える。
3. **Team ID**: Account → Membership details に表示される 10 桁の英数字。
4. **保管**: `infra/secrets/AuthKey_<KEYID>.p8` に置く (`.gitignore` の `*.p8` で除外済み。コミット禁止)。
   compose で `/run/secrets/apns_key.p8` にマウントし、`.env` に次を設定する。

   ```
   PUSH_APNS_ENABLED=true
   PUSH_APNS_KEY_PATH=/run/secrets/apns_key.p8
   PUSH_APNS_KEY_ID=<Key ID>
   PUSH_APNS_TEAM_ID=<Team ID>
   PUSH_APNS_BUNDLE_ID=<Bundle ID>
   ```

5. **Xcode 側**: プロジェクトの Signing & Capabilities で Team を選び、「+ Capability」→ Push Notifications を
   追加する (`aps-environment` エンティトルメントが付く)。Xcode から実機にインストールするビルドは
   `aps-environment = development` になるので、端末登録は `push_environment = "sandbox"` で行う。
   実機は Xcode の自動署名で接続時にチームへ登録される。
6. **鍵の疎通確認 (任意、アプリが無くてもできる)**: ダミーのデバイストークンで sandbox に送り、
   `400 BadDeviceToken` が返れば鍵・Key ID・Team ID は正しい。`403 InvalidProviderToken` なら設定ミス。

### FCM (Android) の準備 (M7)

Android のプッシュは Firebase Cloud Messaging を使う (CLAUDE.md)。サーバは FCM HTTP v1 API をサービスアカウントで叩き、
アプリは Firebase SDK でトークンを取得する。どちらも Firebase プロジェクトが必要。

1. **Firebase プロジェクト**: https://console.firebase.google.com で「プロジェクトを追加」(Google アナリティクスは不要)。
2. **Android アプリの登録**: プロジェクトの概要 → Android アイコン → パッケージ名 `jp.chikuwachat.android` を入力 → 登録 →
   `google-services.json` をダウンロードし `apps/android/app/google-services.json` に置く (`.gitignore` 済み)。
   このファイルがあるときだけ Gradle が Google services プラグインを適用する。無くてもビルドは通り、
   プッシュ登録がスキップされるだけ。
3. **サービスアカウント鍵**: プロジェクトの設定 → サービス アカウント → 「新しい秘密鍵の生成」→ JSON を
   `infra/secrets/fcm_service_account.json` に置く (権限 `600`。`*service-account*.json` と `infra/secrets/*` は除外済み)。
   Cloud Messaging API (V1) が有効になっていることを確認する (既定で有効)。
   本番に後から足すときの注意 (2026-10-04 に taylis で踏んだ): 鍵が無いまま `compose up` していたサーバでは、Docker が
   bind mount の元として `secrets/fcm_service_account.json` という**空のディレクトリ**を作っている。`rmdir` してから
   置く。コンテナは uid 10001 で動くので、置いた鍵の持ち主と権限は APNs の `.p8` にそろえる
   (`chown --reference=secrets/<p8> …` / `chmod --reference=…`)。`exec -T app head -c 1 /run/secrets/fcm_service_account.json`
   で読めることを確かめる。
4. **`.env`**:

   ```
   FCM_SERVICE_ACCOUNT_FILE=./secrets/fcm_service_account.json
   PUSH_FCM_ENABLED=true
   PUSH_FCM_SERVICE_ACCOUNT_PATH=/run/secrets/fcm_service_account.json
   ```

   `compose up -d --build app` で反映。サーバは起動時に JSON から `project_id` / `client_email` / `private_key` を読み、
   JWT bearer grant で 1 時間有効のアクセストークンを取得して送信する (追加ライブラリは不要、PyJWT の RS256)。
5. **確認**: Play services 入りのエミュレータ (Pixel_9 など "Google Play" イメージ) か実機でログインすると、
   端末が `push_provider = fcm` で登録される (`GET /api/v1/auth/sessions` の device で確認)。
   `uv run python -m app.cli push-test --user <name> --body "hello"` でテスト通知を送る。
   無効なトークンは FCM の `UNREGISTERED` 応答で `push_token = NULL` になる。

   ```bash
   uv run --with 'pyjwt[crypto]' --with 'httpx[http2]' python - <<'EOF'
   import time, jwt, httpx
   KEY_PATH = "infra/secrets/AuthKey_XXXXXXXXXX.p8"; KEY_ID = "XXXXXXXXXX"; TEAM_ID = "YYYYYYYYYY"; BUNDLE_ID = "jp.example.chikuwachat"
   token = jwt.encode({"iss": TEAM_ID, "iat": int(time.time())}, open(KEY_PATH).read(), algorithm="ES256", headers={"kid": KEY_ID})
   with httpx.Client(http2=True, timeout=20) as c:
       r = c.post("https://api.sandbox.push.apple.com/3/device/" + "00" * 32,
                  headers={"authorization": f"bearer {token}", "apns-topic": BUNDLE_ID, "apns-push-type": "alert"},
                  json={"aps": {"alert": "test"}})
   print(r.status_code, r.text)
   EOF
   ```

## デプロイ手順 (M10)

手動で出す手順。GitHub のタグから自動で出すなら次の「自動デプロイ」を使う (最初の準備だけこの章と共通)。

前提: Linux サーバ 1 台 (2 vCPU / 4 GB 以上)、Docker Engine + compose plugin、DNS が `CHAT_DOMAIN` を向いている、
80 / 443 が開いている。すべてのデータは PostgreSQL のボリュームと versitygw のボリュームにある。

1. **取得と設定**

   ```sh
   git clone <repo> /srv/chikuwachat && cd /srv/chikuwachat/infra
   cp .env.example .env && chmod 600 .env
   # SECRET_KEY (32 文字以上)、POSTGRES_PASSWORD、S3_SECRET_KEY、CHAT_DOMAIN、必要なら PUSH_* を埋める
   mkdir -p secrets && chmod 700 secrets     # APNs の .p8 / FCM のサービスアカウントを置く
   ```

2. **起動** (ポートは Caddy だけ。DB / app / versitygw はホストに出さない)

   ```sh
   docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile proxy up -d --build
   docker compose -f docker-compose.yml -f docker-compose.prod.yml exec app python -m app.cli create-admin --username admin
   ```

   起動時に `alembic upgrade head` が走り、`/readyz` が `db` / `schema` / `objectstore` / `outbox_pending` を返す。
   `curl https://<CHAT_DOMAIN>/healthz` で疎通を確認する。

3. **クライアント**: Desktop / iOS / Android のログイン画面で `https://<CHAT_DOMAIN>` を指定する。ブラウザは
   `https://<CHAT_DOMAIN>/` を開くだけでよい。ユーザーは `create-user` (仮パスワード)、管理者 API、
   または管理画面の招待リンク (M12h) で作る。

   1 つのデプロイが 1 つのワークスペースになる。ワークスペース名は `.env` の `WORKSPACE_NAME` (空なら
   Taylis) で、クライアントの切り替え一覧と検索欄に出る。チームを分けたいときは、この手順でもう 1 つ
   デプロイし、各クライアントの「ワークスペースを追加」から登録する (docs/WORKSPACES.md)。

4. **バックアップ** (毎日。`infra/backup.sh` は `pg_dump -Fc` の後にオブジェクトストアのファイルを写す)

   ```sh
   # crontab (root)
   30 3 * * * CHIKUWA_PROD=1 /srv/chikuwachat/infra/backup.sh /srv/backups >> /var/log/chikuwachat-backup.log 2>&1
   ```

   `/srv/backups/<UTC 時刻>/{db.dump,counts.txt,objects/,objects.sha256,objects.list,SHA256SUMS}` ができる。世代は 14 個保持
   (デプロイ直前のバックアップも 1 世代に数える)。`objects/` は増分で、前回から変わっていないファイル (大きさ・更新日時・inode が
   前回の `objects.list` と同じもの) は前回のバックアップへのハードリンクになり、SHA-256 も前回の `objects.sha256` から引き継ぐ
   (M164、docs/DRIVE.md §16.2)。写して SHA-256 を取るのは新しい・変わったファイルだけなので、ドライブが 100 GB あっても変わらない
   夜はオブジェクトの一覧とハードリンクだけで済み、14 世代で 100 GB と各日の増えた分になる。`BACKUP_VERIFY=1` を付けると全部を
   読み直して引き継いだ SHA-256 と比べる (週 1 回など)。`counts.txt` は件数 (人・メッセージ・添付・ドライブ) で、別の機械での
   復元と比べるもの (以前の `objects.tgz` 形式は毎回全体を写していた。`restore.sh` はどちらの形式も戻せる)。バックアップの
   置き場所は 1 つのファイルシステムの中に置く。**サーバの外へは `offsite-backup.sh` (restic) で毎晩送る** (下の「サーバの外への
   バックアップ」。ドライブを使うなら必須)。`.env` と `secrets/` は別経路で保管する (`OFFSITE_INCLUDE_SECRETS=1` なら restic の
   暗号化の中に入れられる)。

   管理画面で入れた API キー（M197、docs/AI.md §16）は DB の `provider_keys` に暗号文で入る。読めるのは同じ `SECRET_KEY`
   （`.env`）のサーバだけなので、DB を戻すときは `.env` も一緒に戻す（違えば管理画面に「読めません。入れ直してください」と出て、
   入れ直すまで AI は使えない。ほかには影響しない）。

5. **復元** (`infra/restore.sh <backup dir>`: DB → バケット → app 起動 → `verify-attachments`)

   ```sh
   CHIKUWA_PROD=1 ./restore.sh /srv/backups/20260926T033000Z
   ```

   対象プロジェクトの DB とオブジェクトを **置き換える**。復元後に `verify-attachments` が欠損 blob を報告する
   (DB にあってバイト列が無い添付。バックアップ順序の都合で 0 件のはず)。

6. **復元リハーサル** (`infra/restore-rehearsal.sh`): 稼働中のスタックからバックアップを取り、別の compose
   プロジェクト (`chikuwa-rehearsal`、ポート非公開) に復元して users / messages / attachments の件数を比較し、
   片付ける。四半期に一度は実行する。2026-09-26 に開発スタックで成功を確認。同じディスクにもう 1 組を作るので、
   ドライブが大きくなったら、サーバの外のリポジトリから別の機械で戻す `offsite-rehearsal.sh` (下の「サーバの外へのバックアップ」)
   に替える。

7. **更新**

   ```sh
   git pull && docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile proxy up -d --build app
   ```

   マイグレーションは起動時に自動適用される。後方互換のない変更はリリースノートに書く。
   更新前にバックアップを取る。

8. **運用コマンド** (`docker compose ... exec app python -m app.cli ...`)

   | コマンド | 用途 |
   | --- | --- |
   | `create-admin` / `create-user` | アカウント作成 (仮パスワード表示は一度だけ) |
   | `push-test --user <name>` | プッシュ疎通 |
   | `verify-attachments` | 添付のバイト列欠損を報告 |
   | `probe-videos [--limit 1000]` | M79 より前 (または ffmpeg の無いサーバ) の動画の縦横・長さ・ポスターを埋める。1 本ずつ確定するので途中で止めても再開でき、何度流しても同じ。「more videos are left」と出たらもう一度流す。メッセージに付いた動画はそのメッセージを差分で端末に届け直す |
   | `drive-photos [--limit 500] [--dry-run] [--rebuild]` | AL1 (docs/ALBUMS.md §14・§18) より前のドライブの写真・動画の撮影日時・位置情報の印と、画像の表示サイズ (2048 px の WebP) を作る。今のバージョンだけ、1 件ずつ確定するので何度流してもよい。まず `--dry-run` で数を見て、夜に `--limit 500` ずつ。「more are left」と出たらもう一度流す。`--rebuild` は復元で表示サイズを失った画像も作り直す。AL5 (§19) からは HEIC / HEIF も読み、サムネイルもここで作る (ffmpeg が要る。無ければ「video(s) / HEIC left」) |
   | `rebuild-thumbnails [--limit 1000] [--after <id>] [--dry-run]` | 2026-11-14 より前に作った、透明な画像のサムネイルを作り直す (docs/PREVIEWS.md §17。前は透明な所が黒やノイズになっていた)。PNG・WebP・GIF のうちサムネイルがまだ JPEG のものだけ元を読み、透明があれば WebP にする。行は変えない。何度流してもよい。「run it again with --after <id>」と出たらその通りに続ける |
   | `generate-previews [--limit 200] [--retry-failed]` | M108 より前 (またはプレビューが切れていた間) の PDF と Office の文書のプレビューを作る (docs/PREVIEWS.md §6)。1 件ずつ確定するので途中で止めても再開でき、何度流しても同じ。「more files are left」と出たらもう一度流す。`--retry-failed` は失敗したものもやり直す。一時的に失敗したものはサーバが後で再試行する。メッセージに付いたファイルはそのメッセージを差分で端末に届け直す |
   | `generate-previews --drive [--limit 500] [--chat-wait-seconds 600]` | ドライブのファイル (今の版) のうち、プレビューの無い PDF と Office (Nextcloud から移したもの) のプレビューを作る (M164)。各ファイルの前に、チャットの添付がプレビューを待っていれば先に通す |
   | `import-nextcloud …` | Nextcloud のファイルをドライブへ移す (M164、下の「Nextcloud からの移行」)。`--list-shares`・`--dry-run`・`--limit-bytes` |
   | `drive-usage --verify / --rebuild` | ドライブの場所ごとの使用量と件数を版と項目から数え直して比べる (M162) |
   | `drive-index [--limit 500] [--retry-failed] [--chat-wait-seconds 600]` | ドライブのファイル (今の版) の中の文字を検索の索引に入れる (docs/DRIVE.md §29)。サーバの media loop も空いた時に同じことをするので、前からあるファイルを一晩で済ませたい・進み具合を見たいときに使う。1 件ずつ確定し、何度流しても読んでいないものだけを読む。「more files are left」ならもう一度。Word / Excel / PowerPoint (OOXML) と OpenDocument はファイルから直に読む (§29.6、プレビューを待たない・大きさの上限なし)。古い形式 (doc / xls / ppt / rtf) はプレビューの PDF から読むので、プレビューの無いもの (Nextcloud から移したもの) は先に `generate-previews --drive` (converter の上限を超えるものは待たずに飛ばす)。`--retry-failed` は失敗したものと、プレビューの失敗・大きさで飛ばしたものを読み直す。2026-10-25 の版に上げた後は一度流すと、それまでプレビューを待っていた Office のファイルが読まれる |
   | `semantic-fetch-model [--model <id>] [--dir <folder>]` | 意味検索のモデルを Hugging Face から取り、大きさと SHA-256 を確かめる（M204、上の「意味検索」）。オフのサーバでも使える（オンにする前の準備、ネットに出られないサーバへ写すフォルダ作り）。置いてあって正しいファイルは取り直さない |
   | `anonymize-user --username <name>` | 退会: 氏名・メール・資格情報・端末を消し、履歴は「退会したユーザー」名義で残す |
   | `export-channel --channel <name|id> --out <file.jsonl>` | チャンネルの履歴を JSONL で書き出す (添付はメタデータのみ) |

   管理操作は `audit_logs` に記録される (誰が・いつ・何に・何を)。保持期間ジョブが失効セッション (30 日)、
   無効化された端末 (90 日)、処理済み outbox (7 日)、push_deliveries (7 日)、期限切れの未添付アップロード (24 時間)
   を削除する。

9. **ログ**: JSON 行 (`LOG_JSON=true`) を `docker compose logs app` か journald で集める。トークン・パスワード・
   本文は出さない。`DEBUG=true` は本番では無視される。

## server のイメージの土台 (AL5、2026-10-29)

`server/Dockerfile` の土台は `ghcr.io/astral-sh/uv:python3.13-trixie-slim` (Debian 13)。それまでは `python3.13-bookworm-slim`
(Debian 12)。理由は ffmpeg：bookworm の 5.1 は HEIC を読めず、trixie の 7.1.5 で Mac・Android から来た HEIC にサムネイルと表示
サイズが付く (docs/ALBUMS.md §19)。Python は同じ 3.13、apt で入れるのは今までどおり `ffmpeg` だけ。

- **大きさ**：展開後 1.39 GB → 1.40 GB、取得する量 343 MB → 348 MB。ただし土台が変わるので、上げた最初のデプロイでは前の
  イメージの層を使い回せず、app のイメージを丸ごと (約 350 MB) 取り直す。ディスクは古いイメージを消すまで一時的にその分増える。
- **サーバの OS は変えなくてよい** (Debian 12 の VPS のままでよい。変わるのはコンテナの中だけ)。DB・objectstore・converter・
  web のイメージも変わらない。移行 (alembic) は無い。
- **上げた後**：前からドライブにある HEIC は `drive-photos --dry-run` で数を見て、`drive-photos --limit 500` を夜に流す (HEIC は
  12 Mpx で 1 枚 0.5 秒ほど、ffmpeg 2 スレッド)。投稿の添付 (DM など、ドライブに無いもの) の古い HEIC は読み直さない。
- **戻す**：前のリリースのイメージに戻せばよい (データの形は変わらない。trixie で作ったサムネイル・表示サイズはそのまま使える)。

## 自動デプロイ (GitHub Actions → VPS)

`v1.2.3` の形のタグを push すると、本番の VPS まで自動で出る (`.github/workflows/release.yml`)。

```
git tag v1.2.3 → git push origin v1.2.3
  1. checks   サーバのテスト (lint / 型 / pytest / OpenAPI) と Web クライアント (型 / テスト / ビルド)
  2. images   サーバと Web (Caddy + ブラウザ版) のイメージを作り GHCR (非公開) に push
              ghcr.io/<owner>/chikuwachat-server:v1.2.3 / chikuwachat-web:v1.2.3
  3. deploy   VPS に SSH (強制コマンド chikuwa-deploy だけ実行できる鍵)
              upload: このリリースの infra ファイル (compose / Caddyfile / スクリプト) を置き換える
              deploy: infra/deploy.sh → バックアップ → イメージ取得 → 入れ替え → /readyz を確認
                      起動しなければ直前のリリースに戻して失敗で終わる
  (デスクトップ版のインストーラは Actions → desktop → Run workflow で必要なときだけ作る。未署名)
  deploy が成功したら、GHCR のイメージは新しい 3 リリース分だけ残す (Packages の無料枠)
```

- DB のマイグレーションはアプリの起動時に走る。その直前に `backup.sh` のバックアップを必ず取る
  (`deploy.conf` の `BACKUP_ROOT`)。
- 秘密情報 (`.env`、`secrets/`) は VPS にだけ置き、GitHub には置かない。GitHub に置くのは SSH の
  接続情報だけで、レジストリの認証にはそのワークフロー実行中だけ有効なトークンを使う
  (サーバの `~/.docker/config.json` にも残さない)。
- 切り替え中は数秒 API が止まる。クライアントは自動で再接続する。

### 初回だけの準備

上から順に行う。例ではホスト名を `chat.example.com`、GitHub のアカウントを `<owner>` (フォークならその持ち主) とする。

**1. VPS**

- OS は **Debian** (12 または 13)。メモリは 2 GB 以上 (4 GB あると余裕がある。2 GB なら初期設定で
  スワップを足す)。申し込み時に SSH キーを登録しておくと root に鍵でログインできる。
- プロバイダのファイアウォール (VPS パネルのパケットフィルターなど) を ON にして、次を許可する:

  | 用途 | プロトコル / ポート |
  | --- | --- |
  | SSH (手元と GitHub Actions から) | TCP 22 |
  | Web (Caddy。証明書の取得にも使う) | TCP 80、TCP 443 |
  | HTTP/3 (無くても動く) | UDP 443 |

  GitHub Actions の接続元 IP は固定できないので、SSH は送信元を絞らない (鍵と強制コマンドで守る)。
- サーバの IPv4 アドレスを VPS パネルで確認しておく。

**2. ドメイン (DNS)**

- ドメインの DNS を管理しているところ (レジストラやネームサーバの管理画面の「DNS レコード設定」など) で
  **A レコード**を足す:
  ホスト名 `chat`、種別 A、内容 = VPS の IPv4 アドレス。IPv6 でも使うなら AAAA も。
- Cloudflare で管理している場合はプロキシをオフ (DNS only、灰色の雲) にする。Caddy が自分で証明書を取り、
  WebSocket と 100 MB のアップロードをそのまま通すため。
- 反映の確認: `dig +short chat.example.com` が VPS の IP を返す。TLS 証明書は最初のデプロイで Caddy が
  自動で取る (80 / 443 が開いていること)。

**3. VPS の初期設定 (`infra/vps-bootstrap.sh`)**

手元 (リポジトリ) でデプロイ用の鍵を作り、ファイルを送る:

```sh
ssh-keygen -t ed25519 -N "" -C chikuwa-deploy -f chikuwa-deploy
scp infra/vps-bootstrap.sh infra/deploy-ssh.sh infra/.env.example infra/deploy.conf.example \
    chikuwa-deploy.pub root@<VPS の IP>:/tmp/
```

VPS に root でログインして実行する (何度実行しても既存の `.env` と `deploy.conf` は上書きしない):

```sh
ssh root@<VPS の IP>
bash /tmp/vps-bootstrap.sh --domain chat.example.com --workspace-name "チーム名" \
    --registry ghcr.io/<owner> --deploy-key-file /tmp/chikuwa-deploy.pub
rm /tmp/vps-bootstrap.sh /tmp/deploy-ssh.sh /tmp/.env.example /tmp/deploy.conf.example /tmp/chikuwa-deploy.pub
```

スクリプトが行うこと:

- Docker Engine と compose plugin (Docker 公式の Debian リポジトリ)、cron、メモリが少なければ 2 GB のスワップ
- `deploy` ユーザー (パスワードなし、docker グループ)、`/srv/chikuwachat/infra` と `/srv/backups`
- 強制コマンド `/usr/local/bin/chikuwa-deploy` (root の持ち物) と、デプロイ鍵の `authorized_keys` への登録
  (`command="/usr/local/bin/chikuwa-deploy",restrict`: その 2 コマンド以外とポート転送などをすべて禁止)
- `infra/.env` を作り、`SECRET_KEY`・`POSTGRES_PASSWORD`・`S3_SECRET_KEY` を新しいランダム値で埋める
  (この値はサーバにしかない。`.env` はバックアップとは別に控えておく)、`CHAT_DOMAIN` と `WORKSPACE_NAME`
- `infra/deploy.conf` (`REGISTRY`、`BACKUP_ROOT=/srv/backups`)、毎日 3:30 のバックアップ (`/etc/cron.d/chikuwachat-backup`)

最後に GitHub に入れる値 (ホスト鍵の行と指紋) を表示する。APNs / FCM を使うなら、鍵を
`/srv/chikuwachat/infra/secrets/` に置いて `.env` の `PUSH_*` を埋める (上の「APNs の準備」「FCM の準備」)。
root のパスワードログインは、鍵でログインできることを確かめてから止めるとよい。

**4. GitHub**

1. Settings → Environments → `production` を作り、Deployment branches and tags で **タグ `v*` だけ**を許可する。
2. この environment の Secrets (初期設定スクリプトの最後の表示を使う):

   | 名前 | 値 |
   | --- | --- |
   | `DEPLOY_HOST` | `chat.example.com` (DNS が反映する前なら IP) |
   | `DEPLOY_USER` | `deploy` |
   | `DEPLOY_PORT` | SSH のポートを変えた場合だけ (既定 22) |
   | `DEPLOY_KNOWN_HOSTS` | 表示された `chat.example.com ssh-ed25519 AAAA…` の行 (DEPLOY_HOST を IP にしたなら IP の行) |
   | `DEPLOY_SSH_KEY` | 手元の `chikuwa-deploy` (秘密鍵) の全文 |

   秘密鍵は `gh secret set DEPLOY_SSH_KEY --env production --repo <owner>/chikuwachat < chikuwa-deploy` でも入る。
   入れたら手元の `chikuwa-deploy` は消してよい (再発行は鍵を作り直して `authorized_keys` を差し替える)。
3. VPS が ARM の場合だけ、Variables に `DEPLOY_PLATFORMS=linux/arm64` を入れる (既定は linux/amd64)。
4. iOS のテスト (`ios.yml`) とデスクトップのインストーラ (`desktop.yml`) は手動実行だけにしている
   (Actions → Run workflow)。非公開のフォークでは macOS は 10 倍・Windows は 2 倍で Actions の分を数えるため。
   iOS のテストはコミット前に Mac で実行する。非公開のフォークでは Billing の Budgets で Actions / Packages を
   $0・Stop usage にしておくと、枠を超えても課金されず止まる。
5. すべてのジョブは GitHub のホストする runner (`ubuntu-latest` など) で動く。テスト用 PostgreSQL (PGroonga) は
   ジョブの service container。デプロイ鍵はジョブの一時フォルダ (`RUNNER_TEMP`) にだけ置き、ジョブの終わりに消す。
   deploy ジョブは、フォークではない元のリポジトリの `v*` タグでだけ動く。公開リポジトリでは、外部からの
   pull request のワークフローに承認を求める設定にする (docs/DEVELOPMENT.md「公開リポジトリの CI」)。
   本番のサーバやその上の self-hosted runner で、公開リポジトリのジョブを動かさない。

**5. 最初のリリース**

`git tag v0.1.0 && git push origin v0.1.0`。DB・オブジェクトストア・アプリ・Caddy がすべて起動し、Caddy が
TLS 証明書を取る。`https://chat.example.com/` が開いたら、VPS で最初の管理者を作る:

```sh
sudo -iu deploy   # root から deploy ユーザーへ (Debian で sudo が無ければ su - deploy)
cd /srv/chikuwachat/infra && set -a && . ./deploy.conf && set +a
CHIKUWA_SERVER_IMAGE=$REGISTRY/chikuwachat-server:$(cat .release) CHIKUWA_WEB_IMAGE=$REGISTRY/chikuwachat-web:$(cat .release) \
  docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml --profile proxy \
  exec app python -m app.cli create-admin --username admin
```

### 既存の nginx の後ろで動かす (共用サーバ)

他のサイトの nginx がすでに 80 / 443 と証明書 (certbot) を持っているサーバでは、Caddy に 80 / 443 を
渡さず、nginx の後ろで動かす (ARCHITECTURE.md D22)。

```
利用者 ──https──▶ nginx (TLS、certbot の証明書) ──http──▶ 127.0.0.1:18080 Caddy ──▶ app
                                                              (Web クライアント、本文サイズ、CSP)
```

- 初期設定に `--behind-proxy` を付ける。`deploy.conf` に `EXTRA_COMPOSE_FILES=docker-compose.behind-proxy.yml`
  が入り、Caddy は `127.0.0.1:18080` (`.env` の `BEHIND_PROXY_PORT` で変更可) の HTTP だけを受ける。Docker が
  すでにあれば入れ直さず、パッケージは足りないものだけを入れる。上の 1. のファイアウォールは既存のサイトの
  設定のままでよい。
- nginx のサイトは `infra/nginx-site.conf.example` から作る (ドメインを置き換える)。証明書は certbot で取る:

  ```sh
  cp nginx-site.conf.example /etc/nginx/sites-available/chikuwachat   # chat.example.com を置き換える
  ln -s /etc/nginx/sites-available/chikuwachat /etc/nginx/sites-enabled/
  nginx -t && systemctl reload nginx
  certbot --nginx -d chat.example.com --redirect
  ```

  nginx は `X-Forwarded-For` を接続元のアドレスで置き換え、`X-Forwarded-Proto` を渡す。Caddy はこの構成でだけ
  プライベートアドレス (nginx) からの転送ヘッダを信用する (SECURITY.md §6)。WebSocket のため `Upgrade` を通し、
  読み取りのタイムアウトを 1 時間にしている。nginx の本文の上限（`client_max_body_size 110m`）は一番大きい添付に
  合わせたもので、パスごとの正確な上限は Caddy が持つ：添付 110 MB、プロフィール画像とワークスペースのアイコン 6 MB、
  絵文字セットの取り込み（`/api/v1/emoji/packs/import`、ZIP かフォルダーの合計 64 MiB）70 MB、それ以外の `/api/*` は
  1 MB（レビュー v0.1.37 #8）。
- **アクセスログのトークン（M163、docs/DRIVE.md §9.5）**：ドライブの外部共有リンクは URL のパスにトークンがある
  （`/s/<token>`、`/api/v1/shares/<token>/…`）。app のログと Caddy は伏せているが、**nginx の既定のアクセスログはそのまま残す**。
  Caddy は `log` ディレクティブが無いのでアクセスログを書かないが、**エラーログは別にあり**、`reverse_proxy` が app に
  つながらない（app の停止・再起動中の 502）たびに `request.uri` を丸ごと書く（REVIEW-v0.1.70 #4。初めは「`log` が無いので
  トークンは残らない」と書いていたが誤り）。そのため Caddyfile の先頭の `log default`（`format filter` の `regexp`）が、
  `request>uri` と `request>headers>Referer` の `/s/`・`/invite/`・`/api/v1/(shares|invites|calendar/ical|hooks|drive/download|drive/zip)/`
  の次の部分を `***` にしてから書く（エラーログも、後で `log` を足したときのアクセスログも同じ）。caddy 2.11.6 で app を止めて
  502 にし、エラーログが `/api/v1/shares/***/…` になること、app が動いていれば普通に通ることを確かめた。`nginx-site.conf.example` の `map $uri $chikuwachat_log_uri` と
  `log_format chikuwachat_masked` を `server` の外に、`access_log /var/log/nginx/access.log chikuwachat_masked;` を `server` の中に
  置く（招待・iCal・Webhook・ドライブのダウンロードのチケットも `***` になる。クエリ文字列は書かない）。すでに動いている
  サーバでは、この 3 か所を今のサイトの設定に足して `nginx -t && systemctl reload nginx`。過去のログ（`/var/log/nginx/access.log*`）に
  残ったリンクは、取り消すか期限切れを待つ。
- **nginx の `error_log` に残るもの（残る危険）**：nginx の `error_log` は書式を変えられず、伏せられない。上流（Caddy）に
  つながらない・時間切れなどのとき、`error` の水準で `request: "GET /s/<token> HTTP/1.1"`、`upstream: "http://127.0.0.1:18080/s/<token>"`、
  `referrer: "…"` を平文で書く（nginx 1.27 で Caddy を止めて確かめた）。Caddy の上の伏せ方は nginx には効かない。対策は 2 つ：
  1. 既定：`/var/log/nginx` を root と adm だけが読めるままにし（Debian / Ubuntu の既定、`ls -ld /var/log/nginx` で確かめる）、
     logrotate の保持を短めにする。漏れたと思うリンクは取り消す。
  2. もっと絞るなら、`nginx-site.conf.example` の `server` の中のコメントの `error_log /var/log/nginx/chikuwachat-error.log crit;`
     を有効にする。上流のエラーは `error` の水準なので書かれなくなる（その代わり、上流がつながらない理由は nginx のログから
     読めなくなる。Caddy と app のログで見る）。`crit` にしてもアクセスログ（伏せた形式）には 502 が残る。
- 手で compose を動かすときも `-f docker-compose.behind-proxy.yml` を付ける (付けずに Caddy を起動すると
  80 / 443 を取りに行き、nginx とぶつかって起動しない)。

### リリースと戻し方

- **出す**: `git tag v1.2.3 && git push origin v1.2.3`。Actions の release で経過が見える。
- **失敗した**: `deploy.sh` が直前のリリースに戻してワークフローを失敗にする。アプリのログの末尾が
  ワークフローのログに出る。直前のリリースに戻せるのは同じ DB で動く場合。新しいリリースのマイグレーションが
  適用済みで古いコードが動かないときは、デプロイ直前のバックアップを戻す
  (`CHIKUWA_PROD=1 ./restore.sh /srv/backups/<時刻>`。復元は `.release` のリリースで起動する)。
- **前のリリースに戻したい**: Actions → release → Run workflow の「Use workflow from」で Tags から戻したいタグ
  (例 `v1.2.2`) を選んで実行する。テストとイメージ作成は省き、デプロイだけを行う (`production` はタグ `v*`
  からしか動かないので、ブランチのまま実行すると拒否される)。
- 状態: `/srv/chikuwachat/infra/.release` (今のリリース)、`.release.previous`、`releases/<tag>/`
  (各リリースの infra ファイル)。イメージは今と直前の 2 つだけを残す。

**手元で確かめた内容 (2026-09-27)**: ローカルのレジストリと別プロジェクトの compose で、強制コマンド経由の
upload / deploy、初回起動、更新 (バックアップあり)、起動しないリリースの自動ロールバック、
復元 (`restore.sh`) が通ることを確認した。GitHub Actions 上での実行は、リポジトリを push した後の最初のタグで確かめる。

### 秘密の値の交換

`.env` の `SECRET_KEY`・`POSTGRES_PASSWORD`・`S3_SECRET_KEY` を新しいランダム値にする（漏れた疑いがあるとき、`.env` を見られる人が
入れ替わったとき）。止まるのは短い間だけで、だれもサインアウトにならない（v0.1.138 から。docs/SECURITY.md §7）。

```sh
# 自動デプロイでは届かないので、手元のリポジトリから送る（置き場所はどこでもよい）
scp infra/rotate-secrets.sh root@<サーバ>:/root/
# ここからサーバで (root)
/root/rotate-secrets.sh --dump-dir /srv/backups --dry-run   # 前提だけを調べる（何も変えない）
/root/rotate-secrets.sh --dump-dir /srv/backups             # デモは PROJECT=taylis-demo を付ける
```

DB の書き出しと `.env` の控え（`.env.before-rotation-<時刻>`）を取ってから、app を止め、DB のパスワードと `.env` を替え、管理画面で
入れた API キーを暗号化し直して起動する。途中で失敗すれば元の値に戻して起動する。値は画面に出ない。

終わったら：

1. サインイン・ファイル・AI の動作を確かめる。
2. 外部サイトの門番（docs/SITE_GATE.md）を使っているなら、管理画面で鍵を作り直し、門番の `config.php` に入れる。
3. `.env.before-rotation-*` と、ほかの古い `.env` の写しを消す（古い値が入っている）。ただし**替える前のバックアップの API キーは
   替える前の `SECRET_KEY` でしか読めない**。そのバックアップから戻したときは管理画面で入れ直す。

`secrets/` の鍵（APNs・FCM・AI など）は発行元で作り直すもので、ここでは替えない。

**確かめた内容（2026-12-24、デモのサーバ）**：外から見て止まったのは約 27 秒。同じセッションのまま続き、ファイルと入れた API キーも
使えた。古い DB のパスワードは断られた。最後の段階でわざと失敗させると、元の値に戻って起動した（このときは約 55 秒）。

### 絵文字のセット (プリセット、M102)

利用者の絵文字のセット (docs/EMOJI.md §8) は、絵をリポジトリに入れず、サーバの `/srv/chikuwachat/infra/emoji-presets/`
に一度だけ置く。アプリは起動のたびにそこを読み (コンテナの `/presets`、読み取り専用)、新しいもの・変わったものだけを
取り込む。フォルダは deploy.sh (と vps-bootstrap.sh) が deploy の持ち物として作り、リリースは中身に触らない
(upload が置き換えるのは compose・Caddyfile・スクリプトだけ)。管理者が画面で消したセットや絵文字は戻らない。

```sh
# 0. (このリリースより前のサーバで、まだフォルダが無いときだけ)
ssh -i <鍵> root@<サーバ> install -d -o deploy -g deploy -m 755 /srv/chikuwachat/infra/emoji-presets

# 1. 手元の Mac (リポジトリの直下) から、フォルダごと送る
scp -r -i <鍵> emoji/Chikuwa emoji/Hanpen emoji/Hanpen_dot root@<サーバ>:/srv/chikuwachat/infra/emoji-presets/

# ここからサーバで (root)
cd /srv/chikuwachat/infra
# 2. ほかの infra のファイルと同じく deploy の持ち物にし、コンテナのアプリ (uid 10001) が読めるようにする
chown -R deploy:deploy emoji-presets
chmod -R u=rwX,go=rX emoji-presets

# 3. 今すぐ取り込む (待つなら次のリリースか再起動で入る)。deploy.sh と同じ compose の組み合わせで
. ./deploy.conf
export CHIKUWA_SERVER_IMAGE="$REGISTRY/chikuwachat-server:$(cat .release)"
export CHIKUWA_WEB_IMAGE="$REGISTRY/chikuwachat-web:$(cat .release)"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml)
for f in ${EXTRA_COMPOSE_FILES:-}; do COMPOSE+=(-f "$f"); done
COMPOSE+=(--profile proxy)
"${COMPOSE[@]}" exec -T app python -m app.cli import-emoji-presets
#   → emoji presets: Chikuwa: new pack, 40 added, 0 changed, tab icon; Hanpen: …
#   (再起動で取り込ませるなら "${COMPOSE[@]}" restart app。結果はログの "emoji presets:" の行)
```

- 絵や `pack.json` を直したら、同じフォルダに置き直して 2. と 3. をもう一度。表示名・キーワード・順番・新しい項目が
  入り、中身の変わった画像だけが差し替わる (同じなら何も起きない)。
- 管理者が消したセットを戻すとき: 3. の最後を `import-emoji-presets --restore Hanpen` にする。
- フォルダが 1 つ壊れていても (pack.json の誤りや足りない画像) そのフォルダが飛ばされるだけで、アプリは普通に起動する。
  CLI は終了コード 1 と `SKIPPED (理由)` を出す。
- release の配布先が複数あるとき (production 以外の環境) は、入れたいサーバごとに同じ手順で置く。

## デモのワークスペース（seed-demo）

`python -m app.cli seed-demo` は、空のデータベースに架空の研究室「Taylis デモ研究室」（人・約 2 週間分の会話・週報の回収・
タスク・カレンダー・キャンバス・ファイル・予約の枠）を書き込む。審査・見学用の一般メンバー `review` を含む。再実行しても
何もせず、`--reset` は全データを消して書き直す（`WORKSPACE_NAME` がデモの名前のときだけ）。手元で動かす手順は
[demo/README.md](demo/README.md)、本番と同じサーバに 2 つ目の Taylis として置く手順（`-p taylis-demo`、
Caddy は `127.0.0.1:18081`、毎晩のリセット）は [demo/DEPLOY_VPS.md](demo/DEPLOY_VPS.md)。

## Mattermost からの移行 (M18)

Mattermost のチーム 1 つを、会話ごとこのサーバへ読み込む。2 段に分かれる。

1. `mattermost-extract`: Mattermost の PostgreSQL から、そのチームの分だけを JSONL ファイルに書き出す。読み取り専用の
   トランザクションで SELECT だけを行い、Mattermost には何も書かない。
2. `import-mattermost`: その JSONL を ChikuwaChat に読み込む。添付ファイルとカスタム絵文字の画像は、Mattermost の
   データディレクトリ (読み取り専用でマウント) から直接読む。

**読み込むもの**: チームの公開 / 非公開チャンネル (アーカイブ済みはアーカイブのまま)、そのメンバー、投稿 (作成順に
チャンネルの seq を振る)、スレッド、リアクション、ピン留め、編集の時刻、添付ファイル (画像はサムネイルも作る)、
投稿で使われているカスタム絵文字。本文の `@名前` はメンションに、`@channel` / `@all` / `@here` はチャンネル全体への
メンションに、標準の絵文字の `:shortcode:` は絵文字そのものに変わる (コードブロックの中は変えない)。

**読み込まないもの**: DM とグループ DM、他のチーム、削除済みの投稿、システムメッセージ (参加・退出など)、
編集の履歴、Webhook の表示名の上書き。

**人の対応付け** (先に当てはまったもの):

1. `--user mattermostの名前=chikuwaの名前` で指定したアカウント (指定先は既に存在すること)
2. 前回の移行で対応付けたアカウント
3. 同じメールアドレスのアカウント
4. それ以外で投稿かリアクションのある人は、新しく**無効化済み**のアカウントを作る (bot は bot アカウント)。
   投稿者を残すためで、管理者が有効化するまでログインできない。名前が使用中なら `名前-mm` にして警告を出す。
   投稿もリアクションもないメンバーやメンションされただけの人は作らない (メンションは `@名前` の文字のまま残る)。

チャンネルのメンバーは有効なアカウントに対応した人だけで、Mattermost のチャンネル管理者と作成者はオーナーになる。
チャンネル名は表示名から作る (空白は `-`、`# @ /` は除く)。同じ名前があれば `名前-mm` にして警告を出す。
読み込んだメッセージは全員が既読の状態で、参加者はスレッドをフォローする。プッシュ通知やメッセージのイベントは
出さない。新しいチャンネルは開いているクライアントにもすぐ現れ、履歴は開いた時に読み込まれる。

**やり直し**: 作った行はすべて `import_refs` に記録する。同じコマンドをもう一度実行すると、読み込み済みの行は
飛ばして、その後に増えた投稿だけを足す (途中で失敗しても、コミット済みのところから続く)。1 回目の後に
Mattermost 側で行われた編集・削除・リアクションは反映しない。本番では、`--dry-run` で確かめた後、Mattermost を
止める (または読み取り専用にする) 直前に 1 回実行するのがよい。

**前提**: この機能と増分バックアップを含むリリースをデプロイしてから行う (以前の `objects.tgz` 形式のままだと、
毎晩 7 GB を丸ごと写すことになる)。添付の分だけオブジェクトストアが増える (大きなチームでは数 GB)。

本番サーバ (root。Mattermost の設定とデータは root でしか読めない) での手順:

```sh
cd /srv/chikuwachat/infra
. ./deploy.conf
export CHIKUWA_SERVER_IMAGE="$REGISTRY/chikuwachat-server:$(cat .release)"
export CHIKUWA_WEB_IMAGE="$REGISTRY/chikuwachat-web:$(cat .release)"
install -d -m 700 /srv/chikuwachat/import

# 1. 書き出し (Mattermost は読むだけ。接続先は Mattermost の config.json の DataSource)
docker run --rm --network host --user root -e RUN_MIGRATIONS=false \
  -v /opt/mattermost/config/config.json:/mm/config.json:ro -v /srv/chikuwachat/import:/import \
  "$CHIKUWA_SERVER_IMAGE" \
  python -m app.cli mattermost-extract --mm-config /mm/config.json --team myteam --out /import/myteam.jsonl

# 2. 試し読み (--dry-run: すべて検査して何も書かない。人の対応付け・件数・警告が出る)
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml \
  run --rm --no-deps --user root -e RUN_MIGRATIONS=false \
  -v /opt/mattermost/data:/mm-data:ro -v /srv/chikuwachat/import:/import:ro app \
  python -m app.cli import-mattermost /import/myteam.jsonl --files /mm-data --actor admin \
  --user alice_mm=alice --user bob_mm=bob --user admin_mm=admin --dry-run

# 3. 本番: 2. から --dry-run を外して実行する

# 4. 終わったら書き出したファイルを消す (チームの全メッセージが入っている)
rm -rf /srv/chikuwachat/import
```

大きなカスタム絵文字 (512 px か 256 KB を超えるもの) は縮めて取り込む。動く GIF は動く GIF のまま 128 / 96 / 64 px に縮める
(以前の版は最初の 1 コマの PNG にしていた)。以前の版で取り込んだ絵文字を動くようにするには、同じコマンドに
`--refresh-emoji` を付けて実行する (取り込み済みの絵文字の画像を Mattermost から読み直す。投稿などは増えた分だけ足す)。
開いているアプリは再起動すると新しい画像になる。

`--actor` は実行する管理者 (監査ログと、作成者が分からない行の作成者になる)。結果には人の対応付け
(`@alice_mm → @alice (--user)` など)、件数 (`posts`、`replies`、`files`、`files_missing` など)、警告 (見つからない
ファイル、名前の変更など) が出る。`files_over_upload_limit` はアップロードの上限を超えるが読み込んだファイルの数。

リアクションの絵文字は、カスタム絵文字 (移行したもの・既にあるもの) なら `:名前:`、標準の絵文字なら絵文字そのものに
なる。どちらでもない名前 (Mattermost で消されたカスタム絵文字、画像が見つからなかったものなど) は `:名前:` の
文字のまま入り、結果の「reactions without an emoji image」に回数つきで出る。クライアントは表示のたびに
カスタム絵文字の表を引くので、後から管理画面で同じ名前のカスタム絵文字を追加すれば、過去のリアクションと本文の
`:名前:` もその画像で表示される (移行の前に追加しておいてもよい)。カスタム絵文字にできる名前は a-z・0-9 で始まる
2〜32 文字 (a-z 0-9 _ + -) で、そうでない名前には「not a valid custom emoji name」と付く。31 文字以上など
リアクションとして保存できない名前は「reactions not imported」に出る。

## Slack からの移行 (M87)

Slack のワークスペースの書き出し (エクスポート ZIP) を、会話ごとこのサーバへ読み込む。読み込み先はどの ChikuwaChat
サーバでもよい (このサーバ専用の前提は無い)。Mattermost の移行と同じ仕組み (`import_refs`・やり直し・`--dry-run`) を使う。

**読み込むもの**: 公開チャンネル (アーカイブ済みはアーカイブのまま)、そのメンバー、メッセージ (`ts` の順にチャンネルの seq を
振る。時刻は `ts` そのもの)、スレッド (`thread_ts`)、「チャンネルにも送信」した返信 (`thread_broadcast`)、編集の時刻
(`edited.ts`)、リアクション (肌の色も)、ピン留め、添付ファイル (画像はサムネイル、動画は縦横・長さ・ポスターも作る)。
本文の mrkdwn は ChikuwaChat の書き方に変える: `<@U…>` はメンション、`<#C…|名前>` は `#チャンネル名` (読み込んだ
チャンネルは新しい名前)、`<!here>` / `<!channel>` / `<!everyone>` は全体メンション (読み込みでは通知しない)、
`<URL|文字>` はリンク、`*太字*` は `**太字**`、`~取り消し~` は `~~取り消し~~`、コードブロックは前後を独立した行に、
`>` / `>>>` の引用はそのまま、`&amp; &lt; &gt;` は元の文字、`:smile:` などの標準の絵文字は絵文字そのもの。本文が空の
bot の投稿は `attachments` / `blocks` の文字を本文にする。

**読み込まないもの**: 非公開チャンネル・DM・グループ DM (下の `--include-private` / `--include-dms` を付けた時だけ)、
参加・退出・トピックや説明や名前の変更の通知 (チャンネルのトピックと説明は channels.json から取る)、bot の投稿で
本文全体が「<名前> がチャンネルに参加しました。」「@<名前>さんがチャンネルに参加しました」(`<@U…>` の形も) だけの
もの (M92、Mattermost → Slack のブリッジが中継した参加の行。結果の `bridge_join_skipped`。人の投稿は同じ文でも読む)、
削除済みのメッセージ、
Slack の無料プランで見えなくなった古いファイル (`hidden_by_limit`)、編集の履歴。

**人の対応付け** (先に当てはまったもの):

1. `--user slackの名前=taylisのユーザー名`。左は Slack のユーザー名・表示名・ユーザー id (`U…`)・メールアドレスの
   どれでもよい (表示名に空白があれば `--user "Hanako S=hana"` のように引用符で囲む)。指定先は既に存在すること
2. 前回の移行で対応付けたアカウント
3. 同じメールアドレスのアカウント (users.json の `profile.email`。書き出しの種類によっては入っていない)。
   `--email-domain-map FROM=TO` (M91、何回でも、大文字小文字は区別しない) があれば、`名前@FROM` を `名前@TO` として
   探す (Slack は `…@mail.example.ac.jp`、Taylis の Google ログインは `…@g.example.ac.jp` のような場合)
4. それ以外は新しく作る。作るのは投稿かリアクションのある人 (と、5 の人は読み込むチャンネルのメンバーなら投稿が
   無くても)。メールアドレスは 3 で替えたもの (Slack のアドレスはアカウントに残さず、結果の表にだけ出る)、
   ユーザー名はアドレスの @ の前 (学籍番号。アドレスが無ければ Slack のユーザー名)。使用中なら `名前-slack`、
   `名前-slack3` … にして警告を出す
5. 作る人のうち、`--activate-domain DOMAIN` (M91、何回でも) のアドレスで、Slack のふつうのメンバー (ゲスト・bot・
   削除済みでない) は**有効**なアカウント (ロール member、パスワード無し)。Google でログインするとアドレスで
   このアカウントに結び付く (SSO.md §4 の 2)。最初のログインから Slack のチャンネル・履歴・既読がそのまま見える
6. Slack のゲスト (`is_restricted` / `is_ultra_restricted`) は**ゲスト** (`role = guest`) の無効化済み。それ以外
   (ドメインの外の人、Slack で削除済みの人。ドメインの中でも) は**無効化済み**のメンバー。bot は bot アカウント
   (users.json に無い bot も `bot_id` / 表示名ごとに 1 つ)。無効化済みの人はチャンネルのメンバーにならない
   (後で有効にしたら管理者がチャンネルに入れる)。ゲストはチャンネルの作成者でもオーナーにしない

**bot の名前 (M98)**: users.json に無い bot は `bot_id` ごとに 1 つの bot アカウントになり、名前は投稿の `username`。
1 つの `bot_id` がいくつもの `username` で投稿している (Slack の「RSS」アプリはフィードごとに「週報 - 中村の週報」のような
名前で投稿する) ときは、最初の投稿の名前ではなく `bot_profile.name`、無ければ名前に共通する先頭 (「週報」)、それも無ければ
「Slack bot」にし、結果の警告に `bot B0123: 3 種類の名前で投稿 (「…」「…」)` と出す。`--bot-name BOT=名前` (何回でも、BOT は
`bot_id`・投稿の `username`・`bot_profile.name` のどれか、大文字小文字を区別しない) で名前を指定できる (その bot の投稿が無ければ
何も書かずに止まる)。名前を付けるのは新しく作る bot アカウントだけで、前の実行で作ったアカウントの名前は変えない (変えるなら、
フィードのボットにしてチャンネルの「フィード」の欄で変える。docs/FEEDS.md §6.1)。

**bot の投稿を人の投稿にする (M92)**: `--bot-as BOT名=先` (何回でも)。`bot_message` の `username` (無ければ
`bot_profile.name`) が BOT名 (大文字小文字を区別しない) のものを、bot アカウントではなく「先」の人の投稿として読む
(Mattermost → Slack のブリッジが `username` に Mattermost の名前を入れて中継した投稿など)。「先」は上の対応付けの
後で決まるので、次のどれでもよい:

- Slack の人 (ユーザー id・ユーザー名・表示名・メールアドレス。`--user` と同じ探し方)。その人はこの実行で作られる
  人でもよい (自分の投稿が無くても、bot の投稿のために上の 4〜6 の規則で作る)
- `@ユーザー名`: Taylis に既にいる人
- `new:表示名` / `new:表示名:guest`: 無効化済みのメンバー (`:guest` ならゲスト) を新しく作る。ユーザー名は BOT名 から
  (`suzuki` など。使用中なら `-slack` を付ける)。2 回目以降は前回作った人を使う

**再実行と対応の記録 (REVIEW-v0.1.30 #2)**: どの「先」でも、bot の名前 → 人 (UUID) の対応を import_refs
(`user` の `bot-as:<名前>`、既存の人・Slack の人なら `bot_as_person` も) に残す。再実行で「先」が前回と違う人になる
(`@alice` の alice が改名して、空いた `alice` を別の人が取った、`new:` ⇔ 既存の人・Slack の人を入れ替えた など) と、
`--user` と同じく何も書かずに止まり、前回の人を出す (改名なら `--bot-as 名前=@新しい名前` に直す)。`new:` で作った人を
`@そのユーザー名` で指すのは同じ人なので通る。この記録が入る前に取り込んだデータ (Slack の人・`@` の対応が残っていない) は、
再実行の時に前回取り込んだその bot の投稿の送り手から前回の人を割り出して照らし合わせ、最初の実行で対応を記録する
(送り手が複数なら止まるので手で直す)。新しい投稿の無い同じ ZIP の再実行でも記録できる。

その名前の bot の投稿が読み込むチャンネルに無い・「先」の人がいない場合は何も書かずに止まる。人の表には
`bot → person` (bot の名前と投稿の数 → ユーザー名) として出る。誰の名前かは実行のたびにコマンドラインで渡し、
ファイルにして repo に置かない。

作った人は M90 の既定のチャンネルには入らない (チャンネルは Slack から)。入れたいときは読み込みの後で、管理 →「設定」の
「既定のチャンネル」の「今いる人も全員入れる」を押す。

結果の最初に、人ごとの表 (Slack id・名前・Slack のアドレス → ユーザー名・アドレス・何をするか) と、何をするかごとの
人数が出る。何をするかは `--user` / `previous run` (前回の移行) / `existing email` / `create active` /
`create deactivated` / `create guest` / `bot` / `skip (nothing to import)` (投稿もメンバーシップも無いので作らない。
その人も後で Google でログインすれば自動で作られる)。`--people-only` はこの表だけを出す (何も書かない。
チャンネル名の確認とファイルは見ない。投稿者を知るためにメッセージの JSON は読む)。

**チャンネル名**: Slack のチャンネル名をそのまま使う。読み込み先に同じ名前があると、何も書かずに止まる (例: `#general`)。
その場合は `--channel-prefix slack-` のように前置きを付ける (新しく作るチャンネルがすべて `slack-general` などになる)。
2 回目以降は前回作ったチャンネルに足すので、前置きは同じでなくてもよい。

**例: 研究室の Slack を Taylis に移す (M91)**: 移行先は `/srv/chikuwachat` のデプロイ (この例では既存のリバース
プロキシの後ろ、`--behind-proxy`)。Slack のアドレスは `学籍番号@mail.example.ac.jp`、Taylis は Google でログイン
(許可ドメイン `g.example.ac.jp`、自動作成オン)。以下はサーバで root として。`--actor` は Taylis の管理者のユーザー名
(例 `admin`)。

手元の Mac から書き出しを送る:

```sh
ssh root@<Taylis のサーバ> install -d -m 700 /srv/chikuwachat/import
scp ~/Downloads/'<ワークスペース> Slack export <期間>.zip' root@<Taylis のサーバ>:/srv/chikuwachat/import/slack-export.zip
```

サーバで、最初に一度だけ (イメージは deploy.conf の `REGISTRY` と `.release` のタグ):

```sh
cd /srv/chikuwachat/infra
set -a && . ./deploy.conf && set +a
export CHIKUWA_SERVER_IMAGE="$REGISTRY/chikuwachat-server:$(cat .release)"
export CHIKUWA_WEB_IMAGE="$REGISTRY/chikuwachat-web:$(cat .release)"
chmod 600 /srv/chikuwachat/import/slack-export.zip
```

書き出しが Mattermost からのブリッジの投稿 (bot の名前 = Mattermost のユーザー名) や日本語の名前のカスタム絵文字を
含むときは (M92)、絵文字の画像の ZIP と付け替えのファイル (`infra/slack-import/example.emoji-rename.txt` の形で作る)
もサーバへ送る:

```sh
scp ~/Downloads/<絵文字の ZIP>.zip root@<Taylis のサーバ>:/srv/chikuwachat/import/emoji.zip
scp emoji-rename.txt root@<Taylis のサーバ>:/srv/chikuwachat/import/
```

ブリッジの bot の名前ごとに `--bot-as` を 1.〜3. のすべてに付ける (例: `--bot-as 名前=U0123ABCD` (Slack の人)、
`--bot-as 名前=@ユーザー名` (Taylis の人)、`--bot-as 名前=new:表示名:guest`)。誰かは 1. の表と dry-run の
「bot」の行で確かめる。絵文字は 2. と 3. に
`--emoji-dir /import/emoji.zip --emoji-rename-file /import/emoji-rename.txt` を付ける。

**1.** 人の表だけを見る (`--people-only`、何も書かない)。表は `/srv/chikuwachat/import/people.txt` にも残る
(横に長いので `less -S` で見る)。`create active` が研究室の人、`create guest` と `create deactivated` が
有効にならない人。違う人がいれば、Taylis でその人のアカウントを先に作り (管理画面か招待)、`--user` を足して
もう一度 1. を実行する (例: `--user U0123ABCD=yamada`、`--user guest@example.com=sato`):

```sh
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml -f docker-compose.behind-proxy.yml --profile proxy \
  run --rm -T --no-deps --user root -e RUN_MIGRATIONS=false -v /srv/chikuwachat/import:/import app \
  python -m app.cli import-slack /import/slack-export.zip --actor admin \
  --email-domain-map mail.example.ac.jp=g.example.ac.jp --activate-domain g.example.ac.jp \
  --people-only 2>&1 | tee /srv/chikuwachat/import/people.txt
```

**2.** 試し読み (`--dry-run`、何も書かない。チャンネル名の衝突・件数・取れないファイルが出る。ファイルは
`/srv/chikuwachat/import/files` にダウンロードされ、3. で使い回す)。1. で足した `--user` は同じく付ける。
`channels already exist` で止まったら `--channel-prefix slack-` を足す:

```sh
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml -f docker-compose.behind-proxy.yml --profile proxy \
  run --rm -T --no-deps --user root -e RUN_MIGRATIONS=false -v /srv/chikuwachat/import:/import app \
  python -m app.cli import-slack /import/slack-export.zip --actor admin \
  --email-domain-map mail.example.ac.jp=g.example.ac.jp --activate-domain g.example.ac.jp \
  --emoji-dir /import/emoji.zip --emoji-rename-file /import/emoji-rename.txt \
  --download --files-cache /import/files --dry-run 2>&1 | tee /srv/chikuwachat/import/dry-run.txt
```

**3.** 本番 (2. から `--dry-run` を外しただけ。もう一度実行しても、増えたメッセージだけを足し、人は前回と同じ
アカウントに対応付ける):

```sh
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml -f docker-compose.behind-proxy.yml --profile proxy \
  run --rm -T --no-deps --user root -e RUN_MIGRATIONS=false -v /srv/chikuwachat/import:/import app \
  python -m app.cli import-slack /import/slack-export.zip --actor admin \
  --email-domain-map mail.example.ac.jp=g.example.ac.jp --activate-domain g.example.ac.jp \
  --emoji-dir /import/emoji.zip --emoji-rename-file /import/emoji-rename.txt \
  --download --files-cache /import/files 2>&1 | tee /srv/chikuwachat/import/import.txt
```

**4.** Web で管理 →「設定」→「既定のチャンネル」の「今いる人も全員入れる」を押す (読み込んだ人を「全体連絡」などへ)。
研究室の人は Google (`…@g.example.ac.jp`) でログインすると、自分のアカウントに Slack の履歴がある状態で入れる。
ゲストや無効化済みの人を使えるようにするときは、管理画面で有効にしてチャンネルに入れる。

**5.** 終わったら `rm -rf /srv/chikuwachat/import` (書き出し・キャッシュ・結果に全メッセージとアドレスが入っている)。

ファイルが 403 やログイン画面で取れないときは下の「添付ファイル」の `--slack-token-file` を 2. と 3. に足す。

**添付ファイル**: Slack の書き出しにはファイルそのものは入っておらず、ダウンロード用の URL (`url_private_download`。
標準の書き出しには `?t=` のトークンが付いている) だけがある。

- `--download --files-cache DIR`: Slack から取ってくる。同時に 4 件まで (`--download-concurrency`)、失敗は 4 回まで
  やり直す (429 / 5xx・接続の失敗)。アップロードの上限 (`ATTACHMENT_MAX_BYTES`) を超えるものは取らない。取ったものは
  `DIR/<ファイル id>/<名前>` に残り、次の実行はそこから読む (途中で止めても続きから)。`--dry-run` でもダウンロードは行う
  (ChikuwaChat には何も書かない。本番の実行は同じキャッシュを使う)。
- `?t=` のトークンが効かない (HTTP 403 や「ログイン画面を返した」と出る) ときは、`files:read` を持つ Slack のトークン
  (Slack アプリのユーザートークン `xoxp-…` など) を 1 行のファイルに書いて `--slack-token-file` で渡す。トークンは
  Slack のファイルのホスト (`*.slack.com`・`*.slack-edge.com`・`*.slack-files.com`) に **HTTPS で**送るときだけ付ける。
  `http://` の URL は送る前に断り (結果に「HTTPS でない URL は取得しない」)、転送 (リダイレクト) は 1 回ずつ自分で
  たどって、転送先が `http://` なら断り、トークンを付けるかは転送先ごとに同じ規則で決める (5 回まで。Review v0.1.22 #4)。
  **コマンドラインに直接書かない** (シェルの履歴に残る)。
- `--files-dir DIR`: 別の道具で先にダウンロードしたものを読む (`<id>/<名前>`・`<id>-<名前>`・`<id>.<拡張子>`・`<id>`)。

中身はアップロードと同じく調べる (上限・空のファイル・中身から種類を判定・画素数が多すぎる画像は断る)。取れなかった
ファイルは結果の「files not brought over」に理由つきで出て、メッセージには「📎 名前 (Slack から取得できませんでした)」の
行が残る (移行は止まらない)。この行はやり直しでは直らないので、**本番の前に `--dry-run` で失敗が無いことを確かめる**。

**カスタム絵文字**: Slack の書き出しには入っていない。`--emoji-dir DIR` に `名前.png` (`.gif`・`.jpg`・`.webp`) を
置くと、使われている名前のカスタム絵文字を作る (大きなものは Mattermost の移行と同じく縮める)。`--emoji-dir` には
画像をまとめた ZIP も渡せる (M92。中のフォルダは問わない。書き出しと同じく UTF-8 の名前に UTF-8 の印が無くても読む。
macOS の分解された名前も同じ名前として扱う)。無い名前は `:名前:` の文字のまま入り、結果の
「reactions without an emoji image」に出る (後から同じ名前のカスタム絵文字を足せば表示される)。

Taylis のカスタム絵文字の名前は英小文字・数字・`_ + -` の 2〜32 文字なので、日本語の名前 (`完了`・`確認しました` など)
はそのままでは作れず、そのリアクションは「reactions not imported」に出る。`--emoji-rename 元=先` (何回でも) か
`--emoji-rename-file ファイル` (1 行に `元=先`、`#` から始まる行と空行は読まない) で名前を付け替える (M92):
Slack の `元` の画像で Taylis のカスタム絵文字 `先` を作り、リアクションと本文の `:元:` (コードの中は除く) は `:先:` になる。
`先` が Taylis に既にあるカスタム絵文字ならそれを使い (画像は替えない)、結果の「custom emoji」に
`already a custom emoji here: reused` と出る。ファイルの例は `infra/slack-import/example.emoji-rename.txt`。
付け替えの無い不正な名前は今までどおり「reactions not imported」に出る (`--emoji-rename` を促す一言付き)。

数字の囲み (`one`〜`nine`・`zero`・`hash`・`asterisk`。1️⃣ #️⃣ *️⃣) は文字が ASCII で始まるため Taylis のリアクションに
できない (EMOJI_PATTERN)。捨てずに `:one:` などの名前のまま入れ、「reactions without an emoji image」に
「a reaction cannot be 1️⃣」と出る (同じ名前のカスタム絵文字を足せば表示される)。`ten` / `keycap_ten` は 🔟 になる。

**書き出しを作る (Slack 側)**: ワークスペースの管理者 (またはオーナー) が、ブラウザで
`https://<ワークスペース>.slack.com/services/export` を開く (ワークスペース名 → 「ツールと設定」→「ワークスペースの設定」
→「データのインポート/エクスポート」→「エクスポート」と同じ)。期間 (「全期間」) を選んで「エクスポートを開始」し、
できたらメールと同じ画面に出るリンクから ZIP をダウンロードする。標準の書き出しは公開チャンネルだけ
(非公開チャンネルと DM が入るのは、有料プランで Slack に申請が通った場合だけ)。無料プランで見えなくなった古いメッセージ・
ファイルは書き出しに入らない。ZIP の中のファイルの URL は時間が経つと使えなくなることがあるので、書き出しは移行の直前に作る。

本番サーバ (root。書き出しには全メッセージが入っているので、root だけが読めるところに置く) での手順:

```sh
# 0. 手元の Mac から、書き出しの ZIP をサーバへ送る
ssh root@<サーバ> install -d -m 700 /srv/chikuwachat/import
scp ~/Downloads/'<ワークスペース> Slack export <期間>.zip' root@<サーバ>:/srv/chikuwachat/import/slack-export.zip

# ここからサーバで
cd /srv/chikuwachat/infra
. ./deploy.conf
export CHIKUWA_SERVER_IMAGE="$REGISTRY/chikuwachat-server:$(cat .release)"
export CHIKUWA_WEB_IMAGE="$REGISTRY/chikuwachat-web:$(cat .release)"
chmod 600 /srv/chikuwachat/import/slack-export.zip

# 1. 試し読み (--dry-run: ChikuwaChat には何も書かない。人の対応付け・チャンネルごとの件数・取れなかったファイルが出る。
#    ファイルは /srv/chikuwachat/import/files にダウンロードされ、本番の実行で使い回す)
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml \
  run --rm --no-deps --user root -e RUN_MIGRATIONS=false \
  -v /srv/chikuwachat/import:/import app \
  python -m app.cli import-slack /import/slack-export.zip --actor admin \
  --channel-prefix slack- --user taro.yamada=yamada \
  --download --files-cache /import/files --dry-run

# 1'. (ファイルが 403 やログイン画面で取れないときだけ) トークンを 1 行で書いたファイルを作り、
#     1. に --slack-token-file /import/slack-token を足してもう一度
install -m 600 /dev/null /srv/chikuwachat/import/slack-token
nano /srv/chikuwachat/import/slack-token

# 2. 本番: 1. から --dry-run を外して実行する (同じコマンドの再実行は、増えたメッセージだけを足す)

# 3. 終わったら書き出し・キャッシュ・トークンを消す (全メッセージとファイルが入っている)
rm -rf /srv/chikuwachat/import
```

`--actor` は実行する管理者 (監査ログと、作成者が分からない行の作成者になる)。結果には人の対応付け、誰にも対応付け
られなかった人 (新しく作ったアカウント)、件数 (`posts`・`replies`・`files`・`files_failed`・`files_hidden` など)、
チャンネルごとの件数、使われていた絵文字のうち画像が無いもの、取れなかったファイル、警告が出る。添付の分だけオブジェクト
ストアが増え、ダウンロードの間はキャッシュの分も要る (`df -h /srv` で空きを確かめる)。

## Notion からの移行 (M125)

Notion のワークスペース（またはページ）の書き出しを、「ドキュメント」へ読み込む。詳しい対応と型の推測は
[docs/WIKI.md §6](../docs/WIKI.md)。Slack・Mattermost の移行と同じ仕組み（`import_refs`・やり直し・`--dry-run`）を使う。

**読み込むもの**：ページと木（サブページ）、データベース（CSV の列をプロパティにする。型は値から推測：チェック・数・日付
（範囲・時刻つき）・URL・人・マルチセレクト・セレクト・関係（双方向も）・テキスト）、行と行の本文、日付のあるデータベースには
カレンダーのビュー、画像とファイル（アップロードと同じ検査とサムネイル）、ページ間のリンク、コールアウト（引用になる）・
トグル（箇条書きになる）・数式・コード・表。**読み込まないもの**：共有設定、コメント、ページの履歴、ビューの設定、アイコンと
カバー、作成者と作成・更新の日時（書き出しに無い。作成者は `--actor` の管理者になる）、数式・ロールアップの計算（値だけ）。

**書き出しを作る（Notion 側）**：取り込みたいページ（ワークスペース全体ならいちばん上のページそれぞれ）の「…」→「エクスポート」で、
形式「Markdown & CSV」、「サブページを含める」をオン、「サブページ用のフォルダを作成する」をオンにする。できた zip（大きいと
zip の中に zip が入っている）をそのまま使う（展開しなくてよい。展開したフォルダも渡せる）。

**共有**：書き出しに共有設定は無い。最上位に取り込むと、取り込んだいちばん上のページは既定で**全員が編集**できる
（`--access workspace-edit`。`workspace-view` は全員が閲覧、`private` は実行した管理者だけ）。下のページは受け継ぐ。
**教員だけのページなど、全員に見えてはいけないページが入っているときは `--access private` で取り込み**、ドキュメントの画面で
中身を確かめてから、ページごとに共有を広げる。`--parent <ページの id>` を付けると、そのページの下に取り込み、共有は親から
受け継ぐ。

**人**：Notion の「人」の列と本文の `@名前` は、Taylis のユーザーの表示名かユーザー名と一致すれば、その人になる（一致しない
ときは文字のまま、列はテキストかセレクトになる）。`--user "Notion の名前=username"`（何回でも）か、1 行に 1 つ書いた
`--user-map FILE` で指定できる。取り込みではメンションの通知を出さない。

**型の指定**：試し読みの「databases」の型が違うときは、`列名 = 型` か `データベース名 / 列名 = 型` を 1 行ずつ書いたファイルを
`--column-types FILE` で渡す（型は text・number・select・multi_select・date・person・checkbox・url）。タイムゾーンの無い時刻は
`--timezone`（既定 Asia/Tokyo）。

```sh
cd /srv/chikuwachat/infra
install -d -m 700 /srv/chikuwachat/import
# (手元から) scp ~/Downloads/<書き出し>.zip root@<サーバ>:/srv/chikuwachat/import/notion-export.zip

# release の compose はイメージの名前が要る (deploy.sh が渡すもの)。動いている版に合わせる
export CHIKUWA_SERVER_IMAGE=$(docker inspect chikuwachat-app-1 --format '{{.Config.Image}}')
export CHIKUWA_WEB_IMAGE=$(docker inspect chikuwachat-caddy-1 --format '{{.Config.Image}}')
# deploy.conf の EXTRA_COMPOSE_FILES (behind-proxy・livekit など) も -f で足す

# 1. 試し読み (何も書かない)。件数・データベースの列と型・つながらないリンク・取れないファイル・警告が出る
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml -f docker-compose.behind-proxy.yml --profile proxy \
  run --rm -T --no-deps --user root -e RUN_MIGRATIONS=false -v /srv/chikuwachat/import:/import app \
  python -m app.cli import-notion /import/notion-export.zip --actor admin --access private \
  --dry-run 2>&1 | tee /srv/chikuwachat/import/notion-dry-run.txt

# 2. 本番: 1. から --dry-run を外して実行する。最後に「imported top pages: <id>」が出る

# 3. 終わったら書き出しを消す (全ページとファイルが入っている)
rm -rf /srv/chikuwachat/import
```

**もう一度実行する**：同じコマンドで、Notion で増えたページ・行・ファイルを足し、Taylis で**変わっていない**ページは書き出しの
中身で上書きする（履歴に「取り込み」の版が増える）。Taylis で本文・プロパティ・題名を変えたページは**触らず**、結果の
「pages changed in Taylis since the last import」に出す（移動と共有の変更は変えたうちに入らない）。ゴミ箱のページ・完全に
消したページは作り直さない。データベースは、無い列と選択肢だけを足す（ビューは作り直さない）。

結果の見方：`counts` の `pages / databases / rows: new`（新しい）・`same`（同じ）・`update`（上書き）・`edited`（変えられて
いたので触らない）・`trashed` / `gone`、`files: new`、`databases`（データベースごとの行数・CSV に無い行のページ（テンプレートの
ことが多い）・カレンダーのビューを足したか・列と型）、`written another way`（引用にしたコールアウトなど）、`links that do not
lead …`（取り込んでいないページへのリンク：Notion の URL のまま、またはリンクの文字だけになる）、`files not brought over`
（空・`ATTACHMENT_MAX_BYTES` を超える・画素数が多すぎる画像）。

## サーバの外へのバックアップ (restic、M164)

`backup.sh` の世代（`/srv/backups`）は同じサーバの中なので、ディスクの故障・サーバの喪失には効かない。ドライブ（研究室のファイルの
正本）を置く以上、**サーバの外の 1 組を毎晩取る**（docs/DRIVE.md §16）。`infra/offsite-backup.sh` が、一番新しい完全なバックアップ
（`db.dump`・`objects/`・チェックサム・`counts.txt`）を [restic](https://restic.net/)（BSD-2-Clause）のリポジトリへ送る：暗号化・重複排除・増分。
restic は公式イメージ（`restic/restic:0.17.3`）を Docker で動かすので、サーバに新しいものは入れない。

**送り先**（どれか 1 つ。リポジトリにも本書にも実際の送り先は書かない。`infra/offsite.conf` に書く）：

| 種類 | `RESTIC_REPOSITORY` | 要るもの |
| --- | --- | --- |
| 別の機械（大学の NAS・別のサーバ）に SSH | `sftp:USER@HOST:/path` | その機械のアカウント（この用途だけの）、サーバの root の鍵（`OFFSITE_SSH_KEY`）、相手のホスト鍵（`OFFSITE_SSH_KNOWN_HOSTS`） |
| サーバにマウントしたディスク・NAS の共有（NFS / SMB） | `/mnt/offsite/taylis-restic`（絶対パス） | マウント（`/etc/fstab`）。同じディスクの別のフォルダでは意味が無い |

**初回の準備**（サーバで root）：

```sh
cd /srv/chikuwachat/infra
cp offsite.conf.example offsite.conf && chmod 600 offsite.conf      # 送り先・保持・鍵の場所を書く
install -d -m 700 secrets && openssl rand -base64 32 > secrets/restic-password && chmod 600 secrets/restic-password
cat secrets/restic-password    # パスワード管理ソフトなど「サーバの外」に控える。無いとバックアップは読めない
# SFTP のとき: 鍵を作り、公開鍵を送り先のアカウントの authorized_keys に入れ、ホスト鍵を控えて指紋を確かめる
ssh-keygen -t ed25519 -f /root/.ssh/taylis_offsite -N ''
ssh-keyscan -p 22 <送り先のホスト> >> /root/.ssh/known_hosts
./offsite-backup.sh init
CHIKUWA_PROD=1 ./backup.sh /srv/backups && ./offsite-backup.sh backup     # 1 回目は全部を送る (100 GB なら回線次第で数時間)
./offsite-backup.sh snapshots
```

`offsite-backup.sh` はリリースのたびに infra/ に置かれる任意のファイル。M164 より前に入れた `chikuwa-deploy`（`deploy-ssh.sh`）の
サーバでは受け取らないので、`sudo install -m 755 infra/deploy-ssh.sh /usr/local/bin/chikuwa-deploy` で入れ直すか、一度だけ手で置く。

**毎晩と毎週**（root の crontab。`backup.sh` の後に）：

```sh
30 3 * * * CHIKUWA_PROD=1 /srv/chikuwachat/infra/backup.sh /srv/backups >> /var/log/chikuwachat-backup.log 2>&1
30 4 * * * flock -n /run/chikuwachat-offsite.lock /srv/chikuwachat/infra/offsite-backup.sh backup >> /var/log/chikuwachat-offsite.log 2>&1
30 5 * * 0 flock -n /run/chikuwachat-offsite.lock /srv/chikuwachat/infra/offsite-backup.sh maintain >> /var/log/chikuwachat-offsite.log 2>&1
0 2 * * 0 BACKUP_VERIFY=1 CHIKUWA_PROD=1 /srv/chikuwachat/infra/backup.sh /srv/backups >> /var/log/chikuwachat-backup.log 2>&1
```

- 送るもの：データベースのダンプ、オブジェクト（添付とドライブのすべての版・サムネイル・プレビュー）、`objects.sha256`・`objects.list`・
  `SHA256SUMS`・`counts.txt`。`OFFSITE_INCLUDE_SECRETS=1` なら `.env` と `secrets/` も（restic の暗号化の中に入る。そのときパスワードは
  リポジトリと同じ所に置かない）。送る前に `SHA256SUMS` を確かめ、合わなければ送らない。
- 増分：毎晩同じパス（`/backup`）につないで送るので、restic は前のスナップショットを親にし、ハードリンクで変わらないオブジェクトを読み直さない。
  手元の試しでは 1.3 GB のうち変わったのはダンプなど 5 ファイル・588 KiB だけだった（docs/DRIVE.md §24.3）。
- 保持：14 日・8 週・12 か月（`OFFSITE_KEEP_*`）。`backup` は `forget` だけ、`maintain`（週 1 回）が `prune` とデータの 5% の読み戻し
  （`restic check --read-data-subset`）。全部を読み戻すなら `./offsite-backup.sh check all`（年に一度など、時間がかかる）。
- `BACKUP_VERIFY=1` の `backup.sh`（週 1 回）は、サーバの中のバックアップの全オブジェクトを読み直し、引き継いだ SHA-256 と違うものがあれば失敗する。
- `flock -n`：1 回目の全部の送信（回線によっては 1 日を超える）や長い `maintain` が終わらないうちに次の回が来たら、重ねずに飛ばす
  （restic の `forget` / `prune` は排他のロックを取るので、重なると失敗する）。1 回目も同じロックで `nohup flock -n … backup &` と始めるとよい。
- **外から入れない NAS（大学の中など）**：NAS とサーバに [Tailscale](https://tailscale.com/) を入れ、`RESTIC_REPOSITORY` には NAS の
  Tailscale のアドレス（100.x）を書く。サーバは `tailscale up --accept-dns=false --shields-up`（サーバの DNS を変えず、tailnet から
  サーバへは入らせない）。Tailscale のアクセス制御で、サーバから届く先を NAS の SFTP のポートだけに絞る。
  - Synology の Tailscale パッケージ（DSM 7、userspace networking）は、tailnet からの接続を NAS の中で **127.0.0.1 から** 来たものとして
    渡す。authorized_keys に `from=` を付けるなら `from="127.0.0.1,100.64.0.0/10"`（`100.64.0.0/10` だけだと `Refused by key options`）。
    DSM の自動ブロックの許可リストには 127.0.0.1 を入れられない。
  - DSM でユーザーホームを有効にし、送り先のユーザー（アプリの権限は SFTP だけ、共有フォルダ 1 つだけ読み書き）の
    `~/.ssh/authorized_keys` を置く（ホーム 755・`.ssh` 700・ファイル 600、持ち主はそのユーザー）。管理者の SSH が使えなければ、
    コントロールパネルの「タスクスケジューラ」で root のユーザー指定のスクリプトとして 1 回動かせばよい。SFTP のパスは共有フォルダ名から
    （`sftp:USER@100.x.y.z:/共有フォルダ/サーバ名`）。共有フォルダのごみ箱は切る（`prune` で消したファイルがたまる）。
    巻き戻しの備えは Btrfs のスナップショット（Snapshot Replication）で。

**別の機械での復元のリハーサル**（Nextcloud を止める前に必ず 1 回。その後は半年に 1 回）：サーバとは別の機械（手元の Mac・研究室の PC）で、
サーバの外のリポジトリから戻せることを確かめる。サーバの中の `restore-rehearsal.sh` と違い、サーバのディスクを使わない。

```sh
git clone <repo> taylis && cd taylis/infra
cp .env.example .env               # パスワードは何でもよい (使い捨ての compose)。WORKSPACE_NAME は "…" で囲む
cp offsite.conf.example offsite.conf   # サーバと同じ RESTIC_REPOSITORY。パスワードは控えから、この機械のファイルに
#   SFTP なら、この機械の鍵も送り先に入れる (OFFSITE_SSH_KEY / OFFSITE_SSH_KNOWN_HOSTS をこの機械のものに)
#   ディスクなら、そのディスクをこの機械につなぐ
./offsite-backup.sh snapshots
REHEARSAL_DIR=/Volumes/大きなディスク/rehearsal ./offsite-rehearsal.sh latest
```

`offsite-rehearsal.sh` は、スナップショットを戻し（すべてのチェックサムを確かめる）、使い捨ての compose（`taylis-offsite-rehearsal`、ポートを出さない）に
`restore.sh` で入れ、`verify-attachments`（欠けたオブジェクト 0）・`drive-usage --verify`（ずれ 0）を通し、件数（人・メッセージ・添付・ドライブの項目と
ファイルと大きさ）をバックアップの `counts.txt` と比べて `REHEARSAL OK` を出し、片付ける（`KEEP=1` で残す）。ディスクはバックアップ 1 つ分の
2 倍（戻した写しと compose のボリューム）要る。かかった時間も出るので控えておく。

**時間の目安**：手元の Mac（SSD）で 1.3 GB の restic の戻しが 6 秒、`restore.sh` が 13 秒。100 GB なら、読み書きの速さが 100〜200 MB/s の
ディスクで戻しと `restore.sh` がそれぞれ 10〜20 分、SFTP の送り先から戻すなら回線の速さ（1 Gbps で 15 分ほど、100 Mbps で 2.5 時間ほど）で決まる。
サーバの中の `backup.sh` は、変わらない夜ならオブジェクトの一覧とハードリンクだけ（20,020 ファイルで 1 秒。前の版は 16 秒）。

## Nextcloud からの移行 (M164)

研究室の Nextcloud のファイルを「ドライブ」へ移す（docs/DRIVE.md §15、§24）。`import-nextcloud` は Nextcloud を読むだけで、Nextcloud には
何も書かない。何度でも実行でき、2 回目からは変わったものだけを移す（変わったファイルは新しい版になる）ので、Nextcloud を使い続けながら
リハーサル・本番・切り替えの日の差分、と分けて流せる。

**利用者に用意してもらうもの**：

1. Nextcloud の URL と、移すファイルを持っている（または共有されている）Nextcloud のアカウント。そのアカウントで「設定 → セキュリティ →
   アプリパスワード」を作ってもらう（ログインのパスワードではない。移行が終われば消せる）。**または** Nextcloud のサーバの
   `data/<user>/files` の写し（Nextcloud のサーバに入れる人が `rsync -a` で取る。共有されたフォルダは入らない）。
2. サーバの外のバックアップ先（前の節）：SFTP の機械のホスト・アカウント・パス、またはマウントするディスクの場所。
3. 対応表を一緒に決める時間（`--list-shares` と `--dry-run` の表を見ながら）。

**0. 先に Taylis で作るもの**：移す先のチャンネル（教員だけ・M2 だけなどは非公開チャンネル）とメンバー、マイドライブに移す人のアカウント。
無いチャンネル・人を対応表に書くと、実行は何も書かずに止まる。容量の上限（`DRIVE_TOTAL_QUOTA_BYTES`）はディスクの空きを見て決めておく。

**1. 共有の一覧と対応表**（サーバで root。compose の組み合わせは「Notion からの移行」と同じく、動いている版に合わせる）：

```sh
cd /srv/chikuwachat/infra
install -d -m 700 /srv/chikuwachat/import
read -rs P && printf '%s\n' "$P" > /srv/chikuwachat/import/nextcloud-app-password && unset P   # アプリパスワードを貼って Enter
chmod 600 /srv/chikuwachat/import/nextcloud-app-password
export CHIKUWA_SERVER_IMAGE=$(docker inspect chikuwachat-app-1 --format '{{.Config.Image}}')
export CHIKUWA_WEB_IMAGE=$(docker inspect chikuwachat-caddy-1 --format '{{.Config.Image}}')
NC=(docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml -f docker-compose.behind-proxy.yml --profile proxy
    run --rm -T --no-deps --user root -e RUN_MIGRATIONS=false -v /srv/chikuwachat/import:/import app
    python -m app.cli import-nextcloud --webdav https://<nextcloud>/remote.php/dav/files/<user>/ --webdav-user <user>
    --webdav-password-file /import/nextcloud-app-password)
"${NC[@]}" --list-shares | tee /srv/chikuwachat/import/nextcloud-shares.txt
```

（パスワードはコマンドの引数に書かない：シェルの履歴と `ps` に残る。`import-nextcloud` はファイルか環境変数からだけ読み、ログに出さない。）
表の「by me」は共有したもの、「with me」は共有されたもの（WebDAV の木に出るので、要るなら対応表に書く）。公開リンクは引き継げない：
要るものだけ、移した後に Taylis で作り直して相手に新しい URL を送る。表を見ながら `/srv/chikuwachat/import/nextcloud-map.toml` を書く
（形は docs/DRIVE.md §15.2、`infra/` の外に置く）：

```toml
[[map]]
source = "/研究室共有"
target = "workspace:/"

[[map]]
source = "/研究室共有/教員"
target = "channel:faculty:/"

[[skip]]
source = "/研究室共有/古いバックアップ"
```

**2. 試し読み**（何も書かない）：

```sh
"${NC[@]}" --map /import/nextcloud-map.toml --actor admin --user <nextcloud の人>=<taylis の人> --dry-run \
  | tee /srv/chikuwachat/import/nextcloud-dry-run.txt
```

表の見方：`counts`（`files new`・`files new version`・`files unchanged`・`folders new`・`folders linked`（Taylis にある同じ名前のフォルダに入れる））、
`sizes`、`per location`（場所ごとの今の使用量・足す量・上限。超えるものは `OVER QUOTA`）、`names that change`（大文字小文字だけ違う名前・
使えない名前 →「名前 (1)」）、`not in the mapping`（対応の無いフォルダとファイル、大きさつき：**黙って捨てない**。要るなら対応表に足す）、
`skipped`（`[[skip]]`・大きすぎる・Taylis で消したもの）、`Nextcloud owners without --user`。**この表を利用者と見て、対応表を決める。**

**3. リハーサル（写しで）**：本番のサーバに入れる前に、使い捨ての compose（別の機械、またはサーバでも `-p` を変えてポートを出さないもの）に
同じコマンドを `--dry-run` 無しで流し、Desktop / Web で中身・名前・更新日時を確かめ、かかった時間を測る（100 GB の目安を出すため）。
Nextcloud のデータディレクトリの写しで試すなら `--webdav …` の代わりに `--data-dir /import/nextcloud-data/<user>/files`
（`/srv/chikuwachat/import` を Taylis のディスクとは別のディスクに置く。同じディスクだと Nextcloud・写し・ドライブで 3 倍になる、§15.4）。

**4. 本番の移行**（夜に、Nextcloud は使い続けたまま）：

```sh
"${NC[@]}" --map /import/nextcloud-map.toml --actor admin --user <nextcloud の人>=<taylis の人> \
  | tee /srv/chikuwachat/import/nextcloud-run-1.txt
# 大きいときは --limit-bytes 200G を付けて毎晩分けて流す (止まったら同じコマンドで続きから。Ctrl-C でも続きから)
```

- 1 ファイルごとに確定するので、止まっても（Ctrl-C・接続の切れ・サーバの再起動）同じコマンドで続きから。途中のマルチパートは Ctrl-C なら
  取りやめ、強制終了なら drive の周期ジョブが 24 時間後に片付ける。読めなかったファイルは `failed` に出て、次の実行でもう一度試す。
- プレビューはまだ作らない（チャットのプレビューを待たせないため）。移した後の夜に少しずつ作る：
  `… app python -m app.cli generate-previews --drive --limit 500`（「more files are left」ならまた。チャットの添付が待っていれば先に通す）。
- 画像のサムネイルと動画のポスターは、サーバの media loop が 1 件ずつ作る（数千枚なら数時間）。
- ファイルの中身の検索（docs/DRIVE.md §29）も media loop が空いた時に読み進める。一晩で済ませるなら、プレビューの後に
  `… app python -m app.cli drive-index --limit 1000`（「more files are left」ならまた）。

**5. 切り替えの日**：

1. 利用者に「この時刻から Nextcloud は読むだけ」と知らせ、Nextcloud の共有を読むだけにする（または保守モード：`occ maintenance:mode --on` は
   WebDAV も止めるので、差分を流した後に）。
2. 差分を流す：4. と同じコマンド（変わったファイルは版、増えたものは新しく、Nextcloud で消したものは Taylis に残して表に出す）。
3. **件数と大きさを比べる**：もう一度 `--dry-run` を流し、`files new` 0・`files new version` 0・`failed` 無しで、`files unchanged` が
   `nextcloud: files in the mapping` と同じなら、対応表が覆う Nextcloud のファイルはすべて同じ大きさ・更新日時で Taylis にある。合計の大きさは
   `sizes` の `nextcloud: files in the mapping`。Taylis 側は管理 →「ドライブ」の使用量（古い版・ゴミ箱を含む）と、
   `drive-usage --verify`（ずれ 0）。Nextcloud 側の合計は Nextcloud の「設定 → 使用量」か `occ files:scan` の件数と比べる。
4. Nextcloud のアプリパスワードを消し、`/srv/chikuwachat/import` を消す（`rm -rf`。パスワードと表にファイル名が入っている）。

**6. Nextcloud を止める条件**：次の 3 つがそろうまで **Nextcloud を止めない（消さない）**。

- 移した後の `backup.sh` と `offsite-backup.sh backup` が成功している（ドライブの中身がサーバの外に 1 組ある）。
- そのスナップショットを、**別の機械で** `offsite-rehearsal.sh` で戻して `REHEARSAL OK` になった（前の節）。
- 3. の比べ方で、件数と大きさが合っている。

止めた後も、Nextcloud のデータ（と版・ゴミ箱）はしばらく（例：3 か月）読むだけで残し、版の履歴が要ったときに取り出せるようにする
（版とゴミ箱は移さない、§15.3）。

## 実機での動作確認 (iPhone)

前提: `apps/ios/project.yml` の `DEVELOPMENT_TEAM` で自動署名できること (Xcode にそのチームの Apple ID を
追加済み)、iPhone がデベロッパモード有効 (設定 → プライバシーとセキュリティ → デベロッパモード) で Mac を
信頼していること。

1. **サーバを LAN に公開する。** 開発用 compose は既定で localhost にしか公開しないので、`app` だけ作り直す。
   元に戻すときは `APP_BIND` を付けずに同じコマンドを実行する。

   ```
   cd infra && APP_BIND=0.0.0.0 docker compose up -d app
   ipconfig getifaddr en0        # Mac の LAN アドレス。アプリのサーバ URL に使う
   ```

   macOS のファイアウォールが有効なら Docker への着信を許可する。
2. **UDID を確認する。** USB か同じ Wi‑Fi で接続し `xcrun devicectl list devices` を見る (`physical` の行)。
3. **ビルドして入れる。** Xcode でプロジェクトを開き、対象に iPhone を選んで ▶ でもよい。

   ```
   cd apps/ios && xcodegen generate
   xcodebuild -scheme ChikuwaChat -destination "id=<UDID>" -allowProvisioningUpdates -derivedDataPath build build
   xcrun devicectl device install app --device <UDID> build/Build/Products/Debug-iphoneos/ChikuwaChat.app
   xcrun devicectl device process launch --device <UDID> jp.chikuwachat.ios
   ```

   初回は iPhone 側で「信頼されていないデベロッパ」と出るので、設定 → 一般 → VPN とデバイス管理 で信頼する。
4. **ログインする。** サーバ URL は `http://<Mac の IP>:8000`。ユーザーは既存の開発ユーザーか、
   `docker compose exec -T app python -m app.cli create-user --username <名前> --display-name <表示名>` で追加する
   (初回ログインでパスワード変更を求められる)。Info.plist の ATS は自宅 LAN 向けに平文 HTTP を許可している。
   本番は Caddy の TLS を使う。
5. **プッシュを試す。** Xcode から入れたビルドは `aps-environment = development` なので、端末は
   `push_environment = sandbox` で登録される。まず配線だけ確かめるなら
   `docker compose exec -T app python -m app.cli push-test --user <iPhone のユーザー>` で、`sent` と出れば
   鍵・環境・トークンは正しい (キューを通らないので `push_deliveries` には残らない)。
   実際の流れは **別のユーザー** から送る: iPhone のユーザーとは別のユーザーで Desktop にログインし、
   iPhone をバックグラウンドにして DM を送る (チャンネルならメンション)。次の場合は仕様として届かない
   (PUSH_NOTIFICATIONS.md §4): 自分の投稿、iPhone のユーザーが Desktop でも操作中 (60 秒以内にアクティブ)、
   すでに既読、通知レベルが none / ミュート中。届かないときは `docker compose logs app | grep -i apns` と
   `push_deliveries` 表を見る。`BadDeviceToken` は環境の不一致 (sandbox / production)、
   `InvalidProviderToken` は Key ID / Team ID / 鍵の不一致。
6. **見るところ**: ログイン → チャンネル一覧 → Desktop との送受信 → バックグラウンド中の通知とタップ →
   アプリを再起動してキャッシュが先に出て再同期されること → 機内モードにして送信し、復帰後に届くこと。
