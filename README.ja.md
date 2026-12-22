# Taylis

[English](README.md)

Taylis（テイリス）は、大学の研究室のためのセルフホスト型ワークスペースです。研究室が自分たちでサーバを用意して
動かし、Windows・macOS・iOS・Android のアプリと、ブラウザから使います。チャンネル・スレッド・DM に加えて、
在室状況、週報の提出管理、学生の作業メモ（Times）、確認ボタン付きのお知らせ、締切・タスク・カレンダー、
研究室のファイルと写真を置くドライブ、備品の貸し出しなど、研究室で毎日使う道具をひとつにまとめています。

**ドキュメント：<https://kanotown.github.io/taylis/>**（使い方ガイド・管理者ガイド・サーバの立て方・仕組み）。
サイトの原稿は [website/](website/) にあります。

（旧名は「ChikuwaChat」です。バンドル ID・パッケージ名・`chikuwachat://` の URL スキームなど、内部の識別子には古い名前が残っています。）

> **サポートの保証はありません。** Taylis は作者が自分たちで使うために開発し、そのままの形で公開しています。
> Issue やプルリクエストは歓迎しますが、対応・修正・今後の予定はお約束できません。[CONTRIBUTING.md](CONTRIBUTING.md) をご覧ください。

<p>
  <img src="docs/images/chat.png" alt="Taylis のデスクトップ版：スレッドを開いたチャンネル。リアクションと、サイドバーの未読のチャンネル（デモのデータ）" width="75%">
  <img src="docs/images/iphone-chat.png" alt="iPhone のチャンネル（デモのデータ）" width="21.5%">
</p>

## 主な機能

研究室のための機能：

<p>
  <img src="docs/images/desktop.png" alt="Taylis のデスクトップ版：在室状況のボード（在室・学内・学外・帰宅の人。デモのデータ）" width="75%">
  <img src="docs/images/lab/widgets.jpg" alt="iPhone のホーム画面の Taylis のウィジェット：今日の予定・締切、未読、在室状況（デモのデータ）" width="21.5%">
</p>

- 在室状況：在室・学内・学外・帰宅をワンタップで。誰が研究室にいるかひと目でわかり、ホーム画面のウィジェットからも
  変えられます。部屋が複数のキャンパスにある研究室では、人数を場所ごとに出せます
- 週報：毎週スレッドが立ち、締切までに誰が提出したかがわかります
- Times：学生ごとの作業メモのチャンネルを、ひとつのフィードで読めます。指導教員は自動でフォローし、まだ参加していない times にはまとめて参加できます
- 確認依頼：大事なお知らせに確認ボタンを付け、まだ読んでいない人がわかります
- 締切のカウントダウン、タスク、繰り返しの予定と iCal に対応したカレンダー（チャンネルの予定は追加をチャンネルに
  知らせます）
- 共有の機材やソフトウェアのライセンス枠の、時間単位の予約と順番待ち
- 備品の貸し出し：研究室の PC・カメラ・本を、メンバーが自分で借りて返します。返す日の知らせ、教員の許可の確認、
  CSV の取り込み・書き出し、印刷できる QR のラベル
- 学年・指導教員つきの名簿（`@m1` のようなメンション）
- ホーム画面のウィジェット（iOS・Android）：在室状況、未読・メンション、今日の予定・締切

| 在室状況 | 週報 | Times（作業メモ） | 確認依頼 |
| :---: | :---: | :---: | :---: |
| <img src="docs/images/lab/attendance.jpg" alt="在室状況：在室・学内・学外・帰宅の人（デモのデータ）" width="160"> | <img src="docs/images/lab/weekly-report.jpg" alt="週報のスレッド：提出数と締切（デモのデータ）" width="160"> | <img src="docs/images/lab/times.jpg" alt="Times のフィード：学生の作業メモの一覧（デモのデータ）" width="160"> | <img src="docs/images/lab/acknowledge.jpg" alt="確認ボタン付きのお知らせと、確認した人数（デモのデータ）" width="160"> |

チャットとワークスペース（いちばん上の画面）：

