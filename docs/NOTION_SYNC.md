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
| N4 | 認証 | Notion の「インテグレーション」（内部、読み取りだけ：Read content と、人の対応のために Read user information including email。M220 から任意で Read comments：未解決のコメント（M220 は数えるだけ（§4.9）、M227 から Taylis のページのコメントに移す（§4.12）））のトークン。管理画面で入れ、API キー（AI.md §16、`provider_keys`）と同じ暗号化で保存し、`notion` を事業者に足す。表示は末尾 4 文字だけ | M197 と同じ置き方・同じ守り方 |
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
                    result, reason|null}], dropped: [{kind, count, pages, examples: [{title, notion_id|null,
                    page_id|null}]}]（M220、§4.9）, comments: {threads, comments, updated, resolved, reopened,
                    skipped}|null（M227、§4.12）, error|null}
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
6. スキーマ（§4.4）→ 本文（読んだもの。読まなかったものは今の本文のまま）とファイル → 長い本文の分割（zip と同じ）→ 値
   （同期の列の値だけ。Taylis で足した列などの値は今のまま、§4.13）→ 上書きするかどうか（zip と同じく題名・本文・値を比べる）。
7. **Notion で消えたもの（N10）**：前の同期が見たのに今回見えないページ・行・データベースを `GET` で確かめ、404（削除・共有
   を外した）・`in_trash`・`is_archived` なら報告し、版を `deleted` にする（**1 回だけ**報告。また見えれば戻る）。1 回 300 件まで。
   search と query を最後まで読めた回だけ行う。
8. 書き込み（zip と同じ。100 ページごとのトランザクション、木のロック、そのトランザクションが書くデータベースの行のロック
   （§4.13）、実効の権限、`wiki.changed` など）→ リンクと関係 →
   版を覚える（読んで書いた・同じだった・編集されていたので触らなかったもの。次の回はそれが変わるまで読まない）。

### 4.4 変換

