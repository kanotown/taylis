# 意味検索（M204〜、2026-12-03）

利用者の要望（2026-12-03）：語が一致しなくても、意味の近いメッセージ（とページ・ファイル）を見つけたい。条件は
「**検索のたびに外の API を使わない**こと」。文をベクトルにするモデルをサーバの中で動かし、ベクトルもサーバの中に置く。

## 1. 決めたこと

| # | 項目 | 決定 | 理由 |
| --- | --- | --- | --- |
| D1 | どこで動かすか | サーバの CPU で、小さな多言語の文埋め込みモデルを ONNX（onnxruntime と tokenizers。PyTorch は入れない）で動かす。外の API は使わない | 利用者の条件。CPU だけで足りる大きさのモデルがある |
| D2 | オン・オフ | **既定はオフ**。サーバの設定 `SEMANTIC_SEARCH_ENABLED=true`（infra/.env）でオンにする。管理画面は状態（オン・索引の進み具合）を見せるだけ | CPU とメモリを使うので、サーバを動かす人が決める。2026-12-03 の決定：**taylis.kano-lab.com だけオン**（12 GB・6 コアで余裕がある）。chikuwa-chat.kano.ac はオフ（空き約 1.5 GB、スワップを使い切っている） |
| D3 | モデル | **`cl-nagoya/ruri-v3-30m`（256 次元、Apache-2.0）の fp32 の ONNX に決めた**（M204、2026-12-03）。候補の `intfloat/multilingual-e5-small`（384 次元、MIT）と、研究室らしい日本語・日英混じりの問い 42 と文 82（言い換え・同義語・日本語の文の中の英語の語。例「GPU の予約どうするの」と「機材予約チャンネルで A100 の枠を取ってください」）で比べた（§4.1）：**recall@5 0.88、MRR@10 0.65**（e5-small 0.79・0.59）、ファイル 147 MB（同 470 MB）、1 件 1.2 ms（同 2.4 ms。Apple M5 Max・2 スレッド・平均 20 トークン）、プロセスのメモリ 0.6〜0.8 GB（同 1.7 GB）。英語だけの問い 4 つも ruri は全部 5 位以内（e5-small は 3 つ）。設定 `SEMANTIC_MODEL` で e5-small にも替えられる（替えたら全件を埋め込み直す） | 質・大きさ・速さ・メモリのどれも ruri が上。研究室のメッセージは日本語が中心で英語の語が混ざる。公式の版に ONNX が無いので、onnx-community の書き出しを使う。公式の PyTorch のモデル（sentence-transformers）と同じベクトルになることを確かめた（82 文で cos 1.0000）。int8 に量子化した版（37 MB）は 1 問が 5 位から落ち（recall@5 0.86）、速さはこの Mac では同じで、量子化の結果が CPU の命令（VNNI など）に左右されるので、元のままの fp32 にした |
| D4 | モデルの置き場所 | イメージにもリポジトリにも入れない。オンのサーバが最初の起動のときに、決めた版（revision）を Hugging Face から 1 回だけ取り、SHA-256 を確かめてボリューム（`/data/models`）に置く。ネットに出られないサーバは、同じファイルを手で置けば使える | オフのサーバのイメージを大きくしない。足すのは onnxruntime・tokenizers・numpy（数十 MB）だけ |
| D5 | ベクトルの保存 | PostgreSQL の表 `message_embeddings`（`message_id` 主キー、`model`、`vec` = 正規化して int8 に量子化した bytea、`updated_at`）。後でページ・ファイルの塊（`doc_embeddings`） | バックアップ・復元がいつもの pg_dump で済む。データベースのイメージを替えない（pgvector は入れない） |
| D6 | 探し方 | アプリの中の `VectorIndex`：起動時に表を読んで numpy の int8 の行列としてメモリに持ち、全件と内積を取る（読めるチャンネルだけの印で絞ってから上位を取る）。10 万件 × 384 バイト ≒ 40 MB、1 回 10 ms 程度。`VectorIndex` は境界にして、数百万件になったら pgvector（独自のデータベースのイメージ）に替えられるようにする | 今の規模ではこれがいちばん簡単で速い。アプリは 1 プロセス（`--workers 1`）なので、メモリの写しは 1 つ |
| D7 | 何を埋め込むか | まずメッセージ（消していない本文。メンションは名前に。とても短いもの（6 字未満）は入れない）。編集したら作り直し、消したら外す。次に（M207）ページとドライブの文字を約 500 字の塊で | 効く順 |
| D8 | 索引を作るループ | アプリの中の背景のループ（AI の worker と同じ形）が、ベクトルの無い・古いメッセージを 32 件ずつ埋め込む。新しいものを先に、既存のものはそのあと新しい順に。CPU のスレッドは `SEMANTIC_THREADS`（既定 2）まで | チャットの応答を邪魔しない。オンにした日から新しいものが先に効く |
| D9 | 権限 | 返すのは、頼んだ人が**今**読めるものだけ（メッセージの検索と同じ範囲の決め方）。ベクトルはサーバの外に出さない。ベクトルから本文は戻せないが、本文と同じ扱いで守る（SECURITY.md） | 今の検索と同じ約束 |
| D10 | 使い道 | (1)「AI に聞く」の拾い方に意味の近い上位を足す（語の検索の結果と重ねて、重複を除く）。(2) 検索画面の「メッセージ」に「意味の近いメッセージ」の欄（語の検索の結果の下。語では見つからなかったものだけ）。(3)（後）ページ・ファイル | AI の答えの質がいちばん上がる。検索画面は見つからないときの助けにする |

