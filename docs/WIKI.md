# WIKI（ドキュメント：研究室のマニュアルとノート、Notion の置き換え）

2026-10-07 の設計。**M120（サーバ：木と権限）・M121（Desktop / Web）・M122（iOS / Android）・M123（データベース：サーバと Desktop / Web）・M124（スマホのデータベース）・M125（Notion の取り込み）は実装済み**（2026-10-07、§14〜§21）。残りは M126（任意）。
2026-10-08 に「Notion の使い心地に近づける」（データベースとビューを利用者が育てる・テンプレート・見たまま編集、スマホの見たまま編集も後で）を設計して利用者が決めた（§22、M144〜M153）。**M144・M145・M147・M149・M150・M151 は実装済み**（2026-10-08、§23〜§28）。
利用者（研究室の教員）の要望：研究室の Notion を Taylis の中の GitBook / Notion のような知識ベースに置き換えたい。
§13.2 の質問は 2026-10-07 に利用者が推奨どおりに決めた。Q8（データベース）は同じ日に答えがあった：**関係（relation）とカレンダーのビューを使っている、行数は数百**。これで M123 の範囲を広げた（§5.7・§5.8・§12）。Q9（書き出しのサンプル）は 2026-10-07 に実物の書き出しをもらった（§6.1）。

利用者の回答（2026-10-07）：

| 質問 | 回答 |
| --- | --- |
| Notion で使っているもの | ふつうのページ（見出し・リスト・画像・表）、**データベース**（論文リスト・備品台帳・学生の進捗などの表）、**入れ子のページ**（ページの木） |
| 見える人の決め方 | Notion のような**ページごとの共有設定**（チャンネルのメンバーだけでは足りない） |
| ログインしていない人への公開 | 今は要らない（後で足せるようにしておく） |
| Notion からの取り込み | ほぼ確実に要る（Notion の書き出し「Markdown & CSV」、サブページを含む zip） |

画面の名前は「ドキュメント」（英語 Docs、中国語 文档。2026-10-07 決定、§13 Q12）、コード上の名前は `wiki`（モジュール `app/modules/wiki/`、表 `wiki_*`、API `/wiki/*`）。

## 0. 結論

- **新しい実体「ページ」（`wiki_pages`）を作り、キャンバスの本文・版・保存・マージ・描画・エディタを部品として使い回す。**
  キャンバスに「持ち主 = 会話 | ウィキ」を足す一般化は採らない（§2）。
- **木は 1 つ**（ワークスペースの「ドキュメント」）。最上位のページが Notion のチームスペースの代わりになる。スペースの表は作らない。
- **権限は Notion と同じ「親から受け継ぐ + ページごとに足す / 絞る」。** 相手は「ワークスペースの全員（ゲストを除く）」「グループ」
  「人」、段階は「閲覧 / 編集 / フルアクセス」。受け継いだ結果（実効の権限）を表 `wiki_effective_grants` に持ち、権限・移動の
  たびに同じトランザクションで部分木を計算し直す。読めないページは存在ごと隠す（404）。管理者も黙っては読めない（§4）。
- **データベースは「行がページ」**：型付きのプロパティ（テキスト・数値・セレクト・マルチセレクト・日付・人・チェック・URL・作成 / 更新の
  日時と人）と**関係（relation、一方向 / 双方向、読めない行は「アクセスできないページ」）**、表のビュー（並べ替え・絞り込み・列）と
  **カレンダーのビュー**。ロールアップ・数式・ボード・ギャラリーは v1 に入れない（§5。2026-10-07 の Q8 の答えで関係とカレンダーを v1 に入れた）。
- **Notion の取り込みは管理者のコマンド**（`app.cli import-notion`、Slack・Mattermost と同じ `import_refs` で何度でも実行できる）。
  ページ・木・データベース（CSV → 型を推測）・画像とファイル・ページ間のリンクを移す。共有設定・コメント・ビューは移らない（§6）。
- **検索と「AI に聞く」は、本人が読めるページだけ**（同じ実効の権限で絞る）。全体に公開されていないページは、ボットの
  `allow_private` があるときだけ AI に送る（§8）。
- マイルストーンは **M120〜M126**（§12）。v1 は M120〜M125（木と権限 → Desktop / Web → スマホ → データベース → 取り込み）。

## 1. 目標と、v1 に入れないもの

### 1.1 研究室にとっての「Notion の置き換え」

| Notion での使い方 | 研究室の例 | v1 でできること |
| --- | --- | --- |
| マニュアル（入れ子のページ） | 新入生ガイド > 計算機の使い方 > GPU サーバの予約、実験装置の手順、研究室の決まり | 木・パンくず・目次・ページ間のリンクとバックリンク・画像・表・数式・コード |
| ノート | ゼミの資料、勉強会のメモ、学会の参加報告 | ページ（キャンバスと同じ Markdown と自動保存・マージ・履歴） |
| データベース | 論文リスト（著者・年・会議・タグ・読んだ人）、備品台帳（品名・場所・購入日・担当）、学生の進捗（学年・テーマ・段階・指導教員） | 型付きのプロパティと表のビュー、行ごとの本文、CSV の書き出し |
| 共有設定 | 「教員だけ」のページ、M2 の学生だけのページ、個人のメモ | ページごとの共有、受け継ぎ、グループ（`faculty`・`m2` など名簿の管理グループも使える） |
| 取り込み | 今の Notion の全部 | `import-notion`（§6） |

### 1.2 v1 に入れないもの（理由）

| 入れないもの | 理由・代わり |
| --- | --- |
| ブロック単位の編集とドラッグ & ドロップ | 本文は Markdown 全体（D24、CANVAS.md §3 の案（b）を採らなかった理由と同じ：3 端末にブロックエディタを作る費用）。並べ替えはページ単位（木）だけ |
| データベースのロールアップ・数式 | 実装と 3 端末の表示の費用が大きい。取り込みでは「取り込んだ時の値」をテキストとして残す（§6.4）。関係（relation）は 2026-10-07 の Q8 の答えで v1 に入れた（§5.7） |
| ボード・ギャラリーのビュー | 表とカレンダー（§5.8、Q8 の答えで v1 に入れた）から。ビューは種類の値を足すだけで増やせる形にした（ボードは次の段、§5.6） |
| 行ごとの共有設定 | 行はデータベースの権限をそのまま使う（表を見る人ごとに行を絞らずに済む） |
| ページへのコメント（範囲・ページ全体） | v1 は作らない（§13 Q7、2026-10-07 決定）。ページのリンクを会話に貼り、そのスレッドで話す |
| リアルタイムの共同編集・カーソル | キャンバスと同じ「自動保存 + サーバのマージ」。編集中の表示（presence）は後（M126 以降） |
| ログインしていない人への公開（公開リンク・Web 公開） | 今は要らない。§4.9 で後から足せる形を残す |
| 見たまま編集（WYSIWYG） | v1 はキャンバスと同じ Markdown + プレビュー。Desktop / Web のリッチ入力（TipTap、2026-10-06 のリッチな入力欄）の流用は後（§7.3、§13 Q6）。**2026-10-08 に見直した**：Desktop / Web は M150〜M151、スマホは M153（§22.6・§22.7） |
| 複数のスペース（チームスペース） | 最上位のページとその共有設定で足りる。必要になれば `wiki_spaces` を足しても今の表は変えずに済む（§3.1） |

## 2. 中心の決定：キャンバスを広げるか、新しい実体か

### 2.1 キャンバスの今の作り（読んだもの）

- サーバ `server/app/modules/canvases/`（約 3,000 行）。`merge.py`（3-way マージ、純粋関数、412 行）、`markers.py`（タスクの印、純粋関数）、
  `service.py`（1,346 行）。
- `service.py` のほぼすべての操作が会話に結び付いている：`_load` は `channels.require_member`、権限は `channel.is_dm`・
  `posting_policy`・チャンネルの owner、イベントは `audience_type="channel"`、検索は `channel_id IN (自分の会話)`、画像の
  アクセスは `attachments.channel_id`、共有メッセージ（コメントのスレッド）、会話のタブ、`export-channel`、タスクとの連携（M80）。
- 純粋で会話に依存しないもの：マージ（`merge.merge3`）、本文の整形（`clean_body`）、タスクの数（`count_tasks`、
  `only_tasks_toggled`）、差分の行数（`line_changes`）、画像の参照（`attachment_refs`）、メンションのトークン（`mention_tokens`）、
  版の整理の方針（24 時間・10 分ごと）。
- Desktop：`CanvasBody.tsx`（描画）・`CanvasEditor.tsx`（エディタ、ツールバー、表、@ の候補）・`canvasSave.ts`（保存の状態機械）・
  `CanvasHistory.tsx`・`canvasText.ts`・`canvasScrollSync.ts` はほぼ会話に依存しない。会話に依存するのは `CanvasPane.tsx`（会話の
  タブ・共有）と `canvasAccess.ts`（権限の表示）。iOS・Android も同じ分け方（`CanvasBodyView`、`CanvasSave`、セクション編集）。

### 2.2 案の比較

| 観点 | （a）キャンバスを一般化（`owner = channel \| wiki`） | （b）新しい実体 `wiki_pages` + キャンバスの部品を共有 ★推奨 |
| --- | --- | --- |
| 権限 | `service.py` のすべての関数に「会話 / ページの権限」の分岐が入る。1 か所の見落としがそのまま漏れになる | ページの権限は `wiki` モジュールの 1 つの関数（`require_level`）だけ。キャンバスの権限のコードは触らない |
| 木・並び・データベース | `canvases` に `parent_id`・`position`・`kind`・`props` を足し、会話のキャンバスでは使わない列が増える | ページだけの列として素直に持てる |
| 今のキャンバスへの影響 | 成熟した機能（M41〜M83、3 端末）を作り直すことになり、回帰の危険が大きい | 純粋な部品を `app/core/doctext/` に移すだけ（振る舞いは変えない、キャンバスのテストで確かめる） |
| イベント・同期 | 会話の audience とページの audience が同じイベントに混ざる | `wiki.*` イベントとして別に設計できる（§10） |
| 「会話に属するキャンバス」と「ドキュメントのページ」の使い分け | 1 つの一覧に 2 種類が混ざる | 別の物として説明できる（会話の議事録・週報はキャンバス、長く残す知識はドキュメント）。行き来は「ドキュメントへ移す」（§2.4） |
| 費用 | 小さく見えるが、分岐とテストの組み合わせが増える | 表と API は新しく作るが、保存の手順・マージ・描画・エディタは使い回す |

**推奨は（b）。** 理由：

1. 権限の境界がはっきりする（ページの権限は会話のメンバーシップとまったく別の仕組みなので、同じコードに混ぜない）。
2. キャンバスは 3 端末で完成しており、触る量を最小にしたい（CLAUDE.md「小さな変更で済むなら大きな書き直しをしない」）。
3. 本文の形式・保存のプロトコル・マージ・版の作りは **同じもの** を使うので、3 端末の利用者には同じ編集の感覚になる。

### 2.3 共有する部品（M120 で切り出す）

| 部品 | 今 | 切り出し先 | 使う所 |
| --- | --- | --- | --- |
| 3-way マージ | `canvases/merge.py` | `app/core/doctext/merge.py`（中身はそのまま移す。`canvases/merge.py` は再エクスポート） | キャンバス・ページ |
| 本文の整形・タスクの数・差分の行数・画像の参照・メンションのトークン・タスクの印 | `canvases/service.py`・`markers.py` | `app/core/doctext/body.py`・`markers.py` | 同上・検索・アクティビティ |
| 保存の手順（冪等キー → base → マージ → side 版 → head） | `canvases/service.save_content` | 手順は共通の関数 `doctext.save_flow(...)` にし、行のロード・権限・イベントはモジュールが渡す | 同上 |
| 版の整理（24 時間、10 分ごと、ラベル・create・restore は残す） | `canvases/repository.thin_revisions` | 方針の関数だけ共通。SQL は表ごと | 同上 |
| Desktop の描画・エディタ・保存の状態機械・履歴・差分 | `CanvasBody`・`CanvasEditor`・`canvasSave.ts`・`CanvasHistory`・`canvasDiff.ts` | 名前は変えず、エンドポイントと権限を props で受ける（`DocTarget = canvas \| page`） | 同上 |
| iOS / Android の描画・セクション編集・保存 | `CanvasBodyView`・`CanvasSave` など | 同じく呼び先を渡せるようにする | 同上 |

本文の形式はキャンバスの方言（CANVAS.md §4.2、`apps/shared/canvas_markdown.json`）に次を足す（3 端末で同じ解析、共通のケースを
`canvas_markdown.json` に追加）：

- **ページのリンク**：`[表示名](page:<uuid>)`。描画では今の題名とアイコンに置き換える（表示名は題名が取れないときの予備）。
  読めないページは「表示できないページ」。メッセージ・キャンバスからはパーマリンク `<server>/p/<uuid>`（`/c/` と同じカード）。
- **ファイル**：`[名前](attachment:<uuid>)`（画像以外の添付をファイルのチップで出す。取り込みの PDF などに要る）。

### 2.4 今のキャンバスの扱い

- キャンバスはそのまま残す（会話に属する議事録・週報・会話のタブ）。ドキュメントは研究室全体の長く残す知識。
- **「ドキュメントへ移す」**（M126、任意）：キャンバスのメニューから、選んだ親の下に新しいページとして写す。本文は head の版、
  画像は BlobStore の中で複製して新しい添付（`page_id`）にする（キャンバスの版がまだ参照するので付け替えない）。
  元のキャンバスの本文の先頭に「ドキュメントへ移しました：`[題名](<server>/p/<id>)`」の行を足す（新しい版。履歴は残る）。
  移した先の共有は親から受け継ぐので、確認の画面で「見える人」を出す（非公開の会話から全員に見えるページへ移すときは警告）。

## 3. 木

### 3.1 スペース

- **ワークスペースに 1 つの木**。最上位のページが「研究室マニュアル」「教員」「勉強会」「備品」のような区分になる。
- サイドバーの「ドキュメント」には 2 つの見出しで出す：
  - **共有**：自分が読める最上位のページ（と、親が読めないため最上位に見えるページ。§4.6）。
  - **プライベート**：自分だけが読めるページ（実効の権限が自分 1 人だけの最上位のページ）。Notion の「プライベート」と同じ。
- スペースの表を作らない理由：最上位のページの共有設定で同じことができ、表が 1 つ減る。必要になれば
  `wiki_spaces (id, name, …)` と `wiki_pages.space_id` を足せばよく、今の列・API は変えずに済む。

### 3.2 親子・並び・移動

| 項目 | 決めたこと | 理由 |
| --- | --- | --- |
| 親子 | `parent_id`（NULL = 最上位）と `path uuid[]`（根から親までの id。パンくず・部分木の検索） | 深さは浅い（20 段まで）。`path` で部分木を 1 回の問い合わせで取れる |
| 並び | 兄弟の中の `position`（分数の索引、`collate "C"` の文字列）。クライアントは「この id の前 / 後」を送るだけで、キーはサーバが作る | 並べ替えで他の行を振り直さない（イベントが 1 つで済む）。キーを作るコードがサーバの 1 か所 |
| 移動 | `POST /wiki/pages/{id}/move {parent_id, before_id \| after_id, keep_access, dry_run}`。自分の子孫の下へは動かせない（`409 wiki_move_cycle`） | 部分木ごと動く（子の `path` を同じトランザクションで直す） |
| 移動と権限 | 受け継いでいるページは移動先の権限になる。`dry_run` で「見える人が増える / 減る」を返し、端末は確認を出す。`keep_access: true` なら、移動の前の実効の権限をそのページの自前の設定に写して受け継ぎを止める | Notion と同じ「受け継ぐ」が既定、驚かないように確認を出す（§4.5） |
| ゴミ箱 | 削除は部分木ごと（`deleted_at`、子孫には `trash_root_id`）。復元も同じまとまり。30 日で完全削除（版・画像・リンク・権限）。親が完全に消えていれば最上位に戻す | キャンバスと同じ 30 日。部分木の一部だけが戻る事故を防ぐ |
| 複製 | v1 は入れない（テンプレートで代わりにする）。後で「部分木を複製」 | — |
| アイコン | 絵文字 1 つかカスタム絵文字（`icon varchar(64)`、`:name:` か Unicode）。カバー画像は v1 では作らなかった（M157 で足した、§33） | サイドバーで見分けるのに足りる |
| サブページの一覧 | ページの下に自動で「サブページ」の一覧を出す（本文には書き込まない） | 本文に子のリンクを自動で足すと、マージ・取り込みと衝突する |
| 目次 | キャンバスと同じ（見出し 3 つ以上で右に目次。スマホはメニュー） | 既存の部品 |
| テンプレート | `canvas_templates` をそのまま使う（作成の画面で選べる） | 表を増やさない |

### 3.3 リンクとバックリンク

- エディタで `[[` を打つと、読めるページの題名の候補（`GET /wiki/pages/lookup?q=`）。選ぶと `[題名](page:<uuid>)` を入れる。
  題名を変えても壊れない（id で指す）。`<server>/p/<uuid>` を貼っても同じページのリンクとして扱う。
- 保存のたびに本文のリンク先を `wiki_links (src_page_id, dst_page_id)` に入れ直す（同じトランザクション）。
- **バックリンク**：ページの下に「このページへのリンク」。**読めるページからのリンクだけ**を出す（読めないページの題名を出さない）。
  メッセージ・キャンバスからのリンクは v1 では数えない。
- 本文の中のリンクの題名は `POST /wiki/pages/resolve {ids}` で取る（読めるものだけ返る。読めない・消えたものは「表示できない
  ページ」）。端末は木のキャッシュにあればそれを使う。

## 4. 権限（いちばん難しい所）

### 4.1 相手と段階

| 相手（`principal_type`） | 意味 | ゲスト |
| --- | --- | --- |
| `workspace` | ワークスペースの全員（admin と member。bot は除く） | 含まない |
| `group` | ユーザーグループのメンバー（手で作るものと名簿の管理グループ `faculty`・`students`・`m2` など。DATA_MODEL.md user_groups） | 含まない（§4.4） |
| `user` | 1 人 | 名前を挙げればゲストにも共有できる |
| `channel`（v1 では作らない） | 会話のメンバー | v1 はグループで足りる（§13 Q4、2026-10-07 決定）。列はこのまま値を足せる |

| 段階（`level`） | できること |
| --- | --- |
| `view`（閲覧） | 読む・検索・履歴を見る・画像・バックリンク・書き出し。チェックも付けられない（キャンバスの「チェックだけは誰でも」の規則は**採らない**：閲覧は本文を一切変えない） |
| `edit`（編集） | 本文・題名・アイコン、子ページを作る、版のラベル、データベースの行の追加・変更 |
| `full`（フルアクセス） | 上に加えて、共有設定、移動、ゴミ箱・復元、版の本文の消去、データベースのプロパティの削除・型の変更・双方向の関係（M144 から。プロパティの追加・名前・並び・選択肢の追加とビューは `edit`、§22.2） |

複数の項目に当たるときは強い方（`full > edit > view`）。

### 4.2 受け継ぎ

```text
own(p)        = p の自前の項目（wiki_grants）
effective(p)  = p.inherit_access ? merge(effective(parent(p)), own(p)) : own(p)
merge         = 相手ごとに強い方の段階
最上位のページの parent は無い（effective(parent) = 空）
```

- **既定は受け継ぐ**（`inherit_access = true`）。子ページで人を**足す**のは自前の項目を足すだけ（受け継ぎは保つ）。
- **絞る**（受け継いだ項目を外す・弱める）と、受け継ぎを止める（`inherit_access = false`）。その時点の実効の項目を自前の項目に写し、
  そこから外す。Notion で受け継いだ相手を外したときと同じ。共有の画面に「親から受け継いでいません」と出し、「親に合わせる」で戻せる。
- データベースの**行は必ず受け継ぐ**（行に自前の項目は付けない）。
- 新しい最上位のページの既定：「共有」の ＋ から作ると `workspace: edit` と作った人の `user: full`、「プライベート」の ＋ から作ると
  作った人の `user: full` だけ（§13 Q2、2026-10-07 決定）。子ページは何も付けずに受け継ぐ。

### 4.3 管理者

- **管理者でも、共有されていないページは読めない**（自分との DM のキャンバスを管理者が読めないのと同じ。学生の個人のメモを守る）。
- その代わり、管理画面の「ドキュメント」で**題名と共有の要約**（実効の相手と段階、最終更新）を一覧でき、次ができる：
  - **引き取り**（`POST /admin/wiki/pages/{id}/takeover`）：自分に `full` を付ける。監査ログ `wiki.access_takeover` に必ず残る。
    卒業でフルアクセスの人がいなくなったページ、間違えて全員から外したページを戻すため。
  - 完全削除（ゴミ箱）。
- 一覧に題名を出すことは許す（管理者は運用者であり、SECURITY.md §1 のとおり技術的にはすべて読める。題名まで隠すと引き取りが
  できない）。2026-10-07 に利用者が決めた（§13 Q5）。

### 4.4 ゲスト

- ゲストは **`user` の項目で名前を挙げたときだけ**読める（`workspace`・`group` の項目はゲストに効かない）。
- 理由：卒業生をゲストにする運用（LAB.md I、L7）で、`alumni` グループや全員向けのページが黙って卒業生に見え続けるのを防ぐ。
  見せたいページは名前で共有する（共有の画面でゲストには「ゲスト」の札を出す）。
- ゲストは最上位のページを作れない。共有されたページの下には `edit` 以上なら子ページを作れる（受け継ぐので同じ人にだけ見える）。
- ロールを guest に変えたとき、実効の権限は計算し直さなくてよい（判定でロールを見るため）。接続は今までどおり張り直させる。

### 4.5 移動・復元・グループの変化

| 変化 | 実効の権限 | 知らせ |
| --- | --- | --- |
| 受け継いでいるページを移動 | 移動先の親に合わせて部分木を計算し直す | 読めなくなった人には §10 の変更のフィードで「消えた」。読めるようになった人には何も送らない（バッジにしない） |
| `keep_access` で移動 | 移動の前の実効の項目を写し、受け継ぎを止める | なし（見える人は変わらない） |
| ゴミ箱から復元 | 元の親が生きていればその下で計算し直す（受け継いでいれば親の今の権限） | 同上 |
| グループのメンバーの変化・ロールの変化 | 計算し直さない（実効の表は相手を「グループ」のまま持ち、判定のときにメンバーを見る） | 端末は `group.updated` で木を読み直す（§10） |
| ユーザーの無効化・匿名化 | 計算し直さない（無効なユーザーはログインできない）。匿名化では `user` の項目を消す | — |

### 4.6 判定の作り（数百〜数千ページ）

- **実効の表** `wiki_effective_grants (page_id, principal_type, principal_id, level, source_page_id)` を持つ。権限・受け継ぎ・移動・
  復元・作成のたびに、そのページの部分木を Python で根から順に計算し直して書き換える（同じトランザクション。木の形の変更は
  `pg_advisory_xact_lock` 1 つで直列化する。権限の変更はまれなので十分）。
- 1 ページの判定：

  ```sql
  SELECT max(level_rank) FROM wiki_effective_grants
  WHERE page_id = :page AND (
        (principal_type = 'workspace' AND NOT :is_guest)
     OR (principal_type = 'group' AND NOT :is_guest AND principal_id = ANY(:my_group_ids))
     OR (principal_type = 'user' AND principal_id = :me))
  ```

- 読めるページの集合（検索・木・AI）：同じ条件で `page_id` を取る（索引 `(principal_type, principal_id, page_id)`）。
  2,000 ページ × 平均 3 項目で約 6,000 行。1 回の問い合わせで済み、ページの深さに関係しない。
- 大きさの見積もり（M120 で実測する）：1 万ページ、実効 3 万行、部分木 1,000 ページの移動の計算し直し。目標は判定 1 ms 以下、
  読める集合 10 ms 以下、1,000 ページの移動 300 ms 以下。
- **ずれの検査**：`app.cli wiki-acl --verify`（全部を根から計算し直して表と比べる。テストでも毎回）と `--rebuild`。
- 親が読めず子だけ読めるページ（人を足した子）は、木の上では最上位に出し、パンくずの読めない祖先は「…」にする（題名を出さない）。

### 4.7 どこで守るか（サーバだけ。クライアントの表示は隠すだけ）

| 経路 | 守り方 |
| --- | --- |
| すべての `/wiki/*` | `wiki.access.require_level(actor, page, level)`。読めなければ **404 `page_not_found`**（存在と題名を隠す）。読めるが段階が足りなければ 403 `page_edit_restricted` / `page_manage_restricted` |
| 画像・ファイル | `attachments.page_id` を足し、`get_for_access` で `page_id` があれば `view` を確かめる（今は `channel_id` が NULL なら 404 になる所の前に入れる）。移動で見える人が変われば、画像も同じに変わる（判定がページの権限だから） |
| 検索 | `/search/pages` は読める集合で絞る（§8） |
| AI に聞く | 本人として検索した結果だけ。全員に公開されていないページはボットの `allow_private` のときだけ（§8.2） |
| リンク・バックリンク・パンくず | 読めないページの題名を返さない |
| メンション・アクティビティ・プッシュ | 本文で新しくメンションされた人のうち、**そのページを読める人だけ**に知らせる（キャンバスの「会話のメンバーだけ」と同じ考え方） |
| イベント | 題名や本文を含むイベントは読める人だけに届ける（§10 の audience `page`）。全員に届くものは番号だけ |
| 書き出し | ページ・部分木の Markdown 書き出しは読めるページだけ（部分木の中の読めない子は入れない） |
| 管理者の CLI のエクスポート・バックアップ | 運用者として全部（今の `export-channel` と同じ扱い） |

### 4.8 権限の変更の制約

- 共有設定を変えるのは `full` の人（とゲストでないこと）。`full` の相手が 1 人も（ゲストでない有効な人として）残らない変更は
  `409 page_last_manager`（管理者の引き取りは除く）。
- 共有の変更・受け継ぎの停止 / 再開・`keep_access` の移動は監査ログ（`wiki.access_changed`、前後の項目）。
- 名前を挙げて共有された人（`user` の項目が増えた人）には「〇〇さんがページを共有しました」をアクティビティとプッシュで知らせる
  （グループ・全員への共有では知らせない。数十人に一斉に届くため）。

### 4.9 公開ページへの道（今は作らない）

後で足すときは `principal_type = 'public'`（ログインしていない人に `view`）を値として足し、`/p/<id>` の案内ページが中身を描く。
実効の表と判定はそのまま使える。添付は署名付きの短い URL で出す必要がある（SECURITY.md の presigned URL の課題と一緒に考える）。

## 5. データベース

### 5.1 形

- **データベースはページの一種**（`kind = 'database'`）。木に出て、共有・移動・ゴミ箱はふつうのページと同じ。本文（説明）も持てる。
- **行もページ**（`kind = 'row'`、親はデータベース）。題名（タイトルのプロパティ）、プロパティの値（`props jsonb`）、本文
  （ふつうのページと同じ Markdown・自動保存・マージ・履歴・画像）を持つ。木には出さない（表に出す）。
- スキーマとビューは `wiki_databases (page_id, schema, views, schema_version)`。
- 上限（v1）：1 データベース 5,000 行、プロパティ 50 個、セレクトの選択肢 200 個、ビュー 20 個。

### 5.2 プロパティの型（v1）

| 型 | 値（`props` の JSON） | 表示・編集 | 備考 |
| --- | --- | --- | --- |
| `title` | `wiki_pages.title` | 1 つだけ、消せない | — |
| `text` | `"..."`（2,000 字まで、1 行の軽い Markdown とメンション） | 1 行 / 折り返し | email・電話も v1 はこれ |
| `number` | `12.5`（format: 整数 / 小数 / % / 円） | 右寄せ | — |
| `select` | 選択肢の id | 色付きの札 | M229：`status: true` のセレクトが**ステータス**（選択肢ごとに `group`：`todo`（未着手）・`doing`（進行中）・`done`（完了））。Notion の status もこれ |
| `multi_select` | 選択肢の id の配列 | 札を並べる | — |
| `date` | `{"start": "2026-10-07", "end": null, "time": false}`（時刻ありは ISO 8601 とタイムゾーン） | 日付の選択 | — |
| `person` | user id の配列 | アバターと名前 | 無効化された人も名前は出す |
| `checkbox` | `true` / `false` | チェック | — |
| `url` | `"https://..."` | リンク | http / https だけ |
| `relation`（M123） | 値は `props` に入れず `wiki_relations` に持つ。API では行の id の配列 | 行のチップ（読めない行は 1 つの「アクセスできないページ」） | §5.7 |
| `files`（**M229**） | 行のページの添付の id の配列（100 まで） | チップ（押すとダウンロード）、ギャラリーの絵 | 読める人は行を読める人。zip の取り込みは本文の末尾（§6.3）、Notion の同期はこのマス（§34.16） |
| `rollup`（**M229**） | 保存しない。読むたびにサーバが計算し `RowOut.computed` | 読むだけ | 関係の先の読める行だけ。§34.16 |
| `unique_id`（**M229**） | 番号（`props` に整数。表示は「接頭辞-番号」） | 読むだけ | 行を作るときにサーバが付ける。二度と同じ番号を使わない |
| `created_time` / `updated_time` / `created_by` / `updated_by` | 行から計算 | 読むだけ | 列を足すだけで使える |

型の変更はサーバが値を変換する（テキスト → セレクトは同じ文字の選択肢を作る、など）。変換できない値は消さずに
`props_legacy` に 30 日残す（取り消せるように）。

### 5.3 編集と同時編集

- プロパティの変更は `PATCH /wiki/rows/{id}/props {set: {prop_id: value}, client_op_id}`。**マスごとの後勝ち**
  （1 つのマスの値はまとまった 1 つの値なので、マージは要らない）。同じ `client_op_id` の再送は 1 回だけ効く。
- 行の本文はページと同じ保存（`PUT /wiki/pages/{id}/content`、マージ）。
- 行の変更履歴：プロパティの変更も版（`kind = 'props'`、`props` の写し）として残し、履歴の画面で「段階：実験中 → 執筆中（〇〇、10/7）」
  のように出す。整理はふつうの版と同じ。
- スキーマの変更（列の追加・名前・削除・型・選択肢）は `full` の人。`schema_version` で直列化し、古い版を元にした変更は 409
  （画面は読み直して出し直す）。**M144 で見直した**：壊さない変更（追加・名前・並び・選択肢の追加と名前・色・数の形）は `edit`、
  値が消える・変わる変更（削除・選択肢の削除・型の変更）と双方向の関係は `full`（§22.2）。

### 5.4 ビュー（表とカレンダー）

- ビューはデータベースに保存して全員で共有する（`full` の人が作る・直す。**M144 から `edit`**、§22.2）。端末ごとの一時的な並べ替え・絞り込みもできる（保存しない）。
- 表：見せる列と順番・幅、並べ替え（複数のキー）、絞り込み（条件の AND。型ごとの演算：含む / 等しい / 空 / 範囲 / 自分）。
  まとめる（group by）は v1.1（M147 で入れた。ボード・リスト・ギャラリーとともに §22.4・§25）。
- **並べ替えと絞り込みはサーバが行う**（`GET /wiki/databases/{id}/rows?view_id=&sort=&filter=&cursor=&limit=100`）。
  理由：3 端末で同じ規則を 3 回書かずに済む。行は 5,000 までなので、サーバは該当のデータベースの行（本文なし）を読み込んで
  Python で並べる（文字の並びはサイドバーの日本語の名前順（`apps/shared/sidebar-order.json` の規則）と同じキー）。数 ms の見込み
  （M123 で測る）。
- 端末は結果を表示するだけ。Desktop / Web で読み込んだ範囲の中の見た目の並べ替えはしない（結果がずれるので）。
- **ビューの種類**：表・カレンダー（M123）、ボード・リスト・ギャラリー（M147、§25）、**タイムライン**（M231、§34.22：行ごとの帯を日・週・
  月・四半期の目盛りに並べる。始まりの日付（と終わりの日付）・段（`group_by`）・依存関係の矢印（自分のデータベースへの関係）。
  Desktop / Web は手で描く SVG でドラッグして日付を変える。スマホと狭い画面は週か月ごとの予定の一覧）。知らない種類は古い端末で
  表（カード）として出る（§25.4）。

### 5.5 スマホでの見せ方

- ビューを選ぶ（保存されたビュー）→ 行を**カードの一覧**（題名 + ビューで最初に見せる 3 つのプロパティ）。タブレットの広い画面は
  横にスクロールする表。
- 行を開くと、上にプロパティのフォーム（型ごとの入力：セレクトはシート、日付は DatePicker、人は候補）、下に本文（ページと同じ）。
- スマホではスキーマとビューの設定はしない（読むだけ）。

### 5.6 v1 と後

| v1（M123・M124） | 後 |
| --- | --- |
| 上の型、関係（一方向 / 双方向）、表とカレンダーのビュー、並べ替え・絞り込み、行の本文、CSV の書き出し、行の追加・削除（ゴミ箱）、行の履歴 | ボード（セレクトでまとめる）、まとめる（group by）、ギャラリー、`files` の型、CSV の読み込み（既存のデータベースへ）、ロールアップ・数式、ページの中に埋めるデータベース（インライン） |

CSV の書き出し：ビューの今の並べ替え・絞り込み・列で、UTF-8（BOM 付き、Excel のため）。人は表示名、セレクトは名前、日付は ISO 8601。

**画面に見えている行だけ（機能レビュー v0.1.84 #2、2026-10-31）**：以前はビューの絞り込みと並べ替えだけを当て、まとめ（group by、§22.4）で
**隠したグループの行も CSV に入っていた**（画面は「1 行」なのに CSV は 2 行）。今は通常の問い合わせと同じまとめを当てる。

- 隠したグループの行は書かない。並びはグループの順（グループの中はビューの並べ替え）。すべてのグループを隠すと見出しだけ。
- 複数のグループに入る行（複数選択・人）は **1 行だけ**、最初に見えているグループの位置に書く（古いクライアント向けの
  `in_group_order()` と同じ。CSV で同じ行が繰り返されると集計を誤るため）。
- 画面の保存していない並べ替え・絞り込み・まとめ・列も CSV に入れるため、`POST /wiki/databases/{id}/export.csv`
  （本文 `CsvExportIn {view_id?, sort?, filter?, grouped?, group_by?, columns?, tz?}`、`RowQuery` と同じく省いたものは保存したビューのもの。
  `grouped: false` はまとめない、`group_by` を送るとそれでまとめる。`tz` は日時をその日でまとめるときのゾーン）を足した。
  Desktop / Web は問い合わせと同じ下書きを送る。`GET …/export.csv?view_id=&tz=` は保存したビューで、隠したグループも同じく除く。
- カレンダーのビューは表示中の月ではなく、絞り込みに合う全行（以前のまま）。
- 表計算が数式と読む値（`=`・`+`・`-`・`@`・タブ・CR で始まる）と `'` で始まる値は前に `'` を付ける（備品の CSV と同じ
  `lending/csvio.cell`、LENDING.md §17.7・§18）。数の列はそのまま（`-5` は数）。

### 5.7 関係（relation、M123 で v1 に入れた）

利用者の Notion のデータベースは関係を使っている（2026-10-07、Q8）。Notion と同じ形にする。

- 関係のプロパティは、相手のデータベース（同じデータベースでもよい）の行を指す。**一方向**（このデータベースにだけ列がある）と
  **双方向**（相手のデータベースにも「逆の」プロパティができ、どちらから変えても同じつながりになる）。
- つながりは `wiki_relations (src_page_id, prop_id, dst_page_id, src_database_id, position, seq)` に 1 行ずつ持つ。双方向の逆の
  プロパティ（`relation.primary = false`、`pair_id` が元のプロパティ）は同じ行を反対の端から読む（並びは作った順）。行の `props` には
  入れない（つながりの両側を 1 回の書き込みで正しく保つため）。
- **読めない行は漏らさない**：マスに出すのは読める行だけ。読めない行へのつながりがあれば「アクセスできないページ」を **1 つ**
  出す（`hidden_relations`。id・題名・件数は出さない）。マスを書き換えても読めない行へのつながりは残す（サーバが合わせる）。
  読めない行には新しくつなげない（無い行と同じ 422）。候補（`…/candidates`）は相手のデータベースの読める行だけ。相手の
  データベースを読めない人には、プロパティの `relation.database_id` と題名も出さない。絞り込みの「含む」は読める行でだけ当たる。
  検索の `props_text` に関係の題名を入れない（つながった行から読めない題名を探せないように）。CSV も読める題名と「アクセスできないページ」。
- **保存したビューの絞り込みも同じ**（REVIEW-v0.1.43 #2）：ビューの関係の条件の値（行の id）が、見る人の読めない行（ゴミ箱の行・
  消えた行も）なら、`GET /wiki/databases/{id}` と `GET /wiki/rows/{id}` の `views[].filter.conditions[].value` を
  `"restricted:<n>"`（`n` は保存したビューの中のその条件の番号。M221 からはグループ（`filter.groups[].conditions[]`）の中も
  深さ優先で通して数える、§34.9.1）に置き換えて返す。サーバに保存した条件はそのまま（実際の絞り込みはサーバが持つ）。条件を
  消したり「どの行でも」に広げたりはしない。
  - その人がこの印のままビューを保存し直すと（`PUT …/views/{view_id}`）、サーバは同じビューの `n` 番目の条件（同じプロパティ）の
    行の id に戻して保存する。権限の弱い人が名前や列を変えて保存しても、見えない条件は失われない（条件の順を入れ替えてもよい。
    条件そのものを消すのは、その人が画面で「アクセスできないページ」の条件を消した、という明示の操作）。どの条件も指さない印
    （番号が範囲外・別のプロパティ・別のビュー）は `400 wiki_invalid_view`。
  - 問い合わせ（`POST …/query` の `filter`）の印は「読めない行」として扱う（`contains` は何にも当たらず、`not_contains` はすべてに当たる）。
    読める人が同じビューを使うときと同じ規則（読めない行は当たらない）なので、印から何も分からない。
  - Desktop / Web は絞り込みの値の選択肢に「アクセスできないページ」として出し、保存・問い合わせでは印をそのまま送る。iOS・Android は
    ビューを編集せず `view_id` で問い合わせるだけなので、値を読まない（Android は `JsonElement` のまま持つ）。
- 双方向の関係を作る・消すには相手のデータベースのフルアクセスも要る（相手のスキーマが変わるため）。元のプロパティを消すと
  逆のプロパティとつながりも消える。逆のプロパティだけを消すと元は一方向になる（つながりは残る）。
- 一方向の関係で自分を指している行は、行のページの「（データベース）の（プロパティ）」に読めるものだけ出す（`referenced_by`）。
- ロールアップ・数式は入れない（v1 の後）。取り込み（M125）では Notion の関係の列を関係として作れるようにする（§6.3 の 8 を直す）。

### 5.8 カレンダーのビュー（M123 で v1 に入れた）

- ビューの種類 `calendar`。日付のプロパティ（日付・作成日時・更新日時）を 1 つ選び（`date_prop_id`）、月の格子（月曜始まり、6 週）に
  行を置く。終わりのある日付は日をまたいで帯になり、週の中で重ならない段に積む（1 日に 3 段まで、超えた分は「ほか n 件」）。
- 日をクリックするとその日の日付で行を作って開く。帯をドラッグして別の日に落とすと日付が動く（終わりも同じだけ動く、時刻は保つ）。
- サーバは月の範囲（`range {prop_id, start, end}`）に重なる行だけを返す。並べ替え・絞り込みはビューのものを同じく使う。
- 狭い画面（スマホの Web）と M124 のスマホは、月の格子の代わりに**予定の一覧**（日ごとに、その日にかかる行）。
- ボードは同じ「ビューの種類」の値として後で足せる（`type` に `board` と `group_by_prop_id` を足すだけで、表・API の形は変わらない）。

## 6. Notion からの取り込み

**M125 で実装した（2026-10-07、§21）。** 利用者の実際の書き出し（「Markdown & CSV」、サブページを含む、zip 1 つ・約 80 MB・
約 530 項目・ページとデータベースと行で約 430）で形を確かめ、§6.1 を確かめた形に書き直した。ここには形だけを書く（中身は書かない）。

**Notion の API からの自動同期（M212〜M213、2026-12-03）は docs/NOTION_SYNC.md。** この節の取り込みと `import_refs
(source = 'notion')`・§6.4 の上書きの規則を共有するので、zip で取り込んだページはそのまま同期で更新される（ページ・データベース・
行は同じ 32 桁の Notion の id）。管理者が 管理 →「ドキュメント」→「Notion から同期」でトークンを入れ、毎日（既定 04:00）か
「今すぐ同期」で動く。同期はデータベースのプロパティの型を API から取る（§6.3 の推測は使わない）、変わったページだけ読む、
Notion で消えたものは消さずに報告する、Taylis で編集されたページは「Notion の内容で上書き」（N14）を選んだときだけ上書きする。
取れないもの（§6.5）は同じ。

### 6.1 書き出しの形（実物で確かめた、2026-10-07）

- **zip**：項目の名前は UTF-8。この書き出しは UTF-8 の印（汎用ビット 11）が付いていたが、macOS の `unzip` は名前を化けさせる
  （Python の `zipfile` は正しく読む）。印の無い zip では `zipfile` が cp437 として読むので、cp437 に戻して UTF-8（だめなら
  Shift-JIS）で読み直す。macOS で作られた名前は NFD のことがあるので NFC にそろえる。大きいワークスペースは zip の中に zip
  （`Export-…-Part-1.zip` …）。外側にページが 1 つも無く zip だけがあるときは、中の zip をすべて同じ木の部分として読む
  （ページのフォルダの中にある利用者の `.zip` は添付として扱う）。
- **ページ**：`<題名> <32 桁の 16 進の id>.md`。先頭は `# <題名>`。題名が空のページは言語ごとの「無題」（`無題`・`Untitled`）。
- **フォルダ**：サブページ・行・画像とファイルは、**id を付けない** `<題名>/` のフォルダの中（§6.1 の推測の「id 付きの
  フォルダ」は違った）。兄弟に同じ題名のページがあると、2 つ目以降は `<題名> <id の先頭 4 桁>-<末尾 4 桁>/`。同じ題名の
  ページとデータベースが**同じフォルダを分け合う**こともある（中身がどちらのものかは、ページの本文のリンクと CSV の行の題名で
  分ける）。ファイル名の題名は全角の空白が半角になり、末尾の空白が落ちる。
- **データベース**：`<題名> <id>.csv`（既定のビューに見えている列、ビューの並び）と `<題名> <id>_all.csv`（すべての列）。
  どちらも BOM 付きの UTF-8、最初の列が題名。データベース自身の `.md` は無い（説明は書き出されない）。行のページは
  データベースのフォルダの中の `<題名> <id>.md`。**CSV の行には id が無い**ので、行のページとは題名で結ぶ（題名が重なるときは
  値で）。行のページは `# 題名` の後に、空でない値ごとに `列名: 値` の行がある。**テンプレート**は CSV に無い行のページとして
  フォルダに入っている。行のページの下のサブページは、行のフォルダの中。
- **CSV の値**：日付は書き出した人の言語の形（日本語 `2026年10月7日`、時刻 `2026年10月7日 10:00 (JST)`、作成日時は
  `2026年10月7日 13:40` のようにタイムゾーンなし。英語 `October 7, 2026 3:30 PM`、範囲は `→`）。チェックは `Yes` / `No`、
  マルチセレクトと人は `, ` 区切り（値に `,` があれば CSV の引用符）、URL はそのまま。関係は `題名 (相対パス%20<id>.md)` の
  並び（新しい書き出しは `https://www.notion.so/…<id>` のこともある）。この書き出しには関係の列が無かったので、関係は
  合成のテストで確かめた（§13 の残り）。カレンダー・ボードなどのビューの設定は書き出されない。
- **本文**：ページ・データベースへのリンクは URL エンコードした相対パス（`[t](フォルダ/題名%20<id>.md)`、データベースは
  `….csv`）。サブページ・データベースは本文の中の 1 行のリンクとして、Notion で置いた場所（見出しの下など）に出る。
  画像は `![](フォルダ/image.png)`、ファイルは `[名前.pdf](フォルダ/名前.pdf)`。**ファイル名の丸かっこはエンコードされない**
  （`(フォルダ/資料(第2版).pdf)`）。ファイル名そのものが `%E3…` とエンコードされていることがある（リンクは `%25E3…`）。
  本文に埋め込まれた画像（`data:image/png;base64,…`）もある。コールアウトは `<aside>` の行で囲まれ、最初の行がアイコンの絵文字。
  トグルは箇条書き（この書き出しに `<details>` は無かった）。入れ子の箇条書きは 4 つの空白。数式は `$$` の行。表・コードは
  Markdown のまま。人のメンションは `@名前` の文字。
- **入っていないもの**：アイコン・カバー、共有設定、コメント、ページの履歴、作成者・作成と更新の日時（CSV に「作成日時」の
  列があればその値だけ）、ビュー（絞り込み・並べ替え・カレンダー・ボード）、データベースの説明。

### 6.2 対応

| Notion | Taylis |
| --- | --- |
| ページ（`.md`） | ページ。題名は `# ` の行（無ければファイル名から id を除いたもの）、本文はその後 |
| サブページ・データベース | 子ページ・子のデータベース。並びは親の本文に出てくる順、出てこないものは題名順。行の下のページとデータベースの中のデータベースは置けないので、いちばん近いページの下へ（報告に出す） |
| データベース（`_all.csv`、無ければ `.csv`） | `kind = 'database'` のページ。最初の列が題名のプロパティ、ほかの列はプロパティ（型を推測、§6.3）。CSV の行の順に行を作る。表のビューの列は `.csv`（既定のビュー）の列と順、残りは隠した列。**日付のプロパティがあればカレンダーのビューを足す**（「日付」「Date」などの名前のもの、無ければ最初の日付） |
| 行のページ | 行の本文（先頭の `列名: 値` の行は外す：値は CSV からプロパティに入る）。CSV に無い行のページ（テンプレートなど）も行にして、報告に数を出す。ページの無い CSV の行も行にする |
| 画像・ファイル | 添付（BlobStore、`page_id`）。アップロードと同じ検査（空・`attachment_max_bytes`・中身から形式・画像の画素数）で、サムネイル・動画の情報・文書のプレビューの予約も同じ。`![](attachment:<id>)`、ブラウザが出せない画像（HEIC など）と画像以外は `[名前](attachment:<id>)`。どのページからもリンクされていないフォルダのファイルは、そのページの末尾にファイルのリンクとして足す。1 ページ 200 個まで |
| ページ間のリンク（相対パス・`notion.so` の URL・リンクでない `notion.so` の URL） | 取り込んだページなら `[題名](page:<uuid>)`。取り込んでいない Notion の URL はそのまま、相対パスで見つからないものはリンクの文字だけにして、どちらも報告に出す |
| `<aside>` | 引用（`> 💡 …`、アイコンを最初の行の前に） |
| `<details>` | 箇条書き（`- 要約`、中身は 1 段下げる） |
| ほかの HTML（`<span>`・`<u>`・`<mark>` など） | タグを外して文字だけ。`<br>` は改行（表の中は空白）。`<img src>` は画像 |
| `@名前` | 名前が 1 人のユーザーの表示名かユーザー名と一致すれば `<@uuid>`（`--user` / `--user-map` で指定もできる）。取り込みではメンションの通知を出さない |
| 数式・コード・表 | そのまま（コードの中は何も書き換えない） |
| 本文が 95,000 字を超えるページ | 行の区切りで分け、残りを「題名（続き 2）」…の子ページにする（報告に出す） |

### 6.3 CSV の型の推測（実装した順）

列ごとに空でない値を全部見て、最初に当てはまるもの：

1. すべて `題名 (…<id>…)` の並びで、指す行が取り込む**1 つのデータベース**の行 → `relation`（そのデータベースへ）。
   2 つの関係の列のつながりがちょうど逆向きで同じなら、1 つの**双方向**の関係（先に出た方が元、もう片方が逆側）。
   取り込まない行・ふつうのページを指すときは `text`（題名の並び）
2. すべて `Yes` / `No` → `checkbox`
3. すべて数（`,` の位取り・`%`・`¥`・`円`）→ `number`（すべて `%` なら書式 percent、すべて円なら yen）
4. すべて日付（§6.1 の形、時刻・タイムゾーン・`→` の範囲。タイムゾーンの無い時刻は `--timezone`、既定 Asia/Tokyo）→ `date`
5. すべて `http(s)://` → `url`
6. すべて（`, ` で分けた）名前が Taylis のユーザー（`--user` と、ほかの人と重ならない表示名・ユーザー名）→ `person`
7. 100 字以下で、`, ` で分けると値が繰り返し出る（異なる値が 50 個以下）→ `multi_select`
8. 100 字以下で、異なる値が 50 個以下で繰り返しがある → `select`（選択肢は出てきた順、色は順に回す）
9. それ以外 → `text`（2,000 字を超えた分は切って報告）。**空の列**は名前が「日付」「Date」「期限」などなら `date`（カレンダーに
   使える）、それ以外は `text`

`--dry-run` は列ごとに推測した型を出す。`--column-types FILE`（`列 = 型` か `データベース / 列 = 型` の行）で指定し直せる。
数式・ロールアップの列は CSV では値だけなので、その値の型として入る。型に合わない値は空にして数を出す。

### 6.4 誰が・どう動かすか

- **管理者がサーバで実行するコマンド**：

  ```text
  python -m app.cli import-notion /import/notion-export.zip --actor admin \
    [--parent <page_id>] [--access workspace-edit | workspace-view | private] \
    [--user "Notion の名前=username"] [--user-map users.txt] [--column-types types.txt] \
    [--timezone Asia/Tokyo] [--dry-run]
  ```

  Slack・Mattermost の取り込み（infra/README.md）と同じ流れ：試し読み（`--dry-run`：ページ・データベース・行の数と、
  前回から増えた / 上書きする / 編集されたので触らないものの数、列ごとの型、取れないファイル、つながらないリンク、書き換えた
  ブロックの数、警告）→ 本番。zip はサーバの `/import` に置く（Caddy を通さない）。展開しないで zip のまま読む（unzip した
  フォルダも渡せる）。進み具合は標準エラーに 100 ページ・20 ファイルごと。
- **共有**：書き出しに共有設定は無い。最上位に取り込む（既定）と、取り込んだ根のページに `--access`（既定 `workspace-edit`：
  全員が編集、`workspace-view`：全員が閲覧、`private`：実行した管理者だけ）と実行した管理者の `full` を付け、残りは受け継ぐ。
  `--parent` の下に取り込むときは、何も付けずに親から受け継ぐ（`--access` を付けたときだけ根にその項目を足す）。**全員に
  見えてはいけないページがあるときは `--access private` で取り込み、確かめてから共有を広げる**（infra/README.md）。
- **作成者と日時**：書き出しに人がいないので、作成者・更新者・版の作者は実行した管理者。作成日時は取り込んだ時刻。Notion の
  「作成日時」などの列は日付のプロパティとして残る。
- **何度でも実行できる**：`import_refs (source = 'notion')`（`kind` = `page`：ページ・データベース・行の Notion の id、`row`：
  ページの無い CSV の行、`file`：添付）で対応を覚える。もう一度実行すると：
  - まだ無いページ・行・添付を足す（親の兄弟の最後に）。
  - **取り込んだ後に Taylis で変わっていないページ**（いちばん新しい版（side を除く）が取り込みの版で、それが head で、題名も
    同じ）は、書き出しの中身が変わっていれば新しい版（`kind = 'import'`）で上書きする。変わっていなければ何もしない（同じ
    書き出しの再実行は何も書かない）。
  - **編集されたページ・行**（本文の保存・プロパティの変更・題名の変更）は触らず、報告に出す。移動と共有の変更は編集に
    数えない（場所と共有は変えずに中身だけ直す）。ゴミ箱のページ・完全に消したページは作り直さず、その下にも足さない。
  - データベースは、今のスキーマに無い列（名前と型で照合）と選択肢を足す（Taylis で消したり型を変えた列は、同じ名前の
    新しいプロパティとして戻る）。ビューは作り直さない。
- 上限：展開後 20 GB、ページ 20,000、データベースの行 5,000（超えた分は報告して飛ばす）、プロパティ 50、選択肢 200、
  深さ 20 段（超えるページは報告して飛ばす）、ファイル 1 つは `attachment_max_bytes`、1 ページの添付 200。
- 監査ログ：`wiki.imported`（新しいページ・データベース・行・上書き・触らなかった数・添付の数、実行した人）。
- イベント：100 ページごとの書き込みで `wiki.changed`、上書きしたページに `wiki.page.updated`、行が増えた・変わった
  データベースに `wiki.rows.changed`。メンション・共有の通知は出さない。
- Web から zip を上げて進み具合を出す画面は、要望があれば後（ジョブの表と進み具合のイベントが要る。§13 Q9）。

### 6.5 取り込めないもの（利用者に伝える）

コメント、共有設定、ページの履歴、ビュー（絞り込み・並べ替え・ボード。カレンダーは日付のある表に 1 つ作り直す）、データベースの
説明、ロールアップ・数式の「生きた」計算（値だけ）、アイコンとカバー、作成者と作成・更新の日時（列にあれば値だけ）、同期ブロックの
同期（写しになる）、ボタン・AI ブロック、埋め込み（リンクになる）、文字の色と背景色、列のレイアウト（縦に並ぶ）、リンクされた
データベース（別のデータベースのビュー）。関係は取り込む 2 つのデータベースの行のあいだのときだけ（ほかはテキスト）。
（zip の取り込みの話。Notion の API の同期は M222 からビューとリンクされたデータベースを移す：§34.12、NOTION_SYNC.md §4.10。）

## 7. 編集と共同作業

### 7.1 保存

キャンバスとまったく同じ（CANVAS.md §4.4）：入力が 2 秒止まるたびに `base_rev_id` と本文全体を送り、サーバが 3-way マージ、
同じ語句だけ競合、`client_save_id` で冪等、オフラインでは `in_flight` を保って再送。エンドポイントだけ違う
（`PUT /wiki/pages/{id}/content`）。上限も同じ（本文 100,000 字、ユーザーあたり保存 120 回 / 分）。

### 7.2 履歴

キャンバスと同じ（版の一覧・表示・差分・復元・ラベル・版の本文の消去（`full`）・整理）。題名・アイコン・移動・共有の変更は版では
なく「ページの記録」（監査ログと同じ内容を `GET /wiki/pages/{id}/activity` で読む人に見せる。共有の変更は `full` の人だけ）。

### 7.3 エディタ

- v1：キャンバスのエディタ（Markdown + ツールバー + 2 列のプレビューとスクロールの同期、表の編集画面、@ の候補、画像の貼り付け）に
  `[[` の候補（ページのリンク）と、行頭の `/` のメニュー（見出し・リスト・チェック・表・画像・コード・数式・ページのリンク・
  **子ページを作る**）を足す。`/` は Notion に慣れた学生のため（Markdown の記号を覚えなくてよい）。
- 見たまま編集：Desktop / Web の入力欄にあるリッチ入力（TipTap、`richMarkdown.ts`）をページに広げる案。表・数式・タスクの印の
  往復を先に揃える必要があるので後（M126 以降、§13 Q6）。
- 編集中の表示（presence）：キャンバスの `canvas_presence` と同じ揮発フレームを、読める人の接続にだけ中継する（M126 以降）。

### 7.4 スマホ

キャンバスと同じ：閲覧が既定、見出しごとの「このセクションを編集」と「全体を編集」、チェックはタップで保存、オフラインで最近開いた
ページを読める（M74 と同じ）。共有設定は見るだけ（変更は Desktop / Web）。

## 8. 検索と AI

### 8.1 検索

- 索引：`wiki_pages_search_idx`（PGroonga、`ARRAY[title::text, body, props_text]`。`props_text` は行のプロパティを文字にしたもの
  （セレクトの名前・テキスト・人の名前）、保存のたびに作る）。タスクの印は今のキャンバスの索引と同じく外す。
- `GET /search/pages?q&in_page&from_user_id&after&before&kind&sort&limit&offset`。条件は今の検索と同じ書き方（`from:@`、
  `before:` …）に `in:ページの題名`（その部分木。`path` で絞る）を足す。
- 必ず読める集合で絞る：`WHERE id IN (読める集合) AND deleted_at IS NULL AND <索引の条件>`。`title &@~ q OR body &@~ q` の形は
  使わない（CANVAS.md §4.8 の測定と同じ理由）。
- 検索の画面に「ドキュメント」のタブ（「メッセージ / ファイル / キャンバス」の隣）。⌘K の候補にページの題名。
  Desktop / Web では、ドキュメントのサイドバーの検索の欄（打つとすぐ結果）と、開いたページの中の ⌘F（§29.2・§29.3）。

### 8.2 AI に聞く（M126）

（2026-12-03）M202 で実装した形は docs/AI.md §17：上位 3 ページ（ドライブのファイル 3 件と並べて）、当たった語のまわり
1,200 字（見出しのまとまりではなく）、出典は `AiRunOut.doc_sources`（`{n, kind, title, path, page_id, …}`）。下の「非公開」の
扱いはそのまま。以下は設計の時の案。

- AI.md §13 の「AI に聞く」に、メッセージと並べてページを拾う：本人として `/search/pages` と同じ問い合わせで上位 10 ページ、
  各ページから当たった語のまわりの見出しのまとまり（2,000 字まで）を資料にする。出典は `{n, kind: "page", page_id, heading, excerpt}`。
- **非公開の扱い**：実効の権限に `workspace` の `view` 以上を含まないページは「非公開」とみなし、ボットに `allow_private` が
  無ければ範囲から外して件数だけを `omitted_count` に入れる（会話の非公開と同じ規則）。
- 埋め込み（意味検索）は今と同じく後。本文はプレーンな Markdown なので、`wiki_page_chunks (page_id, head_rev_id, chunk_index,
  embedding)` を読める集合の絞り込みと一緒に足せる（ARCHITECTURE.md D18）。

## 9. 端末

### 9.1 Desktop / Web（M121）

- サイドバーの項目に「ドキュメント」（`apps/shared/nav-items.json` に `docs`）。開くと本文の領域を 2 つに分ける：左に木
  （共有 / プライベート、開閉、ドラッグで並べ替え・移動（確認つき）、＋で子ページ、⋯ のメニュー）、右にページ。
- ページ：パンくず、アイコンと題名、「閲覧 | 編集」、本文、右に目次、下にサブページとバックリンク。見出しの右に「共有」
  （Notion と同じ：相手を足す（人・グループ・ワークスペース全員）、段階、受け継いだ項目は「〇〇から」と薄く、受け継ぎの停止 / 再開、
  リンクをコピー）。⋯ に移動・ゴミ箱・履歴・Markdown で書き出し・ページの記録。
- データベース（M123）：表（列の幅・並べ替え・絞り込みの棒、マスをその場で編集、＋新規）、行は右のペインで開く（Notion の
  サイドピーク）。⋯ にプロパティの編集・ビューの編集・CSV の書き出し。
- ゴミ箱の画面、検索の「ドキュメント」タブ、`/p/` のカード（メッセージ・キャンバスの中）、管理 →「ドキュメント」（一覧と引き取り）。
- Tauri は SQLite に木とメタ・最近開いた本文・保存待ちを持つ。Web はメモリ。

### 9.2 iOS / Android（M122・M124）

- ホームのタイル「ドキュメント」→ 木を 1 段ずつたどる一覧（Files アプリのように。上に検索）。最上位は「共有」「プライベート」。
- ページ：キャンバスと同じ描画、パンくず（タップで戻る）、目次のメニュー、サブページ、バックリンク。編集はセクション / 全体。
- データベース：ビューを選んでカードの一覧、行はプロパティのフォーム + 本文（§5.5）。
- 共有設定は見るだけ。移動・ゴミ箱は v1 では Desktop / Web だけ。
- iPad / Android タブレットは一覧と本文の 2 ペイン（MOBILE_UI.md §12・§13 の作りのまま）。

### 9.3 リンクと通知

- パーマリンク `<server>/p/<page_id>`（`pages.py` の案内ページ。認証なし、中身は出さない、`/c/` と同じ）。アプリは本文中のこの URL と
  `page:` のリンクを開ける。行のページも同じ id。
- 通知（PushPlanner、PUSH_NOTIFICATIONS.md に追加）：
  - `page_mention`：ページで新しくメンションされた（読める人だけ。キャンバスの §18.1 と同じ規則、1 ページ 1 項目（未読の間））。
  - `page_shared`：名前を挙げて共有された（§4.8）。
  - アクティビティの項目（`include=page_mention,page_shared`。知らない端末には出ない）。開けば既読（2026-10-07、MOBILE_UI.md §6.4。
    開いた後のメンションは新しい項目）。
- ページの「フォロー」（変更の通知）は後（§13 Q13）。

## 10. 同期

- **bootstrap には木を入れない**。入れるのは `wiki: {change_seq}`（変更のフィードの今の番号。サーバが対応しているかの判定も兼ねる）。
- **木の変更のフィード**：`wiki_pages.meta_seq`（共通の連番 `wiki_change_seq`）。題名・アイコン・親・並び・ゴミ箱・共有（部分木の全部）
  が変わるたびに進める。**本文の保存では進めない**（2 秒ごとの保存で全員が読み直さないように）。
  - `GET /wiki/changes?since=<seq>` → `{pages: [PageMeta], removed: [id], cursor, reset}`。`since` より後に変わったページのうち、
    読めるものは `pages`、読めない・ゴミ箱のものは `removed`（id だけ）。完全に消したページは `wiki_tombstones (page_id, seq)` を
    30 日残し、それより古い `since` は `reset: true`（全部読み直す）。行（`kind = 'row'`）は木のフィードに入れない。
  - 初回とリセット：`GET /wiki/tree`（読めるページのメタ全部。2,000 ページで約 300 KB の見込み。ETag）。
- **WS イベント**（本文は載せない）：

  | type | audience | data |
  | --- | --- | --- |
  | `wiki.changed` | all | `{ seq }`。木のフィードが進んだ。中身は人ごとに違うので載せない（`reservation.updated` と同じ考え方）。端末は 300 ms まとめて `GET /wiki/changes` |
  | `wiki.page.updated` | page（読める人。リレーが送る時に実効の表で解決） | `{ page: PageMeta, change: "content" \| "props" \| "restore" }`。開いているページ・表を読み直す（編集中はキャンバスと同じく次の保存でマージ） |
  | `wiki.rows.changed` | page（データベースを読める人） | `{ database_id, seq }`。開いている表を読み直す |
  | `wiki.mentioned` | user | `{ page_id, rev_id, title, by_user_id }` |
  | `wiki.shared` | user | `{ page_id, title, level, by_user_id }` |
  | `wiki.favorites.updated`（M157、§33） | user（本人だけ） | `{ page_id, favorite }`。自分の「お気に入り」が変わった。`GET /wiki/favorites` を読み直す |

- audience `page` は outbox に新しく足す種類（`audience_type = 'page'`、`audience_id = page_id`）。リレーが送る時点の実効の権限で
  宛先を決めるので、書いた後に権限が狭まっても、読めなくなった人には届かない。
- 再接続の後：`GET /wiki/changes?since=`、開いているページは `GET /wiki/pages/{id}`（If-None-Match）、開いている表は行の読み直し。
- `group.updated`・自分のロールの変化（`user.updated`）では、読める範囲が変わりうるので `GET /wiki/tree` を読み直す。
- オフライン：木と最近開いたページ（スマホは 20 件、M74 と同じ）を読める。編集はキャンバスと同じ保存待ち。共有の変更・移動は
  オンラインのときだけ。

## 11. データモデル・API の下書き

### 11.1 表（移行 0095〜）

```sql
CREATE SEQUENCE wiki_change_seq;

CREATE TABLE wiki_pages (
  id              uuid PRIMARY KEY,                         -- UUIDv7
  parent_id       uuid REFERENCES wiki_pages(id),           -- NULL = 最上位
  path            uuid[] NOT NULL DEFAULT '{}',              -- 根から親までの id
  position        text COLLATE "C" NOT NULL,                -- 兄弟の中の分数の索引
  kind            varchar(16) NOT NULL DEFAULT 'page',      -- page | database | row
  title           varchar(200) NOT NULL DEFAULT '',
  icon            varchar(64),                              -- 絵文字か :custom:
  body            text NOT NULL DEFAULT '',                 -- キャンバスの方言 + page: リンク。100,000 字まで
  version         bigint NOT NULL DEFAULT 1,                -- 本文・題名・設定の変更ごとに +1
  head_rev_id     uuid NOT NULL,
  meta_seq        bigint NOT NULL,                          -- 木のフィード (wiki_change_seq)
  inherit_access  boolean NOT NULL DEFAULT true,
  props           jsonb,                                    -- 行だけ: {prop_id: value}
  props_text      text,                                     -- 行だけ: 検索用
  task_total      integer NOT NULL DEFAULT 0,
  task_done       integer NOT NULL DEFAULT 0,
  created_by      uuid NOT NULL REFERENCES users(id),
  updated_by      uuid NOT NULL REFERENCES users(id),
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  deleted_at      timestamptz,
  deleted_by      uuid REFERENCES users(id),
  trash_root_id   uuid,                                     -- 一緒にゴミ箱へ入った部分木の根
  CHECK (kind IN ('page', 'database', 'row')),
  CHECK ((kind = 'row') = (props IS NOT NULL))
);
CREATE INDEX wiki_pages_children_idx ON wiki_pages (parent_id, position) WHERE deleted_at IS NULL;
CREATE INDEX wiki_pages_path_idx ON wiki_pages USING gin (path);
CREATE INDEX wiki_pages_meta_seq_idx ON wiki_pages (meta_seq);
CREATE INDEX wiki_pages_search_idx ON wiki_pages
  USING pgroonga ((ARRAY[title::text, body, coalesce(props_text, '')]));

CREATE TABLE wiki_page_revisions (                          -- canvas_revisions と同じ形
  id uuid PRIMARY KEY, page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  version bigint, kind varchar(16) NOT NULL,                -- create | save | merge | side | restore | erased | props | import
  parent_rev_id uuid, author_id uuid NOT NULL REFERENCES users(id),
  title varchar(200) NOT NULL, body text NOT NULL, props jsonb,
  client_save_id uuid, label varchar(80),
  lines_added integer NOT NULL DEFAULT 0, lines_removed integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX wiki_page_revisions_save_uniq ON wiki_page_revisions (author_id, client_save_id)
  WHERE client_save_id IS NOT NULL;

CREATE TABLE wiki_grants (                                  -- 自前の項目
  id             uuid PRIMARY KEY,
  page_id        uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  principal_type varchar(16) NOT NULL,                      -- workspace | group | user (後で channel / public)
  principal_id   uuid,                                      -- workspace は NULL
  level          varchar(8) NOT NULL,                       -- view | edit | full
  created_by     uuid NOT NULL REFERENCES users(id),
  created_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE NULLS NOT DISTINCT (page_id, principal_type, principal_id)
);

CREATE TABLE wiki_effective_grants (                        -- 受け継ぎを計算した結果 (§4.6)
  page_id        uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  principal_type varchar(16) NOT NULL,
  principal_id   uuid,
  level_rank     smallint NOT NULL,                         -- 1 view / 2 edit / 3 full
  source_page_id uuid NOT NULL,                             -- どのページの項目から来たか (共有の画面の「〇〇から」)
  UNIQUE NULLS NOT DISTINCT (page_id, principal_type, principal_id)
);
CREATE INDEX wiki_effective_principal_idx ON wiki_effective_grants (principal_type, principal_id, page_id);

CREATE TABLE wiki_databases (
  page_id        uuid PRIMARY KEY REFERENCES wiki_pages(id) ON DELETE CASCADE,
  schema         jsonb NOT NULL,     -- {"properties": [{"id","name","type","options":[{"id","name","color"}],"format"}]}
  views          jsonb NOT NULL,     -- [{"id","name","type":"table","columns":[…],"sort":[…],"filter":{…}}]
  schema_version bigint NOT NULL DEFAULT 1
);

CREATE TABLE wiki_links (
  src_page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  dst_page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  PRIMARY KEY (src_page_id, dst_page_id)
);
CREATE INDEX wiki_links_dst_idx ON wiki_links (dst_page_id);

CREATE TABLE wiki_notices (                                 -- アクティビティの項目 (canvas_mentions と同じ考え方)
  id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  page_id uuid NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
  kind varchar(16) NOT NULL,                                -- mention | shared
  rev_id uuid, actor_id uuid REFERENCES users(id) ON DELETE CASCADE,
  excerpt varchar(200), at timestamptz NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE wiki_tombstones (page_id uuid PRIMARY KEY, seq bigint NOT NULL, purged_at timestamptz NOT NULL);

ALTER TABLE attachments ADD COLUMN page_id uuid REFERENCES wiki_pages(id);
-- ページの画像・ファイル: message_id・channel_id・canvas_id は NULL。アクセスはページの view (§4.7)
```

### 11.2 API（すべて `/api/v1`。OpenAPI と ws-events.json を再生成）

| メソッド | パス | 内容 | 段階 |
| --- | --- | --- | --- |
| GET | /wiki/tree | 読めるページのメタ（行を除く）と `cursor`。ETag | — |
| GET | /wiki/changes?since= | 木のフィード（§10） | — |
| GET | /wiki/pages/{id} | メタ + 本文 + `head_rev_id` + `my_level` + パンくず（読めない祖先は題名なし） + サブページ。ETag = version | view |
| POST | /wiki/pages | 作成 `{parent_id?, before_id?, after_id?, kind, title, icon?, template_key?, body?, access?: "private" \| "workspace", tz, client_save_id}` | 親の edit（最上位はゲスト以外） |
| PUT | /wiki/pages/{id}/content | 保存（CANVAS.md §4.4 と同じ） | edit |
| PATCH | /wiki/pages/{id} | 題名・アイコン | edit |
| POST | /wiki/pages/{id}/move | 移動（`dry_run` で見える人の増減） | full + 移動先の edit |
| DELETE / POST | /wiki/pages/{id}、/wiki/pages/{id}/restore | ゴミ箱へ / 戻す（部分木） | full |
| GET | /wiki/trash | 自分が full のゴミ箱のページ | — |
| GET / PUT | /wiki/pages/{id}/access | 共有設定（自前の項目、受け継いだ項目と元のページ、`inherit_access`）／置き換え | view（読むだけ、相手の一覧）／ full |
| GET | /wiki/pages/{id}/revisions …（キャンバスと同じ 5 つ） | 履歴 | view / edit / full |
| GET | /wiki/pages/{id}/backlinks | 読めるページからのリンク | view |
| POST | /wiki/pages/resolve | `{ids}` → 読めるものの `{id, title, icon, kind}` | — |
| GET | /wiki/pages/lookup?q= | `[[` の候補（題名の前方・部分一致、読めるものだけ） | — |
| GET | /wiki/pages/{id}/export | Markdown（部分木は zip、読めるものだけ） | view |
| GET / PATCH | /wiki/databases/{id}、/wiki/databases/{id}/schema | スキーマとビュー／スキーマの変更 `{ops, base_schema_version}` | view／full（M144 から edit、削除・型の変更・双方向は full） |
| PUT / DELETE | /wiki/databases/{id}/views/{view_id} | ビューの保存・削除 | full（M144 から edit） |
| GET | /wiki/databases/{id}/rows?view_id=&sort=&filter=&cursor=&limit= | 行（本文なし） | view |
| POST | /wiki/databases/{id}/rows | 行の作成 `{title, props, client_save_id}` | edit |
| PATCH | /wiki/rows/{id}/props | `{set, client_op_id}` | edit |
| GET / POST | /wiki/databases/{id}/export.csv?view_id=&tz=（POST は `CsvExportIn`、§5.6） | CSV（画面に見えている行だけ） | view |
| GET | /search/pages | 検索（§8.1） | — |
| GET / POST | /admin/wiki/pages、/admin/wiki/pages/{id}/takeover | 管理者の一覧と引き取り（§4.3） | admin |
| GET | /p/{page_id} | ブラウザ向けの案内ページ | — |

新しいエラーコード（`apps/shared/errors.json`）：`page_not_found`（404）、`page_edit_restricted` / `page_manage_restricted`（403）、
`page_conflict` / `page_base_expired`（409、キャンバスと同じ形）、`page_too_large`（422）、`wiki_move_cycle`（409）、
`page_last_manager`（409）、`wiki_schema_conflict`（409）、`wiki_too_many_rows`（409）、`wiki_invalid_property_value`（422）。

### 11.3 モジュール

`app/modules/wiki/`（models / schemas / repository / access.py / service / router / events / databases.py / importer_notion.py）と
`app/core/doctext/`（§2.3）。依存：`wiki → users, groups, attachments, audit, core.doctext`。`search → wiki`（読み取り専用の例外、
ARCHITECTURE.md §5）。`ai → search`（今のまま）。`canvases → core.doctext`。`wiki` は `channels` に依存しない。

## 12. マイルストーン

v1 は M120〜M125。順番は「権限の土台（サーバ）→ 使う画面 → スマホ → データベース → 取り込み」。取り込みはデータベースの後
（論文リスト・備品台帳がデータベースなので、ページだけ先に取り込むと二度手間になる）。

| # | 名前 | 内容 | 完了条件 |
| --- | --- | --- | --- |
| M120 | ドキュメントのサーバ：木と権限（**実装済み 2026-10-07**、§14） | `core/doctext` の切り出し（キャンバスの振る舞いは変えない）、`wiki_pages`・版・自前 / 実効の権限・リンク・ゴミ箱・画像（`attachments.page_id`）・変更のフィード・`wiki.*` イベントと audience `page`・メンションと共有の通知・`/search/pages`・`/p/`・管理者の引き取り・`wiki-acl --verify`。移行 0095〜 | pytest：権限の表（受け継ぎ・足す・絞る・移動・`keep_access`・復元・ゲスト・グループ・管理者・最後の full）を全部の経路（ページ・画像・検索・バックリンク・解決・イベント・通知・書き出し）で確かめ、読めない人に題名が 1 か所も出ないこと。実効の表と全部の計算し直しが常に一致。キャンバスのテストがすべて通る。1 万ページの判定・読める集合・1,000 ページの移動を測って §4.6 の目標に入る。OpenAPI・ws-events を再生成 |
| M121 | ドキュメント：Desktop / Web（**実装済み 2026-10-07**、§15） | §9.1（データベースを除く）：木・ページ・編集（`[[`、`/` のメニュー、子ページを作る）・共有の画面・移動（確認）・ゴミ箱・履歴・バックリンク・検索のタブ・`/p/` のカード・アクティビティ・管理の一覧 | tsc・vitest（共有の画面の受け継ぎの表示、変更のフィードの取り込み、`page:` の字句解析のケース）・vite build・`cargo check`。ブラウザで 2 人（片方はゲスト）で、共有の追加・絞り込み・移動で見えたり消えたりすることを確認 |
| M122 | ドキュメント：iOS / Android | §9.2（データベースを除く）：木・閲覧・セクション / 全体の編集・オフライン閲覧・パーマリンク・プッシュ（`page_mention`・`page_shared`） | xcodebuild のテストと Gradle のビルド・テスト。`canvas_markdown.json` の追加のケースが 3 端末で通る。実機 / シミュレータで通知から開ける |
| M123 | データベース：サーバと Desktop / Web（**実装済み 2026-10-07**、§18） | §5：スキーマ・行・プロパティの変更（マスごとの後勝ち）・**関係（一方向 / 双方向、§5.7）**・ビュー（表、並べ替え・絞り込み・列、**カレンダー §5.8**）・行の履歴・CSV の書き出し（2026-10-07 の Q8 の答えで関係とカレンダーを足した） | pytest（型ごとの値の検査と変換、関係の両方向と読めない行の扱い、カレンダーの範囲、5,000 行で 50 ms 以下）、Desktop の表の編集・サイドピーク・カレンダー |
| M124 | データベース：iOS / Android | §5.5：ビューを選んで**表はカードの一覧、カレンダーは予定の一覧（日ごと）**・行のフォーム（関係は読める行の候補から選ぶ、読めない行は「アクセスできないページ」）・本文 | 3 端末で同じデータベースを開き、同じ並びと値になる。ビルドとテスト |
| M125 | Notion からの取り込み（**実装済み 2026-10-07**、§21） | §6：`app.cli import-notion`（試し読み・本番・再実行）、infra/README.md の手順 | 利用者からもらった書き出しのサンプルで、ページ・木・データベース・画像・リンクが移り、報告（取れないもの）が出る。もう一度実行しても増えない。編集したページを上書きしない |
| M126 | AI と仕上げ（任意） | §8.2 の「AI に聞く」をページへ、キャンバスの「ドキュメントへ移す」（§2.4）、編集中の表示 | AI：読めないページ・`allow_private` の無いボットへの非公開ページが資料に入らないことをテスト。移す：画像の複製と元のキャンバスの案内の行 |

v1 の後の候補：見たまま編集（Desktop / Web）、ボードのビューとまとめる、ページのコメント、ページのフォロー、ロールアップ・数式、
ページの中のデータベース、CSV の読み込み、Web からの取り込み、公開ページ。

### 12.1 実装と同時に直す docs

ARCHITECTURE.md（§5 のモジュールと依存、判断 D27「ドキュメントは別の実体、本文の部品はキャンバスと共有、権限は受け継ぎ +
実効の表」）、DATA_MODEL.md（表）、SYNC_PROTOCOL.md（§6 のイベント、新しい節「ドキュメント」）、SECURITY.md（§3.2 の行、§4 の
添付、§15 の AI）、PUSH_NOTIFICATIONS.md（`page_mention`・`page_shared`）、AI.md（§13 の拾い方）、MOBILE_UI.md（ホームのタイル）、
`apps/shared/nav-items.json`・`errors.json`・`canvas_markdown.json`、infra/README.md（取り込み）、website の使い方ガイド。

## 13. リスクと、利用者に確かめること

### 13.1 リスク

| リスク | 対策 |
| --- | --- |
| 権限の漏れ（題名・本文・画像・検索の抜粋・AI・通知のどれか 1 か所） | 判定は `wiki/access.py` の 1 か所。M120 のテストで「読めない人」をすべての経路に当てる表を作る。読めないものは 404 で存在も隠す |
| 実効の表のずれ | 同じトランザクションで計算し直す、直列化のロック、`--verify` をテストと日々の周期ジョブで回す（ずれたらログと `/readyz` の警告） |
| 範囲が広がる（Notion は巨大） | §1.2 の「入れないもの」を守る。データベースは表のビューだけで出す |
| Markdown のエディタが学生に合わない | `/` のメニューと `[[` で記号を覚えなくてよくする。使ってみて足りなければ見たまま編集を Desktop / Web に（§7.3） |
| 取り込みの再現度 | サンプルで先に確かめる。試し読みの報告。再実行できる |
| キャンバスの部品の切り出しで回帰 | 純粋な関数を移すだけ、キャンバスの全テストを通す、切り出しだけを先に 1 つのコミットにする |
| 木が大きくなったときの `GET /wiki/tree` | 変更のフィードで差分だけ。1 万ページで 1.5 MB の見込みなので、超えたら最上位から開いた所だけ読む形に変える（API は `parent_id` で絞れるようにしておく） |
| 3 端末の作業量 | スマホは閲覧と軽い編集。共有の設定・移動・スキーマは Desktop / Web だけ |

### 13.2 利用者の決定（2026-10-07）

利用者は、Q9 を除くすべてを決めた（Q8 は推奨ではなく使い方の答え。番号は本文からの参照のため元のまま）。

| # | 質問 | 決定 |
| --- | --- | --- |
| Q1 | 木は 1 つでよいか | **1 つ**（ワークスペースの「ドキュメント」に最上位のページを並べる。チームスペースの表は作らない） |
| Q2 | 新しい最上位のページの既定 | **全員が編集できる**（`workspace: edit` + 作った人の `user: full`）。「プライベート」の ＋ からは作った人だけ |
| Q3 | ゲスト（卒業生など） | **名前を挙げて共有したページだけ**読める（`alumni` などのグループ・全員の項目はゲストに効かない） |
| Q4 | 会話のメンバーを共有の相手に | v1 は作らない（グループで足りる）。`principal_type = 'channel'` を後から足せる |
| Q5 | 管理者は学生のプライベートなページを読めなくてよいか | **黙っては読めない**。題名と共有の一覧と、監査ログに残る「引き取り」だけ |
| Q6 | 編集の形 | **キャンバスと同じ Markdown + プレビュー + 行頭の `/` メニュー**（キャンバスのエディタ）。見たまま編集は要らない（後で検討）。**2026-10-08 に見直した**：使ってみて要望が出たので、見たままを既定にする（§22.8 R1） |
| Q7 | ページへのコメント | **v1 は作らない** |
| Q8 | データベースの使い方 | **関係（relation）とカレンダーのビューを使っている、行は数百**（2026-10-07）。M123 に関係（§5.7）とカレンダー（§5.8）を入れ、M124 のスマホは表をカード・カレンダーを予定の一覧で出す。ロールアップ・数式・ボードは v1 の後 |
| Q10 | キャンバスとの関係 | 推奨どおり：会話の議事録・週報はキャンバス、長く残すものはドキュメント。「ドキュメントへ移す」は M126（任意） |
| Q11 | スマホでどこまで | **閲覧・軽い編集（セクション / 全体）・データベースの行の値の変更**。共有の設定と移動はパソコン（Desktop / Web）だけ。**2026-12-03 に見直した**（§34.6 U7）：移動とゴミ箱（入れる・戻す）もスマホで（見える人が変わる移動は確かめてから）、版の復元も。共有は相手と段階を**見るだけ**で、変えるのはパソコンのまま。スキーマ・ビューの変更もパソコンのまま（データベースのその場の絞り込み・並べ替え・検索。編集の人はその絞り込みと並べ替えだけを「ビューを保存」でビューに入れられる）。M225：iOS §34.14、Android §34.15 |
| Q12 | 画面の名前 | **「ドキュメント」**（英語 Docs、中国語 文档） |
| Q13 | ページのフォロー（変更の通知） | **後で**。v1 はメンションと共有の通知だけ |
| Q14 | 公開ページ | **後で**（§4.9 の形を残す） |

### 13.3 まだ利用者に確かめること

8. ~~**データベース**~~：答えがあった（2026-10-07、§13.2 Q8：関係とカレンダー、数百行）。
9. ~~**Notion の書き出しのサンプル**~~：2026-10-07 に研究室の書き出し全体（zip 1 つ、約 80 MB）をもらい、§6.1 を確かめた。
   取り込みはサーバでのコマンドで始める（Web から zip を上げる画面は要望があれば後）。残り：この書き出しには**関係の列が無かった**
   （§13.2 Q8 では「関係を使っている」）。関係を使っているデータベースが別のワークスペース・ページにあれば、その書き出しで
   `--dry-run` の型（`relation`・双方向）を確かめる。

## 14. M120 の実装（2026-10-07）

サーバだけ。端末（M121・M122）はこの API を使う。

### 14.1 作ったもの

- **`app/core/doctext/`**（§2.3）：`merge.py`（3-way マージ）・`markers.py`（タスクの印）は中身を変えずに移し、`canvases/merge.py`・
  `markers.py` は再エクスポートだけにした。`body.py`（本文の整形・タスクの数・差分の行数・画像の参照・ページのリンク・メンションの
  トークン）、`save.py`（保存の手順 `save_flow` とマージのスレッドプール）、`revisions.py`（版の整理の方針と、表ごとの SQL を作る
  `thin_statement`）。キャンバスの保存もこの `save_flow` を通る。キャンバスの既存のテストはすべてそのまま通る。
- **移行 0095**：§11.1 の表（`wiki_databases` は M123）。種類 `page | database | row` の制約は今から入れた（M120 の API は `page`
  だけを作る）。
- **`app/modules/wiki/`**：`access.py`（判定の 1 か所）、`ordering.py`（分数の索引）、`service.py`、`router.py`、`events.py`、
  `repository.py`、`schemas.py`。依存は `wiki → users, groups, attachments, audit, activity（抜粋の純粋な関数）, canvases（テンプレートの
  読み取り）, core.doctext`。`attachments → wiki` の判定は `main.py` が注入する（`set_page_access_check`）。
  `search → wiki`・`activity → wiki`・`notifications → wiki`・`admin → wiki`（匿名化で `user` の項目を消す）は読み取りか同じ
  トランザクションの呼び出し。
- **CLI**：`python -m app.cli wiki-acl --verify`（違いがあれば終了コード 1）と `--rebuild`。

### 14.2 API（M121・M122 が使うもの。すべて `/api/v1`）

| メソッド | パス | 返すもの / 要点 |
| --- | --- | --- |
| GET | `/wiki/tree` | `TreeOut {pages: [PageItem], cursor}`。行（row）は入らない。ETag（中身のハッシュ）、`If-None-Match` で 304 |
| GET | `/wiki/changes?since=` | `ChangesOut {pages: [PageItem], removed: [id], cursor, reset}`（§14.4） |
| POST | `/wiki/pages` | `PageCreate {parent_id?, before_id? \| after_id?, title?, icon?, template_key?, body?, access: workspace \| private, tz?, client_save_id}` → 201 `PageOut`（再送は 200）。最上位はゲスト不可（403 `guest_restricted`） |
| GET | `/wiki/pages/{id}` | `PageOut`（`PageItem` + `body` + `breadcrumbs: [Crumb {id?, title?, icon?, readable}]` + `children: [PageItem]`）。ETag `"v{version}-{my_level}"` |
| PUT | `/wiki/pages/{id}/content` | `PageContentSave {base_rev_id, body, client_save_id, on_conflict}` → `PageSaveOut {page: PageContent, submitted_rev_id, merged}`。409 `page_conflict` / `page_base_expired`（`details.head` と `conflicts`、キャンバスと同じ形）、422 `page_too_large` |
| PATCH | `/wiki/pages/{id}` | `{title?, icon?}`（`icon: ""` で外す）→ `PageOut` |
| POST | `/wiki/pages/{id}/move` | `PageMove {parent_id, before_id? \| after_id?, keep_access, dry_run}` → `MoveOut {dry_run, page, changes: [AccessChange {principal_type, principal_id, before, after}], manager_lost}` |
| DELETE / POST | `/wiki/pages/{id}`、`/wiki/pages/{id}/restore` | 部分木ごとゴミ箱へ（204）／戻す（`PageOut`）。一緒に入った子だけを戻すのは 409 `page_trashed_with_parent` |
| GET | `/wiki/trash` | 自分が full のゴミ箱の根（`PageMeta`、`deleted_at` 付き） |
| GET / PUT | `/wiki/pages/{id}/access` | `AccessOut {page_id, inherit_access, own: [GrantOut], effective: [EffectiveOut {…, source_page_id?（読めない祖先なら null）, inherited, source_title?}], my_level}`／`AccessUpdate {inherit_access, grants: [GrantIn]}`（自前の項目の置き換え、full かつゲストでない人） |
| GET | `/wiki/pages/{id}/revisions`、`…/revisions/{rid}` | `PageRevisionPage` / `PageRevisionOut`（キャンバスと同じ） |
| POST / PATCH / DELETE | `…/revisions/{rid}/restore`、`…/revisions/{rid}`、`…/revisions/{rid}` | 版の復元（edit、`client_save_id`）・ラベル（edit）・本文の消去（full、監査） |
| GET | `/wiki/pages/{id}/backlinks` | 読めるページからのリンク（`[PageItem]`） |
| POST | `/wiki/pages/resolve` | `{ids}`（200 まで）→ 読めるものだけの `[PageRef {id, title, icon, kind}]` |
| GET | `/wiki/pages/lookup?q=&limit=` | `[[` の候補（題名の部分一致、前方一致が先） |
| GET | `/wiki/pages/{id}/export[?subtree=true]` | Markdown（`text/markdown`）／読めるページだけの ZIP |
| GET | `/search/pages?q&in_page&from_user_id&after&before&kind&sort&limit&offset` | `PageSearchOut {hits: [{page: PageItem, snippet, score}], keywords, filters (in_page を足した), …}`。`in:<題名>` で部分木 |
| GET / POST / DELETE | `/admin/wiki/pages`、`/admin/wiki/pages/{id}/takeover`、`/admin/wiki/pages/{id}` | 管理者：題名と実効の相手の一覧（本文なし、`has_manager`）／引き取り（監査 `wiki.access_takeover`、ゴミ箱のページなら null）／ゴミ箱のページをすぐ完全削除（監査 `wiki.purge`） |
| GET | `/p/{id}` | ブラウザ向けの案内（`/c/` と同じく中身も存在も出さない） |

`PageItem` = `PageMeta {id, parent_id, position, kind, title, icon, version, head_rev_id, meta_seq, inherit_access, task_total,
task_done, created_by, updated_by, created_at, updated_at, deleted_at}` + `my_level`（view / edit / full）+ `private`（実効の権限が
自分だけ：サイドバーの「プライベート」）。兄弟の並びは `position` の文字列（バイト順）、同じなら id 順。

bootstrap に `wiki: {change_seq}`。アクティビティは `include=page_mention` / `include=page_shared` で `ActivityItem.page
{item_id, page_id, title, icon, excerpt, rev_id, level}`（そのページを今読める間だけ。未読数ではメンション扱い）。プッシュは
`kind: "page"`（`page_id`、`collapse_key: page:<id>`、題名「ドキュメント」）。新しいエラーコードは `apps/shared/errors.json`。

### 14.3 イベント

| type | audience | data |
| --- | --- | --- |
| `wiki.changed` | all | `{seq}`。木のフィードが進んだ。端末は 300 ms まとめて `GET /wiki/changes?since=` |
| `wiki.page.updated` | page（送る時点で読める人） | `{page: PageMeta, change: content \| meta \| restore}`。`page.parent_id` は常に null（場所はフィードから） |
| `wiki.mentioned` | user（送る時点で読める人だけ） | `{page_id, rev_id, title, by_user_id}` |
| `wiki.shared` | user（同上） | `{page_id, title, level, by_user_id}` |

### 14.4 設計からの違い・足したもの（理由）

- **`vis_seq` と `created_seq`**（`wiki_pages`）：§10 のとおり「読めないページは `removed`」にすると、読めない人にも題名の変更の
  たびにほかの人のプライベートなページの id が届く。見える人が変わりうる変更（作成・共有・移動・ゴミ箱・復元）だけ `vis_seq` を進め、
  作ってから見える人が変わっていないページ（`created_seq = vis_seq`）は `removed` に入れない。ゴミ箱のページは、そのページの実効の
  権限が今もある人にだけ `removed` で出す。完全に消したページの id（tombstone）は全員に出る（id だけ）。
- **フィードの番号は 1 つの変更（トランザクション）に 1 つ**：番号は木のロックの中で取るので、コミットの順と番号の順が一致する。
  `cursor` は「今見えている最大の番号」（シーケンスの値ではない）を先に読むので、走っている変更を飛ばさない。変わったページが
  5,000 を超えたら `reset`。`wiki_feed_state.purged_through`（tombstone を 30 日で消した位置）より古い `since` も `reset`。
- **親が読めないページの `parent_id` は null**（その人の木・フィード・ページ・検索の結果）：§4.6 の「最上位に出す」をサーバでそろえ、
  読めない親の id も出さない。`wiki.page.updated` の `parent_id` はいつも null。
- **移動の `page_last_manager`**：受け継ぐ移動で full の人（ゲストでない有効な人）がいなくなるなら 409（`keep_access` で移せる）。
  `dry_run` の `manager_lost` で先に分かる。
- **親のないページの扱い**：親がゴミ箱・完全に削除されたあとで子を戻すとき、子だけ先にゴミ箱に入っていて親が先に完全に消えるとき
  は、そのページを最上位に置き、実効の項目を自前の項目に写して受け継ぎを止める（見える人を変えない）。`parent_id` は
  `ON DELETE SET NULL`。
- **ゴミ箱は根だけを戻せる**：親と一緒に入ったページだけを戻すのは 409（親を戻す）。full の人が親を消すと、ほかの人だけの子も
  一緒にゴミ箱に入り、戻せるのは親の full の人（Notion と同じ動き）。
- **管理者の完全削除**：`DELETE /admin/wiki/pages/{id}`（§4.3 の「完全削除」）。
- **作っていないもの**：`GET /wiki/pages/{id}/activity`（§7.2 のページの記録。監査ログには残している）は端末を作る M121 で足す。
  `canvas_markdown.json` の `page:` のケースと `nav-items.json` の `docs` は端末の M121。データベース（§5）は M123。
- **全体の木の大きさ**：1 万ページ（読める 7,000）で `GET /wiki/tree` は約 3.6 MB・約 100 ms（`PageItem` は 1 ページ約 520 バイト）。
  §13.1 の見込み（1.5 MB）より大きい。差分は変更のフィードで取り、ETag で全体の読み直しを省く。超えたら木を開いた所だけ読む形にする。

### 14.5 性能（`tests/test_wiki_perf.py`、1 万ページ・実効 31,644 行、M5 Max の開発機の Docker の PostgreSQL）

| 測ったもの | 目標（§4.6） | 実測 |
| --- | --- | --- |
| 1 ページの判定（`access.level_of`、往復を含む中央値） | 1 ms 以下 | 0.6〜0.8 ms |
| 読める集合（`access.readable_ids`、7,000 件を取り出す） | 10 ms 以下 | 約 5 ms |
| 1,000 ページの部分木の移動（ロック・計算・3,000 行の書き換え・コミットまで） | 300 ms 以下 | 約 80 ms |

テストは目標の 2 倍を上限として毎回確かめる（並列のテストで遅くなっても落ちないように）。

### 14.6 テスト

`tests/test_wiki.py`（作成・保存とマージ・履歴・閲覧の制限・リンク・移動と受け継ぎ・絞る / 足す・最後の full・ゲスト・管理者の
引き取り・ゴミ箱と完全削除・変更のフィード・イベントの宛先・メンション・分数の索引・深さ・`/p/`・整理・`wiki-acl`）、
`tests/test_wiki_no_leak.py`（読めない人（メンバー・グループに入ったゲスト・管理者）に 34 の経路を当て、404 と題名・本文・id が
出ないことを確かめる 1 つのパラメータ化されたスイート）、`tests/test_wiki_acl_property.py`（無作為な操作の列と同時の変更のあとで
実効の表 = 全部の計算し直し）、`tests/test_wiki_search.py`（検索の絞り込みと索引、ページの画像、プッシュ）、`tests/test_wiki_perf.py`、
`tests/test_doctext.py`。

## 15. M121 の実装（Desktop / Web、2026-10-07）

§14 の API をそのまま使う。サーバは変えていない。

### 15.1 作ったもの

| 部分 | 内容 |
| --- | --- |
| サイドバー | `apps/shared/nav-items.json` に `docs`（「ドキュメント」、既定の並びはどちらも「キャンバス」の次）。今は `platforms: ["desktop"]`（スマホの M122 で `mobile` を足す）。iOS / Android の目録の写しも合わせた。サーバが `wiki` を返さないとき（M120 より前）は出さない。Web の狭い画面ではホームのタイル |
| 木 | 「共有」「プライベート」（`private`：実効の権限が自分だけ）の 2 つの見出し。兄弟は `position` のバイト順、同じなら id 順。親が読めないページは最上位（サーバが `parent_id` を null にして送る）。開閉は端末ごと・アカウントごとに覚える（`localStorage`）。開いたページまでの枝は自動で開く。＋（見出し：最上位、`access` は `workspace` / `private`。ページの行：子ページ）、⋯（開く・子ページ・名前・リンクをコピー・最上位へ移動・ゴミ箱）、最下部にゴミ箱 |
| 移動 | フルアクセスのページだけドラッグできる。行の上 / 下 3 割で「前 / 後」（`before_id` / `after_id`）、真ん中で「中」（最後の子の後）、見出しに落とすと最上位。自分の下へは落とせない。まず `dry_run` で聞き、見える人が変わらなければそのまま移す。変わるなら確認の画面（見られるようになる人・見られなくなる人、「移動先の共有に合わせる」/「今の共有のまま」= `keep_access`）。`manager_lost` のときは後者だけ |
| ページ | パンくず（読めない祖先は「…」：題名も id もリンクも出さない）、アイコン（絵文字・カスタム絵文字。外せる）と題名（その場で変える）、「閲覧 / 編集」、本文はキャンバスの描画（`CanvasBody`）、右に目次（見出し 3 つ以上）、下にサブページ（木から）とバックリンク（「このページへのリンク」）。⋯ にリンクのコピー・履歴・Markdown で書き出し・子ページ・ゴミ箱。閲覧だけの人には編集の札を出さず「閲覧だけできます」と出す |
| リンク | `[題名](page:<uuid>)` と `<server>/p/<uuid>` はページのチップ（今の題名とアイコン。木に無ければ `POST /wiki/pages/resolve` でまとめて聞く）。読めない・消えたページは「アクセスできないページ」（書かれた表示名も出さない）。`[名前](attachment:<uuid>)` はファイルのチップ（押すと保存）。字句はキャンバスの方言だけ（メッセージでは文字のまま。`/p/` の URL はメッセージでもチップ）。`canvas_markdown.json` に `page_links` の節を足した（スマホは M122 で読む） |
| 編集 | キャンバスのエディタ（ツールバー・表・画像の貼り付け・@ の候補・2 列のプレビューとスクロールの同期）に、`[[` の候補（`/wiki/pages/lookup`、選ぶと `[題名](page:<uuid>)`。題名の `[ ]` は全角にする）と、行頭の `/` のメニュー（見出し 1〜4・箇条書き・番号・チェック・引用・表・コード・数式・区切り線・画像・ページへのリンク・子ページを作る。英語・ローマ字でも絞れる）。「子ページを作る」はその場で子を作ってリンクを入れる。編集中の表示（presence）のフレームはページでは送らない |
| 保存 | キャンバスの保存の状態機械（`CanvasSaver`）を文書の型で一般化し、`page_conflict` / `page_base_expired` も同じに扱う。2 秒止まると保存、マージ、競合の選択、オフラインの再送、Web のタブを閉じるときの keepalive。保存待ちは Tauri では SQLite（`wikipending:<id>`） |
| 履歴 | キャンバスの履歴の画面（`DocHistoryDialog`）を呼び先を渡せるようにして使い回す（差分・本文・ラベル・この版に戻す・本文の消去（フルアクセス））。版の種類に「取り込み」「プロパティ」を足した |
| 共有 | 「共有」のボタン（誰でも見られる。変えられるのはフルアクセスでゲストでない人）。自前と受け継いだ項目（「〇〇から」、読めない祖先からは「上位のページから」）、人・グループ・ワークスペースの全員を閲覧 / 編集 / フルアクセスで足す（ゲストは名前で。札を出す）、段階の変更・外す。受け継いだ項目を弱める・外すと受け継ぎを止める（実効の項目を自前に写して変える、§4.2）。「受け継ぎを止める / 親に合わせる」。`page_last_manager` などはサーバのメッセージを出す |
| 同期 | bootstrap の `wiki.change_seq` で対応を知る。その接続で初めてのときは `GET /wiki/tree`（ETag、304 なら手元のまま。グループの変化を拾うため）、以後の再接続は番号が進んでいれば `GET /wiki/changes?since=`。`wiki.changed` は 300 ms まとめて読む。`removed` は下のページごと消す（同じ答えで来たものは残す）、`reset` は ETag なしで木を読み直す。`wiki.page.updated` は題名・アイコン・版を取り込み（場所はフィードだけ）、開いているページは編集していなければ読み直す。`group.updated` と自分のロールの変化で木を読み直す。木（`wiki:tree`）と最近開いた 20 ページ（`wikipage:<id>`）を保存し、オフラインでは読むだけで出す |
| 開く | `/p/<id>`（Web の入口。ブラウザでその URL を開くとログイン後にページ）、本文の `page:` / `/p/` のリンク、アクティビティの `page_mention` / `page_shared`（`include=` に足した）、デスクトップ通知（`wiki.mentioned` / `wiki.shared`、押すとそのワークスペースでページ）、検索の結果。Tauri の深いリンク（`chikuwachat://`）はサインイン専用のままで、`/p/` は `/m/` と同じくアプリの中のリンクとして開く |
| 検索 | 検索の画面に「ドキュメント」のタブ（`/search/pages`）。人（作った人・最後に編集した人）・期間のチップと、「探す場所」（`in_page`、木のページから選ぶ）。会話のチップは出さない |
| 管理 | 管理 →「ドキュメント」：題名・見られる人・最終更新、「フルアクセスの人なし」「受け継がない」「ゴミ箱」の札、「引き取る」（確認の画面に監査ログに残ることと、黙って読むためのものではないことを書く）、ゴミ箱のページの「完全に削除」。ゴミ箱の画面にも管理者だけ「完全に削除」 |
| 狭い画面（Web） | 木を 1 画面の一覧、ページは全画面（← で木へ）。編集・共有・移動の画面もそのまま使える（ドラッグは指では難しいので、⋯ の「最上位へ移動」と共有の画面が主） |

### 15.2 後に回したもの

- テンプレートから作る（`template_key`）：作成の画面に選択を足すのは後（API は対応済み）。
- ページの記録（§7.2 の `GET /wiki/pages/{id}/activity`）：サーバにまだ無い。
- 移動のメニュー（親を選ぶ画面）：今はドラッグと「最上位へ移動」だけ。
- 部分木の ZIP の書き出し（`?subtree=true`）：1 ページの Markdown だけ。
- ⌘K の候補にページの題名（§8.1）。
- データベース（M123）：`kind = "database" | "row"` は木と型で受けられる（行は木に出さない）が、表の画面は作っていない。

### 15.3 テスト

`tests/wiki.test.ts`（木の並びと見出し、変更のフィード（removed・reset）、ドロップの before / after、ハブ（ETag、`wiki.changed` のまとめ読み、`wiki.page.updated`、リンクの解決、wiki のエンドポイントでの自動保存と `page_conflict`）、共有の変更の組み立て、`[[` と `/`）、`tests/docsUi.test.tsx`（共有の画面を段階ごとに・読めない元は「上位のページ」、移動の確認と `manager_lost`、読めない祖先の「…」、閲覧だけのページ、読めないページのリンク、木の ＋ とゲスト、アクティビティの文言）、`tests/notificationClick.test.ts`（ページの通知を押すとそのワークスペースでページ）、`tests/routes.test.ts`、`tests/canvasMarkdown.test.ts`（`page_links`）、`tests/navItems.test.tsx`。ブラウザ（Vite + Chrome）で、木を作る・android2 だけに共有したページが android1 に見えない・dry run つきの移動・2 つのブラウザで同時に編集してマージ・履歴から戻す・検索・ゴミ箱と復元・狭い画面・アクティビティから開く・`/p/` を確かめた。

## 16. M122 の iOS（2026-10-07）

§9.2 のうちデータベースを除いたもの。サーバの変更なし。

- **入口**：ホームのタイル「ドキュメント」（キー `docs`、「キャンバス」の後。bootstrap に `wiki` があるサーバだけ）と iPad のサイドバーの同じ行。
  `apps/shared/nav-items.json` に `docs` を足した（両方の既定の並びで `canvases` の次。Desktop・Android の写しも同じにすること）。
- **木**（`UI/WikiViews.swift` の `DocsView`）：「共有」「プライベート」の 2 つの見出しに最上位のページ、行の ▸ で子を開閉（§9.2 の
  「1 段ずつたどる」ではなく開閉。ページを押すとそのページ）。並びは `position` のバイト順、同じなら id。親が読めないページは最上位。
  上の欄は題名で絞り込み、確定すると検索の「ドキュメント」タブで本文も探す。＋ は「共有に新しいページ」（`workspace`）と
  「プライベートに新しいページ」（`private`）、ゲストには出さない。
- **ページ**（`WikiPageScreen`）：パンくず（読めない祖先は「…」、押すとそのページへ戻る）、アイコンと題名、キャンバスと同じ描画
  （`CanvasBodyView`）、サブページ、「このページへのリンク」。`page:` のリンクは題名とアイコンに置き換え（木に無ければ
  `POST /wiki/pages/resolve`、答えの無いものは「表示できないページ」）、`[名前](attachment:<id>)` はファイルとして開く。
  `<server>/p/<id>` はメッセージ・キャンバスの中で「📄 ページを開く」になり、押すとシートでページを開く（`/c/` と同じ扱い）。
- **編集**：「編集」で全体、見出しの ✎ でセクション。キャンバスの `CanvasSaver`・`CanvasEditor`・競合の選択をそのまま使い、呼び先だけ
  `WikiSaverApi`（`PUT /wiki/pages/{id}/content`、ETag `"v<version>-<level>"`）にした。「編集中」の表示とタスクにするは出さない。
  題名とアイコン（⋯）、子ページの作成、履歴（閲覧だけ。戻す・名前はパソコン）。`my_level = view` のページは編集・チェック・作成を
  出さず「閲覧のみです。」。
- **同期**（`Sync/WikiHub.swift`）：bootstrap の `wiki` で、木が無ければ `GET /wiki/tree`（ETag）、あれば `GET /wiki/changes`。
  `wiki.changed` は 300 ms まとめて差分、`reset` で木を読み直す。`wiki.page.updated` は木の題名を直し、開いているページを読み直す。
  `group.updated` と自分のロールの変化で木を読み直す。木・最近開いた 20 ページ・保存待ちは SQLite の meta（`wiki:tree`、
  `wiki:page:<id>`、`wiki:pending:<id>`）に持ち、オフラインで読める。
- **通知**：プッシュ `kind = page` はホームのタブで「ドキュメント」の上にページを開く。アクティビティの `page_mention` /
  `page_shared`（`include=`）は押すとそのタブにページを積む。アプリを開いている間の `wiki.mentioned` / `wiki.shared` は下の知らせ
  （押すとページ）。検索に「ドキュメント」タブ（`/search/pages`、人と期間のチップ、会話のチップは出さない）。
- **テスト**：`WikiTests.swift`（木の並び・最上位・行の開閉、変更のフィードの取り込みと reset、ハブと偽のサーバ（bootstrap・
  `wiki.changed` のまとめ・ETag・保持と再起動・オフラインの保存待ちと同じ key・404・題名の変更・作成と解決・20 件の上限）、
  段階ごとの規則、パーマリンクと `page:` の字句解析、経路（パンくずで戻る・通知）、保存の要求と 409 の形、アクティビティの項目）。
  開発サーバで android1 / android2 の木・閲覧・リンク・チェックと全体の編集の保存・子ページの作成・閲覧のみのページ・
  プライベートのページが相手に見えないことを確かめた。

## 17. M122 の Android（2026-10-07）

§9.2 のうちデータベースを除く部分。サーバ（M120）の変更はない。

- **入口**：ホームのタイル「ドキュメント」（`HomeTile.DOCS`、キャンバスの次。`apps/shared/nav-items.json` に `docs` を足した。
  Desktop の M121 と同じ項目）。タブレットのホームの一覧も同じタイル。
- **木**（`ui/DocsPane.kt`、規則は `sync/WikiTree.kt`）：「共有」「プライベート」の見出しの下に最上位のページ、▸ / ▾ で 1 段ずつ開く
  （開いた行は回転・ページを開いて戻っても残る）。兄弟は `position` のバイト順、同じなら id。親が手元に無いページは最上位に出す。
  見出しの ＋ で最上位のページ（共有 = `access: workspace`、プライベート = `private`。ゲストには出さない）。上の欄で題名を絞り込み、
  検索キーで検索の「ドキュメント」タブ（`/search/pages`）。§9.2 の「Files アプリのように 1 段ずつたどる」ではなく、指示どおり
  その場で開閉する木にした。
- **同期**（`sync/Wiki.kt` の `WikiHub`）：bootstrap の `wiki.change_seq` で、木が無ければ `GET /wiki/tree`（ETag、304 なら手元の
  まま）、あれば `GET /wiki/changes?since=`。`wiki.changed` は 300 ms まとめて差分、`reset` は木を読み直す。`removed` はその下の
  手元の子孫も外す（`pages` に来たものは残す）。`group.updated` と自分のロールの変化で木を読み直す。木は Room の `meta`
  （`wiki:tree`）に置き、起動直後とオフラインで出す。
- **ページ**（`ui/DocPage.kt`）：パンくず（読めない祖先は「…」、押すとそのページへ戻る）、アイコンと題名、本文はキャンバスの描画
  （`page:` のリンクは木か `POST /wiki/pages/resolve` の今の題名とアイコン、読めないものは「表示できないページ」、`attachment:` は
  📎 のファイル）、サブページ、このページへのリンク。`<server>/p/<id>` はメッセージ・キャンバス・ページのどこでもアプリ内で開く
  （`LocalPageLinks`）。ページは戻るスタックに積む（`Route.DocPage`）。
- **編集**：`my_level` が edit / full のときだけ「閲覧 | 編集」・セクション編集・チェック・⋮ の「題名を変更」「子ページを作る」。
  閲覧（view）は「閲覧のみ」の行を出し、チェックも押せない。保存はキャンバスの `CanvasSaver` をそのまま使い、`WikiPageSource` が
  `/wiki/pages/{id}`（If-None-Match `"v<version>-<level>"`）と `…/content` に付け替える（409 `page_conflict` / `page_base_expired` は
  キャンバスの形にして同じ選択肢）。840 dp 以上は編集とプレビューの 2 列とスクロール同期。編集中の表示（presence）は送らない（§7.3）。
- **オフライン**：最近開いたページ 20 件を Room の `canvases` 表に会話 `wiki` として置く（キャンバスの一覧には出ない）。保存待ちは
  `meta` の `wikipage:<id>`。
- **通知**：プッシュ `kind = page` と前面の `wiki.mentioned` / `wiki.shared` はホームのタブでドキュメントの木の上にそのページを開く。
  アクティビティは `include=page_mention,page_shared`、行は「〇〇 が「題名」であなたをメンションしました」「〇〇 が「題名」を共有しました」。
- **作らなかったもの**：共有の設定の表示（§9.2 の「見るだけ」）、移動・ゴミ箱、履歴、`[[` の候補と `/` メニュー、アイコンの変更、
  タブレットの「一覧と本文の 2 ペイン」（今は木の上にページを重ねる）、アプリリンク（OS からの `/p/` を開く。`/m/` と同じく未対応）。
- **テスト**：`WikiTreeTest`（並び・最上位・開閉・差分の適用・メタの反映・段階・パンくず・ルート・`page:` の字句解析・プッシュ・
  アクティビティ）、`WikiSyncTest`（bootstrap・ETag・差分・reset・失敗・解決・保存・競合・閲覧の拒否・消えたページ・再起動後の
  再送・オフラインの写し）、`WikiApiTest`（要求の形）。エミュレータ（ChikuwaChat_Pixel_9、android1 / android2）で木・開閉・
  リンクでの移動・読めないリンク・チェック・編集と相手の変更のマージ・プライベートのページが相手に見えないこと・閲覧のみ・
  新しいページ・検索のタブを確かめた。

## 18. M123 の実装（データベース：サーバと Desktop / Web、2026-10-07）

§5（関係 §5.7・カレンダー §5.8 を含む）。移行は `0098_wiki_databases.py`（main の 0096 サイドバー・0097 通話の後）。

### 18.1 サーバ

- **表**：`wiki_databases (page_id, schema, views, schema_version)`、`wiki_relations (src_page_id, prop_id, dst_page_id,
  src_database_id, position, seq)`（相手側を読む索引 `(dst_page_id, src_database_id, prop_id)`）、`wiki_props_legacy`（変換できなかった値、
  30 日。種類を戻すと戻る）、`wiki_pages_rows_idx`（データベースの生きた行の並び）、シーケンス `wiki_rows_seq`。行の値は §11.1 の
  とおり `wiki_pages.props`（`{prop_id: value}`）と検索用の `props_text`（関係は入れない）。
- **モジュール**：`wiki/dbschema.py`（値の検査・型の変換・絞り込み・並べ替えの純粋な関数）、`wiki/databases.py`（スキーマ・ビュー・行・
  関係・問い合わせ・CSV）、`wiki/db_router.py`、`wiki/db_schemas.py`、`core/collation.py`（サイドバーと同じ日本語の名前順のキー。
  `apps/shared/sidebar-order.json` のケースで確かめる）。
- **行はページ**：`kind = 'row'`、親はデータベース、データベースの権限を必ず受け継ぐ（行への共有の変更・引き取りは 400 `wiki_row_access`、
  移動は 400）。木・変更のフィード・`[[` の候補には出ない。行の追加・値の変更・ゴミ箱と復元は**編集**の段階（ページのゴミ箱はフル。
  自分のゴミ箱の一覧に編集できる行も出す）。スキーマとビューは**フル**（M144 で壊さない変更とビューを**編集**に、§22.2）。
- **ロック**：スキーマとビューの変更は木のロックと関わるデータベースの行を `FOR UPDATE`（id 順）、値の書き込みは関わるデータベースを
  `FOR SHARE`（id 順）と行を `FOR UPDATE`。型の変換と古い型の値の書き込みが交わらない。
- **マスごとの後勝ち**：`PATCH /wiki/rows/{id}/props {set, client_op_id}`。変わったマスの前後を版（`kind = 'props'`、`props = {before,
  after}`、関係は書いた人に見えた id）に残す。`client_op_id` は版の `client_save_id` として一度だけ効く。`props` の版も整理の対象。
- **型の変換**（§5.2）：古い値を文字にしてから新しい型として読む（数：`¥1,200`・`50%`、日付：ISO・`2026/10/07`・`2026年10月7日`・
  `October 7, 2026`・`→` の範囲、チェック：Yes / はい / ✓、人：表示名かユーザー名）。テキスト → セレクトは同じ文字の選択肢を作る（200 まで）。
  セレクト ↔ マルチ、日時 → 日付、作成者 → 人はそのまま。変換できない値は `wiki_props_legacy`。関係からと関係へはつながり・値を持ち越さない。
- **問い合わせ**（§5.4）：`POST /wiki/databases/{id}/query`。行（本文なし）を全部読み、Python で絞り込みと並べ替え（空の値はどちらの向きでも
  最後、同じなら行の並び）、`range` で月の範囲に重なる行、`cursor`（`o:<offset>`）と `limit`（1,000 まで）。
- **イベント**：`wiki.rows.changed {database_id, seq, schema_version}`（audience `page` = データベース、送る時点で読める人）。行の追加・値・
  題名・ゴミ箱・復元・スキーマ・ビューで出す。双方向のつながりや題名が変わると、それを表示しているデータベースにも出す。行のページには
  `wiki.page.updated`（`change: "props"`）。`wiki.changed` は行では出さない。
- **CSV**：`GET /wiki/databases/{id}/export.csv?view_id=`。見出しと「アクセスできないページ」は読む人の言語（ja / en / zh-Hans）。
  2026-10-31 から隠したグループの行を除き、保存していないビューの内容は `POST` で送る（§5.6）。

### 18.2 API（M124 のスマホが使うもの。すべて `/api/v1`）

| メソッド | パス | 返すもの / 要点 |
| --- | --- | --- |
| POST | `/wiki/pages`（`kind: "database"`） | データベースのページ（題名のプロパティと表のビュー 1 つ。名前は `""` で、端末が「名前」「表」と出す） |
| GET | `/wiki/databases/{id}` | `DatabaseOut {page_id, schema_version, properties: [PropertyOut {id, name, type, options, number_format, relation {database_id?, database_title?, pair_id?, primary}}], views: [ViewOut {id, name, type: table \| calendar, columns, sort, filter, date_prop_id}], my_level, row_count, limits}`。読めない相手のデータベースは `database_id` も題名も null |
| PATCH | `/wiki/databases/{id}/schema` | `{base_schema_version, ops: [add \| update \| retype \| delete \| reorder]}`（フル。M144 から編集、削除・選択肢の削除・型の変更・双方向の関係はフル、§22.2）。409 `wiki_schema_conflict` |
| PUT / DELETE | `/wiki/databases/{id}/views/{view_id}` | ビューの保存（id は端末が作る）・削除（フル。M144 から編集。最後の 1 つは 409 `wiki_last_view`） |
| POST | `/wiki/databases/{id}/query` | `RowQuery {view_id?, sort?, filter?, range? {prop_id, start, end}, cursor?, limit}` → `RowQueryOut {rows: [RowOut], refs: [RowRef], total, next_cursor, schema_version}`。`sort` / `filter` を送るとビューのものの代わり（保存しない並べ替え） |
| POST | `/wiki/databases/{id}/rows` | `RowCreate {title, icon?, props, body?, client_save_id}` → 201 `RowWithRefs`（再送は 200）。5,000 行で 409 `wiki_too_many_rows` |
| GET | `/wiki/rows/{id}` | `RowDetailOut {row, database, database_title, refs, referenced_by}`（行のページのプロパティ。本文は `GET /wiki/pages/{id}`） |
| PATCH | `/wiki/rows/{id}/props` | `{set: {prop_id \| "title": value}, client_op_id}` → `RowWithRefs`。422 `wiki_invalid_property_value` |
| GET | `/wiki/databases/{id}/properties/{prop_id}/candidates?q=` | 関係のマスに入れられる行（相手のデータベースの読める行だけ） |
| GET | `/wiki/databases/{id}/export.csv?view_id=` | CSV（BOM 付き UTF-8。隠したグループの行は除く、§5.6） |

`RowOut = {id, database_id, title, icon, position, version, head_rev_id, props, relations: {prop_id: [row id]}, hidden_relations:
[prop_id], created_at, created_by, updated_at, updated_by}`。値の形：テキスト・URL・セレクトの選択肢 id は文字、数、チェックは true
（外すと消える）、マルチ・人・関係は id の配列、日付は `{start, end, time}`（time なら ISO 8601 とオフセット）。行のゴミ箱と復元は
`DELETE /wiki/pages/{id}` と `POST /wiki/pages/{id}/restore`、題名だけなら `PATCH /wiki/pages/{id}` でもよい。

### 18.3 Desktop / Web

- データベースのページ：題名の下にビューのタブ（表・カレンダー、＋で追加、⋯で名前・削除）、並べ替え・絞り込み（「すべて / どれか」）・
  プロパティ（並び・表示・幅）の棒。画面で変えたものはすぐ問い合わせに効き、フルの人は「ビューを保存」、誰でも「元に戻す」。⋯ に CSV。
- 表：見出し（並べ替え・左右へ・隠す・プロパティを編集）、幅はドラッグ、マスはその場の編集（型ごとのポップオーバー。チェックは押すだけ、
  セレクトはフルの人なら新しい選択肢も作れる、日付は終わり・時刻、人は候補、関係は読める行の検索）、「＋ 新規」、題名の「開く」で右に
  行のペイン（行のページ。⤢ で全体）。狭い画面では横にスクロールし、行はページとして開く。マスの選択と編集の始め方は §29.1
  （2026-10-09 に見直した）。
- カレンダー：月の格子（月曜始まり）、範囲は日をまたぐ帯、日の ＋ で行を作って開く、帯のドラッグで日付を動かす。狭い画面は予定の一覧。
- 行のページ：題名の下にプロパティ（同じ編集）と「（データベース）の（プロパティ）」（一方向の関係で指している読める行）、⋯ に「行をゴミ箱へ」。
- `/` のメニューに「データベース」（子のデータベースを作ってリンクを入れる）、ページの ⋯ に「データベースを追加」、木ではデータベースに表のアイコン。
- `wiki.rows.changed` と再接続で開いている表・行を 300 ms まとめて読み直す（`WikiHub.onRows`）。

### 18.4 設計からの違い（理由）

- §11.2 の `GET …/rows?sort=&filter=` は `POST …/query`（絞り込みが JSON で、URL に入れると長く壊れやすい）。行の並べ替え（手で動かす）は
  作らない（作った順。Notion の「並べ替えなし」と同じ）。
- `rows_seq` は列にせず、`wiki.rows.changed` の `seq` を共通のシーケンスから取る（行の書き込みがデータベースの行を更新しないので、
  同時の書き込みが互いを待たない）。
- `apps/shared/wiki_db_query.json`（並べ替え・絞り込みの共通のケース）は作らなかった。並べ替えと絞り込みはサーバだけが行い、端末は結果を
  出すだけなので（§5.4）、ケースはサーバのテストに置いた。名前の並びはサイドバーの共通のケースで確かめる。
- 行のゴミ箱と復元は編集の段階（ページはフル）。行の削除は Notion でも編集する人の操作で、行は共有を持たないため。
- プロパティの削除は値を `wiki_props_legacy` に 30 日残すが、戻す画面はまだない（同じ名前・種類で作り直しても戻らない。運用者が SQL で戻せる）。

### 18.5 性能（`tests/test_wiki_db_perf.py`、5,000 行、M5 Max の開発機の Docker の PostgreSQL）

| 問い合わせ（行の読み込み・絞り込み・並べ替え・100 行・関係のマスまで、中央値） | 目標 | 実測 |
| --- | --- | --- |
| 題名で並べ替え + 題名を含む | 50 ms | 約 17 ms |
| 数の降順 + 題名 + セレクトの「等しくない」 | 50 ms | 約 21 ms |
| 日付で並べ替え（全部） | 50 ms | 約 18 ms |
| カレンダーの 1 か月（範囲、1,000 行まで） | 50 ms | 約 19 ms |

名前のキーはプロセスの中に覚える（初回だけ 5,000 件のキーを作る）。テストは目標の 2 倍を上限にする。

### 18.6 テスト

サーバ：`tests/test_wiki_databases.py`（行が木に出ない・作成の冪等と 5,000 の上限・型ごとの値と拒否・マスごとの後勝ちと op id・型の変換と
`props_legacy` からの復元・プロパティと選択肢の削除とビューの掃除・スキーマの 409 と段階・閲覧だけの人・並べ替え（日本語・空は最後）と
絞り込み（全部の型、and / or）・ページ送りと保存したビュー・カレンダーの範囲・CSV・双方向の関係（両側から書く・題名の変更のイベント・
消すと逆も消える）・同じデータベースの一方向の関係と `referenced_by`・**読めない行のつながり**（マス・データベース・行・CSV・絞り込み・
候補・書き込み・検索のどれにも題名と id が出ない、書き換えても残る）・イベントの宛先・検索）、`tests/test_wiki_no_leak.py` に 18 の経路
（読めないデータベース・行・ビュー・スキーマ・問い合わせ・CSV・行の作成と変更、読めるデータベースから読めない行への関係）、
`tests/test_wiki_db_perf.py`、`tests/test_collation.py`。Desktop：`tests/wikiDb.test.ts`（マスの文字・型ごとの演算子・列・月の格子・
日をまたぐ帯の段・予定の一覧・日付の移動）、`tests/dbUi.test.tsx`（表のマスと読めない行・チェックと新規・並べ替えと保存・閲覧だけ・
カレンダーの範囲と帯・予定の一覧・関係の候補・行のページ）。ブラウザ（自分のサーバ 8010 と Vite 1422、Chrome 9444）で android1 /
devadmin の表・行のペイン・関係の候補と双方向の表示・読めない行の「アクセスできないページ」・カレンダーと帯のドラッグ・狭い画面の
横スクロールと予定の一覧・絞り込み・プロパティの編集を確かめた。

## 19. M124 の iOS（データベース、2026-10-07）

§5.5・§9.2 のデータベース。サーバ（M123）の変更なし。

- **データベースのページ**（`UI/WikiDatabaseViews.swift` の `WikiDatabaseScreen`）：`kind = database` のページは本文の代わりに行を出す。
  上に保存したビューのチップ（2 つ以上のとき）。表のビューは**カードの一覧**（題名と、ビューで見せる列のうち題名を除く最初の 3 つ。
  値の無いものは行を詰める。セレクトは色付きの札）。並べ替えと絞り込みはビューの名前で `POST …/query` に任せる（端末では並べない）。
  100 行ずつ、最後に近づくと続きを読む。カレンダーのビューは**予定の一覧**：月を ‹ › で動かし、`range` でその月にかかる行
  （1,000 まで）を日ごとに出す。日をまたぐ行はかかる日のすべてに出し、右に「10/5 → 10/9」、時刻のある 1 日の行は時刻。時刻つきの値は
  端末のタイムゾーンの日に置く。引っぱって読み直し。＋ は名前を聞いて行を作り（`client_save_id` は 1 回の入力で同じ）、行のページを開く。
  カレンダーでは表示中の月の日付（今月なら今日）を日付のプロパティに入れる。
- **行のページ**：ふつうのページの画面（本文・編集・履歴）に、題名の下で**プロパティのフォーム**（`WikiRowPropertiesView`、
  `GET /wiki/rows/{id}`）。行を押すと型ごとのシート：テキスト・URL・数（`1,200`・全角・`50%`、パーセントの列は 50 を 0.5 に）、
  セレクト（押すと保存）・マルチ、日付（開始・終了・時刻、時刻は端末のオフセット付き ISO 8601）、人（検索）、関係（今のつながりを外す・
  `…/candidates` で読める行を探して足す）。チェックはその場のスイッチ。作成日時などは読むだけ。関係の札を押すとその行を開く。
  一方向の関係で指している行は「（データベース）の（プロパティ）」（`referenced_by`）。
- **保存**：`PATCH /wiki/rows/{id}/props {set, client_op_id}`。画面はすぐ変え、答えの行で置き換える。1 回の変更に 1 つの op id を作り、
  ネットワーク・5xx・429 では同じ id で 3 回まで送り直す（`DbCellWriter`）。403・422 は送り直さず、行を読み直してエラーを出す。
- **読めない行**：`hidden_relations` の列は「アクセスできないページ」の札を 1 つだけ（id・題名・件数は持たない）。関係を書き換えるときは
  読める行の id だけを送る（読めないつながりはサーバが残す）。相手のデータベースを読めない列は候補を出さない。
- **段階**：閲覧だけ（`my_level = view`）のデータベースと行は＋・編集のシート・スイッチを出さず「閲覧のみです。」。スキーマとビューの
  設定はスマホに出さない（§9.2）。行には「子ページを作成」を出さない。
- **同期**：`wiki.rows.changed` は `WikiHub.rowsSignal` を進め、開いているデータベースが 300 ms まとめて読み直す（`schema_version` が
  進んでいればスキーマも）。`wiki.page.updated`（`change: "props"`）は開いている行のフォームを読み直す。再接続でも両方を読み直す。
- **オフライン**：最後に開いたデータベースの行（ビュー・月・スキーマ・関係の題名）を SQLite の meta `wiki:db:last` に置き、読めないとき
  はそれを「オフライン」の帯つきで出す。その行のページのフォームもそこから（読むだけ）。
- **木**：データベースはアイコンが無ければ表の記号。`page:` のリンク・パーマリンク・検索からデータベースや行を開ける（ページと同じ画面で
  種類を見て切り替える）。
- **作らなかったもの**：保存しない並べ替え・絞り込み、iPad の横にスクロールする表（§5.5。今は iPad もカード）、行のゴミ箱、本文（説明）の
  表示（データベースのページでは行だけ）、送れなかったセルの変更の再起動後の再送（ページの本文と違い、失敗したら読み直して知らせる）。
- **テスト**：`WikiDatabaseTests.swift`（カードの列と空の値、型ごとの文字、予定の一覧（月をまたぐ・逆の範囲・時刻のタイムゾーン）、
  月の計算、型ごとの値の形（数・日付のオフセットと夏時間を含む）、op id の再送と 422、行のモデルの即時表示と読み直し、ビューと
  カレンダーの問い合わせ、まとめた読み直し、新しい行の key、オフラインの写し、読めない行、段階、イベント、要求の形）。シミュレータ
  （開発サーバ、android2）で木の表のアイコン、カード、予定の一覧（日をまたぐ行）、行のフォーム（セレクトの保存、関係の候補、日付・数の
  シート）、読めない行の札、閲覧だけのデータベース、行の追加、相手の変更がすぐ出ることを確かめた。

## 20. M124 の Android（データベース、2026-10-07）

§5.5・§5.7・§5.8 のスマホの部分。サーバ（M123）の変更はない。

- **入口**：木ではデータベースに表のアイコン（`PageTitleText` の `kind`）。データベース・行はページと同じ `Route.DocPage` で開き、
  `page:` のリンクとパーマリンクもそのまま開ける。ページの `kind` で中身を切り替える（`ui/DocPage.kt`、`ui/DocDatabase.kt`、規則は `sync/WikiDb.kt`）。
- **データベース**：説明（本文）の下にビューのチップ、行の数、「＋ 新規」（編集・フル）。表のビューは**カードの一覧**（題名と、ビューで見せる列の
  はじめの 3 つ（題名を除く）のうち値のあるもの）。並べ替え・絞り込みはサーバ（`POST …/query` に `view_id`）のまま、100 行ずつ「さらに読み込む」。
  カレンダーのビューは**予定の一覧**（月の切り替え、日ごとの見出し、今日は色付き）。日をまたぐ行はかかる日のすべてに出して下に範囲を書き、
  時刻のある日付は端末のタイムゾーンの日に置く。サーバには月の前後 1 日まで `range` で聞く。日付のプロパティはビューの `date_prop_id`、
  無ければはじめの日付。カレンダーで作る行は、その月なら今日、他の月なら 1 日の日付を持つ。引っぱって更新。
- **行**：題名の下にプロパティのフォーム、その下に本文（ページと同じ編集）。型ごとの入力：テキスト・数（`50%` は 0.5、`¥1,200` は 1200）・URL
  （http / https だけ）はダイアログ、セレクトは選ぶと保存、マルチセレクトと人はチェックの一覧、日付は開始・終了（切り替え）・時刻（切り替え、
  端末のオフセットの ISO 8601）、チェックは押すだけ、関係は今の行（× で外す）と候補（`…/candidates?q=`、読める行だけ）の検索。作成日時などは
  読むだけ。保存はマスごとに `PATCH /wiki/rows/{id}/props {set, client_op_id}`：すぐ画面に出し、ネットワークの失敗は同じ `client_op_id` で
  送り直し（`CanvasRequests.sameKey`）、断られたらそのマスだけ戻してエラーを出す。読めない行へのつながりは「アクセスできないページ」の
  チップ 1 つ（id・題名・数は出さない。関係の編集でも外せず、サーバが残す）。一方向の関係で指している行は「（データベース）の（プロパティ）」。
  閲覧（view）の人はフォームを読むだけ（「＋ 新規」も出さない）。スキーマ・ビューの編集はしない。
- **同期**：`wiki.rows.changed` は開いているデータベースを 300 ms まとめて読み直す。`wiki.page.updated`（`change: "props"`）は開いている行の
  プロパティを読み直す。再接続でも両方を読み直す（`WikiHub.rowsSignal` / `propsSignal` / `reconnects`）。木に無い行の題名はバーにも出す。
- **オフライン**：最後に開いたデータベース（スキーマ・ビュー・今のビューの行 500 まで）を Room の `meta`（`wiki:db`）に置き、開いた直後と
  読めないときに出す（「この端末の写し」の帯）。行の本文はページと同じ 20 件の写し。
- **タブレット**：840 dp 以上ではカードの一覧の右に選んだ行を開く（2 ペイン）。エミュレータでは確かめていない。
- **作らなかったもの**：スキーマ・ビューの編集（§5.5）、画面だけの並べ替え・絞り込み、行のゴミ箱と履歴、選択肢の作成（パソコンで）。
- **テスト**：`WikiDbTest`（カードの列と文字・型ごとの表示、予定の一覧の日をまたぐ範囲と月の端・終わりが前の値、タイムゾーンごとの日（東京 /
  ニューヨーク）、型ごとの値の形と日付・時刻の送り方、読めない関係のチップ、段階の規則、閲覧の行は送らない、ネットワークの失敗の再送が同じ
  op id・断られたマスが戻る、表のページ送りとオフラインの写し・再起動、カレンダーの範囲と新しい行の日付・作成の再送）。
  エミュレータ（ChikuwaChat_Pixel_9、android1）で木のアイコン・カードと並び・予定の一覧（範囲・時刻）・行のフォーム（セレクト・チェック・関係の
  候補・日付と時刻）・android2 の変更（題名・行の追加）がその場で出ること・読めない関係のチップと閲覧だけのデータベース・オフラインの写し・
  「＋ 新規」を確かめた。

## 21. M125 の実装（Notion からの取り込み、2026-10-07）

§6 のとおり。サーバの管理者のコマンドだけで、API・端末・移行は変えていない（`wiki_page_revisions.kind = 'import'` は M120 から
ある値）。

### 21.1 作ったもの

- **`app/modules/importer/notion_export.py`**（データベースを使わない純粋な部分）：zip（zip の中の zip、名前の文字コード、NFC）と
  展開したフォルダの読み込み、木の組み立て（フォルダの持ち主：`<題名>` と `<題名> <4>-<4>`、分け合うフォルダはリンクと CSV の
  題名で振り分け、行・行の下のページの持ち上げ、子の並び）、CSV と行のページの照合（題名、重なれば値）、行のページの
  `列名: 値` の行、日付（日本語・英語・数字の形、時刻・AM/PM・タイムゾーン・範囲）・関係のセルの読み取り、型の推測（§6.3）、
  Markdown の書き換え（コードを避けて `<aside>`・`<details>`・HTML・リンク・`notion.so` の URL・メンション）、長い本文の分割。
- **`app/modules/importer/notion_import.py`**：計画（`import_refs` の対応、今の状態：新しい / 同じ / 上書き / 編集された /
  ゴミ箱 / 消えた）→ スキーマ（双方向の関係の組、再実行では名前と型で今のプロパティに合わせる）とビュー → 値 → 書き込み
  （100 ページごとのトランザクション、木のロック、実効の権限の計算し直し、添付の検査と BlobStore、`wiki.changed`）→ 最後に
  リンク（`wiki_links`）と関係（`wiki_relations`）、`wiki.rows.changed`、監査ログ `wiki.imported`。
- **CLI**：`python -m app.cli import-notion EXPORT --actor ADMIN [--parent ID] [--access …] [--user 名前=username]…
  [--user-map FILE]… [--column-types FILE] [--timezone ZONE] [--dry-run]`。報告は件数・データベースごとの列と型・書き換えた
  ブロック・編集されたので触らなかったページ・つながらないリンク・取れないファイル・警告。進み具合は標準エラー。

### 21.2 設計からの違い（理由）

- **場所**：§11.3 の `wiki/importer_notion.py` ではなく `importer/notion_*.py`（Slack・Mattermost の取り込みと `import_refs`・
  `active_admin` と同じ所。`importer → wiki` の向きで、`wiki` は取り込みを知らない）。
- **書き込みはサービスの関数を通さず**、ページ・版・行・スキーマを直接書く（`wiki.service.create` は 1 ページごとにコミットし、
  メンションを通知し、版の種類が `create`）。権限・ロック・実効の権限・イベントは同じ部品（`access.lock_tree`・
  `recompute_subtree`・`repo.replace_own_grants`・`events.*`）を使う。テストで `wiki-acl --verify` と同じ確かめをする。
- **フォルダに id が無い**・**行と CSV は題名で結ぶ**・**関係は推測の最初**（§6.1・§6.3。関係のセルは題名とリンクの並びなので、
  ほかの型より先に見ないとテキストやマルチセレクトになる）。§5.7 の「関係の列を関係として作る」をここで入れた。
- **空の列**：値が無いと型が分からない。名前が日付らしいもの（「日付」「Date」「期限」など）は `date` にした（カレンダーに使えるように）。
- **「変わっていない」の判定**：`head` が取り込みの版で、それより新しい版（side を除く。プロパティの変更は `props` の版）が無く、
  題名も同じ。移動・共有の変更は数えない（取り込んだ後に整理しても、再実行で中身は直る）。
- **計画と書き込みの間の保存**（REVIEW-v0.1.48 #8）：計画の時点のページの状態（`version`・`head`・最新の版・題名・値・テンプレートか・
  ゴミ箱か）を覚え、書き込むバッチの中で行をロック（`FOR UPDATE`、コミットまで）してから比べる。違えば（計画の後に誰かが本文・
  題名・セルを変えた、ゴミ箱に入れた、消した。この間だけは移動・共有の変更も数える）上書きせず「編集された」として報告し、その
  ページのファイル・リンク・関係も書かない。ゴミ箱・削除は警告に出し、その下の新しいページも作らない。バッチのコミットの後、
  最後のリンクと関係の書き込みの前に変わったページも同じように比べ、リンクと関係を書かない（本人の保存が書いたものを残す）。
  データベースのレコードは行より先にロックする（セルの保存と同じ順で、デッドロックを避ける）。
- **テンプレート**：CSV に無い行のページも行にした（消すのは Taylis で簡単、黙って落とすと戻せない）。数は報告に出す。
- **リンクされていないファイル**：ページのフォルダにあって本文からリンクされていないファイルは、そのページの末尾にファイルの
  リンクとして足す（§6.2 には無かった。落とさないため）。

### 21.3 実際の書き出しでの結果（2026-10-07、使い捨てのデータベースとオブジェクトストア）

開発機の Docker の PostgreSQL に別のデータベースを作り、別の versitygw（Docker のボリューム）に、実際の書き出し（zip のまま）を
取り込んだ。内容はここに書かない（数だけ）。

| 項目 | 結果 |
| --- | --- |
| 試し読み | 約 0.7 秒。書き込みなし |
| 本番 | 約 3.5 秒（M5 Max、ローカルの versitygw） |
| ページ / データベース / 行 | 42 / 10 / 374（CSV に無い行のページ 4、ページの無い CSV の行 0） |
| 添付 | 99 個、約 87 MB（PNG 66、PDF 26（複数のページからリンクされた同じ PDF はページごとの添付）、HEIC 2、Office 3、ほか 2）。サムネイル 66。取れなかったもの 0 |
| プロパティの型（題名を除く 43） | select 17、text 9、date 7（空の列を名前から 1）、url 4、number 3、multi_select 2、checkbox 1。person は 0（取り込み先にユーザーがいなかったため。本番では表示名か `--user` で一致すれば person になる）。relation は 0（書き出しに関係の列が無かった） |
| カレンダーのビュー | 7（日付のあるデータベースすべて） |
| ページ間のリンク | `wiki_links` 65。つながらないリンク 0 |
| 書き換えたブロック | コールアウト → 引用 132。トグルは箇条書きで書き出されていた。HTML のタグ 0 |
| 警告 | 1（行の下のサブページを上のページへ） |
| 再実行 | すべて「同じ」、版・添付・行は増えない（取り込み後に変換を直したときは、変わったページだけ `import` の版で上書きされた） |
| 権限 | `wiki-acl --verify` で違い 0 |

### 21.4 テスト

`tests/test_notion_import.py`（31）：名前の文字コード（UTF-8 の印なし・Shift-JIS）、zip の中の zip と添付の zip、フォルダ（短い id の
フォルダ・データベースとページが分け合うフォルダ）、行の照合（題名の重なり・無題・テンプレート）、日付の形（日本語・英語・数字・
時刻・タイムゾーン・範囲）、関係のセル、型の推測の順、Markdown の書き換え（コードの中は触らない）、`--column-types`、試し読み
（型の一覧・何も書かない）、本番（木・リンク・メンション・コールアウト・トグル・HTML・ファイルとサムネイル・HEIC はファイル・
リンクされていないファイル・数式・型ごとの値・ビューの列・カレンダー・双方向の関係と API での逆側・版の種類と作者・実効の権限）、
共有の既定（全員が編集・`private` で他の人に木・ページ・添付・検索のどこにも出ない・`--parent` で受け継ぐ・`--access` の指定・
編集できない親は断る）、再実行（何も増えない・変わっていないページの上書き・編集されたページと行は触らず報告・新しいページと列）、
長い本文の分割と行の下のページ、大きい / 空のファイル、不正な入力、CLI の引数。

## 22. Notion の使い心地に近づける（2026-10-08 の設計と決定、M144〜M153）

利用者（研究室の教員）の要望（2026-10-08）：

> ドキュメント、できるだけ Notion ライクな使い心地にできないかな？ 自分でデータベース作ったりビュー追加したり。
> Notion（Word）風に、プレビューの見た目のまま編集ができると嬉しくもある。テンプレート機能も欲しい。

同じ日に推奨どおりに決め（§22.8）、さらに「できれば今後、スマホでも見た目のまま編集できるようになってほしい（Notion のように）」
という希望が足された。§13.2 Q6（見たまま編集は要らない）と §1.2 の「入れないもの」の一部（見たまま編集・ボード・ギャラリー・
インラインのデータベース・テンプレートの画面）を、この節で見直す。

### 22.1 結論

- **データベースとビューは「もう作れる」が、作れる人が狭すぎた。** スキーマとビューの変更はフルアクセスだけで、子ページは親から
  受け継ぐだけなので、共有のページの下に編集者が作ったデータベースは、作った本人も列を足せなかった。**最初にここを直す**
  （§22.2、M144、実装済み §23）。
- **テンプレートは「ページそのもの」**（`wiki_pages.is_template`）。ページのテンプレート（誰でも作れる）、データベースの行の
  テンプレート（「＋ 新規 ▾」と既定のテンプレート）、変数、ページの複製。取り込みの「CSV に無い行のページ」は行のテンプレートにする
  （§22.3、M145〜M146）。
- **ビューの種類を足す**：ボード・リスト・ギャラリー・表の「まとめる（group by）」（§22.4、M147〜M148。M147 は実装済み §25）。
- **本文の方言にコールアウト・トグル・データベースの埋め込みを足す**（`::: callout 💡 …`・`::: toggle 見出し …`、§22.5、M149）。
- **見たまま編集は Markdown を保存の形のまま、TipTap のページエディタで往復させる**。開いて閉じただけで本文が 1 バイトも変わらない
  ことを不変条件にする。Desktop / Web が既定で見たまま、人ごとに Markdown へ切り替えられる（§22.6、M150〜M151）。
- **スマホは M145〜M151 の間は Markdown の編集のまま**（新しいブロックの描画・テンプレートの選択・行の値の編集は入れる）。
  そのあと **M153 でスマホにも見たまま編集を入れる**：アプリに同梱した同じ TipTap のエディタを、編集のときだけ WKWebView /
  Android WebView で出す（読む画面はネイティブのまま）。往復の正しさを 1 つの実装とコーパスのテストで守るため（§22.7）。
- マイルストーンは **M144〜M153**（§22.9）。順番：権限 → テンプレート → ビュー → 方言 → 見たまま編集（Desktop / Web）→ スマホの見たまま編集。

### 22.2 権限：データベースを編集者が育てる（M144）

| 操作 | M144 より前 | M144 から |
| --- | --- | --- |
| 行の追加・値・題名・本文・行のゴミ箱 | 編集 | 編集（変わらない） |
| プロパティの追加（一方向の関係を含む）・名前・並べ替え | フル | **編集** |
| 選択肢の追加・名前・色、数の形（同じ型のままの `retype` も） | フル | **編集** |
| ビューの作成・変更・削除（最後の 1 つは 409 `wiki_last_view` のまま） | フル | **編集** |
| プロパティの削除・**選択肢の削除**・型の変更 | フル | フル（値が消える・変わる。`wiki_props_legacy` に 30 日残るが戻す画面は無い） |
| 双方向の関係の作成（このデータベースと相手のフル）・削除 | フル | フル（相手のデータベースのスキーマも変わる） |
| 共有・移動・データベースのゴミ箱 | フル | フル（変わらない） |

- 403 のコードは今までと同じ（閲覧の人は `page_edit_restricted`、編集の人がフルの操作をすると `page_manage_restricted`）。
  新しいエラーコードは無い。1 回の `PATCH …/schema` の中にフルの操作が 1 つでもあれば、その要求は全部断る（途中まで書かない）。
- **データベースを作った人にフル**：共有のページの下で `kind = database` のページを作ると、作った人の `user: full` を自前の項目と
  して足す（受け継ぎは保つ。絞らないので実効の表の規則は変わらない）。上から既にフルの人には足さない（共有の画面に同じ人が
  2 回並ばないように）。最上位のデータベースは今までどおり作った人の `full` を持つ。
- **ふつうのページを作った人にはフルを付けない**（下書きの §4.1 の（イ）は「データベース（とページ）」だったが、データベースだけに
  した）。理由：自前の `user` の項目はゲストにも効く（§4.4）ので、学生が卒業してゲストになっても、それまでに作ったページがすべて
  見え続ける。卒業生に黙って見え続けないようにした §4.4 の決定と合わない。データベースは数が少なく、利用者が決めたのも
  「作った人がデータベースのフルを持つ」なので、そこだけにした。
- ビューは全員で共有のもの（Notion と同じ）。「自分だけのビュー」は作らない（画面で変えて保存しないことは今も誰でもできる）。
- **監査**：編集者もスキーマを変えるので、`wiki.schema_changed`（`{ops: [{op, id, type}]}`）・`wiki.view_saved`（`{view_id, type}`）・
  `wiki.view_deleted`（`{view_id}`）を監査ログに残す（誰が列を消したかが分かる）。ページの記録の画面（§7.2）ができたらそこにも出す。
- 端末：Desktop / Web は `my_level` から「形を変えられる（編集）」と「消せる・型を変えられる（フル）」を分けて出す（§23.2）。
  ゲストには今までどおりスキーマとビューの操作を出さない（サーバはゲストを区別しない。値の編集は今までどおり）。
  iOS / Android はスキーマとビューを見るだけで、書き込みの経路を持たないので変えない（API の形も変えていない）。

### 22.3 テンプレート（M145 サーバ・Desktop / Web、M146 スマホ）

| 案 | 中身 | 評価 |
| --- | --- | --- |
| （ア）今の `canvas_templates`（管理者が管理画面で作る Markdown の文字列） | API はある（`template_key`） | 管理者しか作れない。画像・プロパティを持てない |
| （イ）**テンプレートはページそのもの**（`wiki_pages.is_template boolean`） ★決定 | テンプレートの編集はふつうのページの編集（エディタ・画像・履歴・権限がそのまま）。行のテンプレートはデータベースの中の `is_template` の行（Notion と同じ形） | 新しいエディタ・表が要らない。見える人の決め方もページの共有と同じ |
| （ウ）新しい表 `wiki_templates` に写しを持つ | — | 本文・画像・権限を二重に持つ |

- **ページのテンプレート**：誰でも作れる（ゲストを除く）。`is_template = true` のページは木・検索・AI・バックリンクに出さず、
  サイドバーの「ドキュメント」の下（ゴミ箱の上）の「テンプレート」に並べる。最上位に置き、共有の既定は作った人の `full` +
  「ワークスペースの全員：閲覧」（「自分だけ」も選べる）。作る：ページの ⋯「テンプレートとして保存」（写しを作る。元は変えない）と
  「＋ 新しいテンプレート」。使う：木の ＋ / 子ページの作成の画面のギャラリー（白紙・組み込み（`canvas_templates`）・みんなのテンプレート）、
  空のページの「テンプレートから始める」。写すもの：題名・アイコン・本文（変数を展開）・画像とファイル（BlobStore の中で複製、
  S3 の CopyObject）。テンプレートの子ページは写さない（後で「部分木を複製」と一緒に）。
- **行のテンプレート**：データベースの中の `is_template = true` の行。問い合わせ・件数・カレンダー・CSV・関係の候補・検索に出さない。
  「＋ 新規」の横の ▾ に並び、既定のテンプレート（`wiki_databases.default_template_id`）を 1 つ選べる。既定があれば「＋ 新規」・カレンダーの
  日の ＋・ボードの列の ＋ はそれから作る（ボード・カレンダーの値は上書き）。プロパティに動的な値（日付の「今日」`{"start": "@today"}`、
  人の「自分」`["@me"]`）を置け、作るときにサーバが展開する。行のテンプレートの作成・変更は**編集**の段階。
- **取り込みとのつなぎ**（決定）：取り込みで行になった「CSV に無い行のページ」（研究室の書き出しでは 4 つ）は**行のテンプレート**にする。
  `notion_import.py` は最初から `is_template` で作り、再実行では、まだ編集されていない行ならテンプレートに変えて報告に出す。違えば
  行の ⋯「テンプレートを解除」で戻せる。
- **変数**：今の `canvases/templates.py` の展開（`{{date}}`・`{{week}}`・`{{me}}`・`{{me_name}}`）に `{{time}}`・`{{parent}}` を足す。
  端末が送るタイムゾーン（`tz`）で作成の API の中で展開し、テンプレートの本文は展開しないまま持つ。
- **API（案）**：`POST /wiki/pages` に `template_page_id`（`template_key` と排他。テンプレートの閲覧と作る先の編集が要る）、
  `POST /wiki/databases/{id}/rows` に `template_id`、`POST /wiki/pages/{id}/duplicate {parent_id?, after_id?, as_template?, client_save_id}`
  （「複製」と「テンプレートとして保存」）、`PATCH /wiki/pages/{id} {is_template}`（編集で可）、`GET /wiki/templates`、
  `GET /wiki/databases/{id}` に `templates: [{id, title, icon}]` と `default_template_id`。冪等は `client_save_id`。
- **ページの複製**：テンプレートと同じ写す手順（変数は展開しない）、元の隣に「題名（コピー）」。共有は置いた場所から受け継ぐ（確認の
  画面で見える人を出す）。データベースの複製は後。

### 22.4 ビューの種類（M147 サーバ・Desktop / Web、M148 スマホ）

| 種類 | 設定 | サーバ | Desktop / Web | スマホ |
| --- | --- | --- | --- | --- |
| `table`（今） | ＋ `group_by`（セレクト・マルチ・人・チェック・日付（日 / 週 / 月）） | 問い合わせに `group_by`。グループの順（選択肢の順、空は最後）→ ビューの並べ替え、グループごとの件数 | 見出しの行で折りたたみ | カードの一覧をグループの見出しで区切る |
| `board`（新） | `group_by_prop_id`（セレクト・人・チェック）、カードに出すプロパティ、隠すグループ | 同じ `group_by`。カードの手での並べ替えは行の `position` で、「グループの値 + 位置」を 1 回で書く `POST /wiki/rows/{id}/move {set, before_id \| after_id}` | 列ごとのカード、ドラッグで列と順、列の下の ＋ | グループごとのセクションのカード、カードの ⋯「◯◯へ移す」 |
| `list`（新） | 出すプロパティ | 表と同じ | 1 行ずつ | 今のカード |
| `gallery`（新） | カードの絵（本文の最初の画像 / `files` / カバー / なし）、大きさ | 保存のときに `wiki_pages.preview_image_id` を覚える | 格子のカード | 2 列の格子 |
| `calendar`（今） | — | — | — | — |

- `type` の値を足すだけで、表と API の形は変えない（§5.8 で用意した形）。古いアプリは知らない種類を表として出す（M147 で確かめた：
  iOS・Android とも `type` を文字のまま持ち、カレンダー以外はカードの一覧。§25.4）。
- `status` は型を増やさず、セレクトの表示の違い（「未着手 / 進行中 / 完了」の組）でよい。`files` 型は M147 の任意。数式・ロールアップは入れない。

### 22.5 方言を広げる：コールアウト・トグル・データベースの埋め込み（M149、3 端末）

| ブロック | 書き方（決定） | 理由 |
| --- | --- | --- |
| コールアウト | `::: callout 💡` の行から `:::` の行まで。中はふつうのブロック（見出し・リスト・画像も入る）。アイコンは絵文字かカスタム絵文字で、省略可 | VuePress / Docusaurus の admonition と同じ囲み。コードの囲みと同じ字句解析で 3 端末とも書ける。古いアプリでは文字の行として見える（壊れない） |
| トグル | `::: toggle 見出し` から `:::` まで。中はふつうのブロック。開閉の状態は端末ごと（本文に書かない） | コールアウトと同じ囲みの仲間にして解析を 1 つにする。`<details>` は HTML を方言に入れることになるので採らない |
| データベースの埋め込み | 1 行だけの `![表示名](page:<データベースの id>#view=<ビューの id>)` | 画像の書き方に `page:` を足すだけ。読めない人には「アクセスできないページ」、古い端末にはリンク |

- 囲みの入れ子は 1 段まで（コールアウトの中のトグルは可、その中は不可）。
- 取り込みは `<aside>` を `::: callout` に書き換えるように直す。すでに取り込んだ本文は管理者のコマンド
  `app.cli wiki-rewrite-callouts --dry-run`（head が取り込みの版で、その後に編集されていないページの `> 絵文字` だけを `import` の版で
  書き換える。編集されたページは報告だけ）。
- 検索の本文と AI の資料からは `:::` の行を外す（索引には中身だけ）。`apps/shared/canvas_markdown.json` に共通のケースを足す。
- 埋め込みの描画：Desktop / Web は今の `DatabaseView` を小さく（最大 10 行 +「すべて表示」）、スマホは題名とビューの名前と最初の 5 行の
  カード +「開く」。`/` の「データベース」は「子のデータベースを作って埋め込む」に変える。

### 22.6 見たまま編集：Desktop / Web（M150〜M151）

| 観点 | （a）既製のブロックエディタ（BlockNote・Lexical・Milkdown）で Markdown に書き出す | （b）Markdown のまま、TipTap でページエディタを作り往復させる ★決定 | （c）ブロック JSON を保存の形にする |
| --- | --- | --- | --- |
| 保存・マージ | 書き出しが製品の Markdown で方言とずれ、**開くだけで本文が書き換わる** | 同じ。変換は自前（`richMarkdown.ts` を広げる）。触っていないブロックは元の文字列のまま | 行のマージ（`merge3`）が使えず、マージ・版・差分の作り直し |
| スマホ・検索・AI・取り込み | 同じ | 同じ | 作り直し |
| 依存 | 大きい（BlockNote は Mantine など） | ほぼ無い（TipTap は入力欄のリッチ入力で既に使っている） | 中 |
| 方針との整合 | △ | ◎（D24・D27 のまま） | × |

- **部品**：`PageEditor.tsx`（遅延読み込み、TipTap）と `pageMarkdown.ts`（純粋な関数。`richMarkdown.ts` をキャンバスの方言に広げたもの）。
  ノードは方言のブロックと 1 対 1（見出し・段落・リスト（3 段）・チェック・引用・コード・区切り線・画像・表（v1 は描画 + 今の表の編集画面、
  マスの直接編集は M151）・数式（KaTeX で描きクリックで TeX）・メンション / ページのリンク / ファイルのチップ・コールアウト・トグル・
  埋め込み）。方言で読めないものは**生の Markdown のブロック**（文字のまま編集）として残し、消さない。
- **往復の不変条件**（いちばん大事。テストで固定する）：
  1. **開いて閉じただけなら本文は 1 バイトも変わらない。** 読み込むときに各ブロックに元の文字列（`src`）を持たせ、保存のときに
     読み込んだときのままのブロックは `src` を書き戻す。手で編集したブロックだけが正規の形で書き出される。
  2. 正規の形は冪等（`md → doc → md → doc → md` が 2 回目以降変わらない）。
  3. 本番の全本文（取り込みの 42 ページ + 374 行とキャンバス。手元のコピーで実行し、リポジトリには入れない）と `canvas_markdown.json`
     のケースで (1)(2) が 100%。
- **保存とマージ**：入力が止まったときに Markdown に書き出して今の保存の状態機械に渡す（毎打鍵では変換しない）。マージで他の人の変更が
  入った本文が返ってきたら、トップレベルのブロックの `src` を比べて**変わったブロックだけ**差し替え、選択位置を写す。
- **モード**（決定）：**見たままを既定**、人ごとに Markdown に切り替えられる（`users.docs_editor_mode`：`wysiwyg` \| `markdown`、入力欄の
  `composer_mode` と同じ考え方。設定とページの見出しの両方から）。Markdown のモードは今の 2 列（エディタ + プレビュー）のまま残す
  （往復できない書き方の逃げ道、Markdown に慣れた人のため）。最初の段では「閲覧 / 編集」の切り替えを残す。
- M150：ノード・往復のテスト・`/` メニュー（どこでも、ブロックの種類の変更）・`[[`・`@`・Markdown の打ち方の変換（`# `・`- `）・画像の
  貼り付け・マージの差し替え・モードの切り替え。M151：ブロックのハンドル（⋮⋮）とドラッグ、⌘⇧↑↓、＋ でブロック、HTML の貼り付け
  （Notion・Word・Google ドキュメント → 方言）、表のマスの直接編集、⌘K のページ。

### 22.7 スマホ（iOS / Android）：M145〜M151 は Markdown、M153 で見たまま編集

**M145〜M151 の間**（今の形を保つ）：

| 機能 | スマホ |
| --- | --- |
| すべてのページ・データベースを読む（コールアウト・トグル・埋め込みを含む） | ○（M149 で描画を足す） |
| 本文の編集 | セクション / 全体の Markdown 編集（今どおり）。キーボードの上のツールバーに「チェック・見出し・コールアウト・トグル」を足す |
| テンプレートから作る（ページ・行）、ページの複製 | ○（M146） |
| 行の追加・値の変更 | ○（今どおり） |
| ボード・ギャラリー・リスト・まとめる | 見る（§22.4 の形）、カードの ⋯ で値を変える（M148） |
| プロパティ・ビューの作成と変更、共有・移動 | 見るだけ（今どおり） |

**M153：スマホの見たまま編集**（利用者の希望 2026-10-08「できれば今後、スマホでも見た目のまま編集できるようになってほしい（Notion のように）」）。
2026-10-08 の下書きの「スマホは見たまま編集をしない・WebView のエディタは方針に合わない」は、この希望を受けて見直した。

| 観点 | （A）端末ごとのネイティブのエディタ（iOS：TextKit 2 の `UITextView` に属性付きのブロックのモデル、Android：Compose の `BasicTextField` と span（または `AndroidView` の `EditText` + `Spannable`）） | （B）**同じ TipTap のエディタをアプリに同梱し、編集のときだけ WKWebView / Android WebView で出す** ★推奨 |
| --- | --- | --- |
| 往復の正しさ（§22.6 の不変条件） | 方言 ↔ 文書の変換と `src` の書き戻しを Swift と Kotlin でもう 2 つ作る。3 つの実装がずれると、開いただけで本文が書き換わる事故が端末ごとに起きうる。コーパスのテストも 3 回 | **変換は 1 つ**（`pageMarkdown.ts`）。同じコーパスのテストがそのまま守る。スマホに送るのは同じビルドの成果物 |
| ブロック（表・数式・画像・コールアウト・トグル・埋め込み） | TextKit 2 は `NSTextElement` / レイアウトの断片で作れるが、表・入れ子・ブロックをまたぐ選択は自前。Compose の `BasicTextField`（`TextFieldState`）は入力中の span の扱いが限られ、ブロックごとの欄に分けると欄をまたぐ選択・削除・IME の移動が難しい | Desktop / Web と同じノード（M150〜M151 の機能がそのまま出る） |
| 日本語の IME | 属性付きの編集と未確定の文字（`markedText`・composing region）の組み合わせは両 OS とも落とし穴が多く、自前で詰める | ブラウザのエンジンと ProseMirror の IME 対応の上（入力欄のリッチ入力で実績）。Android の Gboard の変換中の削除などは既知の課題があり、試作で確かめる |
| 費用 | 大（各 OS で 4〜8 週の見込み、以後も方言を足すたびに 3 か所） | 中（ブリッジ・キーボード・同梱の仕組みで各 OS 1.5〜3 週。方言の追加はエディタ 1 か所） |
| ネイティブらしさ | ◎ | ○（読む画面・一覧・ナビゲーション・保存の状態はネイティブのまま。編集中の本文だけ Web） |
| 依存 | なし | なし（WKWebView と Android WebView は OS の標準。Android の資産の読み込みとメッセージは Jetpack の `androidx.webkit`） |

**推奨は（B）。** 理由：

1. **往復の正しさを 1 か所で守れる。** 見たまま編集でいちばん怖いのは「開いただけで本文が黙って変わる」ことで、変換を 3 つ書くとその
   危険が 3 倍になる。（B）なら §22.6 の不変条件とコーパスのテストが、そのままスマホにも効く。
2. ブロック（表・数式・コールアウト・埋め込み）と `/` メニュー・`[[`・`@` が Desktop / Web と同じに動き、方言を足すときの作業が 1 か所。
3. 費用が数分の 1。浮いた分をキーボード・IME・オフラインの作り込みに回せる。

**CLAUDE.md の方針との関係**：「標準のプラットフォームの API を優先」は守る（WKWebView / WebView は標準）。アプリを Web の包み紙に
するのではなく、**読む画面（`CanvasBodyView`・`BodyTokenizer`）・木・一覧・保存の状態機械・保存待ち・オフラインはネイティブのまま**に
し、編集中の本文の欄だけを Web で出す。ARCHITECTURE.md に判断として残す（M153 の実装と同時）。

**（B）の作り**：

- **同梱**：Desktop の Vite に別の入口（`mobile-editor.html`、`PageEditor` だけ）を作り、成果物を `apps/shared/mobile-editor/`（生成物。
  `npm run build:mobile-editor` で作り、CI でハッシュを照合）に書き出して、iOS のバンドルと Android の `assets` に入れる。**ネットから
  読み込まない**（オフラインで編集でき、版がアプリと必ず揃う）。iOS は `WKURLSchemeHandler`（`taylis-editor://`）、Android は
  `WebViewAssetLoader`（`https://appassets.androidplatform.net/`）で配る。
- **安全**：CSP は `default-src 'self'; connect-src 'none'`（エディタは自分で通信しない）、ほかのページへの移動はすべて止め、リンクは
  ネイティブに渡して開く。**アクセストークンを JS に渡さない**。画像は同じスキームの `/attachment/<id>` をネイティブが認証付きで取って
  返す。
- **ブリッジ**（設計時の下書き。実装した形は §30.3 が正：メッセージの名前は `replace`・`insertImage`・`providePeople` / `providePages` / `provideEmoji`・`needPeople` / `needPages` に、例は `apps/shared/mobile-editor/bridge_messages.json` に。両 OS と JS のテストで同じケースを読む）：
  - ネイティブ → エディタ：`load {body, readOnly, locale, theme}`、`replaceBlocks {body}`（マージの後。変わったブロックだけ差し替え）、
    `insert {markdown}`（写真・ファイル・メンション）、`command {name}`（ツールバーの太字・チェック・見出しなど）、`candidates {kind, items}`。
  - エディタ → ネイティブ：`ready`、`changed {body}`（入力が止まったとき。保存はネイティブの `CanvasSaver` が今と同じ状態機械・
    保存待ち・オフラインの再送で行う）、`query {kind: mention | page, q}`（候補はネイティブが API で取って返す）、`pickImage`、
    `openLink {url}`、`selection {marks, block}`（ツールバーの状態）、`height`。
- **キーボード**：ツールバーはネイティブ（iOS はキーボードの上の欄、Android は IME のインセット（`WindowInsets.ime`）の上）で、押すと
  `command` を送る。WKWebView の既定の入力の補助バーは隠す。選択位置が見えるように、エディタはキーボードの高さ（`visualViewport`）に
  合わせてスクロールする。
- **速さ**：WebView は画面を開いたときに 1 つ温めておき、「編集」で中身だけ入れる（初回の表示 300 ms 以内を目標）。
- **モード**：Desktop と同じ人ごとの `docs_editor_mode`。Markdown を選んだ人・WebView が使えないとき・エディタが読めない書き方を
  含むページで本人が選んだときは、今のセクション / 全体の Markdown 編集。セクション編集は見たままでは「全体を開いて、その見出しへ
  スクロール」にする。

**M153 の段階**：

| 段階 | 中身 | 判定 |
| --- | --- | --- |
| M153a 試作 | iOS と Android で同梱のエディタを出す最小の試作。日本語の IME（かな漢字・ライブ変換・Gboard・ATOK）、選択のハンドル、キーボードの上のツールバー、10 万字のページ、初回の表示時間、画像の挿入 | 端末ごとに「Markdown の編集より明らかに良い・壊れない」を利用者と確かめる。**満たさない OS は Markdown のまま**（例：Android の WebView の IME が基準に届かなければ iOS だけ先に出す） |
| M153b iOS（**実装済み 2026-12-03、§30.6**：見たまま編集を既定に） | ブリッジ・保存・マージの差し替え・オフライン・写真・メンション・`[[`・ツールバー・設定 | XCTest（ブリッジの形、保存の要求、マージ後の差し替え）、シミュレータと実機で IME |
| M153c Android | 同じ | 単体テストとエミュレータ（ChikuwaChat_Pixel_9）・実機で IME。**実装済み（2026-12-03、§30.7）：見たままが既定** |

### 22.8 利用者の決定（2026-10-08）

利用者は §22 の推奨をすべてそのまま決めた。

| # | 質問 | 決定 |
| --- | --- | --- |
| R1 | 見たまま編集を既定にするか | **見たままを既定**、人ごとに Markdown へ切り替えられる |
| R2 | データベースの列・ビューを変えられる人 | **編集できる人**が追加・名前・並び・選択肢の追加とビューの作成・変更・削除。プロパティの削除・型の変更・双方向の関係はフル。**データベースを作った人はフル**（§22.2） |
| R3 | テンプレートの持ち方 | **ページそのもの、誰でも作れる**（共有で見える人を決める）。組み込み（`canvas_templates`）も並べる |
| R4 | コールアウト・トグルの書き方 | **`::: callout 💡 …` / `::: toggle 見出し …`** |
| R5 | 順番 | **権限 → テンプレート → ビュー → 方言 → 見たまま編集** |
| R6 | 取り込みの「CSV に無い行のページ」 | **行のテンプレートにする** |
| R7 | スマホの見たまま編集 | M145〜M151 の間は Markdown の編集のまま。**後で入れてほしい**（「できれば今後、スマホでも見た目のまま編集できるようになってほしい（Notion のように）」）→ M153（§22.7） |

### 22.9 マイルストーン（M144〜M153）

| # | 名前 | サーバ | Desktop / Web | iOS / Android | 大きさ |
| --- | --- | --- | --- | --- | --- |
| M144 | データベースを編集者が育てる（**実装済み 2026-10-08、§23**） | §22.2：壊さない変更とビューを編集に、データベースを作った人にフル、監査 | 操作ごとの権限でボタンを出す（`canShape` / `canDestroy`）、表の見出しの右端に ＋ | 変更なし | 小 |
| M145 | テンプレートと複製（サーバ・Desktop / Web）（**実装済み 2026-10-08、§24**） | `is_template`（移行）、`template_page_id`・`template_id`・`duplicate`・`GET /wiki/templates`・`default_template_id`、変数、動的な値、添付の複製、テンプレートを木・検索・AI・問い合わせ・CSV・候補から外す、取り込みの「CSV に無い行」をテンプレートに | ギャラリー、サイドバーの「テンプレート」、「テンプレートとして保存」「複製」、「＋ 新規 ▾」・既定・編集の帯、行の「テンプレートにする」 | — | 中（4〜6 日） |
| M146 | テンプレートと複製（スマホ） | — | — | 作成のシートでテンプレートを選ぶ、行の ＋ の ▾、⋯「複製」 | 小 |
| M147 | ビューの種類（サーバ・Desktop / Web）（**実装済み 2026-10-08、§25**） | `board`・`list`・`gallery`、`group_by`、`POST /wiki/rows/{id}/move`、`preview_image_id`（任意で `files`） | ボード（ドラッグ）、リスト、ギャラリー、表のまとめる | — | 中（4〜6 日） |
| M148 | ビューの種類（スマホ） | — | — | グループの見出しのカード、2 列のギャラリー、リスト、まとめる。知らない種類は表 | 小〜中 |
| M149 | 方言：コールアウト・トグル・データベースの埋め込み（**実装済み 2026-10-08、§26**） | 検索・AI の本文から `:::` を外す、取り込みの `<aside>`、`wiki-rewrite-callouts`、`canvas_markdown.json` | 描画、Markdown のエディタの `/` に 3 つ、埋め込みの表 | 描画（トグルの開閉は端末ごと）、ツールバー | 中（3 端末で 4〜6 日） |
| M150 | 見たまま編集・第 1 段（Desktop / Web）（**実装済み 2026-10-08、§27**） | `users.docs_editor_mode` | `PageEditor.tsx`・`pageMarkdown.ts`、往復の不変条件とコーパスのテスト、`/`・`[[`・`@`、打ち方の変換、画像、マージの差し替え、モードの切り替え（既定は見たまま） | — | 大（1.5〜2 週） |
| M151 | 見たまま編集・第 2 段（Desktop / Web）（**実装済み 2026-10-08、§28**） | — | ブロックのハンドルとドラッグ、⌘⇧↑↓、＋ でブロック、HTML の貼り付け、表のマスの直接編集、⌘K のページ | — | 中 |
| M152 | 仕上げ（任意） | カバー画像、データベースの複製 | カバー、日付のメンション、編集中の表示（presence） | カバーの描画 | 小〜中 |
| M153 | スマホの見たまま編集 | — | 同梱用のエディタの入口（`mobile-editor`）とブリッジの JS、`editor_bridge.json` | §22.7：M153a 試作と判定 → M153b iOS（**実装済み 2026-12-03、§30.6**）→ M153c Android（基準に届かない OS は Markdown のまま） | 中〜大（各 OS 1.5〜3 週） |

完了の条件（どれも）：pytest・サーバの型検査と lint・tsc・vitest・vite build・`cargo check`、iOS の xcodebuild のテスト、Android の Gradle の
ビルドとテスト。M149 は `canvas_markdown.json` の新しいケースが 3 端末で通ること。M150 と M153 は往復のコーパスで 100%（M153 はスマホの
WebView の中の同じ成果物で、ブリッジ越しに同じケースを流す）。

### 22.10 やらないこと

| やらないこと | 理由 |
| --- | --- |
| 本文をブロック JSON で持つ・CRDT（Yjs）にする | マージ・版・検索・AI・スマホ・取り込みを作り直すことになる（D24・D27）。保存とマージの体験で足りないと分かってから |
| BlockNote など既製の Notion 風エディタ | 依存が大きく、Markdown の書き出しが方言とずれて開くたびに本文が書き換わる |
| スマホに端末ごとのネイティブのエディタを作る | 変換が 3 つになり往復の正しさを守れない（§22.7）。WebView で出すのは編集中の本文の欄だけ |
| スマホのエディタをネットから読み込む・トークンを JS に渡す | オフラインで編集でき、版がアプリと揃い、エディタからの漏れが無いように（§22.7） |
| ふつうのページを作った人に自前のフルを付ける | 卒業してゲストになっても見え続ける（§22.2、§4.4） |
| 数式・ロールアップ・タイムライン・チャート・ボタン・自動化 | 3 端末の表示と実装の費用が大きい。具体的な要望が出てから |
| 行ごとの共有 | §1.2 のまま |
| 列のレイアウト・同期ブロック・外部の埋め込み（YouTube など） | 方言とスマホの描画が大きくなる。外部の埋め込みは CSP の扱いも要る |
| 埋め込みごとの独自の絞り込み（リンクされたビューの独自の設定）・「自分だけのビュー」 | データベースにビューを足せば足りる。画面で変えて保存しないことは今もできる |
| 見たまま編集と同時にキャンバスも置き換える | まずドキュメントだけで往復の正しさを確かめる。同じ `PageEditor` を後でキャンバスに使える |

### 22.11 実装と同時に直す docs

WIKI.md（この節と各マイルストーンの実装の節。§1.2・§3.2・§5・§7.3・§7.4 の見直しの記録）、CANVAS.md §4.2（方言のコールアウト・トグル・
埋め込み、M149）、DATA_MODEL.md（`is_template`・`default_template_id`・`preview_image_id`・`cover_attachment_id`・`users.docs_editor_mode`）、
SYNC_PROTOCOL.md（テンプレートの変更、行の移動）、SECURITY.md（テンプレートの見える人、複製で添付の権限が新しいページに移ること、
M153 の WebView の CSP とトークンを渡さないこと）、ARCHITECTURE.md（判断：見たまま編集は Markdown の往復で D24 を変えない、スマホは
同梱のエディタを編集のときだけ WebView で出す）、`apps/shared/canvas_markdown.json`・`editor_bridge.json`、OpenAPI、website の使い方ガイド。

## 23. M144 の実装（データベースを編集者が育てる、2026-10-08）

§22.2 のとおり。移行なし、新しいエラーコードなし。OpenAPI は説明文だけ変わった（`PATCH …/schema`・`PUT / DELETE …/views/{view_id}`）。

### 23.1 サーバ

- `wiki/databases.py`：`change_schema` は**編集**で読み込み、操作ごとに `_needs_full` で確かめる：`delete`、型が変わる `retype`
  （同じ型で数の形だけ変える `retype` は編集）、関係への / 関係からの `retype`、選択肢を外す `update`、`two_way` の関係の `add`。
  どれか 1 つでも足りなければ 403 `page_manage_restricted` で要求全体を断る（トランザクションは書かずに終わる）。一方向の関係の
  `add` は今までどおり相手のデータベースの閲覧が要る。`put_view`・`delete_view` は**編集**。
- 監査ログ：`wiki.schema_changed {ops: [{op, id?, type?}]}`、`wiki.view_saved {view_id, type}`、`wiki.view_deleted {view_id}`（target は
  データベースのページ）。
- `wiki/service.py` の `create`：親の下に `kind = database` を作り、作った人の段階が親でフルより下なら、作った人の `user: full` を
  自前の項目に足して実効の権限を計算し直す（受け継ぎは保つ）。ふつうのページは変えない（§22.2 の理由）。
- 説明文（`db_router.py`・`db_schemas.SchemaChange`）を新しい段階に直した。

### 23.2 Desktop / Web

- `wikiDb.ts` の `databaseRights(my_level, isGuest)` → `{canEdit, canShape, canDestroy}`（編集 / 編集 / フル。ゲストは `canShape`・
  `canDestroy` とも false）。`DbCtx` の `canManage` を `canShape` と `canDestroy` に分けた。
- `canShape`：ビューの ＋・ビューのメニュー（名前・削除）・「ビューを保存」、⋯ と「プロパティ」の棒の「プロパティを追加」と ✎、表の見出しの
  ⋯「プロパティを編集」、**表の見出しの右端の ＋**（新しい）、セレクトのマスでの新しい選択肢。
- `PropertyDialog`：`canDestroy` が無ければ、既存のプロパティの種類の選択を止め、「プロパティを削除」を出さず、保存済みの選択肢の
  「外す」を出さず（新しく足した未保存の選択肢は外せる）、関係の「双方向」を出さない。代わりに「種類の変更・プロパティと選択肢の
  削除・双方向の関係は、フルアクセスの人だけができます。」と出す。
- iOS / Android：スキーマとビューを書く経路が無い（`GET /wiki/databases/{id}` と `query`・行・候補だけ）ので変えていない。API に段階の旗を
  足していない（`my_level` の意味が広がっただけ）。

### 23.3 本番で確かめること（コードの変更は要らない、2026-10-08 の時点で未実施）

研究室の Notion の取り込みは `--actor kano` で実行した。最上位に取り込んだなら根のページに `kano: full`（と `--access` の項目、既定は
`workspace: edit`）が付き、データベースは受け継ぐので、M144 の後は**全員（ゲストを除く）が列とビューを足せ**、削除・型の変更は `kano`
（とフルを持つ人）だけになる。`--parent` の下に取り込んだ場合や、その後に共有を変えた場合は違うので、本番で次を確かめる（読むだけ）：

- 管理 →「ドキュメント」の一覧で、取り込んだデータベースの「見られる人」と「フルアクセスの人なし」の札を見る。
- または本番の PostgreSQL で（`docker compose exec db psql -U <ユーザー> <データベース>`）：

  ```sql
  SELECT p.title, e.principal_type,
         COALESCE(u.username, g.name::text, '(全員)') AS who,
         CASE e.level_rank WHEN 3 THEN 'full' WHEN 2 THEN 'edit' ELSE 'view' END AS level
  FROM import_refs r
  JOIN wiki_pages p ON p.id = r.target_id AND p.kind = 'database' AND p.deleted_at IS NULL
  JOIN wiki_effective_grants e ON e.page_id = p.id
  LEFT JOIN users u ON e.principal_type = 'user' AND u.id = e.principal_id
  LEFT JOIN user_groups g ON e.principal_type = 'group' AND g.id = e.principal_id
  WHERE r.source = 'notion' AND r.kind = 'page'
  ORDER BY p.title, e.level_rank DESC;
  ```

- 教員のアカウント（列を消したり型を変えたりしたい人）にフルが無ければ、フルの人が共有の画面で取り込みの最上位のページに教員を
  `full` で足す（フルの人がいなければ管理者の引き取り、§4.3）。M144 より前に編集者が作ったデータベースには、作った人のフルは
  付いていない（さかのぼって付けない）。必要なら同じく共有の画面で足す。

### 23.4 テスト

サーバ：`tests/test_wiki_db_access.py`（16 の操作 × 閲覧 / 編集 / フルの表：閲覧は 403 `page_edit_restricted`、編集は壊さない操作が通り
フルの操作は 403 `page_manage_restricted` で `schema_version` が変わらない、フルは通る。監査ログの 3 つ。データベースを作った編集者に
自前のフル（受け継ぎは保ち、ほかの人の段階は変わらない）、フルの人のデータベースとふつうのページには何も付かない。毎回
`wiki-acl --verify` と同じ確かめ）、`tests/test_wiki_databases.py` の段階の確かめを新しい規則に直した。pytest 1464。
Desktop：`tests/wikiDb.test.ts`（`databaseRights` の段階とゲスト）、`tests/dbUi.test.tsx`（編集の人にビューの ＋・メニュー・表の見出しの ＋、
閲覧の人とフルのゲストには出ない、編集の人のプロパティの画面（種類を変えられない・削除が無い・保存済みの選択肢を外せない・新しい選択肢は
足して保存できる・双方向が無い・注意の文）、フルの人には全部出る）。vitest 2527。

## 24. M145 の実装（テンプレートと複製：サーバ・Desktop / Web、2026-10-08）

§22.3 のとおり。移行 0108（`wiki_pages.is_template`・`wiki_databases.default_template_id`）。新しいエラーコードは
`wiki_template_invalid`（400）・`wiki_cannot_duplicate`（400）・`wiki_page_not_empty`（409）。新しいイベントは無い。

### 24.1 サーバ

- **テンプレートはページそのもの**（`is_template`、CHECK で `page` と `row` だけ）。ページのテンプレートは最上位の子ページの無い
  ページ（子ページを置けない・ページの下へ移せない：400 `wiki_template_invalid` / `invalid_page_parent`）。木・変更のフィードの
  `pages`（テンプレートになったページは `removed` に出る）・検索（`_page_within`。AI に聞く（M126）も同じ問い合わせを使う予定）・
  `[[` の候補・`in:` の題名・バックリンクから外した。行のテンプレートは問い合わせ・件数・カレンダー・CSV・関係の候補と相手の行
  （`_visibility`：つながりの相手にも出ない）から外した。スキーマの変更（型の変換・削除・選択肢の削除）はテンプレートの値も書き換える。
  テンプレートの本文のメンションは通知しない。
- **`GET /wiki/templates`** → `{pages: [PageItem…]（読めるもの、新しい順）, builtins: [CanvasTemplateOut…]（隠していない組み込み）}`。
- **`POST /wiki/pages`**：`template_page_id`（`template_key` と排他。テンプレートの閲覧が要り、読めない・テンプレートでないものは
  404 `template_not_found`）。題名・アイコン・本文を写し、変数を展開し、本文が参照する元のファイルを複製する（本文を送ったときは
  写さない）。`is_template: true` でテンプレートを作る（最上位だけ、ゲスト不可。`access: workspace` → 全員が閲覧 + 作った人のフル、
  `private` → 自分だけ）。テンプレートからテンプレートを作るときは変数を展開しない。
- **変数**（`canvases/templates.py`）：`{{date}}`・`{{week}}`・`{{me}}`・`{{me_name}}` に `{{time}}`（`HH:MM`、`tz`）と `{{parent}}`
  （置く先の親ページの題名、最上位は空、データベースの行はデータベースの題名）を足した。キャンバスでは `{{time}}`・`{{parent}}` を
  そのまま残す（キャンバスの動きは変えない）。`{{parent}}`（とそれと同じ題名の `{{channel}}`）は、作る人が親を**読めるとき
  だけ**親の題名になる。読めない親（受け継ぎを切った共有で子だけ編集できる場合など）は最上位と同じ空の文字列にし、読めない
  ページの題名を本文・題名・履歴に書かない（REVIEW-v0.1.48 #2。`apply-template` は適用の時点の権限で決める）。
- **`POST /wiki/pages/{id}/apply-template {template_key | template_page_id, tz, client_save_id}`**（§22.3 の「空のページの
  テンプレートから始める」のために足した）：編集の段階で、本文が空のページだけ（409 `wiki_page_not_empty`）。本文（展開・ファイルの
  複製）と、ページに題名・アイコンが無いときだけそれを入れる。`save` の版。
- **行のテンプレート**：`POST /wiki/databases/{id}/rows` に `template_id`（このデータベースの生きている行のテンプレート、違えば 404
  `template_not_found`）・`blank`・`is_template`・`tz`。`template_id` が無く `blank` でも `is_template` でもなければ**既定の
  テンプレートを使う**（古い端末の「＋ 新規」・カレンダーの日の ＋ も既定から作る）。送った `props`・空でない題名・本文が勝つ。
  関係の値はテンプレートのつながりのうち作る人が読めるものを写す。**動的な値**：日付 `{"start": "@today"}`（`"@today"` も可、終わり・
  時刻なし）と人 `["@me", …]` はテンプレートの行にだけ置け（ふつうの行は 422）、作るときに `tz` の今日と作る人に置き換える。
  行の数の上限（5,000）はテンプレートも数える。
- **既定**：`PUT /wiki/databases/{id}/default-template {template_id | null}`（編集）。`GET /wiki/databases/{id}` に
  `templates: [{id, title, icon}]`（古い順）と `default_template_id`（ゴミ箱にあるものは null で返す。完全に消えると FK で null）。
  テンプレートを解除すると既定から外す。テンプレートの変更は `wiki.rows.changed`（`schema_version` は進めない）。
- **`PATCH /wiki/pages/{id} {is_template}`**（編集）：ページ（最上位・子ページなし）と行の両方。データベースは 400。
- **`POST /wiki/pages/{id}/duplicate {parent_id?, before_id?, after_id?, as_template?, title?, access?, client_save_id}`**
  → `{page: PageOut, row: RowWithRefs | null}`。元の閲覧と置く先の編集が要る。`parent_id` を省くと元の隣（同じ親で元のすぐ後。
  その親を編集できなければ 403 `page_edit_restricted`、端末は `parent_id: null` で最上位に置き直せる）。`as_template` を省くと元と
  同じ種類。題名を省くと同じ種類の写しは「〇〇（コピー）」（読み手の言語：`（コピー）` / ` (copy)` / `（副本）`）、種類が変わる
  ときは元の題名。最上位に置くときの共有は `access`、省くと元が自分だけのページなら `private`、ほかは `workspace`。写すもの：題名・
  アイコン・本文（変数は展開しない）・ファイル（複製）、行は値と読める関係（テンプレートの写しをふつうの行にするときは動的な値を
  展開）。写さないもの：子ページ・版・共有の自前の項目。メンションは通知しない。データベースは 400 `wiki_cannot_duplicate`。
- **ファイルの複製**：`BlobStore.copy`（S3 は boto3 の `copy`＝CopyObject、メモリはそのまま）で本体とサムネイル（動画のポスター）を
  写し、新しい添付（`page_id` は新しいページ、`uploader_id` は作る人、`attached`）を作り、本文の `attachment:<id>` を書き換える。
  プレビューは作り直す（`queue_on_upload`）。元のページに付いていない添付（ほかのページ・メッセージ）は写さない。オブジェクトは
  コミットの前に書く（失敗しても参照の無いオブジェクトが残るだけ）。
- **取り込み**：`notion_import.py` は CSV に無い行のページを最初から `is_template` で作り、`import_refs` に `kind = 'template'` を
  残す。再実行では、まだ編集されていない（`same` / `update`）のにテンプレートでない行をテンプレートにし（報告 `row templates: turned`）、
  編集された行は報告だけ（`templates_left`）。`template` の記録があれば二度と変えない（人が「テンプレートを解除」した行は行のまま）。
  変える直前に行をロックし、計画の時点（取り込みと続けて行うときは、この取り込みが書いた時点）から変わっていないかをもう一度
  比べる（§21.2 と同じ状態。REVIEW-v0.1.48 #6）。計画の後に題名・セル・本文の変更、テンプレートにして解除、ゴミ箱への移動が
  あった行は変えずに `templates_left` へ回し（ゴミ箱・削除は載せない）、`import_refs` の `template` も実際に変えた行だけに残す。
  **`python -m app.cli wiki-notion-templates EXPORT --actor ADMIN [--dry-run]`**：同じ書き出しを読み、この手順だけを行う（監査
  `wiki.import_templates`）。何度実行しても同じ。**本番では未実行**（研究室の取り込みの 4 行が対象の見込み。まず `--dry-run`）。

### 24.2 Desktop / Web

- **ギャラリー**（`DocsTemplates.tsx` の `TemplateGallery`）：木の ＋・「子ページを追加」・空の画面のボタンで開く。「白紙のページ」
  （最初に選ばれている。Enter で白紙）・「組み込み」（週報・議事録 …）・「みんなのテンプレート」。空のページの「テンプレートから始める」は
  白紙なしで開き `apply-template`。`/` メニューの「子ページ」はこれまでどおり白紙。
- **サイドバー**：「共有」「プライベート」の下（ゴミ箱の上）に「テンプレート」。＋ で新しいテンプレート（全員が使える、編集で開く）。
  ゲストには ＋ を出さない。`WikiHub.templates` が `GET /wiki/templates` を持ち、`wiki.changed` のたびに読み直す。テンプレートに
  なったページは `upsert` で木から一覧へ移る。
- **ページの ⋯**：「複製」（`DuplicateDialog`：題名、置く先の見える人を親の共有から表示、最上位なら共有 / 自分だけ）、「テンプレートとして
  保存」（ゲスト以外、題名と「全員が使える（閲覧）/ 自分だけ」）、テンプレートでは「このテンプレートでページを作成」「テンプレートを解除」、
  行では「テンプレートにする」。テンプレートのページの上に帯（変数の一覧と操作）、子ページの一覧は出さない。
- **データベース**：「＋ 新規」は既定のテンプレートから（サーバが選ぶ）。横の ▾（`NewRowMenu`）にテンプレートの一覧（押すとその行、
  ✎ で横に開いて編集、☆ で既定の切り替え）・「白紙の行」・「新しいテンプレート」。行のテンプレートは横の画面で帯（「このテンプレートで
  行を作成」「既定にする / 外す」「テンプレートを解除」）と、日付の「今日（行を作る日）」・人の「自分（行を作る人）」を選べるマス。
- i18n：`docs.tpl.*`（ja / en / zh-Hans）。

### 24.3 M146（スマホ）が使うもの

- 作成のシート：`GET /wiki/templates`（`pages` と `builtins`）から選び、`POST /wiki/pages` に `template_page_id` か `template_key` と `tz`。
  空のページは `apply-template`。
- 行の ＋ の ▾：`GET /wiki/databases/{id}` の `templates`・`default_template_id`。`POST …/rows` は何も送らなければ既定から、`template_id`
  か `blank: true`。値の表示で `{"start": "@today"}` を「今日」、`"@me"` を「自分」と出す（テンプレートの行を開いたとき）。
- ⋯「複製」：`POST /wiki/pages/{id}/duplicate {client_save_id}`（題名はサーバが言語に合わせて付ける）。403 `page_edit_restricted` なら
  `parent_id: null` で最上位に。
- ページの `is_template` を見てテンプレートの帯を出す。木（`GET /wiki/tree`・`/changes`）にはテンプレートが来ないので、今のアプリは
  テンプレートを木に出さない（変更なしでも壊れない）。エラー文言は `apps/shared/errors.json` から生成済み（iOS / Android の表も更新済み）。

### 24.4 テスト

サーバ：`tests/test_wiki_templates.py`（12）：ページのテンプレートの作成と見える人（共有・自分だけ・ゲスト不可・閲覧の人は変えられない）、
木・フィード・検索・`[[`・バックリンクに出ない、置き場所の規則（最上位・子ページなし・データベース不可・移動不可・子を置けない・
解除で木に戻る）、テンプレートから作る（変数・`{{unknown}}` は残る・ファイルの複製と読める・メンションは作ったページで通知・
読めない / テンプレートでないものは 404・排他・冪等・組み込み）、`apply-template`（題名とアイコンは無いときだけ・空でなければ 409・
閲覧は 403）、キャンバスの変数は変わらない、行のテンプレート（動的な値・ふつうの行は 422・表 / 件数 / CSV / 候補に出ない・
作る人で展開・送った値が勝つ・既定・`blank`・ほかのデータベースは 404・解除で既定が外れる・「テンプレートにする」）、データベースの
共有に従う（閲覧は 403）、複製（隣・（コピー）・英語・ファイル・子ページなし・通知なし・冪等・テンプレートとして保存・テンプレートを
ページに・自分だけの写しは自分だけ・データベースは 400・置く先を編集できなければ 403 で最上位は可・ゲスト不可）、行の複製（値・関係・
すぐ下・行のテンプレートに・今日の展開・データベースの外は 400）、取り込み（新規でテンプレート・再実行で変えない）と CLI（試し読みは
書かない・編集された行は残す・2 回目は何もしない・解除された行は戻さない・引数）。pytest 1476。
Desktop：`tests/templatesUi.test.tsx`（11）：ギャラリー（3 つの区分・選択・白紙なし・空の案内・作成の要求）、サイドバーの
「テンプレート」とハブの移し替え・読み直し、「テンプレートとして保存」「複製」（見える人・要求）、テンプレートの帯とメニュー、
「新規 ▾」（既定・テンプレートから・白紙・新しいテンプレート・既定の切り替え）、今日 / 自分のマス。vitest 2537。ヘッドレス Chrome
（Vite 1422・CDP 9444・使い捨てのデータベースの自分の uvicorn）でギャラリー・作成・帯・▾・行のテンプレート・複製・
テンプレートから始めるを確かめた。

### 24.5 M146 の Android（2026-10-08）

§24.3 のとおり。本文の編集は Markdown のまま（§22.7）。

- **作成のシート**（`NewPageDialog`）：題名の下に「白紙のページ」（最初に選ばれている）・「組み込み」・「みんなのテンプレート」
  （`GET /wiki/templates`、開くたびに読む。読めなければ白紙だけで作れる）。`template_key` / `template_page_id` と `tz` を送り、題名が
  空なら送らない（テンプレートの題名になる）。空のページ（編集の段階）は「書き始める」の下に「テンプレートから始める」
  （`ApplyTemplateDialog`、白紙なし、`apply-template`。版は保存のループが読み直す）。
- **行の「＋ 新規」**（`NewRowDialog`）：データベースに行のテンプレートがあれば、既定（最初に選ばれている）・ほか・「白紙の行」を選べる。
  既定は何も送らず、ほかは `template_id`、白紙は既定があるときだけ `blank: true`（`WikiTemplates.rowChoice`）。↗ でテンプレートの
  行を開ける。テンプレートの行の値は日付の `@today` を「今日」、人の `@me` を「自分」と出す（`DbCellContext.todayWord` / `meWord`）。
- **⋮「複製」**（データベース以外）：`POST …/duplicate {client_save_id}`（ネットの失敗は同じキーで送り直す）。403
  `page_edit_restricted`（ページだけ）なら「最上位に複製しますか？」で `parent_id: null`。できた写しを開く。
- **帯**：`is_template` のページ / 行の上に §24.2 と同じ文言と「このテンプレートでページを作成」（最上位、ゲストには出さない）/
  「このテンプレートで行を作成」（編集）。「テンプレートとして保存」「テンプレートを解除」・既定の切り替えはパソコンのまま（§24.3 に無い）。
- 文字列は `strings_docs_tpl.xml`（ja / en / zh-Hans）。エラーは生成済みの表（`template_not_found` など）。
- テスト：`WikiTemplatesTest`（13：形の読み取りと古いサーバ、ギャラリー、作成・`apply-template`・複製・行の要求の本文、セッションが
  選択と `tz` を渡す、複製の同じキーと最上位への問い、帯、空のページの条件、行のシートの選択、今日 / 自分、回転で選択が残る）。
  単体テスト 1179・lint は新しい警告なし。エミュレータでは未確認（開発サーバの `:8000` が M145 より前の main のため）。

### 24.6 M146 の iOS（2026-10-08）

§24.3 のとおり。サーバの変更なし。Markdown の編集は今のまま。

- **作成のシート**（`WikiNewPageSheet`）：題名・アイコンの下に `WikiTemplateChoices`（開くたびに `GET /wiki/templates`）。「白紙のページ」
  （最初に選ばれている）・「組み込み」（`builtins`、`hidden` は出さない）・「みんなのテンプレート」（`pages`）。選ぶと `POST /wiki/pages` に
  `template_key` か `template_page_id` と `tz`（端末の IANA のゾーン）。題名・アイコンを空欄にするとテンプレートのものになる。
  選び直すと `client_save_id` を作り直す（同じ選択の再送は同じ key）。
- **テンプレートから始める**：本文が空のページ（種類が `page`、テンプレートでない、編集できる、保存待ちが無い）の「まだ何も書かれて
  いません。」の下にボタン。白紙なしの同じ一覧から選び `apply-template`、答えの後に開いている `CanvasSaver` が読み直す（古い版を
  知っているので 304 にならない）。空でなければ 409 `wiki_page_not_empty` の文言。
- **行の ＋**（`WikiDatabaseScreen`）：テンプレートが無いデータベースは今までどおりのボタン。あれば Menu：「新規（既定の名前）」（何も
  送らない＝サーバが既定を使う）・「テンプレートから」の各テンプレート（`template_id`、既定は ★）・「白紙の行」（`blank: true`）・
  「テンプレートを開く」（行のテンプレートのページを開いて編集）。どれも題名のアラートの後に作る（文言は `WikiDbText.newRowMessage`）。
  カレンダーの日の値は今までどおり送り、テンプレートの値より勝つ。
- **今日 / 自分**：`WikiDb.text` は日付の `{"start": "@today"}`（`"@today"` も）を「今日」、人の `"@me"` を「自分」と出す。行の
  テンプレートを開いたときだけ、日付の編集に「今日（行を作る日）」、人の編集に「自分（行を作る人）」を足した（Desktop のマスと同じ値を書く）。
- **⋯「複製」**：ページと（編集できる）行、ゲストとデータベースには出さない。`POST …/duplicate {client_save_id}`（題名はサーバ）→
  写しを開き「複製しました」。ページで 403 `page_edit_restricted` なら「最上位に複製しますか？」→ 同じ key で `parent_id: null`。
  行の 403 はそのままエラー（行の写しはデータベースの外に置けない）。行の写しは `wiki.rows.changed` と同じ合図で一覧を読み直す。
- **テンプレートの帯**：`is_template`（`WikiPageItem.isTemplate`）で本文の上に帯（`WikiText.templateBanner`：ページ / 行で文言が違う）。
  ページのテンプレートには「このテンプレートでページを作成」（作成のシートを最初からそのテンプレートで開く）。テンプレートでは子ページの
  一覧と「子ページを作成」を出さない。`WikiTree` はテンプレートを持たない（`upsert`・変更のフィードでテンプレートになったページは木から外す）。
- 「テンプレートとして保存」「テンプレートを解除」・既定の切り替えは §24.3 に無いのでスマホには入れていない（パソコンで行う）。
- **テスト**：`WikiTemplateTests.swift`（13）：`GET /wiki/templates` とデータベースの `templates`・`default_template_id` の読み取り
  （古いサーバ・隠した組み込み・消えた既定）、要求の形（テンプレートからの作成・`apply-template`・複製の隣 / 最上位・行の既定 /
  テンプレート / 白紙）、帯と「複製」を出す規則、今日 / 自分の表示、新しい行の文言、木に入らない、ハブ（作成・403 から同じ key で
  最上位・再送で同じ写し・行の 403 はエラー・`apply-template` で本文を読み直す・409）、行の作成の key、ApiClient の経路。
  開発サーバ（:8000）は M145 より前の main なので、画面での確認はしていない。

## 25. M147 の実装（ビューの種類：サーバ・Desktop / Web、2026-10-08）

§22.4 のとおり。**移行なし**（ビューの設定は `wiki_databases.views` の JSON、カードの手での並びは行の `position`、ギャラリーの絵は
問い合わせのときに本文から読む）。新しいエラーコードは `wiki_invalid_move`（400）。`wiki_invalid_view` の文言にグループを足した。
新しいイベントは無い。

### 25.1 ビューの設定（`ViewIn` / `ViewOut`）

| 項目 | 値 | 意味 |
| --- | --- | --- |
| `type` | `table` \| `calendar` \| `board` \| `list` \| `gallery` | 新しい 3 つを足した |
| `group_by` | `{prop_id, date_unit: day \| week \| month \| null, hidden: [グループの鍵], hide_empty}` \| `null` | カレンダー以外のすべての種類で使える。ボードは**セレクト・ユーザー・チェック**だけ（値を書いて動かすため）。表・リスト・ギャラリーはさらにマルチセレクト・日付（作成・更新日時も）・作成者・更新者。`date_unit` は日付だけ（省くと日） |
| `cover` | `body` \| `none` | ギャラリーのカードの絵（本文の最初の画像 / なし） |
| `card_size` | `small` \| `medium` \| `large` | ギャラリーのカードの幅（180 / 240 / 320 px から） |
| `columns` | 今までどおり | **見せるプロパティはすべての種類で `columns`**（ボード・リスト・ギャラリーのカードも、古いスマホのカードもここを読む） |

- **グループの鍵**：セレクト・マルチの選択肢 id、user id、チェックは `"true"` / `"false"`、日付は日 `YYYY-MM-DD`・週は月曜の日付・月
  `YYYY-MM`、値の無い行は `""`（「なし」）。時刻つきの値（作成日時など）は問い合わせの `tz` の日（省くと UTC）。
- **グループの順**：セレクト・マルチは選択肢の順（行が無くても全部出す）、チェックはオフ → オン、人は名前の順（サイドバーと同じ
  日本語の名前順）、日付は古い順。「なし」は最後。`hide_empty` で行の無いグループを外す。
- **検査**（`dbschema.check_group`、400 `wiki_invalid_view`）：無いプロパティ・種類に合わないプロパティ・日付でない `date_unit`・
  カレンダーの `group_by`。プロパティを消すとそのビューの `group_by` は `null`（ボードは「列にするプロパティを選んでください」）。
  型の変更で使えなくなれば `null`、使えるまま型が変われば `hidden` を空にする。選択肢を消すと `hidden` からも外す。
- 権限は M144 のまま：ビューの作成・変更・削除は**編集**。閲覧の人も画面で変えて問い合わせられる（保存はしない）。

### 25.2 問い合わせとカードの移動（すべて `/api/v1`）

| メソッド | パス | 要点 |
| --- | --- | --- |
| POST | `/wiki/databases/{id}/query` | `RowQuery` に `grouped`・`group_by`・`covers`・`tz` を足した。`grouped: true` は `RowQueryOut.groups: [RowGroup {key, count, hidden}]`（すべてのグループ、隠したものも件数つき）と `row_groups`（`rows` と同じ長さの、各行のグループ）。複数の値（マルチ・人）の行はそのグループのすべてに 1 回ずつ。隠したグループの行は返さない（`total` は見せるグループの行の数）。ページ送りもこの並びのまま。`grouped: false` はグループなし。**省いたとき（M147 より前の端末）**は 1 行ずつ、ビューのグループの順に並べ、隠したグループだけの行を外す（重複しない。`groups` は null） |
| POST | `/wiki/rows/{id}/move` | `RowMove {set, before_id \| after_id, client_op_id}`（編集）。`set` は `PATCH …/props` と同じ検査と版（`kind = 'props'`、`client_op_id` で 1 回だけ）、並びは隣の行との間の新しい `position`（1 行だけ書く）。隣がゴミ箱・テンプレート・ほかのデータベースの行なら 400 `wiki_invalid_move`、テンプレートを動かすのも 400。両方 / どちらも無い要求は 422。並べるときはデータベースの行を `FOR UPDATE`（同じすき間に 2 つが落ちても同じ鍵にならない） |

- **カードの並び**は行の `position`（データベースで 1 つ）。並べ替えの無いビュー（表もボードも）はこの順なので、ボードで動かすと表の順も
  変わる（Notion と同じ）。ビューに並べ替えがあるとき、Desktop は列の中の手での並べ替えを止め、値だけ書く。
- **ボードでの値**：セレクトは列の選択肢（「なし」は消す）、チェックは列の状態、人は元の列の人を外して先の列の人を足す（「なし」は消す）。
- **ギャラリーの絵**（`covers: true`）：`RowOut.cover = {attachment_id, thumbnail, width, height}`。本文の最初の
  `![…](attachment:<id>)` が、**その行に付いた**（`attachments.page_id` が行）画像で `attached` のときだけ。PostgreSQL の
  `regexp_match` で返す行の分だけ読む。ほかのページの画像（写して貼ったもの）は出さない（その行のものではないため）。
- 性能（`tests/test_wiki_db_perf.py`、5,000 行、中央値）：ボード（セレクトで 1,000 枚）約 22 ms、週ごとのグループと絵 約 20 ms（目標 50 ms）。

### 25.3 Desktop / Web

- ビューの ＋ に「表・ボード・リスト・ギャラリー・カレンダー」。新しいボードは最初のセレクト（無ければユーザー、チェック）の列で、
  カードには最初の 3 つのプロパティ（列にしたものを除く）。列にできるプロパティが無ければ「ボード」は押せない（理由を出す）。
  新しいリスト・ギャラリーも最初の 3 つ。タブのアイコンは種類ごと。
- **「レイアウト」**（`DbViews.tsx` の `LayoutButton`）：グループ（ボードは「列にするプロパティ」）、日付のまとめ方（日 / 週 / 月）、
  「行のないグループを隠す」、表示するグループ（件数と目のボタン）、ギャラリーのカードの画像と大きさ。「プロパティ」の棒（並び・表示）は
  カレンダー以外のすべての種類に出す。変えたものは画面の下書きで、編集の人が「ビューを保存」。
- **ボード**：列ごとに名前（選択肢の札・人の顔と名前・オン / オフ）・件数・⋯（グループを隠す）・＋（その値で行を作って横に開く）。
  カードは題名と見せるプロパティ（空は省く）。ドラッグで別の列（値）と列の中の位置（並べ替えが無いとき。落とす所に線）。
  **キーボード**：カードの ⋯（Tab で届く、Enter で開く）に「◯◯へ移動」と「上へ」「下へ」。隠した列は右端の「隠したグループ」に
  件数つきで並び、目のボタンで戻す。閲覧の人にはドラッグ・⋯・＋ を出さない。画面はすぐ動かし、答えの後に読み直す。
  幅が足りなければ横にスクロール。
- **リスト**：1 行ずつ、題名と見せるプロパティ。**ギャラリー**：格子のカード、絵は見えたときに読む（`IntersectionObserver`）。
- **グループ**（表・リスト・ギャラリー）：グループごとの見出し（札・件数）を押すと閉じる / 開く（端末だけ、保存しない）。表では見出しの行。
  複数の値の行は各グループに出し、マスの編集はその行で開く。値を変えるとグループが変わりうるので読み直す。
- グループのあるビューは 1,000 行ずつ読む（ボードは列ごとの続きではなく全体の「さらに読み込む」）。研究室の ゼミ（約 200 行）は 1 回。
- i18n：`docs.db.board`・`list`・`gallery`・`layout`・`groupBy`・`unit.*`・`cover.*`・`size.*`・`moveTo`・`cardMenu` など（ja / en / zh-Hans）。

### 25.4 古いスマホと M148（スマホ）が使うもの

- **今のアプリは壊れない**（コードを読んで確かめた）。iOS は `DbView.type` を `String` で持ち（`decodeIfPresent`、知らない鍵は読まない）、
  `isCalendar` 以外はカードの一覧。Android は `DbView.type: String`、`Codec.snake` が `ignoreUnknownKeys`、`type != "calendar"` はカード。
  どちらも `grouped` を送らないので、ボードは「グループの順に 1 行ずつ、隠したグループの行を除いたカード」になる（重複する id が来ないので
  `LazyColumn` / `ForEach` の鍵もぶつからない）。カードのプロパティは `columns` の見せるものの最初の 3 つ（ボード・リスト・ギャラリーも
  `columns` に持つので、パソコンで選んだものが出る）。タブの名前は名前の無いビューで「表」になる（M148 で直す）。
- **M148 で作るもの**：問い合わせに `grouped: true`（と `tz`）を付け、`groups`・`row_groups` でセクションの見出し（名前は選択肢・人・
  チェック・日付から端末で作る、件数）。ボードはグループごとのセクションのカード、カードの ⋯「◯◯へ移動」で
  `POST /wiki/rows/{id}/move {set, client_op_id}`（値は §25.2 の規則、`client_op_id` は再送で同じ）。ギャラリーは `covers: true` と
  2 列の格子（`/attachments/{id}/thumbnail`）。リストは今のカード。名前の無いビューの名前（ボード・リスト・ギャラリー）。
  ビューの設定（`group_by` など）はスマホでは変えない（今どおり読むだけ）。`group_by.hidden` は送り返さないので気にしなくてよい。

### 25.5 設計からの違い（理由）

- §22.4 の `group_by_prop_id`（ボード）と `group_by`（表）は、`group_by {prop_id, date_unit, hidden, hide_empty}` 1 つにした
  （ボードの隠す列と表のグループが同じ形になり、リスト・ギャラリーにもそのまま使える）。
- §22.4 の「保存のときに `wiki_pages.preview_image_id` を覚える」はやめ、問い合わせのときに本文から読む（`covers: true` のときだけ）。
  本文を書く経路（保存・マージ・復元・テンプレート・複製・取り込み）すべてで列を合わせる必要がなく、ずれない。返すページ分の正規表現だけで
  目標の速さに入る。カバー画像（M152）・`files` 型は入れていない（`cover` に値を足せば同じ形で増やせる）。
- グループの開閉は保存しない（Notion は保存するが、共有のビューで人ごとに違うので端末だけにした）。

### 25.6 テスト

サーバ：`tests/test_wiki_db_views.py`（9）：ビューの設定の検査（種類ごとのグループの型・日付の単位・カレンダー・`hidden` の上限・
知らない種類は 422・M147 より前のビューは既定値で読める）、ボードのグループ（選択肢の順・空の列・「なし」・件数・隠す・`hide_empty`・
古い端末の並び・`grouped: false`・絞り込みの後・保存しない `group_by`・ページ送り・ボードのマルチは 400）、表のグループ（マルチは各
グループ・人の名前順・チェック・日 / 週 / 月・作成者・作成日時の `tz`）、純粋な関数（消えた選択肢は「なし」・タイムゾーン）、移動（値と
位置を 1 回で・前 / 後・`client_op_id` の再送で版は 1 つ・「なし」へ・自分の後・不正な値は 422・両方 / どちらも無い要求は 422）、
隣の検査（ほかのデータベース・テンプレート・ゴミ箱・ページ・テンプレートを動かす → 400 `wiki_invalid_move`）、権限（編集はビューを作り
動かせる・閲覧は読めるが 403 `page_edit_restricted`・読めない人は 404）、スキーマの変更の後（選択肢の削除・型の変更・プロパティの削除）、
ギャラリーの絵（最初の画像・ほかの行の画像は出ない・画像でないもの・`covers` が無ければ null）。`tests/test_wiki_db_perf.py` に 2 つ。
pytest 1485。
Desktop：`tests/dbViews.test.tsx`（16）：ボード（問い合わせの形・列と順・「なし」・件数・見せるプロパティ・タブ）、ドラッグで別の列
（値と `before_id`）、列の中（`after_id`）、並べ替えのあるボード（列の中は動かない・別の列は値だけ）、カードの ⋯ をキーボードで（移動・
上へ下へ）、列の ＋ と隠す / 戻す（下書きと問い合わせ）、閲覧の人、プロパティの無いボード、リスト、ギャラリー（`covers`・大きさ・絵を
読む・絵なし）、表のグループ（見出し・重複の行・閉じる）、レイアウトで日付の週にまとめて保存、規則（グループにできる型・ボードの値・
新しい行の値・置く場所・すぐ動かす並び・新しいビュー・差分）。vitest 2553。
ブラウザ（自分の uvicorn 8047 と使い捨てのデータベース、Vite 1422、ヘッドレス Chrome 9444）で、204 行のデータベース（セレクト・人・日付・
マルチ・チェック、16 行に画像）のボード（列・件数・ドラッグで別の列の先頭へ・カードの ⋯ を Enter で開く・レイアウトの表示するグループ）、
リスト、ギャラリー（本文の画像）、表のグループ（マルチで重複・閉じる）、狭い画面のボード（横にスクロール）、ダークのボード・ギャラリー・
グループを確かめた。

### 25.7 M148 の Android（2026-10-08）

§25.4 のとおり。サーバの変更なし。ビューの設定（グループ・隠すグループ・絵・大きさ）は読むだけ。

- **問い合わせ**（`WikiDbViews.queryOptions` / `queryBody`）：カレンダー以外のビューは `grouped: true` と `tz`（端末の IANA のゾーン）、
  ギャラリーは `cover` が `none` でなければ `covers: true`。`group_by` のあるビューは 1,000 行ずつ（無ければ今どおり 100 行）。
  `groups` が空・null（グループの無いビュー、M147 より前のサーバ）や `row_groups` の長さが合わない答えは今までどおりの一覧。
  `RowQuery` は知らない鍵を 422 にするので、M147 より前のサーバには新しいアプリから問い合わせられない（サーバを先に上げる）。
- **セクション**（`WikiDbViews.sections`）：`groups` の順に隠していないグループ（行の無いグループも見出しと「行はありません」）、
  件数は `count`。マルチ・人の行は各グループに出る（LazyColumn の鍵は「グループ + 行」）。見出しの名前（`groupLabel`）は選択肢の名前
  （消えた選択肢・`""` は「なし」）・人の名前・オン / オフ・日付（日・「◯◯ の週」・月）。セレクトは選択肢の色の札。見出しを押すと閉じる /
  開く（`DatabaseSession.collapsed`、ビューごと、端末のメモリだけ）。続きの読み込みは「行 + グループ」で重複を除く。
- **ボード**：グループごとのセクションのカード。編集（M144 の `edit` / `full`）で、列がセレクト・人・チェックのときだけカードの ⋮ に
  ほかの見せるグループへの「「◯◯」へ移動」。`POST /wiki/rows/{id}/move {set, client_op_id}`（位置は送らない＝行の位置のまま）、値は
  §25.2 の規則（`WikiDbViews.moveSet`：セレクトは選択肢 / 「なし」は null、チェックは列の状態、人は元の列の人を外して先の人を足す、
  「なし」へは null）。画面はすぐ動かし（件数も）、ネットワークの失敗は同じ `client_op_id` で送り直し（`CanvasRequests.sameKey`）、
  断られたら元に戻してエラーを出し、答えの後に読み直す。`group_by` の無いボードは「列にするプロパティがありません」。
- **ギャラリー**：2 列の格子のカード（4:3 の絵・題名・見せるプロパティの値）。絵は `RowOut.cover` の `thumbnail` なら
  `/attachments/{id}/thumbnail`、無ければ `…/content?inline=1` を縮めて読む（ほかの画像と同じくセッションで）。`cover: none` は絵なし。
- **リスト**・表：今のカード（グループがあればセクション）。**名前の無いビュー**は種類の名前（ボード・リスト・ギャラリー・表・カレンダー、
  知らない種類は表）。
- 文字列は `strings_docs_views.xml`（ja / en / zh-Hans）。行の作成の後、グループのあるビューは読み直す（新しい行のグループはサーバが決める）。
- **テスト**：`WikiDbViewsTest`（11：ビュー・答え・絵の読み取りと古いサーバ、名前の無いビューの名前、問い合わせの形（ボード・表・ギャラリー・
  絵なし・カレンダー）、セクション（順・隠す・空・マルチの重複・グループでない答え）、見出しの名前（選択肢・消えた選択肢・人・チェック・
  日 / 週 / 月・色）、移動の値と本文、移せる人とプロパティ、移動がすぐ出て同じ op id で送り直し読み直す、断られた移動が戻る・閲覧は送らない、
  人の列で先にもいるカード、閉じるのはビューごと・続きの重複・オフラインの写しのグループ）。単体テスト 1190・lint は新しい警告なし。
  開発サーバ（:8000）が M147 より前の main のため、エミュレータでは確かめていない。

### 25.8 M148 の iOS（2026-10-08）

§25.4 のとおり。サーバの変更なし（Android は §25.7）。

- **問い合わせ**（`WikiDatabaseModel.query`）：カレンダー以外でビューに `group_by` があり、そのプロパティが残っている（ボードはセレクト・
  人・チェックだけ）とき `grouped: true`・`tz`（端末のゾーン）・`limit: 1000`。ギャラリーで `cover` が `none` でなければ `covers: true`。
  グループの無い表は今までどおりの形（M147 より前のサーバにも同じ要求）。続きのページは `row_groups` も足す（グループの答えでは同じ行が
  別のグループにまた来るので、id で重ねない）。オフライン用の写し（`WikiDbKept`）も `groups`・`row_groups` を持つ。
- **見出し**（`WikiDb.groupName`・`WikiDbGroupHeader`）：セレクト・マルチは選択肢の札、人は顔と名前、チェックは「オン / オフ」、日付は日・
  「◯◯ の週」・「2026年10月」、`""` と消えた選択肢は「なし」。横に件数（`groups[].count`）。隠したグループ（`hidden`）は出さない。
  表・リスト・ギャラリーの見出しは押すと閉じる / 開く（端末だけ・保存しない）。ボードの見出しは閉じない。
- **ボード**：グループごとのセクションのカード（空の列は「カードはありません」）。編集できる人（M144 の `my_level` が編集以上）で
  オンラインのとき、カードの ⋯（と長押し）に見えている他の列への「「◯◯」へ移動」。`POST /wiki/rows/{id}/move {set, client_op_id}`
  （並びは送らない＝行の位置のまま）。値は `WikiDb.boardValue`（セレクトは選択肢・「なし」は null、チェックは列の状態、人は元の列の人を
  外し先の人を足す・「なし」は null）。画面はすぐ動かし（件数も）、`DbCellWriter.move` が通信の失敗だけ同じ `client_op_id` で再送、
  答えの後に読み直す。拒否（403 など）は読み直してエラーを出す。列のプロパティが無いボードは理由を出してカードの一覧。
- **ギャラリー**：2 列の格子（`LazyVGrid`）。カードの絵は 4:3 で、`cover.thumbnail` なら `/attachments/{id}/thumbnail`、でなければ
  `…/content?inline=1`（どちらも `fetchData` で認証つき、サムネイルが無ければ本体）。絵の無い行はアイコンか文書の印。題名と最初の
  2 つのプロパティ。グループがあれば見出しごとの格子。**リスト**は今のカード。
- **名前の無いビュー**：「ボード」「リスト」「ギャラリー」（「表」「カレンダー」は今どおり）。切り替えのアイコンも種類ごと。ビューの設定は
  読むだけ（今どおり）。
- **テスト**：`WikiDbViewTests.swift`（14）：ビューの設定・グループの答え・`cover` の読み取り（古いサーバの既定）、名前の無いビュー、
  見出しの名前（選択肢・人・チェック・日 / 週 / 月・なし）、セクション（複数の値・隠したグループ・空のグループ）、グループにする
  プロパティ（ボードのマルチ・消えたプロパティ・カレンダー）、ボードの値、ビューごとの問い合わせ（`grouped`・`tz`・`covers`）、移動
  （すぐ動く・再送で同じ `client_op_id`・「なし」・拒否は再送しない・人の列）、閲覧の人とリストは動かせない、オフラインの写し、
  `POST …/move` の形。開発サーバ（:8000）は M147 より前なので、画面は使い捨てのスナップショット（スタブの ApiClient、ボード・
  閲覧のダーク・ギャラリー・グループのリスト）で確かめた（テストには残していない）。

## 26. M149 の実装（方言：コールアウト・トグル・データベースの埋め込み、3 端末、2026-10-08）

§22.5 のとおり。移行 0109（検索の索引の式だけ）。API・イベント・エラーコードの変更なし（OpenAPI は変わらない）。

### 26.1 書き方の細かい決まり（`apps/shared/canvas_markdown.json` の `containers`、3 端末で同じ）

- 開き：`^:::[ \t]*(callout|toggle)(?:[ \t]+(.*?))?[ \t]*$`（キーワードは小文字だけ。`::: Callout`・`::: callouts`・
  `::: note` は文字）。行の残り（前後の空白を除く）がコールアウトのアイコン / トグルの見出し。空ならアイコンなし / 見出しなし。
  閉じ：`^:::[ \t]*$`。
- 閉じの探し方：開きの次の行から、開きで +1・閉じで −1 し 0 になった行。コードブロック（閉じの ``` がある ```）の中は飛ばす。
  閉じが無い開きは**文字の行**（中身はその行が無いものとして読む）。対になっていない `:::` も文字。
- 中身は上の段と同じ読み方（見出し・リスト・引用・コード・表・数式・タスク・画像・埋め込み）。タスク・画像・埋め込みの
  `line` は**本文全体の行**（チェックがそのまま本文のその行を書き換える）。
- 入れ子は 2 段まで（コールアウトの中のトグルは可）。3 段目の開きとその閉じは文字の行。囲みの開きの行と埋め込みの行は
  段落・リストを終わらせる。
- コールアウトの色（`tones`）：アイコンから U+FE0F を除いて引く。黄 💡 ⚠ ⭐ 🔔 ✨、赤 ❗ ‼ 🚨 ❌ ⛔ 🚫 🔥、緑 ✅ ✔ 🌱 👍 🎉 ⭕、
  青 ℹ 📝 💬 📌 ❓ 🔍 📘、ほか（カスタム絵文字・文字・なし）は灰。§22.5 に「種類の語」は無いので、色はアイコンだけで決める。
- 埋め込み：1 行だけの `![表示名](page:<uuid>#view=<ビューの id>)`。`#view=` は省略可（そのデータベースの最初のビュー）。
  ビューの id は `[A-Za-z0-9_-]{1,40}`、ページの id は大文字も可（小文字にして読む）。行の途中・`#row=` などは埋め込みではない
  （`[表示名](page:…)` はリンク、それ以外は文字）。**表示名は描かない**（読めない人に名前を漏らさないため、題名はいつも
  データベースの今の題名）。バックリンク（`wiki_links`）にはふつうのリンクと同じく入る。
- メッセージ（`canvas: false`）ではすべて文字のまま（§22.5 は方言＝キャンバスとページの本文の話。メッセージの書き方は増やさない）。

### 26.2 サーバ

- **検索**：移行 0109 で `wiki_pages_search_idx` と `canvases_search_idx` を作り直し、本文の式を
  `regexp_replace(body, MARKER_SQL || '|^:::[ \t]*(callout|toggle)(?=[ \t]|$)|^:::[ \t]*$', '', 'gn')` にした
  （`app/core/doctext/blocks.py` の `BODY_SQL`、`search/repository.py` の `page_document()` / `canvas_document()` も同じ式）。
  索引には中身とアイコン・トグルの見出しだけが入り、「callout」「toggle」では当たらない。SQL はコードブロックを区別しない
  （コードの中の `:::` 行も索引から外れるだけ）。グループを `(?:` にしないのは、alembic の `op.execute`（`text()`）が
  `:callout` をパラメータと読むため。
- **抜粋**：`blocks.reading_text(body)`（タスクの印と囲みの行を外す。コードの中は残す）を、ページ・キャンバスの検索の抜粋と
  メンションの抜粋（キャンバスの `_record_activity`、ページの `_excerpt`）に使う。AI はページ・キャンバスの本文を読まない
  （メッセージだけ）ので変更なし。Markdown の書き出し（§4.7）は方言のまま。
- **取り込み**（`importer/notion_export.py`）：`<aside>` → `::: callout <アイコン>`（最初の行がアイコンなら。中身の前後の空行を
  除く）、`<details>`＋`<summary>` → `::: toggle <見出し>`（中身は字下げしない）。3 段目の囲みとその中は前の書き方（引用 /
  箇条書き）で、レポートには「コールアウト（3 段目の入れ子）→ 引用」「トグル（3 段目の入れ子）→ 箇条書き」だけを数える。
  アイコンの判定 `is_icon()`：1〜4 文字、ASCII を含まず、記号（Unicode の So と ‼ ⁉ ℹ 〽）を 1 つ以上含む
  （以前の判定では「注意」のような短い日本語もアイコンになっていた）。取り込みをもう一度実行すると、取り込んだあと誰も
  変えていないページは `_overwrite` で新しい書き方に変わる。
- **`app.cli wiki-rewrite-callouts --actor <管理者> [--dry-run]`**：取り込みが引用で書いたコールアウト（引用の連続で、最初の
  行が `> <アイコン>` か `> <アイコン> 文`）を `::: callout` に書き換える。`> > <アイコン>` は入れ子のコールアウト（2 段まで）。
  コードブロックの中・アイコンで始まらない引用は触らない。対象はページと行（テンプレートも）で、**最新の side でない版が
  `import` で head、題名と本文がその版と同じ**ページだけ。取り込みの後に編集されたページ・ゴミ箱のページ・書き換えると
  長さの上限を超えるページは報告だけ。実行中に保存されたページは木のロックと行のロックの下で確かめ直し、編集されたものと
  して残す。書き換えたページごとに `import` の新しい版（version＋1、親は前の head、作者は `--actor`）とページの更新・
  `wiki.page.updated`。実行ごとに監査 `wiki.callouts_rewritten`（`{pages, edited, trashed}`）。冪等（2 回目は何もしない）。
  `--dry-run` は何も書かない。トグルは取り込みでは箇条書きと区別できないので書き換えない。
  - 本番（**未実行**、利用者が実行する）：
    `docker compose -f docker-compose.yml -f docker-compose.prod.yml exec app python -m app.cli wiki-rewrite-callouts --actor <管理者> --dry-run`
    で一覧を見てから `--dry-run` を外す（`deploy.conf` の `EXTRA_COMPOSE_FILES` があれば `-f` を足す。infra/README.md）。

### 26.3 Desktop / Web

- `markdown.ts`：`parseBlocksWithLines` の中身を `readBlocks(lines, begin, depth, canvas)` に分け、囲みの中は閉じまでの行
  （`lines.slice(0, close)`）を開きの次の行から同じ関数で読む（行番号が本文全体のまま、中から外を読まない）。ブロックに
  `callout {icon, tone, blocks, line}`・`toggle {title, blocks, line}`・`embed {label, pageId, viewId, line}`。スクロールの
  同期では囲み全体が 1 つのブロック。
- `CanvasBody.tsx`：コールアウトは色付きの枠とアイコン（`:name:` はカスタム絵文字の画像）、中は同じ描き方（タスクはその行を
  チェック）。トグルは `<details>`（閉じて始まり、キーボードでも開く。開閉は画面の中だけ）。埋め込みは `DatabaseView` の
  `embed` モード：名前の付いたビューだけ（タブ・ビューの追加は出さない）、**最大 10 行**（`EMBED_ROWS`。カレンダーは月の分）、
  見出しにデータベースの今の題名（`PageLinkChip`、押すと開く）とビューの名前、下に「すべて表示」（データベースを開く）。
  行は横のペインではなく行のページとして開く。セルの編集・行の追加・並べ替えなどはデータベースのページと同じ権限。
  読めない（ツリーの解決が null、404 / 403）・データベースでない場合は「アクセスできないページ」の枠（表示名もデータベースの
  名前も出さない）、読めるふつうのページならそのリンク。メッセージの `BlockView` には色だけの簡単な描き方を足した（ふだんは
  通らない）。色は styles.css の `.callout[data-tone]`（`--warning`・`--danger`・`--success` と青を背景に混ぜる。ダークでも同じ式）。
- `/` メニュー：「コールアウト」（`::: callout 💡` と空の行と `:::`、カーソルは中）、「トグル」（`::: toggle ` の後にカーソル、
  空の行と `:::`）、「データベースを作って埋め込む」（§22.5：今までの「データベース」。子のデータベースを作り、最初のビューの
  埋め込みを `/` の行に入れる）、「データベースを埋め込む」（`![[` を入れ、`[[` の候補をツリーのデータベースだけにし、選ぶと
  最初のビューの埋め込みを 1 行で入れる。`![[` を手で打っても同じ）。閉じの `:::` の後ろに文字が続くときは改行を足す
  （閉じは 1 行でなければ閉じにならないため）。
- エディタは Markdown のまま（見たまま編集は M150）なので、新しいブロックは編集しても文字のまま残る。
- i18n：`docs.slash.callout`・`toggle`・`embedDatabase`・`docs.embed.showAll`・`docs.embed.label`・`canvasBody.toggleUntitled`
  （ja / en / zh-Hans）。`docs.slash.database` は「データベースを作って埋め込む」に。

### 26.4 Android

- `BodyTokenizer.kt` に Desktop と同じ形の `readBlocks`（`lines.subList(0, close)`）と `Callout`・`Toggle`・`Embed`、
  `CalloutTone`。`CanvasContainers.kt`（新規）：`CalloutBox`（色はライト / ダークで別の淡い色、アイコンは本文の行内の
  描き方なのでカスタム絵文字も出る）、`ToggleBox`（シェブロンと見出し、閉じて始まる。`rememberSaveable(line)` で端末の中だけ、
  役割はボタン・状態の説明「展開中 / 折りたたみ中」）、`EmbeddedDatabase`（`wikiDatabase` と `queryRows(id, ビュー, limit 5)`。
  題名は wiki の題名（表示名は使わない）、ビューの名前（名前の無いビューは種類の語）、最初の 5 行（最初の見せるプロパティの値つき）、
  「開く」と行を押すとそのページ。読み込み中は 168dp の枠、401 / 429 以外の 4xx は「アクセスできないページ」だけ、オフライン
  などは「データベースを読み込めませんでした」と「開く」。画面の間だけの小さなキャッシュでちらつかない）。
- `CanvasBody.kt` は囲みの中を同じ描き方で描く（チェック・画像・「タスクにする」も中で動く）。囲みの中の見出しにはセクション
  編集のボタンを出さない（セクションが `:::` をまたぐため）。目次で囲みの中の見出しを選ぶとその囲みへスクロール。
- ツールバー（キャンバス / ページの編集）に「コールアウト」（電球）と「トグル」をチェックの後に足した（チェックと見出しは既にあった）。
  選択があればその行を包み、無ければカーソルの行が空ならそこに、そうでなければその下に入れる（`CanvasText.kt` の
  `insertCallout` / `insertToggle`）。
- 文字列は `strings_docs_blocks.xml`（ja / en / zh-Hans。データベースの画面の文字列とぶつからないよう別のファイル）。

### 26.5 iOS

- `MessageBodyView.swift` の `BodyTokenizer`：`parseLinedBlocks` の中身を `linedBlocks(lines, from:, to:, canvas:, depth:)` に
  分け、囲みの中は開きの次の行から閉じの前の行までを同じ関数で読む（行番号は本文全体のまま。コードブロックの閉じ・数式の
  探索・表・リスト・引用も `to` の手前で止まる）。`BodyBlock` に `callout(icon, tone, blocks)`・`toggle(title, blocks)`・
  `embed(label, pageId, viewId, line)`、中のブロックは行つきの `BodyLinedBlock`。`CalloutTone`（`tones` の表、U+FE0F を除いて
  引く）。行内のリンクは `page:` / `attachment:` の後が 36 文字の id のときだけにした（Desktop と同じ。`[x](page:12345)` や
  `#row=1` 付きは文字。以前は何でもリンクの形になり、押しても開けなかった）。メッセージの `page:` のリンクの扱いは今までどおり。
- `CanvasBodyView.swift`：描き方を `CanvasBlocksView` に分け、囲みの中も同じもので描く（チェック・画像・「タスクにする」も中で
  動く。中の見出しにはセクション編集のボタンを出さない）。コールアウトは色の淡い角丸の枠（`Color.yellow` などの不透明度で、
  ライト / ダークとも同じ式）と左のアイコン（`:name:` はカスタム絵文字の画像）。トグルはシェブロンと見出しのボタン、閉じて
  始まる。開閉は画面の `@State` だけ（本文にも端末の保存にも書かない）、VoiceOver はボタンで値は「展開中 / 折りたたみ中」。
  目次で囲みの中の見出しを選ぶとその囲みへスクロール（`CanvasBodyView.anchorLine`。閉じたトグルの中は描かれないため）。
- 埋め込み（`CanvasEmbedView`）：`wikiDatabase` → ビュー（無ければ最初）→ `queryRows(limit: 5)` のカード。題名は木の題名と
  アイコン（`linkState`。表示名は描かない）、ビューの名前（名前の無いビューは種類の語）、最初の 5 行（行のアイコン・題名・
  最初のカードのプロパティの値）、「開く」でデータベース、行を押すとその行のページ。401 / 429 以外の 4xx（`ApiError.isRefused`）と
  木が読めないと言うページは「アクセスできないページ」だけ。通信の失敗は出ている行をそのまま、無ければ「データベースを
  読み込めませんでした」と「開く」。読み込み中は 132pt の枠。
- ツールバー（`CanvasEditor`）：チェックリストの後に「コールアウト」（電球）と「トグル」。`CanvasText.insertCallout` /
  `insertToggle`（Android と同じ：選択の行を包む。無ければカーソルの行が空ならそこ、そうでなければその下。カーソルはコール
  アウトなら中、トグルなら見出しの位置）。
- 文字列（ja / en / zh-Hans）：「コールアウト」「トグル」「行がありません」「読み込み中」。

### 26.6 テスト

- サーバ：`tests/test_wiki_callouts.py`（17）：取り込み（アイコンあり / なし / 文字・ASCII の最初の行、`<details>` の見出しの
  あり / なし、2 段の入れ子とその先の前の書き方、コードの中と前後、`is_icon`）、書き換え（単純・リスト入り、触らない引用
  （アイコンで始まらない・ASCII の語・「…」・リスト・コード）、入れ子と冪等、新しい取り込みの出力は変わらない、コールアウトの中の
  コード）、CLI（`import` の版・親・行数・監査・outbox、編集されたページは報告だけ、`--dry-run`、2 回目は何もしない、管理者で
  ない人は断る、`--actor` は必須）、検索（ページとキャンバス：題名・トグルの見出し・中の語で当たり、「callout」「toggle」では
  当たらない、抜粋に `:::` が無い）、`reading_text`、移行の式と `BODY_SQL` が同じ。`test_notion_import.py` の 2 つの期待を
  囲みに。pytest 1502、ruff・ruff format・mypy は通る、`export-openapi` の差分なし。
- Desktop：`tests/canvasMarkdown.test.ts` に `containers` の 20 ケースと色・スクロールの同期の範囲、`tests/docBlocks.test.tsx`（12）：
  コールアウト（色・アイコン・中のブロック）、トグル（閉じて始まる・中のタスクが本文の行をチェック）、入れ子と `data-line`、
  メッセージは文字のまま、埋め込み（名前のビュー・`limit: 10`・タブが無い・「さらに読み込む」が無い・「すべて表示」で開く）、
  読めない埋め込み・読み込みに失敗した埋め込みは表示名を出さない、ふつうのページはリンク、`/` の 3 つの項目、`![[` で
  データベースだけを引いて埋め込みを入れる、「データベースを作って埋め込む」。vitest 2587、tsc・vite build は通る、`gen:api` の差分なし。
  ブラウザ（自分の uvicorn 8047 と使い捨てのデータベース、Vite 1422、ヘッドレス Chrome 9444）で、色の 5 種類、コールアウトの中の
  リスト・引用・コード・トグルとタスク、閉じたトグル、12 行のデータベースの埋め込み（10 行と「すべて表示」）、読めない埋め込み、
  閉じていない囲み、ダーク、編集の `/` メニューを確かめた。
- Android：`CanvasMarkdownTest`（`containers` の全ケース・色の表・ツールバーの挿入）。`:app:testDebugUnitTest` 1182、
  `:app:lintDebug` は新しい指摘なし、エミュレータ（ChikuwaChat_Pixel_9）で描画を確かめた。
- iOS：`CanvasTests` の `testContainersAndEmbeds`（`containers` の全ケースを共通の JSON から）・`testCalloutTones`（色の表、
  U+FE0F の有無）・`testTickingInsideContainers`（トグルの中のタスクが本文の行をチェック、目次の行き先）・`testEmbedFailures`
  （拒否と通信の失敗）・`testCalloutAndToggleEdits`（ツールバーの挿入）。全体 1156（6 は skip）が通る。描画はライト / ダークの
  使い捨てのスナップショット（色の 5 種類・入れ子・閉じたトグル・閉じていない囲み・埋め込みのカード / 読めない / 読み込めない）
  で確かめた（テストには残していない）。

## 27. M150 の実装（見たまま編集・第 1 段：Desktop / Web、2026-10-08）

§22.6 のとおり。保存の形は Markdown のまま（D24・D27 は変わらない）。移行 0110（`users.docs_editor_mode`）。API は
`PATCH /users/me` と `UserMe` に `docs_editor_mode`（`wysiwyg` | `markdown` | null）が増えただけ（OpenAPI を再生成）。
イベント・エラーコードの変更なし。キャンバスは §22.10 のとおり Markdown のエディタのまま（同じ部品を後で使える）。

### 27.1 部品

| ファイル | 役目 |
| --- | --- |
| `ui/pageMarkdown.ts` | 純粋な関数。本文 → エディタの文書（`pageToDoc`）、文書 → 本文（`serializePage`）、マージの差分（`changedRange`）、リストの印（`listRun`） |
| `ui/pageEditorSchema.ts` | TipTap のノード・マーク・キー・入力の変換、リストの印のプラグイン、元の文字列の表（`SourceMap`） |
| `ui/pageEditorDoc.ts` | 本文の読み込み、マージの差し替え（`applyMerge`）、カーソルの行（モードの切り替え） |
| `ui/PageEditor.tsx` | React の部品（遅延読み込み、独自のチャンク）。保存の状態機械への受け渡し、`/`・`[[`・`@` のメニュー、画像・表・アイコン・リンク |
| `DocPage.tsx`・`CanvasEditor.tsx`・`Settings.tsx`・`state/app.ts`・`prefs.ts` | 「見たまま / Markdown」の切り替え（ページの見出しと設定）、カーソルの行の受け渡し |

`richMarkdown.ts`（入力欄のリッチ入力）の行内の書き出しをキャンバスの方言（`page:`・`attachment:` のリンク）とインラインの
アトム（メンション・ページのリンク・絵文字）に広げて共有する（§22.6 の「`richMarkdown.ts` を広げる」）。マーク（太字・斜体・
取り消し線・コード・数式・リンク）は `RichEditor.tsx` のものをそのまま使う。

### 27.2 往復の不変条件（保証とテスト）

- **元の文字列**：読み込むとき、すべてのブロックに読んだときの文字列 `src` と、その後の改行 `eol`（`\n`・`\r\n`・`\r`、末尾は空）を
  持たせる。書き出しのとき、読んだときのままのノード（エディタでは ProseMirror の `eq`、まず同一のオブジェクトかどうか）は
  `src` をそのまま書く。**開いて閉じただけなら本文は 1 バイトも変わらない**（改行の種類・字下げ・`*` の箇条書き・`1. 1. 1.`・
  曲がった引用符・U+FE0F・隠れたタスクの印 ` <!--task:…-->` も）。
- **細かさ**：段落は本文の 1 行が 1 ノード（空の段落 = 空行。入力欄のリッチ入力と同じ）。見出し・箇条書き・番号・チェックは
  1 行ずつ（リストの 1 項目を直しても他の行はそのまま）。引用・コード・数式・表・画像・埋め込み・区切り線は 1 ノード。
  コールアウト・トグルは開きの行・閉じの行と中のブロックを 1 つずつ（アイコン / 見出しが変わらなければ開きの行もそのまま）。
- **リストの行**：書き直す行の字下げと番号は、レンダラーの読み方（`listItems`、apps/shared/lists.json）を前の行から
  たどって決める。そのままの行も、そこで同じ段・同じ番号に読まれるときだけ `src` のまま（そうでなければ書き直す）。
- **正規の形**：書き直したブロックは方言の正規の形（`- `、`1. `、`- [ ] `、2 文字ずつの字下げ、`**太字**`・`_斜体_`、
  行内はレンダラーの字句解析で読み戻して同じになる最小の `\` だけ）。ブロックに読まれてしまう段落の行（`# `・`- `・`> `・
  ``` ``` ```・`$$`・`---`・`:::`・`![…](attachment:…)` など）は先頭にゼロ幅スペース。区切り線の前後の空行、表の後の
  `|` を含む行の前の空行、表の区切りに見える行のゼロ幅スペースは、つなぐところで足す。
- **書けないもの**：正規の形で読み戻すと別のものになるブロック（`` ` `` が続くコード、`)` で終わる裸の URL など、
  読み込み時に確かめる）は**生の Markdown のブロック**（点線の枠、文字のまま編集）として残す。消さない。
- **テスト**（`tests/pageMarkdown.test.ts`・`pageEditorSchema.test.ts`）：apps/shared のすべての JSON の文字列（3,140）・
  リポジトリの Markdown 88 ファイル（docs/ と website/、`\r\n`・`\r` に変えたものも）・方言の部品から作った 3,000 の本文で
  バイト単位で一致。エディタのスキーマを通しても（全フィクスチャと docs/）一致。正規の形は 1 回目以降変わらず、元と同じ
  ブロックに読まれる。ブロックの種類ごとの編集（段落・見出しの段・太字・リストの 1 項目・Enter と Tab・番号の追加・チェックと
  隠れた印・項目の途中の Enter で印が前半に残る・引用・コード・数式・表・コールアウトの中・トグルの見出し・メンション / ページの
  リンク / 絵文字の行・削除・元に戻す / やり直し）がその行だけを書き換える。本番の全本文での確認（§22.6 (3)）は未実施（手元の
  コピーで `pageMarkdown.test.ts` の corpus に足して実行する。リポジトリには入れない）。

### 27.3 保存とマージ

- 入力が 300 ms 止まると Markdown に書き出して今の保存の状態機械（`CanvasSaver`）の `edit` に渡す（その先の 2 秒の待ち・
  マージ・版・衝突・再送は Markdown のエディタと同じ）。フォーカスが外れたとき・⌘S・モードの切り替え・閉じるとき・
  ウィンドウが隠れるときはすぐ書き出す。書き出した本文が手元と同じなら何も渡さない。
- 保存の結果やほかの人の版で本文が替わったとき（`textRevision`）は、トップレベルのブロックを前と後ろから `src` で比べ、
  **変わったブロックだけ**差し替える（元に戻す履歴に入れない、選択は差し替えをまたいで写す、触っていないノードとその
  埋め込みの表示は残る）。差し替えた結果が本文と一致しないとき（隣の行で字下げが変わるリストなど）は文書全体を差し替える。
- IME の変換中と、書き出し待ちの編集があるあいだは差し替えない（`canReplace`）。状態機械はその本文を次の保存の基にし、
  サーバがもう一度マージする。変換が終わると読み直しを頼む（`compositionEnded`）。

### 27.4 編集

- `/`（行のどこでも、空白の後）：Markdown のエディタと同じ項目（見出し・リスト・チェック・引用・コールアウト・トグル・表・
  コード・数式・区切り線・画像・ページへのリンク・子ページ・データベースを作って埋め込む・データベースを埋め込む）。囲みが
  2 段のところではコールアウト・トグルを出さない。`[[`：ページを選ぶとページのリンクのチップ（`[題名](page:id)`）。`![[`：
  データベースを選ぶと最初のビューの埋め込み。`@`：人とグループ（`<@id>`・`<@group:id>`）。上下・Enter / Tab・Esc。IME の
  変換中は反応しない。メンションは名前のアトムで、太字・斜体・取り消し線の中の `<@id>`・`<!here>` なども強調の印を付けた
  アトムとして読み、書き戻しは元の形のまま（2026-11-16、M189。以前は強調の中では `<@…>` の文字のまま見えていた。
  `richMarkdown.ts` の `inlineNodes` が `emphasisPieces` で分ける。スマホの見たまま編集は同じ束なので次のビルドから）。
- 打ち方の変換：`# `〜`#### `、`- ` / `* `、`1. `、`[] ` / `[x] `（箇条書きの中でも）、`> `、``` ``` ```、`---`、`$$ `、
  `**x**`・`_x_`・`` `x` ``・`$x$`・`[文字](https://…)`、`:名前:`（知っている絵文字）。
- リストは平らな行（`listLine`：種類と段 0〜2、チェックは 0〜1）。Enter で同じ種類の次の行（チェックは未完了、隠れた印は
  前の行に残る）、空の行で Enter / 行頭で Backspace は段を上げてから段落に、Tab / Shift+Tab は段（前の行の次の段まで）。
  印（• ◦ ▪、1. a. i.）はレンダラーと同じ数え方で、構造が変わったときだけ要素に書く（ノードの装飾にしないのは長いページで
  1 打鍵ごとに数千の装飾を比べることになるため）。
- コールアウトはアイコンのボタン（絵文字のピッカー、カスタム絵文字も）と中のブロック、トグルはシェブロン（開閉は画面の中だけ。
  読んだトグルは閉じて、作ったトグルは開いて始まる）と見出しと中のブロック。中の最後の空行で Enter すると囲みの外へ。
- 埋め込みは閲覧と同じ `DatabaseView`（その中の操作はそのまま効く）、表は描いたまま（「表を編集」で今の表の編集画面、完了で
  その表の行だけ書き換える。マスの直接編集は M151）、画像は貼り付け・ドロップ・ツールバー / `/` で選んでアップロード、
  数式は TeX を文字で編集して下に KaTeX の描画、行内の数式は `$…$` のまま色付き（クリックで TeX の編集は M151 以降）。
- 貼り付け：文字はページの Markdown として読む（ブロック・マーク・リンク）。HTML（Web ページ・Word・Google ドキュメント）は
  見出し・段落・太字など・リンク・コード・引用と、入れ子の `ul` / `ol`（チェックボックスつき）を平らなリストの行にして
  読む（表などはその文字）。ファイルは画像だけ。コピーは選んだ範囲の Markdown を文字として載せる。
- ツールバー：見出し 1〜4、太字・斜体・取り消し線、箇条書き・番号・チェック・引用・コード、リンク（URL の欄、⌘K）、
  メンション・区切り線・表・画像。元に戻す / やり直しは ⌘Z / ⌘⇧Z（差し替えたマージは履歴に入らない）。

### 27.5 モード（§22.8 R1）

- `users.docs_editor_mode`：null（選んでいない）= 見たまま。設定の「ドキュメントの編集」とページの見出しの「見たまま /
  Markdown」で切り替え、別の端末へは `user.updated` で揃う（composer_mode と同じ。古いサーバでは画面の中だけ）。
- 切り替えは書き出し待ちを先に渡し、カーソルの行を持ち越す（見たまま → Markdown はそのブロックの最初の行、Markdown →
  見たままはその行を含むブロックの先頭）。切り替えだけでは保存しない（テストとブラウザで版が変わらないことを確かめた）。
  Markdown のモードは今の 2 列（エディタ + プレビュー）のまま。「閲覧 / 編集」は残す。

### 27.6 性能（M5 Max の開発機、ヘッドレス Chrome、本番のビルド `vite preview`）

- 10 万文字のページ（4,947 ブロック、うち 1,500 行ほどのリスト）：「編集」から描画まで 2 回目以降 0.14 秒（長いタスク 64 ms と
  59 ms）、チャンクを初めて読むときは 0.6 秒（長いタスク 182 ms 1 回）。読み込みと書き出しの関数は 14 ms（vitest で 1.5 秒未満を確かめる）。
- 打鍵：20 文字すべて次のフレームまで 13〜18 ms（60 Hz の 1 フレーム）、書き出しの間も 50 ms を超えるタスクなし。最初の作りでは
  リストの印をノードの装飾にし、既製の Placeholder が毎回文書全体をたどって 1 打鍵 45 ms かかったので、要素への書き込みと
  カーソルの行だけのプレースホルダに替えた。
- チャンク：`PageEditor` 50.9 kB（gzip 16.5 kB）。TipTap 本体は入力欄のリッチ入力と共有の `RichEditor` チャンク（368 kB、gzip 117 kB）。
  メインのバンドルには入らない（読み込み中は閲覧と同じ描画を出す）。

### 27.7 テスト

- `tests/pageMarkdown.test.ts`（20）：§27.2 の往復・正規の形・読み方・1 ブロックの編集・10 万文字。
- `tests/pageEditorSchema.test.ts`（38）：本物の TipTap（jsdom）で、全フィクスチャと docs/ の往復、ブロックの種類ごとの編集、
  打ち方の変換、元に戻す / やり直し、Markdown と HTML の貼り付け、マージの差し替え（触っていないノードがそのまま、選択も）。
- `tests/pageEditor.test.tsx`（12）：ページの画面と偽の wiki サーバ（`wikiFixtures.ts` にマージする版を足した）で、既定が
  見たまま・開いて閉じても保存しない・編集はその行だけ保存・Markdown との往復（バイト・カーソルの行・設定）・サーバの
  マージが入る・IME の変換中は差し替えない・`/`（見出し・コールアウト）・`[[`・`@`・Esc・設定・HTML のリストの平らにし方。
  `docsUi.test.tsx` の Markdown のエディタのテストは Markdown を選んだ人として。
- サーバ：`tests/test_docs_editor_mode.py`（設定と解除、検証、ほかの人には見えない）。
- ブラウザ（自分の uvicorn 8047 と使い捨てのデータベース、Vite 1422、ヘッドレス Chrome 9444）：コールアウト（中のリスト）・
  トグル（中のコールアウト）・チェック・番号の入れ子・引用の中のリスト・表・数式・データベースの埋め込み・コード・メンション・
  ページのリンク・絵文字をライト / ダークで、`/` と `[[` のメニュー、IME の変換（`Input.imeSetComposition`）、アイコンの
  ピッカー、表の編集画面、Markdown との切り替え。保存された本文の差分は編集した行だけ。

### 27.8 制限（M151 以降）

- 行内の数式は `$…$` の文字のまま（KaTeX の描画とクリックでの編集は M151）。表は編集画面だけ（マスの直接編集は M151）。
- ブロックのハンドル・ドラッグ・⌘⇧↑↓・＋ でブロック・⌘K のページは M151（⌘K は今はリンク）。
- 空行は 1 行ぶんの高さ（閲覧では詰めた段落の間）。見出しの直後などで閲覧と高さが少し違う。
- 生の Markdown のブロック・コードの中で ``` ``` ``` の行を打つ・3 段目の囲みを貼る、などは書き出しで文字になる（壊れはしない）。
- 見出し・コード・数式への打ち方の変換と `/` での型の変更は、その行の後の改行を `\n` にする（`\r\n` の本文でだけ違いが出る）。
- 中の行の `src` を持たない引用は、1 行直すと引用全体を正規の形で書く。
- 本番の全本文での往復の確認（§22.6 (3)）は未実施。

M151（§28）で解いたもの：行内の数式（KaTeX の描画とクリックでの編集）、表のマスの直接編集、ブロックのハンドル・ドラッグ・
⌘⇧↑↓・＋ でブロック、⌘K のページ、Notion・Word・Google ドキュメントの HTML の貼り付け（表・コールアウト・トグル・
Word のリスト）。3 段目の囲みの貼り付けは、いちばん内側の枠を外して中のブロックを残すようにした。残りは §28.8。

## 28. M151 の実装（見たまま編集・第 2 段：Desktop / Web、2026-10-08）

§22.6 の M151 の部分。保存の形は Markdown のまま（D24・D27 は変わらない）。サーバ・移行・API・イベント・エラーコード・
スマホの変更なし。新しい依存なし（TipTap の表の拡張は使わず、マスが 1 行の行内だけを持つ自前のノードにした：GFM の
マスは改行を持てず、既製の表はマスにブロックを入れるため）。§27.2 の不変条件（開いて閉じただけなら 1 バイトも変わらない、
触っていないブロックは `src` のまま、正規の形は冪等）は新しい部品でもそのまま守り、それぞれテストで固定した。

### 28.1 部品

| ファイル | 役目 |
| --- | --- |
| `ui/pageEditorBlocks.ts` | ブロックの単位（ブロックと、リストの行ならその下の深い行）、移動・複製・削除・下に行、⌘⇧↑↓ の行き先、置けるところ（囲みは 2 段まで） |
| `ui/pageEditorTable.ts` | 表のマスの位置、Tab / Shift+Tab / Enter / Shift+Enter のマスの移動、行と列の追加・削除・揃え、行の幅を見出しに揃えるプラグイン |
| `ui/pagePaste.ts` | 貼り付けた HTML を、エディタのスキーマが読む形に直す（純粋な DOM の処理、§28.5） |
| `ui/pageMarkdown.ts` | 表をマスから GFM に書く（`tableText`）、動かしたブロックが新しい場所で同じに読まれるかの判定（`readsAsShown`） |
| `ui/pageEditorSchema.ts` | 表・行・マスのノード、行内の数式のアトム（`inlineMath`）、⌘⇧↑↓・表のキー |
| `ui/PageEditor.tsx` | ⋮⋮ と ＋ のハンドル、ドラッグと落とす線、ハンドルのメニュー、表の道具、数式の TeX の箱、⌘K の箱（URL とページの検索） |
| `ui/richMarkdown.ts` | ページのエディタでは `$…$` を行内のアトムとして読み、書く（入力欄のリッチ入力は今のままマーク） |

### 28.2 ブロックの移動

- **ハンドル**：ポインタの下のブロック（ページ・コールアウト・トグルの直下のブロック。引用・表・トグルの見出しはそれを
  持つブロックごと）の左に ＋ と ⋮⋮ を出す。リストの行は印の左。打鍵と文書の変更で消え、ポインタを動かすとまた出る。
- **ドラッグ**：⋮⋮ を押して 4 px 動かすと始まり、落とす先を線で示す（ブロックの上半分なら前、下半分なら後ろ）。コールアウト・
  トグルの中へも外へも動かせる。置けない先（自分の中、囲みが 3 段になるところ、トグルの見出しの前）は、それを持つブロックの
  前後を探す。リストの行はその下の深い行（子）と一緒に動く。
- **メニュー**（⋮⋮ のクリック）：変換（テキスト・見出し 1〜4・箇条書き・番号・チェック・引用・コールアウト・トグル・コード・
  数式。行の種類のブロックだけ、囲みが 2 段のところではコールアウト・トグルを出さない）・複製・上へ移動・下へ移動・削除。
  ↑↓ で選べる。複製は正規の形で書く（チェックの隠れた印は元にだけ残す：同じタスクを 2 つの行が指さないように）。
- **＋**：ブロックの下に空の行を足し、`/` を入れてメニューを開く（空の段落ならその行で）。
- **⌘⇧↑ / ⌘⇧↓**（Windows / Linux は Ctrl+Shift）：カーソルのブロック、または選んだ範囲のブロック（両端を持ついちばん深い
  囲みの中で）を 1 つずつ動かす。隣がリストの項目ならその子ごと飛び越え、囲みの端では外へ出る。カーソルは一緒に動く。
- **元の文字列**：動かしたブロックは同じノードのまま（ProseMirror の `eq`）なので `src` を書く。ただし動かした先の囲み
  （ページ・コールアウト・トグル）の全ブロックを書き出して読み直し、見えているとおりに読まれないとき（`:::` の行が
  上の開きと組になる、`$$` の 2 行に挟まれて数式になる、など）は、動かしたブロック → その中のブロック → 両隣の行 →
  囲み全体、の順に正規の形にしていく。判定は種類・文字・リストの描かれる段と番号で比べる（空行は除く）。
- **リスト**：浅い行の下へ動かしたリストは、最初の行を前の行の 1 段下まで（リストの外なら 0 段）上げ、子も同じだけ上げる。
  番号と字下げは §27.2 の `listRun` / `listItems` のとおり書き直す（印の `1.` のまま読まれる行は `src` のまま）。
- **つなぎ**：区切り線の前後と表の後の空行は §27.2 のとおり。引用が 2 つ隣り合うと 1 つに読まれるので間に空行を入れる。
  見出しが区切りの行に見える表を `|` を含む行の下に置くときは空行を入れる（その行が見出しに読まれないように。M151 で
  `joinEmitted` に足した。読んだままの本文では起きない）。
- **元に戻す**：移動は 1 つの取引で、⌘Z 1 回で元のバイトに戻る（ブラウザでも確かめた）。

### 28.3 表のマスの直接編集

- 表は行とマスのノード（`table` > `tableRow` > `tableCell`）。マスは 1 行の行内（マーク・リンク・メンション・ページの
  リンク・絵文字・行内の数式）。最初の行が見出し（閲覧と同じく太字の背景）。列の揃えは各マスの属性で、見出しのマスの
  揃えを書く（描画はマス自身なので、長い表でも変更で描き直すものが増えない）。
- キー：Tab / Shift+Tab で次 / 前のマス（最後のマスの Tab は行を足す。シートのようにマスの文字を選ぶ）、Enter / Shift+Enter
  で下 / 上のマス（最後の行の Enter は行を足す。GFM のマスは改行を持てないので Enter で改行はしない）。Backspace はマスを
  またいでつながない（`isolating`）。マスへの貼り付けは 1 行（改行は空白）。マスの中では `/` のメニューと `![[` を出さない。
- 道具（カーソルのある表の上）：上 / 下に行、行を削除、左 / 右に列、列を削除、左・中央・右揃え（押すと解除）、「表を編集」
  （今の表の編集画面。完了でその表を作り直す）。最後の 1 行・1 列は消さない。
- 形：マスをまたいだ削除などで行のマスの数が変わったら、見出しの幅に揃える（足りなければ空のマス、多ければ切る。GFM と同じ）。
- 書き出し：触っていない表は `src`。編集した表は正規の GFM（`| a | b |`、区切りは `---`・`:---`・`:---:`・`---:`）。
  マスは行内の正規の形で、`|` を `\|` にする（レンダラーは行をまず `|` で分けてから各マスを読むので、コード・数式・
  リンクの中の `\|` もそこで `|` に戻る）。ふつうの文字だけのマスはそのまま書く（200 行の表を入力が止まるたびに書くため）。
- 読み込み：表もほかのブロックと同じく、正規の形で読み戻して同じでないときは生の Markdown のブロックになる（文字だけの
  マスの表は確かめない）。

### 28.4 行内の数式

- `$…$`（行の中の `$$…$$` も）は行内のアトム（`inlineMath`、属性は TeX と `display`）。ブロックの数式と同じ KaTeX の
  読み込み（`loadKatex`）で描く。KaTeX が読めない TeX は、その文字をエラーの色（`--danger`）で出す（例外にしない）。
- クリック、または矢印でアトムを選んで Enter で、TeX の欄と下に描画の見本が出る小さな箱を開く。Enter・Esc・外のクリックで
  閉じて反映、空にすると数式を消す。`$x$` と打つと今までどおり数式になる（コードの中では文字のまま）。
- 書き出しは TeX をそのまま `$` で挟む（`\$`・`|` もそのまま）。編集した行の中の触っていない数式も同じ文字になる。英数字の
  直前の数式の後のゼロ幅スペースも今までどおり。

### 28.5 HTML の貼り付け（`pagePaste.ts`）

ProseMirror が読む前に HTML を直す（`transformPastedHTML`）。カーソルが囲みの中なら、その段の数も渡す。

| 元 | 形 | 直したもの |
| --- | --- | --- |
| Word | コメント・条件付きコメント（`<!--[if gte mso 9]>`・`<![if !supportLists]>`）、`<o:p>`・`w:`・`m:` の要素、`v:` の図形、`<style>`・`<meta>`・`<xml>` | 消す（名前空間の要素は中の文字を残す）。`&nbsp;` だけの段落は空行 |
| Word | `class="MsoListParagraph…"`・`style="mso-list:l0 level2 lfo1"`、印は `<span style="mso-list:Ignore">` | 平らなリストの行（段は `levelN` − 1）。印が `1.`・`a)`・`(1)`・`①`・`一、` なら番号（数字はその番号から）、記号のフォント（Wingdings・Symbol）や `·`・`o`・`§` は箇条書き、`☐`・`☒` はチェック |
| Word | `MsoTableGrid` の表、マスの中に `<p class=MsoNormal>`、揃えは段落の `text-align` | 1 行のマスの表（段落は空白でつなぐ）、揃えは列に |
| Google ドキュメント | 全体を包む `<b style="font-weight:normal" id="docs-internal-guid-…">` | ほどく（太字にしない） |
| Google ドキュメント | `<span style="font-weight:700">`・`font-style:italic`・`text-decoration:line-through` | 太字・斜体・取り消し線（マークの読み方そのまま。400 は外す） |
| Google ドキュメント | `<ul>` の中にじかに `<ul>`、`aria-level`、`<li role="checkbox" aria-checked>` | 平らなリストの行（段は入れ子か `aria-level`）、チェック |
| Google ドキュメント | 表（`colspan`・`rowspan`、マスに `<p>`） | 結合は空のマスに広げる、見出しは最初の行 |
| Notion（HTML の書き出し） | `<figure class="callout">` と `<span class="icon">`、`<ul class="toggle"><li><details>`、`to-do-list` の `checkbox-on` / `checkbox-off`、`simple-table` の `<thead>` | コールアウト（アイコンつき）、トグル、チェック、表（`thead` の行が見出し） |
| Notion（アプリ・公開ページ） | `<aside>`（先頭の絵文字がアイコン）、`<details><summary>`、`[x]` / `[ ]` で始まる項目、`notion-callout-block` の中の `role="note"`（アイコンは `img` の `alt`） | コールアウト・トグル・チェック・コールアウト（外の枠と中の枠を 1 つに） |
| どこでも | `<table>` | `thead` か `th` だけの行（なければ最初の行）を見出しに、行の幅を揃える、入れ子の表は文字に |
| どこでも | 入れ子の `ul` / `ol`、`<input type=checkbox>` | 平らなリストの行、チェック |
| どこでも | 3 段目のコールアウト・トグル | 枠を外して中のブロックを残す（方言は 2 段まで） |

Notion のアプリがクリップボードに載せる HTML の形は公開の資料で確かめられなかったので、書き出しの形（`figure.callout`）・
`<aside>`・クラス名にコールアウトを含むブロックの 3 つを読む（§28.8）。

### 28.6 ⌘K のページ

- ページのエディタの ⌘K（Ctrl+K）は 1 つの欄の箱：`https://` で始まれば今までどおりのリンク、それ以外は `[[` と同じ
  ページの検索（↑↓ と Enter、クリック）。空で Enter はリンクを外す。
- ページを選ぶと、選んでいた文字があればその文字のページのリンク（`[文字](page:id)`）、なければページの題名のチップ
  （`[[` と同じ）。どちらも読み込むとページのリンクのチップ。
- エディタの中の ⌘K はアプリの「移動」（クイックスイッチャー）に届かない（M150 では両方が開いていた）。エディタの外の ⌘K は
  今までどおり「移動」（ブラウザで確かめた）。

### 28.7 性能とテスト

- 性能（M5 Max の開発機、ヘッドレス Chrome 154、本番のビルド `vite preview`）：200 行 × 8 列の表（各マスに太字と数式）の
  マスで 1 打鍵の取引が 8〜9 ms、次のフレームまで 33 ms（ほとんどが Chrome の表のレイアウト。表の外の段落では 0.2 ms /
  16 ms）、打鍵の間に 50 ms を超えるタスクは最初の 1 回だけ（52 ms）。`table-layout: fixed` と行の `content-visibility` は
  効かなかった。その表のページは「編集」から 0.5 秒で開く（エディタの組み立て 53 ms）。jsdom では 1 打鍵 1.2 ms、表全体の
  書き出し 7 ms（`pageEditorSchema.test.ts` で上限を確かめる）。移動の判定は囲み全体を読み直す（動かしたときだけ。長いページでの時間は
  未計測）。
- チャンク：`PageEditor` 88.0 kB（gzip 27.4 kB。M150 は 50.9 kB）。TipTap 本体の `RichEditor` は 368.5 kB（変わらず）、
  KaTeX は今までどおり別のチャンク。メインのバンドルには入らない。
- `tests/pageMarkdown.test.ts`（23）：表をマスから書く（`|`・`\`・`|` を含むコードとリンク・空のマス・日本語、揃え）と読み戻し、
  乱数の 1,500 のマスの文字が読み戻しで同じ、触っていない表は `src`、1 マスの編集で行を見出しの幅に。
- `tests/pageEditorSchema.test.ts`（63）：⌘⇧↑↓（バイトと改行、カーソル、元に戻す）・リストの子ごと・浅いところへの移動で
  段を上げる・番号・コールアウトの中へと外へ・`:::` の行を囲みへ動かすと正規の形・囲みの最後のブロック・2 段まで・区切り線・
  範囲・複製と削除、**乱数の 1,000 のページで乱数の移動**（本文が見えているとおりに読まれ、元に戻すと元のバイト）、
  Word・Google ドキュメント・Notion（書き出しとアプリ）の貼り付け（`tests/fixtures/paste/` の、それぞれの典型的な形の HTML）と 3 段目、
  行内の数式（打ち方・触っていない数式のバイト・矢印と Enter・コードの中）、表のキー・道具・形・元に戻す・200 × 8 の速さ。
- `tests/pageEditor.test.tsx`（15）：⌘K でページを探して選んだ文字をリンクに、選択なしはチップ、URL、アプリの ⌘K に届かない、
  数式のクリック・変更・空で削除・読めない TeX のエラーの色。
- ブラウザ（自分の uvicorn 8048 と使い捨てのデータベース、Vite 1422、ヘッドレス Chrome 9444）：ハンドルとドラッグ
  （`*   古い書き方の項目` と 4 つ字下げの子が文字のまま下へ）、⌘⇧↑ 2 回（コールアウトと空行を越える）、⌘Z で元の本文、
  表のマスの入力・Tab・揃え、数式の箱、⌘K（選んだ文字・アプリの ⌘K との分け）、ハンドルのメニューで見出し 2、＋ と `/`、
  4 つの元の貼り付け（`ClipboardEvent` に `text/html`）をライト / ダークで。保存された本文の差分は編集した行だけ。

### 28.8 制限

- 貼り付けのフィクスチャは各アプリのクリップボードの HTML の典型的な形から作ったもので、実物のコピーではない。Notion の
  アプリの形は確かめられず（§28.5 の 3 つの形を読む）、Word は Windows の Word の形（Mac の Word・LibreOffice は未確認）、
  Google ドキュメントのチェックリストは `aria-checked` の形を読む。実物で違いが見つかったらフィクスチャを足して直す。
- 貼り付けの画像（`<img>`）は今までどおり読まない（ファイルとして貼られたものだけ）。下線・文字の色は落ちる（方言に無い）。
- 表のマスにブロック（改行・リスト）は入れられない。結合したマスは空のマスに広がる（GFM に結合は無い）。
- 200 行の表の打鍵は 2 フレーム（33 ms）かかる（Chrome の表のレイアウト）。さらに大きな表は「表を編集」か Markdown のモードで。
- 表の道具はカーソルが表にあるあいだ表の上に出て、上の行に重なる。ハンドルは狭い画面ではスクロールの枠の端に寄る。
- ドラッグはマウス（ポインタ）だけ。キーボードでは ⌘⇧↑↓ とメニューの「上へ / 下へ移動」。
- 3 段目の囲みは枠が外れる。ページのエディタの外（Markdown のモード・キャンバス）は M151 の対象外。
- 本番の全本文での往復の確認（§22.6 (3)）は未実施（§27.8 のまま）。

## 29. 表のマスの選択と、ドキュメント内の検索（Desktop / Web、2026-10-09）

### 29.1 表のマスの選択（スプレッドシートのように）

前は、マスを編集しているあいだに別のマスを押すと、すぐそのマスの編集が始まった（Radix のポップオーバーが押した瞬間に閉じ、
同じクリックで次のマスが開いていた）。編集を終えるつもりの 1 回目のクリックで、別のマスの編集が始まってしまっていた。

- **選んだマス**（枠で目立たせる）と、**編集しているマス**（ポップオーバー）を分けた（`TableView` の `selected` と `editing`、
  `ui/dbTableNav.ts`）。行が複数のまとまりに出るとき（マルチセレクト・人でまとめる）は、まとまりごとに別のマス。
- クリック：マスを押すとそのマスを選んで編集を始める（今までどおり）。ただし**別のマスの編集を終わらせたクリックは、編集を確定して
  押したマスを選ぶだけ**（チェックも切り替えない）。2 回目のクリック・Enter・文字の入力で編集が始まる。表の外（何もない所・
  棒）を押すと編集を確定し、選択も外す。
- キー（マスにフォーカスがあり、編集していないとき）：矢印で選択を動かす（端では止まる。閉じたまとまりの行は飛ばす）、
  Enter で編集（チェックは切り替え。Space も）、文字を打つと編集を始めてその文字を値の後ろに足す（数は数字・`.`・`-` だけ、
  セレクトは選択肢の検索の欄に入る）、Esc で選択を外す。⌘ / Ctrl / Alt つきのキーと IME の変換中のキー（`ui/ime.ts`）では
  始めない。Esc は表が使い、画面の Esc（メッセージに戻る・既読）は次の Esc から。
  - キーが効くのは**フォーカスのあるマス**（箱の `data-cell-focus` から読む）で、`selected` の状態には頼らない。Tab で
    入ったマス（クリックなし）もフォーカスが来た時点で選ばれるので（箱の `onFocus`）、そのまま Enter・文字で編集できる。
    Esc → Tab → 文字と打っても、前に選んでいたマスではなくフォーカスのあるマスを編集する。
  - マスの中のボタン・リンク（題名の「開く」、URL、関係の行）にフォーカスがあるときの Enter・Space・文字はそのまま
    （「開く」の Enter は行を開く。表は矢印と Esc だけ受ける）。「開く」はホバー中の行にだけ出るので（`display: none` の間は
    Tab が飛ばす）、Tab で届くのは行にポインタがあるとき。
- 編集中：Enter で確定、Esc で取り消し（保存しない）。どちらも選択はそのマスに残り、フォーカスもマスに戻る（続けて矢印で動ける）。
  別のマスのクリックや表の外の押下で終わった編集は、フォーカスを元のマスに戻さない（戻すとそのマスがまた選ばれるため）。
- 編集中のマスが画面から消えたとき（編集でまとまりが変わった・まとまりを閉じた・行を読み直した・列を隠した）は、
  エディタが閉じたと言う前に行ごと消えるので、表が `editing` と `selected` を外す（残っていると、どのクリックも選ぶだけ・
  キーも効かないまま、開き直すまで続いていた）。
- 「編集を終わらせたクリック」の印（`endedEdit`）は主ボタンの pointerdown だけで立て、クリックが来ない押し方（右クリック・
  押したまま別の場所で離す・タッチのスクロール）のあとに残らないよう、document の pointerup / pointercancel の次の
  ティックで下ろす（クリックが先にその印を読む）。
- 選択の移動は軽い：`Cell` は `React.memo` で、表から渡すコールバックは同じ関数のまま（最新の処理は ref 経由）なので、
  矢印やクリックでは選択が変わった 2 つのマスだけ描き直す（200 行 × 列でも）。フォーカスの移動は属性セレクタ 1 つで探す
  （`cellSelector`。キーは行 ID・プロパティ ID・まとまりの順で、読み戻せる）。`DatabaseView` の `ctx` も `useMemo` で、
  読み込み中の印の切り替えではマスを描き直さない。
- **保存はちょうど 1 回**：文字の編集は、外のクリック（ポップオーバーの `onInteractOutside`。入力欄が消えると blur が来ないことが
  あるので、それに頼らない）・Enter・blur のどれが先に来ても、最初の 1 つだけが保存する（`TextEditor` の `done`）。値が変わって
  いなければ保存しない。セレクト・日付・人は今までどおり選んだときに保存する。
- 行のページのプロパティの編集（`RowProperties`）は変えていない。
- テスト：`tests/dbUi.test.tsx`（外のクリックで 1 回保存して選ぶだけ・2 回目で編集・Esc で保存しない、編集中に押したチェックは
  選ぶだけ、矢印・Enter・入力・⌘ と IME のキー・Esc、Tab で入ったマスの Enter と文字、「開く」の Enter、右クリック・別の場所で
  離した押下のあとのクリック、まとまりから出た行の編集の終わり、DOM キーの読み戻しとセレクタ）、`tests/dbTableRender.test.tsx`
  （200 行の表で矢印・クリックが描き直すマスの数を `CellDisplay` の呼び出しで数える）。待ちはフェイクタイマー
  （`vi.advanceTimersByTimeAsync`。実時間で眠らない）。

### 29.2 サイドバーの検索の欄

**前からあったもの**：サーバの `GET /search/pages`（§8.1・§14.2。PGroonga で題名・本文・行のプロパティの文字を探し、読める
集合で絞る。行（`kind = row`）も返す。読めないページの題名はどこにも出ない）と、検索の画面の「ドキュメント」タブ
（`DocsSearch.tsx`、人・期間・「探す場所」）。⌘K（「移動」）にはページの題名だけ。ドキュメントの画面の中には検索の入口が
無く、検索の画面へ行くしかなかった。サーバの変更は要らない（新しいエンドポイントは作っていない。OpenAPI も変わらない）。

- ドキュメントのサイドバー（広い画面の左の木の上、狭い画面の木の一覧の上）に「ドキュメントを検索」の欄（`DocsSidebarSearch.tsx`）。
- 打つと、木の代わりに結果を出す：`/search/pages` に `limit = 8`。メッセージの検索の欄の「打つとすぐ結果」（`LiveSearch.tsx`）と
  同じく、打つのが 250 ms 止まってから聞き、IME の変換中は聞かない。古い言葉への遅れた答えは捨て、同じ言葉は覚えた答えを出す
  （木が変わったら覚えたものを捨てる：題名・移動・共有で答えが変わるため）。
- 1 件は、アイコン（データベース・行は表の記号）・題名・行なら「（データベース）の行」・抜粋の 2 行。題名と抜粋の当たった語に印。
  抜粋は改行が空白になって届くので、行の途中に残る見出しの `## ` は消す。
- キー：↑↓ で選ぶ、Enter は選んだもの（無ければ最初の結果）を開く。結果が無いときと最後の行「「…」の結果をすべて見る」は、検索の
  画面の「ドキュメント」タブを同じ言葉で開く（人・期間・「探す場所」はそこで）。Esc は欄を空にして木に戻す（画面の Esc は次から）。
  変換を確定する Enter や矢印では何もしない（`ui/ime.ts`）。
- 言葉は DocsView が持つ：結果からページを開いても欄と結果は残る（狭い画面で戻ったときも）。× で消すと木に戻る。
- 見つからない・読み込めないときは結果の場所に 1 行で出す（トーストは出さない）。

### 29.3 ページの中の ⌘F

ブラウザの検索で足りるかを先に確かめた。足りない：macOS のアプリの WKWebView には検索のバーが無く、さらにアプリは ⌘F / Ctrl+F を
メッセージの検索に使っている（`MainScreen` で `preventDefault`）ので、Web でもブラウザの検索は ⌘F では出ない。そこで作った。

- ページ（`DocPage`）を開いているとき、⌘F / Ctrl+F はページの右上に検索のバーを出す（`PageFind.tsx`）。メッセージの検索には
  届かない（document の capture で受けて止める）。データベースの横に開いた行のページは、フォーカスがその中にあるときだけ
  その行のバーを出す。モーダルのダイアログの下（アプリが `aria-hidden` のとき）では何もしない。ページを開いていないときの ⌘F は
  今までどおりメッセージの検索。
- 探す場所：表示のまま（閲覧）、見たままのエディタ、Markdown のモードでは右の見本（`data-find-root`）。大文字・小文字は区別しない。
  太字などで文字のノードが分かれていても当たり、段落・見出し・リストの項目・表のマスをまたいでは当たらない。閉じたトグルの中、
  入力欄（題名の欄・Markdown の入力欄）、スクリプトは探さない。データベースのページでは表のマスの文字も探す。
- 印は CSS Custom Highlight API（`::highlight(doc-find)` と `doc-find-current`）で付ける。ページの DOM を変えない（見たままの
  エディタの DOM は ProseMirror のもので、触ると壊れる）。この API が無いブラウザでは今の一致を選択にする（矢印と Enter で動かした
  ときだけ。編集中のカーソルは動かさない）。
- 「3 / 12」と数を出し（0 件は赤）、Enter / Shift+Enter・↓↑・⌘G / ⇧⌘G・バーの ∧ ∨ で次 / 前（端で回る）。今の一致が見えて
  いなければ、その位置を真ん中までスクロール。Esc か × で閉じて印を消す。
- ページが変わったら（人の編集が届いた・自分で打った・閲覧と編集の切り替え・トグルを開いた）、150 ms 止まってから数え直し、
  今の一致はその場所（か次の一致）のまま。
- 制限：題名は入力欄なので探さない（題名はサイドバーの検索で当たる）。Markdown のモードの入力欄の中は探さない（見本で探す）。
  全角・半角の違いはそのまま（`ａ` と `a` は別）。
- テスト：`tests/docsFind.test.tsx`（印のノードをまたぐ・ブロックをまたがない・飛ばす部分・日本語・重ならない数え方・回る、
  ⌘F がアプリの検索に届かない・数・Enter / Shift+Enter / ⌘G・IME の Enter・0 件・Esc で印が消える・変わったら数え直す・
  横の行のページとフォーカス・モーダルの下、サイドバーの欄：空なら木・打つのが止まってから 1 回・印・見出しの印を消す・Enter で
  最初・矢印・すべて見る・IME の確定・変換中は聞かない・Esc で木・0 件とエラー）。
- ブラウザで確かめた（自分の uvicorn 8049 と使い捨てのデータベース、Vite 1424、ヘッドレス Chrome 9446）：サイドバーで「設計」と
  打つとページと行が出て Enter・矢印で開く、閲覧と見たままの編集の両方で ⌘F が「1 / 5」（太字で分かれた語も 1 件）、Enter で 2 / 5、
  ⌘G、Esc で印が消える、メッセージの検索は開かない。表のマス（§29.1）も同じ画面で、外のクリックで 1 回だけ保存して選ぶだけ、
  2 回目で編集、矢印・Enter・入力・Esc。

## 30. Notion の操作感に近づける（第 3 段、2026-10-09 の監査と M154〜M157）

M144〜M151（§22〜§28）と §29 の後に、Desktop / Web の見たまま編集を Notion と並べて監査した（読んだもの：§22・§27〜§29、
CANVAS.md §4.2・§18.2、`apps/desktop/src/ui/` のエディタ一式、iOS / Android の読む画面と Markdown のツールバー。キーの応答は
本物の TipTap のスキーマを jsdom で組み立てた使い捨てのテストで確かめた）。結果と、そこから切った M154〜M157 をここに置く。
方言（保存の Markdown の書き方。CANVAS.md §4.2、§22.5）を変えるものと変えないものを分けるのがいちばん大事で、変えないものは
エディタだけの仕事、変えるものは 3 端末の字句解析と `canvas_markdown.json` のケースが要る。

**監査の表（ある / 一部 / ない）**

ファイルはすべて `apps/desktop/src/ui/` の下。

**A. ブロックとキーボード**

| Notion の操作 | 評価 | 違い |
| --- | --- | --- |
| Enter でブロックを分ける・作る、行頭の Backspace で前と結合・段落に戻す | ある | `pageEditorSchema.ts` PageKeys。見出しの途中の Enter は見出しが 2 つになる |
| Shift+Enter の改行 | 一部 | 何もしない（方言にブロック内の改行が無い。閲覧では隣り合う行を詰めて描くので、見た目は Enter が Notion の Shift+Enter に近い） |
| `/` メニュー | 一部 | 行のどこでも、日本語・英語・ローマ字で絞り込み、↑↓ Enter Tab Esc。アイコン・説明・グループ・プレビュー・最近使った物は無い |
| Markdown の打ち方の変換 | ある | `# `〜`#### `・`- `・`1. `・`[] `・`> `・```` ``` ````・`---`・`$$ `・`**x**`・`_x_`・`` `x` ``・`$x$`・`[文字](url)`・`:emoji:` |
| Tab / Shift+Tab の入れ子 | 一部 | リストの行だけ、段は 0〜2（チェックは 0〜1）。段落・画像を項目の下にぶら下げる入れ子は無い（方言が行ベース） |
| ブロックの選択モード（Esc・Shift+↑↓・↑↓・⌘A 2 回・Delete・⌘D・⌘⇧↑↓） | **ない** | Esc はエディタの blur。⌘A は 1 回で全文。⌘⇧↑↓ はある（`pageEditorBlocks.ts`）。画像・区切り線・埋め込みは NodeSelection で 1 つだけ選べる → **M154** |
| ⌘/ 「変換」 | 一部 | キーは無い。ハンドルのメニューの「変換」と `/` がある |
| 複数ブロックのコピー & ペーストで構造を保つ | ある | コピーは選択範囲の Markdown、貼り付けは Markdown として読む。HTML は `pagePaste.ts` |
| ⌘Z / ⌘⇧Z、空のブロックの案内、ハンドル ⋮⋮ と ＋、落とす位置の線 | ある | 列（横並び）は無い（方言に無い） |

**B. 行内**

| Notion の操作 | 評価 | 違い |
| --- | --- | --- |
| 選択時の浮くツールバー | **ない** | 上に固定のツールバー（`OverflowToolbar`）。下線・色・コメントは無い → M155 |
| @ で人・ページ・日付 | 一部 | `@` は人とグループだけ。ページは `[[`、日付は無い |
| `[[` ページのリンク、行内の数式、⌘B / ⌘I / ⌘E / ⌘K | ある | ⌘U（下線）は無い（方言に無い） |
| リンクのプレビュー / ブックマーク | 一部 | ページはチップ、キャンバスはカード。ふつうの URL はただのリンク |
| 文字の色・背景色、日付とリマインダー | ない | 方言に無い |

**C. ブロックの種類**

| 種類 | 評価 | 違い |
| --- | --- | --- |
| 見出し（トグル見出し） | 一部 | H1〜H3。トグル見出しは無い |
| To-do・箇条書き・番号・トグル・引用・区切り線・数式・データベースの埋め込み | ある | リストは 3 段まで |
| コールアウト | 一部 | 色はアイコンから決まる（`calloutTone`）。自分で選べない |
| コード | 一部 | 言語は属性として持つが、見たままで選ぶ UI・コピーのボタン・折り返し・ハイライトは無い |
| 表 | 一部 | マスの直接編集・行 / 列・揃え（§28.3）。列の幅・見出し列のオフ・マスの改行は無い（GFM に無い） |
| 画像 | 一部 | 貼り付け・ドロップ・選択。キャプション（alt）を書く UI・大きさ・揃えは無い |
| 動画・外部の埋め込み・ブックマーク・目次ブロック・列・同期ブロック・ボタン | ない | 目次は閲覧の右にだけ（見出し 3 つ以上） |

**D. ページの体裁・周り**

| Notion の操作 | 評価 | 違い |
| --- | --- | --- |
| アイコン | 一部 | 絵文字とカスタム絵文字。画像のアップロードは無い |
| カバー、フォント・小さな文字・全幅、ページのロック、お気に入り、コメント | ない | コメントは §13.2 Q7 の決定のまま |
| 題名をその場で編集、Enter で本文へ | 一部 | Enter は入力欄の blur だけ。本文の先頭で ↑ しても題名へ行かない → **M154** |
| プロパティ、パンくず、履歴、複製、削除 / ゴミ箱、テンプレート、ドラッグで並べ替え、⌘K / ⌘F、戻る / 進む | ある | 履歴は Notion の無料枠より多い |
| 最終更新、移動 | 一部 | 最終更新は閲覧だけ。「移動先」を検索して選ぶダイアログは無い |
| サイドバーの「＋ ページ」とその場の名前の変更 | 一部 | 木の中でその場で名前を変えられない（⋯ → 名前の変更） |

**E. 共同作業**：誰が見ている / 編集中のアバターは無い（キャンバスの `canvas_presence` をページに中継していない。§7.3・§22.9）。
ライブカーソルは設計上やらない（§22.10）。メンション・共有の通知はある、コメントは無い。

**F. スマホ**：閲覧は 3 端末で同じ方言の描画。編集は Markdown（§22.7）。M153（同梱した同じ TipTap を編集のときだけ WebView で出す）は
未着手。**この監査で挙げる Desktop の改善は、M153 がエディタを同梱する限りスマホにもそのまま乗る**（方言を足す物だけ、先に
「スマホは描画のみ」の段階が要る）。

**G. 手触り**：打鍵は 1 フレーム（§27.6、Notion と同等以上）。プレースホルダ・空のページの案内はある。ハンドルのフェード・`/` の
プレビューは無い。編集と閲覧で空行の高さと見出しの間隔が少し違う（§27.8）。**ショートカットの一覧にページのエディタのキーが無い**
→ **M154**。

**「Notion らしさ」にいちばん効く差分（順位つき）**

方言の不変条件（§27.2：開いて閉じただけなら 1 バイトも変わらない、触っていないブロックは `src` のまま）はすべて守れる。

| # | 差分 | 一行の設計 | 方言 |
| --- | --- | --- | --- |
| 1 | ブロックの選択モード | ProseMirror の NodeSelection を複数ブロックの範囲に広げた自前の選択（`BlockUnit` を単位に）。選んだブロックは `src` のまま動かす（M151 の移動と同じ判定）。Esc は 1 回目で選択、2 回目で囲み、3 回目で解除 | UI のみ |
| 2 | 選択時の浮くツールバー | 選択が空でなく IME でないとき `coordsAtPos` の上に小さな OverflowToolbar。「変換」はハンドルのメニューの TURN_INTO を再利用 | UI のみ |
| 3 | `/` メニューの仕上げ（アイコン・説明・グループ・最近・プレビュー、⌘/ で変換） | `SLASH_ITEMS` に icon / group / hint、メニューを 2 列に。最近使った物は端末の prefs | UI のみ |
| 4 | 編集の見た目を閲覧に揃える（空行・見出しの間隔・Shift+Enter） | エディタの CSS を `paragraphLayout` と同じ規則に。Shift+Enter は Enter と同じ。見出しの途中の Enter は後半を段落に | UI のみ |
| 5 | 題名と本文の行き来 | `TitleRow` と `PageEditor` の間に小さな handle（focusStart / focusTitle） | UI のみ |
| 6 | コールアウトの色とトグル見出し | `::: callout 💡 tone=blue`（無ければ今までどおりアイコンから）、`::: toggle ## 見出し`。古い端末では文字として見える（壊れない） | **方言** |
| 7 | コードブロックの道具（言語・コピー・折り返し） | 右上に言語のセレクトとコピー。ハイライトは依存を増やさないなら見送り | UI のみ |
| 8 | 画像のキャプション・幅・揃え | キャプションは alt の編集。幅・揃えは `![alt](attachment:<id>#w=60&align=center)` | キャプションは UI、幅・揃えは **方言** |
| 9 | URL のブックマーク（カード） | 1 行に URL だけの段落を `link_previews` のカード（`LinkPreviewCard`）で描く。本文は URL のまま | UI のみ |
| 10 | ページの気配（presence） | `canvas_presence` と同じ揮発フレーム `wiki_presence` を読める接続にだけ中継（§7.3） | サーバ + UI |
| 11 | カバー画像・全幅・小さな文字 | `wiki_pages.cover_attachment_id`・`cover_offset`・`layout`。描画は 3 端末 | サーバ + UI |
| 12 | @ でページも | `mentionCandidates` の下に `links.lookup` の結果を 3 件 | UI のみ |
| 13 | サイドバーのその場の名前の変更と「移動先」 | 木の行をダブルクリック / F2 でインラインの入力欄。「移動先」は `[[` と同じ検索の箱 | UI のみ |
| 14 | ショートカットの一覧にエディタのキー | `SHORTCUT_KEYS` に節を足す | UI のみ |
| 15 | 目次ブロック・ハイライト（任意） | `[[toc]]`、`==文字==` を 1 色のマーカー | **方言**（小） |

**マイルストーン（M154〜M157）**

| # | 名前 | 範囲 | 方言の変更 | スマホへの影響 | 見込み |
| --- | --- | --- | --- | --- | --- |
| **M154** | ブロックの選択とキーボード（Desktop / Web） | 上の 1・5・14：選択モード（Esc・Shift+↑↓・↑↓・⌘A 2 回・Delete・⌘D・⌘⇧↑↓・コピー / 切り取り / 貼り付け）、題名 ⇄ 本文、ショートカットの一覧。テスト：`pageEditorSchema.test.ts` に選択の範囲ごとの操作 | なし | なし（M153 で同梱すれば自動で乗る） | 2〜3 日 |
| **M155** | 浮くツールバーと `/` の仕上げ（**実装済み 2026-10-10、§30.2**） | 上の 2・3・4・12：選択のツールバー、`/` のアイコン・説明・グループ・最近・プレビュー、⌘/、編集の CSS を閲覧に揃える、Shift+Enter、見出しの途中の Enter、`@` にページ。テスト：`pageEditor.test.tsx` | なし | なし | 3 日 |
| **M156** | ブロックの仕上げ（方言の小さな拡張。**サーバ・Desktop / Web・共通のケースを実装 2026-12-03、§32**。iOS / Android の描画は残り） | 上の 6・7・8・9・15：`tone=`、`::: toggle ## 見出し`、コードの言語 / コピー / 折り返し、画像の alt / `#w=` / `#align=`、URL のカード、（任意）`[[toc]]`・`==…==`。`canvas_markdown.json`・`inline-format` にケース、取り込みも対応。DATA_MODEL.md・CANVAS.md §4.2・WIKI.md を更新 | **あり** | **描画のみ**を iOS / Android に。古いアプリでは文字として見える | Desktop 3〜4 日 + iOS 1〜1.5 日 + Android 1〜1.5 日 |
| **M157** | ページの体裁と気配（**サーバと Desktop / Web を実装済み 2026-12-03、§33**。スマホは次） | 上の 10・11・13：`wiki_presence`、カバー、全幅・小さな文字、木のその場の名前の変更、「移動先」。2026-12-03 の利用者の要望（「ドキュメント、Notion の使いやすさをできるだけ再現したい」）で、下の「やらないこと」から**お気に入り・フォント・ページのロック**を移し、監査 D の「最終更新」（編集中も）とギャラリーのページカバーも足した。サーバ：移行 0142（`cover_attachment_id`・`cover_offset`・`full_width`・`small_text`・`font`・`locked`・`wiki_favorites`）、presence の中継（読める接続だけ、45 秒で消える）、OpenAPI | なし | カバーの描画と「編集中」の 1 行、ロック、お気に入り | サーバ 1.5 日 + Desktop 2 日 + スマホ 1 日 |
| M153（既定の計画） | スマホの見たまま編集 | §22.7 のまま（M153a 試作 → M153b iOS → M153c Android）。同梱するエディタに M154〜M156 の分が入る。ブリッジの `command` に選択モードとツールバーの状態を含める | なし | 本体 | 各 OS 1.5〜3 週 |
| M158（任意、要望が出てから） | 列・日付のメンション・ハイライトの色 | 列は `::: columns` の中に `::: column`、日付は `<@date:2026-10-12>` | あり | 描画 | 未見積 |

**推奨の順番**：M154 → M155 → **M153a（試作と判定）** → M156 → M153b / M153c → M157。

- M154・M155 は Desktop だけで安く、M153 が同梱するエディタの「中身」なので先に済ませる。
- M153a の試作は方言を変えないうちに（往復のコーパスのテストが安定しているうちに）やる。判定が出れば M156 の「スマホは描画のみ」が
  短く済む。
- M156 は 3 端末の字句解析が揃って初めて意味がある（古い端末に `tone=blue` の文字が見える期間を短くするため、3 端末同時に出す）。
- M157 はサーバの移行を伴うので、取り込み済みの本番データで確かめてから。presence はキャンバスの実装の写しで済む。

完了の条件は §22.9 と同じ。M156 は `canvas_markdown.json` の新しいケースが 3 端末で通ること、往復のコーパスで 100%。

**やらないこと**

| やらないこと | 理由・代わり |
| --- | --- |
| ライブカーソル・同時編集（CRDT / Yjs） | §22.10 のまま。Markdown のままマージする設計と両立しない。presence（M157）で「誰が編集中か」は見える |
| 同期ブロック | 別のページの一部を参照する実体が方言にも DB にも無く、展開・権限・マージの作り直しになる。ページのリンクのチップとデータベースの埋め込みで足りる |
| 列のレイアウト | `::: columns` は囲みの入れ子の上限（2 段）と衝突し、3 端末の描画（狭い画面では縦に戻す）が大きい。画像の幅と揃え（M156）でだいたい足りる。要望が出れば M158 |
| 文字の色・背景色（複数色） | 方言に無く、Markdown の可搬性（書き出し・AI・検索）を損なう。1 色のハイライト `==…==` だけを任意で（M156） |
| 下線（⌘U） | 方言に無い。太字・斜体・取り消し線で足りる |
| ボタン・パンくずのブロック・テンプレートボタン・自動化 | 研究室の用途に無い（操作ボタンは M143 がある）。テンプレートはページそのものがある |
| 外部の埋め込み（YouTube・Google マップ・Figma など） | CSP と追跡の都合（CANVAS.md §4.2 で外部の画像も描かない）。URL のカード（M156）で代える |
| 表の列の幅・見出し列・マスの改行 | GFM に無い（保存できない）。幅を端末ごとに覚えても他の人に伝わらない。大きな表はデータベースに |
| 任意のブロックの下への入れ子 | 方言のリストが行ベースで平ら。3 端末の字句解析と `lists.json` の作り直しになる。トグル・コールアウトの中に置けることで代える |
| ページへのコメント | §13.2 Q7 の決定のまま。要望が出たら範囲でなくページ単位から |
| ~~ページのロック~~ | 2026-12-03 の利用者の要望で M157 に移した（§33.4）。それまでは権限（閲覧 / 編集 / フル）と履歴の復元で代えていた |
| ~~お気に入り・フォント（セリフ / 等幅）~~ | 2026-12-03 の利用者の要望で M157 に移した（§33） |
| 画像のアイコン（アップロード） | カスタム絵文字に画像を登録すれば同じことができる |
| Markdown のモードの廃止 | 往復できない書き方の逃げ道として残す（§22.6） |

### 30.1 M154 の実装（ブロックの選択とキーボード：Desktop / Web、2026-10-09）

上の M154 の範囲のうち、選択モード・題名 ⇄ 本文・ショートカットの一覧。方言・サーバ・API・スマホの変更なし、新しい依存なし。
§27.2 の不変条件（触っていないブロックは `src` のまま、動かした / 複製した / 貼ったブロックは M151 の規則）はそのまま守り、
テストで固定した。Shift+Enter = Enter と見出しの途中の Enter は M155（上の 4 と一緒に）。

**部品**

| ファイル | 役目 |
| --- | --- |
| `ui/pageEditorSelection.ts` | `BlockSelection`（ProseMirror の Selection の自前の派生：1 つの入れ物（ページ・コールアウト・トグル）の隣り合うブロックの範囲。アンカーのブロックと先頭のブロック、`content()` / `replace()` / `map` / JSON / 履歴の栞）、Esc・↑↓・Shift・⌘A・Enter・Delete・⌘D・文字キー・Shift+クリックのプラグイン、選んだブロックへの装飾、`pasteAfterBlocks` |
| `ui/pageEditorSchema.ts` | その拡張を組み込む。↑ で本文の最初の行から題名へ、← で先頭から題名へ、ページの先頭の Backspace は何もしない。`sliceMarkdown`（コピーの text/plain） |
| `ui/pageEditorBlocks.ts` | `takeOut` を公開。⌘⇧↑ でリストでないブロックがリストの項目を子ごと飛び越える（前は子だけを越えて項目を割っていた） |
| `ui/PageEditor.tsx` | Esc を拡張に渡す（画面の Esc には届かない）、blur で選択を解除、ブロック選択中の貼り付けは下に、Shift + ⋮⋮ で範囲を広げる、ハンドルのメニューに「選択」（Esc）と「複製」に ⌘D、`focusStart` / `onTitle` |
| `ui/DocPage.tsx` | 題名の Enter → 本文の先頭（閲覧中なら編集を開いて先頭。Markdown のモードは入力欄の先頭）、本文の ↑ → 題名の末尾 |
| `ui/Dialogs.tsx`・`i18n/*` | ショートカットの一覧に「ドキュメントの編集」の節（ja / en / zh） |
| `styles.css` | `.pe-selected`（アクセントの 14% の塗り。囲み・表・画像・区切り線・コードは枠も） |

**キー**（ブロックを選んでいるとき。文字のカーソルは ProseMirror の `ProseMirror-hideselection` で隠す）

- **Esc**：文字を編集中は、カーソルのあるいちばん内側のブロックを選ぶ（リストの行はその下の深い行ごと：ハンドル・⌘⇧↑↓ と同じ単位）。
  コールアウト・トグルの中なら、もう一度で囲み。いちばん外で押すと解除してエディタを離れる（前と同じく、次の Esc は画面のもの）。
- **↑ / ↓**（← / → も）：ページの順に前 / 次のブロック（親の行の次はその子の行）。囲みの最初のブロックで ↑ は囲みそのもの、
  最後のブロックで ↓ は囲みの次のブロック。ページの端では止まる。
- **Shift+↑ / ↓**：先頭だけを動かして広げる / 縮める。囲みの外へは出ない。リストの項目は子ごと 1 歩（子が既に入っているので）。
  **Shift+クリック**（本文・⋮⋮）：そのブロックまで（アンカーの入れ物まで持ち上げる。別の囲みの中なら何もしない）。
- **⌘A**：1 回目はブロックの文字、2 回目（文字が全部選ばれているとき・ブロック選択中）はページの全ブロック。
- **Enter**：先頭のブロックの末尾から編集（トグルは見出しの末尾、コールアウト・引用・表は中の最後の文字。画像・区切り線・
  埋め込みは NodeSelection のまま）。**文字を打つ**（IME の始まりも）と同じ場所から編集してその文字が入る（画像などの後なら
  下に新しい行）。何も置き換えない。
- **Backspace / Delete**：選んだブロックを消す（1 回の取引、⌘Z 1 回で元のバイトと選択が戻る。囲みが空になれば空の行が残る）。
- **⌘D**：下に複製（正規の形、チェックの隠れた印は元にだけ。複製を選んだ状態に）。
- **⌘⇧↑ / ↓**：M151 の移動（`selectedUnit` がブロック選択の範囲をそのまま単位にする）。選択は一緒に動く。
- **⌘C / ⌘X**：ProseMirror のクリップボード。text/html はブロックの HTML、text/plain は Markdown で、**触っていないブロックは
  `src` のバイトのまま**（コピーの text/plain は文字の範囲でも同じ関数：行の一部は正規の形）。⌘X は取り出す。
- **⌘V**：ブロック選択中は選んだブロックの**下に**貼る（置き換えない）。貼ったブロックは新しいノード（正規の形）で、選んだ状態に。
  クリップボードが行の一部の文字なら段落にして貼る。
- **Tab**：何もしない（フォーカスを失わない）。⌘Z・⌘B などはそのまま。
- 編集に戻る：Enter・文字・クリック（ProseMirror が文字の選択にする）・エディタの外のクリックや題名へのフォーカス（blur で
  最初のブロックの先頭のカーソルに）。選択だけでは本文を書き出さない（書き出しは文書が変わったときだけ）。
- **題名 ⇄ 本文**：題名の Enter は保存して本文の先頭（最初の文字の位置。空の本文は空の行）。閲覧中の題名の Enter は編集を開いて
  先頭。本文の最初の行で ↑（`endOfTextblock("up")`：見た目の最初の行）、または先頭で ← は題名の末尾。ページの先頭の Backspace
  は何もしない（見出し・リストの行を段落に戻すのは前のまま）。

**描き方と性能**：選んだブロックだけにノードの装飾（`pe-selected`）を付ける。装飾の計算は選択がブロック選択のときだけ（文字を
打っているあいだは `instanceof` 1 回で終わる。§27.6 の教訓）。⌘A で全部を選ぶと 1 回だけブロックの数ぶん作る。DOM の選択は
ブロックの範囲（`anchor` / `head` はブロックの前後）なので ⌘C がブラウザに届く。

**テスト**

- `tests/pageEditorSchema.test.ts`（74、M154 は 11）：Esc の 3 段と解除・装飾の数・`visible`、↑↓ の順と囲みの出入り、Shift の
  広げ方（項目ごと）と縮め方・囲みの外へ出ない・Shift+クリックの持ち上げ、⌘A の 2 段、Enter / 文字 / 画像 / トグル / コールアウト、
  Backspace と Delete（CRLF の本文で消した行以外のバイト、⌘Z で選択も戻る、空になったコールアウト）、⌘D（`*   ` の元は
  そのまま、隠れた印は複製しない、2 回）、⌘⇧↓↑ と選択の追従、コピー（`src` のバイト）→ 貼り付け（正規の形、下に）→
  切り取り（元のバイトに戻る）→ ⌘Z、行の一部のコピーの貼り付け、コールアウトの中の切り取り、マージをまたぐ選択、JSON と栞。
- `tests/pageEditor.test.tsx`（20、M154 は 5）：題名の Enter → 本文の先頭、↑ / ← → 題名の末尾、閲覧中の題名の Enter、
  Esc・矢印・⌘A で保存しない、blur で解除、Delete は消した行だけ保存、先頭の Backspace、ショートカットの一覧。
- ブラウザ（自分の uvicorn 8047 と使い捨てのデータベース、Vite 1422、ヘッドレス Chrome 9444。CDP の鍵のイベントで）：
  Esc（行・項目と子・コールアウトの中 → コールアウト → 解除）、↑↓、Shift+↓ ×2、⌘A の 2 段（21 ブロック）、Enter、文字の入力、
  ⌘D と Delete、⌘⇧↑、題名の ↑ / Enter（閲覧中の Enter も）、ハンドルのメニューの「選択」、⌘C（OS のクリップボードに `src` の
  バイト）→ ⌘V ×2（下に、選んだ状態）→ ⌘X（正規の形）→ ⌘Z を、ライト / ダークで。保存された本文の差分は、打った 1 行と消した
  2 行だけ（ほかの行は 1 バイトも変わらず）。コピー → 貼り付け → 切り取り → ⌘Z で元に戻したページは版が進まなかった（書き出す
  ものが無い）。ヘッドレス Chrome では ⌘C / ⌘V / ⌘X を編集コマンド（CDP の `commands`）と一緒に送らないと何も起きない
  （macOS の鍵の変換が無いため。ブラウザ本体では不要）。

**制限**

- 選択は 1 つの入れ物の中の連続した範囲だけ（コールアウトの中の行とその外の行を一緒には選べない。Shift+クリックは
  アンカーの入れ物まで持ち上げる）。離れたブロックの複数選択は無い。
- 矢印は囲み（コールアウト・トグル）の中へ入らない（↓ は囲みを飛び越え、↑ は囲みそのものを選ぶ。中へは Enter か クリックから）。
- ⌘V は Markdown / HTML として読み直すので、貼ったブロックは正規の形（M151 の複製と同じ。元の `src` はコピー元にだけ残る）。
  3 段目の囲みを貼ったときの扱いは §27.8 のまま。
- 貼り付け・切り取りを 500 ms 以内に続けると ProseMirror の履歴が 1 つにまとめる（⌘Z で両方戻る。打鍵と同じ規則）。
- Markdown のモードでは題名の Enter で入力欄の先頭へ行くが、入力欄の先頭の ↑ で題名へは戻らない（CanvasEditor はキャンバスと
  共用なので触っていない）。
- ブロック選択中の ⌘B などは選んだ範囲の全文字に効く（ProseMirror の既定）。ドラッグ（選んだブロックを引きずる）は
  ProseMirror の既定のまま（確かめていない）。
- Shift+Enter = Enter、見出しの途中の Enter、`/` のアイコンと説明、浮くツールバーは M155（§30.2）。

### 30.2 M155 の実装（浮くツールバーと `/` の仕上げ：Desktop / Web、2026-10-10）

上の M155 の範囲（2・3・4・12）。方言・サーバ・API・イベント・スマホの変更なし、新しい依存なし。§27.2 の不変条件
（触っていないブロックは `src` のまま、編集した行だけ正規の形）はそのまま守り、それぞれテストで固定した。

**部品**

| ファイル | 役目 |
| --- | --- |
| `ui/pageEditorToolbar.tsx` | 浮くツールバー（`SelectionToolbar`）と出す / 出さないの規則（`toolbarState`、純粋な関数）、「変換」のリスト（`TurnIntoList`）、変換の実行（`turnBlocks`・`setKind`・`turnRange`）、数式にする（`wrapMath`・`mathSelectable`）、`/` と「変換」の項目のアイコン（`slashIcon`、lucide）、ブロックの種類（`kindOf`） |
| `ui/docEditor.ts` | `/` の項目に説明（`hint`）・節（`group`）・英語名と別名（`words`：h1・todo・img・bulleted・formula・hr …）、節に分ける `slashSections`、この端末の「最近使ったもの」（`readSlashRecents` / `rememberSlashKey`：localStorage `taylis.docs.slashRecents`、新しい順に 5 件） |
| `ui/pageEditorSchema.ts` | 見出しの途中の Enter（後半は段落）と先頭の Enter（上に空行）、Shift+Enter = Enter、⌘/（`host.turnMenu`）、リストの印のプラグインが読む側で新しいリストになる行に `data-group-start` |
| `ui/PageEditor.tsx` | ツールバーの状態（選択・IME・ポインタ・Esc・blur）、「変換」のメニュー（⌘/ と「変換 ▾」）、`/` メニューの節と最近、`@` のページ、⌘/ をアプリに渡さない |
| `ui/DocPage.tsx`・`styles.css` | 編集の見た目を閲覧に揃える（下の「見た目」） |
| `ui/Dialogs.tsx`・`i18n/*` | ショートカットの一覧に ⌘/・Shift+Enter・文字の選択（ja / en / zh） |

**浮くツールバー**

- 1 つのテキストブロックの中で文字を選ぶと、選択の最初の行の上に左端を揃えて出る。上の固定の書式の行に重なるところでは
  選択の最後の行の下。エディタの包みの中の絶対配置なので、スクロールしても文字と一緒に動く。ポインタで選んでいるあいだは
  出さず（document の mouseup で出す）、IME の変換中（compositionstart から）・ブロック選択（M154）・アトムの選択（画像
  など）・複数ブロックにまたがる選択・カーソルだけのときは出さない。フォーカスが外れると消える（ツールバー自身やエディタの
  箱へ移るときは残る）。
- ボタン：「変換 ▾」（ハンドルのメニューと同じ `TURN_INTO`：テキスト・見出し 1〜4・箇条書き・番号・チェック・引用・
  コールアウト・トグル・コード・数式。囲みが 2 段のところではコールアウト・トグルを出さない）、太字・斜体・取り消し線・
  コード（押された状態を表示）、数式にする（選んだ文字をそのまま TeX にして `$…$` のアトムに。前後の空白は外に残す。文字だけの
  選択で、`$` も改行も含まないときだけ）、リンク（⌘K の箱をそのまま）。コードブロック・数式のブロック・生の Markdown の中では
  「選択した文字をコピー」だけ（マークが無い）。表のマス・トグルの見出し・引用の中ではマークだけ（それ自身が変換できる
  ブロックでない）。
- Esc は 1 回目でツールバーを隠す（選択を変えるまで出ない）、2 回目で M154 のブロック選択。⌘B / I / E / K はそのまま効く。
  上の固定の書式の行も残す。
- 「変換」は選んでいた文字をそのまま残す（コールアウト・トグルにしたときは 1 つ内側に写す）。

**⌘/ と「変換」のリスト**

- ⌘/（Ctrl+/）はカーソルの行（ページ・コールアウト・トグルの直下の行の種類のブロック。表のマス・引用・トグルの見出しでは
  何もしない）、またはブロック選択（M154）の範囲に「変換」のリストを出す。今の種類にチェックと最初のフォーカス、↑↓ Home End、
  Enter、Esc。
- 複数のブロックを選んで変換すると、行の種類はそれぞれの行に、コールアウト・トグルは全部を 1 つに包む（トグルは最初の行が
  見出し、残りが中身。中身が無ければ空の行）。カーソルだけなら元の位置に戻し、ブロック選択からは最後のブロックの末尾。
- ⌘/ はアプリのショートカットの一覧に届かない（⌘K と同じく止める。ブラウザで確かめた）。

**`/` メニュー**

- 各項目にアイコン（lucide）と 1 行の説明、節（基本・リスト・メディア・埋め込み・高度）。何も打っていないときは「最近使ったもの」
  （この端末の localStorage、新しい順に 5 件、サーバには送らない）が先頭。絞り込みは日本語の表示名・英語名・別名（h1・todo・
  img・bulleted・formula・hr …）。↑↓ Enter Tab Esc は前のまま、長いときは選んだ行を見えるところへ。IME の変換中は反応しない
  （`ime.ts`）。Markdown のエディタの `/`（平らな一覧）は変えていない。

**`@` にページ**

- `@` の候補は人とグループの下に、`[[` と同じ検索（`links.lookup`）の結果を 3 件（「ページ」の見出しつき）。選ぶと `[[` と同じ
  ページのリンクのチップ（`[題名](page:id)`）。`[[` はそのまま。

**見た目を閲覧に揃える**

- 閲覧（`CanvasBody` / `MessageBody`、`paragraphLayout`）と同じ余白をエディタの CSS に書いた：
  - 空行：文字の行のそばの空行は閲覧の段落の間の隙間（`mt-2.5` = 0.625rem）。高さ 0 の段落の上の margin として持たせ、
    ProseMirror が置く `<br>` を隠す（行ボックスを持たないので margin が貫通する）。これで空行が続いても 1 つの隙間、見出しや
    リストの前の空行はそれらの margin と重なる（閲覧の `mt-2.5` / `mb-2.5` と同じ）。文字でないブロック同士の間の空行（見出しと
    リスト、区切り線とコールアウト）・コールアウトやトグルの中だけの空行・最初の行の空行は閲覧と同じ実体のある 0.625rem の箱
    （`h-2.5`）。カーソルのある空行は 1 行ぶん（カーソルとプレースホルダのため）。
  - 見出し：`margin: 1rem 0 0.25rem`、行の高さは閲覧の text-2xl / xl / lg のまま（2rem・1.75rem・1.75rem。Tailwind v4 では
    `leading-tight` より大きさの行の高さが残る。Chrome で測った）。囲みの最初のブロックは margin-top 0。
  - リスト：印は閲覧の `pl-6`（24px）の中。字下げは 1 段 24px、番号は文字の 4px 手前で終わる。まとまり（連続した行）の上下に
    0.125rem、チェックは 0.25rem、箇条書きと番号が上の段で切り替わるところは読む側（`listGroups`）と同じく 0.125rem（リストの
    印のプラグインが `data-group-start`）。チェックボックスは 2px 内・1rem・文字との間 0.5rem。
  - 区切り線は margin 0.75rem（閲覧の `my-3`。前後の空行の margin と重なる。クリックの当たりは擬似要素で広げる）、コールアウトは
    padding 8px 14px・gap 0.625rem、トグルは margin 0.25rem・見出しの上下 2px、表・引用・コードは前のまま（閲覧と同じ）。画像・
    埋め込みの外側の余白は 0（中の部品が閲覧と同じ余白を持つ）。
  - 本文の始まり：編集の書式の行を閲覧の最終更新の行の場所に収める（`mt-[3px]`、エディタの上の padding 0）。
- 測った数（Vite の開発ビルド、ヘッドレス Chrome 155、幅 708px のページ。題名の下端から各ブロックの上端まで、閲覧 / 編集 / 差）：
  - M154 まで：最初の段落 82 / 123 / **+41**、見出し 2 230 / 363 / **+133**、チェック 432 / 588 / +156、コールアウト 648 / 868 /
    **+220**、表 798 / 1038 / +240、最後の行 915 / 1242 / **+327**。文字の x は 24 / 26、リストの文字は 48 / 50。
  - M155：最初の段落 82 / 83 / +1、見出し 2 230 / 231 / +1、リスト 274 / 275 / +1、チェック 432 / 433 / +1、引用 506 / 507 / +1、
    コード 552 / 553 / +1、区切り線 617 / 618 / +1、コールアウト 648 / 649 / +1、トグル 748 / 749 / +1、表 798 / 799 / +1、
    数式 875 / 876 / +1。文字の x は 24 / 24、リストの文字は 48 / 48。数式のブロックの後だけ +48（編集では TeX の欄と描画の
    両方を出すため。下の制限）。
- Shift+Enter は Enter と同じ（方言にブロックの中の改行が無い。ページの Enter で扱わないところはエディタの Enter：コードの中では
  改行）。見出しの途中の Enter は後半を段落に（見出しが 2 つにならない）、末尾の Enter は段落（前から）、先頭の Enter は上に
  空行（見出しの `src` はそのまま、改行の種類も）。

**テスト**

- `tests/pageEditorSchema.test.ts`（82、M155 は 8）：出す / 出さないの規則（1 ブロックの中の文字・カーソルだけ・IME・複数
  ブロック・ブロック選択・画像、コードは「コピー」だけ、マス・トグルの見出し・引用はマークだけ、コールアウトの中は変換も）、
  太字と数式にするが編集した行だけ正規の形で他の行は 1 バイトも変わらない（空白は外、アトムや `$` を含む選択は断る）、⌘/ が
  ホストに届く・`turnRange`・`kindOf`、「変換」（選択を保つ、2 ブロックを 1 つのコールアウトに、トグルの見出し、箇条書き・引用、
  3 段目は断る）、`/` の節（順番・絞り込み・最近 5 件・この端末の壊れた値）、見出しの Enter（途中・末尾・先頭、元に戻す）、
  Shift+Enter（段落・項目・コードの中）。
- `tests/pageEditor.test.tsx`（26、M155 は 6）：文字を選ぶとツールバー、太字の保存はその行だけ、Esc で隠す → ブロック選択、マスでは
  マークだけ、「変換 ▾」→ 見出し 2 で選択が残る、⌘/ → 見出し 3・ブロック選択の 2 行 → 1 つのコールアウト（CRLF の本文で
  それぞれの行の改行はそのまま）、`/` の節と説明・「todo」の絞り込み・最近、`@` のページ（人が先）、閲覧と編集の余白
  （`styles.css` の `.page-editor` の規則を jsdom に入れ、閲覧の Tailwind のクラスの値と比べる：空行の margin / 箱、見出し、
  リスト、チェック、区切り線、コールアウト、引用、表、トグル、行の高さ）、ショートカットの一覧。
- ブラウザ（自分の uvicorn 8047 と使い捨てのデータベース、Vite 1422、ヘッドレス Chrome 9444、CDP）：ドラッグで選ぶとツールバーが
  選択の上に（左端が揃う）、太字、Esc ×2、Shift+→ で選んでリンクの箱 → リンク、「変換 ▾」→ 見出し 3（選択が残る）、コードの中は
  「コピー」だけ、マスはマークだけ、ページの上端近くでは下に出る、IME（`Input.imeSetComposition`）で消える、`/` の節と「todo」と
  最近、⌘/ → 見出し 2 → 入力、見出しの途中の Shift+Enter、`@設計` → ページ → チップ、数式にする、をライト / ダークで。上の
  測った数（閲覧と編集の同じ幅のスクリーンショット）。保存された本文の差分は編集した 4 行と足した 4 行だけ（他の行は 1 バイトも
  変わらず）。
- `npx tsc --noEmit`・vitest 全体・`npm run build`：`PageEditor` のチャンク 109.6 kB（gzip 34.0 kB。M154 は 109.4 kB、M151 は
  88.0 kB）。遅延読み込みのまま、メインのバンドルには入らない。

**制限**

- 「ページにする」（選んだ文字で子ページを作る）は入れていない（子ページの作成はダイアログを通る）。
- ツールバーは 1 つのテキストブロックの中の選択だけ。複数ブロックにまたがる選択では出ない（⌘B などのキーは効く）。
- 数式のブロックは編集では TeX の欄と描画の両方を出すので閲覧より高い（上の +48）。数式のブロックから下は閲覧と編集でその分ずれる。
- 「最近使ったもの」は端末ごと（localStorage）で、何も打っていないときだけ出す。
- 空行はカーソルを置くと 1 行ぶんに伸びる（その下が 18px 動く）。隣り合う空行は margin の貫通で 1 つの隙間になるので、2 行目
  以降の空行はカーソルを置くまで見えない（↑↓ で通ると現れる）。
- ⌘/ はエディタの中ではアプリのショートカットの一覧（⌘/）を奪う。エディタの外では今までどおり。
- ヘッドレス Chrome では背景のタブに描画のフレームが来ず、TipTap の `focus()`（requestAnimationFrame 待ち）が動かない：確認の道具は
  CDP の `Page.bringToFront` を要る（アプリの変更はしていない）。

### 30.3 M153a：同梱エディタと橋（Desktop / Web の成果物、2026-10-10）

§22.7 の（B）の第 1 段（3 つのうちの 1 つ目）。Desktop / Web のページエディタ（`PageEditor.tsx`）を AppController・Store・API から
切り離し、同じエディタを 1 つの HTML + JS + CSS に束ねて `apps/shared/mobile-editor/dist/` に書き出す。iOS（M153b）と Android
（M153c）はこの成果物を WKWebView / WebView に入れ、ここで決めた橋（JSON のメッセージ）で話す。方言・サーバ・API・イベントの
変更なし。§27.2 の不変条件（開いて閉じただけなら 1 バイトも変わらない）は橋を通しても同じテストで守る。判断は ARCHITECTURE.md D28。

**部品**

| ファイル | 役目 |
| --- | --- |
| `ui/pageEditorEnv.tsx` | エディタが周りに求めるもの `PageEditorEnv`（人とグループ・カスタム絵文字・アトムの描画（ページのチップ・絵文字・画像・埋め込み・コールアウトのアイコン・ページのアイコン・絵文字ピッカー）・コピー・エラー・画像のアップロード / ネイティブのピッカー・ツールバーの位置・読み取り専用・自動フォーカス）と、保存の状態機械の見え方 `PageEditorSink`（`text`・`textRevision`・`canReplace`・`subscribe`・`edit`・`flush`・`compositionEnded`）。型だけ（React もアプリも読まない） |
| `ui/pageEditorDesktopEnv.tsx` | Desktop / Web の実装（controller と store）。`PageLinkChip`・`CanvasImage`・`DatabaseEmbed`・`CustomEmojiImage`・`EmojiPicker`・`PageIcon`・`inline()` はここから描く（`PageEditor.tsx` はもう読まない） |
| `ui/PageEditor.tsx` | `controller` / `saver: CanvasSaver` の代わりに `env` / `saver: PageEditorSink`（`CanvasSaver` は構造的に `PageEditorSink`）。ハンドルに `focus`・`blur`・`insertImage`・`command`・`revealCaret`。書式の行を画面の下（`env.toolbar: "bottom"`、キーボードの上）に置ける。`/` の「子ページ」「データベース」「埋め込み」は `links` にその機能があるときだけ出す。メニューと箱の高さは `visualViewport`（キーボードが残した分） |
| `ui/DocPage.tsx`・`CanvasEditor.tsx` | `desktopPageEditorEnv(controller)` を組み立てて渡す。`DocEditorLinks.createChild` は任意に |
| `src/styles.css` → `src/app.css` | Tailwind の読み込み（`@import "tailwindcss"`）だけを styles.css に残し、トークン・テーマ・部品の規則を app.css に移した（Desktop の CSS の出力は 1 バイトも変わらない。`tests/theme.test.ts`・`pageEditor.test.tsx` は app.css を読む）。同梱のエディタの `mobile.css` は `@import "tailwindcss" source(none)` + `@source`（エディタのファイルだけ）+ app.css |
| `apps/shared/mobile-editor/src/bridge.ts` | 橋の契約：メッセージの型、transport の検出（iOS / Android / なし）、受け取りの検証と待ち行列、`window.taylisEditor`、ページのエラーを `log` に。依存なし（Swift / Kotlin が写す仕様そのもの） |
| `apps/shared/mobile-editor/bridge_messages.json` | すべてのメッセージの例と、断る例。`tests/mobileEditorBridge.test.ts` が読み、iOS / Android のテストも同じものを読む |
| `mobile-editor/index.html`・`main.tsx`・`mobile.css`、`vite.mobile-editor.config.ts` | 第 2 のビルド（`npm run build:mobile-editor`。root は `mobile-editor/`、出力は `../shared/mobile-editor/dist`）。1 つの classic script（module でない：`file://`・独自スキームでも読める）、CSP の差し込み、KaTeX の同梱（フォントは woff2 だけ `fonts/`）、辞書の刈り込み（下） |
| `src/mobileEditor/bridgeEnv.tsx` | `BridgeDirectory`（人・ページ・絵文字・画像の URL。`needPages` → `providePages` の待ち合わせ）、`BridgeSink`（`changed` を出す、`replace` を入れる / 保留する）、`bridgePageEditorEnv`（チップ・画像・埋め込みのカード・簡単な絵文字ピッカー） |
| `src/mobileEditor/MobileEditorApp.tsx` | メッセージ → 動作（`load` は新しいエディタ、`requestBody` は同じタスクの中で答える）、`ready`、`height` |
| `src/mobileEditor/devHarness.ts` | `?dev=1`：ネイティブの代わり（見本のページ・人・絵文字・ページの検索・写真）と、計測の入口（`window.__taylis`） |

**成果物**（`apps/shared/mobile-editor/dist/`、生成物。コミットしない。CI の desktop ジョブが作れることを確かめる）

```text
index.html      <meta http-equiv="Content-Security-Policy">、<script defer src="./editor.js">、<link href="./editor.css">
editor.js       1,483 KB（gzip 445 KB、brotli 371 KB）：React・TipTap / ProseMirror・KaTeX・エディタ一式・絵文字の表・刈り込んだ辞書
editor.css      72 KB（gzip 13 KB）：app.css のトークンと規則 + エディタが使う Tailwind のユーティリティ + KaTeX
fonts/          KaTeX の woff2 20 個（296 KB）
```

- 相対パス（`./`）なので、どのスキーム・どのディレクトリからでも読める。`editor.js` の大半は Desktop の `RichEditor` チャンク
  （TipTap、369 KB / gzip 118 KB）・KaTeX（259 KB / gzip 78 KB）・絵文字の表（`emojiData.ts` 333 KB：`:name:` の判定・変換と
  コールアウトのアイコンの検索に使う）・React で、エディタ自身は Desktop の `PageEditor` チャンク（110 KB / gzip 34 KB）と同じ。
  API クライアント・Store・画面・ルーターは入らない（`fetchBlob` などが無いことをテストしていないので、ビルドの後に
  `grep` で確かめた）。
- **辞書の刈り込み**：`src/i18n/{ja,en,zhHans}.ts`（3,200 の文言 × 3 言語 = 550 KB）は、このビルドではチャンクに入った
  モジュールが文字列リテラルで名指すキー（`t("docs.wysiwyg.raw")`・`label: "docs.slash.h1"`）だけに切り詰める
  （`prunedDictionaries`：`transform` で印に置き換え、`renderChunk` で `chunk.moduleIds` の元のファイルを読んで集める）。
  エディタは動的なキーを使わない。使う人は plugin に例外を書く。
- **CSP**（index.html に差し込む）：`default-src 'none'; script-src 'self' taylis-editor:; style-src 'self' taylis-editor: 'unsafe-inline'
  (React と KaTeX の style 属性); img-src 'self' taylis-editor: data:; font-src 'self' taylis-editor:; connect-src 'none'; base-uri 'none';
  form-action 'none'`。エディタは自分では一切通信しない。アクセストークンは JS に渡さない。

**組み込み方**（M153b / M153c の入口。ここで決めたことは橋と同じく契約）

| | iOS | Android |
| --- | --- | --- |
| 置き場所 | `dist/` をそのままアプリのバンドルに（フォルダの参照。`editor/` などの名前で） | `dist/` を `app/src/main/assets/editor/` に |
| 読み込み | `WKURLSchemeHandler` を `taylis-editor` に登録し、`taylis-editor://app/index.html` を `load`。handler は `index.html`・`editor.js`・`editor.css`・`fonts/*` をバンドルから返す（`Content-Type` を正しく）。代わりに `loadFileURL(_:allowingReadAccessTo:)` でも動く（CSP の `taylis-editor:` が余るだけ） | `WebViewAssetLoader` に `AssetsPathHandler("/editor/")` を付け、`https://appassets.androidplatform.net/editor/index.html` を `loadUrl`。`shouldInterceptRequest` で loader に渡す |
| web → native | `WKUserContentController.add(handler, name: "taylis")`。`WKScriptMessage.body` は JSON の文字列（`String`）で、`JSONDecoder` で型に | `addJavascriptInterface(obj, "TaylisBridge")`、`@JavascriptInterface fun post(json: String)`。別スレッドで来るので UI へ post する |
| native → web | `evaluateJavaScript("window.taylisEditor.receive(\(文字列リテラル))")`。JSON を 1 つの JS の文字列リテラルにして渡す（`JSONSerialization` でエスケープした文字列をさらに `"…"` で包む）か、オブジェクトリテラルのまま渡す | `evaluateJavascript("window.taylisEditor.receive(…)", null)`。同じ |
| 画像 | `load.attachmentUrl` に `taylis-editor://app/attachment/{id}`。同じ handler が `/attachment/<id>` を受け、API からセッション付きで取って返す（キャッシュはアプリ側）。カスタム絵文字の `url` も同じ要領（`/emoji/<name>`） | `attachmentUrl` に `https://appassets.androidplatform.net/attachment/{id}`。`shouldInterceptRequest` でそのパスを見て、API から取った `WebResourceResponse` を返す |
| 移動の禁止 | `WKNavigationDelegate.decidePolicyFor`：`taylis-editor://app/` 以外は `.cancel`（リンクは `openLink` で来る） | `shouldOverrideUrlLoading` で bundle 以外は `true`（開かない） |
| キーボード | WebView の下端を `keyboardLayoutGuide` に合わせて縮めるのが簡単（`setViewport {keyboardHeight: 0}`）。縮めないなら高さを `setViewport` で送る（書式の行が上に乗り、本文の下に余白が入り、カーソルを見える所へ） | `WindowInsets.ime` で同じ。`adjustResize` 相当なら 0 |
| 温め | 画面を開いたときに WebView を 1 つ作って `index.html` を読ませ、`ready` を待っておく。「編集」で `load` だけ | 同じ |
| 設定 | `isTextInteractionEnabled` は既定のまま。`scrollView.contentInsetAdjustmentBehavior = .never`。ダークは `setTheme`（`prefers-color-scheme` でも追う） | `javaScriptEnabled = true`。`forceDark` は使わず `setTheme` |

**橋のメッセージ**（`bridge.ts`。JSON の `type` で見分ける。版は `ready.version` = `BRIDGE_VERSION` = 2。1 → 2 は下の「版 2」）

ネイティブ → エディタ（`window.taylisEditor.receive(json)`。JSON の文字列でもオブジェクトでも。エディタが聞く前に来たものは順に待つ）：

| type | 中身 | いつ・何が起きる |
| --- | --- | --- |
| `load` | `body`、`title?`、`theme?`（light / dark / system）、`readOnly?`、`caretLine?`（Markdown のエディタから来た行）、`locale?`（ja / en / zh-Hans）、`attachmentUrl?`（`{id}` を含む画像の URL の型）、`gen?`（この本文の世代。`baseGen` で返る） | 新しいエディタ。`ready` の後、`providePeople` / `provideEmoji` の後に（チップの名前と `:name:` のアトムは読むときに決まる） |
| `replace` | `body`、`gen?`、`seq?`（M153b） | マージの後の本文。変わったトップレベルのブロックだけ差し替え、履歴に入れない（Desktop の `applyMerge` そのまま）。IME の変換中と書き出し待ちの編集があるあいだは保留（下）。`seq` がエディタの数より小さければ捨てる（§30.6） |
| `setTheme` | `theme` | `<html data-theme>` |
| `setViewport` | `keyboardHeight`（CSS px）、`safeBottom?` | `--keyboard-height` / `--safe-bottom`。書式の行がその上に、本文の下にその分の余白、カーソルを見える所へ |
| `insertImage` | `attachmentId`、`url?`（その画像だけの URL）、`alt?` | `pickImage` の答え。カーソルの位置に画像のブロック（空の行ならその行に） |
| `providePeople` | `people: [{id, username, display_name, kind?: user / group, ai?, members?, description?}]` | `@` の候補と `<@id>` の名前。全部を送る（変わるたびに全部） |
| `providePages` | `query`（`needPages` のもの。null なら木の全部）、`pages: [{id, title, icon?, kind?}]` | `[[`・`@`・⌘K の候補、チップの題名とアイコン。null で送れば以後の検索はエディタの中で済む |
| `provideEmoji` | `emoji: [{name, url?, label?, kind?, color?, width?, height?}]` | `:name:` をアトムに（画像、または文字のピル） |
| `focus` / `blur` | | キーボードを出す / しまう（エディタは自分からはフォーカスしない）。M153b：`focus` は今の選択を保つ |
| `requestBody` | `id?`（答えに付けて返る） | 今の本文を同じタスクの中で `bodyRequested` で返す（書き出し待ちがあれば今書く。`changed` は出さない） |
| `command` | `name`（`EDITOR_COMMANDS`：bold・italic・strike・code・h1〜h3・bullet・ordered・task・quote・codeBlock・divider・link・mention・slash・image・table・undo・redo・indent・outdent。M153b：turnInto・pageLink） | ネイティブのツールバー用。エディタの書式の行と同じ動作。`turnInto` は ⌘/ の 「変換」、`pageLink` は `[[` を入れる |

エディタ → ネイティブ（JSON の文字列 1 つ。iOS は `webkit.messageHandlers.taylis.postMessage`、Android は `TaylisBridge.post`）：

| type | 中身 | いつ |
| --- | --- | --- |
| `ready` | `version` | ページが立ち上がって聞き始めた（`load` はこの後） |
| `changed` | `body`、`dirty`（最後の load / replace から変わったか）、`baseGen?`（取り込んだ最後の load / replace の `gen`）、`seq?`（M153b：`load` から渡した本文の数） | 打鍵が 300 ms 止まった、フォーカスが外れた。保存はネイティブの `CanvasSaver`（待ち・マージ・再送はそのまま） |
| `bodyRequested` | `body`、`dirty`、`caretLine`、`baseGen?`、`id?`、`seq?`（M153b）。または `loaded: false`、`id?`（本文なし） | `requestBody` の答え。`load` がまだ無いページ（web プロセスが落ちて読み直したページなど）は `loaded: false` で答え、ネイティブはこれを本文（空の本文）として扱ってはいけない |
| `caret` | `line` | フォーカスが外れたとき（Markdown のエディタに持ち越す行） |
| `height` | `px` | 文書の高さが変わったとき（1 フレームに 1 回）。中身に合わせて WebView を伸ばすなら |
| `needPeople` | `query` | `@` が開いた・絞り込みが変わった（送り直すかは任意） |
| `needPages` | `query` | `[[`・`@`・⌘K がページを探す。同じ `query` の `providePages` で答える（15 秒で諦める） |
| `pickImage` | | 画像のボタン・`/画像`。ネイティブが選んで上げ、`insertImage` |
| `openLink` | `url`（`https://…`・`page:<id>`・`attachment:<id>`） | ページのチップ・画像・埋め込みのカードをタップ |
| `focusTitle` | | 本文の最初の行で ↑（先頭で ←） |
| `log` | `level`、`message`、`detail?` | ページのエラー、読めなかったメッセージ、断った動作（貼り付けの画像など） |
| `selection`（M153b） | `active`（ON のコマンド名）、`block`（「変換」 の種類か null）、`canUndo`、`canRedo` | ネイティブの書式の行の状態。変わったとき（1 フレームに 1 回まで）と `load` ごとに 1 回 |

**約束**（テストで固定）

- `load` → `requestBody` は本文をそのままのバイトで返す（apps/shared の全フィクスチャの文字列と docs の Markdown、CRLF も）。
  `changed` は出ない。
- `replace` は Desktop の `canReplace` と同じ規則：IME の変換中、または書き出し待ち（打鍵から 300 ms 以内）のあいだは入れない。
  変換が終わると 50 ms 後に入れる（ProseMirror が自分の compositionend の処理を終えてから。Desktop は読み直しで同じ間が空く）。
  待っている間に編集が書き出されたら保留は捨てる（`changed` をネイティブがマージして、また `replace` を送る）。編集が結局
  何も変えなかったときは、その時点で入れる。捨てたときの `changed` はマージの前の本文を元にしている。その `baseGen` は
  捨てた `replace` の `gen` ではなく、前に取り込んだ本文の `gen` のまま（下の「版 2」）。
- `requestBody` は同じ JS のタスクの中で答える（`load` の直後でもよい：`flushSync` でエディタを先に立てる）。`id` が来たら
  答えに付ける。`load` がまだ無ければ `{type: "bodyRequested", loaded: false}`（本文の欄なし）で答える。
- 人・絵文字は `load` の前に。後から来た `providePeople` は `@` の候補にだけ効く（既にあるチップの名前は変わらない）。
- 子ページ・データベースの作成・データベースの埋め込みはスマホでは出ない（`links` に無い）。既にある埋め込みはカード
  （題名、タップで `openLink page:`）のまま、本文のバイトは変わらない。貼り付け・ドロップの画像は上げられない（`log` に
  warn）。画像のボタンは `pickImage`。
- `?dev=1`：ネイティブの代わり。`?dev=1&quiet=1` は見本を読まずに `window.__taylis.measureLoad(body)` などを待つ。

**版 2**（2026-10-10、レビュー v0.1.49 の #1・#2。iOS は §30.4、Android は §30.5）

- **本文の世代**：ネイティブは `load` と `replace` に `gen`（整数）を付ける。エディタは最後に**取り込んだ** `load` / `replace` の `gen` を
  `baseGen` として `changed` と `bodyRequested` に付けて返す。保留した `replace` が編集で捨てられたら `baseGen` は動かない。
  `replace` の本文が既にエディタの本文と同じなら、その `gen` に進む。
- **ネイティブの規則**：保存の状態機械が本文を自分で入れ替えたら（マージの結果・相手の版・閲覧のチェック）新しい世代にし、前の
  世代の文書を保存する基準の版を覚えておく。保存の答えでマージを取り込んだときは「送った本文そのものの版」（`submittedRevId`）、
  相手の版を読んで取り込んだときは前の基準の版。エディタの `baseGen` が今の世代より前なら、その世代の基準の版の上に保存し直し、
  サーバがもう一度マージする。こうすると、マージを取り込んだかどうかをエディタが確かめるまで、基準の版をマージ済みの版へ進めた
  ことにならない。フォーカス・時間の推測（§30.4 の `editorQuiet`）は、`replace` をいつ送るかの見た目の判断だけになる。
- **読み直したページ**：`load` の無いページの `requestBody` は `loaded: false` で答える（版 1 は `{body: "", dirty: false}` を返し、
  ネイティブが空の本文を保存していた）。ネイティブは web プロセスが落ちたら（iOS の `webViewWebContentProcessDidTerminate`、
  Android の `onRenderProcessGone`）、次の `ready` で `providePeople` / `provideEmoji` / `load`（状態機械の今の本文・世代・カーソルの
  行）を送り直す。読み直しの間の `requestBody` は送らない。`requestBody` の `id` が待っているものと違う答えは捨てる。
- `gen`・`id` の無いメッセージ（版 1 の形）も受け付ける（`baseGen` が無ければ今の世代として扱う）。ネイティブは `ready.version` が
  違う束を断るので、アプリと束は同じ版で出す。
- M153b（2026-12-03、§30.6）は版を上げずに足した（どちらの側も省ける）：`changed.seq` / `bodyRequested.seq` → `replace.seq`、
  `selection`、`command` の `turnInto`・`pageLink`。あわせて `focus` は選択を保ち、`pointer: coarse` では浮くツールバーを出さない。

**大きさと速さ**（ヘッドレス Chrome 155、390 × 844 のモバイルのエミュレーション、M5 Max の開発機、`vite preview` の本番ビルド、CDP）

- ページの立ち上がり（移動 → `ready`、1.5 MB のスクリプトの読み込み・解析・React）：94〜111 ms（DOMContentLoaded 67〜84 ms）。
  温めた WebView なら「編集」で `load` だけになる。
- 10 万文字のページ（docs の Markdown を 8,000 字ずつつないだもの、1,175 ブロック）：`load` → エディタが描かれた次のフレームまで
  初回 106〜142 ms（エディタの組み立て 62〜91 ms、長いタスク 1 回 102〜130 ms）、2 回目以降 77〜85 ms（組み立て 44〜50 ms、長い
  タスク 1 回 75〜82 ms）。§22.7 の目標（初回の表示 300 ms 以内）の中。
- 打鍵（CDP の `Input.insertText` で 20 文字、日本語と英数字）：各取引から次のフレームまで 0〜18 ms（60 Hz の 1 フレーム以内。
  Desktop §27.6 の 13〜18 ms と同じ）。止まって 300 ms の書き出し（10 万字の Markdown 化 + JSON）は 1 回 76 ms のタスク
  （Desktop の書き出しと同じ仕事。メインスレッドを塞ぐのは 300 ms に 1 度）。
- 実機（iPhone・Pixel）の数字と IME・選択のハンドル・キーボードの上のツールバーの判定は M153b / M153c で（§22.7 の表の
  「M153a 試作」の判定の残り）。

**テスト**

- `tests/mobileEditorBridge.test.ts`（11）：iOS / Android / なしの transport、フィクスチャの全メッセージ（オブジェクトと JSON の
  文字列）、断る例とその理由の `log`、全コマンド、聞く前の待ち行列と止め方、投げる handler、`installBridge`（`window.taylisEditor`
  とページのエラー）。
- `tests/mobileEditor.test.tsx`（25）：`ready` と `load`（題名・テーマ・言語）、全フィクスチャと docs のコーパスの `load` → `requestBody`
  （CRLF も）、300 ms の `changed`（編集した行だけ、`dirty`）、直後の `requestBody`、`replace`（触っていないノードが同じまま、履歴に
  入らない）、IME の変換中の保留と 50 ms 後の反映、書き出し待ちの保留と破棄 / 反映、`caret`、2 回目の `load`、`providePeople`
  （`needPeople`、候補、`<@id>`）、`providePages`（`needPages` → 候補 → チップ → `openLink`）、木の全部、`provideEmoji`、画像（`attachmentUrl`、
  `pickImage`、`insertImage`）、スマホで出ない `/` の項目、`setTheme` / `setViewport`、下のツールバーと `focus` / `blur`、`command`
  （太字・見出し・元に戻す・知らない名前）、読み取り専用、`focusTitle`、JSON でないメッセージ。版 2：`gen` → `baseGen`（捨てた `replace` では動かない、変換の後に入れたら進む、本文が同じ `replace` でも進む、`gen` が無ければ返さない）、`load` の前の `requestBody` は `loaded: false`、`id` を返す。
- 既存：`pageEditor.test.tsx`・`pageEditorSchema.test.ts`・`theme.test.ts`（app.css）はそのまま緑。`npx tsc --noEmit`、`vite build`
  （Desktop の CSS は分割の前後で同一）、`npm run build:mobile-editor`。

**制限（M153b / M153c へ）**

- ツールバーの状態（`selection`：マークとブロックの種類）は送っていない（`command` はある）。`caret` はフォーカスが外れたときだけ。
  → M153b で `selection` を足した（§30.6）。
- ⋮⋮ のハンドルとドラッグはポインタ専用（`pointer: coarse` では隠す）。浮くツールバー（M155）は OS の選択メニューと同じ場所に出る
  （端末で見て決める）。→ M153b で `pointer: coarse` では出さないことにした（§30.6 の判断 2）。
- 自動フォーカスしない（ネイティブの `focus`）。iOS の WKWebView は利用者の操作なしに JS からキーボードを出せないことがある
  （M153b で確かめる）。
- 絵文字の表（検索語つき、gzip で 90 KB ほど）は丸ごと入れている。名前と字だけに刈ればおよそ 1/4 になるが、コールアウトの
  アイコンの検索が名前だけになる。実機の読み込み時間を見て決める。
- `editor.js` は 1 つのファイル（1.5 MB）。WebView の JIT は遅延コンパイルなので立ち上がりは 100 ms 前後だが、実機で測る。
- カスタム絵文字の文字のピル（`kind: "text"`）は色の名前を `color` で受けるだけ（Desktop の `TextEmojiPill` を使う）。

### 30.4 M153a：iOS の試作（同梱エディタの組み込みと判定、2026-10-10）

§22.7 の表「M153a 試作」の iOS の分。§30.3 の成果物を iOS アプリに同梱し、ページの編集を WKWebView の同じエディタで行う最小の試作を
作って、シミュレータ（iOS 18.6 と 26.5）で IME・選択・キーボード・10 万字・初回の表示・画像・テーマ・回転・メモリを測った。方言・サーバ・
API・Desktop の成果物の変更なし。端末ごとの設定（既定はオフ）の裏にあり、Markdown のエディタが既定のまま。

**部品**（`apps/ios/ChikuwaChat/UI/MobileEditor/` ほか）

| ファイル | 役目 |
| --- | --- |
| `EditorBridge.swift` | 橋の Swift 側：`EditorNativeMessage`（ネイティブ → エディタ、`Encodable`）と `EditorWebMessage`（エディタ → ネイティブ）、`BridgePerson` / `BridgePage` / `BridgeEmoji`、`EditorCommand`（22）、`EditorTheme`。`receiveScript` は JSON を 1 つの JS の文字列リテラル（`\`・`"`・制御文字・U+2028 / U+2029 をエスケープ）にして `window.taylisEditor.receive(...)` に包む。`decode` は `type` で見分け、知らない型・欠けた欄は `EditorBridgeError` |
| `MobileEditorWebView.swift` | `MobileEditorBundle`（バンドルの `dist/`、Content-Type の表、画像の種類は先頭バイトで）、`EditorSchemeHandler`（`WKURLSchemeHandler`：`taylis-editor://app/` の index.html・editor.js・editor.css・fonts/* をバンドルから、`/attachment/<id>`・`/emoji/<name>` をアプリの認証付きの取得から返し、`NSCache` 48 MB に置く。`..`・隠しファイル・ほかのホストは 404）、`MobileEditorController`（WKWebView、`ready` までの待ち行列、版の照合、`decidePolicyFor` でバンドル以外の移動を止める、web プロセスが落ちたら読み直し、`editorFocused`）、`NoAccessoryWebView`（WebKit がキーボードの上に出す ‹ › 完了 の欄を消す） |
| `MobileEditorSession.swift` | 橋と保存の状態機械（`CanvasSaver`）の間。`attach` は `providePeople` → `provideEmoji` → `load`（本文・テーマ・言語・カーソルの行・`attachmentUrl`）。saver の `textRevision`（マージ・相手の版・閲覧でのチェック）を追って `replace`、`changed` は `saver.edit`、`commit` は `requestBody` → `bodyRequested`（1.5 秒で諦める）→ `saver.edit`、`detach` は commit + `flush`。`canReplace` は `editorQuiet`（下の「直したもの」） |
| `MobileEditorHost.swift` | `AppController` を `MobileEditorHost`（人と AI ボット・グループ、カスタム絵文字、木からのページの候補、言語）と画像の取得元に。`MobileEditorSettings`・`MobileEditorMode`・`MobileEditorTrace`（計測。下） |
| `MobileEditorView.swift` | SwiftUI の画面：WebView（温めた 1 つを使い回す）＋ 書式の行 `MobileEditorToolbar`。外観の変化で `setTheme`、`.inactive` で `commit`、`pickImage` → `PhotosPicker` → `uploadAttachment` → `insertImage`、`openLink`（`attachment:` はプレビュー、https はブラウザ、`page:` は画面へ）。⌘S で commit + flush |
| `WikiViews.swift`（`WikiPageDocument`） | 設定がオンなら画面を開いたときに WebView を 1 つ作って index.html を読ませておく（温め）。編集中は上に 「見たまま | Markdown」（端末に記憶）。完了は `commit` を待ってから閲覧へ。見たまま → Markdown は `commit` の行を `CanvasEditor(initialLine:)` へ、Markdown → 見たままは `onCaretLine` の行を `load.caretLine` へ。「セクションを編集」は見たままでは全体をその見出しの行で開く |
| `YouView.swift` | 「表示」の 「ドキュメント」 に 「ドキュメントの見たまま編集（試作）」（端末だけ、既定オフ、`chikuwa.docs.wysiwyg`）。同梱エディタの無いビルドには出ない |
| `project.yml`・`.github/workflows/ios.yml` | `../shared/mobile-editor/dist` をフォルダ参照で Resources に（アプリの中では `dist/`）。ビルド前のスクリプトが無ければ作り方（`cd apps/desktop && npm ci && npm run build:mobile-editor`）を書いて止める。CI は `xcodegen generate` の前に作る |
| `ChikuwaChatTests/MobileEditorBridgeTests.swift`（13）・`MobileEditorSessionTests.swift`（24） | `bridge_messages.json` の全メッセージ（符号化・復号・断る例）、JS のリテラルを WebKit に評価させて同じ文字列が返る、scheme handler（Content-Type・画像の取得とキャッシュ・止めたタスク・バンドル外の 404）、待ち行列と版。セッションは本物の `CanvasSaver` + `FakeCanvasServer`：送る順、マージ → `replace`、相手の版、閲覧のチェック、`changed` → 保存、`commit` / `detach`、ページ・人・画像・リンク・ログ、**フォーカス中のマージは保留して何も失わない**、**捨てられた `replace` の後の編集はその前の世代の版で保存し直す**・**web プロセスが落ちた後は本文を入れ直し、空の本文を保存しない**（実際の束と WKWebView で。下） |

**キーボードの上のツールバーの選択**：ネイティブの行（`MobileEditorToolbar`、SwiftUI）にし、WebKit の入力補助の欄（‹ › 完了）と
同梱エディタ自身の下の行（`env.toolbar: "bottom"`、アプリ側の `WKUserScript` の style で隠す。束は変えない）は消した。WebView は
SwiftUI のキーボードのセーフエリアで縮むので、行はキーボード（候補の欄）の真上に立ち、キーボードと同じアニメーションで上下し、しまっても
画面の下に残る。取り消し・やり直し・キーボードを閉じる・画像が置け、VoiceOver の名前がアプリの言語になる。Android（§30.5）は Web の行 +
Compose の行の 2 段にしたが、iOS は WebKit の欄を消す仕組みがどのみち要るので 1 段にまとめた。欠点は書式の状態（今太字か）を出せない
こと（橋に `selection` が無い）と、20 個を横スクロールの 1 行に並べたので 402 pt の幅では 「画像」 と 「キーボードを閉じる」 が画面の外に
あること（下の制限）。

**計測**（シミュレータ iPhone 16 Pro / iOS 18.6 と iPhone 17 Pro / iOS 26.5、Debug ビルド、ハードウェアキーボードはオフ、M5 Max。実機では
ない。使い捨ての XCUITest の harness（コミットしない）で操作し、アプリは起動の環境変数 `TAYLIS_EDITOR_TRACE=1` で `MobileEditorTrace` の
ログ（WebView の作成からの ms、`load` をページの中で `receive` → 2 フレーム後まで測った時間、各トランザクションから次のフレームまでの ms）
を書く。開発サーバ :8000、android1 / android2、別の人の保存は devadmin で API から）

| 項目 | iOS 18.6 | iOS 26.5 |
| --- | --- | --- |
| ページの立ち上がり（WebView の作成 → `ready`） | 442〜467 ms（アプリ起動後の最初のページ 803 ms、10 万字の画面 1,617 ms） | 502〜517 ms（起動後の最初 1,214〜1,494 ms） |
| 本文の表示（`load` → 2 フレーム後、見本のページ 223〜346 字） | 75〜126 ms。Markdown から戻るときの読み直し 38 ms | 99〜126 ms。読み直し 37〜40 ms |
| 10 万字（99,238 字、146,482 px）の `load` → 2 フレーム後 | 623 ms | 651〜669 ms（§22.7 の目標 300 ms を超える。下の判定） |
| 打鍵（見本のページ、トランザクション → 次のフレーム） | かなの変換中 0〜11 ms、英字 0〜31 ms | 英字 0〜6 ms、ローマ字の変換中 0〜30 ms、かなの変換中 25〜43 ms |
| 打鍵（10 万字、英字 10 字） | 最初の 1 打 123 ms、以後 2〜21 ms | 最初の 1 打 107 ms、以後 4〜44 ms |
| スクロール（10 万字、4 回のフリック） | 白い抜け・止まりなし（スクリーンショット） | 同じ |
| 日本語の IME（かな 10 キー） | 「にほん」が行内で変換中（下線）、候補の列（日本 / 二本 / 日本語 …）、候補の 「日本」 で確定、続けて 「た」。変換中の 削除 で 「にほ」 が変換中のまま残る（残骸なし）。保存した本文に 「日本た」 が 1 回だけ | 同じ（変換・候補・確定。削除は 18.6 で確認） |
| 日本語の IME（QWERTY ローマ字） | （harness がローマ字のキーボードに切り替えられず未計測） | "nihongo" → 「にほんご」 が行内で変換中、候補で 「日本語」、続けて "abc" → 「あbc」（ローマ字の規則どおり）。重複・欠けなし。ライブ変換（行内の自動変換）はシミュレータでは出ず、未確認 |
| 変換中のマージ（別の人が行を足す） | 直す前：相手の行が消えた（下）。直した後：変換中は出ず、保存はサーバでマージされ、本文に両方が残る。キーボードを閉じた後に相手の行が出る | 同じ |
| 選択のハンドルと OS のメニュー | ダブルタップでハンドル、上に OS のメニュー（カット / コピー / ペースト / ›）、下に浮くツールバー（変換・B・I・S・コード・Σ・リンク）。重ならない | OS のメニューが浮くツールバーの上に重なり、ツールバーは端だけ見える |
| キーボードの出し入れ | 行がキーボードの真上（WebView 143〜493 pt、行 496〜536 pt）。閉じると行は画面の下（798 pt）、WebView が 652 pt に伸びる | 同じ（行 497〜537 pt） |
| 見たまま ↔ Markdown | 「2 段目」 にカーソル → Markdown が同じ行で開く（直した後。下）。Markdown の行 → 見たままの `load.caretLine`、エディタはその行（画像の行なら次の行）にカーソル | 同じ |
| 画像 | 行の 「画像」 → フォトピッカー → アップロード → `insertImage` → `![](attachment:<id>)` が本文に入り、`taylis-editor://app/attachment/<id>` を scheme handler がセッション付きで返して表示。保存した本文にその行 | 同じ |
| テーマ | — | `simctl ui appearance dark` で編集中のエディタがダーク（`setTheme`）、ライトに戻る |
| 回転 | 横向きで WebView の高さ 51 pt（題名の 1 行だけ）。縦に戻すと元どおり | 同じ |
| メモリ（ホストの RSS。シミュレータの Debug ビルドで、共有のマッピングを含むので実機と比べられない） | アプリ 約 400 MB（見本のページ） | アプリ 約 930 MB（10 万字）、WebContent 170〜450 MB |

**試作の途中で直したもの**（コミット 「iOS: …」）

- **変換中のマージで相手の行が消える**（データの消失）。試作は `saver.canReplace = { true }` にしていた（エディタは変換中の `replace` を
  自分で保留するので）。ところが保留した `replace` はエディタの次の編集で捨てられ（§30.3 の約束）、その編集の `changed`（マージの前の本文を
  元にしたもの）を `saver.edit` がマージ済みの版の上に保存するので、相手の行を消す保存になる。シミュレータで再現（版 17・18 で devadmin が
  足した 2 行を、版 19 のアプリの保存が消した）。直し：セッションの `canReplace` を `editorQuiet`（WebView の内容のビューが first
  responder でなく、最後の `changed` / `command` / `insertImage` から 1 秒）にした。フォーカス中は saver がマージ済みの本文を取り込まず、
  保存はいつもエディタの本文の元の版の上に送られてサーバがマージする。フォーカスが外れたら（`caret`）1 秒後に `flush`（書き出し待ちは保存、
  何も無ければマージされた版を読んで `replace`）。テスト `testWhileTheEditorIsFocusedAMergeWaitsAndNothingIsLost`。直した後はかな・ローマ字
  ともに 「相手が足した行」 と自分の 「日本た」 が両方残る（iOS 18.6 / 26.5）。Android（§30.5）にも同じ穴があり、同じ規則で直した
  （§30.5 の「試作の途中で直したもの」）。
- **見たまま → Markdown でカーソルが文末に行く**。`CanvasTextView` は作るときに `initialLine` の位置にカーソルを置いていたが、直後の
  `onAppear` の `attach` が本文を入れ直してカーソルが末尾に動いていた。行の位置を次のランループ（本文が入った後）で計算して置く。
- 計測のログに `load.caretLine` を足した（`MobileEditorTrace`、トレースのときだけ）。
- **レビュー v0.1.49 #1：捨てられたマージの後の保存で相手の行が消える残り**。上の `editorQuiet` の後も、セッションが「静か」と判断して
  `replace` を送った後でエディタがそれを保留して捨てると（フォーカスが取れなかった、`replace` が届く直前に打ち始めた、完了の直前の書き出し
  待ち）、次の `changed` / `bodyRequested` がマージ済みの版の上に保存され、相手の行が戻った。`CanvasSaver` + `MobileEditorSession` +
  `FakeCanvasServer` のテストで再現（元 `a\nb\nc`、自分 `A\nb\nc`、相手 `a\nb\nREMOTE`、答え `A\nb\nREMOTE`、捨てた後の `AA\nb\nc` で
  サーバが `AA\nb\nc`）。フォーカス中の打鍵ではもう起きない（main で通る）。直し：橋の版 2（§30.3）。`CanvasSaver` に本文の世代
  `textLineage`（自分で本文を入れ替えたら進む）と、前の世代の文書を保存する基準の版（マージを取り込んだときは `submittedRevId` と送った
  本文、相手の版を読んだときは前の基準）を持たせ、`edit(_:basedOn:)` が前の世代を名指したらその版に戻して保存する（サーバがもう一度
  マージ）。送信中に戻ったときは、その答えで基準を動かさない。セッションは `load` / `replace` に `gen`、`changed` / `bodyRequested` の
  `baseGen` を `edit` に渡す。テスト：300 ms の書き出し待ち・変換中（捨てる / 終わって入れる）・すぐの `requestBody`（完了）・相手の版を
  読んだ後、それぞれフォーカス中と「静か」の両方でサーバに `AA\nb\nREMOTE` が残る。
- **レビュー v0.1.49 #2：web プロセスが落ちた後の完了で本文を空にする**。コントローラはページを読み直すが、セッションは新しい `ready` を
  無視して `load` を送り直さず、エディタの無いページが `requestBody` に `{body: ""}` で答え、それを保存していた。直し：コントローラが
  `onPageLost` で知らせ、セッションは待っている `requestBody` を諦め（状態機械の本文のまま）、読み直しの間は `requestBody` を送らず、
  次の `ready` で人・絵文字・`load`（状態機械の今の本文・世代・カーソルの行）を送り直す。`requestBody` に `id` を付け、違う `id` の
  答えは捨てる。`loaded: false` の答えは本文として扱わず、`load` を送り直す。テスト：偽の transport で読み直し・待っている要求・
  本文の無い答え・違う `id`、実際の束と WKWebView・`MobileEditorController` で `webViewWebContentProcessDidTerminate` の後に
  エディタが立ち直り、完了しても本文がそのまま（保存も起きない）、`load` の無いページが `loaded: false` で答える。

**判定**（§22.7 の表「M153a 試作」の基準：「Markdown の編集より明らかに良い・壊れない」）

iOS は**基準を満たす**（シミュレータの範囲で、上のデータの消失を直した後）。日本語の IME はかな 10 キーもローマ字も、行内の変換・候補・
変換中の削除・確定が正しく、重複も欠けも無い。変換中に届いたマージは失われず（保存はサーバがマージ）、キーボードを閉じると出る。見本の
ページは 0.1 秒で表示、打鍵はほぼ 1〜2 フレーム、画像・テーマ・カーソルの往復も通る。見たままの編集は Markdown より明らかに良い（表・
コールアウト・画像・チェックがその場で見え、`/`・`[[`・`@` が使える）。保存・衝突・上限・オフラインはネイティブの状態機械のまま。
ただし 10 万字の最初の表示は 0.62〜0.67 秒で §22.7 の目標 300 ms を超える（Debug のシミュレータ。ヘッドレス Chrome 0.08〜0.14 秒、
Android のエミュレータ 0.25 秒）。実機（Release）で測り、超えるなら長いページは見たままを遅らせて開く（読み込み中の表示）か、閲覧の画面の
まま温めた WebView に先に `load` しておく。M153b（iOS の仕上げ）に進んでよい。利用者の実機での確認が残る。

**制限（M153b へ）**（M153b の結果は §30.6：1〜6 つ目は直した。残りは §30.6 の「残る制限」）

- フォーカス中は相手の編集がエディタに出ない（キーボードを閉じると出る）。橋の版 2（§30.3）で、捨てられた `replace` があっても
  相手の行は消えなくなったので、`canReplace` を `editorQuiet` から外せば Desktop のように打鍵の合間にも出せる（見た目の変更。
  Android と合わせて M153b / M153c で決める）。
- 書式の行が横スクロールの 1 行で、402 pt の幅では 「画像」 と 「キーボードを閉じる」 が画面の外（スクロールしないと押せない）。
  取り消し・やり直し・画像・閉じるを固定し、書式だけをスクロールにする。書式の状態（ON / OFF）は橋の `selection` が来てから。
- iOS 26 では OS の選択メニューが浮くツールバー（M155）に重なる（18.6 は上下に分かれる）。同梱エディタは `pointer: coarse` で浮く
  ツールバーを出さないか、選択の下に離して出す（§30.5 と共通。Desktop の成果物の変更）。
- 横向きでは WebView が 51 pt（題名の 1 行）になる。横向きでは段の切り替えと書式の行を畳む。
- 見たまま ↔ Markdown の後はキーボードが出ない（`focus` を送っていない。Android と同じ扱い）。
- 画像の直後の空の段落に出る案内（「/」でブロック…）が狭い幅で折り返して次のブロックに重なる（Desktop の成果物の CSS）。
- XCUITest は 10 万字のページのアクセシビリティの木を取るのに 1 回 60 秒以上かかる（harness は座標で操作した）。VoiceOver で長いページを
  読むときの重さは未確認。
- QWERTY ローマ字は iOS 26.5 だけ（harness が 18.6 でローマ字のキーボードに切り替えられなかった）。ライブ変換・ATOK などほかの IME、
  ハードウェアキーボード（`editorFocused` は first responder で見るので効くはず）、メモリの実機の数字は未計測。
- 子ページ・データベース・埋め込みの作成は出ない（§30.3 のとおり）。既にある埋め込みはカード。

### 30.5 M153a：Android の試作（同梱エディタの組み込みと判定、2026-10-10）

§22.7 の表「M153a 試作」の Android の分。§30.3 の成果物を Android アプリに同梱し、ページの編集を WebView の同じエディタで行う
最小の試作を作って、エミュレータで IME・選択・キーボード・10 万字・初回の表示・画像・テーマ・回転・メモリを測った。方言・サーバ・API・
Desktop の成果物の変更なし。端末ごとの設定（既定はオフ）の裏にあり、Markdown のエディタが既定のまま。

**部品**

| ファイル | 役目 |
| --- | --- |
| `app/build.gradle.kts`（`copyMobileEditor`） | `apps/shared/mobile-editor/dist` を生成物の assets の根（`build/generated/mobileEditor/editor/`、APK では `assets/editor/`）に写すタスク。variant API の `sources.assets.addGeneratedSourceDirectory` で全 variant の assets に入るので、assets を読む全タスク（merge・lint・package）がこのタスクに依存し、`src/` には何も書かない（コミットのしようがない。`src/main/assets` に写すと Gradle 9 が lint のモデルの暗黙の依存を断る）。dist が無ければ作り方（`cd apps/desktop && npm ci && npm run build:mobile-editor`）を書いて失敗する。依存に `androidx.webkit`（`WebViewAssetLoader`）を足した |
| `editor/EditorBridgeMessages.kt` | §30.3 の全メッセージの kotlinx.serialization のモデル（`NativeMessage` / `WebMessage` の sealed class、`type` で見分ける）、`EditorTheme`・`EditorCommand` の enum、`EditorBridgeCodec`（`providePages.query` の null は書き出す：エディタは「鍵が無い」ではなく `null` を見る。`load.title` などの null の既定は書かない）、`receiveCall`（JSON を JS の文字列リテラル 1 つにして `window.taylisEditor.receive(...)`。`"`・`\`・改行・U+2028 / U+2029・制御文字をエスケープ） |
| `editor/EditorBridge.kt` | 運び役。アプリ → エディタは `EditorPort.evaluate`（`WebView.evaluateJavascript`）、エディタ → アプリは `post(json)`（`TaylisBridge` の JavascriptInterface。WebView の JS スレッドで来るので main looper に順に渡す）。読めないメッセージは `refused` へ（投げない） |
| `editor/EditorSession.kt` | 1 回の編集と `CanvasSaver` の間。`ready` → `setTheme`・`setViewport {0}`・`providePeople`・`provideEmoji`・`providePages {null, 木の全部}`・`load`（人と絵文字は本文の前：チップの名前は読むときに決まる）。`changed` → `saver.edit`。`saver.revision` が動いて `text` が最後に見た / 書いた本文と違えば `replace`（マージ・相手の版・閲覧でのチェック）。`requestBody` → `bodyRequested` で `edit` + `flush`（離れる・背景）/ `edit` だけ（Markdown へ）と `caretLine`。`needPages` は木から、`pickImage`・`openLink`・`log`・版違いはアプリへ。`start`〜`end` の間 saver の `canReplace` は `editorQuiet`（下の「試作の途中で直したもの」）。`caret` とキーボードが隠れたとき `letGo`（1.1 秒後、静かなら `flush`）。答えが来ないときの `giveUp`（下の「レビュー v0.1.49」） |
| `editor/EditorHostLifecycle.kt` | WebView がどのセッションと話すか、閉じかけ（最後の本文はまだ流れる）と破棄済み、離れるセッションの答えの待ち（1 秒）と `giveUp`。`MobileEditorHost` が持つ |
| `ui/MobileEditor.kt` | `MobileEditorHost`：ページの画面が開いたときに 1 つ作って `https://appassets.androidplatform.net/editor/index.html` を読ませておく（温め）。`shouldInterceptRequest` で `/editor/*` は `AssetsPathHandler`（接頭辞を剥がして assets の根から引くので `/` に登録し、`/editor/` だけ通す）、`/attachment/<uuid>` と `/emoji/<uuid>` は `AppController.editorImage` / `editorEmojiImage`（セッション付きで API から取り、画像のときだけ。種類は先頭バイトで判定）、それ以外は 404。`shouldOverrideUrlLoading` は bundle 以外を止める。`onRenderProcessGone` で WebView を捨て、新しい WebView でページを読み直す（下の「橋の版 2」。読み直せないときだけ `failed` で画面は Markdown に戻る）。画像は `LruCache`（16 MB、ホストごと）。`MobileEditor` composable：`AndroidView` に WebView、その下にアプリの行（元に戻す・やり直す・`@`・画像・キーボードを閉じる）、`imePadding()`。`WysiwygEditing`（設定と、ページの最後の選択） |
| `ui/DocPage.kt` | 設定がオンで編集できるページなら、画面を開いたときにホストを作る。編集中は 「見たまま | Markdown」 のセグメント（Desktop と同じ）。Markdown へは `requestBody`（flush なし）で本文と行をもらってから、見たままへは Markdown の欄の行（`EditorCaretLink`）を `load.caretLine` に。ホストが壊れたら Markdown に戻して通知。`CanvasEditorField` に `caret`（開く行・今の行） |
| `ui/YouScreens.kt`・`AppController` | 「表示」の 「ドキュメント」 に 「ドキュメントの見たまま編集（試作）」 のスイッチ（端末だけ、既定オフ、`docs_wysiwyg`） |
| `test/EditorBridgeTest.kt`（9）・`test/EditorSessionTest.kt`（19）・`test/EditorMergeRaceTest.kt`（9）・`test/EditorHostLifecycleTest.kt`（10）（件数は橋の版 2 の後） | `bridge_messages.json` の全メッセージ（ネイティブ → エディタは復号して符号化し直して同じ JSON、エディタ → ネイティブは型まで、断る例は断る、未知の鍵は無視）、enum の名前、JS のリテラル（JSON としても読める）、別スレッドからの順序。セッションは本物の `CanvasSaver` + `FakeCanvasServer`：`ready` の順と中身、`changed` → 2 秒後の保存と「自分の本文は返さない」、マージ → `replace`、閲覧のチェック → `replace`、`load` の前は `replace` しない、`requestBody`（flush あり / なし、`load` の前は即答）、`caret` と WebView の再起動、ページ・人・画像・リンク・ログ・コマンド・テーマ・blur、`EditorCaretLink`、画像の種類、**フォーカス中のマージは保留して何も失わない**、離れるときの最後の本文、何も足していない答えはマージを戻さない |

**設定と切り替え**：「自分」→「表示」→「ドキュメント」→ 「ドキュメントの見たまま編集（試作）」（既定オフ、この端末だけ）。オンにすると、
編集できるページの編集画面に 「見たまま | Markdown」 が出て、既定は見たまま。選んだ方は端末に残る（`docs_wysiwyg_choice`）。オフなら
今までどおり Markdown だけ。WebView が使えない・落ちた・同梱の版が合わないときは Markdown に戻して通知を出す。

**キーボードの上のツールバーの選択**：書式の行は同梱エディタ自身の行（`env.toolbar: "bottom"`、WebView の下端に固定）をそのまま使い、
アプリは Compose の 1 行（元に戻す・やり直す・`@`・画像・キーボードを閉じる）をその下に足した。理由：(1) 書式の行は WebView の中に
あるので、押してもフォーカスが WebView を離れず Gboard が閉じない。マークの ON / OFF の状態を出せる（橋には `selection` が無い）。
Desktop・iOS と同じ道具で、狭い幅は 「…」 に畳む。(2) 元に戻す・やり直す・写真・キーボードを閉じるは Web の行に無く、ネイティブの
機能（フォトピッカー、IME を閉じる）なので Compose。Compose のボタンはタッチでフォーカスを取らないので Gboard は閉じない
（計測：キーボードを出したまま `@` を押す → IME は出たまま、エディタにフォーカスが残り、`@` が入って候補が開く）。縦向きで
2 行は収まるが、横向きではエディタがほぼ消える（下の制限）。

**計測**（エミュレータ ChikuwaChat_Pixel_9、API 36 Play arm64、SwiftShader、Gboard 18.4.1、M5 Max。実機ではない：数字は上限の目安。
Chrome DevTools（デバッグビルドの `setWebContentsDebuggingEnabled`）と `MobileEditor` の logcat で測った）

| 項目 | 結果 |
| --- | --- |
| ページの立ち上がり（WebView の作成 → `ready`） | 冷えたレンダラ 310 ms（アプリ起動後の最初のページ）、温まった後 36〜69 ms。画面を開いたときに作るので、「編集」を押すときには済んでいる |
| 本文の表示（Kotlin の `load` → 最初の `height`、端から端） | 見本のページ（235 字）50〜67 ms。10 万字（1,609 行、100,023 px）711 ms（そのプロセスでの初回）、回転後の読み直し 394〜399 ms |
| 10 万字の `load` → 次のフレーム（ページ内、§30.3 の `measureLoad` と同じ） | 242〜250 ms（ヘッドレス Chrome の M5 Max は 77〜142 ms）。§22.7 の目標 300 ms の中 |
| 打鍵（10 万字のページ、CDP `Input.insertText` で日本語 + 英数 22 字） | 取引から次のフレームまで 中央値 6.4 ms・p90 12.8 ms・最大 16.2 ms（60 Hz の 1 フレーム以内） |
| スクロール（10 万字、フリック 3 回） | 222 フレーム、中央値 17 ms・p90 17 ms・最大 50 ms、50 ms 超なし |
| メモリ（PSS） | アプリ 223 MB（見本を編集中）→ 258 MB（10 万字）。WebView のレンダラ（`sandboxed_process`）106 MB → 174 MB |
| 日本語の IME（12 キー、フリック） | 「にほんご」が行内で変換中（下線）、候補の列（日本語 / 日本語は / ニホンゴ …）がキーボードの上。候補で「日本語」。「あ」2 回 → 「い」の変換中、変換中の Backspace は消えて変換が終わる（残骸なし）、「か」+ Enter で確定。WebView は `CursorAnchorInfo`（変換中の文字と位置）を IME に返している |
| 日本語の IME（QWERTY、ローマ字） | "nihongo" → 「にほんご」、スペースで変換、Enter で「日本語」。重複・欠けなし |
| 変換中の `replace` | 「て」を変換中に別の端末が「> 引用」の行を変える → 保存がマージされ `replace` が来るが、エディタは保留（相手の行は出ない）→ Enter で確定した直後に出る。「て」はそのまま。（直す前の計測。この手順では次の打鍵をしていないので下の消失は出なかった。直した後は下） |
| 変換中のマージ（直した後） | 1 行目の末尾で 「にほん」 を変換中（CDP の `Input.imeSetComposition`、Gboard は出たまま）に android2 が API で 3 行目を変える → 保存はサーバがマージ（版 3）、エディタには何も入らない → 「日本」 で確定して 「た」 を打つ → 保存は版 3 の元の版の上に送られてマージ（版 4：「一行目日本た」 と 「三行目（相手が変えた）」 が両方残る）→ 戻るのジェスチャでキーボードを閉じる（WebView のフォーカスは残る）→ 約 1 秒で相手の行がエディタに出る。保存は増えない |
| 選択のハンドルと OS のメニュー | 長押しで OS のハンドルと操作メニュー（翻訳 / 切り取り / コピー / すべて選択 / ⋮）。**浮くツールバー（M155）はその下に隠れる**（下の制限） |
| キーボードの出し入れ | 2 つの行がキーボードの上に付いて動く（`imePadding`：ページの枠は自分で IME の分を足す。MainScreen は scaffold の inset を消費している）。JS の `focus()` ではキーボードは出ない（Android の WebView は操作のない focus で IME を出さない）：本文をタップで出る |
| テーマ | 「表示」の設定（端末に合わせる / ライト / ダーク）に `setTheme` で追う。ライト `rgb(255,255,255)`、ダーク `rgb(23,24,29)` |
| 回転 | Activity が作り直され、ホストも作り直して本文を読み直す（`ready` 48〜69 ms、10 万字 394〜399 ms）。編集中と 見たまま / Markdown の選択は残る（`rememberSaveable`）。カーソルの位置は失う |
| 画像 | アプリの行の「画像」→ フォトピッカー → `uploadCanvasImage`（pending）→ `insertImage` → `![](attachment:<id>)` が本文に入り、`https://appassets.androidplatform.net/attachment/<id>` を `shouldInterceptRequest` がセッション付きで返して表示（1080 × 2424 の写真）。保存した本文にその行がある |
| 保存の状態機械 | 10 万字に 22 字足すとサーバの 100,000 字の上限で `BLOCKED` → 「保存できませんでした」の帯と「本文をコピー」（Markdown と同じ経路） |
| 見たまま ↔ Markdown | 「2 段目」にカーソル → Markdown は 5 行目で開く → 見たままに戻すと「2 段目」。`load` の後の `focus` を送らないようにして通った（下） |

試作の途中で直したもの：`AssetsPathHandler` は接頭辞を剥がして assets の根から引く（`/editor/` に登録すると `index.html` を根に探して
`ERR_INVALID_RESPONSE`）。ページの枠は IME の分を自分で足す（MainScreen は scaffold の inset を消費する。足さないと 2 つの行が
キーボードの下に隠れる）。`load` の後の `focus` は送らない：Android の WebView ではフォーカスの無いエディタへの `focus()` が
DOM のカーソルを先頭に置き（`load.caretLine` で置いたカーソルが消える）、キーボードも出ない。英語の 「WYSIWYG | Markdown」 が
折り返したので 1 行に。

**変換中のマージで相手の行が消える**（データの消失、§30.4 と同じ穴。コミット 「Android: …」）。`EditorSession` は saver の
`canReplace` を true のままにしていた。保留された `replace` はエディタの次の編集で捨てられ、その `changed`（マージの前の本文）を
`saver.edit` がマージ済みの版の上に保存して相手の行を消す（JVM のテストで再現：直す前は 3 行目が元に戻る）。直し：`start`〜`end` の
間 `canReplace` を `editorQuiet` にした。静かとは、`editorFocused`（WebView にフォーカスがあり、IME が出ているか物理キーボードが
ある）でなく、最後の `changed`・`command`・`insertImage` から 1 秒たち、答えを待つ `requestBody` が無いこと。フォーカス中の保存は
エディタの本文の元の版の上に送られサーバがマージする。`caret`（エディタのフォーカスが外れた）と、キーボードが隠れたとき
（戻るのジェスチャでは WebView にフォーカスが残り `caret` が来ないので、Compose の IME の inset で見る）に `letGo`：1.1 秒後に
静かなら `flush`（書き出し待ちは保存、無ければマージされた版を読んで `replace`）。離れるときは最後の本文の答えまで保留し、
答えた本文が最後に書いた / 渡した本文と同じなら saver に入れない（Markdown のエディタが先に取り込んだマージを戻さない）。
`end` は saver の規則が自分のものなら true に戻す（Markdown のエディタが先に入れた規則は残す）。テスト
`whileTheEditorIsFocusedAMergeWaitsAndNothingIsLost` ほか 2 つ。エミュレータでも上の表のとおり両方残る。

**レビュー v0.1.49 の #1・#3 への対応**（2026-10-10、コミット 「Android: …」）。
- #1（書き出し待ちの間に届いたマージ）：指摘の手順（元 `a\nb\nc`、自分の `A\nb\nc` の保存中に `AA` が WebView の 300 ms 待ちにあり、
  相手が `a\nb\nREMOTE`、応答は `A\nb\nREMOTE`）を `test/EditorMergeRaceTest.kt`（5）で再現した。BridgeSink の規則（300 ms の書き出し・
  変換中と書き出し待ちの保留・書き出しで保留を捨てる・`requestBody` の即答・blur で書き出してから `caret`）を真似る WebView 役と、
  本物の `CanvasSaver`・`EditorSession`・`FakeCanvasServer` を繋ぐ。打鍵中・変換中・直後の `requestBody`（前後どちらも）は、上の
  `editorQuiet` の修正（6f5e857c）の後の main で既に `AA\nb\nREMOTE` になり、次の保存の `baseRevId` は自分の `A\nb\nc` の側の版
  （マージ後の head ではない）。**まだ消えた**のは、書き出し待ちのままキーボードを閉じた場合（戻るのジェスチャ、または閉じる IME が
  変換を確定した直後）：`editorFocused` は IME の inset が消えた時点で偽になり、最後の `changed` から 1 秒たっていれば静かと見なされ、
  その間に届いた応答で基準をマージ後へ進め、保留された `replace` が書き出しで捨てられて REMOTE が消えた。直し：(1) `editorFocused` は
  WebView のフォーカスだけで見る（浮くキーボード・物理キーボード・閉じかけの IME は inset に出ない）。(2) キーボードが隠れたら
  画面がエディタを blur（書き出してから `caret`）し、WebView のフォーカスを外す（`MobileEditorHost.letGoOfFocus`）。マージはそれまで
  保留され、外れた後に来る（見え方は前と同じ：キーボードを閉じると約 1 秒で出る）。(3) `letGo` も編集と同じく 1 秒の静けさを
  始める（その後の書き出しはマージの前の本文）。この時点では橋の契約（`bridge.ts`）を変えていない（本文の世代は下の「橋の版 2」で）。
- #3（閉じるときの最後の入力）：`release()` が先に `released` を立て、送る口も受ける口も閉じたため、WebView の 300 ms 待ちにある
  最後の入力が保存されなかった。ホストの寿命を `editor/EditorHostLifecycle.kt` に分けた：**閉じかけ**（`release` 後。最後の
  `requestBody` を送り、答えを受けて `CanvasSaver` に渡し、すぐ保存）と**破棄済み**（WebView が無い。何も送らず受けない）。
  `detach` と `release` はどちらの順でも同じ終わり方（要求は 1 回）。1 秒以内に答えが無ければ `EditorSession.giveUp`：saver が持つ
  最後の `changed` をそのまま保存し（捨てない）、待っていた側には最後の行を返す。レンダラが落ちたときも同じ。離れたセッションの
  答えは、その後に開いたセッションより先に届くので、そのセッションに渡す（待っている間はマージも保留）。閉じる間はページの
  保存の状態機械を `WikiHub.hold` で持ち続け、終わってから放す（放すと `flush`）。`test/EditorHostLifecycleTest.kt`（7）。
  実機・エミュレータの instrumentation test はしていない（JVM のテストだけ）。

**橋の版 2 の取り込み**（2026-10-10、レビュー v0.1.49 の #1・#2、iOS（§30.4）と同じ規則。コミット 「Android: …」）。
- `EDITOR_BRIDGE_VERSION` = 2（版 1 の束は断って Markdown へ）。`EditorBridgeMessages.kt`：`load.gen`・`replace.gen`・`requestBody.id`・
  `changed.baseGen`・`bodyRequested.baseGen` / `id`（整数だけ：`BridgeIntSerializer`。kotlinx は `"4"` も 4 と読むが、橋は断る）。
  `bodyRequested {loaded: false}` は `WebMessage.BodyUnavailable`（`decodeWeb` が見分ける。本文の欄があっても本文として扱わない）。
- `CanvasSaver`（`sync/CanvasSave.kt`）：本文の世代 `textLineage`（自分で本文を入れ替えたら進む：最初の読み込み・端末の写し・マージ・
  相手の版・閲覧のチェック）と、前の世代の基準の版（マージを取り込んだときは `submittedRevId` と送った本文、相手の版を読んだときは
  前の基準）。`edit(text, basedOn = baseGen)` が前の世代を名指したらその版に戻して保存し、サーバがもう一度マージする。送信中に
  戻ったときは、その答えで基準を動かさない（答えはその送信の世代の基準になる）。
- `EditorSession`：`load` / `replace` に `gen`、`changed` / `bodyRequested` の `baseGen` を `edit` に。`requestBody` に id（プロセスで
  一意）を付け、違う id の答えは捨てる。`EditorHostLifecycle.route` は id で答えを頼んだセッションに渡す（id の無い版 1 の形は今までの
  順）。`loaded: false` の答えは本文にせず（待っていた側には最後の行）、今のセッションが `load` を送り直す。`editorQuiet`
  （フォーカス・1 秒）は `replace` をいつ送るかの見た目の判断として残した。
- `onRenderProcessGone`（#2）：その WebView は使い直せないので捨て、新しい WebView でページを読み直す（`webView` は Compose の状態で、
  画面は `key` で差し替える）。`EditorHostLifecycle.pageLost`：離れるセッションは諦め（状態機械が持つ本文を保存）、今のセッションは
  待っている `requestBody` を諦めて（状態機械の本文のまま）読み直しの間は何も送らず、次の `ready` で人・絵文字・`load`（状態機械の
  今の本文・世代・カーソルの行）を送り直す。画面を閉じかけ・WebView が作れない・1 つの画面で 3 回落ちたときだけ、今までどおり
  `failed` で Markdown に戻して通知する。
- テスト：`EditorMergeRaceTest` の WebView 役が版 2 を話す（取り込んだ `gen` を `baseGen` に、捨てた `replace` では動かない、
  `bodyRequested` に id）。iOS の #1 の場面をフォーカス中と「静か」（フォーカスが見えない）の両方で：300 ms の書き出し待ち・変換中
  （捨てる / 終わって入れて gen 2 の上に書く）・すぐの `requestBody`（前後）・相手の版を待機中に読んだ後、どれもサーバに REMOTE が
  残り、`AA` の保存は自分の `A\nb\nc` の版（r3）の上。送信中に前の世代へ戻った保存（閲覧のチェックの送信中に `AA` が gen 1 で来る）
  もチェック・REMOTE・`AA` が全部残る。`baseGen` の無い版 1 の `changed` は今の本文の上。`rebase` を外すと 5 つ、送信中の規則を外すと 1 つが落ちることを
  確かめた。セッション・寿命：読み直しの後の `ready` で本文が入り直る、待っていた要求は諦める、`loaded: false` は保存しない、違う
  id の答えは捨てる、id で答えが届く順を問わない。実際の WebView でのレンダラの終了（`chrome://crash`）は試していない（JVM のテストだけ）。

**判定**（§22.7 の表「M153a 試作」の基準：「Markdown の編集より明らかに良い・壊れない」）

Android は**基準を満たす**（エミュレータの範囲で）。日本語の IME は 12 キーも QWERTY も、行内の変換・候補・変換中の削除・確定が
正しく、重複も欠けも無い。変換中のマージは失われず（保存はサーバがマージ）、キーボードを閉じると出る（上のデータの消失を直した後）。10 万字は 0.25 秒で立ち上がり、打鍵は 1 フレーム、スクロールは
60 Hz。見たままの編集は Markdown の編集より明らかに良い（表・コールアウト・画像・チェックがその場で見え、`/`・`[[`・`@` が
使える）。壊れない：保存・マージ・衝突・上限・オフラインはネイティブの状態機械のまま。M153c（Android の仕上げ）に進んでよい。
残るのは実機（Pixel / 低い端末）の数字と、下の制限。

**制限（M153c へ）**（M153c で対応した：§30.7 の表）

- フォーカス中は相手の編集がエディタに出ない（キーボードを閉じると出る）。iOS と同じ（§30.4 の制限）。橋の版 2 で捨てられた
  `replace` があっても相手の行は消えなくなったので、`canReplace` を `editorQuiet` から外せば打鍵の合間にも出せる（M153b / M153c で決める）。
- OS の選択メニューが浮くツールバー（M155）を隠す。同梱エディタは `pointer: coarse` で浮くツールバーを出さない（書式は下の行にある）か、
  選択の下に出す（Desktop の成果物の変更。iOS と共通）。
- 同梱エディタの `focus` はフォーカスの無いときに選択を保つべき（`editor.commands.focus(selection.from)`）。それまで Android は送らない。
- 横向きでは上の帯 + 2 つの行 + 下のナビでエディタがほぼ消える（10 万字の帯つきで 36 CSS px）。横向きではアプリの行を隠す、または
  書式の行だけにする。
- 回転でカーソルの位置を失う（`caret` をホストに残して `load.caretLine` に渡せば済む）。
- 画像のキャッシュはホストごと（ページを開き直すと取り直す）。`LruCache` 16 MB。
- `height` と `focusTitle` は使っていない。`needPeople` は毎回全部を送り直す。
- 子ページ・データベース・埋め込みの作成は出ない（§30.3 のとおり）。既にある埋め込みはカード。
- CI：`.github/workflows/ci.yml` の android ジョブは bundle を作らないので、`apps/desktop` で `npm ci && npm run build:mobile-editor` を
  先に走らせる 1 手（または desktop ジョブの成果物を渡す）が要る（この試作では ci.yml を触っていない）。
- エミュレータ（SwiftShader）の数字で、実機は未計測。Gboard 以外の IME（ATOK・Samsung）も未計測。

### 30.6 M153b の実装（iOS：見たまま編集を既定に、2026-12-03）

利用者の希望（2026-12-03「ドキュメント、Notion の使いやすさをできるだけ再現したい」、2026-10-08「スマホでも見た目のまま編集できるように
なってほしい（Notion のように）」）を受けて、§30.4 の試作を iOS の既定の編集にした。§30.4 の「制限（M153b へ）」を直し、Notion の
スマホの道具（＋・変換・ページへのリンク）を書式の行に足した。同梱エディタ（束）の変更は Android と共通で、橋の版は 2 のまま（足した
ものはどちらの側も省ける）。方言・サーバ・API・保存の状態機械の変更なし。

**既定でオン**

- 設定は 「ドキュメントの見たまま編集」（「（試作）」を外した）。端末ごと、既定はオン。鍵は試作と同じ `chikuwa.docs.wysiwyg`：試作は
  既定オフで、スイッチを動かしたときだけ値を書くので、鍵が無い人（触っていない人）はオン、試作でオフを選んだ人（`false` が書いてある）は
  オフのまま。`@AppStorage` の既定は `MobileEditorSettings.enabledByDefault`、読み方は `enabled(in:)`（XCTest で 3 通り）。
- 編集中の 「見たまま | Markdown」 はそのまま（Markdown が逃げ道。選んだ方は端末に残る）。

**判断 1：フォーカス中もマージを入れる（`canReplace` から `editorQuiet` を外す）**

- M153a は、エディタにフォーカスがある間（と最後の編集から 1 秒）は保存の状態機械がマージ済みの本文を取り込まず、キーボードを閉じると
  相手の編集が出た。M153b は Desktop と同じく打鍵の合間にも出す：セッションは `saver.canReplace = { true }` にし、保留はエディタ自身の
  規則（IME の変換中と書き出し待ち（300 ms）の間は `replace` を入れず、先に出た編集が捨てる）だけにした。捨てた `replace` の後の編集は
  `baseGen`（橋の版 2）で前の世代の版の上に保存され、サーバがもう一度マージするので、相手の行は消えない。Android（M153c）も同じ判断。
- **外すと開く穴と、その塞ぎ方（`seq`）**：フォーカス中にも `replace` を送ると、エディタの最新の `changed` がアプリへ向かっている間に、
  それを含まないマージ（保存の答え・相手の版の読み直し）が届くことがある（Desktop は同じ JS の中なので起きない）。エディタは書き出し
  待ちでも変換中でもないのでそれを入れ、打ったばかりの文字が画面から消える。続けて打つと次の `changed` はマージ済みの本文の上の文字に
  なり、途中の文字は保存されずに失われる（テストで再現）。直し：エディタは `load` からアプリへ渡した本文の数を `changed.seq` /
  `bodyRequested.seq` で知らせ、アプリは最後に保存の状態機械へ入れた `seq` を `replace.seq` に付ける。エディタは自分の数より小さい
  `seq` の `replace` を、編集に捨てられた保留と同じく捨てる（`baseGen` は動かない）。途中の `changed` が届くとアプリはそれを前の世代の
  版の上に保存し、サーバのマージの後で新しい `seq` の `replace` を送る。
- フォーカスが外れた 1 秒後の `flush`（`catchUpAfterBlur`）・`editorQuiet`・`editorFocused` は無くした。`detach` は `canReplace` を
  戻さない（先に開いた Markdown のエディタの規則を消していた）。
- テスト（`MobileEditorSessionTests`）：束の規則を写した `EditorModel`（変換中・書き出し待ちの保留、編集が捨てる、`seq` の古い
  `replace` を捨てる、送ったものを届けるまで持つ）と本物の `CanvasSaver` + `FakeCanvasServer` で、§30.4 #1 の場面（変換中にマージが
  届く → 確定した文字が保留を捨てる → 相手の行も自分の文字も残り、マージ済みの本文がキーボードを出したまま入る）と、`seq` の場面
  （`seq` を見ない束では途中の 「B」 が失われる、見る束では残る）。レビュー v0.1.49 #1 のテストは「静か」と「フォーカス中」の 2 通り
  から、常に `replace` を送る 1 通りに。

**判断 2：`pointer: coarse` では浮くツールバーを出さない**

- iOS 26 では OS の選択メニューが浮くツールバー（M155）に重なり（§30.4）、Android では OS のメニューの下に隠れた（§30.5）。選択の下に
  離して出す案は、選択が画面の下の方だとキーボードの裏に入り、OS のハンドル・拡大鏡とも重なるので採らなかった。束の `mobile.css` で
  `@media (pointer: coarse) { [data-selection-toolbar] { display: none } }`（Desktop / Web の CSS は変えない）。マークとリンクは
  ネイティブの書式の行に、「変換」 は新しい `command: turnInto` に。行内の数式（Σ）はスマホでは浮くツールバーから付けられない
  （`$…$` と打てば変わる）。

**書式の行**（`MobileEditorToolbar`）

- 取り消し・やり直しを左に、画像・キーボードを閉じるを右に固定し、その間の書式だけを横スクロールに（402 pt の幅で固定の 4 つと書式の
  5 つほどが見える）。書式の順は ＋（`/` のメニュー、`command: slash`）・変換（`turnInto`）・見出し ▾・太字・斜体・取り消し線・コード・
  箇条書き・番号・チェック・引用・コードブロック・`@`・ページへのリンク（`pageLink`：`[[` を入れてページの候補）・リンク・表・区切り線・
  インデント・解除。
- 状態：束が `selection {active, block, canUndo, canRedo}` を送り（1 フレームに 1 回まで、変わったときだけ、`load` ごとに 1 回）、
  ON のボタンは色の付いた四角（VoiceOver は「選択中」）、取り消し・やり直しはできないとき薄く、変換は `block` が無い（表・画像など）
  とき押せない。
- 横向き（`verticalSizeClass == .compact`）：見たままのとき 「見たまま | Markdown」 の段を隠し、行を 44 pt から 36 pt にして右端に
  「…」（「Markdown で編集」）を置く。段（約 45 pt）と 8 pt の分だけ本文が高くなる（計算：iPhone 17 Pro の横向きでキーボードの上の
  WebView が 51 pt → 約 104 pt。実機で見る）。

**キーボード**

- Markdown のエディタでキーボードが出ていた状態で 「見たまま」 に切り替えると、`load` の後に `focus` を送る（`focusAfterLoad`）。
  「セクションを編集」 で見出しの行から開くときも。シミュレータ（iOS 26.5）で、ネイティブから送った JS の `focus` で WebKit の内容の
  ビューが first responder になり `keyboardWillShow` が来ること（入力の開始を断られない）、カーソルが `load.caretLine` の行のまま
  （8 行目 → 8 行目）であることを確かめた。見たまま → Markdown は前から `CanvasTextView` がその行でキーボードを出す。
- 束の `focus`：フォーカスの無いエディタに `focus` が来たら、ProseMirror の `view.focus()`（観測を止めて DOM に焦点を移し、自分の
  選択を DOM に書く）で今の選択を保ち、カーソルを見える所へ。TipTap の `focus()` はスマホでは DOM に先に焦点を移し、次のフレームで
  選択を読み直すので、Android の WebView が先頭に置いたカーソルを読んでいた（§30.5）。念のため、次のフレームで選択が文書の先頭に
  動いていたら元に戻す。

**束（Desktop の成果物）の変更：両方のスマホ向け**（コミット 「Mobile editor bundle: M153b bridge additions for both phones」）

| 変更 | 中身 |
| --- | --- |
| `changed.seq`・`bodyRequested.seq` → `replace.seq` | 判断 1。`BridgeSink.seq`・`handOver()`（`bodyRequested` は、アプリがまだ持たない本文のときだけ 1 つ進む）。変換の後に入れる保留も入れる時に `seq` を見る |
| `selection` | 書式の行の状態。`PageEditorEnv.onSelection(editor)`（Desktop / Web は渡さない）、`bridgeEnv.tsx` の `editorSelectionState`・`selectionReporter` |
| `command` に `turnInto`・`pageLink`（計 24） | `turnInto` は ⌘/ と同じ 「変換」 の一覧（カーソルのブロック。ページ・コールアウト・トグルの直下の行（段落・見出し・リスト・コード・数式）でなければ何もしない）。`pageLink` はカーソルに `[[` を入れる（ページの候補が開き、`needPages` が来る） |
| `focus` は選択を保つ | 上の「キーボード」 |
| `pointer: coarse` で浮くツールバーを出さない | 判断 2 |
| 空の行の案内を 1 行に | `app.css`：`p.is-empty::before` を `float` + 高さ 0 から `position: absolute; left: 0; right: 0; white-space: nowrap; text-overflow: ellipsis` に。狭い幅で折り返して次のブロックに重なっていた。Desktop / Web でも狭い枠では 「…」 で切れる |

Android（M153c）がこれを使うには：`changed` / `bodyRequested` の `seq` を読み（無ければ何もしない）、`load` を送るたびに忘れ、
`replace` に最後に保存の状態機械へ入れた `seq` を付ける（`bodyRequested` の `seq` は答えを `edit` に渡したときに取る）。`selection` を
読む型を足す（知らない型は `refused` のログになるだけ）。`bridge_messages.json` の末尾に native_to_web 2 つ（`seq` 付きの `replace`、
`command: turnInto`）・web_to_native 3 つ（`seq` 付きの `changed` と `bodyRequested`、`selection`）・refused 1 つ（整数でない
`replace.seq`）を足したので、件数を数えるテストは 18 / 17 / 8 に。

**計測**（シミュレータ iPhone 17 Pro / iOS 26.5、Debug、M5 Max。ホストはほかのセッションのビルドとシミュレータで混んでいて（load
average 約 70）数字は揺れる。実機ではない。使い捨ての XCTest（アプリをホストに WKWebView と書式の行を窓に置き、`takeSnapshot` /
`drawHierarchy` で画像を取る）で測り、コミットしていない）

| 項目 | 結果 |
| --- | --- |
| 10 万字（docs の Markdown を 8,000 字ずつつないだ 99,500 字、高さ 95,035 px）の `load` → 2 フレーム後（§30.4 と同じ `timedLoadScript`、ページの中で測る） | 新しいページの最初の `load` 198〜278 ms（9 回。最初の 1 組はホストがさらに混んでいて 380〜384 ms）、同じページの 2 回目以降 133〜245 ms。§30.4 の 651〜669 ms から下がり、§22.7 の目標 300 ms にほぼ入る |
| 先に 3,000 字の見本を `load` しておいた場合（温めの延長の案） | 見本 53〜83 ms、その後の 10 万字 172〜220 ms。差が 2 割に届かないので入れていない（実機で 300 ms を超えるなら入れる） |
| ページの立ち上がり（WebView の作成 → `ready`） | 265〜434 ms（§30.4 は 502〜517 ms）。温めで画面を開いたときに済む |
| Release の構成 | 測っているのはページの中の時間で、同梱の JS は Debug / Release で同じ本番ビルドなので、アプリの構成は効かない。実機の数字は利用者の確認に残す |
| `focus`（ネイティブから） | 内容のビューが first responder、`keyboardWillShow` 1 回、`document.activeElement` はエディタ、カーソルの行は変わらない |
| 空の行の案内（402 px） | 1 行（`white-space: nowrap`、末尾 「…」）、段落の高さ 28 px、次のブロックの上端 = 段落の下端（重ならない） |
| 浮くツールバー | 文字を選ぶと DOM にはあるが `display: none`（WKWebView で `matchMedia('(pointer: coarse)')` は真）。`selection` は `block: "text"` |
| `command: turnInto` | 「変換」 の一覧が開き、今の種類（テキスト）に ✓ |
| 書式の行 | 縦 402 pt：固定の 4 つと書式の 5 つ、太字・見出しの ON が四角、やり直しが薄い。横 874 pt：全部と 「…」 が 1 行に入る |

**残る制限（実機で確かめること）**

- 実機（iPhone）の 10 万字の最初の表示・打鍵・メモリ。
- 日本語の IME：ライブ変換・ATOK など、ハードウェアキーボード、iOS 18 での QWERTY ローマ字（§30.4 のまま）。フォーカス中にマージが
  入るときの変換中の見え方（保留されるので変わらないはず）。
- フォーカス中に相手の編集が入るときのカーソル：Desktop の `applyMerge` と同じく変わったブロックだけ差し替える。カーソルのある
  ブロックを相手が変えたときは、行の中の位置が動きうる。
- iOS 26 の OS の選択メニューとネイティブの書式の行：浮くツールバーは消えたので重ならないはず。選択したまま行の 「太字」 などを押した
  ときに選択が保たれるか（行のボタンはフォーカスを取らない）。
- 横向きの本文の高さは計算の値。
- VoiceOver で 10 万字のページを読む重さは未計測（シミュレータでは VoiceOver が動かず、XCUITest のアクセシビリティの木の取得は 1 回
  60 秒以上：§30.4）。
- 画面全体（`WikiPageDocument` の 見たまま ↔ Markdown・横向きで段を隠す・「…」 の切り替え）は部品ごとに確かめ、ログインしたアプリを
  通しで操作する確認はしていない。
- 子ページ・データベース・埋め込みの作成は出ない（橋の契約は変えていない。後の段）。既にある埋め込みはカード。

### 30.7 M153c の実装（Android、2026-12-03）

§22.7 の表「M153c Android」。§30.5 の試作を Android の既定の編集にし、§30.5 の「制限（M153c へ）」のうちコードで直せるものを直して、
スマホで Notion に近い操作（＋・変換・ページへのリンク・題名の欄）を足した（利用者の希望 2026-12-03「ドキュメント、Notion の使いやすさを
できるだけ再現したい」）。方言・サーバ・API の変更なし。同梱エディタ（束）は M153b（iOS、§30.6）の追加（`seq`・`selection`・
`turnInto` / `pageLink`・選択を保つ `focus`・`pointer: coarse` で浮くツールバーを出さない・空の行の案内を 1 行に）をそのまま使い、
Android 側では束を変えていない。

**既定と設定**：「自分」→「表示」→「ドキュメント」の 「ドキュメントの見たまま編集」（「試作」を外した）は**既定でオン**、端末ごと。
保存は `docs_wysiwyg` に `on` / `off` を明示して書き、何も無い（一度も触っていない）ときはオン。試作は既定オフで、オンを `on`、
オフを「キーが無い」で書いていたので、試作でオンにしてからオフに戻した人は「一度も触っていない」と見分けられず、一度だけオンになる
（以後のオフは `off` で残る）。編集画面の 「見たまま | Markdown」 と、そのページの最後の選び方（`docs_wysiwyg_choice`）は今までどおり。

**`canReplace` の判断（iOS の M153b と同じ）**：`EditorSession` は保存の状態機械の `canReplace` に触らない（いつも true）。M153a の
`editorQuiet`（フォーカス中とその 1 秒後はマージを入れない）をやめたので、相手の編集は**キーボードを出したまま、打鍵の合間に出る**
（Desktop と同じ）。打っている文字を消さないのはエディタ側の 3 つの規則：

1. エディタは IME の変換中と書き出し待ち（打鍵から 300 ms）の `replace` を保留し、先に書き出した編集で捨てる（§30.3）。
2. 本文の世代（橋の版 2）：捨てた `replace` の前の本文に書いた `changed` は `baseGen` でその世代の版の上に保存され、サーバがもう一度
   マージする。
3. エディタの文字の数（M153b の `seq`）：`changed.seq` / `bodyRequested.seq` はエディタが `load` から渡した本文の数、`replace.seq` は
   アプリが取り込んだ最後の数（`load` ごとに 0 から）。数が小さい `replace` は、アプリがエディタの最新の本文を読む前に作ったマージなので、
   エディタが捨てる。

3 が無いと穴が 1 つ残る（`EditorMergeRaceTest` で再現）：`changed`（`AA`）がメインスレッドへ向かう途中でマージが作られると、
エディタには待つものが何も無いので `replace` がそのまま入り、`AA` が画面から消える。続けて打った文字はマージの世代の上に書かれ、
`AA` は失われる（Markdown への切り替えで `requestBody` の答えとすれ違ったときも同じ）。`seq` があれば捨てられ、`AA` を保存した後の
マージが改めて来る。途中で、束を変えずにアプリだけで塞ぐ案（ページに入力の観察を足し、入力と橋のメッセージに 1 つの通し番号を振って
「最後の入力より後に書き出しが届いた」ときだけ `replace` を送る）も作ったが、`seq` が同じ穴を橋の契約で塞ぐので採らなかった。

**§30.5 の「制限（M153c へ）」への対応**

| 制限 | M153c |
| --- | --- |
| フォーカス中は相手の編集が出ない | 上の判断。キーボードを出したまま打鍵の合間に出る（エミュレータ：別の人が API で足した行が、キーボードを閉じずに出た） |
| OS の選択メニューが浮くツールバーを隠す | 束が `pointer: coarse` で浮くツールバーを出さない（M153b）。書式はアプリの行にある。長押しで選ぶと OS のメニューだけが出ることを確かめた |
| `focus` が選択を保たない | 束が保つ（M153b）。見たまま ↔ Markdown と回転の後、キーボードが出ていたらアプリが `focus` を送り、WebView にフォーカスを渡して IME を呼ぶ（Android の WebView はスクリプトの `focus` では IME を出さない）。Markdown へ切り替えたときは Markdown の欄がフォーカスを取る |
| 横向きでエディタがほぼ消える | 横向き（窓の高さ 480 dp 未満）でキーボードが出ている間は、題名の欄・ページの帯・アプリ全体の上の帯（`AppController.editorWantsRoom`）を本文に譲り、書式の行と本文だけにする。Pixel 9 の横向きの Gboard の上に約 2 行の本文と書式の行が残る |
| 回転でカーソルを失う | 離れるエディタの最後の答え（`bodyRequested` / `caret`）の行をページごとに覚え（`EditorCarets`、プロセスの間）、作り直した画面のエディタが `load.caretLine` に使う。キーボードが出ていたら（回転がキーボードを先に下ろすので、下ろした時刻も保存する）`focus` で戻す |
| 画像のキャッシュがホストごと | ワークスペースで 1 つ（`EditorImages`、メモリの 1/16、8〜32 MB）。鍵にサーバを含め、ワークスペースの切り替えとログアウトでほかの画像のキャッシュと一緒に消す |
| `height` と `focusTitle` を使っていない、`needPeople` は毎回全部 | `focusTitle` で本文の上の題名の欄へ（下）。`needPeople` は前に送った名簿と違うときだけ送り直す。`height` は今も使わない（WebView は画面を埋めて自分でスクロールする） |
| 子ページ・データベース・埋め込みの作成が出ない | 変わらず（橋の契約の変更が要る。後の段階） |
| CI の android ジョブが束を作らない | M153a のコミット dae821d6 で済んでいた（Node を用意して `npm ci && npm run build:mobile-editor`）。`apps/android/scripts/release-android.sh` も `bundleRelease` の前に作り直す |
| 実機・ほかの IME が未計測 | 変わらず（下の制限） |

**スマホでの Notion に近い操作**

- **書式の行を 1 段に**（iOS と同じ）：束の下の行はページを読んだとき（`ready`）に足す style で隠し、アプリの行（Compose）だけを
  キーボードの真上に置く。並びは ＋（カーソルの位置で `/` のブロックのメニュー）・変換（`turnInto`：カーソルのブロックの「変換」の
  一覧。今の種類に印）・太字・斜体・取り消し線・コード・リンク・`@`（人）・ページへのリンク（`pageLink`：`[[` とページのメニュー）・
  画像・字下げを戻す・字下げ（ここまで横にスクロール）、取り消し・やり直し・キーボードを閉じる（右端に固定）。`selection` で
  マークの ON を色で示し、取り消し・やり直しは戻せないときに薄く、変換はブロックが無いとき（表・画像）に押せない。
- **題名の欄**：本文の上に、読む画面と同じ大きさの題名（とアイコン）。触ると直せ、欄を離れるか次へ（Enter）で 「題名を変更」 と同じ
  保存（空なら元に戻す）。Enter と物理キーボードの ↓ で本文へ、本文の最初の行の ↑（`focusTitle`）で題名へ。本文を下へ
  スクロールすると題名は本文に場所を譲り、先頭に戻ると出る。
- **背景**：ページの背景をアプリの背景に合わせた（WebView は透明、束の `html` / `body` の背景を同じ style で透明に）。題名と本文が
  読む画面と同じ地の上に並ぶ。
- `caret`（キーボードを閉じた・題名へ移った）で書き出された本文はすぐ保存する（2 秒待たない）。

**エミュレータで見つけて直したもの**

- **変換の一覧が空**：Compose の `AndroidView` はレイアウトの指定の無いビューに WRAP_CONTENT を付け、高さが WRAP_CONTENT の WebView は
  ページを高さ 0 で組むため、CSS の `vh` が 0 だった（`100vh` = 0、`innerHeight` は 522）。束の一覧の `max-h-[70vh]` が 0 になり、
  枠だけが出た。WebView に MATCH_PARENT を付け（`vh` = 522）、温めるときも画面の大きさで組んでから読む。Desktop の束の CSS も
  `min-height: 60vh` などで同じ影響を受けていた。
- 回転でキーボードが戻らない：回転は画面の状態を保存する前にキーボードを下ろすので、「出ていた」と「下ろした時刻（3 秒以内なら
  出ていたことにする）」の両方を保存する。

**計測**（エミュレータ ChikuwaChat_Pixel_9、API 36 Play arm64、SwiftShader、WebView（Chrome 158.0.8127.94）、Gboard 18.5.6、
Apple M5 Max。実機ではない。アプリの logcat（`MobileEditor`）と Chrome DevTools（CDP）で）

| 項目 | 結果 |
| --- | --- |
| ページの立ち上がり（WebView の作成 → `ready`） | アプリ起動後の最初 744〜1,037 ms、温まった後 73〜163 ms（画面を開いたときに作るので、「編集」を押す前に済む） |
| 本文の表示（`load` → 最初の `height`） | 見本のページ（約 100 字）25〜45 ms（回転の後の読み直しを含む）、そのプロセスで最初の表示 211 ms。10 万字（98,792 字、88,871 px）128 ms |
| 10 万字の `load` → 2 フレーム後（ページの中で 4 回） | 87〜88 ms（M153a のこの AVD は 242〜250 ms。§22.7 の目標 300 ms の中） |
| 打鍵（10 万字、CDP `Input.insertText` で日本語と英数字 22 字 × 2 回、`beforeinput` → 次のフレーム） | 中央値 8.9 / 10.1 ms、p90 14.8 / 16.8 ms、最大 17.4 / 18.4 ms（ほぼ 1 フレーム）。1 打の書き出し（10 万字の Markdown 化）で 50 ms を超える長いタスクは出なかった |
| スクロール（10 万字、フリック 3 回、`dumpsys gfxinfo`） | 213 フレーム、中央値 17 ms、p90 23〜26 ms、p99 29〜38 ms、遅れたフレーム 1.9〜2.4 %。題名が場所を譲り、キーボードが閉じる最初のフリックだけ中央値 25 ms・5.2 % |
| 相手の編集 | キーボードを出したまま、別の人が API で足した行が約 1 秒で出た（キーボードは閉じず、打った文字も残った） |
| 回転 | 縦 → 横で `load.caretLine` に引用の行（9 行目）、キーボードが戻る。横で本文は約 2 行 + 書式の行 |
| 見たまま ↔ Markdown | キーボードを出したまま Markdown へ → Markdown の欄がカーソルの行でキーボードを出す。見たままへ → 同じ行にカーソル、キーボードが戻る |

実機（Pixel など）の数字、ATOK・Samsung などほかの IME、ハードウェアキーボードは利用者の実機で確かめる。日本語の IME（12 キー・
QWERTY ローマ字）の変換は M153a（§30.5）の確認のまま（IME の経路は変えていない。今回のエミュレータでは英字で打った）。

**テスト**：`EditorBridgeTest`（9：`bridge_messages.json` の 18 / 17 / 8 件、`seq` と `selection` の復号、`block` と `active` は
文字列のまま（M156 の `toggleH1`〜`toggleH3` や新しい名前で断らない）、`turnInto` / `pageLink`）、`EditorSessionTest`（26：変換中の
マージを渡して何も失わない、`canReplace` はセッションのものではない、`replace.seq` は取り込んだ最後の数で `load` ごとに 0、答えを
待つ人のいない `bodyRequested` は数えない、`selection`、`needPeople` は変わったときだけ、回転のカーソル、キーボードは最初の `load`
だけ、`caret` ですぐ保存）、`EditorMergeRaceTest`（11：WebView 役は `seq` を数えて古い `replace` を捨てる。送信中の `changed` と
すれ違うマージ、Markdown への切り替えの答えとすれ違うマージを `seq` あり / なしで流し、**なしでは `AA` が失われ、ありでは残る**。
打鍵中・変換中・すぐの `requestBody`・相手の版・送信中に前の世代へ戻る・キーボードを閉じる、どれもサーバに両方が残り、キーボードを
出したまま相手の行が出る）、`EditorHostLifecycleTest`（10）。

**残る制限**

- 実機の数字・ほかの IME・ハードウェアキーボードは未計測（上）。
- 変換（`turnInto`）の一覧はフォーカスを一覧の項目に移すので、キーボードが閉じる（束の動作。選ぶと本文に戻るが、キーボードは本文を
  触ると出る）。`load` の直後の `selection` はブロックを持たず（null）、カーソルを動かすまで変換のボタンが薄い。どちらも束の側の話
  （M153b の担当に伝える）。
- 題名の Enter は本文の「前のカーソルの位置」へ行く（Desktop は本文の先頭。橋に「先頭へフォーカス」が無い）。
- 子ページ・データベースの作成と埋め込み、コールアウト・トグルの色などの Notion の残り（§30 の M156〜M157）は橋の契約の変更が要る。
- 横向きでキーボードが出ている間はページの帯と上の帯が隠れ、保存の状態と 「見たまま | Markdown」 はキーボードを閉じると見える。

## 31. Claude から読む・書く（MCP、M199）

Claude（claude.ai・Claude Code）から、MCP の道具でページを探し（`search_docs`、§8.1 と同じ検索）、読み（`read_page`、
2 万字ずつ。木の中の場所と子ページも）、作り（`create_page`：最上位は全員か自分だけ、ページの下ならその共有を受け継ぐ。
§4 の権限どおり）、末尾に追記できる（`append_to_page`：§7.1 の保存とマージ。人の同時の編集とマージされる）。置き換え・
削除・移動の道具は無い。§8.2 と同じく、実効の権限に `workspace` の閲覧を含まない（一部の人にだけ共有した）ページは、
管理者が非公開の会話を許したときだけ扱える（自分だけのページはいつも本人に）。詳しくは docs/MCP.md §13。

## 32. M156 の実装（ブロックの仕上げ：サーバ・Desktop / Web・共通のケース、2026-12-03）

利用者の要望（2026-12-03「ドキュメント、Notion の使いやすさをできるだけ再現したい」）で、§30 の 6・7・8・9・15 を作った。方言を
足すので、先に 3 端末の契約になる共通のケース（`apps/shared/canvas_markdown.json` の `m156`（26 ケースと `outline` の 3 ケース）、
`apps/shared/inline-format.json` の `highlight`（12 ケース））を書き、Desktop / Web とサーバをそれに合わせた。iOS / Android の描画は
次の段で、同じケースに合わせる。古いケース（`blocks`・`containers` など）の形は変えていない（新しい項目は新しい節だけ）。
API・イベント・エラーコードの変更なし（OpenAPI は変わらない）。移行 0143（検索の索引の式だけ）。

### 32.1 書き方（`m156` の `_comment` が 3 端末の契約）

| ブロック | 書き方 | 細かい決まり |
| --- | --- | --- |
| コールアウトの色 | `::: callout 💡 tone=blue` | 開きの残り（前後の空白を除く）の最後の語が `tone=[a-z]+` なら外す。名前が Notion の 9 色（gray・brown・orange・yellow・green・blue・purple・pink・red）ならその色、知らない名前は無視（今までどおりアイコンの色）。大文字（`tone=Blue`）や後ろに語があるとアイコンの一部。アイコンなし（`::: callout tone=purple`）も可。トグルの見出しの `tone=` は文字 |
| トグル見出し | `::: toggle ## 見出し` | 見出し（前後の空白を除く）が `^(#{1,3})[ \t]+(\S.*)$` ならその段の見出し。`####`・`#` の後に空白なし・`##` だけはふつうのトグルの見出しの文字。中身・開閉・入れ子は今までのトグルと同じ |
| 画像の幅・揃え・キャプション | `![キャプション](attachment:<id>#w=60&align=center)` | id の後の `#` から `)` まで。`&` で分け、最初の `=` でキーと値。同じキーは最初のもの（その値が壊れていても）。`w` は先頭が 0 でない 10〜100（本文の幅の %）、`align` は left・center・right。知らないキー・壊れた値・空の項目は無視して画像のまま。`#` の中に空白か `)` があると文字の行。alt が画像の下のキャプション |
| ブックマーク | URL だけの行 | 段落の中で、前の行と後ろの行がどちらも空行か段落の外（本文・囲みの始め、見出し・リスト・表などの後）。前後の空白とタブを除いた行全体が、素の URL の規則（inline-format.json）で 1 つの URL（`https://x.com/a.` は URL と `.` なのでブックマークでない）。段落は区切り線と同じく前後に分かれる。囲みの中も読む。リスト・引用・表・見出しの中には無い。ゼロ幅空白で始まる行は文字（エディタの「リンク」） |
| 目次 | `[[toc]]` | 小文字・前に何も無い・後ろは空白とタブだけ。画像の行と同じく段落とリストを終わらせる。囲みの中でも読む（いつもページ全体の見出し）。コードの中・行内のコードは文字 |
| ハイライト | `==文字==` | 1 色だけ。開きの `==` の後と閉じの `==` の前は空白でも `=` でもない。中に `=` と改行は無い（`\=` と書く：キャンバスの方言では `\=` は `=` の文字）。ほかの行内の書き方と同じく左から始まるものが勝つ（コード・リンク・URL の中の `==` は印でない）。飾りは入れ子にしない（`==**x**==` は文字 `**x**` のハイライト）。メンションは中でもメンションに描く。メッセージは文字のまま（`\=` も） |

目次とページの右の見出しの一覧（`outline`、Desktop の `canvasText.outline`）：読む画面が描く見出し（どの深さでも。
コールアウト・トグルの中も）とトグル見出し（開きの行）。コード・引用・リストの中は入らない。文字は読む画面の文字（飾りの印・
リンクの URL・`==` なし）。押すとその見出しへ動く（閉じたトグルの中なら開いてから）。以前の右の一覧は行の正規表現だった
（閉じていない ``` の後の見出しを落としていた）が、描画と同じ字句解析に揃えた。

**古いアプリ（M156 より前）での見え方**：色の語・トグル見出しの `#`・`[[toc]]`・`==` は、その行・その文字として見える（壊れない）。
**画像の行は `#…` が付くと画像でなくなり、Markdown の文字の行として見える**（Desktop / Web・iOS（`MessageBodyView.swift` の
`imageLine`）・Android（`BodyTokenizer.kt` の `IMAGE_LINE`）の画像の行の正規表現が id の直後の `)` を求めるため。行内のリンクの形
（`(page|attachment):<id>)`）にも当たらない）。ほかに iOS の検索の抜粋（`CanvasSearch.swift` の `imageRef`）は `#w=…)` を残し、
Android の画像の数（`CanvasText.kt` の `ATTACHMENT_REF`、画像の上限の確認）は `#` の付いた画像を数えない。だから §30 の推奨のとおり
**3 端末の描画を同じ版で出す**。サーバの添付の結び付け（`doctext/body.py` の `ATTACHMENT_REF`）は `#` を気にしない。

### 32.2 サーバ

- **読む文字**（`app/core/doctext/blocks.py` の `reading_text`：検索の抜粋・メンションの抜粋・AI がページを読むとき）：コールアウトの
  開きは色の語を外したアイコン、トグル見出しは `#` を外した見出し、`[[toc]]` の行は無し、画像の `#…` と `==` を外す（行内のコードと
  コードブロックの中はそのまま）。印が無い本文は同じ文字列をそのまま返す。
- **検索の索引**（移行 0142、`BODY_SQL`）：0109 の式に、コールアウトの開きの色の語・トグル見出しの `#`・`[[toc]]` の行・`attachment:<id>`
  の後の `#…` を足した（後読みで行を限る。PostgreSQL の正規表現で確かめた）。「tone」「toc」「align」「center」ではその印のページが
  当たらない。`==` は外さない（PGroonga の字句の分け方で中の文字は別の語になり、当たる。テストで確かめた）。`canvases_search_idx`
  も同じ式。移行の式と `BODY_SQL` が同じことをテストで確かめる（0142 の戻しは 0109 の式）。
- **ギャラリーの表紙**（`wiki/databases.py` の `_FIRST_IMAGE`）：`#…` の付いた画像も行の最初の画像として読む。
- **Notion の同期**（`importer/notion_blocks.py`、NOTION_SYNC.md §4.4）：コールアウトの `color`（背景・文字の色のどちらも。`default` と、新しいコールアウトの
  既定の灰色（`gray`）は無し＝アイコンの色）→ `tone=`、`is_toggleable` の見出し 1〜3 → トグル見出し（中身はその中。リストの項目・引用の中と 3 段目は前のとおり見出しと
  中身）、ブックマークとリンクのプレビュー → URL だけの行（説明は空行の後の段落。素の URL として読めない URL は前のとおりリンク）、
  目次 → `[[toc]]`（リストの項目・引用の中は数えて書かない）、背景色の付いた文字（ほかの飾り・リンク・メンションでなく、`=` と改行
  を含まない）→ `==…==`。画像の説明 → alt とコードの言語は前から。
- **Notion の zip の取り込み**（`importer/notion_export.py`）：`<mark class="highlight-*_background">文字</mark>` → `==文字==`（`=` や
  `` ` `` を含むときと文字の色の `<mark>` はタグを外すだけ）。書き出しにはコールアウトの色・トグル見出し・目次・ブックマークの
  区別が無い（§6.1）ので、それ以外は変わらない。
- MCP の読む・書く道具は方言のまま（変更なし）。

### 32.3 Desktop / Web

- **字句解析**（`markdown.ts`）：`calloutParts`・`toggleParts`・`imageFragment`・`loneUrl`・`TOC_LINE`、ブロックに `bookmark`・`toc`、
  コールアウトに `color`（書いた色）、トグルに `heading`、画像に `width`・`align`・`fragment`、行内に `highlight`（キャンバスの方言の
  正規表現の最後の選択肢と `\=`）。
- **読む画面**（`CanvasBody.tsx`）：コールアウトの 9 色（`app.css` の `.callout[data-tone]` に brown・orange・purple・pink）、トグル見出し
  （見出しの大きさの summary、`role="heading"`、目次の行き先の id）、画像の幅と揃え（`CanvasImage` の `width`・`align`・`caption`）、
  ブックマーク（`BookmarkCard.tsx`：外のサイトは今の `link_previews` のカード（`LinkPreviewCard`、画面の近くに来てから取る）、カードが
  無い間とプレビューの無いページは URL のリンク。このサーバのメッセージは `MessageLinkCard`、キャンバス・ページなどは本文のリンクと
  同じカードやチップ）、目次（`[[toc]]`、見出しが無いときは案内の 1 行）、コード（`CodeBlockView.tsx`：言語・「折り返す」・「コピー」、
  折り返しは画面の中だけ）、ハイライト（`<mark>`、色は検索の当たりと同じ `--mark`）。右の見出しの一覧（DocPage・CanvasPane）の
  クリックは `jumpToHeading`（閉じたトグルを開いてから動く。DocPage は 1 行だけ変えた）。
- **見たまま編集**（`pageMarkdown.ts`・`pageEditorSchema.ts`・`PageEditor.tsx`・`pageEditorAtoms.tsx`・`pageEditorToolbar.tsx`）：
  - 往復：新しい属性（コールアウトの `color`、トグルの `heading`、画像の `width`・`align`・`extra`（知らない fragment の項目））と
    新しいノード（`bookmark`・`toc`）も触らなければ `src` のまま。開きは色・見出しが同じなら元の行のまま（知らない色の語も残る）。
    書き直すとき：`::: callout 💡 tone=blue`、`::: toggle ## 題`（題が空ならふつうのトグル、題が見出しに見えるふつうのトグルは
    ゼロ幅空白を前に）、`![alt](attachment:<id>#w=60&align=center&<知らない項目>)`、URL の行、`[[toc]]`、`==…==`（中の `=` は `\=`、
    書いた `==x==` は必要な所だけ `\=`）。段落の行で `[[toc]]` に見えるものはゼロ幅空白を前に。
  - ブックマークの文脈：URL だけの段落の行（リンク）が前後に文字の行が無い所に来ると、読み直したときブックマークになるので
    ゼロ幅空白を前に置く。ブックマークの前後に文字の行が来ると空行を入れる。どちらも、読んだときと前後が同じなら起きない
    （開いて閉じただけなら 1 バイトも変わらない。乱数の本文と corpus で確かめる）。
  - `/` メニュー：「トグル見出し 1 / 2 / 3」（基本）、「目次」（高度）。Markdown のエディタの `/` も同じ項目（`docEditor.applySlash`）。
  - 「変換」：見出し・段落 ⇄ トグル見出し（題が見出しの文字、中は空の行）、トグル ⇄ トグル見出し（段だけ変える）、トグル（見出し）→
    見出し・文字（題が行になり中身はその後ろ）。ハンドルのメニューと ⌘/（トグルの題の中でも）。
  - コールアウトの色：アイコンを押した箱の上の「色」と、ハンドルのメニューの「色」。「既定（アイコンの色）」と 9 色。
  - コードブロック：右上の「言語」（よく使う 25 と書いてあるもの。変えると囲みの言語を書く）・「折り返す」（画面だけ）・「コピー」。
  - 画像：下の「キャプションを追加」（alt。Enter で下の行へ、Esc で戻す）、左右の端のつまみで幅（10〜100 %、中央揃えは両側に広がる）、
    右上の左・中央・右と「元の大きさ」。左は既定なので `align` を書かない。
  - URL の貼り付け：空の行に URL だけを貼るとブックマーク、その下に「貼り付け方：ブックマーク / リンク」（次の変更で消える）。
    「リンク」はリンクの行にする（上の規則でリンクのまま書かれる）。
  - ハイライト：浮くツールバーと上の書式の行にマーカー、⌘⇧H、`==文字==` と打つ。Markdown のエディタは書式の行と ⌘⇧H で `==` を巻く。
  - HTML の貼り付け（`pagePaste.ts`）：Notion のコールアウトの色（`block-color-*`。既定の灰色は無し）、見出しを持つ summary（または Notion の書き出しの
    見出しの大きさ）をトグル見出しに、`<mark>` と Notion の背景色（`highlight-*_background`）をハイライトに。貼った画像は今までどおり
    添付しないのでキャプションは無い。
  - スマホに同梱するエディタ（`mobileEditor/bridgeEnv.tsx`）：ブックマークはリンクのボタン（押すとアプリへ）、画像は幅と揃えで描く。
    ブリッジの契約は変えていない。
- 文字（ja / en / zh-Hans）：`docs.slash.toggleH1〜3`・`docs.slash.toc`・`docs.code.*`・`docs.image.*`・`docs.callout.*`・
  `docs.bookmark.*`・`docs.toc.*`・`docs.wysiwyg.highlightKey`（スマホの束は字面のキーだけを残すので、色の名前も字面で書いた）。

### 32.4 §30 からの違い（理由）

- **コードの色付け（ハイライト）は入れない**：依存（highlight.js など）を足すことになる（CLAUDE.md の方針）、iOS / Android の描画は
  色付けしないので 3 端末で見た目が揃わない、スマホに同梱するエディタの束（1.5 MB）が大きくなる。言語の選択・コピー・折り返しだけ。
- **ブックマークは「段落の中で前後に文字の行が無い URL の行」**：§30 の「1 行に URL だけの段落」を空行で区切られた段落と読んだ。
  「参考\nhttps://…」や URL を並べた行がカードだらけにならないように（既存のページの見た目を変えすぎない）。
- **目次はコールアウト・トグルの中でも描く**（決めた）。どこに置いてもページ全体の見出し。
- **`\=` を足した**：エディタで打った `==x==` を文字のまま書けるように（方言に逃がし方が要る）。メッセージには足していない。
- **画像の揃えの既定は左のまま**（Notion は中央）：今あるページの画像の位置を変えないため。
- **知らない色・知らない fragment の項目は残す**：後の版が足した値を前の版のエディタが消さないため（色は無視して描く）。
- **題が空のトグル見出しはふつうのトグルとして書く**：`::: toggle ##` は題 `##` のトグルと読むため。
- 「ブックマーク / リンク」の選択は貼った直後だけ（Notion と同じく、何もしなければブックマーク）。

### 32.5 テスト

- 共通のケース：`m156`（26 + `outline` 3）・`highlight`（12）を Desktop が全部通す（`canvasMarkdown.test.ts`・`inlineFormat.test.ts`。
  `==a ` などの開きの繰り返しも線形の時間）。
- Desktop：`pageMarkdown.test.ts`（M156 の読み書き 7。乱数の本文の部品に新しい書き方を足した。全フィクスチャ・リポジトリの Markdown・
  3,000 の乱数の本文で開いて閉じても同じバイト、正規の形が冪等で同じブロックに読める）、`pageEditorSchema.test.ts`（本物の TipTap の
  スキーマで全フィクスチャが往復）、`m156Blocks.test.tsx`（17：読む画面の色・トグル見出しと目次の移動・ブックマークのカード・画像の
  幅・コード・ハイライト、`/` の 2 項目、Notion の HTML、エディタで開いて閉じても保存しない・トグル見出し・目次・色・キャプションと
  揃え・URL の貼り付けとリンク・⌘⇧H・コードの言語とコピー）。
- サーバ：`test_doctext_m156.py`（読む文字、表紙の正規表現（Python と PostgreSQL）、ページとキャンバスの検索、zip のハイライト）、
  `test_notion_blocks.py`（色・トグル見出し・目次・ブックマーク・ハイライト、ブックマークと目次の前の期待を直した）、
  `test_wiki_callouts.py`（移行の式は 0142 と同じ）。
- 数・ビルドの結果は IMPLEMENTATION_PLAN.md の M154〜M157 の行。

### 32.6 残り

- ~~**iOS / Android の描画**~~（済み。`m156` と `highlight` のケース、上の「古いアプリでの見え方」の 3 か所の正規表現を含む）。3 端末を同じ版で出す。
  iOS は §32.7、Android は §32.8（どちらも 2026-12-03、実装済み）。
- スマホの見たまま編集（同梱エディタ）はこの版の Desktop のエディタをそのまま使う（ブックマークはリンクのボタン）。
- ブラウザでの目で見る確認（ライト / ダーク）は jsdom のテストまで（このときは実施していない）。
- 移行：M157 が 0142 を使ったので、M156 の索引の式は 0143（`down_revision` は 0142）にした。

### 32.7 iOS（読む画面、2026-12-03）

利用者の要望（同上）で、M156 を iOS の読む画面に入れた。編集は同梱エディタ（この版の束、`npm run build:mobile-editor`）のまま。
方言・サーバ・API の変更なし。

- **字句解析**（`MessageBodyView.swift` の `BodyTokenizer`）：`tokenizeInline(_:canvas:)` にキャンバスの方言（`==…==` と `\=`。行内の
  正規表現の最後の選択肢）。`parseLinedBlocks(canvas: true)` の中の行内はすべてキャンバスの方言（リスト・引用・表・トグルの題も）。
  コールアウトは `CalloutTone.parts`（`tone=`。`CalloutTone` に brown・orange・purple・pink を足して 9 色）、トグルに `heading`、画像に
  `width`・`align`（`BodyTokenizer.imageFragment`）、ブロックに `bookmark`（`BodyTokenizer.loneUrl`）と `toc`。メッセージは今までどおり。
- **古い版の穴（§32.1 の「古いアプリでの見え方」）を直した**：`imageLine` は id の後の `#…` を受け、大文字の id も読む（Desktop の `/i`）。
  `CanvasSearch.swift` の `imageRef` は `#…)` も抜粋から外す。`CanvasText.attachmentRefs`（画像の上限 100 の数え方）も `#…` の付いた
  画像を数える（Android の `ATTACHMENT_REF` と同じ穴が iOS にもあった）。知らない fragment の項目は読み飛ばして画像のまま。
- **見出しの一覧**（`CanvasText.outline`）：行の正規表現をやめ、読む画面と同じ字句解析から作る（`m156.outline`）。本文ごとに覚える
  （Markdown のエディタがカーソルの見出しを 0.3 秒ごとに聞くため）。「このセクションを編集」の範囲と `canvas_presence` の見出しも
  同じ一覧になり、閉じていない ``` の後の見出しも数える。
- **読む画面**（`CanvasBodyView.swift`）：コールアウトの 9 色（システムの色の薄い塗りで、ライト / ダークのどちらも）、トグル見出し
  （題を見出しの大きさで描き、VoiceOver では見出し）、画像の幅（本文の列の %）・揃え・キャプション（alt を画像の下に。
  `CanvasFigureLayout`。幅の無い画像は今までどおり高さ 320 pt まで）、ブックマーク（外のサイトはタイムラインの `LinkPreviewCard`
  （描いたときに `GET /link-previews`）、カードが無い間とプレビューの無いページはリンク、このサーバのメッセージは M185 のカード、
  ページ・キャンバス・予定・ドライブ・備品は本文のリンクと同じ印）、目次（見出しが無いときは案内の 1 行）、コード（言語と
  「コピー」、文字を選べる）、ハイライト（Desktop の `--mark` と同じ色）。
- **目次から動く**：`[[toc]]` の行と右下の「目次」のメニューは、閉じたトグルを開いてから見出しへ動く（画面が持つトグルの開閉
  `CanvasToggles`、`CanvasText.togglesAround`）。以前のメニューは囲みの所まで動くだけだった。
- **Markdown のエディタ**（逃げ道）：書式の行（横に送れる）の太字の隣にハイライト（選んだ文字を `==` で巻く。Desktop の Markdown の
  エディタと同じ）。
- **§32.3 からの違い**：コードの「折り返す」は無い（iOS の読む画面のコードはいつも折り返す）。ブックマークのカードは画面の近くに
  来てからでなく本文を描いたときに取る（iOS 17 には見える範囲の通知が無い。1 ページのブックマークは多くない想定）。トグルの開閉は
  その画面の間だけ（今までどおり）。
- **テスト**：`CanvasMarkdownFixtureTests`（`m156` の 26 ケース・`tones` の順・`outline` の 3 ケース、トグルを開く行、`#…` の付いた
  画像の数と抜粋）、`InlineFormatFixtureTests.testHighlights`（`highlight` の 12 ケース、メッセージでは文字、`==a ` 5,000 回が 1 秒以内）。
  シミュレータの使い捨てのスナップショットで、9 色・トグル見出し・目次・画像・コード・ハイライトをライト / ダークで見た（コミット
  していない）。

### 32.8 Android（2026-12-03）

§32.6 の「iOS / Android の描画」の Android の分。方言・サーバ・API・同梱エディタ（束）の変更なし。見たまま編集は §30.7 の
とおり束がそのまま M156 の書き方を読み書きする。

**字句解析（`BodyTokenizer.kt`）**：`calloutParts`・`toggleParts`・`imageFragment`・`loneUrl`・`TOC_LINE`、ブロックに `Bookmark`・
`Toc`、コールアウトに `color`、トグルに `heading`、画像に `width`・`align`、行内に `Highlight`（キャンバスの方言の正規表現の最後の
選択肢と `\=`）。ハイライトの正規表現は数式と同じく展開した形（`==(?![\s\p{Z}=])([^=\n\\]*(?:\\.[^=\n\\]*)*)…==`）：
java.util.regex は選択肢のある組を 1 回繰り返すごとに再帰するので、共通の形のままでは長い印でスタックがあふれる。中身は最初の `=`
までなので、共通の遅延一致と同じ結果になる（共通のケースで確かめた）。見出しの一覧（`CanvasText.outline`）は行の正規表現をやめ、
描画と同じ字句解析から作る（`m156.outline`。トグル見出しとコールアウト・トグルの中の見出しも入る）。

**古いアプリの壊れ（§32.1）を直した**：`IMAGE_LINE` は id の後の `#…` を読み（id は大文字も。小文字にして持つ）、知らない項目・
壊れた値は無視して画像のまま。`CanvasText.attachmentRefs`（画像の上限の確認）は `#` の付いた画像も数え、検索の抜粋の
`readableSnippet` も `#…` を残さない。

**読む画面**（キャンバスとページ。`CanvasBody.kt`・`CanvasContainers.kt`・`DocBlocks.kt`）：

- コールアウトの 9 色（ライト / ダーク）。茶・オレンジ・紫・ピンクはライトが Notion の背景色、ダークはほかの色と同じ暗さ。
- トグル見出し：見出しの大きさの太字の題と ▸（TalkBack では見出し）。開閉は今までのトグルと同じ（端末ごと）。
- 画像：`#w=` の幅（本文の列の %。無ければ今までどおり列の幅で 480 dp まで）と揃え（左・中央・右）、alt を画像の下のキャプション
  （TalkBack は画像の説明として読むので、キャプションは読み上げない）。
- ブックマーク：このサーバのメッセージはメッセージのカード（読めないときはリンク）、キャンバス・ドライブはそれぞれのカード、
  ページとファイルは本文と同じリンク（題名）、ほかのサイトは今の Open Graph のカード（`link_previews`。一覧が画面の近くで組んだ
  ときに取る）。カードが無い間とプレビューの無いページは URL のリンク。
- 目次：ページの見出しを段ごとに字下げして並べ、押すとその見出しへ動く。閉じたトグルの中の見出しはトグルを開いてから、その見出しを
  一覧の上へ（`BodyNavigator`：開くトグルを求め、見出しは `BringIntoViewRequester` で）。見出しが無いときは案内の 1 行。ページと
  キャンバスの見出しの一覧（☰ のメニュー・広い画面の右の列）も同じ動き。
- ハイライト：Desktop の `--mark` の色（ライト #FFE58A、ダーク #6B5A1A）の背景。中のメンションはメンションで描く。メッセージでは
  文字のまま。
- コード：上に言語と「コピー」（「コピーしました」の通知）。

**Markdown の編集**：書式の行の太字の次にマーカー（選んだ文字を `==` で巻く。もう一度で外す）。見たまま編集のアプリの書式の行には
足していない：橋の `command` にハイライトが無い（橋の契約は変えない）。見たままでは `==文字==` と打てば束がハイライトにする。

**§32 からの違い**：コードの「折り返す」は無い（スマホの読む画面は今までどおりいつも折り返す）。言語の選択とコードの色付けも無い
（Desktop と同じく色付けはしない）。

**テスト**：`CanvasMarkdownTest`（19）に `m156` の 26 ケース・`outline` の 3 ケース・パレット（`m156.tones` と `CalloutTone` の順）・
見出しを囲むトグル・`#` の付いた画像の数と抜粋・マーカーのボタン、`InlineFormatTest` に `highlight` の 12 ケース（`canvas` false は
メッセージの字句解析）と長い印（`あ\=` × 5,000）でも落ちないこと。既存の `blocks`・`containers`・inline-format のケースもそのまま通る。
エミュレータ（ChikuwaChat_Pixel_9、使い捨てのサーバ）で、9 色のうち 3 色・トグル見出し・幅 50 % の中央の画像とキャプション・
ブックマーク（プレビューの無いページはリンク）・目次から閉じたトグルの中の見出しへ・ハイライト・コードのコピーをライト / ダークで
確かめた（Android の ICU の正規表現でも共通のケースと同じに読む）。

## 33. M157 の実装（ページの体裁と気配：サーバ・Desktop / Web、2026-12-03）

利用者の要望（2026-12-03「ドキュメント、Notion の使いやすさをできるだけ再現したい」）で、§30 の M157（上の 10・11・13）に、
「やらないこと」にあったお気に入り・フォント・ページのロックを移し、監査 D の「最終更新」（編集中も出す）とギャラリーの
ページカバーを足した。移行は 0142。方言（保存の Markdown）は変えない。iOS / Android は次の作業で、下の API を使う（§33.7）。

### 33.1 データ（移行 0142、DATA_MODEL.md `wiki_pages`・`wiki_favorites`）

| 列・表 | 意味 |
| --- | --- |
| `wiki_pages.cover_attachment_id` | カバー。そのページに付いた画像（`attachments.page_id` がそのページ、png・jpeg・gif・webp）。NULL は無し。`ON DELETE SET NULL` |
| `wiki_pages.cover_offset` | カバーを切り出す縦の位置。0（上端）〜 100（下端）、既定 50。端末は CSS の `object-fit: cover; object-position: 50% <offset>%` と同じ規則で描く |
| `wiki_pages.full_width`・`small_text`・`font` | 全幅・小さな文字・フォント（`default` \| `serif` \| `mono`）。全員に同じ（Notion と同じく、ページの設定であって個人の設定ではない） |
| `wiki_pages.locked`・`locked_by`・`locked_at` | ロック（§33.4）、ロックした人と時刻 |
| `wiki_favorites (user_id, page_id, position, created_at)` | 一人ひとりの「お気に入り」。`position` は木と同じ分数の索引（サーバが作る）。ページを完全に消すと CASCADE |

体裁を JSON の 1 列（`layout`）でなく列にしたのは、値が 3 つで固定、CHECK で値を守れ、`PageMeta` にそのまま出せるため。

### 33.2 API（スマホが使うもの。すべて `/api/v1`）

**`PageMeta` に足した項目**（`GET /wiki/tree`・`/wiki/changes`・`GET /wiki/pages/{id}`・検索・`wiki.page.updated` のすべてに出る）：
`cover_attachment_id: uuid | null`、`cover_offset: int`、`full_width: bool`、`small_text: bool`、`font: "default" | "serif" | "mono"`、
`locked: bool`、`locked_by: uuid | null`、`locked_at: datetime | null`。古い端末は知らない項目を読み飛ばす。

| メソッド | パス | 要求 | 応答 | 段階・エラー |
| --- | --- | --- | --- | --- |
| PATCH | `/wiki/pages/{id}` | `PageUpdate` に足した：`cover_attachment_id?: uuid \| null`（null で外す）、`cover_offset?: 0..100`、`full_width?`、`small_text?`、`font?`、`locked?: bool`。送った項目だけ変わる | `PageOut` | `locked` は full（edit の人は 403 `page_manage_restricted`）、ほかは edit。ロックの間、`locked: false` を含まない要求の中身の項目は 409 `wiki_page_locked`（同じ要求で解除して変えるのは可）。カバーがこのページの画像でも本人の pending のアップロードでもない・画像でない・無い id は 400 `invalid_page_cover`。`cover_offset` が範囲外・`font` が知らない値は 422 |
| POST | `/attachments`（今までどおり） | multipart の画像 | `AttachmentOut`（pending） | アップロードしてから PATCH の `cover_attachment_id` に渡すと、その場でページに付く（1 ページ 200 件の上限に数える） |
| GET | `/attachments/{id}/content`・`/thumbnail`（今までどおり） | — | カバーの画像 | ページを読める人だけ（ほかは 404） |
| GET | `/wiki/favorites` | — | `FavoritesOut {pages: [PageItem]}`（自分の順。今読める生きたページだけ。行・テンプレートも入る） | — |
| PUT | `/wiki/pages/{id}/favorite` | 本文なし、または `FavoriteIn {before_id? \| after_id?}`（両方は 422） | `FavoritesOut`（自分の一覧の全部） | 足したら 201、すでにあれば 200（`before_id` / `after_id` があれば、自分のその項目の前 / 後へ動かす）。読めないページは 404 `page_not_found`、隣がお気に入りでなければ 400 `invalid_page_position` |
| DELETE | `/wiki/pages/{id}/favorite` | — | `FavoritesOut` | 無くても 200。読めないページは 404 |
| GET | `/wiki/databases/{id}` | — | `DatabaseOut` に `locked: bool`（データベースのページのロック） | view |
| POST | `/wiki/databases/{id}/query` | `RowQuery` に `cover?: "body" \| "page_cover" \| "none"`（`covers: true` のとき。省くとビューの保存した `cover`、ビューが無ければ `body`） | `RowOut.cover` の `RowCover` に `offset: int`（ページカバーの位置。本文の画像は 50） | view。ビューの `cover` に `page_cover` を足した（`ViewIn` / `ViewOut`） |

### 33.3 イベントと WebSocket のフレーム（SYNC_PROTOCOL.md §5.2・§6・§17）

| 名前 | 宛先 | 中身 | 端末のすること |
| --- | --- | --- | --- |
| `wiki.page.updated`（今まであるもの） | page（送る時点で読める人） | `{page: PageMeta, change: "meta"}` | カバー・体裁・ロックの変更もこれで来る（`wiki.changed`、行なら `wiki.rows.changed` も）。手元の木のページは新しい版で**全部の項目を**置き換える（古いロックを残さない） |
| `wiki.favorites.updated`（新） | user（本人だけ） | `{page_id, favorite}` | `GET /wiki/favorites` を読み直す。`wiki.changed` と再接続の後も読み直し、フィードの `removed` に来たページは手元の一覧からすぐ外す |
| WS `wiki_presence`（端末 → サーバ、新） | — | `{type: "wiki_presence", page_id, state: "viewing" \| "editing" \| "left"}` | ページを開いている間 `viewing`、そのページのエディタを開いている間 `editing`。変わればすぐ、そのままなら 20 秒ごとに送り直す。閉じたら `left`（何も送っていなければ送らない）。再接続（`hello`）の後は開いているページの分をすぐ送り直す |
| WS `wiki_presence`（サーバ → 端末、新） | 送る時点でそのページを読める、接続中の人（送った本人を除く） | `{type: "wiki_presence", page_id, user_id, state}` | 45 秒送り直しが無ければ消す。`left` で消す |

サーバの中継の決まり（`app/realtime/router.py`・`page_presence.py`）：送った人がページを読めない・ページが無い・ゴミ箱のフレームは捨てる
（`left` だけは読めなくても中継する。見えていたものを消すだけ）。宛先は `wiki.events.readers(page, 接続中の人)`（イベントの
audience `page` と同じ SQL）。1 接続・1 ページにつき同じ状態は 2 秒に 1 回まで、変わればすぐ。1 接続が覚えるのは 20 ページまで（あふれた
いちばん古いページには `left` を送る）。接続が切れたら、その接続がいたページに `left`。ゲストの接続には、presence と同じく見てよい
相手（`Connection.visible`）の分だけ届く。その接続で初めてページに来たとき（`viewing` / `editing`）は、そのページに今いるほかの人
（45 秒以内に送った人。1 人 1 つ、`editing` が優先）を 1 人ずつその接続に送る（20 秒待たずにアバターが出る）。どれもプロセス内の状態
で DB には書かない（複数プロセスでは presence と同じく Redis の後）。ライブカーソルは作らない（§22.10。M228 で編集中の人のカーソルの位置だけを同じフレームで中継するようにした：§34.19）。

### 33.4 ロックの決まり

Notion の「ページをロック」「データベースをロック」と同じ考え方：**間違って変えないための止め**で、権限ではない。

| 操作 | ロックしたページ | 理由 |
| --- | --- | --- |
| 本文の保存・題名・アイコン・カバーと位置・全幅・小さな文字・フォント・テンプレートの印・テンプレートから始める・版の復元 | 409 `wiki_page_locked`（full の人も） | ページの中身と見た目 |
| 移動（`/move`）・ゴミ箱（`DELETE`） | 409 | 置き場所も変えない。木の上ではドラッグできない |
| ロック・解除（`PATCH {locked}`） | full の人だけ（監査 `wiki.lock` / `wiki.unlock`） | Notion は「フルアクセスの人が解除できる」 |
| 共有の変更・子ページを作る・下へ移す・お気に入り・版のラベル・版の消去（full）・複製（写しはロックされない） | できる | 権限・木の下の別のページ・個人のこと・履歴は、そのページの中身ではない |
| 親と一緒にゴミ箱へ入る・戻る | できる | ロックはそのページ自身の操作を止める。部分木の中のロックを探して断ると、大きな区分を片付けられない |
| データベースのページ：スキーマ（プロパティ）・ビューの保存と削除・既定の行のテンプレート | 409 | Notion の「データベースをロック」と同じ |
| 双方向の関係で、ロックしたデータベースに逆のプロパティができる・消える | 409 | そのデータベースのスキーマが変わる。一方向の関係を向けるのはできる |
| **ロックしたデータベースの行**：作る・値を変える・ボードで動かす・行のテンプレート | **できる** | Notion と同じ（「プロパティとビューは変えられないが、データは足せて変えられる」）。研究室の台帳（備品・論文）はロックしても記入が続く。**利用者の決定（2026-12-03）：このまま（行は編集できる）** |
| ロックした**行**（行のページ自身をロック）：値・本文・題名・ボードの移動 | 409 | 行もページなので同じ規則 |

判定の順：段階の判定が先（閲覧の人は今までどおり 403、読めない人は 404）、その後でロック。MCP の道具（`append_to_page` など）も同じ
サービスを通るので断られる。Notion からの取り込み・同期（M125・M212）は管理者の処理としてロックを見ない（Notion の側が元）。

### 33.5 Desktop / Web

| 所 | したこと |
| --- | --- |
| `ui/PageCover.tsx` | カバー（ページの上いっぱい、`object-position` で位置）。編集できるロックしていないページでは、乗せると「カバーを変更」（アップロード・このページの画像から選ぶ・外す）と「位置を変更」（上下にドラッグ → 「位置を保存」/「キャンセル」）。題名の上に乗せると「アイコンを付ける」（アイコンが無いとき）と「カバーを追加」 |
| `ui/DocPage.tsx` | ⋯ に「スタイル」（Ag の 3 つのフォント）・「小さな文字」・「全幅」・「お気に入りに追加 / 外す」・「移動先…」・「ページをロック / データベースをロック / ロックを解除」。ロックしたページは編集のタブを出さず、閲覧のまま（編集中にロックが届けば閲覧に戻る）、バーに 🔒、下に帯（だれが・いつ、full の人には「ロックを解除」、ほかは「解除できるのはフルアクセスの人です」）。バーに ☆、ページにいるほかの人のアバター（3 人まで + N、編集中は鉛筆の印、ツールチップに名前と「閲覧中 / 編集中」）、編集中は「最終更新：名前 · 時刻」 |
| `app.css` の末尾 | `data-page-font`（セリフは Noto Serif JP → ヒラギノ明朝 → 游明朝、等幅は JetBrains Mono）と `data-page-small`（本文 13.5 px と見出しを一段ずつ小さく）を閲覧・見たままのエディタ・題名に。コードは自分のフォントのまま |
| `ui/DocsTree.tsx` | いちばん上に「お気に入り」（あるときだけ。自分の順、ドラッグで並べ替え、☆ で外す）。行の題名をダブルクリック / F2 でその場の入力欄（Enter で保存、Esc で戻す、IME の確定の Enter では保存しない、離れたら保存）。⋯ に「お気に入り」と「移動先…」。ロックしたページは名前の変更・ドラッグ・最上位へ・ゴミ箱を出さない |
| `ui/DocsDialogs.tsx` `MoveToDialog` | 「移動先」：検索の箱（題名と上のページの題名の語で絞る、↑↓ Enter）、候補は編集できるページ（データベース・テンプレート・自分と自分の下・今の親を除く）と上のページの道筋、最上位にないページには「最上位」。選ぶとドロップと同じ流れ（サーバの試し → 見える人が変わるなら確認のダイアログ） |
| `sync/wikiPresence.ts`・`sync/engine.ts`・`ui/PagePresence.tsx` | 画面ごとにページを持ち、ページの中で強い状態（編集 > 閲覧）を送る。20 秒ごとの送り直し、再接続で送り直し。受けたフレームは `Store.pagePeople`（45 秒） |
| `sync/wiki.ts` | お気に入りの一覧（読む・`wiki.favorites.updated`・`wiki.changed`・再接続で読み直す・フィードの `removed` で外す）、`wiki.page.updated` でロック・体裁も置き換える |
| `ui/DatabaseView.tsx`・`DbViews.tsx` | ロックしたデータベースはプロパティ・ビューの変更を出さない（行は変えられる）。ギャラリーの「カードの画像」に「ページカバー」 |

### 33.6 設計からの違い・足したもの（理由）

- **「移動先」に「プライベート」を出さない**：最上位の「共有」と「プライベート」は場所ではなく、見える人で決まる（§3.1。木の見出しへの
  ドロップも同じ扱い）。「最上位」だけを出し、見える人が変わるなら今までの確認のダイアログが出る。
- **気配の「編集中」はエディタを開いている間**（打っている間ではない）：Notion もページを開いている人を出す。打鍵を追うと送る回数が増える。
- **新しく来た接続への今いる人の知らせ**：キャンバス（§18.2）には無い。ページでは閲覧の人も出すので、20 秒待たせないためにサーバが
  接続ごとの最後の状態を 45 秒だけ覚える。
- **カバーはそのページの画像かアップロードだけ**：ほかのページの画像を指すと、見える人がそのページの権限で決まってずれる。
- **複製・テンプレートはカバー（写し）と体裁を運ぶ、ロックは運ばない**：Notion の複製と同じ見た目で、写しは自由に直せる。
- **お気に入りの行は、読めなくなっても消さない**：一覧に出さないだけ。共有し直せば戻る（Notion と同じ）。読めないページを外す
  `DELETE` は 404（ページの存在を隠す規則のまま）。完全に消えたら CASCADE。
- **お気に入りに数の上限は付けない**：読めるページの数で上限がある。
- **木の行にロックの印は出さない**（Notion も出さない）。ページのバーと帯で分かる。

### 33.7 スマホ（次の作業）

- 描画：カバー（`cover_offset` の位置で切り出す。サムネイルで足りる）、`font`・`small_text`（閲覧の本文と題名）、ロックの 🔒 と帯。
- ロックしたページでは編集を開かない（開いていれば閉じる）。保存の 409 `wiki_page_locked` はエラーの表（`ErrorMessages`、
  すでに生成済み）の文言を出し、本文は手元に残す（キャンバスの `blocked` と同じ）。
- 気配：ページを開いたら `wiki_presence` を送り（編集のシートを開いている間 `editing`）、受けたものを見出しに「〇〇 が編集中」と
  アバター（§18.2 のキャンバスの 1 行と同じ）。
- お気に入り：一覧（ホームのドキュメントの上）と ☆。並べ替えはパソコンだけでもよい。
- カバー・体裁・ロックの変更はパソコンだけでもよい（§13.2 Q11 の「共有の設定と移動はパソコン」と同じ考え方）。
- iOS は §33.9（2026-12-03）。Android は残り。

### 33.8 テスト

- server `tests/test_wiki_look.py`（7）：カバー（自分のアップロードが付く、ほかのページの画像・画像でない・他人のアップロード・無い id は
  400、範囲外は 422、閲覧の人は読めるが変えられない、読めない人には 404、整理で消えない、外す）、体裁と複製・テンプレートが運ぶもの
  （写しのファイルが新しいページに付く、ロックは運ばない）、ロック（編集の人のロック・解除は 403、ロック中は full の人も本文・題名・
  体裁・移動・ゴミ箱・版の復元が 409、閲覧の人は 403 のまま、共有・子ページ・お気に入りはできる、解除と改名を 1 回で、監査）、ロックした
  データベース（スキーマ・ビューは 409、行の追加と値は可、ロックした行の値と移動は 409、双方向の関係は 409、一方向は可）、
  お気に入り（順・前後への移動・冪等・読めないページは 404・イベントは本人だけ・共有を外すと消えて戻すと戻る・ゴミ箱で消える・人ごと）、
  ギャラリーのページカバー（保存したビューで `cover` を送らない古い端末にも）、`wiki_presence`（読める人だけ・本人に返らない・間引き・
  読めない人と無いページのフレームは捨てる・来た接続への今いる人・`left`・接続が切れたとき）。既存の `test_wiki_db_views.py` の
  `RowCover` に `offset`。wiki・realtime・キャンバスの気配・エラーコード・OpenAPI のテストは 338 件が通る。
- vitest `tests/docsLook.test.tsx`（13）：送る側（強い状態・20 秒・`left`・再接続）と受ける側（45 秒・編集が先）、「移動先」の候補と
  置く場所、カバーの補助、ハブのお気に入り（読む・イベント・フィード）と `wiki.page.updated` のロック、ロックしたページ（編集なし・帯・
  full だけ解除）、木のその場の名前の変更（Enter・IME・F2・Esc、ロックしたページは不可）とお気に入りの節、「移動先」のダイアログ。
- ブラウザ（Vite 1422・ヘッドレス Chrome 9444、使い捨ての DB とサーバ）：カバーと位置の変更、セリフ・小さな文字・全幅、⋯ のメニュー、
  ロックの帯、ほかの人（WS で編集中）のアバター、「移動先」、題名の上の「アイコンを付ける / カバーを追加」、編集中の「最終更新」。

### 33.9 iOS（2026-12-03）

§33.7 のとおり、スマホは読む・ロックする・☆ を付ける・気配を出すまで。カバー・体裁の変更、「移動先」、木の名前の変更はパソコン。

- **データ**：`WikiPageItem` に `cover_attachment_id`・`cover_offset`・`full_width`・`small_text`・`font`・`locked`・`locked_by`・`locked_at`
  （古いサーバの無い項目は無し・既定。手元に覚える木とページにも入る）、`WikiDatabase.locked`、`DbRowCover.offset`。
- **体裁**：カバーはページの上いっぱい（高さ 160 pt、CSS の `object-fit: cover; object-position: 50% <offset>%` と同じ切り方の
  `CoverCrop`、画像そのものを認証付きで読む）。フォント（セリフ・等幅。コードは自分のフォントのまま）と小さな文字（Dynamic Type を
  2 段小さく：既定の大きさで本文 17 → 15 pt、見出しも一緒に）を題名と本文に。全幅はスマホでは意味がないので読まない（iPad の読む
  画面は前から幅いっぱい）。
- **ロック**：題名の横に 🔒、その下に帯（だれが・いつ。full の人には「ロックを解除」、ほかは「解除できるのはフルアクセスの人です」）。
  ロックしたページは「編集」を出さず、チェック・「このセクションを編集」・「書き始める」・「テンプレートから始める」・題名とアイコンの
  変更も出さない。編集中にロックが届けばエディタを閉じる（打った本文は保存の状態機械に渡り、409 `wiki_page_locked` で止まって手元に
  残る。上の帯の文言はエラーの表）。⋯ に「ページをロック / データベースをロック / ロックを解除」（full の人だけ、PATCH `locked`）。
  ロックした行のページはプロパティの値を変えられない。データベースの画面にはロックの 1 行と ⋯ のロック・解除。
- **直したこと**：ロック・カバー・改名は版を変えないので、`wiki.page.updated` で木の行だけが新しくなり、開いたページの最後の読み
  （`WikiHub.pages`）が古いロックを持ち続けた（`item(id)` は版が同じなら最後の読みを選んでいた）。イベントのメタを最後の読みと
  お気に入りにも入れ、版が同じなら `meta_seq` の新しい方を選ぶ。ほかの人の改名が開いたページの題名に出なかったのも直る。
- **お気に入り**：ドキュメントの一覧のいちばん上（あるときだけ、自分の順）。押すと開く、ドラッグで並べ替え（PUT の `before_id` /
  `after_id`）、スワイプ・長押しで外す。☆ はページのバー・⋯、木の行の長押し、データベースの ⋯。一覧を開いたとき・
  `wiki.favorites.updated`・`wiki.changed`（300 ms 後）・再接続で読み直し、フィードの `removed` はすぐ外す。足す・外す・動かすは
  すぐ一覧に出し、失敗したら戻す。
- **気配**：ページを開いている間 `viewing`、エディタ（見たまま / Markdown）を開いている間 `editing`。変わればすぐ、そのままなら
  5 秒ごとに聞いて 20 秒ごとに送り直す（`WikiPresenceSender`）。画面を離れたら `left`（何か送っていれば）。オフラインの間の状態は
  覚えておき、`hello` の後にすぐ全部送る。受けたものは `Store.wikiPresence`（45 秒、`left` で消す）。バイラインの下にアバター
  （3 人まで + N、編集中は鉛筆の印）と「〇〇 が編集中」（だれも編集していなければ「〇〇 が閲覧中」）。
- **ギャラリー**：ページカバーをその位置で切る（本文の画像は真ん中のまま）。ビューの `cover: page_cover` はそのまま読む。
- **§33.5 からの違い**：データベースの画面からは気配を送らない（本文のページだけ）。編集中の「最終更新」は出さない。見たままの
  エディタ（同梱の束）にはフォントと小さな文字を渡さない（橋の契約を変えないため。読む画面だけ）。
- **テスト**：`WikiLookTests`（7：PageMeta の新しい項目と古いサーバ、イベントのロックが最後の読みと木の両方を置き換える・PATCH・403、
  お気に入りの読み・☆・並べ替え・失敗で戻る・イベント・改名・`removed`、API の 5 つの呼び方、気配の送る側（20 秒・`left`・
  再接続）と受ける側（45 秒・編集が先・文言）、カバーの切り方と `RowCover.offset`）。気配の 1 行はシミュレータの使い捨ての
  スナップショットで見た。ログインしたアプリを使い捨てのサーバにつないだ確認はしていない。

### 33.10 Android（2026-12-03）

§33.7 の Android の分。サーバ・API・束の変更なし。

| 所 | したこと |
| --- | --- |
| `api/WikiModels.kt`・`WikiDbModels.kt` | `PageItem` / `PageOut` に §33.2 の 8 項目（無いときは今までの既定：カバーなし・50・既定のフォント・ロックなし）、`FavoritesOut`、`DatabaseOut.locked`、`DbRowCover.offset` |
| `sync/WikiTree.kt`・`Wiki.kt` | `wiki.page.updated` は木の行のカバー・体裁・ロックを全部置き換える（古いロックを残さない）。開いているページ（`WikiPageSource.applyMeta`）もイベントとフィードで同じ項目を受け取る（ロックと体裁は版を変えないので読み直さない）。ロックの PATCH の答えもすぐ木とページへ。お気に入り：接続（bootstrap）のたび・フィードで何か変わった後・`wiki.favorites.updated` で `GET /wiki/favorites`、フィードの `removed` はすぐ外す |
| `sync/WikiLook.kt` | `wiki_presence` の送る側（`WikiPresenceSender`：画面ごとに持ち、強い状態、20 秒、`left`）と受ける側（`PagePeople`：45 秒、編集の人が先）。Desktop の `wikiPresence.ts` の移植。ロックでできること、お気に入りの移動の隣 |
| `sync/SyncEngine.kt`・`Frames.kt`・`Store.kt` | `setPagePresence`（画面がページを持つ・離す）、5 秒ごとに送り直しの時刻を見る、`hello` の後に持っているページをすぐ送り直す。アプリが裏へ行ったら送ったページに `left`、前に戻ったらすぐ送り直す。受けたフレームは `Store.pagePeople`（知らない `state` のフレームは捨てる） |
| `ui/DocPage.kt`・`DocLook.kt` | カバー：ページの上に端から端まで（一覧の余白の外まで）、幅の約 36 %（132〜260 dp）の高さ、`cover_offset` の位置で切り出す（`object-position` と同じ規則）。画像はセッションで取る（サムネイルがあればサムネイル）。フォント（セリフは端末のセリフ体、等幅は同梱の JetBrains Mono。日本語は端末の字）と小さな文字（0.85 倍）を題名・本文・最終更新に。コードは自分の字のまま。全幅はタブレットだけ意味があり、本文の列を 760 dp から 1,200 dp まで広げる。ロック：バーに 🔒、下に帯（だれが・いつ。フルアクセスの人には「ロックを解除」、ほかの人には「解除できるのはフルアクセスの人です」、データベースは「行は追加・編集できます」）、「閲覧 / 編集」を出さない（編集中にロックが届けば閲覧に戻る）、チェック・セクションの編集・題名の変更・テンプレートから始める・行のプロパティも止める。⋯ に「ページをロック / データベースをロック / ロックを解除」（フルアクセスの人だけ、PATCH `locked`）。バーに ☆（⋯ にも「お気に入りに追加 / 外す」）。バーにほかの人のアバター（3 人まで + N、編集中は鉛筆の印。押すと名前と「閲覧中 / 編集中」） |
| `ui/DocsPane.kt` | ドキュメントの一覧のいちばん上に「お気に入り」（あるときだけ、自分の順、題名とアイコンは木の今のもの）。各行の ⋮ に「上へ」「下へ」（PUT の `before_id` / `after_id`）と「お気に入りから外す」 |
| `ui/DocDatabase.kt` | ギャラリーのカードの画像を `RowCover.offset` の位置で切り出す（本文の画像は 50 で今までどおり中央） |

**§33 からの違い・決めたこと**

- カバーと体裁（フォント・小さな文字・全幅）の変更はパソコンだけ（§33.7 のとおり）。スマホは描くだけなので、400 `invalid_page_cover`
  は出ない（文言は生成済み）。
- お気に入りの並べ替えはドラッグでなく ⋮ の「上へ / 下へ」（スマホの一覧のドラッグは木のほかの行のスクロールと取り合う）。
- 気配の `editing` はページの編集（見たまま・Markdown）かセクションの編集のシートを開いている間。アプリが裏にある間は「閲覧中」も
  出さない（キャンバスの「編集中」と同じ考え方。ポケットの中の電話が「閲覧中」に見えないように）。
- 保存が 409 `wiki_page_locked` で断られたとき（ロックの前に打った文字）は、今までの「保存できませんでした」の帯（ErrorMessages の
  文言）と「本文をコピー」。ロックするときは先に打った文字を書き出してから PATCH を送る。
- ロックした行の本文・題名・プロパティは止めるが、データベースのロックは行を止めない（§33.4）。データベースのスキーマ・ビューの
  変更はもともとスマホに無い。

**テスト**：`WikiLookTest`（11）：送る側（強い状態がすぐ・20 秒・`left` は送った後だけ・再接続ですべて送り直す・裏で `left`）、
受ける側（45 秒・`left`・編集の人が先）、フレーム（`wiki_presence` の読み書き、知らない `state` は捨てる）、Store、`PageMeta` の
8 項目（古いサーバの既定）と `wiki.page.updated` が古いロックを残さないこと、ロックでできること・カバーの位置・フォント、開いている
ページがイベントとフィードでロックを受け取り読み直さないこと、ロックは full だけ、お気に入り（接続で読む・☆・上へ / 下へ・フィードの
`removed`・`wiki.favorites.updated`・`stop`）。JUnit 全体は 1,700 件（1 件は前からのスキップ）が通り、lint と assembleDebug も通る。
エミュレータ（ChikuwaChat_Pixel_9、使い捨てのサーバ、編集の段階の人で）：カバー（位置 15 で上の帯）・セリフ・小さな文字、
お気に入りの節と ☆、ロックの 🔒・帯・チェックが押せないこと・⋯ にロックが出ないこと、別の人の API でロックを解除 → 帯が消えて
「編集」が出る、見たまま編集を開いたままロック → 閲覧に戻る、別の人（WS）が編集中 → 鉛筆の付いたアバター、`left` で消える、
こちらの `viewing` / `editing` と 20 秒ごとの送り直しが相手に届く。

## 34. Notion の使い心地に近づける（第 4 段、2026-12-03 の監査と M220〜）

利用者の要望（2026-12-03）：

> ドキュメント、Notion の使いやすさをできるだけ再現したい

同じ日に利用者は Notion の API の片方向の同期（M212〜M213、docs/NOTION_SYNC.md）を研究室の本物の Notion につなぐ。そのため
**研究室の Notion のページが使っているのに Taylis が落とすもの**をいちばん重く見る。この節は**設計のみ**（2026-12-03）。
進行中の M156（コールアウトの色 `tone=`・トグル見出し・コードの道具・画像の幅と揃え・URL のカード・`[[toc]]`・`==…==`）、
M157（カバー・全幅 / 小さな文字 / フォント・ページのロック・お気に入り・気配・木のその場の名前の変更・「移動先」）、
M153b / M153c（スマホの見たまま編集を既定に）は設計し直さず、依存として名前だけ挙げる。

読んだもの：§1.2・§5・§13.2・§22・§26〜§31、CANVAS.md §4.2・§18・§25、NOTION_SYNC.md、`server/app/modules/wiki/`・
`importer/notion_{blocks,sync}.py`、Desktop の `apps/desktop/src/ui/`（DocsView・DocsTree・DocPage・DatabaseView・DbViews・
DbCells・wikiDb・PageEditor・pageEditorSchema・QuickSwitcher・PageLinkChip・markdown.ts）、iOS の `WikiViews.swift`・
`WikiDatabaseViews.swift`・`ApiClient.swift`、Android の `DocsPane.kt`・`DocPage.kt`・`sync/Wiki.kt`。

Notion の今の振る舞いで設計に効くもの（2026-12-03 に developers.notion.com で確かめた）：

- **ビューが API で読める**（`Notion-Version` 2025-09-03 以降、Read content の能力）。`GET /v1/views?database_id=` は id だけを
  返し、中身（`type`・`filter`・`sorts`・`configuration`：表の見せる列と幅・`group_by`、ボードの `group_by`、カレンダー /
  タイムラインの `date_property_id`、ギャラリーのカバー、チャートの `chart_type` など）は `GET /v1/views/{id}`。種類は table・
  board・calendar・timeline・gallery・list・form・chart・map・dashboard。`data_source_id` で引くと、ほかのページに置いた
  リンクされたビューも出る。§6.5・NOTION_SYNC.md §4.4 の「ビューは移らない」は、もう API の制約ではない。
- **コメントが API で読める**（Read comments の能力、`GET /v1/comments?block_id=<ページかブロック>`）。返るのは**未解決のもの
  だけ**、スレッドは `discussion_id`。
- **数式（formula 2.0）**：データソースのプロパティのスキーマに `formula.expression`（式の文字列）がある。2.0 はリスト・
  `map` / `filter`・`let`・関係の先のプロパティ（ロールアップの代わり）・飾りのある文字まで持つ。ロールアップのスキーマは
  関係のプロパティ・先のプロパティ・関数。

### 34.1 監査（ある / 一部 / ない）

ファイルはサーバが `server/app/modules/`、Desktop が `apps/desktop/src/ui/`、iOS が `apps/ios/ChikuwaChat/`、Android が
`apps/android/app/src/main/java/jp/chikuwachat/android/` の下。評価は今のコード（進行中の M156・M157 は「進行中」）。

**A. データベース**

| Notion | 評価 | 根拠 | 違い |
| --- | --- | --- | --- |
| テキスト・数値・セレクト・マルチ・日付・人・チェック・URL・関係・作成 / 更新の日時と人 | ある | `wiki/dbschema.py` `STORED`・`COMPUTED`、`wikiDb.ts` `NEW_TYPES` | — |
| ステータス | 一部（**M229 で ある**、§34.16） | `importer/notion_sync.py` `DIRECT_TYPES["status"] = "select"`、§22.4 | 「未着手 / 進行中 / 完了」の組（グループ）が無い |
| 数式・ロールアップ | ない（**ロールアップは M229 で ある**、§34.16。数式は M232） | `notion_sync.py` `_guess`（値の型の列にする） | 同期では Notion の計算の写し。Notion をやめると値が止まる |
| 一意の ID（`P-12`） | ない（**M229 で ある**） | `DIRECT_TYPES["unique_id"] = "text"` | 新しい行に番号が付かない |
| ファイルとメディア | ない（**M229 で ある**） | §5.2（v1.1 の予定のまま）、`notion_sync.py` `_row_files`（行の本文の末尾にリンク） | — |
| メール・電話 | 一部 | `text` に入る | リンクにならない（小さいので扱わない） |
| ボタン・場所・確認 | ない | `_guess` が `None` | 研究室で使う見込みが小さい |
| 絞り込み・並べ替え | 一部 | `wiki/db_schemas.py` `FilterGroup`（AND か OR の 1 段、20 個）・`sort`（5 つ）、`dbschema.py` `_OPS`、人の「自分」（`"me"`） | 入れ子のグループ（AND の中の OR）・相対の日付（今日・今週・過去 7 日）が無い |
| ビューの中の検索 | ない | `db_schemas.py` `RowQuery`（`q` が無い） | — |
| 列の集計（合計・平均・件数・チェックの割合） | ない | `DbViews.tsx` `ViewFooter` は件数と「さらに」だけ | — |
| 表・ボード・リスト・ギャラリー・カレンダー、まとめる | ある | `db_schemas.py` `ViewType`、§25 | — |
| タイムライン・チャート・フォーム・地図 | ない（タイムラインは **M231 で ある**、§34.22） | `ViewType` | フォームはワークフロー（WORKFLOWS.md）で代える |
| リンクされたビュー（埋め込みごとの絞り込み） | ない | §22.10。埋め込みの `#view=` はデータベースのビューを指すだけ（§26.1） | — |
| サブアイテム・依存関係 | ない | — | 自分を指す関係はある（§5.7）。入れ子の表示・矢印が無い |
| 行のページのテンプレート | ある | §24（M145） | — |
| データベースのロック | 進行中 | M157（ページのロック） | — |

**B. サイドバーと移動**

| Notion | 評価 | 根拠 | 違い |
| --- | --- | --- | --- |
| 共有 / プライベート / テンプレート / ゴミ箱 | ある | `DocsTree.tsx` の節 | — |
| お気に入り | 進行中 | M157 | — |
| 最近のページ | ない | `apps/desktop/src/sync/wiki.ts` `RECENT_PAGES` はオフラインの写しの数で、画面に出ない | — |
| すばやく探す（⌘K / ⌘P） | 一部 | サイドバーの検索の欄（§29.2）・検索の「ドキュメント」タブ。`QuickSwitcher.tsx` はチャンネルとキャンバスだけ | ⌘K でページへ飛べない |
| パンくず・戻る / 進む | ある | `DocPage.tsx` のパンくず、§30 D | — |
| ゴミ箱（戻す・完全に消す） | ある（Desktop / Web） | `DocsDialogs.tsx` `DocsTrashDialog` | スマホに無い（G） |

**C. 共同作業**

| Notion | 評価 | 根拠 | 違い |
| --- | --- | --- | --- |
| ページのコメント・範囲のコメント・解決 | ない（**M226 で Desktop / Web にある、§34.11**。スマホは M227） | §13.2 Q7、§30 E | キャンバスは共有メッセージのスレッド（CANVAS.md §4.13）、ページには何も無い（監査の時点） |
| 日付のメンションとリマインダー | ない | `markdown.ts` の `Token`（メンションは人とグループ）、`reminders/models.py`（メッセージだけ） | — |
| ページのフォローと「更新」 | ない → **ある（M228、§34.19）** | §9.3・§13.2 Q13 | 通知はメンションと共有だけ（M228 で、作った・コメントしたページの「更新」が活動に。プッシュなし） |
| 版の履歴と復元 | ある（Desktop / Web） | `CanvasHistory.tsx` `DocHistoryDialog`、`wiki/router.py` の revisions | iOS は読むだけ、Android は無い（G） |
| ページの記録（移動・共有・題名の変更） | ない | §14.4・§15.2（`GET /wiki/pages/{id}/activity` は未実装） | 監査ログには残っている |
| 編集中の人（気配） | 進行中 | M157 | — |
| 相手のカーソル・同時の打鍵 | ない → カーソルは**ある（M228、Desktop / Web）** | §22.10 | キャンバスにはカーソルの位置がある（CANVAS.md §25）。同時の打鍵は §34.4 のとおりやらない |

**D. ブロック（M156 以外）**

| Notion | 評価 | 根拠 | 違い |
| --- | --- | --- | --- |
| 列 | ない | §30 のやらないこと | 同期では縦に並ぶ |
| 文字の色・背景色 | ない | `markdown.ts` の行内の `Token` | M156 で 1 色の `==…==` |
| 同期ブロック・ボタン・パンくずのブロック | ない | §30 | 同期では写し・捨てる |
| 外部の埋め込み（YouTube・地図・スライド） | ない → **ある（M223、§34.13）** | CANVAS.md §4.2、`infra/Caddyfile` の CSP に `frame-src` が無い | M156 で URL のカード |
| ファイルのブロック | 一部 | `PageLinkChip.tsx` `FileLinkChip`（行内のチップ、押すとダウンロード） | 種類・大きさのカード、PDF のサムネイルが無い |
| 音声・動画 | 一部 | 同上 | 本文の中で再生できない（メッセージには `AudioPlayer.tsx`・`useMediaSource.ts` がある） |
| 子データベースをその場で作る、ページへのリンク | ある | `pageEditorToolbar.tsx` の `database`・`embedDatabase`、`[[` | — |

**E. ページの機能**

| Notion | 評価 | 根拠 | 違い |
| --- | --- | --- | --- |
| ウェブに公開（公開リンク） | ない | §4.9・§13.2 Q14 | ドライブの外部共有リンク（DRIVE.md §9、M163）の仕組みはある |
| 書き出し（Markdown・PDF・HTML） | 一部 | `wiki/router.py` `export_page`（Markdown、部分木は ZIP） | PDF・HTML が無い |
| ページの分析（閲覧数）・文字数 | ない | — | — |
| 複製・テンプレートとして保存・リンクをコピー・履歴 | ある | `DocPage.tsx` の ⋯ | — |

**F. Notion の同期（M212）が落とすもの**（`importer/notion_blocks.py`・`notion_sync.py`）

| Notion の API | 今 | 直す所 |
| --- | --- | --- |
| ページのアイコン（絵文字・カスタム絵文字・画像） | 書かない（`notion_sync.py` に `icon` が無い） | M220 |
| カバー | 書かない | M220（M157 の後） |
| 文字の色・背景色（`annotations.color`、ブロックの `color`）・下線 | 書かず、数えもしない | 数える M220、写す M230（U3） |
| コールアウトの色・トグルの見出し・目次 | アイコンだけ・見出しと中身・捨てる | M220（M156 の後） |
| インラインのデータベース | `[題名](page:…)` のリンクの行 | 埋め込みの行（M220） |
| ブックマーク・埋め込み・リンクのプレビュー | `[説明](URL)` | URL だけの行でカード（M220）、許可した提供元は再生（M223） |
| 動画・音声・PDF（Notion に置いたもの） | 添付のチップ | ファイルのブロック（M223、変換は今のまま） |
| 列・同期ブロック | 縦に並べる・写し | 数える M220、列は M235（U4） |
| 日付のメンション | 文字（`plain_text`） | `<@date:…>`（M233） |
| ビュー（リンクされたビューも） | 移さない（§6.5） | M222 |
| コメント | 移さない | 未解決のものを M227（**実装済み**：ディスカッションごとのスレッド、ブロックのコメントはその行に、§34.20） |
| ステータス・数式・ロールアップ・一意の ID・ファイル | セレクト・値だけ・文字・行の本文の末尾 | M229（**実装済み**：グループ付きのセレクト・Notion の番号の一意の ID・ファイルのマス・同期した関係のロールアップ）・M232（数式） |
| ボタン・AI ブロック・会議メモ・パンくず・テンプレートボタン | 数えて捨てる | 今のまま |

**G. スマホが Desktop / Web にくらべてできないこと**（M153b / c の見たまま編集を除く）

| 機能 | iOS | Android | 根拠 |
| --- | --- | --- | --- |
| 版の履歴 | 一部（一覧と表示、復元なし） | ない | iOS `Api/ApiClient.swift` の revisions は `GET` だけ。Android の呼び先（`wiki/…`）に revisions が無い |
| ゴミ箱に入れる・戻す、移動 | ない | ない | §9.2、§13.2 Q11。両 OS の呼び先に `trash`・`restore`・`move` が無い |
| 共有の相手を見る | ない | ない | 両 OS とも `…/access` を読まない（「パソコンから」と出すだけ） |
| アイコンの変更 | ある | ない（題名だけ） | Android `renameWikiPage(pageId, title)` |
| データベースのその場の絞り込み・並べ替え・検索 | ない | ない | 保存したビューを `view_id` で問い合わせるだけ（§5.5） |
| スキーマ・ビューの変更、CSV | ない | ない | §5.5・Q11 の決定（このままパソコンだけ） |
| ページの中の検索 | ない | ない | Desktop / Web だけ（§29.3） |

### 34.2 変えないこと

- 本文は方言の Markdown（CANVAS.md §4.2）、保存は自動保存とサーバのマージで、CRDT は使わない。開いて閉じただけなら 1 バイトも
  変わらず、触っていないブロックは `src` のまま（§27.2）。
- 方言を変えるものは 3 端末の字句解析（`markdown.ts`・`MessageBodyView.swift`・`BodyTokenizer.kt`）、`apps/shared/canvas_markdown.json`
  （行内は `inline-format.json`）のケース、エディタの `pageMarkdown.ts`、検索の本文の式（`server/app/core/doctext/blocks.py` `BODY_SQL`）と抜粋を
  一緒に変え、**3 端末を同じ版で出す**。古いアプリでは文字として見え、壊れない形にする。
- 計算するもの（集計・ロールアップ・数式・相対の日付）は**サーバだけ**が計算し、端末は値を出すだけ（3 回書かない、§5.4）。
- 権限はサーバだけが決める。読めない行・ページは値・件数・題名のどれからも漏らさない（§5.7 の規則を集計とロールアップにも当てる）。
- 依存を増やさない（タイムライン・チャートは手で描く SVG、動画はメッセージの今のプレイヤー）。

### 34.3 設計（項目ごと）

各項目の頭に（方言 / 場所 / 移行）。「方言：解釈」は書き方は今のままで描き方だけが変わるもの（`canvas_markdown.json` にケース）。

1. **同期の取りこぼしを減らす（M220。方言：なし、サーバ、移行：なし）**。`notion_blocks.py` と `notion_sync.py` だけを直す。
   （a）ページのアイコン：絵文字はそのまま、`custom_emoji` は同じ名前のカスタム絵文字があれば `:name:`、画像は数えて入れない。
   Taylis でのアイコンの変更は版を作らず「編集された」と分からないので、**Taylis のアイコンが空のときだけ入れる**。
   （b）`child_database` で `is_inline` のもの → 埋め込みの行 `![題名](page:<id>)`（§26.1、最初のビュー）。（c）`bookmark`・`embed`・
   `link_preview` で説明が無いか URL と同じもの → URL だけの行（M156 がカードにする）。（d）M156 の後：コールアウトの `color` →
   `tone=`、`is_toggleable` の見出し → `::: toggle ## 見出し`、`table_of_contents` → `[[toc]]`、黄色の背景 → `==…==`。M157 の後：
   `cover` → カバー（取って添付に。アイコンと同じく空のときだけ）。（e）**落とした飾りを数える**：文字の色（色ごと）・下線・列・
   同期ブロック・日付のメンション・数式とロールアップの列・使っている数式の関数を、回の報告に `dropped {種類: 数}` と多い順の
   ページ 10 件で出す（`NotionSyncRunOut` に足し、M213 の画面に 1 行）。**この数で §34.6 の U2〜U4 を決める**。変換が変わると、
   Taylis で編集していない同期済みのページは次の回に `import` の版で 1 回上書きされる（NOTION_SYNC.md §4.8 の初回と同じ）。zip の
   取り込み（`notion_export.py`）は書き出しに情報が無いので変えない（同期を使い始めたら zip は使わない、と infra/README.md に）。
2. **データベースの問い合わせを広げる（M221。方言：なし、サーバ + Desktop / Web、移行：なし）**。`dbschema.py` の純粋な関数と
   `RowQuery` に足す。（a）**相対の日付**：日付の演算子の値に `{"relative": "today" | "tomorrow" | "yesterday" | "this_week" |
   "last_week" | "next_week" | "this_month" | "last_month" | "next_month" | "past_days" | "next_days", "n"?: 1〜365}`。週は月曜
   始まり（§5.8）、日は要求の `tz`（無ければ Asia/Tokyo）。保存したビューは印のまま持ち、問い合わせのたびに計算する。
   （b）**入れ子のグループ**：`FilterGroup.conditions` に `FilterGroup` を 1 段だけ（Notion と同じ 2 段。実装では古い Android の
   ため別の配列 `groups`、§34.9.2）。条件は全体で 20 個のまま。§5.7 の `"restricted:<n>"` の `n` は深さ優先の通し番号にする。（c）**ビューの中の検索**：`RowQuery.q`（200 字、保存しない）。題名と
   `props_text` を NFKC・casefold して部分一致（5,000 行を Python で、PGroonga は使わない）。（d）**列の集計**：ビューの
   `calcs {prop_id: fn}`（保存する）。どれでも `count_all`・`count_values`・`count_empty`・`count_not_empty`・`count_unique`・
   `percent_empty`・`percent_not_empty`、数 `sum`・`average`・`median`・`min`・`max`・`range`、日付 `earliest`・`latest`・`date_range`、
   チェック `checked`・`unchecked`・`percent_checked`。サーバが絞り込んだ**全行**で計算して `aggregates`（まとめるときはグループ
   ごと）を返す。関係は読める行だけを数える。Desktop / Web：表の下の集計の行（列ごとに ▾）、「グループを追加」、日付の「相対」、
   ビューの棒の 🔍。
3. **Notion のビューと、ページだけのビュー（M222。方言：なし（`#view=` のまま）、サーバ + Desktop / Web、移行：なし）**。
   （a）**ページだけのビュー**（Notion のリンクされたビュー）：ビューの JSON に `host_page_id`。作る・変える・消すのは**そのページの
   編集とデータベースの閲覧**のある人（データベースの編集は要らない、Notion と同じ）。データベースのタブ（`GET /wiki/databases/{id}`
   の `views`）には出さず、`?view=<id>` で頼んだときだけ返す。問い合わせ（`view_id`）は今のまま読める行だけ。上限はデータベースの
   20 個と別に 100 個。持ち主のページを完全に消すと消え、本文から埋め込みの行が無くなったものはスキーマの保存のときに片付ける
   （`wiki_links` で持ち主から指されていないもの）。Desktop / Web：埋め込みの ⋯「このページだけの絞り込み・並べ替え」で写しを作り
   その場で編集。古いスマホは埋め込みを `view_id` で問い合わせるので行は正しい（列の出し方は実装で確かめる）。
   （b）**同期**：データベースごとに `GET /v1/views?database_id=` → `GET /v1/views/{id}`。table・board・calendar・gallery・list は
   そのまま、timeline は M231 まで表（報告）、chart は M237 まで作らない、form・map・dashboard は作らない（報告）。`filter`（`and` /
   `or` の 2 段・相対の日付）は M221 の形へ。移せない条件が 1 つでもあれば**そのビューの絞り込みを全部外して**名前に印を付け報告する
   （一部だけ当てると意味が変わる）。`sorts`（5 つまで）・見せる列と幅・`group_by`・`date_property_id`・カバーを写す。ビューの id は
   Notion の id から決める（`n` + SHA-1 の 20 桁）ので対応の表は要らない。上書きは N2 と同じ考え：写した設定のハッシュを JSON に
   持ち（API には出さない）、Taylis で変わっていなければ Notion の変更で上書き、変わっていれば触らず報告。前の同期が作った既定の
   ビュー（§6.2 の表とカレンダー）は、変わっていなければ Notion のビューに置き換える。**リンクされたビュー**（ビューの
   `data_source_id` がほかのデータベースのもの）は、置いたページの本文の `child_database` の行を
   `![題名](page:<元のデータベース>#view=<ページだけのビュー>)` にする。
4. **ファイル・動画・音声・PDF のブロック（M223。方言：解釈、3 端末、移行：なし）**。**1 行に `[名前](attachment:<id>)` だけ**の行を
   ブロック `file` として読む（行の途中は今のチップ）。描画：種類のアイコン・名前・大きさのカード、動画と音声は本文の中で再生
   （Desktop / Web は `AudioPlayer`・`useMediaSource`、iOS は AVKit、Android はメッセージと同じプレイヤー）、PDF は 1 ページ目の
   サムネイル（PREVIEWS.md）と押すとビューア。古いアプリはチップ（今と同じ）。エディタは `file` ノード（`src` のまま往復、`/` の
   「ファイル」は 1 行で入れる）。同期の変換は既に 1 行で書くので変えない。
5. **外部の埋め込み（M223。方言：なし、UI と CSP）**。M156 の「URL だけの行 → カード」のうち、新しい共通の表
   `apps/shared/embed-providers.json`（URL の形 → 埋め込みの URL。3 端末とサーバのテストが読む）に合うものは、カードに「▶ 読み込む」を
   出す。**押すまで外に 1 つも要求しない**（サムネイルと題名はサーバの `link_previews` が取ったもの）。押すと Desktop / Web は
   `<iframe sandbox="allow-scripts allow-same-origin allow-presentation allow-popups" referrerpolicy="strict-origin-when-cross-origin"
   loading="lazy">`（YouTube は `www.youtube-nocookie.com/embed/<id>`）。Caddy の SPA の CSP と `tauri.conf.json` の CSP に、表の
   提供元だけの `frame-src` を足す。スマホは iframe を置かず、押すとアプリの中のブラウザ（SFSafariViewController / Custom Tabs）で
   元の URL。提供元は U6。危険：Tauri の origin（`tauri://localhost`）を YouTube が断るなら、Desktop の版は外のブラウザで開くに落とす。
6. **⌘K のページ・最近のページ・ページの情報（M224。方言：なし、サーバ + 3 端末、移行：あり）**。（a）⌘K（`QuickSwitcher.tsx`）と
   スマホの「移動・検索」に、手元の木の題名で当たるページを会話の後に（`jump-match.json` の規則、サーバの変更なし）。（b）**最近**：
   `wiki_page_visits (user_id, page_id, visited_at, visits)`。`GET /wiki/pages/{id}` のとき 10 分に 1 回だけ upsert、1 人 100 件・
   90 日で消す。`GET /wiki/recent?limit=` は今読めるものだけ。サイドバーの「お気に入り」（M157）の下に「最近」（5 件 +「もっと」）、
   ⌘K の空の状態にも。（c）**ページの情報**（⋯）：作成（人・日時）・最終更新・文字数（`reading_text` と同じ規則で端末が数える）・
   **閲覧の人数と回数**（直近 30 日。**名前は出さない**：誰がいつ読んだかを見張る道具にしない）・編集した人（版の作者）。
   （d）**ページの記録**（§7.2 の残り）：`GET /wiki/pages/{id}/activity`（監査ログから移動・題名・アイコン・ゴミ箱と復元。共有の変更は
   フルの人だけ）。
7. **スマホの足りないところ（M225。方言：なし、iOS / Android、移行：なし）**：版の履歴と**復元**（Android は一覧から）、ゴミ箱に
   入れる・ゴミ箱から戻す、**移動**（M157 の「移動先」と同じ検索の箱。見える人が変わるときは dry-run の結果で確かめる）、共有の相手と
   段階を**見る**（変えるのはパソコンのまま）、Android のアイコンの変更、データベースのその場の絞り込み・並べ替え・検索（保存しない、
   M221 の `q`）、ページの中の検索。§13.2 Q11 を一部変えるので U7。
8. **コメント（M226 サーバ・Desktop / Web、M227 スマホと同期。方言：なし、移行：あり）**。
   - **形**：スレッドは「ページ全体」か「範囲」。**位置は本文に書かない**（方言を変えず、書き出し・AI・検索を汚さない）。
     `wiki_comments (id, page_id, thread_id, author_id, body（メッセージの書き方、4,000 字）, anchor jsonb（スレッドの最初だけ：
     {line_start, line_end, quote（500 字）, prefix, suffix, state: ok | orphaned}）, resolved_at, resolved_by, created_at, edited_at,
     deleted_at, client_id)`。
   - **位置の付け替えはサーバだけ**：head の本文が変わるたび（保存・マージ・版の復元・同期の上書き）同じトランザクションで、未解決の
     スレッド（1 ページ 200 まで）の行を、古い head → 新しい head の行の対応で写す（`core/doctext/merge.py` の行の対応を使い回す：
     `SequenceMatcher` と一意の行のアンカーで、長い本文でも 2 乗にならない）。写した範囲（±2 行）に `quote` が無ければ本文全体で 1 つだけ当たる所へ、それも無ければ `orphaned`
     （消さず、パネルに「元の文は変わりました」と引用を出す）。端末は「`line_start` を含むブロック」の中で `quote` を探して印を
     付けるだけ（無ければブロック全体）。3 端末の読む画面はブロックの行を既に持つ（`markdown.ts` の `line`）。
   - **API**：`GET /wiki/pages/{id}/comments?resolved=`、`POST …/comments {thread_id?, body, anchor?, client_id}`（冪等）、
     `PATCH` / `DELETE /wiki/comments/{id}`（書いた人。消すのはページのフルも）、`POST /wiki/comments/{thread_id}/resolve | reopen`
     （編集以上かスレッドを始めた人）。イベント `wiki.comments.changed {page_id}`（読める人へ）。
   - **書ける人**（U1）：**読める人すべて**（ゲストは名前で共有されたページだけ読めるので、そこだけ）。「コメントのみ可」の段階は
     作らない（段階を増やすと実効の権限の表と 3 端末の共有の画面が変わる）。
   - **通知**：本文の `<@uuid>`、スレッドに書いた人、（M228 の後）フォローしている人に、活動の新しい種類 `page_comment`
     （`include=page_comment` を送る端末だけ、§9.3 と同じ）とプッシュ（`collapse_key = page_comment:<thread_id>`）。
   - **Desktop / Web（M226）**：見出しの 💬 と数、右のパネル（スレッド・返信・解決・解決済み）、題名の下に「コメントを追加」（ページ
     全体）。文字を選ぶと M155 の浮くツールバーに「コメント」：エディタは選択の `src` の行と文字、読む画面は行を持つ要素から位置を
     作る。印は ProseMirror の装飾（本文に入らない）と読む画面の背景。データベースの行のページにも同じ。
   - **スマホ（M227）**：見出しの 💬 からシート（読む・返信・解決）、コメントのあるブロックの横に小さな 💬。新しいスレッドはブロックの
     長押し →「このブロックにコメント」（範囲はブロックの行、`quote` は先頭 60 字）。M153 のエディタの中では印を出さない。
   - **同期（M227）**：インテグレーションに Read comments があれば（無ければ 403 を報告して飛ばす）、同期したページとブロックの
     未解決のコメントを `discussion_id` ごとのスレッドで移す。位置は変換が返す「ブロック → 行」の表（`Rendered` に足す）。人は
     メールで、合わなければ同期の作者で本文の頭に「（Notion：名前）」。`import_refs (kind = 'comment')`。前に移したものが返らなく
     なったら（Notion で解決・削除）、Taylis で誰も返信していなければ解決にする。
9. **フォローと「更新」、相手のカーソル（M228。方言：なし、サーバ + 3 端末、移行：あり）**。`wiki_follows (user_id, page_id,
   created_at, reason)`。作った・コメントしたページを自動でフォロー（U8）、⋯ と通知から外せる。保存のトランザクションで、保存した人
   以外のフォロワー（今読める人）に、その日のそのページの活動 `page_update` を 1 つ upsert（「〇〇 ほか 2 人が編集、+12 −3 行」、
   未読の間はまとめる）。**プッシュはしない**。古い端末には出さない（`include=page_update`）。あわせて M157 の `wiki_presence` に
   キャンバスと同じ `caret {line, column}`（CANVAS.md §25）を足し、見たまま編集の中に相手の細いカーソルと名前を出す（位置は保存の
   形の行と桁、エディタがブロックの `src` で変換）。**ほかの人が同じページを編集中のときだけ**自動保存の間隔を 2 秒から 0.8 秒に
   して相手の文を早く入れる（120 回 / 分の上限の中）。
10. **プロパティ：ロールアップ・一意の ID・ファイル・ステータスのグループ（M229。方言：なし、サーバ + 3 端末、移行：なし（JSON））**。
    - **ロールアップ**：`{type: "rollup", rollup: {relation_prop_id, target_prop_id, fn}}`。`fn` は M221 の集計と同じ表に
      `show_original`・`show_unique`。問い合わせのときにサーバが計算（相手のデータベースの行を 1 回だけ読む）、**読める行だけ**で
      計算し、読めないつながりがあれば `partial: true`（件数は出さない）。相手のデータベースを読めない人には `null`。並べ替え・
      絞り込みは結果の型で。
    - **一意の ID**：`{type: "unique_id", unique_id: {prefix, next}}`。行を作るときにデータベースの行のロックの中で番号を付け、読む
      だけ。列を足したときは作った順に今の行へ振る。`props_text` に「EQ-12」。
    - **ファイル**：値は行のページの添付の id の配列（権限はページと同じ）。マスはチップ、ギャラリーのカバーにも使える。
    - **ステータス**：セレクトの選択肢に任意の `group: "todo" | "doing" | "done"`。グループのあるセレクトは選択肢の編集をグループで
      分け、絞り込みに「グループが」を足す。
    - 計算したものは `RowOut.computed {prop_id: value}` で返し、3 端末は出すだけ。古いアプリが知らない型の列を出さないことを確かめる。
    - **同期**：ステータス → グループ付きのセレクト、`unique_id` → 一意の ID（`next` は最大 + 1）、ファイル → ファイルの型（行の
      本文の末尾のリンクをやめる）、ロールアップ → 関係が同期した関係で関数が表にあればロールアップ、ほかは値のまま。前に値の型で
      作った列は、Taylis で変えていなければ型を変える。
11. **文字の色（M230。方言：あり、3 端末、移行：検索の索引の式だけ。U3 しだい）**。M156 の `==…==` に色を付ける：`=={red}文字==`。
    色はセレクトと同じ 9 つ（`gray`・`brown`・`orange`・`yellow`・`green`・`blue`・`purple`・`pink`・`red`）で、**背景だけ**（同期では
    Notion の文字の色も同じ色の背景にする。種類を減らして読みやすさと 3 端末の手間を抑える）。知らない名前は文字のまま。
    `inline-format.json` にケース、エディタは `highlight` の印に `color`、浮くツールバー（M155）に 9 色、HTML の貼り付けの
    `background-color`・`<mark>` は近い色へ。検索の本文と抜粋から `=={色}` を外す。M156 の後の古いアプリには黄色の印と `{red}` が、
    M156 より前のアプリには記号ごと見える（壊れない）。
12. **タイムラインのビュー（M231。方言：なし、サーバ（小）+ Desktop / Web、移行：なし）**。`type: "timeline"`、`date_prop_id`
    （範囲のある日付）か `end_prop_id`（2 つの日付）、`zoom: day | week | month | quarter`、左の表の `columns`、`group_by`（段）、
    任意の `arrows_by`（自分を指す関係で矢印＝依存関係）。サーバはカレンダーと同じ `range` の問い合わせ。Desktop / Web：手で描く SVG の
    帯、ドラッグで動かす・端で長さを変える（`PATCH …/props`）、今日の線。スマホは月ごとの予定の一覧（カレンダーと同じ代わり）、古い
    アプリは知らない種類を表 / カードで出す（§25.4）。サブアイテムは要望が出てから同じ形で。
13. **数式（M232。方言：なし、サーバ + Desktop / Web（編集）、移行：なし。U2 しだい）**。Notion の formula 2.0 の書き方の**部分集合**
    （貼って使えるように）：`prop("名前")`、数・文字・真偽、`+ - * / % ^`、比べる、`and or not`、`if`・`ifs`・`empty`、文字の
    `length`・`contains`・`replace`・`lower`・`upper`・`format`・`toNumber`、数の `round`・`floor`・`ceil`・`abs`・`min`・`max`、
    日付の `now`・`today`・`dateAdd`・`dateSubtract`・`dateBetween`・`formatDate`・`year`・`month`・`day`、`let`。最初は入れない：
    リスト・`map` / `filter`・関係の先のプロパティ（ロールアップで代える）・正規表現（ReDoS）・`style`・`link`・人の関数。
    `wiki/formula.py`：純粋な字句・構文の解析、型の検査（結果は number / text / checkbox / date）、木をたどる評価（行ごとに 10,000 歩、
    式は 2,000 字、`eval` は使わない）。値は問い合わせのときに計算して保存しない（`now()` のため。並べ替え・絞り込み・集計・CSV も
    同じ値）。Desktop / Web は式の編集（候補・エラーの位置）、スマホは値を出すだけ。同期：`formula.expression` のプロパティの参照を
    Taylis のプロパティに直し（参照の書き方は本物で確かめる）、部分集合に入れば生きた数式、入らなければ今のまま値の列にして
    「数式（対応外：map）」と報告。
14. **日付のメンションとリマインダー（M233。方言：あり、3 端末 + サーバ、移行：あり）**。行内の `<@date:2026-12-03>`、時刻つき
    `<@date:2026-12-03T15:00+09:00>`。人のメンションと同じ `<@…>` の仲間で、古いアプリでは文字のまま読める。描画は「12月3日（木）」、
    近ければ「明日」（読む人の言語と時間帯）。`@` の候補（M155）の先頭に「今日・明日・来週の月曜・日付を選ぶ」。**リマインダーは
    本文に書かない**（Markdown からは誰が置いたか分からない）：チップの ⋯「この日にリマインド」で本人だけのリマインダー（`reminders`
    に `page_id`、`message_id` を任意に。通知は今のリマインダーの道筋）。同期：`mention.type = "date"` → `<@date:…>`（範囲は始まり
    だけ、報告）。検索の本文には `2026-12-03` の文字を入れる。
15. **PDF と HTML の書き出し（M234。方言：なし、Desktop / Web、移行：なし）**。⋯「PDF に書き出す」は印刷用の描画（`@media print`：
    A4、ブロックの中で改ページしない、トグルを開く、埋め込みは最初の 50 行、ハンドル・気配を隠す）を `window.print()`（Desktop の
    WebView と Web。`LendingLabels.tsx` と同じ）。「HTML で書き出す」は描いた DOM と CSS から 1 つの HTML（画像は data URI、20 MB を
    超えれば ZIP）。**サーバに 4 つ目の描画を作らない**。スマホは今の「本文をコピー」のまま。（実装 2026-12-04、§34.23：DOM を写さず同じ
    構文解析から静的なマークアップを作り、ZIP の代わりに上限を超える画像は名前と大きさのカードにした。§34.23.5）
16. **列のレイアウト（M235。方言：あり、3 端末、移行：検索の索引の式だけ。U4 しだい）**。`::: columns` の中に `::: column` を 2〜4 つ。
    **最上位にだけ**置け、`columns`・`column` は §26.1 の入れ子の上限（2 段）に数えない（列の中でコールアウトの中のトグルまで）。幅は
    等分（`::: column 30%` は後）。600 px より狭い画面は縦に並べる。古いアプリでは開きと閉じの行が文字として見え、中身は縦に読める
    （§26.1 の「知らない開きは文字」）。エディタは `columns` ノードと、ブロックを別のブロックの右端に落とすと列になるドラッグ（M151 の
    移動の判定）。同期：`column_list` → `::: columns`。
17. **公開リンク（M236。方言：なし、サーバ + Desktop / Web、移行：あり。U5 しだい）**。ドライブの外部共有リンク（M163、SECURITY.md の
    外部共有リンク）の仕組みを使う：`wiki_share_links`（トークンは SHA-256 だけ、期限（既定 30 日）・任意のパスワード（Argon2id）・
    取り消し・`subtree`）、`/s/<token>` と `share.html`（ログインも同期も無い入口、狭い CSP、`noindex`）、速度制限と記録
    （`wiki_share_events` 180 日）。作れるのはページのフル（ゲストを除く）、ワークスペースの設定で止められる。中身は今の head を
    `share.html` に同梱した読む描画（`CanvasBody`）で。画像・ファイルはそのページ（`subtree` なら部分木）の添付だけ。部分木の中への
    リンクは共有の中のリンク、外は文字。データベースの埋め込み・コメント・作った人・場所は出さない。
18. **チャートのビュー（M237、任意。方言：なし、サーバ（小）+ 3 端末、移行：なし）**。`type: "chart"`、`chart_type: column | bar |
    line | donut | number`、x は `group_by`（M147）、y は件数か M221 の集計。サーバは `groups` に集計を付けるだけ。Desktop / Web は手で
    描く SVG、スマホは数と横棒（折れ線・ドーナツは横棒に落とす）。

### 34.4 「やらないこと」の見直し（§1.2・§13.2・§22.10・§30 の末尾）

| 項目 | 元 | 見直し | 理由 |
| --- | --- | --- | --- |
| 本文をブロック JSON・CRDT（Yjs）・同時の打鍵 | §22.10・§30 | **続けてやらない** | 保存の形が CRDT の更新の列になり、Markdown は書き出しになる。§27.2 の往復の不変条件・`merge3`・版と差分・検索・AI・MCP の追記・同期の上書き（N14）・スマホのネイティブの読む画面・オフラインの再送（`in_flight`）を作り直し、サーバに Yjs（pycrdt）と打鍵ごとの中継・圧縮が要る。見込み 2〜3 か月で、得るのは「同じ段落を同時に打つ」ときだけ。研究室の同時編集はまれなので、相手のカーソルと共同編集中だけ速い保存（M228）で代える |
| 既製のエディタ・スマホのネイティブのエディタ・エディタをネットから読む | §22.10 | 続けてやらない | §22.10 のまま（往復の正しさを 1 か所で守る） |
| ふつうのページを作った人に自前のフル・行ごとの共有 | §22.10・§1.2 | 続けてやらない | §4.4・§1.2 のまま |
| 数式・ロールアップ | §1.2・§22.10 | **やる**（M229・M232） | 同期は値の写しなので、Notion をやめた時点で値が止まる。サーバだけで計算すれば 3 端末は出すだけ（§34.2） |
| タイムライン | §22.10 | **やる**（M231） | 研究計画・締切・実験の予定に合う。ビューの種類を 1 つ足すだけ（§5.8 の形） |
| チャート | §22.10 | 任意（M237） | 集計（M221）があれば小さい。研究室での必要は弱い |
| ボタン・自動化・テンプレートボタン・パンくずのブロック | §22.10・§30 | 続けてやらない | 操作ボタン（M143）・ワークフロー・テンプレートがある。同期では数えて捨てる |
| 列のレイアウト | §22.10・§30 | **形を変えて、条件付き**（M235、U4） | 入れ子の上限に数えない最上位だけの囲みにすれば §30 の衝突を避けられる。同期の報告で多ければやる |
| 同期ブロック | §22.10・§30 | 続けてやらない | 別のページの一部を指す実体（展開・権限・マージ・検索）が要る。同期は写し。要望が出たら読むだけの「見出しの下の埋め込み」（`![](page:<id>#h=<見出し>)`）を先に考える |
| 外部の埋め込み | §22.10・§30 | **形を変えてやる**（M223） | 方言は変えず（M156 の URL の行）、許可した提供元だけ・押すまで外に要求しない・`youtube-nocookie`・`frame-src` を提供元だけに |
| リンクされたビュー（埋め込みごとの絞り込み） | §22.10 | **やる**（M222） | Notion の API がビューを返すので、移す受け皿が要る。「ページだけのビュー」なら方言も行の権限も変わらない |
| 「自分だけのビュー」 | §22.10 | 続けてやらない | Notion にも無い。保存しない絞り込みで足りる |
| 見たまま編集でキャンバスも置き換える | §22.10 | 続けてやらない | この段の範囲の外 |
| 文字の色・背景色 | §30 | **形を変えて、利用者が決める**（M230、U3） | 背景の 9 色だけを `==…==` に足せば、可搬性の損は「色の名前が残る」だけ。同期の報告の数で決める |
| 下線（⌘U） | §30 | 続けてやらない | 方言に無く Notion でもまれ。同期では数える |
| 表の列の幅・見出し列・マスの改行、任意のブロックの下への入れ子 | §30 | 続けてやらない | GFM と行ベースのリストのまま |
| ページへのコメント | §1.2・§13.2 Q7・§30 | **やる**（M226・M227、U1） | 利用者の新しい要望。位置を本文の外に持ちサーバが付け替えれば、方言もマージも変わらない。Notion のコメントも移せる |
| ページのフォロー | §13.2 Q13 | **やる**（M228、U8） | コメントの通知の相手として要る。活動だけでプッシュしない |
| 公開リンク | §1.2・§13.2 Q14 | **形を変えて、利用者が決める**（M236、U5） | ドライブの外部共有リンク（M163）に同じ守り方が既にあり、§4.9 の `principal_type = 'public'` より小さい |
| ページのロック・お気に入り・フォント | §30 | M157 で実施中 | — |
| 画像のアイコン（アップロード） | §30 | 続けてやらない | カスタム絵文字で代える。同期の画像のアイコンは数える |
| Markdown のモードの廃止 | §30 | 続けてやらない | 往復できない書き方の逃げ道 |

### 34.5 マイルストーン（M220〜M237）

大きさは目安（1 人の日数）。「各 OS」は iOS と Android それぞれ。

| # | 名前 | サーバ | Desktop / Web | iOS / Android | 方言 | 移行 | 大きさ | 依存 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| M220 | 同期の取りこぼしを減らす（**実装済み 2026-12-04**、§34.8） | §34.3-1 の変換、報告の `dropped` | 報告に「取り込めなかったもの」の表 | — | なし | なし | サーバ 2〜3 日 | 一部は M156・M157 の後（先に出せる分を先に） |
| M221 | データベースの問い合わせ（**実装済み** 2026-12-04、サーバ・Desktop / Web、§34.9） | 相対の日付・入れ子・`q`・`calcs` | 集計の行・グループ・相対・🔍 | — | なし | なし | サーバ 2 日 + Desktop 3 日 | — |
| M222 | Notion のビューとページだけのビュー（**実装済み 2026-12-04**、サーバ・Desktop / Web、§34.12） | `host_page_id`、ビューの同期 | 埋め込みの「このページだけ」 | 確かめるだけ | なし | なし | サーバ 3〜4 日 + Desktop 2 日 | M221 |
| M223 | ファイルのブロックと外部の埋め込み（**実装済み 2026-12-04**、§34.13） | CSP、`embed-providers.json` | ファイルのカード・再生・PDF、「▶ 読み込む」 | ファイルのカード・再生、埋め込みはアプリの中のブラウザ | 解釈 | なし | Desktop 3 日 + 各 OS 2 日 | M156、M153b / c、U6 |
| M224 | ⌘K・最近・ページの情報と記録（**実装済み 2026-12-04、§34.10**） | `wiki_page_visits`、`/wiki/recent`、`…/activity` | ⌘K、「最近」、⋯「ページの情報」 | 「移動・検索」にページ、最近 | なし | あり | サーバ 1.5 日 + Desktop 2 日 + 各 OS 1 日 | M157 |
| M225 | スマホの足りないところ（**iOS・Android 実装済み 2026-12-04、§34.14・§34.15**） | — | — | 履歴と復元・ゴミ箱・移動・共有を見る・アイコン・その場の絞り込み・ページ内の検索、ページの情報（M224 の残り） | なし | なし | 各 OS 4〜5 日 | M157、M221、M153b / c、U7 |
| M226 | コメント（サーバ・Desktop / Web。**実装済み 2026-12-04、§34.11**） | `wiki_comments`、位置の付け替え、API、イベント、活動とプッシュ | パネル・「コメント」・印 | — | なし | あり | サーバ 4〜5 日 + Desktop 5〜6 日 | M155、U1 |
| M227 | コメント（スマホ・同期。**iOS 実装済み 2026-12-04、§34.17**。**Android 実装済み 2026-12-04、§34.18**。**サーバ（Notion のコメントの同期）実装済み 2026-12-04、§34.20**） | Notion のコメントの同期 | — | シート・ブロックの 💬・返信・解決 | なし | なし | 各 OS 3〜4 日 + サーバ 2 日 | M226、U9 |
| M228 | フォローと「更新」・相手のカーソル（**実装済み 2026-12-04、サーバ・3 端末、§34.19**） | `wiki_follows`、`page_update`、`caret` の中継 | フォロー、カーソル、共同編集中の保存の間隔 | 活動の項目、フォロー | なし | あり | サーバ 3 日 + Desktop 2 日 + 各 OS 1.5 日 | M226、M157、U8 |
| M229 | ロールアップ・一意の ID・ファイル・ステータス（**実装済み 2026-12-04、サーバ・Desktop / Web、§34.16**。**iOS・Android 実装済み 2026-12-04、§34.21**） | 型・計算・番号・同期 | プロパティの編集とマス | マスを出す | なし | なし | サーバ 5 日 + Desktop 4 日 + 各 OS 1.5 日 | M221 |
| M230 | 文字の色（背景 9 色） | 検索の式、同期 | 印と 9 色、貼り付け | 描画 | **あり** | 索引の式 | Desktop 2 日 + 各 OS 1 日 + サーバ 1 日 | M156、U3 |
| M231 | タイムライン（**実装済み 2026-12-04、サーバ・3 端末、§34.22**） | `range`（`end_prop_id`・`undated` を足した）、Notion のタイムラインをタイムラインに | SVG の帯・ドラッグ・矢印 | 予定の一覧（週か月ごと） | なし | なし | サーバ 1 日 + Desktop 5〜7 日 + 各 OS 1 日 | M221 |
| M232 | 数式 | `formula.py`、計算、同期 | 式の編集 | 値を出す | なし | なし | サーバ 6〜8 日 + Desktop 3 日 | M229、U2 |
| M233 | 日付のメンションとリマインダー（**実装済み 2026-12-04、サーバ・3 端末、§34.24**） | `reminders.page_id`・`mention`、`include=page`、`wiki.reminder.updated`、索引の式、同期 | チップ・`@` の日付・チップのパネル・リマインダー | 描画・リマインダーの一覧 | **あり** | あり（0148） | サーバ 2 日 + 各端末 1.5〜2 日 | — |
| M234 | PDF と HTML の書き出し（**実装済み 2026-12-04**、Desktop / Web、§34.23） | — | 印刷の描画・HTML | — | なし | なし | Desktop 2〜3 日 | M156 |
| M235 | 列のレイアウト | 検索の式、同期 | `columns` ノードとドラッグ | 描画（狭い画面は縦） | **あり** | 索引の式 | Desktop 4〜5 日 + 各 OS 2 日 | M156、M220 の数、U4 |
| M236 | 公開リンク | `wiki_share_links`・`/s/` | 「リンクで公開」、`share.html` の描画 | — | なし | あり | サーバ 4 日 + Desktop 3 日 | M163、U5 |
| M237 | チャート（任意） | 集計の `groups` | SVG | 数と横棒 | なし | なし | Desktop 3 日 + 各 OS 1 日 | M221 |

**推奨の順番**：M220 → M221 → M222 → M223 → M224 → M225 → M226 → M227 → M228 → M229 → M231 → M232、決定しだいで M230・M235・
M236、要望しだいで M233・M234・M237。

- **M220 を最初に**：利用者が本物の Notion をつなぐ前後に入れれば、最初の報告に `dropped` の数が出て U2〜U4 を数で決められる。M156・
  M157 を待つ部分（`tone=`・トグル見出し・`[[toc]]`・カバー）は、それらが入った後に 2 つ目のコミットで足す。
- **M221 → M222**：ビューを移すには絞り込みの受け皿（相対の日付・入れ子）が先に要る。M222 で Notion のデータベースが見え方ごと移る。
- **M223・M224** は小さく毎日の手触りに効く（取り込んだ PDF・動画・YouTube が本文で開く、⌘K でページへ）。
- **M225** は M153b / c と同じ画面を触るので、その直後に続けて。
- **M226〜M228**（コメントとフォロー）がこの段で最大の新機能。M226 を Desktop / Web で先に出して使い方を見てからスマホ（M227）。
- **M229 → M232**：ロールアップの方が数式より安く、関係を使っている研究室（§13.2 Q8）にすぐ効く。数式は U2 で範囲を決めてから。

完了の条件は §22.9 と同じ（pytest・mypy・ruff、tsc・vitest・vite build・`cargo check`、xcodebuild のテスト、Gradle のビルドとテスト、
OpenAPI と ws-events.json の再生成）。方言を変える M223（解釈）・M230・M233・M235 は `canvas_markdown.json` / `inline-format.json` の
新しいケースが 3 端末で通り、往復のコーパスで 100%（M153 の同梱のエディタでも同じケース）。同期を変える M220・M222・M227・M229・
M232 は `tests/notion_fake.py` に種類ごとのケース。M226 は位置の付け替えの純粋な関数に、行の挿入・削除・移動・引用が消える・同じ引用が
2 つあるケース。

### 34.6 利用者に確かめること

**利用者の決定（2026-12-03）：U1〜U9 はすべて下の推奨どおり**（「U1〜U9も推奨で」）。U3・U4 は推奨のとおり M220 の報告の数で決める。

| # | 質問 | 推奨 |
| --- | --- | --- |
| U1 | コメントの形と、書ける人 | **範囲（選んだ文字）とページ全体の両方**。位置は本文の外に持ち、サーバが付け替える（方言を変えない）。スマホはブロック単位で付ける。書けるのは**読める人すべて**（「コメントのみ可」の段階は作らない） |
| U2 | 数式をどこまで | formula 2.0 の書き方の部分集合（§34.3-13：四則・比べる・if / ifs・文字・数・日付・let）。リスト・map / filter・関係の先は入れずロールアップで代える。研究室の Notion で使っている関数を M220 の報告で見てから最終の一覧を決める |
| U3 | 文字の色のために方言を広げるか | M220 の最初の報告で色の数を見てから。多ければ**背景の 9 色だけ**（`=={red}…==`、文字の色は同じ色の背景に寄せる）。少なければやらず、黄色の `==…==`（M156）だけ |
| U4 | 列のレイアウト | M220 の報告で列を使うページが 10 以上あればやる（最上位だけ、スマホは縦）。少なければ縦並べのまま |
| U5 | 公開リンク（学外の共同研究者・新入生の案内） | 作る。ドライブの外部共有リンクと同じ守り方（期限 既定 30 日・任意のパスワード・取り消し・記録・`noindex`）、読むだけ、データベースは出さない、作れるのはページのフル |
| U6 | 外部の埋め込みの提供元 | YouTube（`youtube-nocookie`）・Vimeo・Google マップ・Google ドキュメント / スライド / スプレッドシート・Figma。押すまで読み込まない。ほかは URL のカード |
| U7 | スマホで移動・ゴミ箱を許すか（§13.2 Q11 の見直し） | 許す（見える人が変わる移動は確かめてから）。共有の変更はパソコンのまま、相手を見ることだけスマホでも |
| U8 | フォローの既定 | 作った・コメントしたページを自動でフォロー、編集しただけではフォローしない。「更新」は活動だけでプッシュしない |
| U9 | Notion のインテグレーションに「コメントを読む」を足すか | 足す（M227 で未解決のコメントが移る）。足さなければ移らず、報告に出る |

### 34.7 実装と同時に直す docs

WIKI.md（各マイルストーンの実装の節、§1.2・§5.2・§5.6・§6.5・§13.2 の見直しの記録）、NOTION_SYNC.md（§4.4 の対応の表、N4 の能力に
Read comments、報告の `dropped`、ビュー・コメント）、CANVAS.md §4.2 と DATA_MODEL.md「本文の形式」（M223 のファイルの行、M230・M233・
M235 の方言）、DATA_MODEL.md（`wiki_comments`・`wiki_follows`・`wiki_page_visits`・`wiki_share_links`・`reminders.page_id`、ビューの
`host_page_id`・`calcs`、プロパティの型）、SYNC_PROTOCOL.md（`wiki.comments.changed`・`caret`）、PUSH_NOTIFICATIONS.md（`page_comment`）、
SECURITY.md（閲覧の記録、埋め込みの `frame-src` と `sandbox`、公開リンク、数式の評価の上限）、ARCHITECTURE.md（判断：コメントの位置は
本文の外でサーバが付け替える、計算する列はサーバだけ）、`apps/shared/`（`canvas_markdown.json`・`inline-format.json`・
`embed-providers.json`・`errors.json`）、OpenAPI、website の使い方ガイド。

### 34.8 M220 の実装（同期の取りこぼしを減らす：サーバ・Desktop / Web、2026-12-04）

§34.3-1 のとおり。詳しくは NOTION_SYNC.md §4.9（対応の表は §4.4）。移行なし。方言の変更なし。API は `NotionSyncRunOut.dropped`
を足した（OpenAPI と Desktop の型を作り直した）。

- **写すもの**（`importer/notion_blocks.py`・`notion_sync.py`）：ページ・データベース・行のアイコン（絵文字、同じ名前のカスタム絵文字は
  `:name:`）とカバー（Notion のファイルとギャラリーを添付にして `cover_attachment_id`）を **Taylis のものが空のときだけ**、その回に
  読んだものだけ（ロックしたページ・Taylis で編集されたページは触らない）。インラインのデータベース → `![題名](page:…)`、
  埋め込みと外の動画 → URL だけの行、日付のメンション → `2026-12-03`・`2026-12-03 15:00`・`… → …` の文字。M156 の分（`tone=`・
  トグルの見出し・`[[toc]]`・`==…==`）は既にあった。
- **報告の `dropped`**：種類（`text_color:red`・`background:blue`・`underline`・`block_color:…`・`columns`・`synced_block`・
  `embed:<ホスト>`・`date_mention`・`block:<種類>`・`icon:image`・`cover:external`・`property:formula:number`・
  `formula_fn:dateBetween`・`rollup_fn:sum`・`views`・`comments`・`comments_unreadable`・`file:too_large` など）ごとに数・ページの数・
  数の多いページ 5 つ。その回に読んだものだけ。保存は `notion_sync_runs.items` の JSON の最後の 1 つ（列を足さない）。ビューは
  `GET /v1/views`、コメントは `GET /v1/comments`（Read comments が無ければ 403 を 1 回だけ注記）で数える。
- **変換の版**：覚える版を `last_edited_time#2` にしたので、M220 を入れた後の最初の回は同期済みのページをすべて 1 回読み直す
  （Taylis で編集していないページは本文が変われば `import` の版で上書き、同じなら版を作らずアイコン・カバーだけ）。
- **§34.3-1 からの違い（理由）**：（1）報告は「多い順のページ 10 件」ではなく**種類ごとに**数の多いページ 5 つ（どのページで何が
  落ちたかを Notion で開いて確かめられるように）。（2）埋め込みは説明があっても URL の行と、その後の段落の説明（ブックマークと
  同じ形。説明が URL と同じなら書かない）。（3）外のリンクの動画（YouTube など）も埋め込みと同じ URL の行にした（M223 で再生）。
  （4）外のリンクのカバーは Notion のギャラリー（notion.so・Unsplash）だけ取る（サーバから任意のホストへ取りに行かない）。
  （5）`dropped` の置き場所は回の行の新しい列ではなく `items` の JSON（移行を足さないため）。
- **Desktop / Web**：管理 → ドキュメント → 「Notion から同期」の回の報告の下に「取り込めなかったもの」の表（種類・数・ページ・例
  （Notion で開く））。ja / en / zh-Hans。
- **テスト**：サーバ `tests/test_notion_blocks.py`（+1、M156 のケースに数）・`tests/test_notion_sync.py`（+3）、偽の Notion に
  views・comments・アイコン・カバー・`is_inline`。Desktop `tests/notionSync.test.tsx`（+2）。
- **利用者がすること**：インテグレーションに Read comments を足す（任意、U9）。最初の回の表で U2（数式の関数）・U3（文字・背景の
  色）・U4（列を使うページが 10 以上か）を決める。

### 34.9 M221 の実装（データベースの問い合わせ：サーバ・Desktop / Web、2026-12-04）

§34.3-2 のとおり。**移行なし**（ビューは `wiki_databases.views` の JSON）、方言なし、新しいエラーコードなし（`wiki_invalid_view` 400 と
検証の 422 のまま）、新しいイベントなし。スマホは変えていない（その場の絞り込み・検索は M225）。計算するもの（相対の日付・検索・集計）は
サーバだけ（§34.2）。

#### 34.9.1 ビューと問い合わせの形（すべて `/api/v1`）

**絞り込み**（`ViewIn.filter`・`RowQuery.filter`・`CsvExportIn.filter`。`FilterGroup`）：

```json
{
  "combinator": "and",
  "conditions": [{"prop_id": "score", "op": "gte", "value": 3}],
  "groups": [
    {
      "combinator": "or",
      "conditions": [
        {"prop_id": "due", "op": "equals", "value": {"relative": "this_month"}},
        {"prop_id": "due", "op": "on_or_after", "value": {"relative": "past_days", "n": 7}}
      ]
    }
  ]
}
```

- `groups`（`FilterSubGroup {combinator, conditions}` の配列、10 個まで）は 1 段だけ（グループの中にグループは 422）。絞り込みは
  `conditions` のすべてと各グループを `combinator` で結ぶ。条件は**グループの中も合わせて 20 個まで**（422、保存は 400）。条件の無い
  グループは無いものとして扱う。`groups` を省いた今までの形（M221 より前の保存したビューと端末）はそのまま同じ意味。
- **相対の日付**：日付の条件（日付・作成日時・更新日時）の `value` に `{"relative": 種類, "n"?: 1〜365}`。保存したビューは印のまま持ち、
  問い合わせのたびに「今日」から計算する。

| `relative` | 範囲（今日が 2026-12-04（金）のとき） |
| --- | --- |
| `today` / `tomorrow` / `yesterday` | その日 |
| `this_week` / `last_week` / `next_week` | 月曜〜日曜（§5.8 と同じ月曜始まり）。今週は 11-30〜12-06 |
| `this_month` / `last_month` / `next_month` | その月の 1 日〜末日 |
| `this_year` / `last_year` / `next_year` | 1 月 1 日〜12 月 31 日 |
| `past_days`（`n` が要る） | 今日の `n` 日前〜今日（Notion の「過去 1 週間」＝ `n: 7` と同じく今日を含む） |
| `next_days`（`n` が要る） | 今日〜`n` 日後 |

- 演算子と範囲：`equals` は範囲に触れる日付（今週の中のどれか。行の日付が範囲のときは重なれば）、`before` は範囲の最初の日より前に
  始まるもの、`after` は最後の日より後に終わるもの、`on_or_before` は最後の日まで、`on_or_after` は最初の日から。`between`
  （`{start, end}`）は両端のどちらにも相対の日付を置ける（`start` の最初の日〜`end` の最後の日）。決まった 1 日は今までどおり
  （最初の日 = 最後の日）。`n` の無い `past_days`・`n` の付いた `today`・知らない種類は 400 `wiki_invalid_view`。
- **日と時間帯**：「今日」は要求の `tz`（IANA。無ければ Asia/Tokyo）の今日。時刻つきの値（作成日時・時刻つきの日付）は `tz` の日に
  して比べる。`tz` の無い要求で**決まった日付**の条件だけは今までどおり値自身のオフセットの日（相対の日付は Asia/Tokyo の日）。
  日と週は日付で数えるので、夏時間の切り替わり（`America/New_York` の 2026-03-08 など）でもずれない（日本は夏時間なし）。
- **ビューの中の検索**：`RowQuery.q`（200 字まで、保存しない）と `CsvExportIn.q`。題名と `props_text`（保存した値の文字。選択肢・人の
  名前・数・日付を含み、**関係の題名は含まない**：§5.7）を NFKC・casefold して、空白で分けた語の**すべて**を部分一致で含む行。
  データベースの行（5,000 まで）を Python で見る（PGroonga は使わない。絞り込みの「含む」と同じく語の途中でも当たる）。
- **列の集計**：ビューに `calcs: {prop_id: fn}`（保存する。`ViewIn` / `ViewOut`、既定 `{}`）。問い合わせは `RowQuery.calcs`
  （省くとビューのもの、`{}` で無し）を送れる（保存しない並べ替えと同じ）。答えは：

```json
{
  "rows": ["…"],
  "total": 17,
  "aggregates": {
    "score": {"fn": "sum", "value": 112.8},
    "title": {"fn": "count_all", "value": 17}
  },
  "groups": [
    {"key": "o1", "count": 14, "hidden": false,
     "aggregates": {"score": {"fn": "sum", "value": 51.2}, "title": {"fn": "count_all", "value": 14}}},
    {"key": "o2", "count": 3, "hidden": true, "aggregates": null}
  ]
}
```

| 型 | 使える `fn` |
| --- | --- |
| どれでも（チェック以外） | `count_all`・`count_values`（値の数。マルチ・人・関係は中の数）・`count_empty`・`count_not_empty`・`count_unique`・`percent_empty`・`percent_not_empty` |
| 数 | ＋ `sum`・`average`・`median`・`min`・`max`・`range` |
| 日付・作成日時・更新日時 | ＋ `earliest`・`latest`（範囲の日付は終わり）・`date_range`（最も早い日〜最も遅い日の日数） |
| チェック | `count_all`・`checked`・`unchecked`・`percent_checked`（チェックの「空」はオフ） |

- `value`：件数は整数、割合は 0〜1 の小数、数は数（和と平均は末尾の誤差を丸める：0.1 + 0.2 → 0.3）、日付は保存した形の文字
  （`YYYY-MM-DD` か ISO 8601）、`date_range` は日数。計算するものが無ければ `null`（行が無い・数が無い）。
- `aggregates` は絞り込み（と `q`・`range`）に合う**全行**（ページ送りに関係なく毎回同じ。まとめるときは見せるグループの行を 1 回ずつ）、
  `RowGroup.aggregates` は見せるグループごと（複数の値の行は入るグループのそれぞれで数える）。隠したグループは `null`。集計の無い
  問い合わせは `aggregates: null`。
- 問い合わせの `calcs` が型に合わない・無いプロパティは 400 `wiki_invalid_view`、ビューの保存も 400、知らない `fn` は 422。保存した
  `calcs` が古くなったもの（プロパティを消した・型を変えた）は飛ばす（古い `group_by` と同じ）。
- **権限**：行はデータベースの権限なので、読めるデータベースの行はすべて読める。集計に入るのは生きた行だけ（ゴミ箱・行のテンプレートは
  入らない）。**関係は読める行だけを数える**（`count_values`・`count_unique`）。読めない行へのつながりがあるマスは「空でない」（マスに
  「アクセスできないページ」が出るのと同じ。件数・id は出ない）。
- **スキーマの変更**：プロパティを消すと、絞り込み（グループの中も）・`calcs` から外す。条件の無くなったグループは消す。型を変えると
  その条件は外し、`calcs` は新しい型で使えるものだけ残す。選択肢を消すとその条件を外す（グループの中も）。
- `"restricted:<n>"`（§5.7）の `n` は**深さ優先の通し番号**：ビューの `conditions` が 0 から、続けて `groups[0].conditions`、
  `groups[1].conditions`…。保存し直しの規則は今までどおり（印の条件と同じプロパティでなければ 400）。

#### 34.9.2 古い端末（設計からの違い：グループは `conditions` の中でなく `groups`）

§34.3-2 は「`FilterGroup.conditions` に `FilterGroup` を 1 段」としたが、**別の配列 `groups` にした**。Android（1.0.48 まで）は
保存したビューの条件を `DbFilterCondition(propId, op, value)` として厳密に読み（`prop_id`・`op` が要る）、`conditions` の中に
グループがあると `GET /wiki/databases/{id}`（と行のページの `database`）全体を読めず、データベースが開けなくなる。`groups` なら
知らない鍵として読み飛ばす（`ignoreUnknownKeys`）。

- **iOS・Android（M225 より前）**：ビューを `view_id` で問い合わせるだけで、絞り込みはサーバが全部（グループ・相対の日付）当てるので
  **行は新しい端末と同じ**。相対の日付の `value`（オブジェクト）は Android も `JsonElement` のまま、iOS は絞り込みを読まない。`calcs`・
  `aggregates`・`RowGroup.aggregates`・`groups` は知らない鍵として無視する（集計の行は出ない）。`tz` を送らない古い問い合わせの相対の
  日付は Asia/Tokyo の今日。
- **M221 より前の Desktop（Tauri の古い版）**：画面は `conditions` だけを出し、問い合わせに画面の下書きの絞り込み（`conditions`
  だけ）を送るので、グループの条件が効かず行が多く見える。その版で絞り込みを変えて保存するとグループが消える（名前・列だけの保存は
  ビューの JSON をそのまま送るので残る）。相対の日付の条件は空の日付の欄に見えるが、送り返す値はそのままでサーバが計算する。Web は
  サーバと同じ版なので起きない。
- 1 つの形の中で順番が分かれる（条件が先、グループが後）ので、Desktop の絞り込みも条件の下にグループを並べる。AND / OR は順に
  よらないので意味は変わらない。

#### 34.9.3 サーバ

- `wiki/db_schemas.py`：`RelativeDate`・`CalcFn`、`FilterSubGroup`、`FilterGroup.groups`（合計 20 の検査）、`ViewIn.calcs`、
  `RowQuery.q`・`calcs`、`CsvExportIn.q`、`Aggregate {fn, value}`、`RowGroup.aggregates`、`RowQueryOut.aggregates`。
- `wiki/dbschema.py`（純粋な関数）：`relative_span`（相対の日付 → 最初の日・最後の日）、`day_in` / `date_span(value, zone)`
  （時刻を時間帯の日に）、`iter_conditions`（深さ優先）・`prune_conditions`（スキーマの変更）、`compile_filter`（グループ）、
  `check_view` に条件の数と `check_calcs`、`fold`・`search_words`（検索）、`calcs_for`・`live_calcs`・`aggregate`（同じ行の値を
  プロパティごとに 1 回だけ読む `memo`。グループと全体の計算で使い回す）。`Ctx` に `zone`・`today`。
- `wiki/databases.py`：`_select` に `tz`・`search`（`_search` は `props_text` を 1 回読む）、`query` は `calcs` と `_aggregates`
  （関係の集計があるときだけ全行のつながりを読む）、CSV に `q` と `tz`、印の付け替え（`_relation_values`・`_views_out`・
  `_keep_restricted`）は `iter_conditions`、`_forget_in_views`・`_retype`・`_clear_options` は `prune_conditions` と `calcs`。
  今日はサーバの時計（`utcnow`）から。

#### 34.9.4 Desktop / Web

- `ui/DbQuery.tsx`（新）：
  - **絞り込み**（「絞り込み」の棒。数はグループの中も合わせた条件の数）：条件の行（プロパティ・演算子・値・×）、その下に**グループ**
    （細い枠、「グループ」・「すべてに当てはまる / どれかに当てはまる」・×、中に条件と「絞り込みを追加」）、下に「絞り込みを追加」
    「グループを追加」（新しいグループは「どれか」で条件 1 つ）。20 個で追加を止めて「条件は全部で 20 個までです」。
  - **日付の値**：「日付を指定」（日付の欄）・今日・明日・昨日・今週・先週・来週・今月・先月・来月・今年・去年・来年・「過去 n 日」・
    「今後 n 日」（日数の欄、最初は 7）の選択。新しい日付の条件は「今日」（Notion と同じ）。「期間」との切り替えで値の種類を直す
    （期間は今日〜今日、ほかは「今日」）。期間の両端も同じ選択。
  - **🔍**（ビューの棒の左端）：押すと欄が開き、打つのが 250 ms 止まったら `q` で問い合わせ直す。Esc・× で消して閉じる。保存しない
    （「ビューを保存」は出ない）。ビューのタブを変えると消える。CSV もこの検索の行だけ。
  - **集計のマス**（`CalcCell`）：表の下の行（`tfoot`）に列ごと。設定の無い列は行に乗せると「計算 ▾」、押すと「なし」・数える・割合・
    数 / 日付の選択（型に合うものだけ、選んだものに ✓）。値は「合計 112.8」のように短い名前と値（数はプロパティの形：円・%・整数、
    割合は %、日付は日付、日付の範囲は「n 日」）。グループのある表は、開いている各グループの行の下にもその行（ビューに集計があるとき
    だけ）。カレンダーには出さない。ボード・リスト・ギャラリーにはまだ出さない（チャート M237 で使う）。
- `ui/DatabaseView.tsx`：検索と集計の状態、問い合わせに `filter`（`readyFilter`：値の入った条件と、条件の残るグループ）・`calcs`
  （プロパティの型に合うものだけ。集計の行を出す表のときだけ、ほかの種類は `{}`）・`q`。下書きの `calcs` は「ビューを保存」に入る。
- `ui/wikiDb.ts`：`readyFilter`・`filterSize`・`RELATIVE_DATES`・`isRelativeDate`・`calcsFor`・`takesCalc`・`aggregateText`、
  `readyConditions` は相対の日付（日数）と期間の両端も見る、`viewBody` / `viewDiffers` に `calcs` とグループ（`groups` を省いた
  側と同じに見る、`calcs` は鍵の順によらない）、`csvExportOf` に `q`、`sectionsOf` にグループの `aggregates`。
- 文言（ja / en / zh-Hans）：`docs.db.addFilterGroup`・`filterGroup`・`removeFilterGroup`・`filterLimit`・`dateKind`・
  `rel.*`・`search`・`searchPlaceholder`・`clearSearch`・`calculate`・`calcOf`・`calcDays`・`calcGroup.*`・`calc.*`・`calcShort.*`。

#### 34.9.5 設計からの違い・足したもの（理由）

- **グループは `groups`**（§34.9.2）。
- **年**（`this_year`・`last_year`・`next_year`）を足した：Notion の相対の日付にあり、年度の締切・業績の一覧で使う。
- **`between` の両端に相対の日付**：「昨日〜月末」のような範囲を同じ形で書ける（追加の型は要らない）。
- **`tz` のある要求では、決まった日付の条件も時刻を `tz` の日にする**：以前は作成日時（UTC で保存）が UTC の日で比べられ、日本の朝 9 時
  前に作った行が前の日になっていた。Desktop / Web と M148 のスマホは `tz` を送るので、画面に出る日と絞り込みの日が合う。`tz` の無い
  古い要求の決まった日付は今までどおり。
- **検索は語のすべて**：「bert 再現」のように空白で分けた語を全部含む行（Notion の検索と同じ感覚。日本語は分かち書きしないので語の
  途中でも当たる）。
- **集計はページ送りに関係なく毎回返す**：「さらに読み込む」の後も同じ値で、端末が最初の答えを覚えておかなくてよい。計算は 5,000 行で
  数 ms。
- `percent_unchecked` は入れていない（設計の表のとおり。`unchecked` と `count_all` で分かる）。

#### 34.9.6 性能（`tests/test_wiki_db_perf.py`、5,000 行、M5 Max の開発機の Docker の PostgreSQL、中央値）

| 問い合わせ | 目標 | 実測 |
| --- | --- | --- |
| 数の降順 + セレクトの「等しくない」 + グループ（今月 or 過去 30 日 or 2020 年以降）、`tz` | 50 ms | 約 21 ms |
| ビューの中の検索（「論 note」、題名と `props_text`）+ 題名で並べ替え | 50 ms | 約 23 ms |
| 全行の集計 5 つ（中央値・一意の数 2 つ・日付の範囲・件数） | 50 ms | 約 25 ms |
| ボード（セレクトで 1,000 枚）+ グループごとと全体の集計 3 つ | 50 ms | 約 28 ms |

今までの 6 つ（§18.5・§25.2）は約 16〜21 ms のまま。テストは目標の 2 倍を上限にする。

#### 34.9.7 テスト

- server `tests/test_wiki_db_query.py`（14）：相対の日付の純粋な関数（すべての種類・月と年の境・うるう年・月曜と日曜・不正な値）、
  時刻を時間帯の日にする、すべての演算子と相対の日付（範囲に触れる・前・後・以前・以降・相対の両端の期間・決まった日付は今まで
  どおり・400）、時間帯（Asia/Tokyo と America/Los_Angeles で今日と時刻の日が変わる、`tz` なしは Tokyo、決まった日付は `tz` なしで
  今まで、`tz` ありで Tokyo の日）、夏時間（America/New_York の 2026-03-08 の前後と Tokyo）、保存した相対の日付は問い合わせのたびに
  計算（`view_id` だけの古い問い合わせ）、入れ子のグループ（AND の中の OR・OR の中の AND・グループ 2 つ・グループだけ・空のグループ・
  今までの平らな形・2 段は 422・合計 21 個は 422・20 個は可・グループの中の不正な条件は 400）、古いスマホの読み方（`conditions` の
  項目は `prop_id`・`op`・`value` だけ、`groups`・`calcs`、`view_id` だけの問い合わせで同じ行と集計、M221 より前の保存したビュー）、
  スキーマの変更（選択肢の削除で空のグループが消える、型の変更で条件と `sum` が外れ `count_unique` は残る、削除で `calcs` と
  グループから外れる）、印の深さ優先の番号（`restricted:2`、読めない人には行が当たらない、保存し直しで元の id が残る、別の
  条件を指す印は 400）、ビューの中の検索（題名・全角・テキスト・セレクトの名前・人の名前・数・語のすべて・関係の題名は当たらない・
  空白だけは全部・絞り込みと一緒・CSV・201 字は 422）、すべての集計（各型の 19 種類・計算するものが無いと null・ページ送りに関係なく
  全行・集計なしは null・型に合わない集計は 400・知らない `fn` は 422・保存とその場の上書き・`{}`・0.1 + 0.2）、グループごとの集計
  （セレクト・マルチと隠したグループ・人と `hide_empty`・古い端末は全体だけで隠したグループの行を除く）、見えるものだけ数える（読め
  ない行への関係は数えないが空でもない、ゴミ箱と行のテンプレートは入らない、データベースを読めない人は断られる）。`tests/test_wiki_db_perf.py` に 4 つ。
  pytest 全体 2,251。
- vitest `tests/dbQuery.test.tsx`（11）：新しい日付の条件は「今日」、値の入った相対の日付だけ送る、`readyFilter`・`filterSize`、
  `viewDiffers`（グループ・`calcs`、省いた鍵と鍵の順）、CSV の `groups` と `q`、型ごとの集計、値の文字（数・円・整数・%・割合・件数・
  日付・日数・—）、画面：グループを足して日付を今週・過去 30 日・決まった日付に、棒の数、グループを消す、保存したグループの表示と
  「すべて / どれか」の変更の保存、🔍（250 ms 後に 1 回だけ、保存しない、CSV、Esc）、集計（「計算」→ 合計、セレクトに合計が無い、
  空の割合、保存、「なし」）、グループごとの集計の行と閉じたグループ。`tests/wikiDb.test.ts` の CSV の形に `groups`。vitest 全体
  4,247 件が通る（`canvasTableEditor.test.tsx` の 1 件が全体の実行の負荷で落ち、単独では通る：M221 と関係なし）。
- ブラウザ（自分の uvicorn 8221 と使い捨てのデータベース、Vite 1422、ヘッドレス Chrome 9444）：40 行のデータベースで、グループと
  相対の日付の絞り込み（数 3）、「計算」のメニューと下の行（件数・合計・最も遅い日付）、🔍（2 行に絞られ集計も変わる）、セレクトで
  まとめた表のグループごとの集計の行、ダーク。

#### 34.9.8 残り

- スマホのその場の絞り込み・並べ替え・検索（M225、`q` とこの形をそのまま使う）。集計の行をスマホに出すかは M225 で決める。
- Notion のビューの `filter`（`and` / `or` の 2 段・相対の日付）をこの形へ移す（M222）。Notion の `past_week` などは `past_days`
  の `n` に、`one_week_ago` などの 1 日は今の種類に無いので M222 で必要なら足す。
- ボード・リスト・ギャラリーの集計の表示（チャート M237 と一緒に）。

### 34.10 M224 の実装（⌘K・最近・ページの情報と記録：サーバ・3 端末、2026-12-04）

§34.3-6 のとおり。U1〜U9 に関わる所は無い。

**データ（移行 0145、DATA_MODEL.md `wiki_page_visits`・`wiki_page_view_days`）**

- `wiki_page_visits (user_id, page_id, visited_at, visits)`：人とページごとに 1 行。`GET /wiki/pages/{id}` で読めたとき（304 も）に
  ルータが書く。同じ人・同じページは **10 分に 1 回だけ**（`INSERT … ON CONFLICT DO UPDATE … WHERE visited_at <= 今 - 10 分` の 1 文）で、
  書いたときだけ `wiki_page_view_days (page_id, day, views)`（UTC の日ごとの回数。**人の id を持たない**）に +1。MCP の道具と AI は
  サービスを直接呼ぶので数えない。書き込みに失敗してもページは返す（ログに残す）。
- 保持：90 日。1 人の新しい 100 ページより後ろで 30 日より古いものも消す（30 日以内は残す。ページの情報の人数が欠けないように）。
  日ごとの数も 90 日。毎時の整理（`wiki.housekeeping`）で消す。匿名化でその人の行を消す（日ごとの数は名前を持たないので残る）。
- 設計からの違い：§34.3-6 は表 1 つ（`visits` 列）だったが、「直近 30 日の回数」は最後の閲覧の時刻と累計からは出せないので、
  人の id を持たない日ごとの表を足した。人数は「最後の閲覧が 30 日以内の人」で、`wiki_page_visits` だけから正しく出る。

**API（すべて `/api/v1`。OpenAPI を再生成。イベントは足していない）**

- `GET /wiki/recent?limit=`（1〜100、既定 20）→ `RecentPagesOut {pages: [RecentPage]}`（`PageItem` ＋ `visited_at`）。自分の行だけ、
  新しい順、**今読める生きたページだけ**（共有を外されたページ・ゴミ箱のページは題名も id も出ない。行は残り、読めるように
  なれば戻る）。データベースの行とテンプレートも出す（お気に入りと同じ）。ほかの人の閲覧はどこにも出ない。
- `GET /wiki/pages/{id}/info` → `PageInfoOut`：作成・最終更新（人と日時）、`versions`（版の履歴に出る数）、`backlinks`（自分が読める
  生きたページだけ）、`children`（読める子ページ。行は数えない）、`editors`（版の作者ごとの版の数と最後の日時。版の履歴で見える
  ものと同じ）、`views {days: 30, viewers, views}`（直近 30 日に開いた人の数と回数。**だれかは返さない**）。文字数・単語数は
  §34.3-6 のとおりサーバでは数えず、端末が見えている本文で数える。
- `GET /wiki/pages/{id}/activity?cursor=&limit=`（1〜100、既定 50）→ `PageActivityPage {items, next_cursor}`。版と監査ログを新しい順に
  混ぜる（カーソルは時刻・種類・id。同じ時刻でも欠けない・重ならない）：
  - 版：`save`・`merge`・`props`・`erased` は「編集」（`edited`）。同じ人の 30 分以内の続きは 1 件にまとめ、`count`（版の数）と
    `since`（最初の版）を付ける。`import` は「取り込み」（同じくまとめる）、`restore` は「前の版に戻した」。`create` と `side` は出さない。
  - 監査ログ：`wiki.rename`・`wiki.icon`（**M224 で足した**。前後の題名・アイコン）、`wiki.move`（前後の親）、`wiki.trash`（一緒に
    入ったページの数）・`wiki.restore`、`wiki.lock`・`wiki.unlock`、`wiki.revision_erased`、`wiki.schema_changed`・`wiki.view_saved`・
    `wiki.view_deleted`。共有の変更（`wiki.access_changed`・`wiki.access_takeover`）は **full の人だけ**（§7.2）。
  - 最後に「作成」（ページの行の `created_by`・`created_at`）。移動の前後の親は今読めるものだけ題名を出し、読めない親は「…」
    （`Crumb` の `readable: false`、id も題名も出さない）。
- どれも読めなければ 404 `page_not_found`（ゴミ箱のページも）。`tests/test_wiki_no_leak.py` に info・activity・行の info・recent
  （読めないページを開こうとしてから読む）・読めるページの info / activity を足した。

**Desktop / Web**

- ⌘K（`QuickSwitcher.tsx`、規則は `ui/docsInfo.ts`）：打つと、手元の木のページを題名で（`jump-match.json` の規則、最大 8、無題は
  「無題」で当たる、行とテンプレートは出さない）会話の後に「ドキュメント」の節で出す。アイコン・題名・場所（祖先の題名を「 / 」で
  つなぐ。読めない祖先で止める）。空のときは「最近のページ」5 件（「ドキュメント」を開いているときは先頭、ほかでは会話の後。Enter で
  一番上の会話を開く今までの手触りを変えない）。⌘T の選び直しでは新しいタブで開く。入力欄の案内に「ページ」を足した。
- サイドバー（`DocsTree.tsx`）：「お気に入り」の下に「最近」（5 件、「もっと見る」/「表示を減らす」で 20 件、見出しで畳む。畳んだかは
  この端末に覚える）。`WikiHub`（`sync/wiki.ts`）が `GET /wiki/recent` を読み、画面が開いたページはすぐ先頭に置く（サーバは 10 分に
  1 回しか書かないため。同じミリ秒でも後に開いたものが先）。フィードで消えたページ・読んで 404 のページは外し、名前の変更を取り込み、
  `wiki.changed` と再接続で読み直す。
- ⋯「ページの情報」（`DocsPageInfo.tsx`）：文字数（空白を除く書記素）と単語数（`Intl.Segmenter` の語。日本語は辞書で区切る）を
  見えている本文で数える（`readingText`：タスクの印とチェックの箱・囲みの行・`tone=`・トグル見出しの `#`・`[[toc]]`・`==`・Markdown の
  記号を除き、メンションは名前に）。版・このページへのリンク・子ページ・閲覧（直近 30 日「N 人・M 回」と「誰が読んだかは表示しません」）、
  作成・最終更新、編集した人、「ページの記録」（「さらに表示」で次の 50 件、アイコンの変更は前後のアイコン）。

**iOS**

- 「移動・検索」（`JumpView.swift`・`JumpMatch.swift`）：打つと「会話」の後・「人」の前に「ドキュメント」（手元の木、最大 8、アイコン・
  題名・場所）。空のときは「最近の会話」の後・「最近の検索」の前に「最近のページ」5 件。検索のタブではタブの上に、iPad の覆いでは
  閉じて「ドキュメント」の上に開く（ページの通知と同じ道）。
- ドキュメントの一覧（`WikiViews.swift`）：「お気に入り」の下（無ければ先頭）に「最近」（5 件、「もっと見る」/「表示を減らす」で 20 件）、
  長押しでお気に入り・リンクをコピー。題名の絞り込み中は出さない。`WikiHub.swift` の `recent`・`loadRecent()`、開いたページを先頭に、
  フィード・404・名前の変更に追従。行とテンプレートは「最近」に残す（ID で開ける）。
- テスト：`WikiRecentTests`（6）・`WikiJumpPagesTests`（4）。

**Android**

- 「移動・検索」（`SearchPane.kt`・`Jump.kt`）：iOS と同じ並びと数（「ドキュメント」最大 8、「最近のページ」5）。ドキュメントの一覧
  （`DocsPane.kt`）：「最近」（5 件、「もっと見る」/「表示を減らす」で 20 件）。規則は `sync/WikiRecent.kt` の純粋な関数、状態は
  `sync/Wiki.kt` の `recent`・`reloadRecent()`・`visited()`（開いたページを先頭に、フィード・再接続・ログアウトに追従）。
- テスト：`WikiRecentTest`（10）・`WikiApiTest` に 1。

**性能**（`tests/test_wiki_recent.py`、2,000 ページ・40 人 × 300 件の閲覧・全ページ 30 日分の日ごとの数、M5 Max の開発機の Docker の
PostgreSQL、単独の実行）：閲覧の書き込み（コミット込み）3.3 ms、10 分以内の再訪 3.3 ms（何も書かない。コミットの往復だけ）、
「最近」20 件 4.1 ms、人数と回数 1.6 ms。テストは 3 倍の余裕で確かめる。

**テスト**：pytest `test_wiki_recent.py`（8：10 分に 1 回・304 も数える・読めないページは数えない、最近の並び・共有を外すと消えて
戻すと戻る・ゴミ箱・ゲスト、ページの情報の数と名前を出さないこと・30 日の境、記録の並び・まとめ・ページ送り・full だけの共有の変更・
読めない親の「…」、30 分で分かれる編集、整理と匿名化、改名の監査、性能）、`test_wiki_no_leak.py` の 6 経路 × 3 人、全体 2,263。vitest
`docsRecent.test.tsx`（10）、全体 4,247。XCTest 全 1,750（スキップ 6）、JUnit 全 1,736（スキップ 1）。

**残り**：スマホの「ページの情報」（API はある。M225 と一緒に）、`apps/shared/jump-match.json` にページのケースは足していない（各端末の
テストで確かめた）。ブラウザ・実機での目視はしていない（Desktop は vitest の描画のテストだけ）。

### 34.11 M226 の実装（コメント：サーバ・Desktop / Web、2026-12-04）

§34.3-8 と §34.6 U1（利用者の決定 2026-12-03）のとおり：**範囲（選んだ文字）とページ全体**のコメント、位置は**本文の外**に持ち
サーバが付け替える（方言は変えない）、書けるのは**読める人すべて**。スマホ（M227）はブロック単位で付ける。本文はコメントで
1 バイトも変わらない（保存・版・`version` も動かない。pytest と vitest で確かめる）。

**データ（移行 0146、`down_revision = "0145"`、DATA_MODEL.md `wiki_comments`・`wiki_comment_reads`）**

| 表・列 | 意味 |
| --- | --- |
| `wiki_comments (id, page_id, thread_id, author_id, body, anchor jsonb, resolved_at, resolved_by, client_id, created_at, edited_at, deleted_at)` | 1 件のコメント。スレッドの最初のコメント（`id = thread_id`）だけが `anchor`（NULL はページ全体）と解決の印を持つ（CHECK）。`body` はメッセージと同じ書き方で 4,000 字まで。`(author_id, client_id)` が一意（再送は前のコメントを返す）。消すと `deleted_at` と `body = ''`、スレッドに生きたコメントが残る間は「削除されました」と出す。全部消えたスレッドは無くなる。ページを完全に消すと CASCADE |
| `wiki_comment_reads (user_id, page_id, read_at)` | 一人ひとりがそのページのコメントをどこまで読んだか（未読の点。全端末で同じ） |
| `wiki_notices.thread_id`・`comment_id`、種類 `comment` | 活動 `page_comment`（ページごとに未読の間 1 つ、メンションと同じ）。開くスレッドと、抜粋の元のコメント（消すと抜粋を空にする） |

**位置（`anchor`）の決まり**（`server/app/core/doctext/anchors.py`、端末の部分は `apps/shared/comment-anchors.json`）

- 形：`{line_start, line_end, quote, prefix, suffix, state: ok | orphaned, by: text | lines, rev_id}`。行は本文の 0 始まりの行（`\r\n`・
  `\r`・`\n` で割る。端末の `markdown.ts` の `line` と同じ）、`quote` は**読む人に見えた文字**（メンションは @名前、空白は 1 つに
  まとめて 500 字まで）、`prefix` / `suffix` は同じブロックの前後 64 字（同じ引用が 2 つあるときの見分け）。`by` と `rev_id` の
  保存の形は API に出さない（`rev_id` は API では「行がどの版のものか」：未解決は今の head、解決済みは解決したときの head）。
- 比べ方（`loose`）：絵文字の名前（`:name:`）を外し、1 文字ずつ NFKC にして小文字にし、文字（L）と数字（N）だけを残す。これで
  `**`・バッククォート・`==`・`|`・空白・改行があっても同じになる。サーバは行を読む人の文字に近づけてから比べる（`visible_line`：
  タスクの印・囲みの開きの言葉（`::: callout 💡 tone=…` はアイコン、トグルは題名）・閉じ・`[[toc]]`・コードの囲み・見出しの `#`・
  引用の `>`・リストの印と番号とチェックの箱・リンクの行き先（ラベルだけ）・メンションの id（@名前））。
- 作るとき（`place`）：端末が送った行（読む画面ならブロックの行、エディタなら選んだブロックの行）の中で引用を探し、**引用のある
  行に狭める**。無ければ ±2 行、それも無ければ本文全体で 1 つだけ当たる所（前後の文脈が合うものが 1 つでも可）。どこにも無い・
  文字が無い引用は `by: lines`（行だけで追う）。端末が古い版を見ていた（`rev_id` が head でない）ときは、その版の本文に置いてから
  head へ付け替える。
- 付け替え（`reanchor`、**サーバだけ**）：head が変わるすべての所（`wiki/service._set_body`：保存・マージ・版の復元・テンプレートの
  適用。Notion の取り込み・同期の上書き `notion_import._overwrite`、コールアウトの書き換え）で、**同じトランザクション**で未解決の
  スレッド（1 ページ 200 まで）を動かす。手順：①古い行と新しい行をマージと同じ方法（`merge.line_map`：共通の端・difflib・一意の行の
  アンカー。長い本文でも 2 乗にならない、1 秒まで）で対応させる。②行が全部そのまま並んで残っていればその先へ。③そうでなければ、
  前後の残った行の間（その行が変わった先）の ±2 行で引用を探す（文脈の合うものの中で元の位置に近いもの）→ 本文全体で 1 つだけ
  （文脈の合うものが 1 つでも可）→ 文脈の合わない近くのもの → 無ければ `orphaned`（消さない。パネルに「元の文は変わりました」と
  引用）。④`orphaned` は次の head で引用が本文全体で 1 つだけ当たれば戻る（版の復元・元に戻す）。⑤`by: lines` は行だけで追う
  （残った行、無ければ置き換わった行、消えたら `orphaned`）。対応付けが時間切れなら引用だけで探す。重い処理はイベントループの外
  （`doc_save.run_off_loop`）。行か状態が変わったスレッドだけを書き、そのときだけ `wiki.comments.changed`（`thread_id: null`）を出す。
- 解決済みのスレッドは動かさない（解決したときの head を `rev_id` に持つ）。再開のときにその版から今の head へ付け替える（版が
  間引かれた・消去されたときは引用だけで探す）。
- 並行：コメントを作る・再開するときはページの行を `FOR SHARE` で取る（保存の `FOR UPDATE` を待つ）ので、置いた位置の head は
  そのトランザクションの間変わらない。

**API（すべて `/api/v1`、M227 のスマホもこれを使う）**

| メソッド | パス | 要求 | 応答 | 権限・エラー |
| --- | --- | --- | --- | --- |
| GET | `/wiki/pages/{id}/comments?resolved=` | `resolved`：`true` 解決済みだけ / `false` 未解決だけ / 省略は両方 | `CommentsOut {page_id, head_rev_id, threads: [CommentThreadOut], open_count, resolved_count, read_at, unread_count}`。未解決（範囲は `line_start` の順、ページ全体は後ろ、古い順）→ 解決済み（新しい 100 件） | 読める人。読めない・ゴミ箱は 404 `page_not_found` |
| POST | `/wiki/pages/{id}/comments` | `CommentCreate {thread_id?, body (1〜4,000 字), anchor?: CommentAnchorIn, client_id}`。`CommentAnchorIn {line_start, line_end, quote (2,000 字まで受け、500 字に), prefix?, suffix? (500 字まで受け、64 字に), rev_id?}` | `CommentThreadOut`（スレッド全体）。新しく作れば 201、同じ `client_id` の再送は 200 | 読める人（ゲストは名前で共有されたページだけ）。返信に `anchor` は 400 `invalid_comment_anchor`、解決済みへの返信は 409 `wiki_comment_resolved`、未解決 200 を超える・1 スレッド 500 件を超えるのは 409 `wiki_comment_limit`、ほかのページで使った `client_id` は 409 `idempotency_conflict`、空白だけ・4,000 字超は 422。ロックしたページ（M157）でも書ける |
| PATCH | `/wiki/comments/{id}` | `CommentUpdate {body}` | `CommentThreadOut` | 書いた人だけ（403 `wiki_comment_edit_restricted`）。消したコメントは 404 |
| DELETE | `/wiki/comments/{id}` | — | 204（消したものをもう一度消しても 204） | 書いた人か、ページのフルアクセス（403 `wiki_comment_delete_restricted`）。人のものを消すと監査 `wiki.comment_deleted` |
| POST | `/wiki/comments/{thread_id}/resolve`・`/reopen` | — | `CommentThreadOut` | ページを編集できる人か、スレッドを始めた人（403 `wiki_comment_resolve_restricted`）。何度送っても同じ。再開で 200 を超えるなら 409 `wiki_comment_limit` |
| PUT | `/wiki/pages/{id}/comments/read` | `CommentsReadIn {read_at}` | `CommentsReadOut {read_at}`（保存した値。戻らない、今より先にならない） | 読める人 |

- `CommentThreadOut {id（= 最初のコメントの id）, page_id, anchor: CommentAnchorOut | null, resolved_at, resolved_by, created_at, last_at,
  unread_count, comments: [CommentOut]}`、`CommentAnchorOut {line_start, line_end, quote, prefix, suffix, state: "ok" | "orphaned",
  rev_id}`、`CommentOut {id, thread_id, author_id, body（消したものは ""）, created_at, edited_at, deleted}`。
- コメントの id で呼ぶ経路は、読めないページ・ゴミ箱のページのコメントも無いコメントも同じ 404 `wiki_comment_not_found`。

**イベント・活動・プッシュ**（SYNC_PROTOCOL.md §17、PUSH_NOTIFICATIONS.md）

- `wiki.comments.changed {page_id, thread_id | null, open_count}`：audience `page`（送る時点で読める人）。書く・直す・消す・解決・再開
  （`thread_id` あり）と、head の変更で位置が動いたとき（`null`）。端末はコメントを出していれば読み直す（再接続の後も）。
- `wiki.commented {page_id, thread_id, comment_id, title, by_user_id, reason: "mention" | "thread"}`：知らせる 1 人ずつ（送る時点で
  読めなければ届かない）。知らせるのは、本文の `<@id>`（グループは展開）で**新しく**メンションされた人と、新しいコメントなら同じ
  スレッドに前に書いた人、のうち**そのページを読める人**（書いた本人・ボットを除く、50 人まで）。直したときは新しくメンションされた
  人だけ。
- 活動 `page_comment`（`include=page_comment` を送る端末だけ。`ActivityPage` に `thread_id`・`comment_id`、`excerpt` はコメントの 1 行。
  ゲストへの抜粋は名前を出さない）。赤いバッジ（メンション扱い）に数える。消すと抜粋を空にして `activity.updated`。
- プッシュ：`kind = page`、`page_id` と `comment_thread_id`（新しい項目。APNs の本体・FCM の data に入る）、題名「ドキュメント」、
  本文「〇〇 が「題名」にコメントしました：（コメント）」、`collapse_key = page_comment:<thread_id>`。DND・ほかの端末でアクティブ・
  ブロック・読めない・コメントが消えたときは出さない。`PUSH_INCLUDE_CONTENT=false` なら「ドキュメントにコメントがありました」。
  古いアプリは `page_id` でページを開く。

**Desktop / Web**

| 所 | したこと |
| --- | --- |
| `ui/PageComments.tsx` | バーの 💬（未解決の数、未読があれば点）、右のパネル（「未解決 / 解決済み」、スレッドのカード：引用（薄い色の地。`orphaned` は「元の文は変わりました」と取り消し線）・コメント（アバター・名前・時刻・「（編集済み）」・削除されたもの）・返信・✓ 解決 / ↺ 再開（編集できる人と始めた人）・⋯ 編集 / 削除（書いた人。削除はフルの人も、確認あり）、下に「ページ全体にコメント…」）。コメントの欄は `@` で人とグループ、`:` で絵文字（作文欄の一覧）、送るキーは作文欄と同じ設定、Esc で取り消し。パネルを開くと一番新しいコメントまで読んだことにする（カードの点は開いている間は残す）。カードを押すと本文のその場所へ |
| `ui/commentAnchors.ts` | `loose`・`locate`（共通のケースを vitest で通す）、パネルとエディタと読む画面が使う純粋な関数 |
| `ui/commentMarks.ts` | 読む画面の印：CSS Custom Highlight API（`::highlight(taylis-comment)`、ページの DOM は変えない）。`line_start` を含む最上位のブロック（`CanvasBody` の `[data-line]`）の文字で引用を探し、無ければブロック全体。開いているスレッドは濃く。API の無い WebView ではブロックの最初の要素に薄い地。印を押すとそのスレッド |
| `ui/pageEditorComments.ts`・`PageEditor.tsx` | 見たままのエディタの印：ProseMirror の装飾（文書に入らない）。印を付けても編集にならず、本文は同じバイト（docs/ のコーパスで確かめる）。打鍵の間は装飾を写し、スレッドを読み直したら作り直す。浮くツールバー（M155）に「コメント」、⌘⇧M（選択が無ければカーソルのブロック）。送る前に手元の打鍵を保存し、その head の版を `rev_id` にする |
| `ui/DocPage.tsx` | 読む画面で文字を選ぶと上に浮く「コメント」（⌘⇧M も）、題名の上（乗せると出る行）に「コメントを追加」（ページ全体。閲覧の人にも）。Markdown のモードはパネルだけ（本文に印を出さないと書く）。狭い画面ではパネルがページに重なる。通知・活動から開くとパネルがそのスレッドを開いて本文のその場所へ |
| `sync/wiki.ts`・`sync/engine.ts`・`state/app.ts`・活動 | `wiki.comments.changed`（ページごとに聞く、再接続で読み直す）、`wiki.commented`（活動を読み直し、デスクトップの通知「〇〇 が「題名」にコメントしました」、押すとスレッド）、活動の `page_comment`（`include` に足した） |

ja / en / zh-Hans。`apps/shared/errors.json` に 7 つのコード（3 端末とサーバの表を再生成）。

**M227（スマホ）が使うもの**

- 一覧・書く・返信・解決・再開・消す・直す・既読：上の API そのまま。活動は `include=page_comment`、通知は `comment_thread_id`。
- 新しいスレッドはブロックの長押し：`anchor = {line_start, line_end}` にブロックの行（読む画面が持つ `line`）、`quote` にブロックの
  文字の先頭 60 字、`rev_id` に表示中の `head_rev_id`。サーバが引用のある行に狭める。
- 印：`state = ok` の未解決のスレッドの `line_start` を含むブロックの横に小さな 💬（`apps/shared/comment-anchors.json` の `locate` で
  ブロックの中の文字まで探してもよい）。M153 のエディタの中では出さない。`wiki.comments.changed` で読み直す。

**設計からの違い・足したもの（理由）**

- **引用は Markdown でなく読む人に見えた文字**：読む画面の選択からは Markdown の位置が分からない。サーバが行を読む人の文字に
  近づけ、記号と空白を無視して比べる。
- **`by: lines`**：サーバが読めない引用（数式の中など）を、本文が変わった途端に `orphaned` にしないため。
- **`rev_id`**：端末が古い版を見ていても正しく置ける。解決済みは動かさず、再開のときに付け替える（200 の上限の外に置ける）。
- **`wiki_comment_reads`**：「未読の点」を全端末で同じにするため（設計に無かった。移行 0146 に一緒に入れた）。
- **解決済みへの返信は 409**：黙って開き直すと、解決する権限の無い人が開き直せてしまう。
- **直したコメントの抜粋は `activity.updated` を送らない**：端末はそのイベントを「抜粋が消えた」と読むので、消したときだけ送る。
- **人のコメントを消すのはフルアクセスの人**（設計どおり）で、監査に残す。管理者でも読めないページのコメントは扱えない（§4.3）。

**テスト**

- pytest `tests/test_wiki_comments.py`（60）：共通のケース（`loose`・`visible_line`・`locate`）、作るときの狭め方・文脈・上限、上に行を
  足す / 消す・引用の横を直す・引用を直す（`orphaned`）・復元で戻る・2 か所に戻ると戻らない・段落の移動・書式だけの変更・同じ引用が
  2 つ（近い方・文脈）・行だけで追う・時間切れ・古い版のない再開・2 万行 200 スレッド（単独で 0.4 秒未満、全体を並列に流す負荷の下でも 5 秒以内）。API：読む人は
  書ける・読めない人は 404・ゲストは名前で共有されたページだけ・**本文と版と `version` が変わらない**・保存 / マージ / 版の復元での
  付け替え・古い版の `rev_id`・返信の位置は 400・解決 / 再開 / 編集 / 削除の権限と監査・消すとスレッドが無くなる・メンションと
  スレッドの人への知らせ（読めない人には届かない）・活動の `include`・プッシュの `collapse_key` と `comment_thread_id`・消したら
  プッシュも抜粋も消える・イベントの宛先は送る時点で読める人・ゴミ箱で隠れて戻すと戻る・完全に消すと消える・再送・ロック中・上限・
  未読・同期の上書きの道。
- vitest `commentAnchors.test.ts`（29：共通のケース、ピースへの写し、サロゲートペア、読む画面の選択と印、CSS ハイライトの無い
  WebView）、`pageEditorComments.test.ts`（6：**docs/ のコーパス全部に印を付けても同じバイト**、印の付け方、打鍵で写る、押すと開く、
  選択から位置）、`docsComments.test.tsx`（7：💬 と点、パネル、ページ全体、読む画面の選択から送る行、権限で出すボタン、イベントで
  読み直す・通知のスレッド、古いサーバ、活動の見出し）。
- 全体は pytest 2,341、vitest 4,303（スキップ 2）。ブラウザ（使い捨ての DB・uvicorn・Vite 1422・ヘッドレス Chrome 9444）：活動からスレッドへ、読む画面の印（開いているものが濃い）、
  選択から「コメント」→ 送ると印が付く、見たまま編集の印と浮くツールバーの「コメント」、上に 2 行打つと保存の後にサーバが 2 行ずらし
  印もそのまま、ダーク、幅 390。

**残り**：スマホ（M227）と Notion のコメントの同期（M227、U9）、フォロー（M228。今は書いた人とメンションだけに知らせる → §34.19 でフォロワーにも）、
Markdown のエディタでの「コメント」（パネルからページ全体には書ける）、データベースの表の中のマス（行のページを開けばよい）。

### 34.12 M222 の実装（Notion のビューとページだけのビュー：サーバ・Desktop / Web、2026-12-04）

§34.3-3 のとおり。**移行なし**（ビューは `wiki_databases.views` の JSON、同期の対応は `import_refs`）。**方言の変更なし**（`#view=` の
まま。同期のビューの id は `n` + 20 桁の 16 進で、3 端末の埋め込みの読み方 `[A-Za-z0-9_-]{1,40}` に入るので、`canvas_markdown.json`
のケースは足していない）。新しいエラーコード・イベントなし（`wiki_invalid_view` 400、`wiki_too_many_views` 409、
`page_edit_restricted` 403、`wiki_page_locked` 409 のまま）。OpenAPI と Desktop の型を作り直した。Notion の対応の表は NOTION_SYNC.md §4.10。

#### 34.12.1 ページだけのビュー（API、すべて `/api/v1`）

- ビューの JSON に `host_page_id`（`ViewIn` / `ViewOut`。データベースのビューは null、保存の JSON には鍵が無い）。
- **作る・変える・消す**（`PUT` / `DELETE /wiki/databases/{id}/views/{view_id}`）：ページだけのビューは「データベースを読める」と
  「そのページを編集できる」人（読めないページは 404、読むだけなら 403 `page_edit_restricted`、ページのロックは 409
  `wiki_page_locked`）。データベースの編集もデータベースのロック（M157）も問わない（Notion のリンクされたビューと同じ）。
  データベースのビューは今までどおり編集の人。
- **同じビューのまま**：データベースのビューをページだけのビューに（逆も）、別のページへ付け替え、`host_page_id` を省いた保存は 400
  `wiki_invalid_view`。
- **一覧**：`GET /wiki/databases/{id}` の `views` は**データベースのビューだけ**（タブ、スマホのビューの切り替え、`GET /wiki/rows/{id}`
  の `database`、スキーマの変更の答えも）。`?view=<id>` がページだけのビューを指すとき、その 1 つを最後に足す（埋め込みが使う）。
  ページだけのビューの `PUT` の答えもそれを含む。そのページを読めない人には `host_page_id` を nil の UUID
  （`00000000-0000-0000-0000-000000000000`）にして返す（複製したページの埋め込みが元のページのビューを指すとき。どのページかは
  言わない、§5.7）。問い合わせ（`view_id`）と CSV はデータベースを読める人ならだれでも使える。
- **上限**：データベースのビュー 20 とは別に 100（`DatabaseLimits.page_views`）。超えると 409 `wiki_too_many_views`。
  「最後のビューは消せない」（409 `wiki_last_view`）はデータベースのビューだけで数える。
- **片付け**：ページを完全に消すと（ゴミ箱の整理・管理者の削除）そのページのビューも消える（`_purge_group` の同じトランザクションで
  JSON から外す）。本文から埋め込みが無くなったものは、そのデータベースのビュー・スキーマの次の保存（`PUT`・`DELETE …/views`、
  `PATCH …/schema`）で外す：ページがビューの最後の保存（API に出さない `saved_at`）より後に保存されていて、本文に
  `(page:<データベース>#view=<id>)`（大文字小文字を問わない）が無いもの。作った直後（埋め込みの行の自動保存の前）は消さない。
  ゴミ箱のページのビューは本文に埋め込みがある限り残る（戻せば元どおり）。
- **API に出さない鍵**：`saved_at`（上）と `source_hash`（同期が書いた設定の指紋、§34.12.2）。`PUT` は前の値を引き継ぐ。
- 監査：`wiki.view_saved`・`wiki.view_deleted` の `details.host_page_id`。

#### 34.12.2 同期（Notion のビュー → Taylis のビュー）

- **読み方**：毎回、データベースごとに `GET /v1/views?data_source_id=<最初のデータソース>`（ほかのページのリンクされたビューも
  返る）→ ビューごとに `GET /v1/views/{id}`。ビューの変更でデータベースの `last_edited_time` が変わる保証が無いので、変わった
  データベースだけ、にはしない（M220 の数え方は変わったデータベースだけだった）。一覧が読めない（古い版・能力が無い）回は
  `views_unreadable` を 1 回注記して以後のデータベースには聞かず、ビューは今のまま。読めないビュー 1 つは飛ばす。
- **変換**（`importer/notion_views.py`、純粋な関数）：種類・名前・列・並べ替え・絞り込み（M221 の形：平らな `conditions` と 1 段の
  `groups`、相対の日付）・まとめ・カレンダーの日付・ギャラリーのカバーと大きさ。表は NOTION_SYNC.md §4.10。**移せない条件が
  1 つでもあれば絞り込みを全部外し**、名前の後に「（絞り込みを外した）」（60 字に収める）、`view_filter:<理由>` と報告。最後に
  `ViewIn` と `check_view` で確かめ、合わないものは絞り込み → まとめ → 並べ替えの順に外す。
- **ビューの id**：`n` + Notion のビューの id（32 桁）の SHA-1 の先頭 20 桁。回をまたいで同じなので、本文の `#view=` が指し続ける。
- **上書きの規則**（N2・N14 と同じ考え）：同期が書いたビューは指紋 `source_hash`（公開の鍵の SHA-1 の 16 桁）を持つ。今の設定の
  指紋がそれと同じ（Taylis でだれも変えていない。同じ設定で保存し直しただけも同じ）なら Notion の変更で上書き、違えば触らず、
  Notion の側も変わったときだけ `views_edited` と報告。同期が作って Taylis で消したビューは作り直さない（作ったビューを
  `import_refs (kind = 'view')` に覚える）。研究室が Taylis で作ったビューには触らない。Notion で消したビューも消さない（N10）。
  N14（報告の「Notion の内容で上書き」をデータベースに）は Notion のビューで上書きし、Taylis で消したものも作り直す。
- **最初の回**（そのデータベースに同期のビューがまだ無い）：取り込み（§6.2）が作った既定のビュー（名前の無い表とカレンダーで、
  並べ替え・絞り込み・まとめ・集計・列の幅を誰も変えていないもの）を外し、Notion のビューを Notion の順で先頭に、研究室の
  ビューをその後に置く。2 回目からは新しいビューを最後に足す。データベースのビューが 0 になることはない。上限を超えた分は
  作らず `views:too_many`。
- **リンクされたビュー**：ビューの `parent.database_id` が同期したデータベースと違うもの（ページに置いたリンクされたデータベース
  ＝そのページの `child_database` ブロック）。`GET /v1/blocks/<その id>` から親をたどって置いたページを探し（列・トグルの中も）、
  同期したページなら最初のビューを**そのページのページだけのビュー**（`host_page_id`）にして、本文の `child_database` の行を
  `![題名](page:<元のデータベース>#view=<ビュー>)` にする（リストの項目・引用の中と、作らない種類のビューはデータベースへの
  リンクの行）。2 つ目からのビューは `view_linked:extra`、置いたページが同期していなければ `view_linked:unplaced`。
  `import_refs (kind = 'linked')` にリンクされたデータベース → 元のデータベースとビューの id を覚え、ビューを読まない場合
  （N14 でページだけを読み直す）にも同じ埋め込みの行を書く。
- **報告**（`dropped`）：`view:<form | chart | map | dashboard | …>`（作らない）、`view:timeline`（表にした。**M231 から数えない**：
  タイムラインとして移す。代わりに `view:timeline_without_date` と `view_option:<end_date | arrows | show_table | color_by | zoom_…>`、§34.22.5）、
  `view:calendar_without_date`（表にした）、`view_filter:<理由>`、`view_sort:<relation | property | too_many>`、
  `view_group:<理由>`、`view_option:<sub_group_by | cover_property>`、`view_approx:<past_month | one_month_ago | …>`（日数で近似した
  相対の日付）、`view_linked:<extra | unplaced>`、`views_edited`、`views:too_many`、`views_unreadable`。そのデータベースが Notion で
  変わった回か、ビューが新しい・変わった回だけ数える（最初の回はすべて）。M220 の `views`（ビューの数）はやめた（移すので）。
- 監査・イベント：ビューを書いたデータベースは `schema_version` を 1 進め、`wiki.rows.changed`（開いている表と埋め込みが読み直す）。

#### 34.12.3 Desktop / Web

- 埋め込み（`CanvasBody.tsx` `DatabaseEmbed` → `DatabaseView` の `embed`）は `GET /wiki/databases/{id}?view=<#view= の id>` で読む。
  ページだけのビューなら見出しのビューの名前の横に「このページだけ」（「このページの埋め込みにだけ出るビューです（データベースの
  タブには出ません）」）。
- **見たまま編集中のページ**の埋め込みの ⋯：
  - データベースのビュー（か、ほかのページのページだけのビュー：複製したページなど）のとき「このページだけのビューを作る」：
    今の画面（並べ替え・絞り込み・列・まとめ・集計の下書きも）をそのページのビューとして保存し、埋め込みの行を
    `#view=<新しい id>` に書き換える（次の自動保存で本文へ）。そのまま画面で変えて「ビューを保存」。
  - このページのビューのとき「ビューの名前を変更」「このページだけのビューを削除」（消すと `#view=` を外し、データベースの最初の
    ビューに戻る）。「ビューを保存」はデータベースの編集が無くてもページの編集で出る。
- 読む画面（ロックしたページ・閲覧だけの人・キャンバス）の埋め込みは表示だけ。データベースのページのタブにはページだけのビューは
  出ず、端末が覚える「最後に開いたビュー」にも書かない。
- エディタ：`PageEditorHost.setEmbedView`（埋め込みのノードの `viewId` を変える。ほかの行は元の書き方のまま）と、
  `render.embed(pageId, viewId, setView)`。`desktopPageEditorEnv(controller, pageId)` が編集中のページを埋め込みに渡す。
  スマホに同梱のエディタ（`mobileEditor/bridgeEnv.tsx`）は今のまま（埋め込みはアプリで開くカード）。
- 文言（ja / en / zh-Hans）：`docs.embed.pageOnly`・`pageOnlyHint`・`makePageView`・`deletePageView`。

#### 34.12.4 古い端末（確かめた）

- ビューの `host_page_id`（null）と `DatabaseLimits.page_views` は知らない鍵として読み飛ばす（iOS は `Codable`、Android は
  `Codec.snake` の `ignoreUnknownKeys`）。`#view=n…` は 3 端末の埋め込みの正規表現に入る（iOS `MessageBodyView.swift`、Android
  `BodyTokenizer.kt` の `EMBED_LINE`、Desktop `markdown.ts`）。データベースの画面・行のページにページだけのビューは来ない。
- **今の iOS・Android と M222 より前の Desktop の埋め込み**は `?view=` を付けずに読むので、ページだけのビューは一覧に無く、
  `database.view(viewId) ?? views.first`（iOS `CanvasEmbedView.load`）・`WikiDb.viewOf`（Android `EmbedCache.load`）で**データベースの
  最初のビュー**の名前と行を出す（問い合わせの `view_id` も見つけたビューの id）。壊れはしないが、リンクされたビューの絞り込みは
  効かない。§34.3-3 の「古いスマホは `view_id` で問い合わせるので行は正しい」は違った。直し方はどちらも 1 か所：埋め込みを読む
  `wikiDatabase` に `?view=<viewId>` を付ける（M225 で。今回はスマホを変えていない）。**iOS は M225 で直した**（§34.14）。

#### 34.12.5 設計からの違い・足したもの（理由）

- **作ったビューを `import_refs` に覚える**：§34.3-3 は id を Notion から決めるので「対応の表は要らない」としたが、Taylis で消した
  ビューを次の回に作り直さないため（N2 の「消したページは作り直さない」と同じ）に `kind = 'view'` を、ページだけを読み直す N14
  でも埋め込みの行を同じに書くために `kind = 'linked'` を足した（列は足さない）。
- **ビューは毎回読む**（§34.12.2）。研究室の規模で 1 回あたり「データベースの数 + ビューの数」回ほど増える（3 回/秒）。
- **片付けは本文の `#view=` で**：§34.3-3 の `wiki_links`（ページ単位）では、同じページに同じデータベースの埋め込みが 2 つあるとき
  片方を消したことが分からない。作った直後に消さないよう、ページがビューより後に保存されたときだけ外す。
- **読めないページの id は出さない**（nil の UUID）。
- **相対の日付**：Notion の `past_month`・`past_year` などの月・年は日数（30・365）で近似して報告する（全部を外すより実用的）。
  `one_week_ago` などは範囲の端がちょうど同じになる演算子（`on_or_after` / `before`、`on_or_before` / `after`）だけ移す。
- リンクされたデータベースのビューが 2 つ以上あるとき、Taylis の埋め込みは 1 つのビューなので最初のものだけ（報告）。
- Taylis のボードでまとめられないプロパティ（マルチセレクト・日付など）でまとめた Notion のボード：まとめを外したボード
  （Taylis で列にするプロパティを選ぶ）。ステータスの「グループ」でのまとめも外す（M229）。
- 気をつけること：データベースを読めて、どこかのページを編集できる人は、ページだけのビューを 100 まで作れる（研究室の規模では
  問題にしない。埋め込みの無いものはそのページの次の保存の後に片付く）。

#### 34.12.6 テスト

- server：`tests/test_notion_views.py`（10：id、種類ごと（表の列と幅・ボードのまとめ・ステータスのグループ・週・年・ボードの
  マルチ・日付の無いカレンダー・ギャラリーのカバー 4 つ・タイムライン・作らない 5 種類・保存の形）、並べ替え（timestamp・関係・
  無いもの・6 つ目）、型ごとの条件、日付（決まった日・時刻の日・今日・明日・昨日・過去 / 今後 1 週間・今週・1 週間前・月の近似・
  移せない演算子）、グループと全体を外す理由（3 段目・`ends_with`・ステータスのグループ・無い選択肢・人・行・files・rollup の
  any・timestamp・型・21 個・名前の長さ）、合わせ方（最初の回の既定のビュー・Notion の変更・Taylis の変更・消したもの・N14・上限・
  既定のビューの判定））、`tests/test_notion_sync_views.py`（2：最初の回（順・各種類・絞り込み・問い合わせ・リンクされたビュー →
  ページだけのビューと埋め込みの行・報告・`import_refs`）、何も変わらない 2 回目、Notion の改名・Taylis の変更と削除・研究室の
  ビュー・保存し直しても同期のまま・N14・ビューを読めない回）、`tests/test_wiki_db_page_views.py`（5：作る・読む・変える・消す人、
  一覧と `?view=`、行のページ、問い合わせと CSV、同じビューのまま・上限・ロック、片付け（本文・作った直後・ゴミ箱・完全に消す）、
  読めないページの id、API に出さない鍵）、`test_notion_blocks.py` に 1（リンクされたデータベースの行）、`test_notion_sync.py` の
  M220 の期待（`views` の数をやめた）。偽の Notion（`tests/notion_fake.py`）は `add_view`（リンクされたビューも）、
  `GET /v1/views?data_source_id=`・`GET /v1/views/{id}`。pytest 全体 2,359（負荷で時間を測る 3 つ（性能・気配の間引き・契約）が全体の実行で落ち、単独では通る：M222 と関係なし）、ruff・ruff format・mypy は通る。
- vitest：`tests/dbPageViews.test.tsx`（5：作って埋め込みを向ける、このページのビュー（印・名前の変更・削除）、読む画面とほかの
  ページのビュー、`viewBody`、エディタの `#view=` の書き換え）。全体 4,308、tsc・vite build は通る。
- ブラウザ・実機での目視はしていない。本物の Notion で確かめること：NOTION_SYNC.md §4.8。

**残り**：スマホの埋め込みが `?view=` で読む（§34.12.4、M225。Android は §34.15、iOS は §34.14 で済み）。スマホでページだけのビューを作る・変える（パソコンだけ、§5.5）。
Notion のタイムライン（**M231 で済み**、§34.22.5）・チャート（M237）。ステータスのグループでまとめたボードは、M229 と合わせた後は `status_group: true` で移る（2026-12-04）。

### 34.13 M223 の実装（ファイルのブロックと外部の埋め込み：サーバ・3 端末、2026-12-04）

§34.3-4・§34.3-5 と §34.6 U6（利用者の決定 2026-12-03）のとおり：許可した提供元（YouTube（`youtube-nocookie`）・Vimeo・
Google マップ・Google ドキュメント / スライド / スプレッドシート・Figma）の URL だけを埋め込み、**押すまで提供元に 1 つも要求しない**。
ほかの URL は今までどおりのカード。方言は変えない（「解釈」だけ）。移行なし、API・イベント・エラーコードの変更なし（OpenAPI は
変わらない）。

**共通の表（`apps/shared/embed-providers.json`）**

- 提供元ごとに名前（ja / en / zh-Hans）・絵の種類（`video`・`map`・`document`・`slides`・`sheet`・`design`。絵は端末が描く）・
  縦横の比・`origins`（`frame-src` に入れるもの）、規則（URL の正規表現 → 埋め込みの URL の型）。決まりは `_comment` のとおり：
  提供元と規則を順に試し、URL 全体に（大文字小文字を区別せず）最初に合った規則の `{1}`・`{2}` に捕まえた所を入れる。続けて
  規則の `keep`（Figma の `node-id`・`starting-point-node-id`、Vimeo のプレイヤーの `h`）を元の URL のクエリから、値が
  `keep_value` に合うものだけ写し、YouTube は `t` / `start`（`90`・`90s`・`1m30s`・`1h2m3s`）を秒にして `start=` を足す。
- 提供元と規則：

| 提供元 | 読む URL | 埋め込みの URL |
| --- | --- | --- |
| YouTube | `youtube.com/watch?v=`（`v=` はクエリのどこでも、`m.` も）・`youtu.be/<id>`・`/shorts/`・`/live/`・`/embed/`・`youtube-nocookie.com/embed/`・`/playlist?list=` | `https://www.youtube-nocookie.com/embed/<id>?autoplay=1`（再生リストは `embed/videoseries?list=`）と `start=` |
| Vimeo | `vimeo.com/<id>`・`vimeo.com/<id>/<hash>`（限定公開）・`/channels/…/<id>`・`/groups/…/videos/<id>`・`/showcase/…/video/<id>`・`player.vimeo.com/video/<id>` | `https://player.vimeo.com/video/<id>?(h=<hash>&)dnt=1&autoplay=1`（`dnt=1`：Vimeo に追跡の cookie を置かせない） |
| Google マップ | `/maps/place/<名前>/…`・`/maps/search/<語>/…`・`/maps/@<緯度>,<経度>,<倍率>z`・`/maps?q=`・`maps.google.com/?q=`・`/maps/embed?pb=`（`google.com` と `google.co.jp`） | `https://www.google.com/maps?q=…(&z=…)&output=embed`（キーの要らない形）、`embed?pb=` はそのまま |
| Google ドキュメント / スライド / スプレッドシート | `docs.google.com/{document,presentation,spreadsheets}/(u/<n>/)d/<id>/…`、公開したもの `d/e/<id>/pub`・`pubhtml` | `…/d/<id>/preview`、公開したものは `pub?embedded=true`・`embed`・`pubhtml?widget=true&headers=false` |
| Figma | `figma.com/{design,board,proto,slides,deck}/<key>/…`・古い `/file/<key>` | `https://embed.figma.com/<種類>/<key>?embed-host=taylis`（Figma の Embed Kit 2.0。`file` は `design`）と `node-id` |

- 埋め込めないもの（カードのまま）：`maps.app.goo.gl` の短い URL（場所は Google に聞かないと分からない）・経路（`/maps/dir/`）・
  Google フォーム・Google ドライブのファイル・YouTube のチャンネル・Figma のコミュニティ・似せたホスト（`youtube.com.example.com`）。
  ケースは同じファイルの `cases`（47）。
- `apps/shared/gen_embed_providers.py` が参照の照合でケースを全部確かめてから、3 端末のデータ（Desktop `src/ui/embedProvidersData.ts`・
  iOS `UI/EmbedProvidersData.swift`・Android `ui/EmbedProvidersData.kt`）とサーバの写し（`server/app/core/embed_providers.json`。
  サーバのイメージには apps/ が無い）を書く。照合は各端末とサーバの数十行（`embeds.ts`・`EmbedProviders.swift`・`EmbedProviders.kt`・
  `app/core/embeds.py`）で、4 つとも同じケースを通す。

**方言の読み方（`canvas_markdown.json` の `m223`、11 ケース）**

- **ファイルのブロック**：1 行が `[名前](attachment:<id>)` だけの行（`^\[([^\[\]\n]+)\]\(attachment:([0-9a-fA-F-]{36})\)[ \t]*$`。
  前に何も無く、後ろは空白とタブだけ）はブロック `file`（名前は書いたまま、id は小文字）。画像の行と同じく段落とリストを終わらせ、
  1 行ずつ 1 ブロック、コールアウトとトグルの中でも読む。リスト・引用・表・見出しの中、行にほかの文字がある、ラベルが空、id の後に
  `#` があるときは今までどおり（行内のリンク＝チップ、または文字）。メッセージは文字のまま。Notion の同期と zip の取り込みは
  ファイルを 1 行で書いていたので、変換は変えずにブロックになる（行のページの末尾のファイル `_row_files` も 1 行ずつ）。
- **埋め込み**：ブックマーク（M156：段落の中で前後に文字の行の無い、素の URL だけの行）の URL が表に合えば、その提供元の
  「押すと読み込む」埋め込みとして描く（ケースの記述に `embed`：提供元の id）。ほかの読み方は変わらない：文字の行の隣・行の後ろに
  文字・ゼロ幅空白の後（エディタの「リンク」）・リストと引用の中はリンク。
- `page_links` の古いケース「画像の行は画像のまま」の 2 行目（1 行だけのファイルのリンク）はファイルのブロックになるので、前に文字を
  置いた（ケースの意図は変えていない）。
- **古いアプリ**：ファイルの行は今までどおりのチップ、埋め込みの URL はカード。壊れない。

**サーバ**

- CSP：`infra/Caddyfile` のブラウザ版の handle に `frame-src 'self' https://www.youtube-nocookie.com https://player.vimeo.com
  https://www.google.com https://docs.google.com https://embed.figma.com`（`default-src 'self'` のときと同じく `'self'` は残す）。
  共有リンクのページ（`/s/*`）には足さない。`tests/test_embed_providers.py` が、写しが共通の表と同じこと・47 ケース・Caddyfile と
  `tauri.conf.json` の `frame-src` が表の `frame_src` と同じことを確かめる。
- Notion の同期の報告（M220、NOTION_SYNC.md §4.9）：`embed:<ホスト>` は、Taylis が埋め込みとして見せる URL（許可した提供元で、
  1 行に立てる URL）を数えない（`importer/notion_blocks.py` が `app/core/embeds.embed_for` を使う）。ほかの埋め込み・外の動画は
  今までどおり数える。

**Desktop / Web**

- **埋め込み**（`EmbedCard.tsx`。`BookmarkCard` が表に合う外の URL のときに使う）：縦横の比の箱に、提供元の絵（lucide。取りに
  行かない）・題名（サーバの `link_previews` が取ったもの。無い間は URL）・「提供元 · ホスト」・「▶ 読み込む」・「押すまで YouTube には
  接続しません」。プレビューの画像は提供元のサーバの画像なので**描かない**（`LinkPreviewCard` も出さない）。押すとその箱に
  `<iframe src=<埋め込みの URL> sandbox="allow-scripts allow-same-origin allow-presentation allow-popups allow-popups-to-escape-sandbox"
  allow="autoplay; encrypted-media; fullscreen; picture-in-picture" referrerpolicy="strict-origin-when-cross-origin" allowfullscreen>`。
  下に「提供元 · ブラウザで開く」。読む画面では埋め込みとファイルのブロックを内容で key するので、上の文字を直しても再生は続く。
  画面を離れると枠は消え、次に開いたときも押すまで読み込まない。
- **Mac のアプリの YouTube**：Tauri の macOS の origin は `tauri://localhost` で、WebKit は http(s) でないページから Referer を送らない。
  YouTube は Referer の無い埋め込みを断る（エラー 153）ので、`needs_referrer` の提供元（YouTube）はページの origin が http(s) で
  ないとき「▶ ブラウザで開く」（既定のブラウザで元の URL）にした（§34.3-5 の「危険」のとおり）。Windows（`http://tauri.localhost`）と
  ブラウザ版は枠で再生する。ほかの提供元は Mac のアプリでも枠。
- **ファイル**（`CanvasFile.tsx`）：`attachmentMeta` の種類で、メッセージの添付の部品を使う。写真はサムネイル（押すとビューア）、
  動画はポスターと ▶（押すと `useMediaSource` で落としてその場で `<video controls>`。「大きく表示」でメッセージの動画のビューア）、
  音声は `AudioPlayer`、PDF と Office でプレビューが作成中か完成なら `DocumentCard`（1 ページ目、押すと PDF.js のビューア、
  PREVIEWS.md §5）、ほかはドライブと同じ種類のアイコン・名前・「拡張子 · 大きさ」のカード（押すと保存）。本文のラベルとファイルの
  名前が違えば両方を出す。読めないファイルは「このファイルは表示できません」とラベルだけ（押すと読み直す）。ページの添付には
  イベントが無いので、プレビューが作成中のあいだは 5 秒から倍にして 1 分までの間隔で読み直す（20 回まで、
  `controller.refreshAttachmentMeta`）。
- **見たまま編集**：ノード `file`（読んだままなら 1 バイトも変えない。書き直すと `[名前](attachment:<id>)`、名前の `[` `]` は全角、
  空なら `file`）。段落の行が添付へのリンクだけになると読み直したときファイルのブロックになるので、ゼロ幅空白を前に置く（画像の
  行と同じ扱い）。`/` に「ファイル」「動画」「PDF」（メディア。ファイルを選ぶ箱の `accept` がそれぞれ無し・`video/*`・
  `application/pdf`。今の添付のアップロードを使い、選んだ数だけファイルのブロック）と「埋め込み」（埋め込み。URL の箱の下に
  「YouTube として埋め込みます（押すまで読み込みません）」/「この URL は埋め込めません。リンクのカードになります」/ 提供元の一覧、
  Enter でブックマークの行）。絵でないファイルを貼る・落とすと、前は断っていたのをファイルのブロックにする。エディタの中の埋め込みと
  ファイルも読む画面と同じ部品（「▶ 読み込む」・プレイヤーは自分のイベントを取る）。Markdown のエディタには 4 つの項目を出さない
  （ファイルは `[名前](attachment:…)` の行、埋め込みは URL だけの行を書く）。
- **スマホに同梱するエディタ**（`mobileEditor/bridgeEnv.tsx`）：埋め込みは提供元の絵・名前・URL と「▶ 開く」の箱で、押すと
  `openLink` で元の URL をアプリへ（アプリの中のブラウザで開く）。束の CSP は `default-src 'none'` で `frame-src` が無いので、
  枠は置けない（`mobileEditorCsp.test.ts` で確かめる）。ファイルは拡張子の絵と名前の箱で、押すと `openLink("attachment:<id>")`。
  束にはトークンも、橋にファイルを選ぶ道も無いので「ファイル」「動画」「PDF」は出さない（「埋め込み」は出す）。橋の契約は変えない。
- 文字（ja / en / zh-Hans）：`docs.embed.*`・`docs.fileBlock.*`・`docs.slash.{file,video,pdf,embed}` と説明。

**iOS**（読む画面と同梱エディタの受け口）

- 字句解析（`MessageBodyView.swift` の `BodyTokenizer`）：キャンバスの方言だけブロック `file`、ブックマークに `embed`。照合は
  `EmbedProviders.swift`（正規表現は 1 回だけ作る）。
- ファイル（`CanvasFileView.swift`）：`GET /attachments/{id}` を起動の間覚え（ワークスペースを替えると捨てる）、メッセージの部品で
  描く。写真はサムネイル（写真のビューア）、動画はポスターと ▶（AVKit の全画面）、PDF・Office でプレビューが作成中か完成なら文書の
  カード（1 ページ目、押すと PDFKit のビューア）、ほかは種類のアイコン・ラベル（本当の名前が違えばそれも）・大きさと「開く」
  （Quick Look か共有）。音声（`audio/*`（MIDI を除く）と映像の無い動画）は本文の中の再生の行（▶ / ❚❚・シークバー・「0:12 / 1:05」・
  「開く」。最初の ▶ で落として AVPlayer、鳴らない形式（Ogg・WebM）は Quick Look か共有、同時に 1 つ）：iOS のメッセージには
  音声の行が無い（PREVIEWS.md §13）ので新しく作った。読み込み中・読めない（「表示できないファイル：<ラベル>」）・通信の失敗
  （押すか回線が戻ると読み直す）。プレビューが作成中のあいだは 10 秒ごとに読み直す（60 回まで）。
- 埋め込み（`CanvasEmbedCard.swift`）：SF Symbol の絵・「提供元 · ホスト」・題名（サーバのプレビュー）・「▶ 開く」のカード。押すと
  書いたままの URL を SFSafariViewController で開く。読む画面に WKWebView は置かず、プレビューの画像も読まない。
- 本文の 📎 のチップと同梱エディタの `openLink("attachment:<id>")` はファイルのブロックと同じ所で開く。エディタの https のリンク
  （埋め込みの箱も）はアプリの中のブラウザで開く（前は Safari へ移った。読む画面の本文のリンクは今までどおり Safari）。
- テスト：`CanvasMarkdownFixtureTests`（`m223` の 11 ケース、`m156` もそのまま）、`EmbedProvidersTests`（47 ケース、生成した表と
  JSON、クエリ・時間・名前）。全体 1,755 件。シミュレータの使い捨てのスナップショットで、埋め込みのカード・ファイルのカード・
  音声の行・文書のカード（作成中）・動画・表示できない・失敗をライト / ダークで見た（コミットしていない）。

**Android**

- 字句解析（`BodyTokenizer.kt`）：`File(name, attachmentId, line)`（`FILE_LINE`）、ブックマークに `embed`。照合は `EmbedProviders.kt`
  （`IGNORE_CASE` で 1 回だけ組む。java.util.regex のスタックがあふれたら普通のブックマーク）。
- ファイル（`DocFiles.kt`）：`GET /attachments/{id}`（画像のブロックと同じセッションの覚え）で、メッセージの部品で描く。写真は
  サムネイル（写真のビューア）、動画はポスターと ▶（メッセージと同じプレイヤー）、PDF・Office でプレビューが作成中か完成なら文書の
  カード（1 ページ目、`PdfRenderer` のビューア、「他のアプリで開く」）。ほかは種類のアイコン（ドライブと同じ `DriveNames.fileIcon`。
  音声は音声のアイコン）・名前・大きさのカードで、押すとキャッシュに落として `ACTION_VIEW`。音声はメッセージと同じくその場では
  鳴らさない。読めない（403・404）は「このファイルは表示できません」とラベル（取り直さない）、通信の失敗はタップと回線が戻ったときに
  取り直す。プレビューが作成中のあいだは画面にある間だけ 5 秒から倍にして 1 分まで（20 回まで）。
- 埋め込み（`DocEmbeds.kt`）：Material の絵・提供元の名前・題名（`link_previews`）・ホスト・「▶ 開く」。押すと書いたままの URL を
  Custom Tabs（無ければ既定のブラウザ）。WebView は置かず、プレビューの画像も読まない。
- 同梱エディタの `openLink`：許可した提供元の URL は Custom Tabs、`attachment:` は今までどおり `openAttachmentById`。
- 検索の抜粋（`readableSnippet`）はファイルへのリンクを名前で読む。
- テスト：`CanvasMarkdownTest`（`m223` の 11 ケース）、`EmbedProvidersTest`（8：47 ケース、生成した表と JSON、時間とクエリ、名前、
  ファイルの見せ方と取り直しの間隔）。全体 1,746 件（スキップ 1）。

**§34.3 からの違い（理由）**

- **押す前に提供元のサムネイルを出さない**：§34.3-5 は「サムネイルと題名はサーバの `link_previews` が取ったもの」としたが、
  `link_previews` が返すのは画像の URL（`i.ytimg.com` など、提供元のサーバ）で、描けば押す前に提供元へ要求が行く。題名だけを使い、
  絵は端末が描く。
- **`referrerpolicy="strict-origin-when-cross-origin"`**（§34.3-5 のとおり。`no-referrer` にはしない）：YouTube は 2025 年から Referer の
  無い埋め込みを断る（エラー 153）。送るのは origin だけで、ページの道（`/p/<id>`）は送らない。ページ全体の `Referrer-Policy:
  no-referrer` は枠の要求だけ要素の属性で上書きされる。
- **`allow-popups-to-escape-sandbox`** を足した：「YouTube で見る」などで開いた新しいタブまで枠の制限を受けて動かないため。
- **押した後は自動で再生**（YouTube・Vimeo の `autoplay=1`、`allow="autoplay"`）：押す・再生の 2 回押しにしない。
- **Notion の報告**：許可した提供元の埋め込みは Taylis が見せるので `dropped` に数えない（設計に無かった。報告で U の判断をするため）。
- **Markdown のエディタとスマホの束には新しい `/` を足さない**：Markdown のエディタは行を手で書く逃げ道、スマホの束には
  アップロードの道が無い（橋を変えない）。
- **iOS の音声の行・Android の音声**：iOS はページの中で鳴らす行を新しく作り、Android はメッセージと同じく他のアプリで開く。

**テスト**

- 共通：`embed-providers.json` の 47 ケースを Desktop（`embeds.test.ts`）・iOS・Android・サーバ（`test_embed_providers.py`）が通し、
  `canvas_markdown.json` の `m223` の 11 ケースを 3 端末が通す。
- Desktop：`embeds.test.ts`（55：ケース・時間・origin・Mac のアプリの YouTube・生成した表・`tauri.conf.json` と Caddyfile の CSP）、
  `canvasMarkdown.test.ts`（`m223`）、`m223Blocks.test.tsx`（13：押すまで枠も絵も無い・押すと属性のそろった枠・提供元ごとの形と
  ほかはカードのまま・ファイルの種類ごとの描き方・ラベルと読めないファイル・作成中のプレビューを読み直す・リストの中はチップ・
  エディタの読み書きとゼロ幅空白・開いて閉じても保存しない・`/` の 4 項目と選ぶ箱・「埋め込み」の箱・貼ったファイル）、
  `mobileEditor.test.tsx`（同梱エディタの箱と `openLink`、`/` に「ファイル」などが無い）、`mobileEditorCsp.test.ts`（`frame-src` 無し）、
  `pageMarkdown.test.ts` の乱数の本文の部品にファイルの行と YouTube の URL を足した。
- サーバ：`test_embed_providers.py`（51：写し・ケース・2 つの CSP・Notion の報告）。
- 全体（main の M226 の上で、3 端末を合わせた木）：pytest 2,392（`-n auto` の負荷で時間の試験 `test_wiki_db_perf` が 1 つ落ち、
  単独では通る）、ruff・mypy、vitest 4,384（スキップ 2）、`tsc`・`vite build`・`build:mobile-editor`・`cargo check`、JUnit 1,746
  （スキップ 1）と `assembleDebug`、XCTest 1,755（スキップ 6）。

**残り**：実機での目視（Windows の Tauri で YouTube が枠で鳴るか、Mac のアプリで「ブラウザで開く」になるか、Google ドキュメントの
`/preview` がログインしていない人にどう見えるか）。Google のファイルが「リンクを知っている人」に公開されていないとき、枠の中は
Google のログインの案内（Google が枠を断る）になる：その下の「ブラウザで開く」から開く。文書のカードは本文のラベルでなく
ファイルの名前を出す（メッセージの部品のまま。Desktop / Web と Android はラベルを下に小さく、iOS は出さない）。

### 34.14 M225 の実装（iOS、2026-12-04）

§34.3-7 と §34.6 U7（§13.2 Q11 の見直し）のとおり。**サーバ・API・方言・移行の変更なし**：M120 からある `move`（`dry_run`・
`keep_access`）・`DELETE`・`restore`・`GET /wiki/trash`・`GET …/access`・版の `restore` / 名前 / 消去、管理者の
`DELETE /admin/wiki/pages/{id}`、M221 の問い合わせ（`filter.groups`・相対の日付・`q`・`aggregates`）とビューの `PUT`、M224 の
`…/info`・`…/activity` を使う。Android（§34.15）と規則と文言を合わせた（下の「設計からの違い」）。

**ページの ⋯**（`UI/WikiViews.swift` の `WikiPageDocument`。データベースの画面の ⋯ と、ドキュメントの一覧の木の行の長押しにも
「共有」「移動先…」「ゴミ箱に移す」）

| 項目 | 出す条件（サーバが決め、端末は隠すだけ） | したこと |
| --- | --- | --- |
| 履歴 | 読める人 | M122 の一覧と比較（前の版・現在の版・本文）に、「このバージョンに戻す」（編集。確かめてから。打った文字を先に保存し、鍵は 1 つで失敗のやり直しも同じ鍵、開いているページは戻した本文を読み直す）、「名前を付ける」（編集）、「本文を消去」（フル）。**ロックしたページ**では「戻す」を出さず、下の案内に「ロックを解除するまで、以前のバージョンには戻せません」（名前は付けられる、§33.4）。画面はキャンバスの `CanvasHistory.swift` のまま、ページなら wiki の口（`AppController+Wiki.swift`・`WikiHub.restoreRevision`） |
| ページ内を検索 | 閲覧のとき（編集中は出さない） | 読む画面の上の欄（`findBar`）。打つと一致に印（文字の背景）、今の一致のブロックに細い枠、「3 / 12」、↑↓ と return で前後（端で回る）、「完了」で閉じる。閉じたトグルの中も数え、移るときにトグルを開いてからスクロール |
| ページの情報 | 読める人 | `WikiPageInfoSheet`：文字数・単語数（端末で数える）、版・このページへのリンク・子ページ・閲覧（直近 30 日の人数と回数。**だれかは出さない**）、作成・最終更新、編集した人、「ページの記録」（50 件ずつ「さらに表示」、アイコンの変更は前後のアイコン、読めない親は「…」） |
| 共有 | 読める人。データベースの行には出さない（行はデータベースの権限、§4.2） | `WikiShareSheet`：**見るだけ**。全員・グループ・人の順、強い段階が先、名前順（Desktop の `sortedEntries`）。どこから来たか（「「題名」から」・「上位のページから」・「このページで共有」）、ゲストに札、「親ページの共有を受け継いでいます / 受け継いでいません」。「共有の設定（相手の追加・権限の変更・受け継ぎ）はパソコンのドキュメントで変えられます。」と「リンクをコピー」 |
| 移動先… | フル、ロックなし、行（データベースの中に残る）とテンプレート（最上位だけ）以外 | `WikiMoveToSheet`（Desktop の `MoveToDialog`）：検索の箱（題名と上のページの題名、NFKC・大小を区別しない、語のすべて）、候補は編集できるページ（データベース・テンプレート・自分と自分の下・今の親を除く）と上のページの道筋、最上位にないページには「最上位」（ゲストを除く）。選ぶとサーバの試し（`dry_run`）：見える人が変わらなければすぐ移動、変わる（またはフルの人がいなくなる）なら確認の画面（見られるようになる人・見られなくなる人と段階の前後、「移動先の共有に合わせる / 今の共有のまま移動する」。フルの人がいなくなるときは後者だけ）。置く場所は新しい親の子の最後、最上位はページの今の見出し（共有 / プライベート）の先頭（Desktop の `endOf`・`rootTarget`） |
| ゴミ箱に移す（行は「行をゴミ箱へ」） | ページ・データベースはフル、行は編集（`_rows_level`）。ロックしたページは出さない | 確かめてから（「「題名」と、その下のページがすべてゴミ箱に移ります。30 日間は元に戻せます。」、行は「行をゴミ箱に移しますか？」）。打った文字を先に保存し、ページと手元の木の下のページを木・お気に入り・最近からすぐ外し、変更のフィードを読む。行ならデータベースが読み直す。開いていた画面は戻る |

**ゴミ箱**（`WikiTrashSheet`）：ドキュメントの一覧のいちばん下の「ゴミ箱」。`GET /wiki/trash`（自分がフルを持つページ、行は編集）、
アイコン・題名・削除の時刻、「戻す」（下のページも一緒。戻したページを開く）。管理者には横のスワイプと長押しに「完全に削除」
（確かめてから、監査ログに残る、Desktop と同じく管理者だけ）。

**アイコン**（`WikiIconPickerRow`）：新しいページと「題名とアイコンを変更…」のアイコンを、打つ欄から絵文字のピッカー（標準・カスタム
絵文字 `:name:`・パック）と「外す」にした。

**データベース**（`UI/WikiDbQueryViews.swift`、規則は `Sync/WikiDbQuery.swift`）

- ビューの棒の下に 🔍「このビューを検索」（止まって 250 ms で `q`、200 字まで）と「絞り込み・並べ替え」のボタン（変えた条件の数）。
  ビューを変えると検索も絞り込みも消える（Desktop の 🔍 と同じ）。
- 「絞り込み・並べ替え」のシート：保存したビューの絞り込みと並べ替えから始め、条件（プロパティ・演算子・値）と 1 段のグループ
  （「すべてに当てはまる / どれかに当てはまる」）、全部で 20 個、グループは 10 個まで。値は型ごと（文字・数・オン / オフ・選択肢・人
  （「自分」が先）・関係の行（`…/candidates` を検索）・日付（「日付を指定」・今日〜来年・「過去 n 日」「今後 n 日」、期間は両端））。
  並べ替えは 5 つまで（関係を除く）。「適用」で読み直し、「ビューの設定に戻す」。保存したビューの読めない行の条件
  （`restricted:<n>`）は「アクセスできないページ」と出してそのまま送る。値の入っていない条件と空のグループは送らない
  （Desktop の `readyFilter`）。
- 変えている間は棒の下に「この画面だけの絞り込み・並べ替えです（保存されません）」と「元に戻す」、**編集以上でロックしていない
  データベース**には「ビューを保存」（Android と同じ）：その時点の `GET /wiki/databases/{id}` を鍵のまま読み（`wikiDatabaseJSON`、
  snake の変換をしない）、そのビューの JSON から `id` を外して `filter` と `sort` だけを下書きのもの（値の入った条件）に入れ替え、
  `PUT …/views/{id}`（`DbQueryRules.savedView`）。端末が知らない鍵（列の幅・`calcs`・ギャラリーの設定・後の版の鍵）は送り直すので
  変わらない。答えのデータベースを入れ、下書きを消して読み直す。断られたら（ロック 409 など）エラーの表の文言。
- **表のビュー**には、ビューの集計（パソコンで設定した `calcs` の答えの `aggregates`、読むだけ）を件数の下に 1 行ずつ「点数：合計 112.8」。
  ボード・リスト・ギャラリー・カレンダーには出さない（Desktop・Android と同じ）。値の形は Desktop の `aggregateText`（円・%・整数、割合、
  日付、「n 日」）。
- **本文のデータベースの埋め込み**（M222 の後、§34.12.4）：`#view=<id>` のある埋め込みは `GET /wiki/databases/{id}?view=<id>` で読み
  （ページだけのビューが `views` の最後に来る）、行もそのビューの `view_id` で問い合わせる（`CanvasEmbedView.fetch`、`WikiDbApi` に
  `wikiDatabase(id:view:)`）。以前はデータベースの最初のビューの名前と行が出ていた。ビューが消えていれば今までどおり最初のビュー。

**設計からの違い・決めたこと（理由）**

- **「ビューを保存」をスマホにも出した**（Android §34.15 と同じ）：§34.3-7 は「保存しない」だったが、その場の絞り込み・並べ替えを
  保存することだけは編集の人に許す。ほかの鍵は送り直すのでスマホが知らない設定は変わらない。ビューの作成・削除・名前・種類・列・
  まとめる・集計の選択はパソコンのまま（§34.1 G・§13.2 Q11）。
- **文言は Desktop / Web と Android に合わせた**：「ゴミ箱に移す」（iOS のキャンバス・Desktop の `canvas.moveToTrash` と同じ。「ゴミ箱へ
  移動」ではない）、行は「行をゴミ箱へ」（Desktop の `docs.db.trashRow`）、「移動先…」「ページの情報」「共有」「完全に削除」、移動の確認の文、
  段階の名前（閲覧・編集・フルアクセス・なし）、集計の「点数：合計 112.8」、共有の「このページで共有」。
- **`tz`**：保存したビューだけの問い合わせは今までどおり送らない（M147 からの形のテストを保つ。相対の日付はサーバの既定の
  Asia/Tokyo の今日）。その場の絞り込み・並べ替え・検索のある問い合わせとまとめるビューは端末の時間帯を送る。
- **ページ内の検索の範囲**：読む画面の文字（メンションは名前、コードブロックの中も）を数え、数式・埋め込み・目次・区切り線は数えない。
  印は太字・斜体・取り消し線を含む文字の部分に付け、リンクの文字・行内のコード・マーカー（`==…==`）・コードブロックの中は印を付けず
  ブロックの枠だけ。Desktop（§29.3）と違い**閉じたトグルの中も数えて開く**（スマホでは開いて探す手間が大きい）。
- **文字数・単語数**は同じ「読む画面の文字」から（空白と改行を除く書記素、単語はシステムの区切り：日本語は辞書）。Desktop の
  `readingText` と、表の区切り・画像の代替テキストなどで少し違うことがある。
- **集計はグループごとには出さない**：カードの一覧ではグループの見出しが込み合う。表の全体の値は出す。
- データベースの画面の「ページの情報」は本文が無いので文字数・単語数が 0。
- Android との違い（残す）：アイコンは「題名とアイコンを変更…」のシートの中（Android は ⋯ に「アイコンを付ける / 変える / 外す」）、
  移動・共有・ゴミ箱は木の行の長押しにも出す、ページ内の検索はコードブロックの中も数える（印は付けない）。

**テスト**：XCTest `WikiManageTests`（21：権限とロック・移動先の候補と置く場所・最上位・確認の要否と増減・移動の JSON・共有の並びと
出どころ、ハブ（ゴミ箱と木・お気に入り・最近、ロックと段階で断られる、行とデータベースの読み直し、完全に削除、試しから移動・
フルの人がいなくなる移動、版の復元の鍵とロック・名前と消去、共有・情報・記録）、読む画面の文字と一致・前後・数え方・記録の文、
API の形と呼び先、行に共有を出さない）、`WikiDbQueryTests`（17：型ごとの演算子・新しい条件・演算子を変えたときの値・送る条件・上限・
日付・問い合わせの JSON（M221 の形）・保存したビューの読み戻し・「ビューを保存」の本文がほかの鍵を残す・集計の文字、開いたデータベース
（保存したビューのまま・その場の変更と「元に戻す」・検索とビューの切り替え・集計とオフラインの写し・編集の人の保存と閲覧の人 /
ロックでは出ない）、埋め込みのページだけのビュー 3）。`FakeWikiApi` と `FakeWikiDbApi` に M225 の口。XCTest 全体 1,788（スキップ 6、M222・M226・Android の M225 の後の main に載せて）。
シミュレータの使い捨てのスナップショット（移動先・移動の確認（ダーク）・共有・ゴミ箱・ページの情報・ページ内の検索の印と枠・
絞り込みのシート・検索の棒と集計（ダーク）・アイコンの行）で見た。ログインしたアプリを使い捨てのサーバにつないだ確認はしていない。

**残り**：グループごとの集計、ページ内の検索でリンク・コード・マーカーの中の印。「ビューを保存」の画面での確認（単体テストだけ）。

### 34.15 M225 の実装（Android、2026-12-04）

§34.3-7 と U7（§34.6：移動・ゴミ箱はスマホでも、見える人が変わる移動は確かめてから。共有は見るだけ）のとおり。**サーバ・API・束の変更なし**
（M157・M221・M224 の API をそのまま使う）。方言・移行なし。文言は Desktop と同じ（`strings_docs_manage.xml`、ja / en / zh-Hans）。

**ページの ⋯**（`ui/DocPage.kt` の `PageMenu`。出すかどうかは `sync/WikiManage.kt` の純粋な関数）

| 項目 | 出る条件 | したこと |
| --- | --- | --- |
| 「アイコンを付ける / 変える」「アイコンを外す」 | 編集以上、ロックなし（§33.4） | 絵文字のシート（メッセージの反応と同じ `EmojiPickerSheet`。カスタム絵文字は `:name:`）で選び、`PATCH /wiki/pages/{id} {icon}`（外すのは `null`）。答えを木と開いているページにすぐ入れる |
| 「ページ内を検索」 | 閲覧のとき（編集中は出さない） | 下の「ページ内の検索」 |
| 「履歴…」 | ページを読めるとき | 下の「版の履歴」 |
| 「ページの情報」 | 同上 | 下の「ページの情報」 |
| 「共有」 | 同上（データベースの行には出さない。行はデータベースの権限） | 下の「共有を見る」 |
| 「移動先…」 | フルアクセス、ロックなし、行でもテンプレートでもない | 下の「移動」 |
| 「ゴミ箱に移す」（行は「行をゴミ箱へ」） | ページはフルアクセス、行は編集以上。ロックしたページ・行には出さない | 確かめのダイアログ（「「〇〇」と、その下のページがすべてゴミ箱に移ります。30 日間は元に戻せます。」）→ 打った文字を先に保存して `DELETE /wiki/pages/{id}`。木・お気に入り・最近から部分木ごとすぐ外し（`WikiHub.removeLocal`、フィードが後で同じことを言う）、画面を閉じる（`DocPagePane` の `onClose`。データベースの横に開いた行は横の欄を閉じる）。行ならデータベースを読み直す |

**版の履歴**（`ui/CanvasHistory.kt`）：キャンバスの履歴の画面を `HistorySource`（Desktop の `HistorySource` と同じ形）で
一般にし、ページは `GET /wiki/pages/{id}/revisions`（の答えを `PageRevisionMeta.toCanvas()` でキャンバスの形に）を読む。一覧（だれ・いつ・
種類・+/− 行・名前、「現在のバージョン」）、前の版 / 現在との差分、本文、名前を付ける、本文の消去。版の種類に `props`（「プロパティ」）・
`import`（「取り込み」）の言葉を足した。権限は `HistoryRights`：**戻す**のは編集以上でロックなし（確かめのダイアログ → 打った文字を
先に保存し、同じキーで `POST …/revisions/{rev}/restore`。新しい版として保存し、木と保存の流れに新しい版を渡す）、名前は編集以上（ロック中も
可、§33.4）、本文の消去はフルアクセス。ロック中は「ロック中のページは前の版に戻せません（ロックを解除すると戻せます）」と出す。
**Android は今まで版の履歴そのものが無かった**（§34.1 G）。

**ゴミ箱**（`ui/DocManage.kt` の `DocsTrashDialog`）：ドキュメントの一覧の木の下に「ゴミ箱」（Desktop のサイドバーと同じ場所）。
全画面のシートに `GET /wiki/trash`（自分がフルアクセスを持つ根。行は編集）を新しい順、各行に「削除：〇分前」と「戻す」
（`POST …/restore`。戻したページを開き、フィードを読む）。**管理者だけ**「完全に削除」（確かめ →
`DELETE /admin/wiki/pages/{id}`、監査に残る）。Desktop と同じく、完全に消すのは管理者の操作のまま。

**移動**（`MoveFlow`）：「移動先」の検索の箱（Desktop の `moveTargets` / `endOf` の移植 `WikiManage.targets` / `endOf`）。候補は自分が
編集できるページ（データベース・テンプレート・自分と自分の下・今の親を除く）で、題名と上のページの題名の語のすべてで絞り（NFKC・
大文字小文字を無視）、題名で当たるもの → 浅いもの → 題名の順。各候補に上のページの道筋。「最上位」はゲストでなく、今が最上位でなく、
検索していないときだけ（置き場所は共有 / プライベートのその節の先頭）。選ぶとまず **dry run**（`dry_run: true`）、だれの段階も変わらず
`manager_lost` でもなければそのまま移動（Desktop のドロップと同じ）。変わるときは確かめのダイアログ：「見られるようになる人」「見られ
なくなる人」（相手・前 → 後の段階）、「移動先の共有に合わせる」（ふつう）/「今の共有のまま移動する」（`keep_access`）。`manager_lost`
なら前者を選べず警告を出す。移した後は答えのページを木に入れ（`WikiHub.noteMoved`）、フィードを読み、開いているページのパンくずの
ために読み直す。

**共有を見る**（`ShareViewDialog`）：`GET /wiki/pages/{id}/access` を、Desktop の共有の画面と同じ並び（全員 → グループ → 人、強い段階が先、
名前順）で。各行に相手（全員・グループの印、人はアバター、ゲストの札）、どこから来たか（「「研究室」から」・読めない祖先は「上位の
ページから」・このページ自身のものは「このページで共有」）、段階。上に自分の段階と受け継いでいるか、いちばん上に「共有の設定はパソコン
（デスクトップ版・Web 版）で変えられます。スマホでは見るだけです。」。変える操作は出さない（U7）。

**ページの情報**（`PageInfoDialog`、M224 の残り）：文字数・単語数（見えている本文を端末で数える：`PageInfoText.readingText` がメンションを
名前に、タスクの印・箱・囲みの行・`[[toc]]`・`==`・Markdown の記号を除く。文字は書記素で空白を除き、単語は `BreakIterator` の語で
文字か数字を含むもの。日本語は端末の辞書で区切る）、`GET …/info` の版・リンク・子ページ・直近 30 日の閲覧「N 人・M 回」（誰が読んだかは
出さない）、作成・最終更新、編集した人（版の数と最後）、`GET …/activity` の「ページの記録」（Desktop の文言、50 件ずつ「さらに表示」、
アイコンの変更は前後のアイコン、読めない場所は「…」）。

**ページ内の検索**（`ui/PageFind.kt`）：⋯ から、ページのバーの下に検索の欄・「n / m」（0 件は赤）・∧ ∨・×。読む画面が描いた文字（リンクは
題名、メンションは名前）で、大文字・小文字を無視し、重ならずに数える。段落の行・見出し・リストの項目・チェックリスト・表のマス・
トグルの題名をそれぞれ別に探し、またいでは当たらない（§29.3 と同じ）。印は描いた文字に重ねる背景の span（すべて黄、今の一致は橙）で、
本文は変えない。∧ ∨・キーボードの検索キーで前後へ（端で回る）、今の一致のブロックまでスクロールする。ページが変わっても今の位置のまま
（無くなれば最後の一致）。編集を開くと閉じる。

**データベースのその場の絞り込み・並べ替え・検索**（`ui/DocDbQuery.kt`、規則は `sync/WikiDbQuery.kt`）：ビューのチップの下に 🔍・
「絞り込み n」・「並べ替え n」。

- 🔍：欄が開き、打つのが 250 ms 止まったら `q`（200 字）で問い合わせ直す。× で消して閉じる。保存しない。
- 「絞り込み」：全画面のシートで M221 の形（平らな条件と 1 段のグループ、合わせて 20 個まで、グループは 10 個まで）。条件はプロパティ・
  演算子（型ごとにサーバと同じ表）・値（テキスト・数は打つのが 400 ms 止まってから、選択肢・人（「自分」を含む）・チェック・関係（読める
  行を候補の API で探す。読めない行の印 `restricted:<n>` は「アクセスできないページ」のまま送り返す）・日付）。日付は「日付を指定」と
  今日〜来年・「過去 n 日」「今後 n 日」（日数 1〜365）、「期間」は両端それぞれ。新しい条件は Desktop と同じ最初の値（日付は「今日」、
  人は「自分」）。「グループを追加」は「どれかに当てはまる」で条件 1 つ。2 つ以上のときに「すべてに当てはまる / どれかに当てはまる」。
- 「並べ替え」：5 つまで、プロパティと昇順 / 降順。
- 変えるたびに問い合わせ直す。`filter` / `sort` は**ビューの保存したものと違うときだけ**送り（変えていなければ今までどおり `view_id`
  だけ）、条件を全部外したときは「絞り込みなし」（空の `conditions`）を送る（省くとビューのものになるため）。値の無い条件・条件の無い
  グループは送らない。カレンダーのビューも同じで、`tz` も送るようにした（相対の日付の「今日」をこの端末の日に）。
- 変えている間は「元に戻す」と「この端末だけの絞り込み・並べ替えです（保存されていません）」。**編集以上でロックしていないデータベース**
  には「ビューを保存」：その時点の `GET /wiki/databases/{id}` のビューの JSON（`id` だけ外す）に絞り込みと並べ替えだけを入れて
  `PUT …/views/{id}`。端末が知らない鍵（列の幅・`calcs`・ギャラリーの設定など）を落とさないため。ビューのチップを変えると絞り込みと
  検索は消える（Desktop のタブと同じ）。オフライン用に覚えるのは保存したビューの答えだけ。
- **集計**：表のビューは件数の下に、ビューが保存した `calcs` の答え（`aggregates`）を「得点：合計 112.8」のように出す（読むだけ。どの集計に
  するかはパソコン）。値の書き方は Desktop の `aggregateText`（割合・円・整数・日付・日数・「—」）。ボード・リスト・ギャラリー・カレンダーには
  出さない（Desktop と同じ）。
- 古い保存したビューもそのまま開ける：`DbFilterGroup` に `groups`、`DbView` に `calcs`、`DbRowQueryOut` に `aggregates` を足した
  （無ければ空）。

**埋め込みのページだけのビュー**（M222 の残り、§34.12.4）：本文の埋め込み `![題名](page:<データベース>#view=<id>)` は
`GET /wiki/databases/{id}?view=<id>` で読む（`WikiDbApi.wikiDatabase(databaseId, view)`、`EmbedCache.load`）。ページだけのビュー
（Notion のリンクされたビュー）はデータベースの `views` の最後に来るので、その名前と、その `view_id` の行（そのビューの絞り込み・
並べ替え）を出す。今までは `?view=` が無く、データベースの最初のビューの名前と行を出していた。`#view=` の無い埋め込み・消えた
ビューは今までどおり最初のビュー。データベースのページ（タブ）は `?view=` を付けない（ページだけのビューは出ない）。

**§34.3 からの違い・決めたこと**

- 「ビューを保存」をスマホにも出した（§34.1 G の「スキーマ・ビューの変更はパソコン」のうち、その場の絞り込み・並べ替えを保存することだけ）。
  保存はビューの JSON の他の鍵をそのまま送り直すので、スマホが知らない設定は変わらない。ビューの作成・削除・名前・種類・列・まとめる・
  集計の選択はパソコンのまま。
- ページ内の検索は**閉じたトグルの中も探し**、今の一致がトグルの中なら開く（Desktop は閉じたトグルの中を探さない。スマホでは開閉の
  状態が画面の中にあり、開いてから探す手間を省く）。コードブロック・画像のキャプション・データベースの行のマスは探さない。
- 移動の候補は木の題名と道筋を NFKC で比べる（Desktop は小文字にするだけ）。
- 行のページには「共有」を出さない（行はデータベースの権限で、自前の共有を持たない、§4.2）。行のゴミ箱は Desktop と同じく編集以上。

**テスト**（JUnit）：`WikiManageTest`（12：履歴・ゴミ箱・移動・アイコン・完全に削除の権限とロック、移動の候補（自分の部分木・今の親・閲覧・
データベース・テンプレートを除く、道筋）と語のすべて・順、「最上位」の条件、置き場所（親の最後・節の先頭）、移動の本文、dry run の答え
からの判断（変わらない → すぐ、得る / 失う、`manager_lost`）、共有の並び、木から部分木ごと外す・移動の答え、版・移動・共有・情報・記録の
JSON）、`PageFindTest`（8：一致（大文字小文字・重ならない・日本語・空）、描く単位の順とトグル・コードを除く、n 番目の場所・回る・
変わった後、印の span、トークンの同一性で今の一致を選ぶ、読む文字（メンション・印・囲み・目次・`==`・コード）、文字数と単語数、記録の文）、
`WikiDbQueryTest`（11：ビューからの下書きと M221 のビューの読み取り、新しい条件と演算子の値、送れる条件、M221 の JSON（値の無い条件・
空のグループ・`groups` を省く）、20 個と 10 グループ、ビューと違うときだけ送る（なし・並べ替えだけ・`q` の切り詰め・本文）、
「ビューを保存」の本文が他の鍵を残す、集計の文字、セッション（下書きで問い合わせ直す・検索・元に戻す・ビューを変えると消える・
カレンダーの `tz`）、保存で下書きが消える）、`WikiEmbedsTest` に 1（ページだけのビューの埋め込みは `?view=` で読みその id で行を
問い合わせる、`#view=` の無いもの・消えたビューは最初のビュー）。JUnit 全体 1,768（スキップ 1）、lint と assembleDebug も通る
（M222・M226 の後の main に載せて）。

**エミュレータ**（ChikuwaChat_Pixel_9、使い捨てのサーバ（compose プロジェクト `m225a` の PostgreSQL と手元の uvicorn）、管理者の
android1）：一覧の「ゴミ箱」→「戻す」で開く・⋯「ゴミ箱に移す」の確かめ → 閉じて一覧へ、「ページ内を検索」（「gpu」で 1 / 4、∨ で 4 / 4 に
なり閉じたトグルが開く）、「履歴…」（3 版、差分、「このバージョンに戻す」の確かめ → 新しい版、本文が戻る）、「ページの情報」（文字数・
単語数・版 4・閲覧「2 人・3 回」・編集した人・記録「前の版に戻した」）、「共有」（「「研究室」から」と段階、パソコンの案内）、
「移動先…」（候補と道筋・「最上位」、名前で共有した人のいるページへの移動で「見られるようになる人」の確かめ → 移動）、
「アイコンを付ける」（絵文字のシート → 題名とバーに出る）、データベース（表の下に「得点：合計 16」、「絞り込み」で段階 = 未着手 →
「絞り込み 1」・2 行・「合計 11」・「元に戻す」と「ビューを保存」→ 保存したビューの JSON に絞り込みが入り `calcs` も残る、🔍 で「GPT」
→ 1 行・「合計 3」）。
直したこと：データベースの棒と集計の行がセッションの変化で描き直されなかった（引数が同じで Compose が飛ばした。`session.version`
を読む）、「ビューを保存」が横に流れて画面の外にあった（下書きの行に分けた）、🔍 の欄にすぐ打てなかった（開いたらキーボード）。
埋め込みのページだけのビューは単体テストだけ（使い捨てのサーバは M222 の前の版だったため）。

### 34.16 M229 の実装（ロールアップ・一意の ID・ファイル・ステータス：サーバ・Desktop / Web、2026-12-04）

§34.3-10 のとおり。U1〜U9 に関わる所は無い（§34.6 はすべて推奨どおり）。**移行なし**（スキーマの JSON と行の `props`）、方言なし、
新しいエラーコードなし（422 `wiki_invalid_property_value`・400 `wiki_invalid_view` のまま）、新しいイベントなし（`wiki.rows.changed`）。
スマホは変えていない（マスを出すのは後の作業。§34.16.3 の形を使う）。

#### 34.16.1 型ごとの形（すべて `/api/v1`）

| 型 | スキーマ（`wiki_databases.schema` の 1 つ） | `PropertyOut` に足したもの | 値（`RowOut`） | 書く（`PATCH /wiki/rows/{id}/props`） |
| --- | --- | --- | --- | --- |
| ステータス | `{"type": "select", "status": true, "options": [{"id", "name", "color", "group"}]}` | `status: true`、`options[].group`（`todo`・`doing`・`done`。ふつうのセレクトは `null`） | `props[id]` = 選択肢の id（今までどおり） | 選択肢の id、またはグループの鍵（`"done"` → そのグループの最初の選択肢。無ければ 422） |
| 一意の ID | `{"type": "unique_id", "unique_id": {"prefix": "EQ", "next": 13}}` | `unique_id: {prefix, next}` | `props[id]` = 番号（数）。表示は「接頭辞-番号」（接頭辞が空なら番号だけ） | 書けない（422） |
| ファイル | `{"type": "files"}` | — | `props[id]` = 添付の id の配列。`computed[id]` = `FileRef[]`（`{id, filename, content_type, size_bytes, width, height, has_thumbnail}`、まだある添付だけ、マスの順） | 添付の id の配列（行のページの添付か、自分の添付前のアップロード。ほかは 422）。`null` で空 |
| ロールアップ | `{"type": "rollup", "rollup": {"relation_prop_id", "target_prop_id", "fn"}}` | `rollup: {relation_prop_id, target_prop_id, fn, result, target_type, number_format}` | `computed[id]` = `RollupValue {value, partial}`（`props` には無い） | 書けない（422） |

- `RollupOut.fn`：M221 の集計（`count_all`・`count_values`・`count_empty`・`count_not_empty`・`count_unique`・`percent_*`・`sum`・
  `average`・`median`・`min`・`max`・`range`・`earliest`・`latest`・`date_range`・`checked`・`unchecked`・`percent_checked`）と
  `show_original`・`show_unique`。`result`（`fn` から決まる）：`number`・`percent`（0〜1）・`date`（保存した形の日付か時刻の文字）・
  `days`（日数）・`list`（文字の配列）。`target_type` と `number_format`（数の和・平均・中央値・最小・最大・範囲のときの先の書式）は
  **読む人が関係先を読めて、設定がまだ合うときだけ**（ほかは `null`。マスも空）。
- **スキーマの変更**（`PATCH /wiki/databases/{id}/schema`。権限は §22.2 のまま：足す・設定を変えるのは編集、型の変更と削除はフル）：
  - `add`：`status`（`type: "select"` と）、`rollup`（`type: "rollup"` では必須）、`unique_id: {prefix}`（10 字まで・空白なし・前後の
    `-` は外す）。選択肢なしのステータスは「未着手・進行中・完了」を 1 つずつ。一意の ID は今の行（ゴミ箱も、テンプレートは除く）に
    作った順（作成日時・id）で 1 から振る。
  - `update`：`status: true / false`（セレクト ↔ ステータス。値は変わらないので編集でよい。外すと、そのプロパティの「グループが」の
    条件とグループでのまとめが外れる）、`rollup`（読み方（数・日付・文字）が変わればそのプロパティの絞り込みと合わない集計を外す）、
    `unique_id.prefix`（全行の `props_text` を書き直す）。選択肢の `group` を省くと**知っている選択肢は今のグループのまま、新しい選択肢は
    `todo`**（古い Desktop がステータスの選択肢を直してもグループは消えない）。選択肢はいつもグループの順（未着手 → 進行中 → 完了、
    グループの中は送った順）。
  - `retype`：`status`・`rollup`・`unique_id` を同じく受ける。ほかの型 → 一意の ID は番号を振り直す（前の値は 30 日の
    `wiki_props_legacy`）。一意の ID → 数は番号のまま、→ テキストは「EQ-12」。ファイル → ほかの型は id を 30 日残す（戻せる）。
- **一意の ID の番号**：行を作るとき（`POST …/rows`・テンプレートから・複製）にデータベースの `wiki_databases` の行を **FOR UPDATE** で
  ロックして `next` を取り、`next + 1` を書く（行のテンプレートには付けない）。同時に作っても同じ番号にならず、ゴミ箱に入れた行・
  完全に消した行の番号も二度と使わない。この `next` の更新では `schema_version` を上げない（端末がスキーマを読み直さない）。
  `q` と全体の検索は `props_text` の「EQ-12」で当たる。
- **ファイルのマス**：書くときに自分の添付前のアップロードを行のページに付ける（本文の画像と同じ `bind_to_page_in_tx`。1 ページ
  200 まで）。テンプレートから作る行と複製は、マスのファイルも写しを作る（本文のファイルと同じ。いっしょに送った自分のアップロード
  はそのまま）。ハウスキーピング（`release_unreferenced_files`）は本文・版・カバーに加えて、**行の `props`・版の `props`・
  `wiki_props_legacy` に id がある添付を消さない**。ギャラリーの絵：ビューの `cover: "files"` と `cover_prop_id`（`RowQuery` にも
  `cover_prop_id`）。
- **ロールアップの計算**（`databases._roll`・`dbschema.roller`）：
  - 読むたび（問い合わせ・行・CSV）にサーバが計算し、保存しない（§34.2）。
  - 行は**データベースの権限で読む**（行に自分の権限は無い、§4）。関係先のデータベースを読めない人には値を出さない（`computed` に
    入れない。`PropertyOut.rollup.target_type` も `null`。並べ替え・絞り込み・集計でも空）。読めるなら、つながった行のうち生きた行
    （ゴミ箱・テンプレートを除く）だけで計算する。つながりが関係先の外の生きた行（読めないかもしれない行）に向いていれば
    `partial: true`（数には入れず、何件かも出さない）。今の権限の形では関係先を読めればつながりはすべて読めるので、`partial` は
    行ごとの権限ができたときのための印（端末は 🔒 を添える）。
  - `count_all` は読めるつながった行の数、ほかは M221 の集計を先のプロパティの値に（チェックの空はオフ）。`show_original` は値を
    文字にして並べる（マルチ・人は 1 つずつ、時刻は要求の `tz` で「YYYY-MM-DD HH:MM」）、`show_unique` は同じ文字を 1 回。
  - 先にできないもの：関係・ロールアップ（1 段だけ）・ファイル。先のプロパティを消す・型を変えて関数が合わなくなると空になる
    （設定は残る）。
  - 並べ替え・絞り込み・集計は読み方で：`number`・`percent`・`days` は数、`date` は日付（相対の日付も）、`list` は「, 」でつないだ
    文字。問い合わせが並べ替え・絞り込み・集計に使うロールアップだけを全行で先に計算し、ほかは返す行（100）だけ。300 行を超えると
    関係のつながりを 1 回で（マスごとの配列で）、関係先の行も 1 回で全部読む。検索 `q` にはロールアップの値は入らない。
- **ステータス**：絞り込み `group_is` / `group_is_not`（値は `todo`・`doing`・`done`）。まとめ `group_by.status_group: true` で、
  グループの鍵が `todo`・`doing`・`done`・`""`（なし）。ボードのカードを別のグループの列へ動かすと、そのグループの選択肢なら
  そのまま、違えばグループの最初の選択肢（Desktop が選ぶ。サーバもグループの鍵を受ける）。並べ替えは選択肢の順（＝グループの順）。

#### 34.16.2 古い端末（コードを読んで確かめた）

- **iOS**（`Api/WikiDbModels.swift`）：`DbProperty.type` は文字で、知らない型の `WikiDb.text` は `props` の文字（無ければ空）、
  `WikiDatabaseViews.swift` の値の表示は `default` で文字か「空」、編集のシートは「この値は自動で決まります」、`isEditable` に無い型は
  読むだけ。`DbProperty`・`DbRow` は自前の `init(from:)` で知っている鍵だけ読む（`status`・`rollup`・`unique_id`・`computed` は無視）、
  `DbOption` は合成の Codable で `group` を無視。
- **Android**（`api/WikiDbModels.kt`・`sync/WikiDb.kt`・`ui/DocDatabase.kt`）：`type` は文字、`cellText` の `else -> ""`、`EDITABLE`
  に無い型は読むだけ、`PropertyLine` の `else` は文字か空、編集は `else -> close()`。JSON は `ignoreUnknownKeys`。
- つまり古いスマホでは、一意の ID（`props` の数）・ファイル（id の配列）・ロールアップ（`props` に無い）は**空の読むだけのマス**に
  見え、落ちない。ステータスは**セレクトのまま**出して選べる（グループは見えない）。
- **グループでまとめたボード**：古いスマホは列の見出しを選択肢として探すので「なし」が 3 つに見える（数は正しい）。カードを動かすと
  グループの鍵を送るが、サーバがそのグループの最初の選択肢にするので**動かせる**。
- **ファイルの絵のギャラリー**：古いスマホは `covers: true` だけを送り、サーバが保存したビューの `cover_prop_id` を使うので絵が出る。
- **絞り込みの `group_is`**：Android（1.0.48 まで）も `op` を文字で読む。iOS はビューの絞り込みを読まない。
- 前の Desktop（Tauri の古い版）：知らない型のマスは空、編集は「自動で決まります」。

#### 34.16.3 スマホ（後の作業）が使う形

- **型の判定**：`PropertyOut.type` が `rollup`・`unique_id`・`files`。ステータスは `type == "select" && status == true`。
- **ステータス**：`options[].group` でグループ（見出しは「未着手・進行中・完了」）。選ぶのは今までのセレクトと同じ。ボードの
  `view.group_by.status_group == true` なら、`RowGroup.key` が `todo`・`doing`・`done`・`""`。カードを動かすときは、そのグループの
  選択肢ならそのまま、違えば最初の選択肢（または鍵をそのまま送ってもよい）。
- **一意の ID**：`row.props[id]`（数）と `PropertyOut.unique_id.prefix` で「EQ-12」。読むだけ。
- **ファイル**：`row.computed[id]` の `[{id, filename, content_type, size_bytes, width, height, has_thumbnail}]` をチップに。押すと
  `GET /attachments/{id}/content`（画像は `…/thumbnail`）。足すのは `POST /attachments` の後、`PATCH …/props {set: {id: [今の id…,
  新しい id]}}`、外すのは配列から抜く（空は `null`）。
- **ロールアップ**：`row.computed[id]` の `{value, partial}` を `PropertyOut.rollup.result` で出す：`number`（`number_format` が
  あればその書式）・`percent`（× 100 の %）・`date`（日付）・`days`（「n 日」）・`list`（文字の配列をチップか「, 」で）。`partial` なら
  🔒（数は言わない）。`computed` に無ければ空（関係先を読めない）。読むだけ。

#### 34.16.4 Notion の同期

NOTION_SYNC.md §4.4・§4.10：ステータスはグループ付きのステータス、ID は Notion の番号のまま（次の番号は最大 + 1 で下げない）、
ファイルは行のページの添付にしてマスへ（外のリンクは本文の末尾のまま）、ロールアップは関係が同期する関係で先と関数が使えれば
ロールアップ（ほかは値のまま数える）。前の回に値で作った列は、Taylis で型を変えていなければ同じプロパティのまま新しい型にし、
そのプロパティにかかるビューの絞り込みなどを外す。変換の版を `3` にしたので、M229 の後の最初の回はすべてを 1 回読み直す。
§34.8 の `dropped` からステータス・ID・ファイル・ロールアップになったロールアップは消える（§34.3-10 の「対応すれば落とさない」）。

#### 34.16.5 Desktop / Web

- `ui/wikiDb.ts`：`READ_ONLY_TYPES`・`NEW_TYPES`（「ステータス」を含む種類の並び）・`kindOf`・`familyOf`・`opsOf`・`calcsOf`・
  `takesCalcOf`、`STATUS_GROUPS`・`isStatus`・`statusGroupOf`・`groupFirstOption`、`uniqueIdText`・`rollupOf`・`filesOf`・
  `rollupFnsFor`・`rollupText`。`cellValue`・`cellText`・`boardValue`・`groupValue`・`viewBody`・`viewDiffers`（`status_group`・
  `cover_prop_id`）・`aggregateText`（ロールアップの書式）・`sortable`（ファイルは並べ替えない）。
- `ui/DbCells.tsx`：マス（一意の ID「EQ-12」、ファイルのチップ（押すとダウンロード）、ロールアップ（数は右寄せ、文字の配列は
  チップ、`partial` に 🔒）、ステータスの選択肢にグループの印（空の輪・半分・満ちた輪））、`FilesEditor`（ファイルを追加・外す）、
  選択肢の候補をグループの見出しで分ける、`PropertyDialog`（種類に「ステータス」「ファイル」「ロールアップ」「ID」。ステータスは
  グループごとの選択肢と「◯◯に追加」、ロールアップはリレーション・関係先のプロパティ（関係先を読んで、関係・ロールアップ・
  ファイルは出さない）・計算、ID は接頭辞と次の番号。セレクト ↔ ステータスは型の変更でなく `update`）。
- `ui/DbQuery.tsx`：演算子と値をプロパティの読み方で（「グループが」は 3 つのグループ、ID とロールアップの数は数の欄、日付の
  ロールアップは相対の日付も）、集計の選択も読み方で。
- `ui/DbViews.tsx`：グループの名前と札（ステータスのグループ）、「レイアウト」の「グループでまとめる（未着手・進行中・完了）」、
  ギャラリーの「カードの画像」に「◯◯ の最初の画像」。`ui/DatabaseView.tsx`・`ui/RowProperties.tsx`：読むだけの型、問い合わせの
  `cover_prop_id`、見出しのアイコン（Σ・指紋・クリップ・点線の輪）。
- 文言（ja / en / zh-Hans）：`docs.db.type.{rollup,unique_id,files,status}`・`docs.db.status.*`・`docs.db.op.group_is(_not)`・
  `docs.db.groupByStatusGroup`・`docs.db.addOptionIn`・`docs.db.cover.files`・`docs.db.addFile`・`docs.db.uploading`・
  `docs.db.noFiles`・`docs.db.downloadFile`・`docs.db.removeFile`・`docs.db.rollup*`・`docs.db.rollupFnName.*`・`docs.db.unique*`。

#### 34.16.6 設計からの違い・足したもの（理由）

- **ステータスの印をプロパティの `status: true` にも置いた**（§34.3-10 は選択肢の `group` だけ）：選択肢の無いステータス、
  「グループが」とグループのまとめの検査、種類の表示に要る。型は `select` のままなので古いスマホでもセレクトとして使える。
- **`RowOut.computed` にファイルの `FileRef[]` も入れた**：マスにファイル名・大きさを出すため（`props` は id のまま、権限は行と同じ）。
- **ロールアップのマスは `{value, partial}`**：`partial` をマスごとに持てる形（§34.3-10 の `partial: true`）。
- **一意の ID の番号でスキーマの `schema_version` を上げない**：行を作るたびに全端末がスキーマを読み直さないように。
- **ステータスのマスにグループの鍵を書ける**：グループでまとめたボードを古いスマホでも動かせるように。
- **ギャラリーの絵にファイルのプロパティ**（`cover: "files"` と `cover_prop_id`）：§34.3-10 の「ギャラリーのカバーにも使える」の形。
- **ロールアップの読める行の判定はデータベースの権限**：行は自分の権限を持たないので、5,000 行のつながりの読める・読めないを行
  ごとの権限の表で引かずに済む（同じ結果で速い）。
- **Notion の ID の重なり**：同期するデータベースで Taylis でも行を作ると、Notion で後に作った行と同じ番号になることがある（Notion が
  元なので直さない、NOTION_SYNC.md §4.11）。

#### 34.16.7 性能（`tests/test_wiki_db_perf.py` の `test_rollups_and_ids_of_5000_rows`、5,000 行がそれぞれ 1,000 行の関係先の 2 行につながる、M5 Max の開発機の Docker の PostgreSQL、中央値）

| 問い合わせ | 目標 | 実測（ロードアベレージ 10 前後） |
| --- | --- | --- |
| 最初の 100 行とそのロールアップ 2 つ（和・元の値）とファイル | 50 ms | 約 28 ms |
| ロールアップ（和）の降順（全 5,000 行で計算） | 50 ms | 約 48〜51 ms |
| ロールアップ 2 つの絞り込み（和 ≥ 20 かつ元の値に「task 1」）+ ロールアップの平均の集計 | 50 ms | 約 46〜48 ms |
| 一意の ID の降順 + 検索「EQ-4」 | 50 ms | 約 35 ms |
| （参考）5,000 行に一意の ID を足す（番号と検索の文字を全行に書く）スキーマの変更 | — | 約 390 ms |

M221 までの 10 の問い合わせは同じ時に約 18〜32 ms（§34.9.6・§18.5 のまま）。テストは目標の 2 倍を上限にする。ほかのエージェントが
テストを並列に流してロードアベレージが 100 を超えていたときは、ロールアップの並べ替えが約 135 ms になり上限を超えた（M221 までの
問い合わせも 2〜4 倍）。速くした所：関係のつながりを 300 行を超えたらマスごとの配列（`array_agg`）で 1 回に読む、関係先の行も
1 回で全部読む、読める行はデータベースの権限で決める（行ごとの権限の表を引かない）、先の行の値はプロパティごとに 1 回だけ読む、
同じ行につながるマスは 1 回だけ計算する。

#### 34.16.8 テスト

- server `tests/test_wiki_db_m229.py`（9）：一意の ID（足すと今の行（ゴミ箱も）に作った順で 1 から・テンプレートには付かない・
  新しい行・テンプレートから・複製が次の番号・ゴミ箱に入れた番号を使わない・書けない（422）・`q` の「EQ-3」・数の絞り込みと
  並べ替え・接頭辞の変更で検索の文字も変わる・集計は数えるだけ、別の行を続けて作って `next`）、ステータス（既定の 3 つ・古い
  クライアントの選択肢の変更でグループが残る / 新しいものは未着手・グループの順・グループの鍵で最初の選択肢・`group_is` /
  `group_is_not`・不正なグループは 400・グループでまとめたボードと集計・ステータスでないセレクトは 400・外すとビューの条件と
  まとめが外れる・付け直すと未着手）、ファイル（自分のアップロードを行に付ける・`computed` の `FileRef`・読める人はダウンロードできる・
  ほかの行の添付 / 人のアップロード / 無い id / id でないものは 422・空かどうかの絞り込み・並べ替えは 400・数える集計・ギャラリーの
  絵（その場と保存したビュー、古いスマホの `covers` だけの問い合わせ）・CSV のファイル名・**ハウスキーピングが消さない**・複製は
  写し・外す・消えた添付は出ない、行のテンプレートのファイルは行ごとに写し・いっしょに送ったアップロードが勝つ）、ロールアップ（設定の
  形・和 / 件数 / 割合 / 最も遅い日付 / 元の値 / 一意の値・保存しないので先の変更がすぐ出る・数と日付と文字の絞り込み・並べ替え・
  集計・合わない集計は 400・書けない・CSV・合わない設定は 400・読み方が変わるとビューの条件と集計が外れる・先のプロパティを消すと空）、
  **権限**（関係先を読めない人：値も先の型も出ない・集計は空・絞り込みに何も当たらない・CSV に先の題名が出ない・読めないデータベース
  へのロールアップを作れない）、純粋な関数（`partial`・空の行・先が合わない・時刻を時間帯で・`result`・先にできない型）、古いスマホの
  読み方（型は文字、`props` は数と id の配列、ロールアップは `props` に無い、ステータスの選択肢は id / 名前 / 色、古いボードの移動）。
  `tests/test_notion_sync.py`：最初の回の期待を M229 の形に直し、M229 の 1 つ（§4.10）。`tests/test_wiki_db_views.py`：`group_by` の
  `status_group`。`tests/test_wiki_db_perf.py` に 1（4 つの問い合わせ）。pytest 全体 2,352（そのうち性能の 1 つは他のエージェントの
  負荷（ロードアベレージ 100 超）の下で 2 倍の上限を超えた。負荷の低いときに単独で通る、§34.16.7）。ruff・mypy は通る。
- vitest `tests/dbM229.test.tsx`（10）：演算子・集計・並べ替えの規則、ID・ロールアップ・ファイルの文字、グループでまとめたボードの
  値（グループの中なら同じ選択肢、違えば最初）とグループの名前、「ビューを保存」の差、マス（「EQ-12」・ステータスの印・ファイルの
  チップとダウンロード・消えたファイルは出ない・ロールアップの文字の札と 🔒・読めない関係先は空・グループの札）、ファイルの追加と
  外す、プロパティの画面（ステータスのグループごとの選択肢・ロールアップ（関係先を読んで、関係は先に出さない）・ID の接頭辞・
  セレクト → ステータスは `update`）。既存のテストの型（`status`・`status_group`）を直した。vitest 全体 4,313（スキップ 2）、
  `tsc --noEmit`・`vite build` は通る。

#### 34.16.9 残り

- スマホのマス（M229 のスマホ、各 OS 1.5 日）：§34.16.3 の形で。古いスマホでのグループでまとめたボードの見出し。→ **§34.21 で実装**（2026-12-04）。
- 数式（M232、U2）。ロールアップの先に数式・ロールアップ・関係は置けない（Notion の同期ではそれらは値のまま）。
- 行ごとの権限ができたときの `partial` の実際の判定（今はデータベースの権限）。
- ファイルのマスの PDF のサムネイル・動画の再生（M223 のファイルのカードと合わせる）。
- ブラウザでの確認はしていない（vitest の画面のテストまで）。

### 34.17 M227 の実装（iOS、2026-12-04）

§34.3-8 と §34.6 U1 のとおり、**スマホはブロック単位で付ける**。**サーバ・API・方言・移行の変更なし**：M226 の API（§34.11 の
表）・イベント・活動・プッシュをそのまま使う。文言と規則は Desktop / Web（`ui/PageComments.tsx`）に合わせた。

**画面**（`UI/WikiCommentsViews.swift`、ページの画面は `UI/WikiViews.swift` の `WikiPageDocument`）

| 所 | したこと |
| --- | --- |
| ページのバーの 💬 | 未解決のスレッドの数と、未読があれば点（`unread_count > 0`）。押すとコメントのシート。ページを開いている間だけ `GET …/comments` を読み（`WikiCommentsHub.watch`）、`wiki.comments.changed` と再接続で読み直す。サーバにコメントが無い（M226 より前の 404）と出さない。データベースのページ（行の一覧）には出さない（行のページには出る） |
| コメントのシート | 「未解決 n / 解決済み n」の切り替え、スレッドのカード（引用：薄い黄色の地。`orphaned` は「元の文は変わりました」と取り消し線。ページ全体のものは「ページ全体」）、未読の点（開いたときの既読の位置より後の人のコメント。開いている間は残す）、「解決」/「再開」（編集できる人と始めた人）、コメント（アバター・名前・時刻・「（編集済み）」・本文はメッセージと同じ描画）、⋯「編集」（書いた人）/「削除」（書いた人とフルアクセス、確かめてから）、削除したものは「このコメントは削除されました」、「返信…」、解決済みは「〇〇 が解決 · 時刻」。下に「ページ全体にコメント…（@ でメンション）」。コメントの欄は `@` で人とグループ、`:` で絵文字（作文欄の候補の列、会話が無いので全員・自分が最後）。送るときに `@名前` を `<@id>` にする。シートを開くと一番新しいコメントまで読んだことにする（`PUT …/comments/read`、開いている間に来たコメントも） |
| 本文の印 | 未解決で文字が残っているスレッドのあるブロックの右の余白に小さな 💬（2 つ以上なら数）。押すとそのスレッドを開いたシート。カードの引用を押すと（読む画面のとき）シートを閉じてそのブロックへスクロール（「本文の位置へ」） |
| 新しいスレッド（読む画面） | ブロックの長押し →「このブロックにコメント」（VoiceOver の操作にも同じ名前）。シートの上に引用とコメントの欄が開く。閲覧の人にも出す |
| 新しいスレッド（見たまま編集） | 書式の列の最後に 💬（「このブロックにコメント」）：エディタの本文とカーソルのブロックの行をもらい（`requestBody`。橋渡しの契約は変えない）、保存してからカーソルのブロックにスレッドを作る。Markdown のエディタには出さない（💬 からページ全体には書ける）。エディタの中に印は出さない |
| 通知 | `wiki.commented`：活動を読み直し、アプリを開いていれば「💬 〇〇 が「題名」にコメントしました」（そのページを見ているとき・取り込み中は出さない）。押すとページとそのスレッド。プッシュの `comment_thread_id`・活動の `page_comment`（`include=page_comment` を送る、行は 💬、「〇〇 が「題名」にコメントしました」）も同じくページを開いてそのスレッドのシート（`WikiCommentsHub.requestThread` → ページの画面が受け取る。2 分で消える） |

**ブロックの位置の作り方**（`Sync/WikiComments.swift` の `CommentBlocks`）

- ブロックは読む画面と同じ `BodyTokenizer.parseLinedBlocks` から。コールアウトとトグルの中のブロックもそれぞれ 1 つ（入れ子の深さと
  まわりのトグルを持つ）。**段落は空行で区切った塊ごと**（iOS の読む画面は空行をはさむ段落を 1 つのブロックとして描くので、読む画面も
  塊ごとに長押しと 💬 を付けた。見た目は `MessageBodyView.paragraphView` と同じ間隔）。空行だけの段落はブロックにしない。
- 行：始まりはブロックの最初の行、終わりは次のブロックの手前から空行を除いた行（コンテナは閉じの `:::` まで）。
- 文字：読む人に見える文字（サーバの `visible_line` と同じ読み方：メンションは表示名、知らない人は「@」だけ、リンクと画像はラベル、
  画像は説明、ファイルは名前、ブックマークは URL、コードと数式は書いたまま、コールアウトのアイコン・区切り線・目次・データベースは
  無し）を空白でつないで 1 つにまとめる。
- 送る位置：`line_start` / `line_end` にブロックの行、`quote` に文字の先頭 60 字（書記素）、`prefix` は空、`suffix` に続く 64 字、
  `rev_id` に表示中の本文の版（打った文字がまだ保存されていなければ先に保存。それでも違えば送らず、サーバが head で置く）。サーバが
  引用のある行に狭める。文字の無いブロック（区切り線・説明の無い画像など）は引用が空で、サーバは行だけで追う（`by: lines`）。
- 💬 を付けるブロック：`line_start` を含むいちばん内側の描かれるブロック。コールアウトの中には入るが、**トグルの中はトグル自身**
  （閉じたトグルの中は描かれない）。ブロックの間の行なら直前の最上位のブロック。
- 比べ方（`CommentAnchors.loose`・`locate`）：`apps/shared/comment-anchors.json` の `loose`・`locate` のケースを XCTest で通す。
  `visible_line` のケースは、その行だけの本文から作ったブロックの文字の `loose` がサーバの答えの `loose` と同じことを確かめる。

**ハブ**（`WikiCommentsHub`、`WikiHub.comments`）：端末にコメントを持たない（SYNC_PROTOCOL.md §17）。見ているページだけ読み、
`wiki.comments.changed` は 150 ms まとめて読み直す、再接続でも読み直す。書く・返信・直す・消す・解決・再開は答えのスレッドをすぐ
入れてから読み直す。`client_id` はコメントの欄ごとに 1 つ、サーバが受け取るまで同じ（やり直しで 2 つにならない）。ネットワークの
失敗は「オフラインのため、コメントを読めません」、ほかは「コメントを読めませんでした」と「再試行」。エラーは M226 のコード
（`wiki_comment_resolved` など、生成済みの表）の文言。

**設計からの違い・決めたこと（理由）**

- **段落を空行の塊に分けた**：iOS の読む画面の段落は空行をはさんで続く文章全体（2026-10-05 の `apps/shared/body-paragraphs.json`：空行は段落の間隔）で、そのままだとブロック
  単位が粗すぎる。Desktop の段落の単位に近い。
- **トグルの中のスレッドの 💬 はトグルに付ける**：閉じたトグルの中の印は見えないため。開いても印はトグルの見出しの横のまま。
- **長押しの文言は「このブロックにコメント」**（§34.3-8 の文言。Desktop の選択の「コメント」とは別）。英語の「コメント」の鍵は
  「Comments」（キャンバスのコメント）なので分けた。スレッドの「再開」も、録音の「再開」（Resume）と鍵を分けた（`comments.reopen`）。
- **引用の 60 字は書記素で数える**（絵文字を割らない）。Desktop の選択は UTF-16 で 500 字まで。
- **見たまま編集の「コメント」は書式の列のボタン**：選択の範囲はエディタから取れない（橋渡しを変えない）ので、カーソルのブロック。

**テスト**：XCTest `WikiCommentsTests`（17：共通のケース `loose`・`locate`・`visible_line` とコンテナ、ブロックの行と入れ子と文字、
カーソル・長押しの行からのブロック、60 字と続きの `suffix`・`rev_id`・送る JSON、💬 の置き場所、API の形（壊れたスレッドだけ外す）、
活動の `page_comment`、プッシュの `comment_thread_id` とスレッドの受け渡し、ハブ（作る・やり直し・返信・解決・解決済みへの返信の 409・
再開・編集・削除）、既読、イベントと再接続、古いサーバとオフライン、`WikiHub` を通るイベント、カードの規則、エンジンの
`wiki.commented`）。`FakeWikiApi` にコメントの口（`FakeCommentsServer`）、`FakeServer.emitUserEvent`、`ActivityCanvasTests` の `include` に `page_comment`。XCTest 全体 1,810（スキップ 6、M223・M229 の後の main に載せて）。シミュレータの使い捨てのスナップショット（読む画面の 💬・シート・新しいスレッド・バーの 💬、ライトとダーク）で見た。ログインしたアプリを使い捨てのサーバにつないだ確認はしていない。

**残り**：Notion のコメントの同期（M227 のサーバ、U9）。ブロックの中の文字の範囲（スマホはブロック単位）。Markdown のエディタでの
「このブロックにコメント」。データベースの表の中のマス。

### 34.18 M227 の実装（Android、2026-12-04）

§34.3-8、§34.6 U1（範囲とページ全体、位置は本文の外、**スマホはブロック単位**、読める人すべてが書ける）と §34.11 の「M227（スマホ）が
使うもの」のとおり。**サーバ・API・見たままのエディタの束・ブリッジの変更なし**、移行・方言なし。文言は Desktop と同じ
（`strings_docs_comments.xml`、ja / en / zh-Hans）。

| 所 | したこと |
| --- | --- |
| ページのバー（`ui/DocPage.kt`、`ui/DocComments.kt` の `CommentsButton`） | 💬 と未解決の数、未読があれば点（`unread_count > 0`）。押すとシート。ページを読めて、サーバがコメントを持つときだけ（M226 より前のサーバは一覧が 404 で、出さない） |
| シート（`CommentsSheet`） | 「未解決 n / 解決済み n」。スレッドのカード：引用（薄い琥珀の地。`orphaned` は「元の文は変わりました」と取り消し線）か「ページ全体」、コメント（アバター・名前・時刻・「（編集済み）」・「このコメントは削除されました」）、✓ 解決 / ↺ 再開（編集以上かスレッドを始めた人）、⋯ 編集（書いた人）/ 削除（書いた人とフルアクセス、確かめあり）、「返信…」、「本文の位置へ」（未解決で位置が `ok` のもの。編集中は出さない）。解決済みは「〇〇 が解決 · 時刻」。下に「ページ全体にコメント…（@ でメンション）」。欄は作文欄と同じ `@`（人とグループ。会話が無いので全員、自分は最後）と `:`（絵文字）の補完で、送るとメンションは `<@id>`。画面の 92% の高さで開き、欄はキーボードの上 |
| 既読 | シートを開いている間、未読があれば一番新しいコメントの時刻まで `PUT …/comments/read` を送り、読み直してバーの点を消す。カードの点は開いたときの位置で決め、開いている間は残す（Desktop と同じ） |
| ブロックの長押し | 読む画面の「単位」（下）を長押しした所に「このブロックにコメント」（スレッドがあれば「コメントを表示（n 件）」も）。TalkBack は同じものを操作に持つ。シートの先頭に下書き（引用と欄、キーボード）。送る前に打った文字を保存し（`flush` → `settled`）、その版（`CanvasSaver.baseRevision`）を `rev_id` に |
| 💬 の印 | 未解決で `state = ok` のスレッドを、`line_start` を持つ単位（その行以前に始まる最後の単位）の右端に小さな 💬（2 つ以上は数）。押すと最初のスレッド。「本文の位置へ」で開いたスレッドの単位は薄い琥珀の地になり、そこまでスクロールする。見たままのエディタの中では出さない |
| 見たままのエディタ（`ui/MobileEditor.kt`） | 書式の行の最後（インデントの後）に「コメント」。ブリッジの今の `requestBody(flush = true)` の答え（エディタの本文と「キャレットのブロックが始まる行」）から、その本文のその行の単位を下書きにする。**ブリッジの約束は変えていない**。Markdown のエディタには出さない（バーの 💬 からページ全体には書ける） |
| 同期（`sync/Wiki.kt`・`sync/SyncEngine.kt`） | `wiki.comments.changed` で `WikiHub.commentsChanged` がページごとの数を進め、開いているページが 150 ms まとめて読み直す。再接続の後も読み直す。`wiki.commented` は活動を読み直し、アプリを開いている間はバナー「💬 〇〇 が「題名」にコメントしました」と端末の通知（キー `page_comment:<thread>`、DND 中は出さない。自分のものとブロックした人のものは出さない） |
| プッシュ（`platform/PushMessage.kt`・`Notifier`・`MainActivity`） | FCM の data の `comment_thread_id` を読む（通知のキーは `collapse_key`、無ければ `page_comment:<thread>`）。押すとページを開き、そのスレッドでシートを開く（`AppController.commentRequest`。ワークスペースを切り替えるときも）。古いサーバ（無い）ならページだけ |
| 活動（`ui/ActivityScreen.kt`） | `include=page_comment`。行は「〇〇 が「題名」にコメントしました」、抜粋はコメントの 1 行、押すとページとそのスレッド（`ActivityTarget.Page(pageId, threadId)`） |

**ブロックの位置の作り方**（`ui/DocComments.kt` の `CommentBlocks`、比べ方は `sync/WikiComments.kt` の `CommentText`）

- 単位：段落の空行で区切った一続きの行（`paragraphLayout` の塊と同じ）、リストの項目 1 つ、チェックリストの項目 1 つ、それ以外は
  最上位のブロック全体（見出し・表・引用・コード・数式・画像・ファイル・ブックマーク・埋め込み・目次・区切り線。コールアウトとトグルは
  中身ごと）。読む画面も同じ単位で長押しと 💬 を付ける（`ParagraphView`・`ListBlockView`・`CanvasTasksView` に包む関数を渡すだけで、
  描き方は変えない）。
- `anchor = {line_start, line_end}`：単位の最初と最後の行（空行を含まない。0 始まりで `\r\n`・`\r`・`\n` で割る、読む画面の
  `parseBlockSpans` の行）。`quote`：読む人に見えた文字（リンクはラベル、メンションは @表示名、太字などの記号とタスクの隠れた印なし、
  表はマスを空白で）の空白をまとめ、先頭 60 字（コードポイントで数え、サロゲートの途中で切らない）。`prefix` / `suffix` は空。
  サーバが引用のある行に狭める（§34.11）。
- `loose`・`locate` を Kotlin に移し、`apps/shared/comment-anchors.json` の `loose`（11）・`locate`（10）・`emoji_name` を通す（1 文字
  ずつ NFKC にして小文字、L と N だけ、`:name:` を外す）。今の画面はブロック単位の 💬 なので `locate` を印には使わず、共通の規則の
  確かめとして持つ。

**§34.3 / §34.11 からの違い・決めたこと**

- 長押しのメニューの言葉は、iOS（§34.17）と合わせて「このブロックにコメント」にした（2026-12-04 の統合。§34.3-8 の言葉。「コメント」は英語で "Comments" と区別できないため）。
- 「ブロック」を最上位のブロックでなく**読む画面が描く単位**にした。Android の読む画面は空行をまたぐ段落を 1 つのブロックとして持つので、
  最上位のままだと 3 つ目の段落を長押ししても引用が 1 つ目の段落になる。リストとチェックリストも項目ごと（Notion と同じ）。
- 見たままのエディタの「コメント」は選択でなくキャレットのブロック（ブリッジがキャレットの行を既に返すので、約束を変えずに済む）。
- シートは画面の 92% の高さで開く（スレッドを読む前に開くと、後から増えた中身でシートが半分のまま止まった）。

**テスト**：JUnit `DocCommentsTest`（16：共通のケース（`loose`・`locate`・`emoji_name`）、先頭 60 字・空白・サロゲート、単位（段落の
塊・リストの項目・タスク・表・コールアウト）と `unitAt`、ブロックの位置（行・見える文字・メンションの名前・リンクのラベル・タスクの印）、
💬 の置き場所（解決済み・`orphaned`・ページ全体を除く）、権限（解決・編集・削除・返信・カードの点）、API（パス・メソッド・本文：作る・
返信・ページ全体は `anchor` 無し・編集・削除・解決・再開・既読、答えの読み方）、偽のサーバでの流れ（ブロックのスレッド・返信・ページ
全体・解決 / 再開・解決済みへの返信の 409・編集・削除）、答えを失った送信が同じ `client_id` で 1 件、シートを開いたときの既読（未読の
ときだけ、一番新しい時刻まで）、M226 より前のサーバ（404）と失敗、イベント（`wiki.comments.changed` → ページの数、`wiki.commented` →
知らせ、自分のものは出さない）、プッシュ（`comment_thread_id`・キー・古いサーバ）、活動（`page_comment` の行と行き先、`include`）、
寛容な読み方）。`ActivityTest`・`ActivityCanvasTest` の `include` の期待に `page_comment` を足した。JUnit 全体 1,794（スキップ 1）、lint と
assembleDebug も通る（M222・M223・M229 の後の main に載せて）。

**エミュレータ**（ChikuwaChat_Pixel_9、使い捨てのサーバ（compose プロジェクト `m227a` の PostgreSQL と手元の uvicorn）、android1 /
android2）：活動の「Android 2 が「研究計画」にコメントしました」→ ページとシートがそのスレッドで開く、バーの 💬 3 と点（開くと消える）、
段落と「項目 B」の横の 💬、2 つ目の段落を長押し →「コメント」→ 引用付きの下書き → 送るとサーバの位置は 5 行目で引用もそのまま、
android2 の返信がその場でシートに出て（カードに点）端末の通知「Android 2 が「研究計画」にコメントしました」（キー
`page_comment:<thread>`）→ 押すとそのスレッド、「本文の位置へ」で段落に琥珀の地、解決 → 解決済みのタブ「Android 1 が解決 · たった今」
→ 再開、`@andr` の補完 → `<@id>` で保存、編集（「（編集済み）」）と削除の確かめ、見たままのエディタで「項目 B」にキャレット → 書式の
行の「コメント」→「項目 B：インタビュー」の下書き → 8 行目に作られる、android2 が上に 3 行足すとサーバが位置を動かし 💬 も一緒に動く
（「項目 B」に 💬 2）、その 💬 を押すと最初のスレッド。直したこと：活動から開いたとき、スレッドを読む前に開いたシートが半分のまま
止まった（初めから高さを持たせた）。

**残り**：iOS（別の作業）、Notion のコメントの同期（M227 のサーバ、U9）、引用の文字そのものの印（Desktop の CSS ハイライト。スマホは
ブロックの 💬 まで）、データベースの表の中のマス（行のページを開けばよい）、シートで返信・編集の欄を開いたときにボタンがページ全体の
欄とキーボードの陰になる（少しスクロールすれば出る）。

### 34.19 M228 の実装（フォローと「更新」・相手のカーソル：サーバ・3 端末、2026-12-04）

§34.3-9 と §34.6 U8（利用者の決定 2026-12-03）のとおり：**作った・コメントしたページを自動でフォロー、編集しただけではフォローしない。
「更新」は活動だけでプッシュしない**。方言（保存の Markdown）は変えない。カーソルは知らせるだけで、同時の打鍵・CRDT は §34.4 の
とおりやらない（相手の文は今までどおり保存とマージで届く）。

**データ（移行 0147、`down_revision = "0146"`、DATA_MODEL.md `wiki_follows`・`wiki_notices`）**

| 表・列 | 意味 |
| --- | --- |
| `wiki_follows (user_id, page_id, reason auto \| manual, created_at)` | 一人ひとりがフォローしているページ。読めなくなっても行は残し、読める間だけ届く。完全に消したページ・匿名化した人の行は消える |
| `wiki_notices` の種類 `update` と `actor_ids uuid[]`・`lines_added`・`lines_removed`・`from_rev_id` | 活動 `page_update`。保存した人（新しい順、20 人まで）、足した / 消した行（保存ごとの版の数を足す）、最初の保存の前の head（差分の左。`rev_id` は新しい版）。索引 `wiki_notices_update_idx (page_id, user_id, at DESC) WHERE kind = 'update'`。90 日で毎時の整理が消す |

移行は今あるページにも U8 を当てる：Taylis で作ったページ（版の `kind = 'create'`。Notion などの取り込みは除く）の作成者と、
コメントを書いた人を `auto` で入れる（ボット・停止した人は除く）。

**だれがフォローするか（U8）**

- 自動（`auto`）：ページを作った人（`POST /wiki/pages`、データベースの行・行のテンプレート、複製・「テンプレートとして保存」）、
  コメントを書いた人（新しいスレッドも返信も）。**編集だけではフォローしない**。ボットはフォローしない。取り込み・同期はフォローを作らない。
- 手で：ページの ⋯「フォロー」（`manual`）。「フォローをやめる」で行を消す（その後またコメントすれば `auto` で戻る。Notion と同じ）。

**「更新」の決まり**（`server/app/modules/wiki/follows.py`）

- 何が更新か：ほかの人が作った新しい head（`wiki/service._set_body`：保存・マージ・版の復元・テンプレートの適用）。データベースの
  行の値（`props`）、題名だけの変更、Notion の取り込み・同期の上書きは数えない（台帳を動かすたび・管理者の処理のたびに知らせない）。
- 誰に：そのページのフォロワーのうち、保存した本人を除き、**その時点で読める人**（`events.readers`）。ボットと停止した人は除く。
- まとめ方：そのフォロワーの、そのページの**未読**の `update` が**同じ日**（その人の静かな時間の帯のゾーン、無ければ Asia/Tokyo。
  項目を作った時刻で比べる）にあれば、それを動かす（時刻・新しい版・保存した人を先頭へ・行を足す）。無ければ新しく作る（`from_rev_id`
  は保存の前の head）。未読は活動のほかの項目と同じ（既読の位置より後で、開いていない。`PUT /activity/items/read` で開いたら既読）。
  読んだ後・次の日の保存は新しい項目になる。
- イベント `wiki.edited {page_id, item_id, title, by_user_id}`（本人だけ、送る時点で読めなければ届かない）は**項目ができたときと、
  新しい人が加わったときだけ**（2 秒・0.8 秒ごとの自動保存のたびには出さない）。
- **プッシュはしない**：`wiki.edited` はプッシュの計画に無い。端末も一覧とバッジを読み直すだけで、バナーもデスクトップの通知も出さない。
- 活動の API：`include=page_update` を送る端末だけ（古いアプリには出ない）、「すべて」だけ（「メンション」には出さない）。バッジの
  `unread_count` に数えるが `mention_unread`（赤）にはしない（リアクションと同じ扱い。自分宛てではないため）。`ActivityPage` に
  `from_rev_id`・`lines_added`・`lines_removed`、`actor_ids` は保存した人全員（新しい順）。一覧に出すのは今読める生きたページの
  ものだけ（共有を外すと隠れ、戻すと戻る。ゴミ箱でも隠れる）。
- コメント：§34.3-8 の「（M228 の後）フォローしている人」もこのとき入れた。新しいコメント（直したときは除く）はフォロワーにも
  活動 `page_comment` とプッシュ（`wiki.commented`、`reason: follow`。メンション・スレッドの人が先）。

**API（すべて `/api/v1`。OpenAPI と ws-events.json を再生成）**

| メソッド | パス | 応答 | 権限・エラー |
| --- | --- | --- | --- |
| PUT | `/wiki/pages/{id}/follow` | `FollowOut {page_id, following: true, reason: "auto" \| "manual"}`。新しくフォローすれば 201、もうしていれば 200（理由は変えない） | 読める人。読めない・ゴミ箱は 404 `page_not_found` |
| DELETE | `/wiki/pages/{id}/follow` | `FollowOut {following: false, reason: null}`（していなくても 200） | 同じ |
| GET | `/wiki/pages/{id}` | `PageOut.following: bool`。ETag はフォロー中だけ `"v<version>-<level>-f"` | 今までどおり |

端末は If-None-Match を自分で組み立てるので、3 端末とも自分の知っている `-f` を付けるようにした（古いアプリはフォロー中のページで
304 にならないだけで、答えは正しい）。

**イベントと WebSocket のフレーム（SYNC_PROTOCOL.md §5.2・§6・§17）**

| 名前 | 宛先 | 中身 |
| --- | --- | --- |
| `wiki.follow.updated`（新） | user（本人だけ） | `{page_id, following}`。ほかの端末でフォローした・やめた、作った・コメントしたことで自動になった |
| `wiki.edited`（新） | user（読める人だけ） | `{page_id, item_id, title, by_user_id}`。上のとおり |
| `wiki.commented` | 今までどおり | `reason` に `follow` |
| WS `wiki_presence`（端末 → サーバ） | — | `caret?: {line, column}` を足した（`editing` のときだけ意味がある。ほかの状態では捨てる）。値は 0〜100,000、外れたフレームは `invalid_frame` |
| WS `wiki_presence`（サーバ → 端末） | 今までどおり | `caret`（`editing` でなければ null。M228 より前のサーバには無い） |

カーソルの中継（`app/realtime/router.py`・`hub.py`・`page_presence.py`）：位置は保存の形の本文の行（0 始まり）と UTF-16 の桁
（キャンバスと同じ、CANVAS.md §25）。**状態が変わったフレーム**は今までどおりそのページを読める接続中の人全員に（カーソル付きで）。
**カーソルだけが動いたフレーム**は、1 接続・1 ページにつき 0.2 秒に 1 回まで、**そのページに今いる接続**（45 秒以内に状態を送った
接続）のうち読める人にだけ送る（ページを開いていない人に 1 秒に何度も送らない）。同じ状態・同じカーソルは今までどおり 2 秒に 1 回。
新しく来た接続への「今いる人」にも最後のカーソルを付ける。DB にもログにも書かない（プロセス内の状態）。

**Desktop / Web**

| 所 | したこと |
| --- | --- |
| `ui/DocPage.tsx` | ⋯ に「フォロー」（🔔）/「フォローをやめる」（ベルに斜線）。押すと「このページをフォローしました」/「フォローをやめました」。フォローしていないときのツールチップ「ほかの人がこのページを編集すると、アクティビティに表示されます（通知は届きません）」。行・データベースのページにも |
| `sync/wiki.ts` | `isFollowing`・`noteFollowing`：ページを読んだ答え（200）・「フォロー」の答え・`wiki.follow.updated` で置き換え、手元に残すページの写しにも入れる。If-None-Match に `-f` |
| 活動（`ui/activity.ts`・`ActivityView.tsx`） | `include=page_update`。行は「〇〇 が「題名」を編集しました」（2 人以上は「〇〇 ほか N 人が…」）、2 行目に「+12 −3 行」（両方 0 なら出さない）、📄。押すとページ。行の ⋯ に「変更を見る」（版の履歴をその項目の新しい版で開き、「この更新の差分」のタブで `from_rev_id` から比べる。版が間引かれていれば「比べるバージョンの本文は消去されています」）と「フォローをやめる」 |
| `sync/engine.ts` | `wiki.edited` は活動を読み直すだけ（バナー・通知なし）、`wiki.follow.updated` はハブへ |
| `ui/pageEditorCarets.ts`・`PageEditor.tsx` | 見たままのエディタの中に相手のカーソル：その人の色（キャンバスと同じ 8 色、`remoteCarets.ts` の `caretColor`）の 2 px の線と、上に小さな名前。ProseMirror のウィジェットの装飾（本文に入らない。打鍵で写り、新しいフレームで置き直す）。位置の変換：最上位のブロックの保存の行（`editorMarkdown` の `starts`）の中で、テキストブロック（リストの項目・コードの行・コールアウトの中の行）を 1 行ずつ数え（コードとコールアウトは開きの行を飛ばす）、桁は行頭の印（`- `・`1. `・`- [ ] `・`# `・`> `）＋見えている文字の位置。行の中の書式の記号（`**`・リンク・メンション）は数えない**おおよその位置**で、行の長さで切る。まだ無い行には出さない |
| 送る（`sync/wikiPresence.ts`・`engine.setPageCaret`） | エディタにフォーカスがある間、カーソルが動いて 300 ms 後にその時の位置を 1 回（続けて打っても 300 ms に 1 回、最後の位置は必ず届く）。送る側でも 250 ms 未満は待って後で送る。フォーカスが外れたら `caret: null`（エディタを開いている間は「編集中」のまま）。20 秒ごとの送り直しにも付ける |
| 自動保存の間隔（`DocPage.tsx`・`canvasSave.ts` の `setDebounce`） | 自分が編集中で、ほかの人が同じページを `editing` の間だけ 2 秒 → 0.8 秒（`CO_EDITING_SAVE_MS`）。いなくなれば戻す。Markdown のエディタでも同じ（カーソルは見たままのエディタだけ） |

ja / en / zh-Hans。

**iOS / Android**（M227 と同じく見たままのエディタの束・ブリッジは変えない。カーソルは出さない）

- 活動：`include=page_update`。行は Desktop と同じ言葉と「+12 −3 行」、📄、押すとページ（既読にする）。
- ページの ⋯（iOS はデータベースの ⋯ にも）に「フォロー」/「フォローをやめる」（iOS `bell` / `bell.slash`、Android
  `NotificationsNone` / `NotificationsOff`）と知らせ。状態はページを読んだ答え・`PUT` / `DELETE` の答え・`wiki.follow.updated` で持ち、
  If-None-Match に `-f`。`wiki.edited` は活動を読み直すだけ（バナー・端末の通知なし）。`wiki.commented` の `reason: follow` もほかと
  同じに扱う。
- iOS：`WikiHub.follows`（手元に残すページの写しにも `following`）、`WikiViews.swift`・`WikiDatabaseViews.swift` の ⋯、
  `Sync/Activity.swift`、`Localizable.xcstrings` に 6 つ（「フォロー」は既存のものを使う）。Android：`sync/Wiki.kt` の開いている
  ページの `PageOut` に持つ、`ui/DocPage.kt` の ⋯、`ui/ActivityScreen.kt`、`strings_docs.xml`・`strings_docs_look.xml`（ja / en /
  zh-Hans）。

**§34.3 からの違い・決めたこと（理由）**

- **「その日」は項目を作ったときのその人の日**（静かな時間の帯のゾーン）：研究室の人の 1 日で区切る。サーバのゾーン 1 つに決めると
  海外にいる人の夜中で切れる。
- **`wiki.edited` は新しい項目と新しい人のときだけ**：自動保存のたびにフォロワー全員へイベントを書くと、0.8 秒の保存では outbox が
  増えるだけで画面は変わらない（行の数は一覧を開いたときに読む）。
- **バッジに数えるが赤くしない**：プッシュしない代わりの唯一の印。メンションほど急ぎではない。
- **行の値・題名だけの変更・同期は「更新」にしない**：§34.3-9 の「保存のトランザクション」は本文の保存。データベースの台帳を
  動かすたびに作った人へ知らせない。
- **カーソルだけのフレームはページにいる接続へだけ**：状態のフレームは今までどおり読める人全員（アバターの「編集中」）。カーソルは
  ページを開いている画面しか使わない。
- **ETag に `-f`**：フォローを 304 の外に置くと、ほかの端末で変えたのを取りこぼした端末がずっと古い表示のまま。古いアプリは 304 に
  ならないだけ。
- **移行で今あるページにも当てた**：U8 は「作った・コメントした」ページ。取り込んだページ（作成者は取り込んだ管理者）は除いた。

**テスト**

- pytest `tests/test_wiki_follows.py`（9）：作る（ページ・行・データベース・複製）とコメントでフォロー、編集だけではしない、ボットは
  しない。`PUT` / `DELETE` の 201 / 200・理由・`wiki.follow.updated`・ETag の `-f` と 304・読めないページは 404・やめた後のコメントで
  戻る。まとめ（自分の保存は無し、2 人の 3 回の保存で 1 項目・`actor_ids` の順・`from_rev_id`・行の和、`wiki.edited` は 2 回だけ、
  バッジは数えるが赤くない、`include` の無い端末と「メンション」には出ない、既読・開いた後は新しい項目、日が変われば新しい項目）。
  権限（共有を外すと項目が隠れ、保存しても作られず、戻すと戻る、outbox に残ったイベントは送る時点で読めなければ届かない、ゴミ箱で
  隠れる）、**プッシュが 1 件も無い**（outbox を計画付きで流す）、フォロワーへの新しいコメント（`reason: follow` とプッシュ、直した
  ときは無し）、90 日の整理と匿名化、停止した人には作らない、40 人のフォロワーでも 1 回の保存が 1.5 秒以内（並列の全体の負荷の下で）。
  **カーソル**（使い捨てのサーバと WebSocket）：状態の変わったフレームは読める人全員にカーソル付き、カーソルだけの変化はページにいる
  接続だけ・0.2 秒以内の 2 つ目は捨てる・読めない人には届かない、新しく来た接続にカーソル付きの今いる人、`viewing` のカーソルは捨てる、
  負の値は `invalid_frame`。既存の `test_wiki_look.py` の `wiki_presence` の期待に `caret: None`。
- vitest `docsFollow.test.tsx`（10）：活動の言葉と行・`isShownActivity`、`wiki.edited` が通知なしでバッジを読み直す、`wiki.follow.updated`
  がハブへ、ページの読み・トグル・イベントと If-None-Match の `-f`（304・取りこぼしは次の 200 で直る）、⋯ のフォロー / やめる、
  「変更を見る」の履歴（「この更新の差分」）、送る側の間引き（250 ms・待ったものは後で・フォーカスが外れたら null・20 秒の送り直し）、
  受ける側のカーソルの保持、共同編集中の 0.8 秒の保存、カーソルの往復（見出し・段落・リスト・タスク・コードの行・引用）と装飾
  （本文は同じバイト、名前、`contenteditable=false`、打鍵で写る）。`docsLook.test.tsx` の送る側の期待に `caret: null`。
- 全体：pytest 2,430（並列の全体の 1 回では、ほかの作業の負荷で M229 の性能のテスト 1 件が目安を超えた。単独では通る）、vitest 4,409（スキップ 2）、tsc・vite build。iOS `WikiFollowTests`（7）と関係するクラス 50 件、全体 1,817 件の
  うち 1,763 通過・6 スキップ・48 失敗（どれもキーチェーン / App Group を使うクラスで、署名なし（README の `CODE_SIGNING_ALLOWED=NO`）の
  ビルドだから。その 12 クラスはシミュレータ用に署名すると 130 件すべて通る）。Android `WikiFollowTest`（9）、JUnit 全体 1,803
  （スキップ 1）、lint（エラー 0）、assembleDebug。

**残り**：スマホでの相手のカーソル（§34.3-9 の「トリビアルなら」に当たらない：iOS / Android の見たままのエディタは同梱の WebView
なので、ブリッジにカーソルの受け渡しを足すことになる）、桁の精度（行の中の `**`・リンク・メンションの記号は数えない）、データベースの
行の値の変更を「更新」に入れるか（要望しだい）、Android の開いていないページへの `wiki.follow.updated`（次に読んだ 200 で直る）。
ブラウザ・実機・シミュレータでの目視はしていない（Desktop は vitest の描画、スマホは単体テストまで）。

### 34.20 M227 の実装（Notion のコメントの同期）

§34.3-8 の「同期（M227）」と §34.6 U9（利用者の決定 2026-12-03：インテグレーションに Read comments を足す）のとおり、同期がその回に
読んだページ・行の**未解決の** Notion のコメント（Notion の API は解決したものを返さない）を、M226 のページのコメントとして移す。
詳しい規則・要求の数・テストは NOTION_SYNC.md §4.12、確かめることは §4.8。**移行なし**（`wiki_comments` と `import_refs`）、方言の
変更なし、エラーコードなし。API は `NotionSyncRunOut.comments` だけを足した（OpenAPI と Desktop の型を作り直した）。スマホ・Desktop
のコメントの画面は変えていない（移したものは Taylis で書いたものと同じに出る）。

| 項目 | 決まり |
| --- | --- |
| 読むもの | ブロックを読んだページ・行ごとに、ページの id とブロックごとの `GET /v1/comments?block_id=`（ページの答えにブロックのコメントがあれば、その回はブロックごとに聞かない）。全部を読めなかったページは版に `n` を付けて、コメントを読める回にもう一度読む（能力を後から足しても来る）。変換の版を `4` にしたので、入れた後の最初の回はすべてを 1 回読む |
| スレッド | `discussion_id` ごとに 1 つ。コメントは Notion の順と時刻（`created_at`、直されていれば `edited_at`）。`import_refs (kind = 'comment_thread' / 'comment')`、`client_id` は Notion の id の UUIDv5 |
| 位置 | ページへのコメントはページ全体。ブロックへのコメントは、変換が返す「ブロック → 行」の表（`notion_blocks.Rendered.lines`）の行で、`quote` はその行の見える文字の先頭 60 字（スマホがブロックに付けるのと同じ）。サーバの `place` で引用の行に狭め、head が変換した本文と違えば `reanchor` で写す。本文に無いブロック・行のプロパティへのコメントはページ全体で、頭の行に「（Notion ではブロックへのコメント。場所は移せませんでした）」/「（Notion ではプロパティ「名前」へのコメント）」 |
| 人 | メールで合う Notion の人はその人のコメント。合わない人は同期の作者のコメントで、本文の頭に「（Notion：名前）」。メンションは `<@id>` か `@名前`、本文はメッセージの書き方（太字・斜体・コード・リンク・改行）。添付は取らず「（Notion の添付 n 件は移していません）」 |
| 知らせ | **出さない**（活動 `page_comment`・`wiki.commented`・プッシュ・フォローを作らない。§34.3-8 の「通知」は Taylis で書いたものだけ）。変わったページの読む人に `wiki.comments.changed` を 1 つ（開いているパネルが読み直す） |
| 次の回 | 新しいもの・返信だけ足す。Notion で直されたものは Taylis で直されていなければ書き直す。Notion が返さなくなったスレッドは、そのページのコメントをすべて読めた回に、Taylis で誰も返信していなければ 1 回だけ解決（Taylis で再開されたらそのまま）。同期が解決にしたものを Notion がまた返せば再開。Taylis で作ったもの・消したもの・直したものには触らない |
| 報告 | 回の `comments {threads, comments, updated, resolved, reopened, skipped}`。`dropped` に `comment_unplaced`・`comment_attachments`・`comment_skipped:<理由>`、403 は前のとおり `comments_unreadable`。M220 の `comments`（数えただけ）はやめた |

**§34.3-8 からの違い・決めたこと（理由）**

- **ブロックごとに聞く**：Notion の文書はページの id でブロックのコメントも返すかを書いていない（2026-12-04 に developers.notion.com で
  確かめた。「page or block」の id で、その id に付いたものを返すとだけある）。両方に耐えるよう、ブロックごとに聞き、ページの答えに
  ブロックのコメントが見えたらその回はやめる。最初の回は長くなる（NOTION_SYNC.md §4.12 の要求の数、30 分で切れて続く）。
- **解決は 1 回だけ**：同期が解決にしたスレッドを Taylis の人が再開したら、Notion が返さなくても開いたまま（人の操作を毎回上書き
  しない）。§34.3-8 の「Taylis で誰も返信していなければ」に加えた。
- **再開**：§34.3-8 に無い。Notion で解決を戻すとまた返るので、同期が解決にしたものに限って再開する。
- **ページのメンションは題名の文字**：コメントはメッセージの書き方で、`[題名](page:…)` を文字のまま出すため。
- **作り直さない・直さない**：N2 と同じ考え（Taylis で消した・直したものは Notion の内容で戻さない）。1 件だけ Notion で消された
  コメントも Taylis では消さない（N10）。
- **未読の点**：移したコメントもほかのコメントと同じに数える（Notion の時刻なので、ページのコメントを前に読んだ人には出ない）。

**テスト**：pytest `tests/test_notion_sync_comments.py`（6）・`tests/test_notion_blocks.py`（+3）・`tests/test_notion_sync.py`（M220 の
2 つを直した）。偽の Notion（`tests/notion_fake.py`）にコメント（ページ・ブロック・プロパティ・返信・知らない人・添付・直す・解決・
403・ページの id でブロックのものも返す Notion）。

**残り**：管理画面（Desktop / Web）の回の報告に `comments` の数と新しい `dropped` の種類の名前を出す（今は符号のまま）。本物の
Notion で確かめる（NOTION_SYNC.md §4.8 の M227：ページの id がブロックのコメントを返すか、コメントでページの `last_edited_time` が
変わるか（変わらないなら、本文の変わらないページに後から付いたコメントは次の編集まで来ない）、インラインのコメントの `parent`、
`display_name`、`property_id`、解決と解決を戻したとき）。コメントの添付を移すこと（コメントにファイルを持たせる仕組みが無い）。

### 34.21 M229 のスマホ（ロールアップ・一意の ID・ファイル・ステータス：iOS・Android、2026-12-04）

§34.16.3 の形のとおり。**サーバ・API・束の変更なし**、移行・方言なし。プロパティの作成・設定（ステータスのグループ、ロールアップの
関係・先・計算、ID の接頭辞）はパソコンのまま（§34.1 G・§13.2 Q11）。文言は Desktop と同じ（未着手・進行中・完了、「グループが」
「グループが次以外」、「読めないページは数えていません」、「ファイルを追加」、「n 日」）。両 OS で規則と見え方を合わせた。

| 型 | カード（表・リスト・ボード・ギャラリー） | 行のページ | 編集 |
| --- | --- | --- | --- |
| ステータス | 選択肢のチップにグループの印（点線の輪＝未着手・半分＝進行中・満ちた輪＝完了） | 同じチップ | 選択肢をグループの見出し（印と「未着手 / 進行中 / 完了」）の下に並べて選ぶ。グループの無い選択肢（古いクライアント）は未着手の下（サーバと同じ） |
| 一意の ID | 「EQ-12」（接頭辞が空なら「12」） | 薄い色・等幅の数字 | 読むだけ |
| ファイル | ファイル名を「, 」で（iOS は 📎 の印付き） | ファイルのチップ（画像はサムネイル、ほかは種類のアイコンと名前）。押すと M223 のファイルと同じ開き方（iOS は写真のビューア・動画・文書の PDF・Quick Look / 共有、Android は `openAttachmentById`） | **編集以上**：行を押すと「ファイル」のシート / ダイアログ（ファイルと大きさ、× で外す、iOS は「写真を追加」「ファイルを追加」、Android は「ファイルを追加」（ドキュメントの選択）。上限の大きさは先に確かめる）。足すのは `POST /attachments` の後に今の id の後ろへ足して `PATCH …/props`、外すのは配列から抜く（空は `null`）。消えたファイルの id は書き戻さない（Desktop の `FilesEditor` と同じ）。外したファイルは答えを待たずに消える |
| ロールアップ | `result` で：数（`number_format` があればその書式、無ければ小数 4 桁まで）・割合（%）・日付（時刻は端末の時間帯）・日数・元の値（「, 」）。`partial` なら末尾に 🔒 | 数は等幅、元の値はチップ、`partial` は鍵のアイコン（「読めないページは数えていません」） | 読むだけ。`computed` に無ければ「空」（関係先を読めない） |

- **ボード**：`group_by.status_group` のボードは列の見出しが「未着手・進行中・完了・なし」（グループの色と印のチップ。古い版は「なし」が
  3 つだった）。カードの「◯◯へ移動」は、今の選択肢がそのグループにあればそのまま、無ければグループの最初の選択肢（選択肢の無い
  グループはグループの鍵を送り、サーバに任せる）。選択肢ごとのボード（`status_group` なし）は今までどおり、選択肢のチップに印が付く。
- **絞り込み**（M225 のシート）：ステータスに「グループが」「グループが次以外」（値は 3 つのグループから選ぶ。演算子を行き来すると値が
  グループ ↔ 最初の選択肢に変わる）、一意の ID は数の演算子と欄、ロールアップは読み方で（数・割合・日数は数、日付は相対の日付も、
  元の値は文字）、ファイルは「空 / 空でない」だけ。並べ替えにファイルは出さない（サーバの 400）。送る形は M221 のまま。
- **集計**（表の下の読むだけの行）：ロールアップの数はロールアップの書式（`result == percent` なら %、ほかは先の `number_format`）。
- **ギャラリーの絵**：`cover: "files"` のビューも今までどおり `covers: true` を送り、サーバが保存した `cover_prop_id` の最初の画像を返す
  （スマホの変更なし。テストで確かめた）。
- **オフライン**：最後に開いたデータベースの写し（`WikiDbKept` / `WikiDbSnapshot`）は `computed` も持つので、ファイル名・ロールアップの
  値もそのまま読める。

#### 34.21.1 iOS

- モデル（`Api/WikiDbModels.swift`）：`DbOption.group`、`DbProperty.status`・`uniqueId`（`DbUniqueIdInfo`）・`rollup`（`DbRollupInfo`）・
  `kind`・`isStatus`、`DbGroupBy.statusGroup`、`DbRow.computed`（`DbComputed`：`.files([DbFileRef])` / `.rollup(DbRollupValue)` /
  `.other`）。読めない形は `try?` で外す（そのプロパティは今までどおり空の読むだけ）。`snake` の変換で `content_type` などは
  `contentType` に読む（`JSONValue` に入れると入れ子の鍵が変わるので型で読む）。
- 規則（`WikiDb`）：`statusGroups`・`statusGroupName`（鍵付きの文言 `db.status.*`。「完了」のボタンの英語 "Done" と分けた）・
  `statusGroupColor`・`statusGroupOf`・`groupFirstOption`・`statusSections`・`uniqueIdText`・`rollupOf`・`filesOf`・`rollupList`・
  `rollupText`・`daysText`（キー「%lld 日間」、日本語の値は「%lld 日」）・`fileIds`・`filesValue`。`text`・`card`（📎 の `symbol`）・`groupName`・`groupOption`・
  `boardValue`・`applying`（ファイルを外すと `computed` からもすぐ外す）を広げた。`DbQueryRules`：`family(prop)`・`ops(prop)`・
  `groupOps`、`newCondition`・`withOp`・`sortable`・`aggregateText`。
- 画面：`UI/WikiDbCells.swift`（新しい。`DbStatusMark`・`DbUniqueIdText`・`DbRollupValueView`・`DbFileChip`・`DbFileChips`・
  `WikiFilesEditor`）、`UI/WikiDatabaseViews.swift`（`DbOptionChip` の印、カードの 📎、行のページの値と記号（Σ・指紋・クリップ・点線の
  輪）、閲覧の人もファイルのチップは押せる、ステータスの選び方、`.pageFileViewer`）、`UI/WikiDbQueryViews.swift`（「グループが」の値、
  プロパティごとの演算子）。
- 文言（`Localizable.xcstrings`、足しただけ）：`db.status.todo / doing / done`、「%lld 日間」（日本語の値は「%lld 日」、英語は複数形、中国語は「n 天」）、「ロールアップ」「グループが」
  「グループが次以外」「読めないページは数えていません」「ファイルはありません」「アップロード中…」「行を読める人は、ここのファイルも
  読めます。」。ほかは既存のキー（「ステータス」「ファイル」「写真を追加」「ファイルを追加」「%@ を外す」「完了」「開く」）。
- 直したこと：表の集計の `date_range` の「n 日」が英語で "Day n"（月の日の「%lld 日」のキーを借りていた）になっていた → 「%lld 日間」。

#### 34.21.2 Android

- モデル（`api/WikiDbModels.kt`）：`DbOption.group`、`DbProperty.status`・`uniqueId`（`DbUniqueId`）・`rollup`（`DbRollup`）、
  `DbGroupBy.statusGroup`、`DbRow.computed`（`Map<String, JsonElement>`。鍵は名前の変換を受けないので `content_type` のまま読む）。
- 規則：`sync/WikiDbTypes.kt`（新しい。`DbFileRef`・`DbRollupValue`、ステータスのグループ・印・最初の選択肢・`sections`・`isGroupKey`・
  `moveOption`、`uniqueIdText`、`filesOf`・`fileIds`・`filesValue`・`applyFiles`、`rollupOf`・`rollupList`・`rollupText`）。
  `WikiDb`（`EDITABLE` に files、`cellText`、`applyLocal`、`DbCellContext.days`）、`WikiDbViews`（`groupLabel`・`groupColor`・
  `groupMark`・`moveSet`、`DbGroupWords.statusGroup`）、`WikiDbQuery`（`family(prop)`・`ops(prop)`、ファイルの演算子、`sortable`、
  `newCondition`・`withOp`、集計の書式）。
- 画面：`ui/DocDbCells.kt`（新しい。`DbStatusMark`（Canvas で点線の輪・半分・満ちた輪）・`DbRollupValueView`・`DbFileChip`（サムネイルは
  セッションで取って縮めて描く）・`DbFileChips`・`DbFilesDialog`・`DbUniqueIdText`）、`ui/DocDatabase.kt`（`OptionChip` の印、グループの
  見出しの印、行のページの値、セレクトのダイアログのグループの見出し、ファイルのダイアログ）、`ui/DocDbQuery.kt`（「グループが」の値、
  プロパティごとの演算子）。
- 文言（`strings_docs_db.xml`、ja / en / zh-Hans）：`docs_db_status_*`、`docs_db_op_group_is(_not)`、`docs_db_rollup_partial`、
  `docs_db_file`・`docs_db_open_file`・`docs_db_no_files`・`docs_db_remove_file`・`docs_db_uploading`・`docs_db_add_file`・
  `docs_db_files_readers`。

#### 34.21.3 設計からの違い・決めたこと

- **ファイルの追加と外すをスマホでも**（§34.16.3 の「安ければ」）：既存の添付のアップロード（iOS の `uploadAttachment(fileAt:)` / 写真の
  JPEG 化、Android の `uploadAttachment(uri)`）とマスの書き込み（同じ op id でやり直し）をそのまま使えたため。開くのは M223 の口。
- **ロールアップの 🔒 はカードでは文字の末尾**（行のページはアイコン）：カードの行は文字だけなので。数は言わない（§34.16.1）。
- **ステータスの見出しの名前は Desktop の文言**（To-do / In progress / Complete、未开始 / 进行中 / 已完成）。iOS は「完了」のボタンと
  キーを分けるために鍵付きにした。
- **Android のカードは文字のまま**（ステータスの印・ファイルのチップは行のページと見出しだけ）：今までのカードが文字の行のため。
- 端末でのファイルの PDF のサムネイル・動画のポスターはチップに出さない（種類のアイコン。押せば M223 のビューア）。
- **iOS の日数のキーは「%lld 日間」で、日本語の値を「%lld 日」にした**：カタログの「%lld 日」は月の日（英語 "Day n"）のキーで、
  鍵付きの文言（`db.days`）は `LocalizationTests` の書式の確かめ（キーの引数と訳の引数が同じ）に合わないため。表示は Desktop と同じ「n 日」。

#### 34.21.4 テスト

- XCTest `WikiDbTypesTests`（18、5 つのクラス）：型ごとの API の形（ステータスの `status` と選択肢の `group`、`unique_id`、ファイル、
  ロールアップの `rollup` と `computed` の `{value, partial}` / `FileRef[]`、読めない形を外す）とオフラインの写しの往復、ギャラリーの
  `cover: "files"` が絵を頼む、「EQ-12」と接頭辞なし、ロールアップの読み方（円・小数 4 桁・%・日付と時刻の時間帯・日数・元の値と 🔒・
  空）、ファイルのマスの文字・カードの 📎・サムネイルの道、型の名前と記号、ステータスのグループの名前とチップ・選択肢のグループ分け・
  カードの移動の値、偽のサーバでグループでまとめたボード（3 つの列と「なし」の名前、移動で `{"st": "o4"}`、読み直して「完了」に）、
  演算子（ID・ロールアップの読み方・ファイル・ステータスの「グループが」）と絞り込める / 並べ替えられるプロパティ、新しい条件と
  演算子を変えたときの値、問い合わせの JSON（M221 の形、値の無い条件は送らない）、保存したビューの「グループが」の読み戻し、
  ロールアップの集計の書式、日数とグループの名前の 3 か国語、ファイルの id の足し引き・消えた id を落とす・外すとすぐ消える、行のページの書き込み（偽のサーバ）。
  `DbQueryRulesTests`・`WikiDbCardTests`・`WikiDbModelTests` もそのまま通る。XCTest 全体 1,828（スキップ 6。自分で作って消したシミュレータで、署名あり。`CODE_SIGNING_ALLOWED=NO` ではキーチェーン・App Group のテストが落ちる）。
- JUnit `WikiDbTypesTest`（12）：iOS と同じ範囲（形とオフラインの写し、ID、ロールアップ、ファイルのマスと書き込み（`RowSession`）、
  ステータスのグループの名前・色・印・移動の値、グループでまとめたボードの移動（`DatabaseSession`）、演算子・新しい条件・値、
  絞り込みの JSON、集計の書式、`computed` が他のマスの変更で残る）。JUnit 全体 1,806（スキップ 1）、lint と assembleDebug も通る。
- iOS はシミュレータの使い捨てのスナップショット（オフラインの写しの行のページ（ライト / ダーク）・カードとステータスのグループの見出し・
  ステータスの選び方・ファイルのシート）で見た（コミットしていない。カードの 📎 と名前の間が広すぎたのを詰めた）。Android の
  エミュレータ、使い捨てのサーバにつないだ確認はしていない（下の「残り」）。

**残り**：使い捨てのサーバにつないだ実機・エミュレータでの確認（ファイルの追加は単体テストまで）。ロールアップの先・関係先の
プロパティの設定はパソコン。数式（M232）。

### 34.22 M231 の実装（タイムライン：サーバ・3 端末、2026-12-04）

§34.3-12 のとおり（利用者の決定は §34.6 のすべて推奨どおり）。**移行なし**（ビューは `wiki_databases.views` の JSON）、方言なし、
新しいエラーコード・イベントなし（`wiki_invalid_view` 400・検証の 422・`page_edit_restricted` 403・`wiki_page_locked` 409 のまま）。
OpenAPI と Desktop の型を作り直した。依存は増やしていない（帯・目盛り・矢印は手で描く SVG）。

#### 34.22.1 ビューと問い合わせの形（すべて `/api/v1`）

**ビュー**（`ViewIn` / `ViewOut`。DATA_MODEL.md `wiki_databases.views`）：

```json
{
  "id": "v3k9q2ab", "name": "研究計画", "type": "timeline",
  "date_prop_id": "start", "end_prop_id": "end", "zoom": "week", "arrows_by": "blocked",
  "group_by": {"prop_id": "stage", "date_unit": null, "hidden": [], "hide_empty": false, "status_group": false},
  "columns": [{"prop_id": "title", "hidden": false}, {"prop_id": "owner", "hidden": false}, {"prop_id": "note", "hidden": true}],
  "sort": [], "filter": null, "calcs": {}, "cover": "body", "card_size": "medium", "cover_prop_id": null
}
```

| 項目 | 値 | 意味 |
| --- | --- | --- |
| `type` | `timeline` | 足した |
| `date_prop_id` | 日付・作成日時・更新日時のプロパティ | 帯の始まり（終わりのある日付ならその終わりまで） |
| `end_prop_id` | 別の日付・作成日時・更新日時のプロパティ \| `null` | 帯の終わり（Notion の「開始日と終了日を別にする」）。その日付の終わり（無ければ始まり）まで。`null` は始まりの日付の終わり |
| `zoom` | `day` \| `week` \| `month` \| `quarter` \| `null` | 横の目盛り。`null`・省くと `month`（保存は `month`） |
| `arrows_by` | このデータベース**自身への**関係 \| `null` | 依存関係の矢印：行の関係が指す行（先行する行。Notion の「ブロック元」）から、その行へ |
| `group_by` | 表と同じ（§25.1） | 段（レーン） |
| `columns` | 今までどおり | 見せるプロパティが帯の題名の後ろに出る（帯の日付と矢印の関係は重ねて出さない） |

- **検査**（`dbschema.check_timeline`、400 `wiki_invalid_view`）：始まりが無い・日付でない、終わりが始まりと同じ・日付でない、
  矢印が関係でない・ほかのデータベースへの関係（`PUT` はデータベースの id で確かめる）。知らない `zoom` は 422。
- **保存の JSON**：3 つの鍵を持つのは**タイムラインだけ**（`ds.view_doc`）。ほかの種類の JSON は M231 より前と同じで、M222 の同期の
  指紋（`source_hash`）も変わらない（変わると同期が「Taylis で直した」と取り違える）。API はほかの種類にも 3 つを `null` で出す。
- **古い端末の保存**：`PUT` で 3 つの鍵を**送らなかった**ときは保存してある値を残す（M231 より前の Desktop がビューの名前を変えると、
  知らない鍵を送らないため。M222 の API に出さない鍵と同じ考え）。送れば変わる（`null` で消す）。
- **スキーマの変更**：プロパティを消すと `end_prop_id`・`arrows_by` は `null`、始まりを消すと `date_prop_id` が `null`（画面は「日付の
  プロパティが要ります」、カレンダーと同じ）。型を変えて日付でなくなれば同じ。矢印の関係を別の型・別のデータベースへの関係にすると
  `null`。
- **問い合わせ**：`RowQuery.range` に `end_prop_id`（省く・`null` は今までどおり）と `undated`（省く・`null`・`false` は今までどおり）を
  足した。行の帯は `dbschema.row_span`：始まりの日付の最初の日から、`end_prop_id` の終わり（無ければ始まり）まで。終わりの日付が空か
  始まりより前なら始まりの日付だけの帯。窓 `[start, end]` に触れる行を返し、`undated: true` は始まりの無い行も（ビューの並びのまま
  混ぜて）返す。終わりが同じ・日付でない・無いプロパティは 400。カレンダーの `range` は変わらない（新しい鍵を送らないので、M231 より前の
  サーバでも同じ）。
- **権限**：ビューの作成・変更は今までどおり編集（M144）、ページだけのビューは M222。帯を動かすのは `PATCH /wiki/rows/{id}/props`
  （編集、1 回の書き込みで始まりと終わり）。ロックした行は 409 `wiki_page_locked`（画面は戻してエラーを出す）。ロックした
  データベースの行は動かせる（M157、Notion と同じ）。

#### 34.22.2 Desktop / Web

- `ui/DbTimeline.tsx`（画面）と `ui/dbTimelineLayout.ts`（React を使わない計算：窓・目盛り・帯・書き込み・矢印・予定の一覧）。
  `DatabaseView.tsx` は窓の中心の日（最初は今日）と `range`（`end_prop_id`・`undated: true`、1,000 行）を持ち、書き込みと新しい行を渡す。
- **目盛り**：1 日の幅は日 36 px・週 14 px・月 4 px・四半期 1.6 px。窓は日 126 日・週 364 日・月 1,092 日・四半期 2,548 日（どれも横
  4,000〜5,000 px）で、見ている日の 3 分の 1 手前から（日・週は月曜、月は 1 日、四半期は四半期の 1 日から）。見出しは 2 段（日・週の
  目盛りは上に月、月・四半期は上に年）。日の目盛りは土日を薄く塗る。今日は赤い縦線。横にスクロールして端の半画面に近づくと、その
  日を中心に次の窓を問い合わせ、同じ日が同じ所に来るように置き直す。「‹ 今日 ›」（画面の 8 割ずつ）、「日・週・月・四半期」（ビューの
  下書き。「ビューを保存」で保存）。
- **帯**：題名と見せるプロパティ（「設計 · 加納 · 実験」）。帯が狭ければ（56 px 未満）右に出す。`<title>` に名前と期間。
  **ドラッグ**：帯の中は両端ごと移動（2 つの日付なら両方）、端の 8 px は始まり・終わりだけ（反対の端を越えない。1 日の日付を前に
  伸ばすと範囲になり、範囲を 1 日に縮めると終わりを消す。時刻は時刻のまま）。動かす間は帯がその場で動き、4 px 未満はクリックで
  行を開く。書き込みは 1 回（`PATCH …/props` に 2 つのマス）、画面はすぐ動かし、答えで置き換える。通知に「「設計」の日付を変更
  しました」と「元に戻す」（前の値を書き戻す）。
- **キーボードとアクセシビリティ**：帯は Tab で届くボタン（読み上げは「設計（2026/12/01 → 2026/12/05）」と使い方）。Enter・Space で
  開く、← → で 1 日動かす、Shift + ← → で終わり、Option（Alt）+ ← → で始まり。続けて押した分は 0.6 秒止まってから 1 回だけ書く
  （版を増やしすぎない）。左の列は行の題名（押すと開く）と段の見出し（押すと閉じる / 開く、件数は帯のある行）。
- **新しい行**：各段の下の「＋ 新規」の行。空いた日の上をドラッグするとその期間の新しい行（段の値も入れる：ボードの「＋」と同じ
  `groupValue`）、「＋ 新規」を押すと今日の 1 日の行。作ると開く。
- **依存関係の矢印**：`arrows_by` の行から行へ、帯の終わりから次の帯の始まりへ折れ線（右・縦・右）。先行する行が終わる前に始まる
  ものは赤（Notion と同じ）で、回り込んで描く。読める行で、どちらの帯も描いているときだけ（閉じた段・窓の外は描かない）。
- **日付なし**：右上の「日付なし（n）」に始まりの無い行。押すと開く、「今日に置く」は今日の 1 日を書く（編集の人）。
- **レイアウト**（`DbViews.tsx` の `LayoutButton`）：タイムラインのときだけ上に「開始日」「終了日」（「開始日のプロパティの終わり」か
  別の日付）「依存関係の矢印」（このデータベース自身への関係。無ければ「関係のプロパティを足すと…」）。下は今までの段（グループ）。
  新しいビューの ＋ に「タイムライン」（日付のプロパティが無ければ押せない）。新しいタイムラインは最初の日付・月・帯は題名だけ。
- **動かせないとき**：閲覧の人、始まりか終わりが作成日時・更新日時（自動で入るため）。押すと開くだけで、端・新規の行・「今日に
  置く」を出さない。書き込みが断られたら（ロックした行など）エラーを出して読み直す。
- **狭い画面**（Web の電話幅）：帯の代わりに予定の一覧（スマホと同じ、§34.22.3）。行の横は「12/1 → 12/5」（今年でなければ年も）。
- Notion の同期の報告（`NotionSync.tsx`）に「日付のプロパティの無いタイムライン（表にした）」と、外したタイムラインの設定の文言
  （カレンダーの `view:calendar_without_date` も同じく）。
- i18n（ja / en / zh-Hans）：`docs.db.timeline`、`docs.timeline.*`、`notionSync.dropped.view.*`・`view_option.*`。

#### 34.22.3 スマホ（iOS・Android）

- **予定の一覧**：始まりの日付で並べ、週（目盛りが日・週のとき。月曜から）か月（月・四半期のとき）ごとの見出しの下に、行の題名と
  「12/1 → 12/5」。行は始まる週 / 月に 1 回だけ（複数の段の行も 1 回）。今日にかかる見出しは強調。今日より前に終わった週 / 月は
  最初は畳んで「以前の行を表示（n）」（押すと出る）。始まりの無い行は最後の「日付なし」。押すと行のページ（日付はそこで変える）。
  ドラッグ・矢印・段はパソコンだけ。
- **問い合わせ**：`range {prop_id, start: "1900-01-01", end: "2999-12-31", end_prop_id, undated: true}`（日付のあるすべての行と無い行、
  1,000 行ずつ、`grouped` は送らない：一覧は日付で並べるので段は使わない）。その場の絞り込み・並べ替え・🔍（M225）はそのまま。
  始まりのプロパティが無くなったビューは「このタイムラインの日付のプロパティがありません」と、ビューの行をそのまま読む。
- **新しい行**：「＋ 新規」は始まりの日付に今日を入れる（作成日時が始まりなら入れない）。
- iOS：`DbView` に `endPropId`・`zoom`・`arrowsBy`・`isTimeline`・`timelineByWeek`、名前「タイムライン」、記号
  `calendar.day.timeline.left`、`DbQuery.rangeEndPropId`・`rangeUndated`（`range` と一緒に、あるときだけ送る）、`WikiDb.timelineSpan`・
  `timelineAgenda`・`mondayOf`・`timelineHeading`・`timelineRangeLabel`、`WikiDatabaseModel.timelineProps`、画面は
  `WikiDatabaseScreen.timeline`。`groupProperty` はタイムラインで `nil`。文言は `Localizable.xcstrings` に 5 つ（en・zh-Hans）。
- Android：`DbView.endPropId`・`zoom`・`arrowsBy`、`DbRange.endPropId`・`undated`（あるときだけ送る）、`WikiDbViews.TIMELINE`
  （`kind`・名前・`queryOptions` は段なし・`groupProp` は null）、`WikiDb.timelineProps`・`timelineRange`・`timelineSpan`・
  `timelineAgenda`・`timelineByWeek`・`timelineRangeLabel`、`DatabaseSession` の問い合わせと新しい行、画面は `DocDatabase.kt` の
  `timelineItems`（「以前の行」の開閉はビューごとの畳みと同じ端末のメモリ）。文言は `strings_docs_views.xml`（ja・en・zh-Hans）。

#### 34.22.4 古い端末（コードを読んで確かめた）

- **iOS・Android（M231 より前）**：`type` を文字で持ち、知らない種類は表（カード）。`view_id` だけで問い合わせるので全行がカードに
  なる（M148 より後の端末は `group_by` があれば `grouped: true` で段ごとのセクション。サーバはタイムラインの段を表と同じく受ける）。
  `end_prop_id`・`zoom`・`arrows_by` は知らない鍵として読み飛ばす。名前の無いビューは「表」。M225 の「ビューを保存」は GET の JSON を
  そのまま送るので 3 つの鍵も残る（送らなくてもサーバが残す）。
- **Desktop（M231 より前の Tauri の版）**：知らない種類はタブの名前が「表」、中身は「カレンダーには日付のプロパティが要ります」の
  一文（落ちない。行は出ない）。名前を変えて保存しても 3 つの鍵はサーバが残す。Web はサーバと同じ版なので起きない。
- **M231 より前のサーバと新しい端末**：新しいアプリはタイムラインのビューを受け取らないので `range` の新しい鍵を送らない。カレンダーの
  `range` は今までどおりの形。

#### 34.22.5 Notion の同期

`importer/notion_views.py` の `_timeline`：Notion の timeline は**タイムライン**として移す（M222〜M229 は表にして `view:timeline` と
数えていた。数えるのをやめた）。表は NOTION_SYNC.md §4.10。

- `date_property_id` → `date_prop_id`（無い・日付でない → 表にして `view:timeline_without_date`）、`end_date_property_id` →
  `end_prop_id`（同じ・日付でない → 外して `view_option:end_date`）、`preference.zoom_level`（8 段階）→ `zoom`（hours・day → 日、
  week・bi_week → 週、month → 月、quarter・year・5_years → 四半期。ちょうど同じでないものは `view_option:zoom_<段階>`）、
  `arrows_by.property_id` → `arrows_by`（このデータベース自身への関係だけ。ほかは `view_option:arrows`）、`properties` → `columns`
  （帯に出すもの）、`group_by` → 段。左の表（`show_table: true`）と色分け（`color_by: true`）は持たない（`view_option:show_table`・
  `view_option:color_by`）。`center_timestamp` は読まない。
- 矢印の向き：Notion の `arrows_by` は「ブロック元」（先行する行）の関係として読む。「ブロック先」の関係を指していた場合は矢印が
  逆向きになる（本物の Notion で確かめること）。
- `_ViewResolver.database_id`（同期したデータベースの Taylis の id）で関係の先を確かめる。今までのビューの指紋は変わらないので、
  前の回に表にしたタイムラインは、Taylis で誰も変えていなければ次の回にタイムラインに置き換わる（変えていれば `views_edited`）。

#### 34.22.6 設計からの違い・足したもの（理由）

- **`range.undated`**：日付の無い行を「日付なし」に出すため（Notion にもある）。別の問い合わせにすると、保存した絞り込みが OR や
  グループを持つとき端末で AND を組めない（1 段まで）。窓の行と一緒に 1 回で返す。
- **左の表は作らず、見せるプロパティは帯に**（§34.3-12 は「左の表の `columns`」）：表のビューと重なり、狭い画面を圧迫するため。
  左の列は題名だけ。Notion の `show_table` は報告する。
- **スマホは週か月**（設計は月ごと）：ビューの目盛りに合わせた（日・週で見ている計画は週ごとが読みやすい）。全期間を一覧にし、
  前の分は畳む（窓で区切るとスクロールで続きが要る）。
- **新しい行は各段の「＋ 新規」の行で**（どこでも空いた所をドラッグ、ではなく）：行ごとに 1 段なので、空いた所は他の行の段に
  なるため。
- **`zoom` は `null` 可**（既定は `month`）：生成した TypeScript の型で既定値のある項目が必須になり、すべてのビューの写しに要るため。
  保存の JSON は `month`。
- **古い端末の保存で 3 つの鍵を残す**（§34.22.1）。
- **矢印は見えている帯どうしだけ**：窓の外の行は読んでいないため（スクロールすると出る）。
- キーボードの連打は 0.6 秒まとめて 1 回の書き込み、元に戻すは通知の「元に戻す」（ほかの画面と同じ形）。

#### 34.22.7 テスト

- server：`tests/test_wiki_db_timeline.py`（9：設定の検査（始まり・終わり・矢印・目盛り・作成日時）、自分への関係だけ（双方向も）、
  タイムラインだけが鍵を持つ（M231 より前の JSON と同じ）、2 つの日付の帯（純粋な関数）、窓（触れる行・`undated`・2 つの日付・
  終わりの範囲・終わりだけの行・不正な終わり）、段と古い端末の問い合わせ、スキーマの変更、古い端末の保存で鍵が残る、権限）、
  `test_notion_views.py` に `test_a_timeline`（種類・日付・終わり・目盛り 7 段階・矢印・段・帯のプロパティ・報告・表にする場合・
  保存の形）と今までの期待（タイムラインは表でなくなった、鍵の一覧）、`test_notion_sync_views.py`（Notion のタイムラインが四半期の
  タイムラインで移り、`view:timeline` を数えない）、`test_wiki_db_views.py`（知らない種類は `chart` で 422）。
- vitest `tests/dbTimeline.test.tsx`（15：窓・目盛り・帯・書き込み（移動・端・1 日・時刻・2 つの日付）・新しい行・元の値・矢印の
  道筋と赤・矢印にできる関係・予定の一覧・ビューの形と差分・新しいビュー、画面：問い合わせの形と帯・帯のプロパティ・今日の線・
  日付なし、ドラッグで移動と通知の「元に戻す」と端、クリックで開く・キーボードで 1 回の書き込み、空いた日のドラッグと「新規」と
  「今日に置く」、段と矢印（赤）と閉じた段、目盛りとレイアウトと「ビューを保存」、閲覧の人と作成日時、2 つの日付・日付の無い
  タイムライン、狭い画面の予定の一覧）、`notionSync.test.tsx` に報告の文言。
- XCTest `WikiDbTimelineTests`（3：ビューの鍵と古いサーバ・名前と記号・段なし、帯と予定の一覧（週・月・1 回だけ・日付なし・前の
  分・見出し・期間の文字）、問い合わせの JSON と新しい行の日付・作成日時・プロパティが無いとき・カレンダーの `range` は今まで
  どおり）、`WikiDbViewTests` の名前の無いビュー。
- JUnit `WikiDbTest` に 3（ビューの鍵と古いサーバ・`timelineProps`・窓・帯、予定の一覧と期間の文字、`DatabaseSession` の問い合わせと
  新しい行と送る JSON）、`WikiDbViewsTest` の名前と種類。
- 全体（M228・M234 の後に積み直して）：pytest 2,449（M229 の性能のテスト 1 つが全体の実行の負荷で落ち、単独では通る）、ruff・
  ruff format・mypy、vitest 4,438・tsc・vite build、XCTest 1,838（スキップ 6）、JUnit 1,818（スキップ 1）・lint・assembleDebug。
- ブラウザ：使い捨てのページ（偽の API の `DatabaseView`、コミットしていない）を Vite（1431）とヘッドレス Chrome で、週・日・月の
  段つき（ダーク）・狭い画面の予定の一覧を見た（帯のラベルに帯自身の日付が重なっていたのを外し、狭い画面の期間を短くした）。
  使い捨てのサーバ・シミュレータ・エミュレータの画面では見ていない。

#### 34.22.8 残り

- サブアイテム（§34.3-12 のとおり要望が出てから）、左の表（`show_table`）、色分け、日付なしの行を帯の上へドラッグして置く、
  目盛りの上の段の名前を左端に留める、5,000 行の帯を見えている分だけ描く（今は全部描く。研究室の規模では十分）。
- スマホで帯を描く・ドラッグする（今は予定の一覧）。
- 本物の Notion で `arrows_by` の向き（§34.22.5）とタイムラインの移り方を確かめる。
- 使い捨てのサーバ・実機での目視（Desktop・iOS・Android）。

### 34.23 M234 の実装（PDF と HTML の書き出し：Desktop / Web、2026-12-04）

§34.3-15 のとおり。**サーバの変更なし**（新しいエンドポイントなし。サーバに 4 つ目の描画を作らない）、移行・方言なし。スマホは今の
「本文をコピー」のまま。

#### 34.23.1 メニュー

- ページの ⋯ の「Markdown で書き出す」をやめ、「書き出し」の下に「PDF（印刷）」「HTML」「Markdown」をまとめた（Markdown は今までどおり
  サーバの `GET /wiki/pages/{id}/export`、1 ページ）。子ページのあるページには「子ページも含める」（チェック。この画面だけで保存しない。
  PDF と HTML に効く）。
- データベースのページ（最初のビューの行の表）と行のページ（プロパティの表を本文の上に）でも出す。書き出す本文は画面のもの（保存前の
  編集も入る）。書き出しの間は「書き出しを準備しています…」。

#### 34.23.2 描画（`ui/docExportHtml.ts`）

読む画面（`CanvasBody`）と同じ構文解析（`parseBlocks(…, { canvas: true })`）から、静的なマークアップを作る純粋な関数。印刷と HTML の
ファイルが同じものを出す。

| ブロック | 書き出し |
| --- | --- |
| 見出し | `h2`〜`h5`（題名だけが `h1`）、アンカー付き。`[[toc]]` はそのアンカーへのリンクの列 |
| 段落・箇条・番号・引用・表・区切り | 読む画面と同じ形（段落の間の空き、箇条の 3 段の印、番号の `start`、表の揃え） |
| コード | 言語の名前付きの `pre`（画面では横に流れ、印刷では折り返す） |
| 数式 | KaTeX の MathML（CSS とフォントが要らない。高さの上限は `MathView` と同じ確かめ）。描けなければ元の TeX |
| タスク | 箱（済みは ✓ と取り消し線）。押せない |
| 画像 | 幅（`#w=`）・揃え（`#align=`）・説明文。中身は data URI。含めない画像はカード、読めない画像は「表示できない画像」 |
| ファイルのブロック | 画像なら画像、ほかはカード（書いた名前・ファイルの名前・大きさ・「Taylis で開く」（そのページのリンク）） |
| ブックマーク | カード（アプリが持っていたリンクのプレビューの題名、無ければホスト名）と URL。許可した提供元の埋め込みは提供元の名前と URL（iframe は作らない） |
| コールアウト | アイコンと 9 色 |
| トグル | いつも開いた `<details open>`。トグル見出しは見出し（`[[toc]]` が届く） |
| データベースの埋め込み | 題名・ビューの名前・見せている列・最初の 50 行の表と「ほか n 行（Taylis で表示）」。読めなければ「アクセスできないページ」（名前は出さない）。データベースでないページはそのページのリンク |

- 行内：太字・斜体・取り消し・`==印==`・コード・メンション（名前）・グループ・数式・カスタム絵文字（画像は data URI、文字の絵文字は
  その色のピル）・`page:` と `<サーバ>/p/<id>` のリンク（**書き出しに入ったページはアンカー、ほかは今の題名の文字、読めないページは
  「アクセスできないページ」**）・ページのファイルへのリンク（📎 と名前）・http(s) のリンク。
- 上にカバー（`cover_offset` の位置）・アイコン・題名・「最終更新：だれ · いつ」。子ページを含めたときは、各ページの下に「サブページ」
  （アンカー）、子ページの上に親の題名の列。
- **出さないもの**：ボタン・ハンドル・コメントの印・気配・横の目次・バックリンク・編集の道具。コメントは本文の外（§34.11）なので
  入らない。
- 見た目：読む画面（app.css の `.body` と `CanvasBody` のクラス）に合わせた CSS（`DOC_CSS`）を `.taylis-doc` の中だけに効かせる（印刷の
  画面がアプリのほかを変えない）。**いつもライト**（中ではアプリの色のトークンもライトの値にする）。M157 のフォント（セリフ・等幅）と
  小さな文字を守る。
- 安全：文字はすべてエスケープし、`href` を付けるのは http(s) と mailto だけ（`javascript:` などは文字のまま）。HTML のファイルは
  `<script>` なし、CSP `default-src 'none'; img-src data:; style-src 'unsafe-inline'`（開いても外に何も要求しない）。

#### 34.23.3 集める（`ui/docExportCollect.ts`）

既存の API だけを使う。読めなかったものはその部分だけを置き換える（全体のエラーにしない）。

- **子ページ**：`GET /wiki/pages/{id}` の `children` を深さ優先で（ページとデータベース。行・テンプレート・ゴミ箱は除く）、**1 回に
  100 ページまで**。超えた分は「ページが多いため、ほか n ページ（とその下）は含めていません」。読めなくなった子ページは飛ばす。
- **画像**：メタはアプリのキャッシュ（`attachmentMeta`）、バイトは表示用の大きさ（`/display`、2048 px）→ 元（HEIC の元は使わない）→
  （HEIC は）サムネイルの順。**HTML は 1 枚 5 MB・合計 20 MB まで**の data URI、超えるものはカード（名前・大きさ・「大きいため、この
  書き出しには含めていません」）。印刷は 1 枚 50 MB・合計の上限なしで、data URI ではなくオブジェクト URL（印刷の画面を外すときに解放）。
  画像でないファイルはメタだけ（バイトは取らない）。
- **データベース**：埋め込みは `GET /wiki/databases/{id}?view=` と `POST …/query`（`view_id`・`limit: 50`・`grouped: false`。保存した
  ビューの並べ替えと絞り込み）。列はビューの `columns` の順で隠したものを除く。マスは `wikiDb.cellText`（ステータス・ロールアップ・
  一意の ID・ファイルの名前も）。データベースのページは最初のビューを 1,000 行まで。行のページは `GET /wiki/rows/{id}` のプロパティ。
- **リンク先の題名**：木にあるもの、無ければ `POST /wiki/pages/resolve`（200 ずつ）。答えに無いものは読めないページ。
- カスタム絵文字の画像（2 MB まで）、数式があれば KaTeX。ブックマークの題名はアプリが持っていたプレビューだけ（書き出しのために外に
  要求しない）。

#### 34.23.4 PDF（印刷）と HTML（`ui/DocExportMenu.tsx`）

- **PDF**：同じマークアップを `<body>` の最後の印刷用の要素（`#doc-print-root`）に描き、画面では隠し、印刷のときはそれだけを出す
  （`body > *:not(#doc-print-root)` を隠す。`LendingLabels.tsx` と同じ形）。画像が読み込まれるのを待って（8 秒まで）、`document.title`
  をページの題名にしてから `window.print()`。Web と Windows（WebView2）はブラウザの印刷ダイアログ、Mac のアプリは Tauri が
  `window.print` を `plugin:webview|print`（ネイティブの印刷パネル）に送る。**そのため `capabilities/default.json` に
  `core:webview:allow-print` を足した**（既定の権限に無く、Mac では何も起きなかった。M173 のラベルの印刷も同じ道）。「PDF として保存」は
  ダイアログ / パネルの機能。印刷が終われば（`afterprint`）要素を外し題名を戻す。Mac のパネルは `afterprint` を送らないので、次の書き出し
  かページを閉じるまで残る（画面では見えない）。
- **印刷の規則**（`DOC_PRINT_CSS`）：A4、余白 16 / 15 / 18 mm、下にページ番号「n / 全体」（余白のボックスを描くエンジンだけ：
  Chromium 131 以降。WebKit は出ない）。ブロック（コールアウト・画像・カード・コード・引用・箇条の項目・表の行・数式・カバー）の中で
  改ページしない（1 ページに入らない長いものは切れる）、見出しの直後で改ページしない、コードは折り返す、表はページの幅に収まるよう
  折り返す、画像は 230 mm まで、子ページは新しいページから。ダークのテーマでも用紙は白（印刷の間は `color-scheme: light`）。
- **HTML**：同じマークアップに CSS（印刷の規則も）を入れた 1 つのファイル。名前は題名（ファイル名に使えない文字は `_`）＋ `.html`。
  保存はほかのダウンロードと同じ `saveFile`（アプリはダウンロードのフォルダか保存のダイアログ、Web はブラウザのダウンロード）。
- 書き出しのコードは別のチャンク（最初の書き出しで読む）。

#### 34.23.5 設計からの違い・決めたこと

- **「20 MB を超えれば ZIP」（§34.3-15）はやめた**：ZIP を作る依存を足さず、画像は 1 枚 5 MB・合計 20 MB までを data URI にし、超える
  ものは名前と大きさのカードと「Taylis で開く」にした。いつも 1 つのファイルのまま開けることを優先。
- **描いた DOM を写すのではなく、同じ構文解析から静的なマークアップを作る**：読む画面の DOM はボタン・後から読む画像・効果で読む
  データベースの行・Tailwind のクラスでできていて、写すには読み込みの完了を待ち、クラスの CSS を拾い集める必要がある。純粋な関数に
  すれば印刷と HTML が同じものを出し、ブロックごとにテストできる。CSS は読む画面に合わせた部分集合を手で書いた。
- データベースの埋め込みはビューの種類（ボード・カレンダー・ギャラリーなど）によらず行の表。
- Markdown の書き出しは今までどおり 1 ページ（サーバ）。子ページを含めた Markdown は作らない。

#### 34.23.6 テスト

- vitest `docExport`（14）：すべてのブロック（見出しのアンカーと `[[toc]]` のリンク、行内の印、箇条の入れ子、番号、引用、タスク、
  コードと言語、数式の MathML、表の揃え、区切り、画像の幅・揃え・説明、ファイルのカード、提供元の埋め込みとブックマークのカード、
  コールアウトの色、開いたトグルとトグル見出し、データベースの表と「ほか n 行」）とアプリの部品が無いこと（ボタン・入力・iframe・
  `data-line`・コメントの印・SVG・スクリプト）；エスケープ（題名・本文・コード・alt、`javascript:` に `href` を付けない、ファイル名）；
  CSP・インラインの CSS・印刷の規則（A4・ページ番号・改ページ・折り返し・印刷の画面の出し入れ）；フォント・小さな文字・カバー、
  大きい画像・読めない画像とファイル；子ページ（アンカー・題名の文字・読めないページ・「サブページ」・上限の文）；カスタム絵文字・
  データベースのページ・行のプロパティ；集める（表示用の大きさを先に、上限を超える元は頼まない、合計の上限、印刷はオブジェクト URL
  と解放、深さ優先で行とテンプレートを除く・100 ページ、含めないときは読まない、埋め込みのビューの問い合わせ・列・文字、題名の解決と
  読めないページ、読めない埋め込み、data URI）；メニュー（3 つと「子ページも含める」、HTML の保存（子ページ込み）、Markdown、PDF の
  印刷の画面と `window.print`、`afterprint` で外れる）。
- vitest 全体 4,413（スキップ 2）、`tsc --noEmit`、`vite build`、`cargo check`（capabilities の確かめ）が通る。
- 目で見た（コミットしていない）：すべてのブロックと子ページ 1 つのサンプルを Chrome（ヘッドレス）で PDF にして各ページを画像で確かめた
  （A4・ページ番号・トグルが開く・コードの折り返し・表・画像・子ページが新しいページ・セリフ体と小さな文字）。ビルドしたアプリの
  CSS をダークのテーマで読んだページでも印刷の画面を確かめ、アプリが隠れること、用紙が白いこと（最初は余白が黒かった →
  `color-scheme: light` で直した）を見た。

**残り**：Mac のアプリ（WebKit のネイティブの印刷パネル）と Windows のアプリ（WebView2）での印刷は目で確かめていない（Mac は権限を
足したのでパネルが開くはず。WebKit は `@page` の余白のボックスを描かないのでページ番号は出ない）。実際のサーバにつないだ書き出し
（画像の取得）は単体テストまで。

### 34.24 M233 の実装（日付のメンションとリマインダー：サーバ・3 端末、2026-12-04）

§34.3-14 と §34.6（利用者の決定：すべて推奨どおり）のとおり。**方言の変更**（3 端末の字句解析と共通のケース）と移行 0148。

#### 34.24.1 書き方（`apps/shared/inline-format.json` の `date_mention` が 3 端末とサーバの契約）

| 書き方 | 意味 |
| --- | --- |
| `<@date:2026-12-04>` | 日付だけ。暦の日で、時間帯で動かない（だれが読んでもその日） |
| `<@date:2026-12-04T15:00+09:00>` | 時刻つき。時と分と、書いたときのオフセット（いつも `+HH:MM` / `-HH:MM`）。読む人の時間帯の時刻で出す（日も） |

- 正規表現 `<@date:(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}[+-]\d{2}:\d{2})?)>` を行内のほかの書き方の**後**に試す（`<` で始まるのは
  `<@group:`・`<@uuid>`・`<!…>` だけで、どれもこれに当たらない。先に始まるコード・リンク・強調が取れば、その中の文字）。その後で値を
  確かめ、本当の日付（0001〜9999 年、月の日数、2028-02-29 は可で 2027-02-29 は不可）・時 0〜23・分 0〜59・オフセットの時 0〜14・分 0〜59
  でなければ**全体を文字のまま**。`Z`・秒・オフセットの無い時刻・範囲（`/`）・大文字・空白は文字。
- **キャンバスの方言だけ**（キャンバスとドキュメントのページ）。メッセージは文字のまま（`canvas: false` のケース）。
- 強調（`**…**` など）とハイライト（`==…==`）の中は文字（チップにしない）。エディタはチップに飾りを付けず、Notion の飾りも落とす。
  見出し・リスト・タスク・表のマス・トグルの題・コールアウトの中ではチップ。
- **チップの言葉**（`labels` の 27 ケース。`now`・`zone`・`locale` を与える純粋な関数）：読む人の日で「昨日・今日・明日」（en
  Yesterday / Today / Tomorrow、zh-Hans 昨天 / 今天 / 明天）、ほかは「12月25日（金）」（en `Fri, Dec 25`、zh-Hans 「12月25日（周五）」）、
  今年でなければ年を前（en は後ろ）に。時刻は `H:mm`（相対の言葉の後と英語は空白、全角の「）」の後は空白なし）。ほかの言語は日本語。
  曜日・月の表は各端末の手書き（OS の書式に任せると端末ごとに違う）。マウスを乗せる・読み上げは年と時刻までの全部の日付。
- **読む文字**（`reading`：サーバの `reading_text`（検索の抜粋・メンションの抜粋・AI・MCP）、スマホの抜粋、Desktop の見出しの一覧）：
  `2026-12-04`、時刻つきは書いた時計の `2026-12-04 15:00`。
- **古いアプリ**（M233 より前）：3 端末の字句解析は `<@` の後に UUID しか読まない（markdown.ts の `<@([0-9a-f-]{36})>`、
  MessageBodyView.swift・BodyTokenizer.kt も同じ）ので、`<@date:2026-12-04>` は**その文字のまま**見える（壊れたメンションやリンクに
  ならない）。古い見たまま編集（Desktop / Web と、スマホに同梱した束）は文字として読み、触らなければそのまま書き戻す。サーバの
  メンションの正規表現（`doctext/body.py`・`messages/mentions.py`）も人と取り違えない。iOS・Android の古い版で確かめたことは
  §34.24.4・§34.24.5。

#### 34.24.2 サーバ

- `app/core/doctext/dates.py`：値の確かめ（`parse`）・読む文字・本文の中の値（コードの外、繰り返しも数える）・その日付のある最初の行・
  日付が変わったときのずれ（`shift`：両方に時刻があれば時刻の差、ほかは日の差）。`blocks.reading_text` は日付を読む文字にする。
- **検索の索引**（移行 0148）：`BODY_SQL` に `<@date:`・オフセット・`>` を外す 3 つの選択肢を足し、`canvases_search_idx` と
  `wiki_pages_search_idx` を作り直した。「2026-12-04」で当たり、「date」「+09」では当たらない（テストで確かめた。時刻の `T15:00` は残る）。
  移行の式と `BODY_SQL` が同じことは `test_wiki_callouts.py` が確かめる（0148 の戻しは 0143 の式）。
- **リマインダー**（移行 0148、DATA_MODEL.md `reminders`）：`reminders.page_id`（`wiki_pages` へ CASCADE）・`mention`（チップの値）・
  `mention_state`（ok / orphaned）を足し、`message_id`・`channel_id` を NULL 可に。CHECK でメッセージかページのどちらか一方。
  **本文には書かない**（Markdown からは誰が置いたか分からない。§34.3-14）。

| メソッド | パス | 要求 | 応答 | 権限・エラー |
| --- | --- | --- | --- | --- |
| POST | `/wiki/pages/{id}/reminders` | `PageReminderCreate {mention, remind_at, note?}` | `ReminderOut`（201。同じ日付・時刻の pending があればそれを 200） | 読める人（ゲストも名前で共有されたページなら）。読めない・ゴミ箱・無いページは 404 `page_not_found`、日付でない値は 400 `invalid_date_mention`、head にその日付が無ければ 409 `date_mention_not_found`（端末は先に保存する）、1 分より前・1 年より先は 400 `remind_at_too_soon` / `remind_at_too_far`、開いたものが 200 件を超えれば 409 `too_many_reminders` |
| GET | `/reminders?include=page` | `include=page` を送る端末だけページのものも | `[ReminderOut]` | 本人のもの。ページを読めないものは出さない |
| DELETE | `/reminders/{id}` | — | 204 | 今までどおり（ページのものも） |

- `ReminderOut` に `page_id`・`page_title`（今の題名）・`mention`・`mention_state` を足し、`message_id`・`channel_id` を null 可に。ページの
  ものの `preview` は**その日付のある行の読む文字**（読むたびに作る。日付が本文から消えたら ""）。
- イベントは **`wiki.reminder.updated`**（形は `reminder.updated` と同じ。audience user）。`reminder.updated` にしなかったのは、M233
  より前の 3 端末が `message_id`・`channel_id` を必ずあるものとして読むため（iOS の Codable と Android の kotlinx は 1 行で一覧全体の
  読み込みが失敗する）。同じ理由で一覧も `include=page` のときだけ。
- **日付に付いて動く**（`reminders/page_anchors.py`。M226 のコメントの位置の考え方を軽くしたもの：位置ではなく値が錨）：ページの head
  が変わるすべての所（`wiki/service._set_body`：保存・マージ・版の復元・テンプレートの適用、Notion の取り込みと同期の上書き）で、同じ
  トランザクションで pending のものを：①新しい head に同じ値があればそのまま（orphaned なら ok に戻す。元に戻す・版の復元）、②ちょうど
  1 つの値が消えて 1 つの値が増えた（日付を直した）なら `remind_at` をその差だけずらして値を替える（過ぎた時刻になれば次の回に発火）、
  ③ほか（日付を消した・2 つ以上を同時に変えた）は `orphaned`。**orphaned も消さずに時刻に発火する**（黙ってリマインダーを失うより
  1 回多い方がよい。一覧に「本文から日付が消えました」、本人が取り消せる）。発火済み（fired）は動かさない。変わった行だけを本人へ
  `wiki.reminder.updated`。
- **発火**：今までのワーカー（`fire_due`）が、持ち主がページを読めるなら `fired`、読めなければ（ゴミ箱・共有を外された）`cancelled`。
  一覧も読めるものだけ（ゴミ箱から戻せば戻る）。ページを完全に消すと CASCADE。バッジ（`fired_count`）は一覧に出る fired を数える
  （メッセージのものと同じ）。
- **プッシュ**（PUSH_NOTIFICATIONS.md）：`kind = page`・`page_id`・題「リマインダー」・本文「（メモ — ）「題名」：日付のある行」・
  `collapse_key = reminder:<id>`。古いアプリもページを開く。DND 中は出さない、送る時点で読めなければ出さない。
- **Notion の同期**（NOTION_SYNC.md §4.4）：`mention.type = "date"` → `<@date:…>`（時刻は研究室の時間帯、Notion の `time_zone` が
  あればその時刻として読む、秒は落とす）。範囲は始まりだけで `date_range` に数える（`date_mention` は数えなくなった）。チップに飾りは
  付けない。コメント（メッセージの書き方）は今までどおり読める文字。変換の版を `5` にした（M233 の後の最初の回に同期済みのページを
  1 回読み直す）。
- MCP の道具の `list_reminders` は今までどおりメッセージのものだけ（`list_mine` の既定）。
- `apps/shared/errors.json` に `invalid_date_mention`・`date_mention_not_found`（3 端末とサーバの表を再生成）。OpenAPI と
  ws-events.json を再生成。

#### 34.24.3 Desktop / Web

| 所 | したこと |
| --- | --- |
| `ui/dateMentions.ts`・`ui/markdown.ts` | 値の確かめ・チップの言葉（`dateLabel`）・全部の日付（`dateTitle`）・読む文字。字句解析の `INLINE_CANVAS` の最後の選択肢と `Token` の `date`。見出しの一覧（`visibleText`）とプレーンテキストは読む文字 |
| `ui/DateChip.tsx`・`MessageBody.tsx`・`CanvasBody.tsx` | 読む画面のチップ（メンションと同じ色。リマインダーがあれば ⏰）。押すとパネル：全部の日付と、ドキュメントのページなら「リマインダー」（自分のもの（✕ で解除）・当日 9:00 / 前日 / 1 週間前、時刻つきならその時刻 / 15 分前 / 1 時間前 / 前日（過ぎたものは出さない）・「日時を指定…」）。キャンバス・履歴にはリマインダーを出さない |
| `ui/pageEditorSchema.ts`・`richMarkdown.ts`・`PageEditor.tsx` | 見たまま編集の `dateMention` ノード（行内の原子、飾りを取らない、`md` に元の書き方を持ち同じに書き戻す。**触らなければ同じバイト**：共通のケースの全部の文字列と docs/ のコーパスのテストに日付の行も入る）。`@` の候補：何も打たなければ先頭に「今日・明日・来週の月曜・日付を選ぶ…」、打てば言葉（日本語・かな・ローマ字・英語・中国語。ラテン文字は 2 文字から）で絞って人の後に、`@2026-12-25`（`@2026-12-25 15:00`）はその日付を先頭に。チップを押す（選んで Enter）とパネル：日付・時刻（「時刻なし」）を変えると値だけを替え、「リマインダー」は手元の編集を保存してから作る |
| `state/app.ts`・`api/client.ts`・`sync/engine.ts` | `GET /reminders?include=page`、`setPageReminder`・`pageReminders`、`wiki.reminder.updated` を `reminder.updated` と同じに。届いたリマインダーのデスクトップの通知はページの題名と行、押すとページ |
| `ui/RemindersView.tsx`・`MainScreen.tsx` | ページのものは 📄 と題名・行・「本文から日付が消えました」、押すとページ |
| `ui/docExportHtml.ts` | M234 の書き出しは全部の日付（後で読むので「明日」は使わない。書き出した人の時間帯と言語） |

ja / en / zh-Hans。スマホに同梱するエディタ（`npm run build:mobile-editor`）にもチップ・`@` の日付・パネルの日付と時刻が入る
（橋に API が無いのでリマインダーは出ない）。橋の契約は変えていない。

#### 34.24.4 iOS

- **字句解析**（`UI/MessageBodyView.swift`・`UI/CanvasText.swift` の `DateMention`）：トークン `.date`、キャンバスの方言の正規表現の
  最後の選択肢（組 30〜31）。数字は `[0-9]`（`NSRegularExpression` の `\d` はほかの数字も取る）。値の確かめ・読む文字・チップの言葉は
  手書きの先発グレゴリオ暦（0001-01-01 は月曜、1500-02-29 は日付でない）。`inlineText` は読む文字（見出しの一覧・トグルの題・コメントの
  ブロックの文字・ページ内の検索）。検索の抜粋（`CanvasSearch.swift`）と活動の抜粋（`Activity.swift`）も読む文字（古いサーバが記号のまま
  送っても）。
- **読む画面**：アクセントの色と薄い地のチップ（端末の時間帯と `UILanguage.shared`）、VoiceOver は全部の日付。見出し・リスト・表のマス・
  トグルの題でも。太字・コードの中・壊れた日付は文字。
- **リマインダー**：`ReminderOut` の `messageId`・`channelId` を任意にし `pageId`・`pageTitle`・`mention`・`mentionState` を足した。
  `GET /reminders?include=page`、`wiki.reminder.updated` は `reminder.updated` と同じ（一覧・届いたときの知らせ・バッジ）。一覧
  （`RemindersView.swift`）のページの行は 📄 と題名・行（メンションは名前、日付は読む文字、行が無ければ日付）・「本文から日付が消えました」、
  メニューは「ページを開く」、押すとページ。アプリの中の知らせは「⏰ メモ — 「題名」：行」、押すとページ。プッシュ（`kind = page`）は
  今までの `opensPage` でページを開く（通知の拡張の会話の通知は `message` だけなので変更なし）。
- **古い版での見え方**（前の正規表現で確かめた）：キャンバスとメッセージのどちらでも `<@date:…>` は文字のまま。古い版は `messageId` を
  必ずあるものとして読むので、ページのリマインダーが一覧に入ると一覧の読み込みごと失敗する。`include=page` を送らず
  `wiki.reminder.updated` を読み飛ばすので起きない（サーバの `include` と別のイベントの理由）。
- **テスト**：`InlineFormatFixtureTests.testDateMentions`（`date_mention` の全ケースと読む文字・メッセージは読まない・見出し / リスト /
  表 / トグルの題・全角とアラビア・インドの数字は文字）・`testDateMentionLabels`（27 と暦・読み上げ）、`SyncEngineTests` の
  `testM233PageReminderDecodesAndArrivesOnItsOwnEvent`、`ApiClientTests.testRemindersIncludePagesAndDecodeWithoutAMessage`。
  署名付きの全体の実行で 1,839（スキップ 6、失敗 0。自分で作って後で消したシミュレータ。52159A0C はほかの作業が使っていた）。
  使い捨てのスクリーンショットで、明日・今日 15:00・2027年1月5日（火）・12月10日（木）9:30・見出しと表のマスのチップ、リマインダーの行
  （消えた日付の行も）をライト / ダークで見た（コミットしていない）。

#### 34.24.5 Android

- **字句解析**（`ui/BodyTokenizer.kt`・`ui/DateMentions.kt`）：`BodyToken.DateMention`、キャンバスの方言の正規表現の最後の選択肢
  （組 30〜31）。数字は `[0-9]`（Android の ICU の `\d` は全角などほかの数字も取る。共通のケースに「全角の数字は文字」を足した）。
  値の確かめ・読む文字・チップの言葉（`label`）・全部の日付（`spoken`）は手書きの表。`visibleText`（見出しの一覧・目次・コメントの引用・
  ページの情報）と `dateReading(line)`（チェックリストの項目から作るタスクの題名と抜粋）は読む文字。
- **読む画面**（`MessageBody.kt` の `bodyInline`、`CanvasBody.kt`・`CanvasContainers.kt`）：メンションの色・やや太い字・薄い地のチップ
  （端末の時間帯と `L10n.language`）。チップのある文字は TalkBack の説明に全部の日付（段落・リスト・見出し・タスク・表のマス・トグルの題。
  コールアウトと引用は中身の再帰で）。
- **リマインダー**：`ReminderOut` の `messageId`・`channelId` を null 可にし `pageId`・`pageTitle`・`mention`・`mentionState` を足した。
  `GET /reminders?include=page`、`wiki.reminder.updated` は `reminder.updated` と同じ分岐。一覧（`RemindersPane.kt`）のページの行は
  📄 と題名・行・「本文から日付が消えました」、長押しは「ページを開く」、押すとページへ（戻ると一覧）。届いたときのアプリの中の知らせと
  端末の通知は「「題名」：行」、押すとページ。プッシュ（`kind = page`）は今までの道でページを開く。
- **古い版での見え方**（確かめた）：M233 より前の字句解析（キャンバスとメッセージの両方）は `<@date:2026-12-04>`・
  `<@date:2026-12-04T15:00+09:00>` を文字のまま（リンクにもメンションにもならない）。古い版は `include=page` を送らず
  `wiki.reminder.updated` を知らないので、ページのリマインダーは一覧に出ない。届いたプッシュ（`kind = page`）はページを開く。
- **テスト**：`InlineFormatTest`（`date_mention` の全ケースと読む文字・言葉の全ケース・どの行内でも読む・メッセージは文字・全角の数字）、
  `PageRemindersTest`（5：`message_id` が null の行の読み込み、知らせの行、`wiki.reminder.updated`（再送でも 1 回）、プッシュ、タスクの題名）。
  `./gradlew -q :app:testDebugUnitTest :app:lintDebug :app:assembleDebug` が通る（185 クラス 1,822 テスト、失敗 0、スキップ 1）。
- チップはスマホでは表示だけ（押してもパネルは出ない。見たまま編集（同梱の束）ではチップを押すと日付と時刻を変えられる）。

#### 34.24.6 設計からの違い・決めたこと（理由）

- **範囲の書き方は作らない**：§34.3-14 のとおり、Notion の範囲は始まりだけ（報告に数える）。
- **時刻にはオフセットが要る**（`Z`・オフセットなしは文字）：書き方を 1 つにする（3 端末とサーバの読み方が揃う）。Notion の UTC は
  研究室の時間帯に直して書く。
- **描画**：設計の「12月3日（木）」に、近ければ「昨日・今日・明日」、年が違えば年を足した（読む人の日と時間帯と言語）。
- **リマインダーは日付に付いて動き、消えても消さない**（設計は「`page_id`、`message_id` を任意に」まで）：M226 のように位置を持つ
  代わりに値を錨にした（1 つ消えて 1 つ増えたら日付を直したと読む）。消えた・どれか分からないときは `orphaned` にして発火は残す。
- **`wiki.reminder.updated` と `include=page`**：古い端末の一覧と同期を壊さないため（上）。
- **読む画面からもリマインダー**：ページを編集できない人（閲覧だけ）も自分のリマインダーは作れる（コメントと同じく読める人すべて）。
- **`@` の日付は何も打たないときだけ先頭**：人の名前を打ち始めて Enter を押した人に日付が入らないように（M155 のテストの「人が先」）。
- 「来週の月曜」は今週の月曜の次（月曜に開けば 7 日後）。

#### 34.24.7 テスト

- サーバ `tests/test_page_reminders.py`（9）：共通のケースの値と読む文字、値の確かめ・ずれ・コードの外、Notion の日付（Z・`time_zone`・
  範囲・コメント）、検索（日付で当たり date・+09 で当たらない）、API（個人・確かめ・200 の再送・include の無い一覧に出ない・イベントの
  種類・404 / 409 / 400）、本文と版が変わらない・日付を直すと付いて動く（日・時刻）・消すと orphaned・戻すと ok・2 つ同時は orphaned・
  版の復元、発火とプッシュ（`kind = page`・本文・`collapse_key`）、ゴミ箱で隠れ戻すと戻る・共有を外すと隠れ時刻に cancelled・完全に
  消すと消える、メッセージのリマインダーと並ぶ。`test_notion_blocks.py`（日付のチップと `date_range`）・`test_wiki_callouts.py`（0148 の
  式）を直した。
- Desktop：`dateMentions.test.ts`（57：共通のケースの字句と読む文字・言葉の 27 ケース・どの行内でも読む・メッセージは文字・`@` の打った
  日付・来週の月曜・リマインダーの時刻の候補）、`m233DateMentions.test.tsx`（7：読む画面のチップ・パネルとリマインダー・⏰、メッセージは
  文字、見たまま編集で開いて閉じても保存しない（コードの中・強調の中・壊れた日付も）・`@` の「明日」・打った `@2026-12-25`・パネルで
  日付と時刻を変える・リマインダーは保存の後、一覧のページの行）。既存の `pageEditorSchema.test.ts`（共通のケースの全部の文字列と
  docs/ のコーパスが往復）に日付のケースが入った。
- 全体（M231 の後に載せ直して）：pytest 2,459（並列の負荷の下で `test_wiki_db_perf.py` の 5,000 行の時間の 1 件が落ち、単独では通る。
  M233 と関係ない時間の目安）、vitest 4,504（スキップ 2）、`tsc`・`vite build`・`build:mobile-editor`、Gradle の単体テスト 1,825（スキップ 1）
  と lint と組み立て、XCTest は署名付きの全体 1,839（スキップ 6、載せ直す前）と載せ直した後の対象の 42。ruff・mypy。

**残り**：日付が変わる 0 時をまたいでも、画面を描き直すまで「今日」「明日」はそのまま（3 端末）。スマホの読む画面のチップは押しても何も
しない（日付の変更とリマインダーはパソコン、同梱の見たまま編集ではチップを押すと日付と時刻を変えられる）。TalkBack・VoiceOver の
実機での読み上げは確かめていない。Desktop / Web の読む画面の文字を選んでコメントするとき、チップは「明日」などの見えた言葉で引用される
ので、サーバの読む文字（`2026-12-04`）と合わず行だけで追う（`by: lines`。スマホはブロックの文字に読む文字を使うので合う。サーバの
`visible_line` は日付を読む文字にした：`comment-anchors.json` に 1 ケース）。Mac / Windows のアプリとブラウザでの目視（チップ・`@` の
日付・パネル）は jsdom のテストまで。MCP の道具はページのリマインダーを扱わない。