- 公開・非公開のチャンネル、DM、グループ DM（デスクトップ版・ブラウザ版は、アイコン列の「DM」で直近の DM の一覧と検索）
- デスクトップ版・ブラウザ版は、場所ごとにアイコン列・サイドバー・「その他」の置き場所を各人が選べます。管理者はワークスペースの既定の置き場所を決められます。場所のリンク（右クリック →「リンクをコピー」）はメッセージから（スマートフォンのアプリでも）その場所を開き、チャンネル一覧はどの画面でもアイコン列だけにたためます
- 誰かが参加したり追加されたりすると、チャンネルに 1 行のお知らせが出ます。新しいアカウントは既定のチャンネルに入るので、
  新しい人が来たことがみんなにわかります
- 管理者は複数のチャンネルを 1 つに統合できます。メンバーはゲストも含めてまとまり、元のチャンネルは過去ログを残して
  アーカイブされます
- スレッド、リアクション、メンション、編集と削除。未読の位置は端末の間で同期します
- 確実な配送：サーバでの順序付け、再送しても重複しない送信、再接続後の取りこぼしの回収（WebSocket + REST、
  [docs/SYNC_PROTOCOL.md](docs/SYNC_PROTOCOL.md)）
- APNs（iOS）と FCM（Android）によるプッシュ通知。トランザクショナル・アウトボックスから送ります。
  自分の鍵を持たないサーバも、公開の中継で公式のアプリに決まった文の通知を送れます（試験提供）
- 日本語と英語の全文検索（PostgreSQL + PGroonga）、スマートフォンの「検索」のタブ、新しい DM の相手を名前で検索
- S3 互換のオブジェクトストレージへのファイル添付（標準は versitygw）。動画（デスクトップ版は音声も）はその場で再生でき、
  GIF アニメーションはスマートフォンでも再生されます
- ドライブ：研究室・チャンネル・自分のドライブ。大きなファイルの再開できるアップロード、バージョン履歴、学外の人への
  共有リンク、PDF や Office の中身の検索
- チャンネルに投稿したファイルは自動でそのチャンネルのドライブに入り、添付の上限を超えるファイルはドライブに上げて
  リンクで投稿できます
- 写真のアルバム（ドライブのフォルダ）：撮影日順のグリッド、スライドショー、HEIC に対応、学外への共有リンクは既定で
  縮小した写真だけ（位置情報なし）
- Canvas（共有の文書）、ドキュメント（Wiki）、ワークフロー、カスタム絵文字とスタンプ
- Google でのログイン：組織のアカウントと、招待した人の個人のアカウント（卒業生向け）。iPhone / iPad では
  Sign in with Apple も使えます
- 招待、復帰リンク、ゲスト。管理者がゲストにも開いたチャンネルには、ゲストが自分で参加できます。招待で入ってきた人を、
  管理者が取り込みで残っていた昔のアカウントにまとめられます
- 1 つのアプリで複数のサーバを切り替え。ワークスペースごとにテーマの色（6 色、スマートフォンはダークを真っ黒にも）
- Mattermost と Slack のエクスポートの取り込み、Notion からの定期の同期（毎日か毎時）
- iPhone / iPad の録音と文字起こし：ミーティングを端末の中で文字にして会話に投稿します（音声は端末の外に出ません）
- 必要に応じて AI のボット：メンションへの返答、要約、過去のメッセージへの質問、文字起こしからの議事録
- AI の仕事：だれでも自分の言葉でボットに頼め、1 回だけ・毎日・毎週・毎月に答えがボットとの DM かチャンネルに届きます（タスク・予定・リマインダーも作れる）
- AI の定期の仕事（新しい論文のピックアップなど）。チャンネルのメンバーも作れます。論文はドキュメントのデータベースにも足せ（チャンネルに投稿せず、データベースにだけ足すことも）、領域とテーマはその選択肢から AI が選びます。デスクトップと Web ではアイコン列の「関連研究」にそのデータベースと仕事がまとまります
  （[docs/AI.md](docs/AI.md)）
