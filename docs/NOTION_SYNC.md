# Notion からの自動同期（M212〜M213、2026-12-03）

利用者の要望（2026-12-03）：研究室のドキュメントを、Notion から定期的に Taylis へ移したい。書き出しの zip を手で作って
取り込み直す（WIKI.md §6.4）のではなく、**Notion の API で自動で同期する**（利用者の決定）。しばらく Notion と Taylis を
並行して使う間の道具。

## 1. 決めたこと

| # | 項目 | 決定 | 理由 |
| --- | --- | --- | --- |
| N1 | 向き | **Notion → Taylis の片方向**。Taylis での編集を Notion へ書き戻さない | 双方向は競合の扱いが大きい。移る途中の道具には片方向で足りる |
| N2 | 上書きの規則 | zip の取り込み（WIKI.md §6.4）と**同じ規則**：まだ無いページ・行・添付を足す。取り込んだあと Taylis で編集していないページは、Notion で変わっていれば新しい版（`kind = 'import'`）で上書き。Taylis で編集したページ・行は触らず報告に出す。Taylis のゴミ箱・完全に消したページは作り直さない | 利用者がもう知っている約束。Taylis での編集が消えない |
| N3 | 対応の覚え方 | `import_refs (source = 'notion')` を zip の取り込みと**共有**する（Notion の id は書き出しのファイル名の 32 桁と API の UUID で同じもの。ハイフンを除いて比べる） | zip で取り込み済みのページが、そのまま同期で更新される |
| N4 | 認証 | Notion の「インテグレーション」（内部、読み取りだけ：Read content と、人の対応のために Read user information including email）のトークン。管理画面で入れ、API キー（AI.md §16、`provider_keys`）と同じ暗号化で保存し、`notion` を事業者に足す。表示は末尾 4 文字だけ | M197 と同じ置き方・同じ守り方 |
| N5 | 何を同期するか | インテグレーションに共有された最上位のページ・データベース（Notion の search API で見えるもの）。管理者は Taylis 側の置き場所（最上位、またはあるページの下）と、最初に作る根の共有（zip の `--access` と同じ 3 つ）を選ぶ | Notion 側で「どこを渡すか」を決められる |
| N6 | 変わったものの見つけ方 | ページ・データベースの `last_edited_time` を `import_refs` に覚え、変わったものだけブロックを読み直す。データベースは行の `last_edited_time` で | API の回数を減らす（平均 3 回/秒の上限） |
| N7 | 変換 | API のブロックの JSON を Taylis の Markdown に変える。対応は zip の取り込みと同じ範囲（見出し・段落・リスト・ToDo・トグル・コールアウト・引用・コード・数式・表・区切り・画像とファイル・ブックマークと埋め込み（リンクに。M156 からブックマークは URL だけの行）・子ページ・子データベース・同期ブロック（写し）・列（縦に並べる））。データベースのプロパティは API が型を持っているので型の推測は要らない。取れないものは WIKI.md §6.5 と同じ | 同じ見え方。zip と同期を行き来しても揺れない |
| N8 | ファイル | 画像・添付は同期のときに取ってきて Taylis の添付にする（Notion のファイルの URL は 1 時間で切れる）。大きさの上限は取り込みと同じ。同じファイル（Notion の id とサイズで判断）は取り直さない | 期限切れのリンクを残さない |
| N9 | 人 | メンション・人のプロパティは、Notion の人のメールで Taylis の人に対応させる。合わなければ名前の文字のまま | 取り込みと同じ考え |
| N10 | Notion で消したもの | Taylis では**消さない**。報告に「Notion で削除・アーカイブ」と出す | 誤って消える怖さを無くす。必要なら管理者が手で消す |
| N11 | 時刻と実行 | 既定は毎日 4:00（研究室の時間帯）。「毎時」「毎日 HH:MM」「止める」を選べる。「今すぐ同期」もある。同時に 1 つ（リース）。上限（429）は `Retry-After` を待つ。1 回の同期は 30 分で打ち切って、続きは次回 | 夜にまとめて。研究室の規模なら 1 回数分 |
| N12 | 報告と監査 | 回ごとに、足した・上書きした・編集されたので触らなかった・Notion で消えた・取れなかったもの（理由つき）の数と一覧を残す（最近 20 回）。監査 `wiki.notion_synced`。失敗は管理画面に赤で、続けて 3 回失敗したら管理者へ活動の通知 | 黙って止まらないように（CLAUDE.md：エラーを黙って捨てない） |
| N13 | 画面 | Desktop / Web の 管理 →「ドキュメント」に「Notion から同期」：トークン（入れる・確かめる（Notion のワークスペース名と共有されたページ数）・消す）、置き場所と共有、時刻、「今すぐ同期」、最後の回の報告。iOS / Android の管理画面は作らない（ほかの管理と同じ） | |
| N14 | Notion の内容で上書き（利用者の追加の要望、2026-12-03） | Taylis で編集されたので触らなかったページ・行（報告の「Taylis で編集されたので触らなかった」）は、管理者が「Notion の内容で上書き」を選べる。サーバがそのページ・行をその場で Notion から読み、`kind = 'import'` の新しい版として書く（題名・本文・プロパティは Notion のもの。場所と共有は Taylis のまま：N2 と同じ）。Taylis での編集は版の履歴に残る。上書きのあとは「取り込んだあと変わっていない」ページに戻るので、次からの同期で更新される | 同期で止まったページを、編集を失わずに Notion に合わせ直せる。消すのではなく版を足すので戻せる |