## 2. API（`/api/v1`）

```
GET /search/semantic/status → {enabled: bool, ready: bool, model: string|null, indexed: int|null, total: int|null}
GET /search/semantic?q=&channel_id=&limit= → {items: SemanticHit[], channels: ChannelOut[]}
SemanticHit = メッセージの検索の 1 件（SearchHit）と同じ形 {message: MessageOut, score: float}
```

- オフのサーバは `status` が `enabled = false`（`model` 以下は null）、`/search/semantic` は `409 semantic_search_disabled`。
  古いサーバは 404。端末は `enabled && ready` のときだけ欄を出す。
- `q` は 1〜200 字（空白だけも `422 validation_error`）。モデルや保存したベクトルの読み込み中（モデルを取れずに待っている間も）は
  `503 semantic_search_not_ready`。`limit` は 1〜50（既定 20）。メッセージの検索と同じ回数の上限（1 人 1 分 30 回、合わせて数える）。
- `q` はメッセージの検索と同じ書き方：`in:#`・`from:@`・`before:` / `after:` / `on:`・`has:`・`is:thread`・`is:times` で絞り、
  残りの語を意味で比べる。条件だけ（語が無い）と、名前の解決できない条件は何も返さない（200 で空）。
- `score` は問いとの cos 類似度（−1〜1）。並べる順にだけ使う（§4.1：既定のモデルでは無関係なメッセージも 0.75〜0.83 ほど）。
- （実装で足したもの）`channels`：ヒットのうち頼んだ人が参加していない会話（公開チャンネル、アーカイブ済みも）。メッセージの
  検索の `SearchOut.channels` と同じで、端末が名前と「未参加」を出すため。`indexed` / `total` は AI を管理できる人（`ai.manage`、
  管理者）にだけ数を入れ、ほかの人には null（全体のメッセージの件数をゲストにも見せないため）。

## 3. 順番

- **M204**：サーバ（モデルの比較と決定、設定、モデルの取得、移行（`message_embeddings`）、索引のループ、`VectorIndex`、API、
  テストは偽の埋め込み器で）。**実装済み（2026-12-03、移行 0139。§4）**。
- **M205**：「AI に聞く」に意味の近いものを足す（M202 の拾い方に重ねる）、Desktop / Web の検索画面の欄。
- **M206**：iOS・Android の検索画面の欄。
- **M207**：ページとドライブの文字の塊。
- 本番：タグで出したあと、taylis.kano-lab.com の infra/.env に `SEMANTIC_SEARCH_ENABLED=true` を足して再起動する（利用者の了承
  2026-12-03）。chikuwa-chat.kano.ac はオフのまま。