- 外部サイトの門番：別のサーバーにあるメンバーのサイト（Hugo の週報など）を Taylis のアカウントを持つ人だけが読めるように。外部にも公開するかは持ち主がスイッチ 1 つで切り替え、アカウントのない特定の人には相手ごとの共有リンクを送れます（[docs/SITE_GATE.md](docs/SITE_GATE.md)）
- バックアップと復元のスクリプト、リリースのタグからの自動デプロイ

機能ごとの説明はドキュメントの [機能](https://kanotown.github.io/taylis/features/) のページにあります。

## 構成

モジュラーモノリスです。**FastAPI**（Python）+ **PostgreSQL** と **PGroonga** + **versitygw**（S3 互換の
オブジェクトストレージ）を Docker Compose で動かし、Caddy（または既存のリバースプロキシ）の後ろに置きます。
Redis・Kafka・Kubernetes は使いません。詳しくは [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) をご覧ください。

## サーバを立てる

Docker Engine と compose プラグインの入った Linux サーバ（2 vCPU / メモリ 4 GB 以上）と、そのサーバを指す
ドメイン名（ポート 80 と 443 を開けたもの）が必要です。

```sh
git clone https://github.com/kanotown/taylis.git /srv/chikuwachat
cd /srv/chikuwachat/infra
cp .env.example .env && chmod 600 .env     # SECRET_KEY, POSTGRES_PASSWORD, S3_SECRET_KEY, CHAT_DOMAIN を設定
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile proxy up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec app python -m app.cli create-admin --username admin
```

ブラウザで `https://<CHAT_DOMAIN>/` を開くか、デスクトップやスマートフォンのアプリにその URL を入れてください。
バックアップと復元、プッシュ通知（APNs / FCM）の設定、既存のリバースプロキシの後ろでの運用、自動デプロイ、
取り込みについては [infra/README.md](infra/README.md) に書いてあります。

まず架空のデータで試すなら、[infra/demo/README.md](infra/demo/README.md) の手順で手元にデモのワークスペース
（「Taylis デモ研究室」、`python -m app.cli seed-demo`）を立てられます。

## アプリ

| アプリ | 技術 | 備考 |
| --- | --- | --- |
| ブラウザ | React（サーバが配信） | `https://<CHAT_DOMAIN>/` |
| デスクトップ | Tauri 2 + React | Windows と macOS。[リリース](https://github.com/kanotown/taylis/releases/latest)から入れ、アプリ内で更新 |
| iOS | SwiftUI | [App Store](https://apps.apple.com/app/id6816679366)。APNs でプッシュ。Xcode でビルド（[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)） |
| Android | Jetpack Compose | [Google Play](https://play.google.com/store/apps/details?id=jp.chikuwachat.android)。FCM でプッシュ。Gradle でビルド |

どのアプリも、同じ API（[openapi/openapi.json](openapi/openapi.json)）でサーバとやり取りします。

## 開発

- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)：開発環境、チェックのコマンド、フォークでのビルド
- [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md)：マイルストーン。残りは [docs/BACKLOG.md](docs/BACKLOG.md)
- 設計の文書は、ほとんど日本語で `docs/` にあります

**管理者に見えるもの**：メンバーでない管理者は、アプリから非公開チャンネルや DM を読めません。ただし、サーバ・
データベース・バックアップにアクセスできる人は、技術的にはすべてのメッセージを読めます。利用者にそのことを伝え、
管理者やサーバの担当を誰にするかを考えてください（[docs/LAB.md](docs/LAB.md) J）。

## セキュリティ

脆弱性は、公開の場ではなく非公開で報告してください。[SECURITY.md](SECURITY.md) をご覧ください。

## ライセンス

ソースコードは [Apache License 2.0](LICENSE) です。同梱している第三者のデータは
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) にまとめています。

「Taylis」の名前とリスのアイコン・ロゴは、Apache License の対象**外**です。フォークでは別の名前とアイコンを
使ってください。[TRADEMARKS.md](TRADEMARKS.md) と [NOTICE](NOTICE) をご覧ください。