| Notion のブロック | Taylis |
| --- | --- |
| 段落・見出し 1〜3（4 があれば `####`） | 段落・`#`〜`###`。トグルの見出し（`is_toggleable`）は M156 から `::: toggle ## 見出し` 〜 `:::`（中身はその中。囲みを開けない所＝リストの項目・引用の中と 3 段目は、前のとおり見出しと中身） |
| 箇条書き・番号付き・ToDo | `- `・`1. `（続けて番号）・`- [ ]`/`- [x]`。子は 4 つの空白（Notion の書き出しと同じ） |
| トグル・コールアウト | `::: toggle 題`・`::: callout 絵文字`（2 段まで。3 段目と、リストの項目・引用の中は `> 💡 …` の引用と箇条書き。zip と同じ。M149）。コールアウトの `color`（`blue`・`blue_background` のどちらも。`default` と、新しいコールアウトの既定の灰色は無し＝アイコンの色）は M156 から `::: callout 💡 tone=blue` |
| 引用・コード・数式・区切り | `> `・言語付きの囲み（中の ``` より長い囲み）・`$$` の行・`---` |
| 表 | Markdown の表（最初の行を見出しに。`\|` は `\|` に、改行は空白） |
| 画像・ファイル・PDF・動画・音声（Notion に置いたもの） | 添付（`![説明](attachment:…)`、画像でなければ `[名前](attachment:…)`）。外のリンクの画像・ファイルはリンク（M220 から数える）。外のリンクの動画（YouTube など）は M220 から埋め込みと同じ URL だけの行 |
| ブックマーク・リンクのプレビュー | M156 から URL だけの行（ドキュメントではカード。説明があれば空行の後の段落に。M220 から説明が URL と同じなら書かない）。URL が 1 行の素の URL として読めない形（末尾の `.` など）なら `[説明か URL](URL)`、Notion のページなら `page:` |
| 埋め込み | M220 からブックマークと同じ URL だけの行（カード。再生は M223）。読めない形なら `[説明か URL](URL)`、Notion のページなら `page:`。提供元（ホスト）ごとに数える |
| 子ページ・子データベース・ページへのリンク | `[題名](page:…)`。同期していないものは題名の文字（報告のつながらないリンク）。**インラインのデータベース**（データベースの `is_inline`）は M220 から埋め込みの行 `![題名](page:…)`（WIKI.md §26.1、最初のビュー。リストの項目・引用の中は前のとおりリンクの行）。**リンクされたデータベース**（ほかのデータベースのビューを見せる `child_database`）は M222 から、そのページだけのビューの埋め込み `![題名](page:<元のデータベース>#view=<ビュー>)`（§4.10） |
| 同期ブロック・列 | 中身の写し（元を読めなければ複製の自分の子）・縦に並べる（M220 から数える） |
| 目次 | M156 から `[[toc]]`（リストの項目・引用の中は書かずに「目次（リストの中）」と数える） |
| パンくず・ボタン・テンプレート・会議メモ・AI ブロック・API が読めないもの | 書かない（数える） |
| ページ・データベース・行のアイコンとカバー | M220 から、Taylis のアイコン・カバーが空のときだけ（§4.9）。絵文字はそのまま、カスタム絵文字は同じ名前が Taylis にあれば `:name:`。カバーは取ってきてそのページの添付にする（Notion に置いたものと Notion のギャラリー（notion.so・Unsplash）。ほかの外のリンクは取らずに数える） |

文字の飾り：太字 `**`・斜体 `*`・取り消し `~~`・コード `` ` ``・リンク・行内の数式 `$…$`。下線は書かない（M220 から数える）。
**色（M230、2026-12-06、WIKI.md §34.26）**：文字の色（`annotations.color` の `red` など）は `{red}…{/}`（同じ色の続きを 1 つに、
中の太字・リンク・メンション・日付のチップもそのまま。改行があれば行ごとに。前後の空白は外）。背景の色（`red_background` など）は、
ほかの飾りが無くリンク・メンションでもなく `=` と改行を含まない文字なら `=={red}文字==`（M156〜M229 は黄の `==文字==` だけで、
黄以外の色は文字のまま）、それ以外は文字のまま（`background:<色>` と数える）。**ブロックの色**（段落・見出し・箇条書き・番号・ToDo・
引用・トグルの `color`。コールアウトは前のとおり `tone=`）は、そのブロックの文字のうち既定の色の切れに付ける（文字の色は `{…}…{/}`、
背景の色は上の `=={…}…==`。M220〜M229 は書かずに `block_color:<色>`・`block_background:<色>` と数えた）。文字として書かれた `{red}`・
`{/}` は `\{red}`・`\{/}`。色を書かないもの：コメント（メッセージの書き方）、テキストのプロパティ（マスは文字のまま見せる。M156〜M229
はここにも `==` を書いていた）、画像・ファイルの説明（alt）とリンクのラベル。zip の取り込み（`notion_export.py`）も同じ：書き出しの
`<mark class="highlight-red">`（`<span>` も）は `{red}…{/}`、`highlight-red_background` は `=={red}…==`（M156〜M229 は黄の `==`）、
`default` と知らない名前は文字だけ。画像の説明（`caption`）は
`![説明](attachment:…)` の alt（ドキュメントでは画像の下のキャプション）。コードの `language` は囲みの言語（`plain text` は無し）。
メンション：人はメールで Taylis の人に合えば `<@uuid>`（通知は出さない）、合わなければ `@名前`。ページ・データベースは
`[題名](page:…)`。日付は M233（2026-12-04）から日付のチップ `<@date:2026-12-03>`、時刻つきは研究室の時間帯の
`<@date:2026-12-03T15:00+09:00>`（Notion の `time_zone` があればその時間帯の時刻として読み、秒は落とす）、範囲は始まりだけ（`date_range`
に数える）。チップは太字などの飾りを持たない（Notion の飾りは落とす。M230 から文字の色だけは `{red}<@date:…>{/}` と残す）。コメント
（メッセージの書き方）は今までどおり読める文字（`2026-12-03`・`2026-12-03 15:00`・`… → …`）。変換の版は `5`（M233 を入れた後の最初の
回は同期済みのページを 1 回読み直し、Taylis で編集していないページは日付がチップになる）。M220〜M232 の間は読める文字だった。
テンプレートのメンション（`@今日` など）は文字のまま（数える）。**変換の版は M230 から `6`**：M230 を入れた後の最初の回は同期済みの
ページ・行・データベースをすべてもう 1 回読み直す（Taylis で編集していないものは色が付いた本文の新しい版になり、テキストのプロパティから
`==` が消える。編集したものは触らず報告に出る。研究室の規模で数分、§4.9 の「変換の版」と同じ）。

| Notion のプロパティ | Taylis の型 |
| --- | --- |
| タイトル | 題名 |
| テキスト・メール・電話 | `text` |
| ID（`unique_id`、`P-12`） | M229 から `unique_id`（接頭辞と **Notion の番号**のまま。Taylis で作る行の次の番号は最大 + 1、§4.10） |
| 数値（書式 percent → percent、yen → yen、ほかは number） | `number` |
| セレクト | `select`（選択肢は Notion の順と色） |
| ステータス | M229 から**ステータス**（`status: true` のセレクト。選択肢は Notion のグループの「未着手・進行中・完了」に。グループの名前で、合わなければ 1 番目・2 番目・3 番目） |
| マルチセレクト | `multi_select` |
| 日付（時刻とタイムゾーン、範囲）・作成日時・更新日時（研究室の時間帯で） | `date` |
| 人・作成者・更新者 | `person`（メールで合う人だけ。合わない人は値から外して数える） |
| チェックボックス・URL | `checkbox`・`url` |
| 関係 | 同期するデータベースのあいだは `relation`（Notion の双方向 `dual_property` は Taylis の双方向。先のデータベース（id の順）が元）。ほかは題名の `text` |
| 数式 | 値の型（文字・数・真偽・日付。配列は文字） |
| ロールアップ | M229 から、関係が同期する関係（上の行）で、先のプロパティが Taylis でロールアップできる型（関係・数式・ロールアップ・ファイルでない）、関数が Taylis にあれば**ロールアップ**（サーバが読むたびに計算）。ほかは値の型（数式と同じ） |
| ファイル | M229 から `files`（Notion に置いたファイルを行のページの添付にしてマスに。外のリンクは前のとおり行の本文の末尾のリンク） |
| ボタン・確認・場所など | 同期しない |

M220 から、値だけになるプロパティ（数式・値のままのロールアップ・同期していないデータベースへの関係）と同期しない
プロパティを、型と入れた形ごとに数え、数式が使う関数と値のままのロールアップの関数も数える（§4.9。M229 からステータス・ID・
ファイル・ロールアップになったロールアップは数えない）。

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
  載せない。つながらないリンクと取れないブロックは数だけをログに（M220 から回の報告の `dropped` にも。§4.9）。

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
- M220（§4.9）：アイコン・カバー（Notion のギャラリーのカバーの URL の形、カスタム絵文字の名前）、インラインのデータベースの
  `is_inline`、`GET /v1/views` と `GET /v1/comments` の答え、日付のメンションの `plain_text` と時間帯、報告の `dropped` の数。
- M222（§4.10）：`GET /v1/views?data_source_id=` がほかのページのリンクされたビューも返すか、リンクされたビューの
  `parent.database_id` がページの `child_database` ブロックの id か（`GET /v1/blocks/<id>` の親でページが分かるか）、
  `configuration.properties[].property_id`・`filter.property`・`sorts[].property` が id か名前か（両方で引く）、`group_by` の形
  （ステータス・日付）、ギャラリーの `cover`、ビューの変更でデータベースの `last_edited_time` が変わるか（変わるなら毎回読まなくて
  よい）、研究室の規模での要求の数。
- M227（§4.12）：（1）`GET /v1/comments?block_id=<ページ>` がブロックに付いたコメント（`parent.type = "block_id"`）も返すか。返すなら
  最初にそれを見た後はブロックごとに聞かない（報告の要求の数で分かる）。返さないならブロックごとに聞く分、最初の回が長くなる（約
  ブロックの数 ÷ 3 秒。30 分で切れて続きは次の回）。（2）Notion でコメントを足す・解決するとページの `last_edited_time` が変わるか。
  変わらないなら、本文が変わらないページに後から付いたコメントは、そのページが Notion で次に編集されるまで来ない（その場合は毎回
  ページの id だけ聞くなどを考える）。（3）文字の一部を選んで付けたコメント（インラインのディスカッション）の `parent` がその
  ブロックか。（4）`display_name.resolved_name`・`created_by` の人の id（Read user information が無いと名前だけ）、ゲスト・
  インテグレーションが書いたもの。（5）`property_id` のコメント（データベースの行のプロパティ）、添付のあるコメント、
  `rich_text` のメンション・リンク・数式の形。（6）解決したディスカッションが返らなくなること（Taylis で解決になる）、Notion で
  解決を戻したときにまた返ること（Taylis で再開）、コメントを消したとき。

### 4.9 M220：取りこぼしを減らし、落としたものを数える（2026-12-04）

WIKI.md §34.3-1・§34.5 の M220（利用者の決定：§34.6 はすべて推奨どおり、2026-12-03）。研究室の本物の Notion をつなぐ最初の
同期で落とすものを減らし、**落としたものを数で報告する**（U2：数式の関数、U3：文字の色、U4：列は、この数で決める）。
移行なし。API は `NotionSyncRunOut.dropped` を足した（OpenAPI と Desktop の型を作り直した）。

**写すようになったもの**（§4.4 の表にも書いた）：

- **ページ・データベース・行のアイコン**：絵文字はそのまま、カスタム絵文字は同じ名前（小文字にして比べる）が Taylis にあれば
  `:name:`。画像のアイコン（アップロード・外のリンク・Notion の組み込みのアイコン）は入れずに数える（WIKI.md §34.4：画像の
  アイコンは作らない）。
- **カバー**（M157）：Notion に置いたファイルと、Notion のギャラリー（`www.notion.so/images/page-cover/…`・
  `images.unsplash.com`）を取ってきて、そのページの添付にし `cover_attachment_id` に。ほかの外のリンクは取らずに数える（サーバから
  任意の外のホストに取りに行かない）。画像でなければ入れない。同じカバー（Notion の保存先のパス）は取り直さない。カバーの添付は
  本文から指されない添付としてそのページに残る（1 ページの添付の上限に数える）。
- **インラインのデータベース** → 埋め込みの行 `![題名](page:…)`。**埋め込み**と**外のリンクの動画** → URL だけの行（カード）。
  **日付のメンション** → 読める文字（M233 から日付のチップ）。
- M156 の分（コールアウトの色 `tone=`・トグルの見出し・`[[toc]]`・黄色の背景 `==…==`・ブックマークの URL の行）は既に
  `notion_blocks.py` にあったので、確かめて数えるだけを足した。

**アイコンとカバーの決まり**：その回に読んだ（Notion で変わった、または初めての）ページ・データベース・行だけで、**Taylis の
アイコン / カバーが空のときだけ**入れる（Taylis でのアイコンの変更は版を作らず「編集された」と分からないため。WIKI.md §34.3-1
（a））。ロックしたページ（M157）には入れない。Taylis で編集されたので触らないページ（N2）にも入れない。今あるページに入れたときは
`PATCH /wiki/pages/{id}` と同じく版の番号（`version`）を 1 進め、木の変更（`meta_seq`）と `wiki.page.updated`（`meta`）を出す（行は
`wiki.rows.changed`）。本文の版は作らない。N14 の上書きでも同じ（空なら入れる）。

**回の報告 `dropped`**：`[{kind, count, pages, examples: [{title, notion_id, page_id}]}]`。多い順（数が 0 の注記は最後）、80 種類
まで、例は数の多いページ 5 つまで。**その回に読んだものだけ**を数える（最初の回はすべて、2 回目からは Notion で変わったもの）。

| `kind` | 数えるもの |
| --- | --- |
| `text_color:<色>` | 文字の色のある文字の切れ（落とす）。**M230 から書く**ので数えない（前の回の報告には残る） |
| `background:<色>` | 背景の色のうち、黄のハイライトにならなかったもの（黄以外の色を黄の `==…==` にした、またはほかの飾りと重なって `==` にできなかった）。**M230 から**はほかの飾り・リンク・メンションと重なるか `=` を含んで `=={色}…==` にできなかったものだけ（ブロックの背景の色の切れも） |
| `underline` | 下線 |
| `block_color:<色>`・`block_background:<色>` | ブロックの色（段落・見出し・リスト・引用・トグルなど。コールアウトは `tone=` なので数えない）。**M230 から書く**ので数えない |
| `columns` | 列（`column_list`。縦に並べた）。`pages` が列を使うページの数（U4：10 以上なら M235） |
| `synced_block`・`synced_block_unreadable` | 同期ブロック（写しにした）・元を読めないもの |
| `embed:<ホスト>` | 埋め込みと外のリンクの動画（URL のカードにした。M223 の提供元を決める数）。M223 の後は、Taylis が埋め込みとして見せるもの（`apps/shared/embed-providers.json` の提供元で、1 行に立てられる URL。`server/app/core/embeds.py`）は数えない |
| `external_file:<種類>` | 外のリンクの画像・ファイル・PDF・音声（リンクにした） |
| `date_range`・`template_mention` | 日付の範囲（M233 から。始まりだけのチップにした）・テンプレートのメンション。M220〜M232 の `date_mention`（日付を文字にした）は M233 で無くなった（前の回の報告には残る） |
| `block:<種類>` | 書かないブロック（ボタン・パンくず・テンプレート・会議メモ・AI ブロック・API で読めないもの・知らない種類） |
| `nested_callout`・`nested_toggle`・`toc_in_list`・`deep_nesting` | 2 段を超える囲み（引用・箇条書きにした）・リストの中のトグルの見出し、リストの中の目次、30 段を超える入れ子 |
| `unresolved_link` | 同期していないページへのリンク |
| `icon:<image\|custom_emoji\|…>`・`cover:<external\|not_image\|…>` | 入れなかったアイコン・カバー |
| `property:<型>:<入れた形>` | 値だけ・同期しないプロパティ（`formula`・`rollup`・`status`・`unique_id`・`files`・同期していない先への `relation`・`button` など）。入れた形は `text`・`number`・`checkbox`・`date`・`select`・`body`（行の本文の末尾）・`none`。`pages` はデータベースの数 |
| `formula_fn:<名前>`・`rollup_fn:<関数>` | 数式が使う関数（`formula.expression` の `名前(`、文字列の中は除く。`prop` は数えない）・ロールアップの関数（U2 で M232 の範囲を決める） |
| `views_unreadable` | Notion がビューの一覧を返さなかった注記（M220 の `views`（ビューの数）は M222 でやめた。移せなかったものは `view:…`・`view_filter:…` など、§4.10・WIKI.md §34.12.2） |
| `comments`・`comments_unreadable`・`comments_failed` | 未解決のコメント（M220〜M226 のサーバだけ。M227 から移すので数えず、移したものは回の `comments`、§4.12）・インテグレーションに Read comments が無い（403）注記・ほかの誤りの注記 |
| `comment_unplaced`・`comment_attachments`・`comment_skipped:<理由>` | M227（§4.12）：本文に無いブロックへのコメントのスレッド（ページ全体にした）・コメントの添付（取らない）・移さなかったコメント（`too_many_threads`・`too_many_comments`・`deleted_in_taylis`・`edited_in_taylis`） |
| `file:<理由>` | 取れなかったファイル（理由は項目の `reason` と同じ。`too_large` など） |

- **保存**：`notion_sync_runs` に列を足さず、`items`（JSON）の最後に `{"kind": "_dropped", "dropped": [...]}` を 1 つ持つ
  （`notion_sync_service.pack_items` / `unpack_items`）。API と画面は項目には出さない。N14 の上書きは項目だけを書き換える。
  M220 より前の回は `dropped: []`。
- **要求の数**：変わったデータベースごとに `GET /v1/views?database_id=`（ページ送り。M222 から毎回すべてのデータベースの
  `GET /v1/views?data_source_id=` とビューごとの `GET /v1/views/{id}`、§4.10）、読んだページ・行ごとに
  `GET /v1/comments?block_id=<ページ>`（ページの id で返るものだけ。ブロックに付いたコメントも入るかは本物で確かめる）。
  研究室の規模（約 430 のページ・行）の最初の回で約 450 回、3 回/秒で約 2.5 分増える。コメントは 403（能力が無い）か、ほかの誤り
  （404 を除く）で 1 回だけ注記してやめる。ビューも同じ。401 は回を `notion_unauthorized` で終える（前と同じ）。N14 の上書きは
  数えない（要求も増えない）。M227 からコメントはブロックごとにも聞き、N14 でも読む（§4.12）。
- **変換の版**：`import_refs.source_version` は `last_edited_time` に変換の版を付けたもの（`2026-12-03T10:00:00.000Z#2`、
  `notion_sync.stamp`・`CONVERTER`）。変換が変わると（M220 で `2`）次の回はすべてのページ・行・データベースを 1 回読み直す：
  Taylis で編集していないものは本文が変われば `import` の新しい版で上書き（§4.8 の初回と同じ）、同じなら版を作らずアイコン・
  カバーだけ。編集されたものは前と同じく「Taylis で編集されたので触らなかった」と 1 回報告に出る。
- **画面**（Desktop / Web）：報告の下に「取り込めなかったもの」の表（種類・数・ページ・例。例は Notion で開く）。12 種類を
  超えれば「さらに n 種類」。種類の名前は 3 か国語（色・ブロック・プロパティの型も）、知らない種類（新しいサーバ）は符号のまま。
- **zip の取り込み**は変えない（書き出しの Markdown にアイコン・カバー・インラインかどうかが無い。WIKI.md §34.3-1 のとおり）。
- **テスト**：`tests/test_notion_blocks.py` に 1（インラインのデータベースとリストの中・埋め込みと説明・外の動画と画像・日付の
  メンション 3 形・テンプレートのメンション・ブロックの色・列・下線・同期ブロック・書かないブロック・数える符号）と M156 の
  ケースの数、`tests/test_notion_sync.py` に 3（アイコン（絵文字・カスタム絵文字・画像）・カバー（Notion のファイル・
  ギャラリー・外のリンク）・インラインのデータベース・`dropped` の数と例と順・保存の形・2 回目：Taylis のアイコンは残る、空なら
  入る（版の番号だけ進む）、ロックしたページは触らない、変わったデータベースが無ければビューは数えない／コメントの 403 は 1 回で
  注記／変換の版を変えるとすべてを 1 回読み直し、同じ本文なら版を作らない）。偽の Notion（`tests/notion_fake.py`）に views・
  comments（403 も）・アイコン・カバー・`is_inline`・ギャラリーのホストを足した。Desktop：`tests/notionSync.test.tsx` に 2
  （表・数の書式・注記の「—」・Notion へのリンク・「さらに n 種類」・M220 より前の回、種類の名前）。

**本物の Notion の最初の同期の前に利用者がすること**：

1. （任意）インテグレーションの能力に **Read comments** を足す（Notion の開発者の画面の「機能」）。足さなければ報告に
   「コメント（数えていない）」と出るだけ。M227 で未解決のコメントを移すには要る（§34.6 U9 は「足す」）。後から足しても、
   それまでに読んだページは次の回にもう一度読まれてコメントが来る（§4.12）。
2. M220 を入れたサーバで同期する（M220 より前に同期していれば、次の回はすべてを読み直すので数分長くかかる）。
3. 最初の回の「取り込めなかったもの」で、文字の色・背景の色の数（U3：多ければ M230）、列を使うページの数（U4：10 以上なら
   M235）、数式の関数（U2：M232 の一覧）を見る。ビューとコメントの数は M222・M227 の見込み。

### 4.10 M222：ビューを移す（2026-12-04）

WIKI.md §34.3-3・§34.12（ページだけのビューの API・画面・古い端末）。移行なし。毎回、データベースごとに
`GET /v1/views?data_source_id=<最初のデータソース>`（ほかのページのリンクされたビューも返る）とビューごとの `GET /v1/views/{id}` を
読み（ビューの変更はデータベースの `last_edited_time` を変えないことがあるため、毎回）、`importer/notion_views.py` で Taylis の
ビューにする。上書き・作り直さない・研究室のビューに触らない規則と報告の符号は WIKI.md §34.12.2。

**ビュー**（Notion → Taylis）：

| Notion | Taylis |
| --- | --- |
| `type`：table・board・list・gallery・calendar | 同じ種類 |
| timeline | **タイムライン**（M231、2026-12-04。それより前は表にして `view:timeline` と数えていた。下の行） |
| form・chart・map・dashboard・知らない種類 | 作らない（`view:<種類>`。チャートは M237、フォームはワークフロー） |
| ビューの id | `n` + Notion の id の SHA-1 の先頭 20 桁（回をまたいで同じ） |
| `name` | 名前（60 字まで。絞り込みを外したら後ろに「（絞り込みを外した）」） |
| `configuration.properties[]`（`property_id`・`visible`・`width`） | `columns`（並び・`hidden`。幅は 60〜1000 px に収める、0 と無しは自動。題名は隠さない。一覧に無い Notion のプロパティは隠す。Taylis にしかないプロパティは後ろに出る） |
| `sorts[]`（`property` か `timestamp`、`ascending` / `descending`） | `sort`（5 つまで。関係・同期しないプロパティは外す：`view_sort:relation` / `property` / `too_many`。`timestamp` は作成日時・更新日時の列） |
| `filter` | `filter`（下の表） |
| `configuration.group_by`（`property_id`・`group_by`・`hide_empty_groups`） | `group_by`（`hide_empty`。日付は日・週・月、年と `relative` は外す。ステータスの `group`（未着手 / 進行中 / 完了）は、M229 でグループつきで移したステータスなら `status_group: true`、そうでなければ外す（`view_group:status_group`）。ボードはセレクト（ステータス）・人・チェックだけ。外したら `view_group:<理由>`） |
| `configuration.sub_group_by`（ボード） | 外す（`view_option:sub_group_by`） |
| calendar の `date_property_id` | `date_prop_id`（日付・作成日時・更新日時の列。無ければ表にして `view:calendar_without_date`） |
| timeline の `date_property_id`・`end_date_property_id`・`preference.zoom_level`・`arrows_by.property_id`・`show_table`・`color_by`（M231） | `date_prop_id`（日付・作成日時・更新日時。無ければ表にして `view:timeline_without_date`）、`end_prop_id`（別の日付の列。同じ列・日付でない列は外して `view_option:end_date`）、`zoom`（`hours`・`day` → 日、`week`・`bi_week` → 週、`month` → 月、`quarter`・`year`・`5_years` → 四半期。ちょうど同じでないものは `view_option:zoom_<段階>`）、`arrows_by`（このデータベース自身への関係だけ。ほかは `view_option:arrows`。Notion の「ブロック元」（先行する行）を指すものとして読む）。`properties` は帯に出すプロパティ（`columns`）、`group_by` は段。左の表（`show_table: true`・`table_properties`）と色分け（`color_by`）は持たない（`view_option:show_table`・`view_option:color_by`）。`center_timestamp` は読まない |
| gallery の `cover`（`page_cover`・`page_content`・`property`・null）・`cover_size` | `cover`（`page_cover`・`body`・`none`（`property` は `view_option:cover_property`））・`card_size`（small・medium・large） |
| table の `wrap_cells`・`frozen_column_index`・`subtasks`、ボードのカバー、プロパティの `date_format` など | 持たない（数えない） |
| リンクされたビュー（`parent.database_id` が同期したデータベースと違う） | 置いたページ（`GET /v1/blocks/<リンクされたデータベース>` から親をたどる）のページだけのビュー（`host_page_id`）。最初のビューだけ（ほかは `view_linked:extra`）、ページが同期していなければ `view_linked:unplaced` |

プロパティは `property_id` / `property` を Notion の id（URL エンコードのままでも戻したものでも）で引き、無ければ名前で引く。

**絞り込み**（Notion → M221 の形、WIKI.md §34.9.1）：

| Notion | M221 |
| --- | --- |
| 条件 1 つ | `{"combinator": "and", "conditions": [条件], "groups": []}` |
| `and` / `or` の中の条件 | `combinator`・平らな `conditions` |
| `and` / `or` の中の `and` / `or`（2 段目） | `groups`（1 段） |
| 3 段目の入れ子 | 移せない（`nested`） |
| `rich_text`・`title`・`url`・`email`・`phone_number`、数式の `string`：`equals`・`does_not_equal`・`contains`・`does_not_contain`・`starts_with` | `equals`・`not_equals`・`contains`・`not_contains`・`starts_with`（`ends_with` は移せない） |
| `number`（数式・ロールアップの `number`）：`equals`・`does_not_equal`・`greater_than`・`greater_than_or_equal_to`・`less_than`・`less_than_or_equal_to` | `equals`・`not_equals`・`gt`・`gte`・`lt`・`lte` |
| `checkbox`：`equals` / `does_not_equal` | `equals`（`does_not_equal` は逆の値） |
| `select`・`status`：`equals` / `does_not_equal`（名前。1 つだけの配列も） | `equals` / `not_equals` と選択肢の id（無い名前・`group_equals` などは移せない） |
| `multi_select`：`contains` / `does_not_contain` | `contains` / `not_contains` と選択肢の id |
| `people`・`created_by`・`last_edited_by`：`contains` / `does_not_contain`（人の id・`"me"`） | 人（メールで合う Taylis の人・`"me"`。合わない人は移せない） |
| `relation`：`contains` / `does_not_contain`（ページの id） | 同期した行の id（同期していない行は移せない） |
| `date`（数式・ロールアップの `date`、作成日時・更新日時の列）、`timestamp` の絞り込み（その列） | 日付の条件（`timestamp` に当たる列が無ければ移せない） |
| 日付の値 `YYYY-MM-DD`・時刻つき | その日（時刻は研究室の時間帯の日） |
| `today`・`tomorrow`・`yesterday` | `{"relative": "today" \| "tomorrow" \| "yesterday"}` |
| `past_week: {}` / `next_week: {}` | `equals` `{"relative": "past_days", "n": 7}` / `next_days` 7 |
| `past_month`・`past_year` / `next_month`・`next_year` | `past_days` 30・365 / `next_days` 30・365（近似。`view_approx:<語>`） |
| `this_week: {}` | `equals` `{"relative": "this_week"}`（月曜始まり） |
| `one_week_ago` を `on_or_after` / `before` で | `{"relative": "past_days", "n": 7}`（範囲の最初の日がちょうど 1 週間前） |
| `one_week_from_now` を `on_or_before` / `after` で | `{"relative": "next_days", "n": 7}` |
| `one_month_ago` / `one_month_from_now` を同じ演算子で | `past_days` / `next_days` 30（近似） |
| `one_week_ago` などをほかの演算子（`equals`・`after` …）で | 移せない |
| `is_empty` / `is_not_empty` | 同じ（チェックには無い） |
| ロールアップの `any` / `every` / `none`、`files`、`verification`、`unique_id`、ボタン・場所など同期しないプロパティ | 移せない |
| 条件が 20 を超える・グループが 10 を超える | 移せない（`too_many`） |

移せない条件が 1 つでもあれば、そのビューの絞り込みを**全部**外し（一部だけ当てると見える行が Notion と変わる）、名前に印を付けて
`view_filter:<理由>`（`op:ends_with`・`option`・`person`・`row`・`property`・`nested`・`relative:equals:one_week_ago` など）と報告する。

**要求の数**：1 回あたり「同期するデータベースの数 + ビューの数 + リンクされたデータベースの数（置いたページを探す
`GET /v1/blocks`）」回ほど増える。研究室の規模（データベース 20、ビュー 60 ほど）で約 80 回、3 回/秒で 30 秒ほど。N14 の上書きを
データベースにしたときは、そのデータベースのビューだけを読む。

**テスト**：`tests/test_notion_views.py`（10）・`tests/test_notion_sync_views.py`（2）・`test_notion_blocks.py`（+1）。偽の Notion に
`add_view`（`linked_from` でリンクされたビュー）、`GET /v1/views?data_source_id=`・`GET /v1/views/{id}`（WIKI.md §34.12.6）。

### 4.11 M229：ステータス・ID・ファイル・ロールアップ（2026-12-04）

WIKI.md §34.3-10・§34.16。対応は §4.4 の表。移行なし。`importer/notion_sync.py` の別の関数（`_rollup_guess`・`_schema`・
`_adopt_value_columns`・`_status_groups`・`_plan_rollups`・`_plan_unique_ids`・`_plan_cell_files`・`_write_database`）に分けた。

- **ステータス**：Notion のスキーマの `status.groups`（`option_ids`）で選択肢をグループに。グループの名前（To-do・In progress・
  Complete・未着手・進行中・完了 など）で、合わなければ並び（1 番目が未着手）で決める。どのグループにも無い選択肢は未着手。
  前の同期が作ったグループの無いセレクトは同じプロパティのままステータスになる。
- **ID**：Notion の番号をそのまま値に、接頭辞もそのまま。スキーマの `next` は同期した番号の最大 + 1 で、**下げない**（書くときに
  保存されている `next` と比べ、同期の途中に Taylis で作った行の番号を取り返さない）。同期するデータベースで Taylis で行を作ると
  次の番号が付くが、Notion でその後に作った行も Notion の番号で来るので、**同じ番号が 2 つになることがある**（Notion が元なので
  直さない。Taylis で行を作らない運用なら起きない）。Taylis で足した ID（Notion に無い列）は、同期が作る行にも次の番号を付ける
  （レビュー v0.1.105-main から、書くときにデータベースの行のロックの下で取る。§4.13）。
- **ファイル**：行の値の `files` で Notion に置いたもの（`type: file`）を取ってきて行のページの添付にし、マスに id を入れる。
  鍵は前の「本文の末尾のリンク」と同じなので、前に取ってきたファイルは読み直さずにマスへ移る。外のリンク（`type: external`）は
  前のとおり本文の末尾のリンク。1 マス 100 まで。
- **ロールアップ**：関係が同期する関係で、先のプロパティと関数が使えるもの（§4.4）はロールアップ。設定はすべてのスキーマを作った
  後に、関係の列と、関係先のデータベースの同じ名前の列（タイトルなら `title`）で決める。値は書かない（サーバが読むたびに計算する
  ので Notion の計算と同じになる。読めない行は数えない）。ほかは値の型のまま、`property:rollup:<型>` と `rollup_fn:<関数>` を数える。
- **前に値で作った列**（M229 より前の同期）：同じ名前で前の形の型（ID はテキストか数、ロールアップは文字・数・チェック・日付）の
  プロパティが Taylis で型を変えられていなければ、**同じプロパティのまま新しい型にする**（同じ名前の列が 2 つにならない）。その
  プロパティにかかっていた保存したビューの絞り込み・並べ替え・合わない集計・まとめは外す（型が変わると意味が変わるため）。
- **変換の版**を `3` にした：M229 を入れた後の最初の回はすべてのページを 1 回読み直す（ファイルのリンクが本文の末尾から消え、
  Taylis で編集していない行は `import` の版で 1 回上書きされる）。Taylis で編集された行は前のとおり触らず、本文の末尾のリンクも
  残る（マスにはファイルが入る）。
- **テスト**：`tests/test_notion_sync.py` の最初の回（ステータスのグループ・ID の番号と `next`・ファイルのマスと本文・ロールアップ
  の型・値のままのロールアップの `dropped`）を直し、M229 の 1 つ（ロールアップの設定と値・ファイルの `computed`・前の回のテキストの
  ID が同じプロパティのまま一意の ID になりビューの絞り込みが外れる・Taylis で作った行の番号と次の回の `next`）を足した。

### 4.12 M227：Notion のコメントを移す（2026-12-04）

WIKI.md §34.3-8・§34.6 U9（利用者の決定：インテグレーションに Read comments を足す）・§34.20。**移行なし**（M226 の `wiki_comments` と
`import_refs`）。API は `NotionSyncRunOut.comments` を足した（OpenAPI と Desktop の型を作り直した）。`importer/notion_comments.py`
（読み方は `notion_sync.py` の `_probe_comments`・`_read_comments`、ブロック → 行の表は `notion_blocks.py` の `Rendered.lines`）。

**読む**

- その回にブロックを読んだページ・行（N6：Notion で変わった・初めて・N14 の上書き）ごとに `GET /v1/comments?block_id=<ページ>`、
  続けてそのページのブロックごとに `GET /v1/comments?block_id=<ブロック>`（子ページ・子データベース・列・同期ブロックの入れ物と、
  ほかのページの同期ブロックの写しの中は聞かない）。ページの答えにブロックのコメント（`parent.type = "block_id"`）があれば Notion は
  ページの id ですべて返すと分かるので、その回はもうブロックごとに聞かない（§4.8 の M227（1））。同じコメントは id で 1 つにする。
- Notion が返すのは未解決のものだけ（古い順）。`discussion_id` ごとにスレッドにする。
- 回の初めに 1 回だけ（最初のページで）聞いて、コメントを読めるかを決める（その答えは最初のページを読むときに使い回す）。403 なら
  `comments_unreadable` を注記してその回はもう聞かない、ほかの誤りは `comments_failed`（M220 と同じ）。
- **全部は読めなかったページ**（能力が無い・誤り・30 分の打ち切り）は、覚える版の末尾に `n` を付ける（`2026-12-03T10:00:00.000Z#4n`）。
  コメントを読める回は、そのページが Notion で変わっていなくてももう一度読む（能力を後から足したときも、次の回にコメントが来る）。
  読めない回は読み直さない（毎回すべてを読み直さない）。
- 打ち切りはブロックの読み込みと同じ 30 分（N11）。ページのコメントの途中で切れたら、そこまでのものを書き、そのページは `n` で次の回へ。
- **変換の版を `4` にした**：M227 を入れた後の最初の回はすべてのページ・行を 1 回読み直してコメントを読む（本文が同じなら版は作らない）。

**書く**（ページ・リンク・関係を書いた後、ページごとに 1 つのトランザクション。ページの行を共有ロック（`FOR SHARE`、コメントの作成と
同じ）で持つので、位置を置く間 head は変わらない）

| Notion | Taylis |
| --- | --- |
| ディスカッション（`discussion_id`） | スレッド（`import_refs (kind = 'comment_thread')`） |
| コメント（古い順） | スレッドのコメント（`kind = 'comment'`）。`created_at` は Notion の `created_time`、Notion で直されていれば `edited_at` に `last_edited_time`。`client_id` は Notion のコメントの id の UUIDv5 |
| ページへのコメント | ページ全体のスレッド（`anchor` なし） |
| ブロックへのコメント | そのブロックが本文になった行（変換が返す「ブロック → 行」の表。子の行も含む）。`quote` はその行の読む人に見える文字（`visible_line`）の先頭 60 字（スマホがブロックに付けるのと同じ）。`place` で引用のある行に狭め、変換した本文と head が違えば（行の末尾の外のファイルのリンク・長い本文の分割）`reanchor` で head に写す |
| 本文に無いブロック（書かないブロック・「続き」のページに行った・写せなかった） | ページ全体のスレッドで、最初のコメントの頭の行に「（Notion ではブロックへのコメント。場所は移せませんでした）」（`comment_unplaced`） |
| 行のプロパティへのコメント（`property_id`） | ページ全体のスレッドで、頭の行に「（Notion ではプロパティ「名前」へのコメント）」 |
| `created_by` がメールで Taylis の人に合う | その人が書いたコメント（N9 と同じ対応） |
| 合わない人・ゲスト・インテグレーション、人のメールを読めない（Read user information が無い） | 同期の作者（§4.5）が書いたコメントで、本文の頭に「（Notion：名前）」（名前は `display_name.resolved_name`、無ければ Notion の人の名前） |
| `rich_text` | メッセージの書き方（太字・斜体・取り消し・コード・リンク・数式・改行。ハイライト・色・下線は無し）。人のメンションはメールで合えば `<@id>`、合わなければ `@名前`。ページのメンションは題名の文字（メッセージの書き方に `page:` のリンクが無いため。Notion の URL のリンクはそのまま） |
| 添付（`attachments`） | 取らない。本文の最後に「（Notion の添付 n 件は移していません）」（`comment_attachments`） |
| 4,000 字を超える本文 | 4,000 字で切る（最後に「…」） |

**誰にも知らせない**：活動（`page_comment`）・`wiki.commented`・プッシュ・（M228 の）フォローは作らない（過去の記録なので）。ページを
開いている人の画面のために、変わったページごとに `wiki.comments.changed`（`thread_id: null`）を 1 つだけ出す。未読の点は Taylis で
書かれたものと同じに数える（読んだ位置より後の、ほかの人のコメント）。移したコメントの書き手が Taylis の人なら、その後の Taylis での
返信はその人に知らせる（M226 のスレッドの参加者）。

**次の回から**（そのページを読んだ回だけ）

- 新しいディスカッション・返信だけを足す（`import_refs` にあるものは足さない）。
- Notion で直されたコメントは、Taylis で誰も直していなければ（今の本文のハッシュが覚えたものと同じ）書き直す（`updated`）。Taylis でも
  直されていれば触らない（`comment_skipped:edited_in_taylis`）。
- **Notion が返さなくなったスレッド**（Notion で解決・削除）：そのページのコメントを**すべて読めた回だけ**、同期が作ったスレッドで、
  Taylis で誰も返信していなければ解決にする（解決した人は同期の作者、`resolved`）。**1 回だけ**（`import_refs` の版に `r:<解決の時刻>`）：
  Taylis で誰かが再開したらそのまま。Taylis で返信のあるスレッドは開いたまま（話が Taylis で続いている）。
- 同期が解決にしたスレッドを Notion がまた返したら（Notion で解決を戻した）、再開する（`reopened`。位置は解決したときの版から head
  へ）。Taylis の人が解決にしたものは再開しない。解決済みのスレッドにも Notion の新しい返信は足す。
- Taylis で消したスレッドは作り直さない（その新しい返信は `comment_skipped:deleted_in_taylis`）。Notion で 1 件だけ消されたコメントは
  Taylis では消さない（N10）。
- Taylis で作ったスレッドとコメントには触らない。上限はコメントの作成と同じ（1 ページの未解決 200・1 スレッド 500。超えた分は
  `comment_skipped:too_many_threads` / `too_many_comments`）。
- Notion で本文が変わってページが上書きされると、未解決のスレッドの位置はほかの保存と同じくサーバが付け替える（M226）。同期は前に
  置いた位置を置き直さない。
- Taylis で編集されたので触らないページ（N2）はブロックを読まないので、コメントも読まない。N14 で上書きすると読む。
- 移さなかったもの（`comment_skipped:…`・`comment_unplaced`・`comment_attachments`）は、そのページを読んだ回ごとに数える（M220 の
  `dropped` と同じく「その回に読んだもの」）。

**回の報告**：`comments {threads, comments, updated, resolved, reopened, skipped}`（コメントを読んだページが無い回・読めない回は
`null`）。M220 の `dropped` の `comments`（数えただけ）は M227 から出さない（前の回の報告には残る）。保存は `_dropped` と同じく
`notion_sync_runs.items` の JSON に `{"kind": "_comments", "comments": {...}}`（`_dropped` の前。`notion_sync_service.pack_items` /
`comments_of`）。監査 `wiki.notion_synced` の `details.comments` とログにも出す。管理画面に出すのは Desktop の後の作業（今は `dropped`
の新しい種類が符号のまま出る）。

**要求の数**：読んだページ・行ごとに 1 + そのブロックの数（Notion がページの id でブロックのコメントも返すと分かれば 1）、回ごとに 1
（読めるかの確かめ）。研究室の規模（約 430 のページ・行、ブロックは見込みで数千）の最初の回で数千回、3 回/秒で 20〜40 分なので、30 分で
切れて 10 分後の回が続きを読む。2 回目からは Notion で変わったページだけ。

**テスト**：`tests/test_notion_sync_comments.py`（6：ページ・ブロック・トグルの中のブロック・書かないブロック・プロパティのコメント、
人（メールで合う・合わない・知らない人）とメンション、添付、Notion の時刻、知らせない（活動・`wiki.commented`・プッシュが無い、
`wiki.comments.changed` だけ）、本文が変わらない、`import_refs`。もう一度の回：何も変わらなければ何もしない、Taylis のスレッド・返信・
直したコメント・消したスレッド、Notion の返信・直し・新しいディスカッション・解決（返信のあるものは開いたまま）・本文の変更で位置が
付いていく・解決を戻すと再開・また解決・Taylis で再開したら触らない。Read comments が無い → 足した後の回で読み直す。ページの id で
ブロックのコメントが返る Notion。コメントの途中の打ち切り。N14）、`tests/test_notion_blocks.py`（+3：ブロック → 行の表（見出し・
空行がまとまる段落・リストの子・トグル・引用・入れ子のコールアウト・表の行・書かないブロック・列・同期ブロック）、コメントの書き方、
聞くブロック。ほかのケースの本文でも表が本文に合うことを確かめる）、`tests/test_notion_sync.py` の M220 の 2 つ（`comments` を数えず
に移す、403 で `comments: null`）。偽の Notion に `add_comment`（ページ・ブロック・プロパティ・返信・知らない人・添付）・
`edit_comment`・`resolve`・`page_lists_block_comments`。

### 4.13 レビュー v0.1.105-main：Taylis で足した列と再同期（2026-12-05）

REVIEW-v0.1.105-main の Notion 同期の 3 件（M229、未配布）。**移行なし**、API の変更なし。直したのは zip の取り込みと共有する
`importer/notion_import.py`（`_plan_places_and_values`・`_write_pages`・`_lock_databases`・`_row_values`・`_write_database`・
`rebase_schema`）と `notion_sync.py`（`_plan_unique_ids`・`_write_database`）、`wiki/dbschema.py` の `take_numbers`（`skip` を足した）。
zip の取り込み（WIKI.md §6.4）も同じ規則になる。

**#1（P1、未配布）：Notion を再同期すると、Taylis で採番した既存行の番号が消える**

- 原因：同期（と zip の取り込み）は行の値を同期の列だけから作り直し、今の値と違えば `import` の版で値をまるごと置き換えていた。
  Taylis で足した一意の ID は、列を足したときに今の行へ番号を書く（行の版は作らない）ので、行は「取り込んだ後に変わっていない」の
  まま。次の回は番号の無い値と比べて「変わった」になり、Notion でも Taylis でも何も変えていないのに番号が消えた。Taylis で足した
  ほかのプロパティ（テキスト・セレクト・ファイルなど）の値も同じ（N14 の上書き、型の変更で書き直された値など）。
- 直し：既存の行は、**同期が管理する列**（その回に Notion の列に対応したプロパティ、列 ID で）の値だけを Notion の値にし、ほかの
  プロパティの値は今の値を引き継ぐ（`_plan_places_and_values`）。そのうえで今の値と比べるので、何も変わっていない行は書かない（版も
  `props` の版も増えない）。Notion で変わった行（題名・本文・同期の列）は今までどおり `import` の版で上書きし、Taylis の列の値は残る。
  N14（「Notion の内容で上書き」）も同じ。
  - Notion で消した・名前を変えた列の前のプロパティも同期が管理しない列になり、値が残る（N10：Notion で消したものは Taylis では
    消さない。前は上書きのたびに空になっていた）。要らなければ Taylis で列を消す。
  - Taylis でマスを直した行は、前のとおり「編集された」で触らない（N2）。

**#2（P2）：Notion 同期と Taylis の行作成が重なると、同じ列で同じ番号を発行する**

- 原因：Taylis で足した一意の ID の番号を、同期は計画のとき（ロックの前）に新しい行へ割り当てていた。計画と書き込みの間に Taylis で
  行が作られると（行の作成はデータベースの行を `FOR UPDATE` でロックして `next` を取る）、書き込みは `next` を大きい方にそろえる
  だけで、同期の行には計画のときの番号が入った（両方 3）。
- 直し：番号は**行を書くときに**取る（`_row_values`。`take_numbers` で、同期が Notion の番号を入れる列は `skip`）。書き込みの
  トランザクション（100 ページ）ごとに、木のロックの後・ページのロックの前に、そのトランザクションが書くデータベースの行を id 順に
  ロックし、コミットまで持つ（`_lock_databases`。スキーマを書く・行を作るなら `FOR UPDATE`、既存の行を上書きするだけなら
  `FOR SHARE`。行の作成・マスの保存と同じ順と強さ）。取った `next` はそのトランザクションで保存し、`schema_version` は上げない（行の
  作成と同じ、WIKI.md §34.16.6）。途中で作られた行は同期の行の前か後の番号になり、重ならない。
- 行を書くときは、同期の列の値をその時のプロパティで確かめ直す：計画の後に Taylis で消された・型を変えられたプロパティの値と、
  消された選択肢は書かない（次の回に書く）。

**#3（P2）：Notion 同期中に追加した列が、成功応答の後で消える**

- 原因：書き込みは計画した定義（計画のときのスキーマに同期の変更を加えたもの）でスキーマをまるごと置き換えていた。ロックの下で
  照合していたのは一意の ID の `next` だけで、計画と書き込みの間に Taylis で足した列（`LocalNote`）・名前・並び・選択肢の変更が消えた。
- 直し：データベースの行のロックの下で、計画のときの定義（読み込んだときの写し）と今の定義を比べ、**同期の変更だけを今の定義に
  載せる**（`rebase_schema`）。計画の後に `schema_version` が上がった（Taylis で列が変わった）ときも、行の作成で `next` だけが進んだ
  （`schema_version` は上がらない）ときも同じ処理で、何も変わっていなければ計画どおりになる。
  - 同期が変えなかったプロパティは今の定義のまま（Taylis で足した・名前を変えた・並べ替えた・型を変えた・消したもの）。並びは今の
    定義の順。
  - 同期が変えたプロパティは、キーごとに：Taylis が変えていないキーは同期の値、両方が変えたキーは Taylis の値。ただし選択肢は
    Taylis の選択肢に同期の新しい選択肢（id も名前も今の定義に無いもの）を足し（同期の行がその id を持つため）、一意の ID の `next` は
    大きい方（下げない、§4.11）。Taylis で型を変えたプロパティは Taylis のまま。
  - 同期の新しいプロパティ（Notion の新しい列、双方向の関係の逆側）は最後に足す。
  - 両方が同じ名前の選択肢を足したときは Taylis のものだけを残し、同期の行のその値はその回は書かない（次の回に名前で Taylis の選択肢
    に合う）。
- 「編集された」データベース（題名・説明を Taylis で変えたもの）のスキーマは、前はすべてのページの書き込みの後に書いていた。ほかの
  データベースと同じく、その行より前（データベースのページの位置）で書くようにした（行の値の確かめと番号が、同期の新しい列を含む
  定義で行えるように）。

**テスト**：`tests/test_notion_sync.py`（+4。どれも直す前のコードで失敗した）：レビューの順（2 行を同期 → Taylis で ID を足す（1・2）→
どちらも変えずに再同期 → 番号はそのまま、版・`schema_version` は増えない → Notion で題名を変えた行は上書きされ、番号は残る）、Taylis の
テキストの列（マスを直した行は触らない → N14 の上書きで題名は Notion、テキストと番号は残る）と Notion で名前を変えた列の前の
プロパティの値、計画と書き込みの間に Taylis で行（3）と列（`LocalNote`）を作る（同期の行は 4、`next` は 5、`LocalNote` は残る、次に
Taylis で作る行は 5）、Notion の新しい列と選択肢 × Taylis の新しい列（位置も）と同じプロパティへの選択肢の追加・色の変更（両方が残り、
同期の行の値は新しい選択肢）。`tests/test_notion_import.py`（+1）：zip でも、Taylis で足した ID と列は再実行で残り（同じ zip は何も
書かない）、新しい行は次の番号、新しい列は最後。
