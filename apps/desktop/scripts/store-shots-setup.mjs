// Adds what the store screenshots of 2026-12 show beyond docs-shots-setup.mjs: a Docs page with text and background
// colours, coloured callouts, a table of contents, a date chip, a toggle heading and comments on a sentence; a database
// 「研究計画」 with table, timeline, calendar and board views; an AI bot answering 「AI に聞く」 from messages, a Docs page
// and a drive file; and a meeting recording in #研究ミーティング with the AI's minutes in its thread.
// Fictional content; run it against a LOCAL throwaway demo server only, after seed-demo and docs-shots-setup.mjs:
//
//   node scripts/shots-fake-llm.mjs &            (the AI's answers: no key, nothing leaves the machine)
//   API=http://localhost:18091 ADMIN_USER=tanaka ADMIN_PASS=... REVIEW_PASS=... SEED_LOG=... node scripts/store-shots-setup.mjs
//
// The demo's app container needs ANTHROPIC_BASE_URL=http://host.docker.internal:18099 (infra/.env) for the bot to reach
// the fake API. Run again, it does nothing (it looks for the page 「学会発表までの流れ」).

import { readFileSync } from "node:fs";

const API = (process.env.API ?? "http://localhost:18091").replace(/\/$/, "") + "/api/v1";
const uuid = () => crypto.randomUUID();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
/** The date (YYYY-MM-DD) in Japan `offset` days from today. */
const jstDate = (offset = 0) => new Date(Date.now() + 9 * 3600000 + offset * 86400000).toISOString().slice(0, 10);
/** 「12月10日」 in Japan `offset` days from today. */
const jpDay = (offset = 0) => {
  const d = new Date(Date.now() + 9 * 3600000 + offset * 86400000);
  return `${d.getUTCMonth() + 1}月${d.getUTCDate()}日`;
};

