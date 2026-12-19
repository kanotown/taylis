# 外部サイトの門番（site gate、M255。共有リンク M256）

Taylis の外にある静的な Web サイト（メンバーそれぞれの Hugo のサイトなど）を、Taylis のアカウントを持つ人だけが読めるようにする
門番。設計は [docs/SITE_GATE.md](../../docs/SITE_GATE.md)。

PHP と `.htaccess`（mod_rewrite）が使えるサーバー（共用のレンタルサーバーでよい）に置く。PHP 7.4 以上で動くが、サイトの PHP は
開発元のセキュリティサポート中の版（https://www.php.net/supported-versions.php）を選ぶ。データベースは要らない。

門番は読むことしかしない：GET と HEAD 以外の要求は `.htaccess` が PHP に渡す前に断り、シェル・メール・データベース・
アップロードも使わない（PHP 自体の脆弱性に当たる面を小さくするため）。

| ファイル | 置く場所 | 内容 |
| --- | --- | --- |
| `.htaccess` | サイトの一番上（ドキュメントルート） | すべての要求を門番に回す |
| `__taylis/gate.php` | 一番上の `__taylis/` | 門番。サイトのファイルを自分で配る |
| `__taylis/config.sample.php` | （手元の見本） | `config.php` の見本。管理画面がこのサーバー向けの中身を作る |
| `__taylis/config.php` | 一番上の `__taylis/` | 自分で作る。**Git に入れない**（鍵が入る） |
| `__taylis/cache/` | 一番上の `__taylis/` | 門番が作る（公開中のサイトの一覧を 60 秒覚える） |

## 置き方

1. Taylis の 管理 → 外部サイト で、門番のアドレス（例：`https://sites.example.org`。サイトを置いたサブドメインのアドレス）を保存し、
   「鍵を作る」を押す。出てきた `config.php` の中身をコピーする（鍵はこの一度だけ表示される）。
2. サーバーのファイル（FTP・ファイルマネージャー）で、サイトの一番上に次を置く：

   ```text
   <ドキュメントルート>/
   ├── .htaccess              ← infra/site-gate/.htaccess（今ある .htaccess には中身を足す）
   ├── __taylis/
   │   ├── gate.php           ← infra/site-gate/__taylis/gate.php
   │   └── config.php         ← 1 でコピーした中身
   ├── tanaka/                ← メンバーのサイト（今のまま）
   └── suzuki/
   ```

   `__taylis/cache/` は門番が作る。作れないと言われたら、自分で作り、PHP から書けるようにする（パーミッション 755 か 707）。
3. ブラウザで `https://sites.example.org/__taylis/status` を開く。「Taylis とつながっています」と出れば、鍵と Taylis のアドレスは合っている。
   「鍵が違います」なら `config.php` の `key` を、「Taylis に接続できません」なら `taylis_url` を見直す。
4. 管理 → 外部サイト で、フォルダ（`tanaka` など）と持ち主を登録し、「門番をオンにする」。
5. プライベートウィンドウ（サインインしていないブラウザ）で、外部に公開していないサイトを開く。Taylis のサインインに回され、
   サインインすると元のページに戻れば完了。外部に公開したサイトは、サインインせずに開ける。
6. GET 以外が断られることを確かめる（`.htaccess` が効いていれば 403）：

   ```sh
   curl -s -o /dev/null -w "%{http_code}\n" -X POST https://sites.example.org/tanaka/
   ```

各自は Taylis の 設定 → プロフィール → 「自分のサイト」で「外部にも公開」を切り替えられる（すぐ反映。門番が覚えている 1 分以内）。
同じ画面の「共有リンク」で、アカウントのない特定の人にだけ自分のサイトを見せるリンクも作れる（相手ごと・期限付き・止められる。
docs/SITE_GATE.md §11）。

## メンバーに伝えること

- 自分のフォルダに `.htaccess` を置かない（特に `RewriteEngine` を書くと、そのフォルダは門番を通らず誰でも読めるようになる）。
- `.php` のファイルは動かない・配られない（門番が配るのは HTML・CSS・JavaScript・画像・フォント・PDF・RSS などの静的なファイル）。
- 公開・非公開はサイト（フォルダ）ごと。外に出したくない記事は、公開しているサイトに置かない。
- Hugo の `baseURL` は今のまま（`https://sites.example.org/tanaka/` など）でよい。RSS の `index.xml` も Taylis のフィードからは読める。

## 門番を新しくするとき

Taylis を新しくして門番（`gate.php`）も変わったときは、`__taylis/gate.php` だけを置き換える（`config.php` と `.htaccess` はそのまま）。
共有リンク（M256）には 2026-12-19 以降の `gate.php` が要る（古い門番はリンクを知らず、サインインに回す）。

## 鍵を作り直すとき

管理 → 外部サイト の「鍵を作り直す」で新しい鍵を作り、`__taylis/config.php` の `key` を貼り替える。古い鍵はすぐ使えなくなり、
全員がサインインし直しになる（アカウントを止めた人をすぐ締め出したいときもこれ）。共有リンクもすべて変わるので、送り直してもらう。

## 外すとき

一番上の `.htaccess` から門番の 3 行を消すと、サイトは元どおり誰でも読める。`__taylis/` は消してよい。