## 4. 実装で決めたこと（M204、2026-12-03）

### 4.1 モデルの比較（D3）

- **データ**：研究室のチャットらしい文 82（正解 42 と、同じ語を含むが話の違う紛らわしい文 40）と、正解を言い換えた問い 42
  （英語だけ 4、日本語の文の中に英語の語を含むもの多数、1 つは正解が 2 つ）。正解と問いで共通の語をなるべく少なくした。
  評価の台本とデータはリポジトリに入れていない（作業の場所は M204 の報告）。
- **方法**：各モデルの決まりの前置き（e5：`query: ` / `passage: `、ruri-v3：`検索クエリ: ` / `検索文書: `）、平均プーリング、
  長さ 1。onnxruntime 1.32.0・tokenizers 0.23.3、CPU、2 スレッド（`SEMANTIC_THREADS` の既定）、Apple M5 Max、Python 3.13。
  **正しさ**：ONNX の出力を、公式の PyTorch のモデル（sentence-transformers、同じ固定の版）と比べた。fp32 はどちらも cos 1.0000、
  int8 は 0.996〜0.999。
- **結果**（recall@k：正解が上位 k 件に入った問いの割合。MRR@10：正解の順位の逆数の平均、10 位より下は 0）：

  | | e5-small fp32 | e5-small int8 | **ruri-v3-30m fp32** | ruri-v3-30m int8 |
  | --- | --- | --- | --- | --- |
  | recall@5 | 0.79 | 0.74 | **0.88** | 0.86 |
  | MRR@10 | 0.59 | 0.59 | **0.65** | 0.64 |
  | recall@1 | 0.48 | 0.48 | 0.48 | 0.48 |
  | ベクトルを int8 で保存したとき（recall@5 / MRR@10） | 0.79 / 0.59 | 0.71 / 0.59 | 0.88 / 0.65 | 0.86 / 0.64 |
  | 次元 | 384 | 384 | 256 | 256 |
  | ファイル（ONNX） | 470 MB | 118 MB | 147 MB | 37 MB |
  | 1 件（平均 20 トークン、32 件ずつ） | 2.4 ms | 2.0 ms | 1.3 ms | 1.3 ms |
  | 1 件（約 280 字） | 16 ms | 15 ms | 7.8 ms | 7.8 ms |
  | 問い 1 つ | 2.2 ms | 1.3 ms | 1.5 ms | 0.8 ms |
  | プロセスのメモリ（RSS、読み込んだ後 / 埋め込んだ後） | 1,666 / 1,689 MB | 741 / 750 MB | 621 / 653 MB | 288 / 314 MB |

  e5-small の int8 は公式の `model_qint8_avx512_vnni.onnx`、ruri の int8 は onnx-community の `model_int8.onnx`。
- **メモリの内訳**（ruri fp32）：Python と numpy・onnxruntime で約 50 MB、tokenizer で約 160 MB、ONNX のセッションで約 410 MB。
  埋め込み中は 1 回の実行の大きさで増える：32 件 × 512 トークンを一度に流すと 1.6〜1.8 GB になったので、1 回を 4,096 トークンまでに
  した（§4.3。8 件 × 512 トークンでも 0.82 GB のまま）。サーバのアプリのコンテナは、オンにすると 0.6〜0.8 GB 増える。
- **CPU**：1 スレッドだと 2 スレッドの約 1.3 倍の時間（約 100 トークンの文で 9.8 ms と 7.5 ms）。この Mac の 2 スレッドで 10 万件を
  埋め込むと 2〜3 分。VPS の CPU が 5 倍遅くても、50 万件のバックログで 1 時間前後の見込み（VPS では未計測）。その間も 2 スレッド
  まで（6 コアの taylis では 1/3）。