## 2. API（`/api/v1`、管理者だけ：ほかは `403 admin_required`）

```
GET    /admin/wiki/notion-sync           → NotionSyncOut {configured, workspace_name, parent_page_id, root_access,
                                             schedule: {kind: "daily"|"hourly"|"off", time: "HH:MM"|null}, next_run_at,
                                             running: bool, last_run: NotionSyncRunOut|null}
PUT    /admin/wiki/notion-sync           ← {parent_page_id?, root_access?, schedule?} → NotionSyncOut
PUT    /admin/ai/keys/notion             ← {key}（M197 と同じ。確かめは POST /admin/ai/keys/notion/check）
POST   /admin/wiki/notion-sync/run       → 202 NotionSyncRunOut（走っていれば 409 notion_sync_running）
GET    /admin/wiki/notion-sync/runs      → NotionSyncRunOut[]（最近 20 回）
NotionSyncRunOut = {id, trigger: "schedule"|"manual", status: "running"|"done"|"failed", started_at, finished_at,
                    added, updated, skipped_edited, deleted_in_notion, failed, items: [{kind, title, notion_id, page_id|null,
                    result, reason|null}], error|null}
POST   /admin/wiki/notion-sync/overwrite ← {page_id} → 200 NotionSyncItemOut（N14。items の 1 つと同じ形）
```

- N14 の上書き：Notion から来ていないページ `404 notion_ref_not_found`、Taylis のゴミ箱のページ `409 notion_overwrite_in_trash`、
  Notion で消えた・アーカイブ・共有を外した `409 notion_page_gone`（`details.reason`）、トークン `409 notion_sync_not_configured` /
  `409 notion_unauthorized`、同期の実行中 `409 notion_sync_running`、Notion に届かない `503 notion_unavailable`。監査
  `wiki.notion_overwritten`。同期と同時には走らない（同期と同じロック、§4.6）。

- トークンが無い・Notion が 401 を返す `409 notion_sync_not_configured` / 失敗の回に `notion_unauthorized`。
- 鍵の保存は M197 の `provider_keys`（`SECRET_KEY` が 32 字以上のサーバだけ。無ければ `409 provider_key_storage_unavailable`）。

## 3. 順番

- **M212**：サーバ（Notion の API の読み手（偽の Notion で試す）、ブロックの変換、同期の本体（zip の取り込みの規則と
  `import_refs` を共有）、予定と実行のループ、API、テスト、OpenAPI）。
- **M213**：Desktop / Web の管理画面。
- N14（「Notion の内容で上書き」）は M212（サーバ）と M213（画面）に入れた。
- 本番：taylis.kano-lab.com で、利用者が Notion のインテグレーションを作り、研究室のページを共有し、トークンを管理画面に入れる。