async function login(username, password) {
  for (let attempt = 0; ; attempt++) {
    const r = await fetch(`${API}/auth/login`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ username, password, device: { platform: "web", device_name: "store-shots" } }) });
    if (r.status === 429 && attempt < 3) {
      await sleep(20000);
      continue;
    }
    if (!r.ok) throw new Error(`login ${username}: ${r.status} ${await r.text()}`);
    return (await r.json()).access_token;
  }
}
async function call(as, method, path, body) {
  const r = await fetch(`${API}${path}`, { method, headers: { authorization: `Bearer ${as}`, "content-type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  const text = await r.text();
  if (!r.ok) throw new Error(`${method} ${path}: ${r.status} ${text}`);
  return text ? JSON.parse(text) : null;
}
async function attach(as, name, bytes, type) {
  const form = new FormData();
  form.append("file", new Blob([bytes], { type }), name);
  const r = await fetch(`${API}/attachments`, { method: "POST", headers: { authorization: `Bearer ${as}` }, body: form });
  if (!r.ok) throw new Error(`attachment ${name}: ${r.status} ${await r.text()}`);
  return (await r.json()).id;
}

const admin = await login(process.env.ADMIN_USER ?? "tanaka", process.env.ADMIN_PASS ?? "");
const review = await login("review", process.env.REVIEW_PASS ?? "");
const seedLog = process.env.SEED_LOG ? readFileSync(process.env.SEED_LOG, "utf8") : "";
const passwordOf = (who) => seedLog.split("\n").map((l) => l.trim().split(/\s+/)).find((p) => p[0] === who && p.length === 2)?.[1];
const tokens = new Map();
async function as(who) {
  if (!tokens.has(who)) tokens.set(who, passwordOf(who) ? await login(who, passwordOf(who)) : admin);
  return tokens.get(who);
}
const api = (method, path, body) => call(admin, method, path, body);

const tree = await api("GET", "/wiki/tree");
if (JSON.stringify(tree).includes("学会発表までの流れ")) {
  console.log("done (the page 学会発表までの流れ was there already)");
  process.exit(0);
}
const people = await api("GET", "/users");
const byName = Object.fromEntries((people.items ?? people).map((u) => [u.username, u]));
const channels = await call(review, "GET", "/channels?include=public");
const channel = (name) => channels.find((c) => c.name === name);

// ---- Docs: a page that shows the colours, callouts, the table of contents, a date chip and a toggle heading ----
const practice = jstDate(9);
const lines = [
  "発表が決まったら、このページの順に準備を進めてください。",
  "",
  "[[toc]]",
  "",
  "::: callout 📌 tone=blue",
  "スライドの初稿は、発表の **2 週間前** までに #学会準備 に上げてください。",
  ":::",
  "",
  "## スケジュール",
  "",
  "| 時期 | すること | 担当 |",
  "| --- | --- | --- |",
  "| 6 週間前 | 要旨の提出 | 本人 |",
  "| 2 週間前 | スライドの初稿 | 本人 |",
  "| 1 週間前 | 研究室での発表練習 | 全員 |",
  "| 前日 | 最終版を {blue}発表資料{/} フォルダへ | 本人 |",
  "",
  "## 発表練習",
  "",
  `次の発表練習は <@date:${practice}> の研究ミーティングです。{red}練習の前日までに、スライドを共有してください。{/}`,
  "",
  "- 持ち時間は =={yellow}発表 12 分・質疑 3 分==",
  "- 聞く人は {green}よかった点{/} と {orange}直すとよい点{/} を 1 つずつコメントする",
  "",
  "## チェックリスト",
  "",
  "- [x] 要旨を提出した",
  "- [x] 旅費の申請をした",
  "- [ ] スライドの初稿を共有した",
  "- [ ] ポスターを印刷した（=={blue}A0 縦==）",
  "",
  "::: callout ⚠️ tone=red",
  "旅費の精算には **領収書の原本** が要ります。なくさないでください。",
  ":::",
  "",
  "::: toggle ## よくある質問",
  "- **英語で発表するとき**：スライドも英語にします。質疑の練習は鈴木先生にお願いしましょう。",
  "- **オンラインで参加するとき**：マイクとカメラを前日に確かめてください。",
  ":::",
];
const guide = await call(await as("watanabe"), "POST", "/wiki/pages", { client_save_id: uuid(), title: "学会発表までの流れ", icon: "🎤", body: lines.join("\n") });

// Comments: one on the red sentence (with a reply), one on the whole page.
const redLine = lines.findIndex((l) => l.includes("{red}"));
const quote = "練習の前日までに、スライドを共有してください。";
const thread = await call(await as("suzuki"), "POST", `/wiki/pages/${guide.id}/comments`, {
  client_id: uuid(),
  body: "前日だと見る時間が足りないので、2 日前にしませんか？",
  anchor: { line_start: redLine, line_end: redLine, quote, prefix: "の研究ミーティングです。", suffix: "" },
});
const threadId = thread.thread_id ?? thread.thread?.id ?? thread.id;
await call(await as("watanabe"), "POST", `/wiki/pages/${guide.id}/comments`, { client_id: uuid(), thread_id: threadId, body: "そうしましょう。直しておきます！" });
await call(await as("yamamoto"), "POST", `/wiki/pages/${guide.id}/comments`, { client_id: uuid(), body: "ポスターの印刷は、事務室の大判プリンタで頼めますか？" });

// ---- Docs: a database of the lab's research plan (table, timeline, calendar, board) ----
const plan = await api("POST", "/wiki/pages", { client_save_id: uuid(), kind: "database", title: "研究計画", icon: "🗓️", tz: "Asia/Tokyo" });
const info = await api("GET", `/wiki/databases/${plan.id}`);
const version = info.schema_version ?? info.database?.schema_version ?? 0;
const schema = await api("PATCH", `/wiki/databases/${plan.id}/schema`, {
  base_schema_version: version,
  ops: [
    { op: "add", type: "person", name: "担当" },
    { op: "add", type: "date", name: "期間" },
    { op: "add", type: "select", name: "段階", options: [{ name: "未着手", color: "gray" }, { name: "進行中", color: "blue" }, { name: "完了", color: "green" }] },
    { op: "add", type: "text", name: "メモ" },
  ],
});
const props = schema.properties ?? schema.schema?.properties ?? schema.database?.properties ?? [];
const prop = (name) => props.find((p) => p.name === name);
const opt = (name, option) => prop(name).options.find((o) => o.name === option).id;
const rows = [
  ["先行研究の調査", "yamamoto", -24, -6, "完了", "サーベイは #論文紹介 に"],
  ["データ収集（被験者実験）", "nakamura", -12, 4, "進行中", "残り 6 人"],
  ["モデルの学習", "takahashi", -3, 10, "進行中", "GPU は「予約」で枠を取る"],
  ["学会の原稿", "watanabe", -8, 12, "進行中", "第 1 稿を共有済み"],
  ["中間発表のスライド", "review", 2, 8, "未着手", ""],
  ["発表練習", "suzuki", 9, 9, "未着手", "研究ミーティングで"],
  ["学会発表", "watanabe", 20, 22, "未着手", ""],
];
for (const [title, who, from, to, stage, note] of rows) {
  await api("POST", `/wiki/databases/${plan.id}/rows`, {
    client_save_id: uuid(),
    title,
    props: {
      [prop("担当").id]: [byName[who].id],
      [prop("期間").id]: from === to ? { start: jstDate(from) } : { start: jstDate(from), end: jstDate(to) },
      [prop("段階").id]: opt("段階", stage),
      ...(note ? { [prop("メモ").id]: note } : {}),
    },
  });
}
await api("PUT", `/wiki/databases/${plan.id}/views/timeline`, { name: "タイムライン", type: "timeline", date_prop_id: prop("期間").id, zoom: "week", columns: [{ prop_id: prop("担当").id, hidden: false }] });
await api("PUT", `/wiki/databases/${plan.id}/views/calendar`, { name: "カレンダー", type: "calendar", date_prop_id: prop("期間").id });
await api("PUT", `/wiki/databases/${plan.id}/views/board`, { name: "ボード", type: "board", group_by: { prop_id: prop("段階").id } });

// ---- AI: a key for the fake API, a bot that is the default, in three public channels ----
// REAL_AI_KEY=1: the server already has a real key (the App Review demo, a key file in infra/secrets): no fake key, and
// the ask and the minutes below are real (a few cents).
if (!process.env.REAL_AI_KEY) await api("PUT", "/admin/ai/keys/anthropic", { key: "sk-ant-shots-fake-key-0000" });
// A server that already has an AI bot (the review demo) keeps it: the default one, else the first enabled one.
const agents = await api("GET", "/admin/ai/agents");
const bot =
  agents.find((a) => a.is_default && a.enabled) ??
  agents.find((a) => a.enabled) ??
  (await api("POST", "/admin/ai/agents", {
    username: "ai-assistant",
    name: "AI アシスタント",
    character: "研究室のアシスタントです。丁寧に、短く答えます。",
    model: "claude-sonnet-5-5",
    effort: "medium",
    is_default: true,
  }));
for (const name of ["研究ミーティング", "機材予約", "雑談"]) {
  const members = await api("GET", `/channels/${channel(name).id}/members`);
  if ((members.items ?? members).some((m) => (m.user_id ?? m.id) === bot.bot_user_id)) continue;
  await api("POST", `/channels/${channel(name).id}/members`, { user_id: bot.bot_user_id });
}

async function finished(runId) {
  for (let i = 0; i < 60; i++) {
    const run = await call(review, "GET", `/ai/runs/${runId}`);
    if (!["pending", "queued", "running"].includes(run.status)) return run;
    await sleep(1000);
  }
  throw new Error(`run ${runId} did not finish`);
}

// 「AI に聞く」 once as the screenshot account (the phones open it from the recent questions).
const asked = await finished((await call(review, "POST", "/ai/ask", { q: "GPU サーバを使うときの決まりは？", tz_offset_minutes: 540 })).id);
console.log(`ask: ${asked.status}, ${asked.sources?.length ?? 0} messages + ${asked.doc_sources?.length ?? 0} pages/files cited`);

// ---- A meeting recording in #研究ミーティング (as the apps post it) with the AI's minutes in its thread ----
const title = `録音 ${jpDay(0)} 10:00（38分）`;
const transcript = [
  "では研究ミーティングを始めます 今日は中間発表の準備と GPU サーバの使い方について話します",
  "まずスライドの進み具合ですが 渡辺さんは学会の原稿の第 1 稿をもう共有してくれています",
  `鈴木先生には原稿へのコメントを ${jpDay(4)}までにお願いしたいです`,
  `スライドの初稿は全員 ${jpDay(6)}までに学会準備のチャンネルに上げてください`,
  `発表練習は ${jpDay(9)}の研究ミーティングでやりましょう 演習室 2 で 10 時からです`,
  "次に GPU サーバですが 来週は中村さんの学習と高橋さんの実験が重なりそうです",
  "前半を中村さん 後半を高橋さんでどうでしょうか はい それで大丈夫です",
  "二人とも今日中に予約で枠を取っておいてください",
  "ほかに何かありますか ないようなので今日はここまでにします",
].join("\n");
const stamp = `${jstDate(0)} 1000`;
const file = await attach(review, `録音 ${stamp}.md`, Buffer.from(`# ${title}\n\n${transcript}\n`), "text/markdown");
const excerpt = transcript.split("\n").slice(0, 3).join("\n");
const meeting = channel("研究ミーティング");
const post = await call(review, "POST", `/channels/${meeting.id}/messages`, { client_msg_id: uuid(), body: `${title}\n\n${excerpt}\n…`, attachment_ids: [file] });
const message = post.message ?? post;
const minutes = await finished((await call(review, "POST", "/ai/minutes", { message_id: message.id })).id);
console.log(`minutes: ${minutes.status}`);
console.log("done");