- **落としたもの**（ruri、6 位より下）：「GPU の予約どうするの」（8 位。「GPU のドライバを 550 に上げました」が 1 位）、「ゼミの
  発表資料の締め切りはいつ？」（15 位）、「GitHub のリポジトリに入れない」（7 位）、「研究倫理の講習」（16 位）、「メーリングリスト
  に登録して」（8 位）。同じ語を含む別の話に引かれる。D10 で語の検索と重ねるのはこのため。
- **スコアの分布**（ruri）：正解 0.81〜0.95（中央 0.86）、問いごとの不正解の最高は中央 0.85、答えの無い問い 8 つ（「猫の飼い方」
  など）の最高 0.79〜0.84、全部の組の中央 0.78。決まった閾値では切れないので、API は切らずに順だけを返す（M205 で欄に出すときも、
  語の検索で見つからなかったものを上から数件、とする）。

### 4.2 モデルの取得（D4）

- `app/modules/semantic/catalog.py`：モデルごとに ONNX と `tokenizer.json` の URL（Hugging Face の commit を固定。`main` は使わない）・
  SHA-256・大きさ。ruri は ONNX が `onnx-community/ruri-v3-30m-ONNX`（commit `1b41a27f`、`onnx/model.onnx`、147,020,821 バイト）、
  tokenizer が公式の `cl-nagoya/ruri-v3-30m`（commit `24899e5d`）。e5-small は公式の `onnx/` の 2 つ（commit `614241f6`）。
- 置き場所は `SEMANTIC_MODEL_DIR/<id の / を -- に>/`（例 `/data/models/cl-nagoya--ruri-v3-30m/model.onnx`）。起動のたびに大きさと
  SHA-256 を確かめ（0.2 秒ほど）、無い・違うファイルだけを取る。取るときは `<名前>.part` に書きながら大きさを見て（決めた大きさを
  超えたら止める）、終わりに大きさと SHA-256 を比べてから名前を変える。違えば消して失敗にする。リダイレクト（CDN）は追う
  （中身は SHA-256 で確かめる）。送るのは `User-Agent: Taylis-Models/1.0` だけ。
- 取れないとき（ネットに出られない・Hugging Face が落ちている・ディスクがいっぱい）：`ready = false` のまま 10 分ごとにやり直し、
  ログに warning。チャットとほかの検索には影響しない。`SEMANTIC_MODEL` が一覧に無いときは error のログを出して何もしない。
- `python -m app.cli semantic-fetch-model [--model <id>] [--dir <フォルダ>]`：同じ取得と確かめを、オフのサーバでもする（オンに
  する前の準備）。ネットに出られないサーバには、ほかの機械でこれを流したフォルダを `SEMANTIC_MODEL_DIR` の下に写す。
- compose：app に名前付きボリューム `models-data` を `/data/models` に（`docker-compose.yml`。本番の `prod` / `release` /
  `behind-proxy` / `livekit` はこれに重ねるだけなので、そのまま入る）。イメージは `/data/models` を app（uid 10001）の持ち物で
  作るので、新しいボリュームにも書ける。バックアップは要らない（無くなれば取り直す）。
- 依存（`uv add`）：onnxruntime 1.32.0（cp313 の manylinux_2_28 の x86_64 / aarch64 の wheel がある）、tokenizers 0.23.3
  （huggingface-hub を連れてくるが使わない）、numpy 2.5.5。サーバのイメージは百数十 MB 大きくなる。**オフのサーバは
  これらを import しない**：`app.state.semantic`（`SemanticRuntime`）は設定を持つだけで、ループ（`semantic/indexer.py`）は
  lifespan の中でオンのときだけ import する（テストで確かめる）。

### 4.3 埋め込み（`Embedder`）

- 境界 `Embedder`（`model`・`dim`・`embed_passages`・`embed_query`）。サーバのものは `OnnxEmbedder`、テストは偽物
  （`tests/semantic_helpers.py`。文字を数えるだけで、モデルのファイルを使わない）。