## 4. M212・M213 の実装（2026-12-03）

§1〜§3 のとおり。移行 0141（`down_revision = "0139"`。並行する別の枝が 0140 を足すので、合わせるときにつなぎ直す）。
エラーコードは `apps/shared/errors.json` に足して 3 端末の表とサーバの写しを `gen_errors.py` で作り直した。OpenAPI と
Desktop の型（`schema.d.ts`）も作り直した。

### 4.1 Notion の API の版

- **`Notion-Version: 2026-03-11` に固定**（`importer/notion_api.py` の `NOTION_VERSION`）。2026-12-03 の時点の版は
  2022-06-28・2025-09-03・2026-03-11・2026-12-01。
  - 2025-09-03：データベースは「データソース」の入れ物になった。行は `POST /v1/data_sources/{id}/query` で読み、行の親は
    `{type: "data_source_id", data_source_id, database_id}`、search の結果はページとデータソース（`object: "data_source"`）。
    Taylis のデータベース 1 つ ＝ Notion のデータベースの最初のデータソース。対応の id は**データベースの id**（zip の書き出しの
    ファイル名と同じ）。2 つ目以降のデータソースは同期せず、報告に出す（`more_data_sources:<数>`）。研究室のデータベースは
    ふつう 1 つだけ。
  - 2026-03-11：`archived` が `in_trash` になった（ページ・ブロック・データベース・データソース）。`transcription` ブロックは
    `meeting_notes`（どちらも取れないもの）。ページの `is_archived`（アーカイブ）も「Notion で消えた」に数える。
  - 2026-12-01 を使わない理由：2026-12-01 に出たばかり（この実装の 2 日前）で、変わったのは search と query が既定でタイトルの
    プロパティだけを返すこと（すべてのプロパティの id を `filter_properties` で頼む必要がある）、ステータスの絞り込み、
    Markdown の API の既定。同期に要るものは増えない。上げるときは `NOTION_VERSION` と、query に `filter_properties`
    （データソースのスキーマのすべての id）を足すことと、人の `name` が `null` になりうることを確かめる。
- 平均 3 回/秒（1 回ごとに 1/3 秒あける。同時に 1 つの回なので全体でも 3 回/秒）。429 は `Retry-After`（120 秒まで）を待って
  もう一度、5xx・409・時間切れ・つながらないは 1・2・4・8 秒あけて 5 回まで。401 は回を `notion_unauthorized` で終える。
  403・404 はその物だけを報告して続ける。接続 10 秒・応答 30 秒（ファイルは 60 秒）。

### 4.2 作ったもの

- `importer/notion_api.py`：API の読み手（`NotionClient`）。users/me・users・search・pages・databases・data_sources とその
  query・ブロックの子（ページ送り）・ブロック・ページのプロパティの続き（関係・人が 25 を超えるとき）・ファイルの取得。
- `importer/notion_blocks.py`：ブロックの JSON → Markdown（§4.4）。データベースを使わない純粋な関数。
- `importer/notion_sync.py`：同期の本体 `NotionSync`。**zip の取り込みの `NotionImport` を継ぎ**、計画（木・データベース・
  本文・ファイル）だけを API から作る。今の状態の読み込み（`_load_state`）・書き込み（`_write_pages`・`_insert`・
  `_overwrite`・`_write_database`・`_store_file`・リンクと関係）・計画と書き込みの間の保存の確かめ（`_recheck`）は zip と
  同じコード。`notion_import.py` には、関係の値の読み方（`_relation_targets`・`_live_row`）と監査（`_audit`）を差し替え
  られるように切り出しただけ（zip の取り込みの動きは変えていない）。
- `importer/notion_sync_service.py`：設定・予定・回（リース・ロック・打ち切り・報告・監査・失敗の知らせ）・管理の API・
  N14。`notion_sync_router.py`・`notion_sync_schemas.py`。`importer/models.py` に `NotionSync`・`NotionSyncRun` と
  `ImportRef.source_version`。
