---
title: Taylis
description: 研究室や小さなチームのための、自分たちのサーバで動かすチャット
hide:
  - navigation
  - toc
---

<div class="hero" markdown>

![Taylis のアイコン](assets/logo.png){ .hero-icon }

# Taylis（テイリス）

<p class="tagline">研究室や小さなチームのための、自分たちのサーバで動かすチャット</p>

[ダウンロード](#download){ .md-button .md-button--primary data-download-hero="1" }
[サーバを立てる](self-hosting/index.md){ .md-button }
[GitHub](https://github.com/kanotown/taylis){ .md-button }

</div>

Taylis は、大学の研究室のためのワークスペースです。チャンネル・スレッド・DM・検索に加えて、
在室状況、週報の提出管理、学生の作業メモ（Times）、確認ボタン付きのお知らせ、締切・タスク・カレンダー、
研究室のファイルを置くドライブと写真のアルバム、備品の貸し出しなど、研究室で毎日使う道具をひとつにまとめています。

サーバは自分たちで用意して動かします。メッセージやファイルはそのサーバに保存され、会話の記録は自分たちで
管理します。アプリは Windows・macOS・iOS・Android 版と、ブラウザ版があります。

<div class="screens" markdown>
![デスクトップ版の画面。左端に場所のアイコン列、左にチャンネルの一覧、真ん中に会話、右にスレッド（デモのデータ）](assets/screens/web-overview.webp){ .full }
</div>

<div class="screens" markdown>
![iPhone のホーム（デモのデータ）](assets/screens/ios-home.jpg){ .phone }
![iPhone の会話（デモのデータ）](assets/screens/ios-conversation.jpg){ .phone }
![iPhone のアンケート（デモのデータ）](assets/screens/ios-poll.jpg){ .phone }
</div>

<small>画面はすべて架空のデモのデータです。</small>

## 主な特徴

<div class="grid cards" markdown>

-   :material-forum-outline:{ .lg } **チャンネル・DM・スレッド**

    ---

    公開・非公開のチャンネル、DM とグループ DM、スレッド、メンション、リアクション、ピン留め。
    未読の位置はパソコンとスマートフォンの間で同期します。

-   :material-server-outline:{ .lg } **セルフホスト**

    ---

    Docker Compose で 1 台のサーバに立てられます。データの置き場所は PostgreSQL とファイルのディレクトリの
    2 か所だけで、バックアップと復元のスクリプトも付いています。

-   :material-check-decagram-outline:{ .lg } **同期とプッシュ通知**

    ---

    メッセージの順番はサーバが決め、送り直しても重複しません。通信が切れても、再接続のときに足りない分を
    取り寄せます。プッシュ通知は iOS（APNs）と Android（FCM）に対応しています。

-   :material-magnify:{ .lg } **日本語と英語の全文検索**

    ---

    PGroonga による全文検索で、日本語も英語も探せます。送信者・チャンネル・期間で絞り込めます。

-   :material-calendar-check-outline:{ .lg } **研究室で使う機能**

    ---

    ドキュメント（Wiki とデータベース）、アンケートと日程調整、カレンダー、タスクとカンバン、締切、キャンバス、
    Times（作業ログ）、ワークフロー、共有の機材の予約、在室状況。

-   :material-harddisk:{ .lg } **ドライブと写真のアルバム**

    ---

    研究室・チャンネル・自分のドライブに大きなファイルも置けます。バージョン履歴、学外の人への共有リンク、
    PDF や Office の中身の検索。チャンネルに投稿したファイルも自動で入り、行事の写真はアルバムにまとまります。

-   :material-package-variant-closed:{ .lg } **備品の貸し出し**

    ---

    PC・カメラ・本などをメンバーが自分で借りて返す台帳。返す日の知らせ、教員の許可の確認、CSV と QR のラベル。

-   :material-shield-account-outline:{ .lg } **管理と移行**

    ---

    招待リンク、Google（組織・個人）と Apple でのログイン、ゲスト、報告とブロック、アプリからのアカウント削除。
    Slack・Mattermost・Notion からの移行にも対応しています。

</div>

機能の全体は [機能](features.md) のページにまとめています。

## ダウンロード { #download }

Taylis を使うには、所属する組織の Taylis サーバと、管理者が発行したアカウントが必要です。
アプリから新しく登録することはできません。

<div class="download" markdown data-others-label="ほかの端末">

[:fontawesome-brands-apple: macOS 版をダウンロード](https://github.com/kanotown/taylis/releases/latest/download/Taylis-macOS.dmg){ .md-button .md-button--primary data-os="mac" }
[:fontawesome-brands-windows: Windows 版をダウンロード](https://github.com/kanotown/taylis/releases/latest/download/Taylis-Windows-setup.exe){ .md-button .md-button--primary data-os="windows" }
[:fontawesome-brands-app-store-ios: App Store（iPhone・iPad）](https://apps.apple.com/app/id6816679366){ .md-button data-os="ios" }
[:fontawesome-brands-google-play: Google Play（Android）](https://play.google.com/store/apps/details?id=jp.chikuwachat.android){ .md-button data-os="android" }

</div>

<small>macOS 版は Apple シリコンと Intel のどちらの Mac でも動きます。Windows 版は 64 ビットの Windows 10・11 用です。以前の版と管理者向けの `.msi` は [GitHub のリリース](https://github.com/kanotown/taylis/releases) にあります。</small>

| アプリ | 入手方法 |
| --- | --- |
| Windows / macOS | 上のボタンからインストーラをダウンロードしてください。アプリの中から新しいバージョンに更新できます（[アプリを入れる](start/install.md)）。 |
| iOS / iPadOS | [App Store](https://apps.apple.com/app/id6816679366) からインストールしてください。 |
| Android | [Google Play](https://play.google.com/store/apps/details?id=jp.chikuwachat.android) からインストールしてください。 |
| ブラウザ | インストールは要りません。サーバの URL（例：`https://chat.example.com/`）をブラウザで開いてください。 |

サーバを自分たちで立てる方法は [サーバを立てる](self-hosting/index.md) にまとめています。
ソースコードは [GitHub（kanotown/taylis）](https://github.com/kanotown/taylis) で公開しています（Apache License 2.0）。

!!! note "サポートについて"
    Taylis は作者が自分たちで使うために開発し、そのままの形で公開しています。Issue やプルリクエストは歓迎しますが、
    対応・修正・今後の予定はお約束できません。

## はじめての方へ

- **使う人**：[はじめに](start/index.md) でアプリを入れてログインし、[使い方](guide/index.md) で分野ごとの操作を確かめてください。
- **管理者**：[管理者](admin/index.md) で、ユーザーの作成や招待、チャンネルや絵文字の管理を説明しています。
- **サーバを用意する人**：[クイックスタート](self-hosting/quickstart.md) から始めてください。
- **仕組みが気になる人**：[仕組み](how-it-works/index.md) で、同期・通知・検索・セキュリティの考え方を紹介しています。
