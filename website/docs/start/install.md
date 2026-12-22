---
title: アプリを入れる
description: Windows・macOS のデスクトップ版、ブラウザ版、iPhone・Android のアプリの入れ方と更新
---

# アプリを入れる

Taylis はパソコンでもスマートフォンでも使えます。どのアプリでも、同じアカウントで同じ会話を読めます。どこまで読んだかも
端末の間でそろいます。

| アプリ | 入手方法 | 向いている使い方 |
| --- | --- | --- |
| Windows / macOS（デスクトップ版） | 下の [ダウンロードのボタン](#desktop) からインストーラをダウンロード | 毎日使うパソコン。通知がいちばん確実です |
| ブラウザ版 | インストールは不要。サーバの URL をブラウザで開く | 共用のパソコン、ちょっと見るとき |
| iPhone / iPad | [App Store](https://apps.apple.com/app/id6816679366) | 外出先、プッシュ通知 |
| Android | [Google Play](https://play.google.com/store/apps/details?id=jp.chikuwachat.android) | 外出先、プッシュ通知 |

## デスクトップ版（Windows / macOS） { #desktop }

<div class="download" markdown data-others-label="ほかの端末">

[:fontawesome-brands-apple: macOS 版をダウンロード](https://github.com/kanotown/taylis/releases/latest/download/Taylis-macOS.dmg){ .md-button .md-button--primary data-os="mac" }
[:fontawesome-brands-windows: Windows 版をダウンロード](https://github.com/kanotown/taylis/releases/latest/download/Taylis-Windows-setup.exe){ .md-button .md-button--primary data-os="windows" }
[:fontawesome-brands-app-store-ios: App Store（iPhone・iPad）](https://apps.apple.com/app/id6816679366){ .md-button data-os="ios" }
[:fontawesome-brands-google-play: Google Play（Android）](https://play.google.com/store/apps/details?id=jp.chikuwachat.android){ .md-button data-os="android" }

</div>

1. 上のボタンで、使っているパソコンに合うインストーラをダウンロードします（このページを開いた端末に合うものが
   いちばん上に出ます）。
    - **macOS**：`Taylis-macOS.dmg`（Apple シリコンと Intel のどちらでも動きます）
    - **Windows**：`Taylis-Windows-setup.exe`（64 ビットの Windows 10・11）
    - 以前の版と、管理者が配るときの `.msi` は [GitHub のリリース](https://github.com/kanotown/taylis/releases) にあります。
2. インストールします。
    - **macOS**：`.dmg` を開き、Taylis のアイコンを「Applications」へドラッグします。
    - **Windows**：`.exe` を開き、画面に従います。「Windows によって PC が保護されました」と出たときは、
      「詳細情報」→「実行」を選びます。
3. Taylis を開き、「サーバ URL」にサーバの URL を入れてログインします（[ログイン](../guide/login.md)）。

### 新しいバージョンへの更新

デスクトップ版は、起動したときと 6 時間ごとに新しいバージョンを確かめます。新しいバージョンがあると「新しいバージョンがあります」と出るので、
**「更新して再起動」** を押してください。設定 →「このアプリについて」→「アップデートを確認」でもすぐに確かめられます。

!!! tip "ウィンドウを閉じても通知は届きます"
    デスクトップ版は、ウィンドウを閉じても裏で動き続けて通知を出します。完全に終了するには、macOS は ++cmd+q++、
    Windows は通知領域の Taylis のアイコンを右クリックして「終了」です（[通知の設定](../guide/notifications.md)）。

## ブラウザ版

サーバの URL（例：`https://chat.example.ac.jp/`）を Chrome・Safari・Edge・Firefox で開き、ログインします。
デスクトップ版と同じ画面で、サーバが更新されると自動で新しいバージョンになります。

- 通知は、そのタブを開いている間だけ届きます。
- スマートフォンのブラウザでも使えますが、通知を受け取るにはアプリのほうが向いています。

## スマートフォン（iPhone・iPad・Android）

Android は [Google Play](https://play.google.com/store/apps/details?id=jp.chikuwachat.android) から、iPhone・iPad は [App Store](https://apps.apple.com/app/id6816679366) から入れ、サーバの URL でログインします。

<div class="screens" markdown>
![iPhone のホーム。未読のある会話とタイルが並ぶ（デモのデータ）](../assets/screens/ios-home.jpg){ .phone }
![iPhone の会話の画面（デモのデータ）](../assets/screens/ios-conversation.jpg){ .phone }
![Android のホーム（デモのデータ）](../assets/screens/android-home.jpg){ .phone }
![Android の会話。メンション、タスク、ワークフローからの案内（デモのデータ）](../assets/screens/android-conversation.jpg){ .phone }
</div>

- 画面の下に「ホーム」「DM」「通知」「検索」「自分」の 5 つのタブがあります。設定は「自分」の中です。
- iPad と Android のタブレットでは、一覧・会話・スレッドを横に並べた広い画面になります。
- 初めてログインしたときに通知の許可を求められたら、「許可」を選んでください。

### TestFlight のベータ版を使っている方へ { #testflight }

2026 年 12 月に App Store での配信を始めるまでは、Apple の TestFlight でベータ版を配っていました。ベータ版は配ってから
90 日で使えなくなるので、[App Store](https://apps.apple.com/app/id6816679366) から Taylis を入れてください。

!!! note "自分たちで立てたサーバとストア版のアプリ"
    ストア版のアプリは、どの Taylis サーバにもログインできます。自分たちで立てたサーバからのプッシュ通知は、
    管理者が公開の中継を使う設定にすると、「新しいメッセージがあります」という合図だけが届きます（試験提供）。設定して
    いないサーバでは、アプリを開いている間だけ通知が出ます。デスクトップ版の通知はどのサーバでも届きます。詳しくは [プッシュ通知](../self-hosting/push.md) をご覧ください。