- `provider_keys`：事業者に `notion`（CHECK も）。トークンの形は `ntn_`（2024-09 から）か `secret_`（それより前）で始まる。
  確かめは `GET /v1/users/me` と `POST /v1/search`（`page_size` 100 の 1 ページ）で、ワークスペースの名前と読めるページ・
  データベースの数（100 を超えれば「100 以上」）を返す。それを同期の設定の行に覚えるため、`provider_keys` に「鍵が
  変わった・確かめた」ときに呼ぶフック（`set_key_hook`。`main.py` で `notion` に同期の `remember_check` を渡す）を足した。
  鍵を入れ直す・消すと、覚えた名前と数は消える。
- `main.py`：同期のループ（`_notion_sync_loop`。`NOTION_SYNC_INTERVAL_SECONDS`、既定 30 秒。「今すぐ同期」で起こす）。

### 4.3 1 回の流れ

1. 管理者（作者）・Taylis の人（メール）・`import_refs (source = 'notion')` と覚えた版を読む。
2. `users/me`（ワークスペースの名前）、`users`（人のメール。読む能力が無ければ 403 で、名前のまま）、`search`（すべての
   ページとデータソース。行は除く）、データベースごとに `databases/{id}`・最初のデータソース・その query（すべての行と値）。
   ページの親が `block_id`（列・トグルの中のサブページ）なら、ブロックを上にたどってページを見つける。親を読めない（共有されて
   いない）ページは最上位。行の下のページ・データベースは、そのデータベースの上のページへ（zip と同じ。警告）。
3. 計画（zip と同じ `Plan`）→ 今の状態（新しい / 同じ / 編集された / ゴミ箱 / 消えた）。
4. **変わったものだけ読む（N6）**：`last_edited_time` が覚えた版と違う（か覚えていない＝zip で取り込んだ・まだ同期して
   いない）ページ・行で、書く見込みのもの（新しい・同じ）のブロックを読む。Taylis で編集された・ゴミ箱のものは読まない。
   データベースは毎回 query する（行の値はそこにある。本文だけが行ごとの読み込み）。
5. 子の並びを親の本文の順に（`child_page`・`child_database` の順。無いものは題名順）。
6. スキーマ（§4.4）→ 本文（読んだもの。読まなかったものは今の本文のまま）とファイル → 長い本文の分割（zip と同じ）→ 値 →
   上書きするかどうか（zip と同じく題名・本文・値を比べる）。
7. **Notion で消えたもの（N10）**：前の同期が見たのに今回見えないページ・行・データベースを `GET` で確かめ、404（削除・共有
   を外した）・`in_trash`・`is_archived` なら報告し、版を `deleted` にする（**1 回だけ**報告。また見えれば戻る）。1 回 300 件まで。
   search と query を最後まで読めた回だけ行う。
8. 書き込み（zip と同じ。100 ページごとのトランザクション、木のロック、実効の権限、`wiki.changed` など）→ リンクと関係 →
   版を覚える（読んで書いた・同じだった・編集されていたので触らなかったもの。次の回はそれが変わるまで読まない）。

### 4.4 変換

