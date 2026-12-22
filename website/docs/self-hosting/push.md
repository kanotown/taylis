---
title: プッシュ通知
description: 公式のアプリに中継で通知を送る、または自分の鍵（APNs / FCM）で送る
---

# プッシュ通知

設定しなくても Taylis は動きます（スマートフォンのアプリは、開いている間だけ通知を出します）。デスクトップ版と
ブラウザ版はプッシュを使わないので、この設定は要りません。

スマートフォンに送る方法は 2 つあり、どちらか一方を選びます。

| | 公開の中継 | 自分の鍵 |
| --- | --- | --- |
| 使うアプリ | 公式のアプリ（App Store・Google Play） | 自分でビルドしたアプリ |
| 用意するもの | なし（設定を 1 行） | Apple Developer Program、Firebase のプロジェクト |
| 通知の文 | 「新しいメッセージがあります」などの決まった文 | 送った人の名前とメッセージの抜粋 |
| タップ | ワークスペースが開く | その会話が開く |
| 保証 | なし（試験提供） | 自分の鍵なので自分で管理 |

## 公開の中継（公式のアプリ） { #relay }

APNs と FCM の通知は、アプリを配っている人の鍵でしか送れません。Taylis の作者が動かしている中継
（`https://push.kano-lab.com`）に頼むと、自分で立てたサーバからも、公式のアプリに「新しいものがある」という合図を送れます。
申し込みは要りません。

!!! warning "試験提供です。保証はありません"
    遅れたり届かなかったりすることがあり、予告なく制限したり終了したりすることがあります。届かなくても、アプリを開けば
    メッセージはすべて同期されます。

**必要な版**：サーバ v0.1.133 以降、iOS 1.1.3 以降、Android 1.1.7 以降。古いアプリには届きません。

`infra/.env` に 1 行足して、反映します。

```ini
PUSH_RELAY_PUBLIC=true
```

```sh
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile proxy up -d app
```

- `PUSH_APNS_ENABLED`・`PUSH_FCM_ENABLED`・`PUSH_RELAY_URL` と同時には使えません（サーバが起動しません）。
- サーバから `https://push.kano-lab.com` に出ていけることと、サーバの時計が合っていることが必要です。
- 利用者がアプリでワークスペースを開き直すと、端末が登録されます。設定の「通知」→「テスト通知を送る」で確かめられます
  （届くのは「新しいお知らせがあります」という文です）。
- `SECRET_KEY` を替えると、端末の登録はアプリが次に開かれたときに作り直されます。

### 中継に渡るもの

| 渡るもの | どこから |
| --- | --- |
| 端末の通知用トークン、画面の言語、つなぐサーバの公開鍵 | アプリから |
| 通知の種類（メッセージか、それ以外か）と、アイコンに出す未読の数 | サーバから |
| IP アドレスと時刻 | 両方から（接続の記録） |

**メッセージの本文・送った人・会話やワークスペースの名前は渡りません。** 通知に出るワークスペースの名前は、端末の中に
あるものです。端末のトークンは、自分のサーバには渡りません。サインアウトすると、アプリが中継にも停止を伝えます。

### 上限

続けて届いた知らせは、端末ごとに 10 秒に 1 回へまとめます。中継の側にも上限があり、超えた分は遅れるか、届きません
（今は端末ごとに 1 分 10 回・1 日 500 回、サーバごとに 1 分 300 回・1 日 20,000 回。変わることがあります）。

### 状態を見る

管理 →「設定」の「スマートフォンのプッシュ通知」に、届く端末の数、最後に送った時刻、中継が受け付けないときの理由が
出ます（v0.1.134 以降）。

## 自分の鍵（自分でビルドしたアプリ） { #own-keys }

本文つきの通知を使うには、自分の Apple Developer Program と Firebase のプロジェクトで iOS / Android のアプリを
ビルドし、その鍵をサーバに置きます。改変したアプリを配るときは、名前とアイコンを変える必要があります
（[ライセンス](../license.md)、[docs/DEVELOPMENT.md の「フォークでのビルド」](https://github.com/kanotown/taylis/blob/main/docs/DEVELOPMENT.md)）。

### iOS (APNs)

APNs は .p8 の鍵による認証（token 認証）を使います。証明書は要りません。

1. **App ID の登録**：Apple Developer → Certificates, Identifiers & Profiles → Identifiers →「+」→ App IDs → App。
   Bundle ID を Explicit で決め（例 `jp.example.taylis`）、Capabilities で Push Notifications にチェックします。
2. **認証キーの発行**：Keys →「+」→ Apple Push Notifications service（APNs）にチェック → Register → Download。
    - `.p8` は **一度しかダウンロードできません**。なくしたら Revoke して作り直します。
    - Key ID（10 桁）と、Membership details の Team ID（10 桁）を控えます。
3. **サーバに置く**：`.p8` を `infra/secrets/` に置き（コミットしないでください）、`infra/.env` に書きます。

```ini
APNS_KEY_FILE=./secrets/AuthKey_XXXXXXXXXX.p8
PUSH_APNS_ENABLED=true
PUSH_APNS_KEY_PATH=/run/secrets/apns_key.p8
PUSH_APNS_KEY_ID=XXXXXXXXXX
PUSH_APNS_TEAM_ID=YYYYYYYYYY
PUSH_APNS_BUNDLE_ID=jp.example.taylis
```

Xcode から入れた開発用のビルドは sandbox、TestFlight と App Store のビルドは production の APNs を使います。
サーバは端末ごとに自動で使い分けます。

### Android (FCM)

1. [Firebase のコンソール](https://console.firebase.google.com) でプロジェクトを作ります（Google アナリティクスは不要）。
2. Android のアプリを登録し、`google-services.json` をアプリのビルドに使います（Git には入れません）。
3. プロジェクトの設定 → サービス アカウント →「新しい秘密鍵の生成」で JSON をダウンロードし、
   `infra/secrets/fcm_service_account.json` に置きます（権限 600）。
4. `infra/.env` に書きます。

```ini
FCM_SERVICE_ACCOUNT_FILE=./secrets/fcm_service_account.json
PUSH_FCM_ENABLED=true
PUSH_FCM_SERVICE_ACCOUNT_PATH=/run/secrets/fcm_service_account.json
```

!!! tip "後から鍵を足すとき"
    鍵を置く前に `compose up` していると、Docker がマウント元として **空のディレクトリ**
    （`secrets/fcm_service_account.json/`）を作っていることがあります。`rmdir` してから鍵を置いてください。
    コンテナは uid 10001 で動くので、鍵はそのユーザーが読める持ち主と権限にします。

### 反映と確認

```sh
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile proxy up -d app
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec app \
  python -m app.cli push-test --user hanako --body "hello"
```

`sent` と出れば、鍵・環境・端末のトークンは正しく設定されています。利用者は、アプリの設定の「通知」→
「テスト通知を送る」で自分の端末に届くかを確かめられます（[通知の設定](../guide/notifications.md#test)）。

| エラー | よくある原因 |
| --- | --- |
| `BadDeviceToken`（APNs） | sandbox と production の取り違え |
| `InvalidProviderToken`（APNs） | Key ID・Team ID・鍵の組み合わせの誤り |
| `UNREGISTERED`（FCM） | 端末のトークンが古い（自動で消され、アプリを開くと登録し直されます） |

仕組みは [プッシュ通知の設計](../how-it-works/push.md) をご覧ください。
