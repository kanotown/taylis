---
title: 意味検索
description: 語が一致しなくても意味の近いメッセージを探す、サーバの中で動く小さなモデルの設定
---

# 意味検索

語が一致しなくても、意味の近いメッセージを見つけられるようにします（例：「GPU の予約どうするの」で「機材予約チャンネルで
A100 の枠を取ってください」が見つかる）。文をベクトルにする小さなモデル（[cl-nagoya/ruri-v3-30m](https://huggingface.co/cl-nagoya/ruri-v3-30m)、
Apache-2.0）をサーバの CPU で動かします。**検索の語もメッセージも、外の API には送りません。**

**既定はオフです。** メモリと CPU を使うので、サーバを動かす人が決めます。

!!! note "アプリの画面"
    この版ではサーバの準備（モデルの取得とメッセージの索引）だけが入ります。検索画面の「意味の近いメッセージ」と、
    「AI に聞く」での利用は、次の版からです。

## 設定

| 変数（`infra/.env`） | 内容 | 既定 |
| --- | --- | --- |
| `SEMANTIC_SEARCH_ENABLED` | `true` でオンにします。オフのサーバはモデルを取らず、読み込みもしません | `false` |
| `SEMANTIC_MODEL` | 使うモデル。ほかに `intfloat/multilingual-e5-small` を選べます。替えると全部のメッセージを埋め込み直します | `cl-nagoya/ruri-v3-30m` |
| `SEMANTIC_MODEL_DIR` | モデルのファイルの置き場所（compose ではボリューム `models-data`） | `/data/models` |
| `SEMANTIC_THREADS` | モデルが使う CPU のスレッドの数 | `2` |

## オンにする

1. `infra/.env` に `SEMANTIC_SEARCH_ENABLED=true` を足します。
2. app を作り直します（自動デプロイなら次のリリース、手で動かしているなら `docker compose ... up -d app`）。
3. 最初の起動で、決めた版のモデル（約 150 MB）を Hugging Face から 1 回だけ取り、大きさと SHA-256 を確かめて置きます。
   そのあと、新しいメッセージから順に索引を作ります。ログに `semantic search ready` と出れば検索できます。既存のメッセージの
   索引が終わると `the backlog is done` と出ます。

## ネットに出られないサーバ

インターネットにつながる別のマシンの Taylis（同じ版）でモデルを取り、そのフォルダ（`cl-nagoya--ruri-v3-30m`）をネットに出られない
サーバの同じ場所にコピーします。サーバは起動時に、同じように大きさと SHA-256 を確認します。

```sh
# つながるマシンで（オフのままでも使えます）
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec app \
  python -m app.cli semantic-fetch-model --dir /data/models
docker compose -f docker-compose.yml -f docker-compose.prod.yml cp \
  app:/data/models/cl-nagoya--ruri-v3-30m ./cl-nagoya--ruri-v3-30m
# ネットに出られないサーバで（フォルダを持ってきてから）
docker compose -f docker-compose.yml -f docker-compose.prod.yml cp \
  ./cl-nagoya--ruri-v3-30m app:/data/models/
```

モデルを取れないあいだも、チャットとふつうの検索はそのまま使えます（意味検索だけが「準備中」になり、10 分ごとにやり直します）。

## メモリと CPU

- app のメモリが **0.6〜0.8 GB** 増えます（モデル・tokenizer・ベクトル。ベクトルは 10 万件で 30 MB ほど）。
  空きメモリの少ないサーバではオンにしないでください。
- 索引を作る間、CPU を `SEMANTIC_THREADS` 個まで使います。1 件の埋め込みは数 ms で、10 万件なら CPU によって数分〜数十分です。

## データの置き場所

- ベクトルは PostgreSQL（`message_embeddings`）に入り、いつものバックアップに含まれます。メッセージを消すとベクトルも消えます。
- モデルのボリュームはバックアップ不要です（消えても次の起動で取り直します）。

詳しくは [docs/SEMANTIC_SEARCH.md](https://github.com/kanotown/taylis/blob/main/docs/SEMANTIC_SEARCH.md) をご覧ください。