| Notion のブロック | Taylis |
| --- | --- |
| 段落・見出し 1〜3（4 があれば `####`） | 段落・`#`〜`###`。トグルの見出し（`is_toggleable`）は M156 から `::: toggle ## 見出し` 〜 `:::`（中身はその中。囲みを開けない所＝リストの項目・引用の中と 3 段目は、前のとおり見出しと中身） |
| 箇条書き・番号付き・ToDo | `- `・`1. `（続けて番号）・`- [ ]`/`- [x]`。子は 4 つの空白（Notion の書き出しと同じ） |
| トグル・コールアウト | `::: toggle 題`・`::: callout 絵文字`（2 段まで。3 段目と、リストの項目・引用の中は `> 💡 …` の引用と箇条書き。zip と同じ。M149）。コールアウトの `color`（`blue`・`blue_background` のどちらも。`default` と、新しいコールアウトの既定の灰色は無し＝アイコンの色）は M156 から `::: callout 💡 tone=blue` |
| 引用・コード・数式・区切り | `> `・言語付きの囲み（中の ``` より長い囲み）・`$$` の行・`---` |
| 表 | Markdown の表（最初の行を見出しに。`\|` は `\|` に、改行は空白） |
| 画像・ファイル・PDF・動画・音声（Notion に置いたもの） | 添付（`![説明](attachment:…)`、画像でなければ `[名前](attachment:…)`）。外のリンクの画像・ファイルはリンク |
| ブックマーク・リンクのプレビュー | M156 から URL だけの行（ドキュメントではカード。説明があれば空行の後の段落に）。URL が 1 行の素の URL として読めない形（末尾の `.` など）なら `[説明か URL](URL)`、Notion のページなら `page:` |
| 埋め込み | `[説明か URL](URL)`（Notion のページなら `page:`） |
| 子ページ・子データベース・ページへのリンク | `[題名](page:…)`。同期していないものは題名の文字（報告のつながらないリンク） |
| 同期ブロック・列 | 中身の写し（元を読めなければ複製の自分の子）・縦に並べる |
| 目次 | M156 から `[[toc]]`（リストの項目・引用の中は書かずに「目次（リストの中）」と数える） |
| パンくず・ボタン・テンプレート・会議メモ・AI ブロック・API が読めないもの | 書かない（数える） |

文字の飾り：太字 `**`・斜体 `*`・取り消し `~~`・コード `` ` ``・リンク・行内の数式 `$…$`。下線と文字の色は書かない（zip と同じ）。
背景の色（`*_background`）は M156 から、ほかの飾りが無くリンク・メンションでもなく `=` と改行を含まない文字なら `==文字==`
（ハイライトは 1 色。それ以外は文字のまま）。画像の説明（`caption`）は `![説明](attachment:…)` の alt（ドキュメントでは
画像の下のキャプション）。コードの `language` は囲みの言語（`plain text` は無し）。
メンション：人はメールで Taylis の人に合えば `<@uuid>`（通知は出さない）、合わなければ `@名前`。ページ・データベースは
`[題名](page:…)`、日付は文字。

| Notion のプロパティ | Taylis の型 |
| --- | --- |
| タイトル | 題名 |
| テキスト・メール・電話・ID（`unique_id`、`P-12`） | `text` |
| 数値（書式 percent → percent、yen → yen、ほかは number） | `number` |
| セレクト・ステータス | `select`（選択肢は Notion の順と色） |
| マルチセレクト | `multi_select` |
| 日付（時刻とタイムゾーン、範囲）・作成日時・更新日時（研究室の時間帯で） | `date` |
| 人・作成者・更新者 | `person`（メールで合う人だけ。合わない人は値から外して数える） |
| チェックボックス・URL | `checkbox`・`url` |
| 関係 | 同期するデータベースのあいだは `relation`（Notion の双方向 `dual_property` は Taylis の双方向。先のデータベース（id の順）が元）。ほかは題名の `text` |
| 数式・ロールアップ | 値の型（文字・数・真偽・日付。配列は文字） |
| ファイル | プロパティにしない。行の本文の末尾にファイルのリンク（zip と同じ） |
| ボタン・確認・場所など | 同期しない |

### 4.5 決めたこと・設計からの違い（理由）

- **API に足した項目**：`NotionSyncOut` に `can_store`・`token`（`ProviderKeyOut`。画面がトークンの行を出すため）・
  `shared_count`・`shared_more`・`checked_at`（N13 の「共有されたページ数」）・`parent_title`・`failures`、
  `NotionSyncRunOut` に `incomplete`（30 分で打ち切った）。`GET /admin/ai/keys` の一覧は 5 つ（`notion` が最後）。
  Desktop の 管理 →「AI」→「API キー」は 4 つのまま（`KEY_SERVICES`）。
- **同じファイル（N8）**：Notion の API はファイルの大きさを返さない（署名付きのリンクは HEAD もできない）ので、「同じ
  ブロック（行はプロパティ）と、Notion の保存先のパス（署名を除いたリンク。置き換えると変わる）」で判断し、取り直さない。
  zip で取り込んだページの添付は、取ってきた中身の SHA-256 と大きさが同じならそれを使い回す（重複して置かない）。
