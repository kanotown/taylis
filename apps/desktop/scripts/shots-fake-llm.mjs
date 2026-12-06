// A stand-in for the Claude API (POST /v1/messages) for the store and documentation screenshots, so the demo's AI
// answers without a key and without sending the demo to anyone. Only for a LOCAL throwaway demo server: run it on the
// Mac, give the demo's app container ANTHROPIC_BASE_URL=http://host.docker.internal:<port> (the official SDK reads it)
// and any key in 管理 → AI (a fake one; nothing leaves the machine), then store-shots-setup.mjs.
//
//   node scripts/shots-fake-llm.mjs [port]     (default 18099, listens on 127.0.0.1 only)
//
// What it answers (fictional, written for the Taylis デモ研究室 of server/app/demo and docs-shots-setup.mjs):
//   - 「AI に聞く」 (the prompt has <sources>): a fixed answer for questions about the GPU servers; every 「{cite:a|b}」
//     becomes the [n] of the first source that contains a (or b), or nothing when none does, so the numbers always
//     point at what the server really found;
//   - 議事録 (the prompt has <transcript>): the minutes of the meeting store-shots-setup.mjs posts, dates counted from
//     today in Japan;
//   - anything else (a mention, a summary): a short neutral reply.
import { createServer } from "node:http";

const PORT = Number(process.argv[2] ?? 18099);

/** M月D日 in Japan `offset` days from today. */
function jpDay(offset) {
  const d = new Date(Date.now() + 9 * 3600000 + offset * 86400000);
  return `${d.getUTCMonth() + 1}月${d.getUTCDate()}日`;
}

const ASK_GPU = [
  "GPU サーバ（gpu01〜gpu03）を使うときの決まりは、次のとおりです。",
  "",
  "- 1 回の利用は**最大 24 時間**まで {cite:最大 24 時間}",
  "- 長いジョブは、前日までに #機材予約 で共有してから流す {cite:前日までに}。Taylis の「予約」で枠を取っておきます {cite:機材の使い方|予約」で枠}",
  "- 終わったら `nvidia-smi` でプロセスが残っていないか確かめる {cite:nvidia-smi}",
  "- データは `/data/<名前>` に置く {cite:/data/}",
  "",
  "ほかの人の実験と重なりそうなときは、#機材予約 で先に声をかけるとよさそうです {cite:かぶらないように}。",
].join("\n");

function minutes() {
  return [
    "#### 要点",
    "- 中間発表に向けて、各自のスライドの進み具合を確認した",
    "- 来週は GPU サーバの利用が重なりそう（中村さんの学習と高橋さんの実験）",
    "- 学会の原稿は、渡辺さんが第 1 稿を共有済み",
    "",
    "#### 決まったこと",
    `- 発表練習は ${jpDay(9)}の研究ミーティングで行う`,
    "- GPU は来週の前半を中村さん、後半を高橋さんが使う",
    "",
    "#### 宿題（担当と期限）",
    `- 全員：スライドの初稿を #学会準備 に上げる（${jpDay(6)}）`,
    `- 鈴木さん：原稿へのコメント（${jpDay(4)}）`,
    "- 中村さん・高橋さん：GPU の枠を「予約」で取る（今日中）",
    "",
    "#### 次回",
    `- ${jpDay(9)} 10:00〜 演習室 2（発表練習）`,
  ].join("\n");
}

/** The text of each numbered source of an ask prompt: [n] up to the next [m] at the start of a line. */
function sources(prompt) {
  const inside = prompt.split("<sources>")[1]?.split("</sources>")[0] ?? "";
  const found = new Map();
  let current = null;
  for (const line of inside.split("\n")) {
    const m = /^\[(\d+)\]/.exec(line);
    if (m) {
      current = Number(m[1]);
      found.set(current, line);
    } else if (current !== null) {
      found.set(current, `${found.get(current)}\n${line}`);
    }
  }
  return found;
}

function cite(text, found) {
  return text
    .replace(/ ?\{cite:([^}]+)\}/g, (_, alternatives) => {
      for (const needle of alternatives.split("|")) {
        for (const [n, body] of found) if (body.includes(needle)) return ` [${n}]`;
      }
      return "";
    })
    .replace(/ \[(\d+)\]([。、])/g, "[$1]$2");
}

function answer(body) {
  const user = body.messages?.[0]?.content;
  const prompt = typeof user === "string" ? user : (user ?? []).map((b) => b.text ?? "").join("\n");
  if (prompt.includes("<transcript>")) return minutes();
  if (prompt.includes("<sources>")) {
    const question = prompt.split("<question>")[1]?.split("</question>")[0] ?? "";
    if (/GPU|サーバ/i.test(question)) return cite(ASK_GPU, sources(prompt));
    return "見つかった資料からは、はっきりした答えが分かりませんでした。";
  }
  return "了解です。確認して、また連絡しますね。";
}

createServer((req, res) => {
  let raw = "";
  req.on("data", (chunk) => (raw += chunk));
  req.on("end", () => {
    if (req.method !== "POST" || !req.url.startsWith("/v1/messages")) {
      res.writeHead(404, { "content-type": "application/json" });
      res.end(JSON.stringify({ type: "error", error: { type: "not_found_error", message: "not found" } }));
      return;
    }
    const body = JSON.parse(raw || "{}");
    const text = answer(body);
    console.log(`${new Date().toISOString()} ${body.model} → ${text.split("\n")[0].slice(0, 60)}`);
    res.writeHead(200, { "content-type": "application/json", "request-id": `req_fake_${Date.now()}` });
    res.end(
      JSON.stringify({
        id: `msg_fake_${Date.now()}`,
        type: "message",
        role: "assistant",
        model: body.model,
        content: [{ type: "text", text, citations: null }],
        stop_reason: "end_turn",
        stop_sequence: null,
        usage: { input_tokens: 2400, output_tokens: Math.ceil(text.length / 2), cache_read_input_tokens: 0, cache_creation_input_tokens: 0 },
      }),
    );
  });
}).listen(PORT, "127.0.0.1", () => console.log(`fake Claude API on http://127.0.0.1:${PORT}`));