- 前置きを付け、512 トークンまで（長いメッセージは最初の 700 字ほどで決まる）、平均プーリング、長さ 1。
- 1 回のモデルの実行は詰め物を含めて 4,096 トークンまで（短い順に並べて束ねる。§4.1 のメモリ）。
- 実行は 1 つずつ（ロック）。問いと索引のループが重なっても、CPU のスレッドは `SEMANTIC_THREADS` まで。onnxruntime の
  スレッドは手が空いても回り続けない（`session.intra_op.allow_spinning = 0`）。tokenizer も 1 文ずつ（`encode_batch` は機械の
  全部のコアを使う）。
- イベントループでは動かさない：埋め込みも索引の検索も `asyncio.to_thread`。

### 4.4 `VectorIndex`（D6）

- 境界 `VectorIndex`（`upsert`・`remove`・`search(query, allowed_channel_ids, limit)`）。今のものは `InMemoryVectorIndex`：int8 の
  行列（1 行 = 1 メッセージ）と、行ごとのチャンネルの小さな番号。`search` は読めるチャンネルの行だけを選んでから（印）、16,384 行
  ずつ float にして内積を取り、上位を返す。消した行には最後の行を移す。1 つのロックで変更と検索を守る（検索はスレッドで動く）。
- 速さ（この Mac）：10 万件・256 次元で 1 回 7 ms（全部のチャンネル）、50 チャンネルのうち 10 だけなら 2 ms。メモリは 10 万件で
  行列 26 MB と id の表。
- 量子化：長さ 1 のベクトルを 127 倍して丸めた int8。問いは float のまま、スコア = 内積 / 127（±1 に収める）。§4.1 の問いでは
  int8 にしても recall@5・MRR は変わらなかった。
- 数百万件になったら、同じ境界で pgvector（独自のデータベースのイメージ）などに替える。

### 4.5 保存（D5、移行 0139）

- `message_embeddings(message_id uuid 主キー → messages ON DELETE CASCADE, model text, vec bytea NULL, updated_at timestamptz)`。
  DATA_MODEL.md「message_embeddings」。
- `vec` が NULL の行 = 見たが短すぎるので埋め込まない（6 字未満）。行があるのでループは次から見ないし、進み具合にも数える。
- `updated_at` は**行を書いた時刻ではなく、埋め込んだ本文の版**（メッセージの `edited_at`、無ければ `created_at`）。ループが本文を
  読んだあとに編集が確定しても、行の `updated_at` が `edited_at` より古いので作り直される（書いた時刻にすると新しく見えてしまう）。
- 「今の行」= `model` が今のモデル、かつ `updated_at >= coalesce(edited_at, created_at)`。

### 4.6 索引のループ（D7・D8）

- lifespan が `SEMANTIC_SEARCH_ENABLED`（と `RUN_BACKGROUND_TASKS`）のときだけ起こす（タスク名 `semantic-index`）。起きたら：
  件数を数える → モデルのファイルを確かめて読む（スレッドで。取れなければ 10 分後にやり直し）→ 削除済みのメッセージの行を消す
  （止めていた間の削除）→ 今のモデルのベクトルを読み込む（5,000 行ずつ、変換はスレッドで）→ `ready`。
- 1 回り（`indexer.step`）で埋め込むのは 32 件まで：
  1. **変更**：同期の seq で見つける。チャンネルの `last_seq` が前の回りから進んでいたら、そのチャンネルで `updated_seq` がそれより
     新しいメッセージ（投稿・編集・削除・リアクション）を読む（`messages_channel_updated_seq_idx`。表全体は見回さない）。最初の
     回りは今の seq を覚えるだけ（それより前は 2. の受け持ち）。スレッドの返信と親は同じ `updated_seq` を持つので、32 件で
     途中で止まったときはその seq を次の回りで読み直す。
  2. **残り**：生きているメッセージを新しい順に 500 件ずつ見て（`messages_created_idx`）、今の行が無いもの（無い・別のモデル・
     古い版）を埋め込む。どこまで見たか（`created_at`, `id`）を覚えて続きから。最後まで見たら終わり（再起動でまた上から見るが、
     ほとんどは今の行なので読み飛ばすだけ）。