- **作者**：「今すぐ同期」はその管理者、予定の回は設定を最後に保存した管理者（トークンを最初に入れた管理者）。どちらも
  有効な管理者でなければ、管理者のうちユーザー名の順で最初の人。
- **最初の共有**：最上位に置くときは zip の `--access` と同じ 3 つ（と作者の `full`）。ページの下に置くときはそのページの共有を
  受け継ぎ、「全員が編集」「全員が閲覧」はそれに足す（「自分だけ」は足さない）。置き場所を変えても、同期済みのページは
  動かさない（N2 の「場所と共有は Taylis のまま」）。
- **時間帯**：Taylis にワークスペースの時間帯の設定は無い（`CHANNEL_FILES_TZ` はチャンネルのファイルのもの）ので、AI の定期の
  しごとと同じく Asia/Tokyo を既定にし、設定の行に `tz` として持つ（API では変えない）。毎時は毎正時。
- **同時に 1 つ**：走っている回の行は 1 つだけ（部分一意索引）。ループが短いリース（5 分、60 秒ごとに延ばす）で受け取り、
  プロセスが止まればリースが切れて「失敗（`notion_sync_interrupted`）」で閉じる（続きは次の回）。仕事の間は PostgreSQL の
  advisory lock（専用の接続、切れれば解ける）を持ち、N14 の上書きも同じロックを取る（同期の間の上書きは
  `409 notion_sync_running`、上書きの間の同期は次の巡回まで待つ）。ページごとのロックより単純で、上書きは数秒。
- **30 分（N11）**：打ち切るのは Notion のブロックを読む部分（時間がかかるのはここ。search・query は 5,000 行でも 50 回）。
  読み切れなかった新しいページ（とその下）は作らず、同期済みのページは今のまま（版を覚えないので次の回に読む）。打ち切った
  回のあとは、予定が「止める」でなければ 10 分後に続きを走らせる。読み残したページへのリンクを持つページも版を覚えない
  （次の回にリンクを作り直す）。
- **失敗の知らせ（N12）**：管理者へ「活動」の新しい種類を足すと 3 端末の変更が要るので、管理者への知らせに使っている
  モデレーションのボットの DM（`moderation.notify_admins`。報告・アカウント削除の知らせと同じ）で、続けて 3 回目の失敗の
  ときに 1 度だけ送る。画面にも「n 回続けて失敗しています」を赤で出す。成功で 0 に戻る。
- **zip の CSV だけの行**：zip の取り込みが CSV の行だけから作った行（`kind = 'row'`、Notion の id が無い）は、同じデータベースの
  同じ題名の行に対応させる（重複を作らない）。
- **行だけ共有されたもの**：データベースが共有されていない行のページは同期しない（行はデータベースの query から読む）。
- **報告の項目**：結果は `added`・`updated`・`skipped_edited`・`skipped_trashed`（Taylis のゴミ箱・削除済み）・
  `deleted_in_notion`・`failed`。理由は短い符号（画面が 3 か国語にする）。1 回 1,000 件まで。「同じ（変わっていない）」は
  載せない。つながらないリンクと取れないブロックは数だけをログに。

### 4.6 N14（「Notion の内容で上書き」）

- `POST /admin/wiki/notion-sync/overwrite {page_id}`：`import_refs` からそのページの Notion の id を引き、同期と同じロックを
  取り、`NotionSync(only=…)` で**そのページだけ**（行ならそのデータベースのスキーマも）をその場で Notion から読み、
  「編集された」の状態を「同じ」に変えて、題名・本文・値（とファイル）を `kind = 'import'` の新しい版として書く（同じ内容でも
  版を足す。そうしないと「取り込んだあと変わっていない」に戻らない）。場所・共有は変えない。読み込みと書き込みの間に誰かが
  保存すれば、上書きせず `skipped_edited` を返す（zip と同じ確かめ）。行の関係は、ほかの行を読まずに `import_refs` で
  つなぐ（消さない）。
