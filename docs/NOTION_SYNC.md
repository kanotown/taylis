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
| N7 | 変換 | API のブロックの JSON を Taylis の Markdown に変える。対応は zip の取り込みと同じ範囲（見出し・段落・リスト・ToDo・トグル・コールアウト・引用・コード・数式・表・区切り・画像とファイル・ブックマークと埋め込み（リンクに）・子ページ・子データベース・同期ブロック（写し）・列（縦に並べる））。データベースのプロパティは API が型を持っているので型の推測は要らない。取れないものは WIKI.md §6.5 と同じ | 同じ見え方。zip と同期を行き来しても揺れない |
| N8 | ファイル | 画像・添付は同期のときに取ってきて Taylis の添付にする（Notion のファイルの URL は 1 時間で切れる）。大きさの上限は取り込みと同じ。同じファイル（Notion の id とサイズで判断）は取り直さない | 期限切れのリンクを残さない |
| N9 | 人 | メンション・人のプロパティは、Notion の人のメールで Taylis の人に対応させる。合わなければ名前の文字のまま | 取り込みと同じ考え |
| N10 | Notion で消したもの | Taylis では**消さない**。報告に「Notion で削除・アーカイブ」と出す | 誤って消える怖さを無くす。必要なら管理者が手で消す |
| N11 | 時刻と実行 | 既定は毎日 4:00（研究室の時間帯）。「毎時」「毎日 HH:MM」「止める」を選べる。「今すぐ同期」もある。同時に 1 つ（リース）。上限（429）は `Retry-After` を待つ。1 回の同期は 30 分で打ち切って、続きは次回 | 夜にまとめて。研究室の規模なら 1 回数分 |
| N12 | 報告と監査 | 回ごとに、足した・上書きした・編集されたので触らなかった・Notion で消えた・取れなかったもの（理由つき）の数と一覧を残す（最近 20 回）。監査 `wiki.notion_synced`。失敗は管理画面に赤で、続けて 3 回失敗したら管理者へ活動の通知 | 黙って止まらないように（CLAUDE.md：エラーを黙って捨てない） |
| N13 | 画面 | Desktop / Web の 管理 →「ドキュメント」に「Notion から同期」：トークン（入れる・確かめる（Notion のワークスペース名と共有されたページ数）・消す）、置き場所と共有、時刻、「今すぐ同期」、最後の回の報告。iOS / Android の管理画面は作らない（ほかの管理と同じ） | |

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
```

- トークンが無い・Notion が 401 を返す `409 notion_sync_not_configured` / 失敗の回に `notion_unauthorized`。
- 鍵の保存は M197 の `provider_keys`（`SECRET_KEY` が 32 字以上のサーバだけ。無ければ `409 provider_key_storage_unavailable`）。

## 3. 順番

- **M212**：サーバ（Notion の API の読み手（偽の Notion で試す）、ブロックの変換、同期の本体（zip の取り込みの規則と
  `import_refs` を共有）、予定と実行のループ、API、テスト、OpenAPI）。
- **M213**：Desktop / Web の管理画面。
- 本番：taylis.kano-lab.com で、利用者が Notion のインテグレーションを作り、研究室のページを共有し、トークンを管理画面に入れる。