- 埋め込む文：本文のメンションを名前に（`@表示名`、グループは `@グループ名`、`@channel` / `@here`）、前後の空白を除いて 6 字未満は
  NULL の行。人のメッセージ（`type = user`）だけ。
- 読む（短いトランザクション）→ 埋め込む（スレッド）→ 書く（別の短いトランザクション：行の upsert と、消えたメッセージの行の
  削除）→ メモリの索引を直す、の順。モデルを待つ間に DB の接続を持たない。書く前に完全に消えたメッセージ（外部キー違反）は
  除いて書き直す。
- 仕事があれば続けて次の回り、無ければ 5 秒休む。進み具合（`indexed` / `total`）は 1 分に 1 回数え直す（`COUNT` 2 つ）。
- 完全に消えたメッセージ（チャンネルの削除など）のベクトルはメモリの索引に再起動まで残るが、検索の確かめ（§4.7）で外れる。

### 4.7 検索（D9）

- 範囲はメッセージの検索の `search.service.resolve` そのもの：自分の会話と、ゲスト以外は未参加の公開チャンネル（アーカイブ済み
  も）、`is:times`、`in:#` / `channel_id`（読めない会話は `403 not_a_member`）、`from:@`・日付・`has:`・`is:thread`。
- 問いの語（条件を除いたもの）を埋め込み、索引に範囲のチャンネルだけで上位を聞く（`limit × 3 + 20` 件。`from:@`・日付・`has:`・
  `is:thread` があるときは 1,000 件：索引はそれらを知らないので）。
- 候補を DB で確かめる（`search.repository.in_scope`：生きている人のメッセージ・範囲のチャンネル・条件）。索引に入れたあとに
  消された・読めなくなったものはここで外れる。スコアの順に `limit` 件。`MessageOut` はメッセージの検索と同じ作り。
- 条件が強いとき（投稿の少ない人の `from:@` など）は、1,000 件の候補に入らなかったメッセージは返らない（件数が少なく出ることが
  ある）。

### 4.8 状態と運用（D2）

- `GET /search/semantic/status`：`enabled`・`ready`・`model`、AI を管理できる人には `indexed`（今のモデルで見たメッセージ：
  ベクトルか、短くて無いもの）と `total`（生きている人のメッセージ）。オンでモデルを取っている間も件数は先に数える。管理画面
  （管理 → AI）の 1 行は M205。
- ログ：`semantic search ready: <model>, <n> vectors, <threads> threads`、`the backlog is done`、取れないときの warning、
  失敗の exception。
- 設定：`SEMANTIC_SEARCH_ENABLED`（既定 false）、`SEMANTIC_MODEL`（既定 `cl-nagoya/ruri-v3-30m`）、`SEMANTIC_MODEL_DIR`（既定
  `/data/models`）、`SEMANTIC_THREADS`（既定 2、1〜64）。infra/README.md「意味検索」、サイトの self-hosting/semantic-search.md。

### 4.9 テスト

- `tests/test_semantic.py` 11 件（引数違いを含めて 14）：索引の印（読めないチャンネルの近いベクトルは比べない）・順位・増やす・
  消す・置き換え、int8 の cos、トークンの束ね方、平均プーリング、カタログの固定（commit・SHA-256）、取得（1 回だけ・壊れた
  ファイルを取り直す・違う SHA-256 / 短い / 長すぎ / 404 / ネットの失敗を断り半端なファイルを残さない。偽の通信で、外へは出ない）、
  偽の埋め込み器、オフのサーバが onnxruntime・tokenizers・numpy を import しないこと（別のプロセスで）。
- `tests/test_semantic_search.py` 6 件：ループ（新規・編集・削除・短いもの・メンションの名前・新しい順で何件ずつ・別のモデルの
  作り直し・起動時の読み込みと止めていた間の削除）、`run`（取れない → やり直し → ready、知らないモデル）、状態と
  `409` / `503` / `422`、権限（非公開チャンネル・DM・未参加の公開・アーカイブ済み・ゲスト・`channel_id` / `in:#` / `from:@`・
  索引のあとに消したもの）。テストは一度もモデルを取らない・読まない。