- 応答は報告の項目と同じ形（`result: "updated"`、`reason: "overwritten"`）。それを報告した最近の回の項目も書き換える（数も）。
  監査 `wiki.notion_overwritten`。
- **ページの ⋯ メニューの「Notion の内容で上書き」は作らなかった**：ページが Notion から来たかどうかをページの API が持って
  いない（足すにはページの応答か新しい API が要る）。報告の行のボタンだけ。

### 4.7 テスト

- サーバ：`tests/test_notion_blocks.py`（13：ブロックの種類ごとの変換・飾り・メンション・入れ子の深さ・表・ファイル・取れない
  ブロック、読み手の間隔・`Retry-After`・5xx の再試行・401/403/404・トークンが出ないこと・ファイルの取得（トークン無し・上限・
  http やローカルを断る））、`tests/test_notion_sync.py`（14：最初の回（木・列の中のサブページ・本文・型ごとのプロパティと値・
  双方向の関係・人をメールで・ファイルとサムネイル・版・監査・権限）、変わったものだけ読む・ファイルを取り直さない、統合の規則
  （新しい・同じ・変わった・Taylis で編集・Taylis のゴミ箱・Notion のゴミ箱）、zip で取り込んだページが同期で更新され添付を
  使い回す、大きすぎる・取れないファイル、`Retry-After`、401 と 3 回目の知らせ、30 分の打ち切りと続き、予定（毎日・毎時・
  止める・時刻の誤り）・同時に 1 つ・ロック中は返す・予定の回・止まった回、API は管理者だけ・置き場所・トークンが無いとき・
  最近 20 回、トークンの確かめ（ワークスペースの名前と数・形の誤り・入れ直しで消える・401）、N14（上書き・履歴・次の同期で
  更新・行の関係を保つ・Notion から来ていない・Notion で消えた・同期中・401・ゴミ箱））。偽の Notion は `tests/notion_fake.py`
  （httpx の MockTransport。ネットワークに出ない）。日付に頼るテストは無い（予定は今からの範囲で確かめる）。
- `tests/test_provider_keys.py`：事業者の一覧が 5 つ。
- Desktop：`tests/notionSync.test.tsx`（14：未設定・設定済み（ワークスペースと数・100 以上・0 件）・保存できないサーバ・古い
  サーバ・トークンの保存・置き場所と共有と時刻の保存・今すぐ同期・実行中の断り・報告（数・理由・失敗・打ち切り）・N14 の確かめと
  結果・断られた上書き・前の回・管理 →「ドキュメント」の一番上）。

### 4.8 本物の Notion で確かめること（未実施）

テストはすべて偽の Notion。本番（taylis.kano-lab.com）で最初に同期するときに確かめる：

- トークンの「確かめる」がワークスペースの名前と数を出す。インテグレーションの能力（Read content、Read user information
  including email addresses）が足りないときの 403 の出方（人がメールで合わず名前のままになる）。
- search がデータベースの行も返すか（返しても除くので害は無い）、共有したページの下のページがすべて出るか（search は
  「網羅を保証しない」と Notion は書いている。出ないページは親の本文の `child_page` から辿れないので、報告と数で確かめる）。
- 列・トグルの中のサブページ（親が `block_id`）が正しい親の下に来るか。同期ブロックの複製の中身の読み方（元を読む → 自分の子）。
- ファイルの署名付きのリンクのホスト（S3）とファイル名、画像のサムネイル、HEIC。大きいファイルの報告。
- 日付の `time_zone`、作成日時の時間帯、ステータスの色、`unique_id`、数式・ロールアップの型。
- zip で取り込み済みのページの初回の同期：変換の違い（API と書き出しの Markdown の差）で、Taylis で編集していないページの多くが
  `import` の新しい版で上書きされる見込み（中身は同じ Notion のページ。版の履歴が 1 つ増える）。添付は使い回される見込み。
- 研究室の規模（約 430 のページ・行）での 1 回の時間と要求の数（最初の回はすべてのブロックを読むので数分、2 回目からは変わった
  ものだけ）。429 の頻度。
- データソースが 2 つ以上のデータベースが無いか（あれば報告に出る）。
