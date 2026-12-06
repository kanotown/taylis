// The App Store's marketing screenshots: each raw simulator screenshot in a drawn device on the brown background, under
// a caption (Japanese and English sets). The look follows the sets of 1.0.1 (2026-10-17): background #5A4334, a thin
// light-brown ring around a near-black bezel, white bold captions.
//
//   node scripts/store-frames.mjs [docs/store/store-frames.json] [--only ios,ipad] [--lang ja]
//
// The JSON lists the sets: { "sets": [ { "name", "device": "iphone" | "ipad", "src", "out", "shots": [ { "file", "ja",
// "en" } ] } ] }. `src` and `out` may start with ~; `out` may hold {lang}. A caption's 「／」 is a line break. The canvas
// is the screenshot's own size (1320 × 2868 for the 6.9" iPhone, 2752 × 2064 or 2064 × 2752 for the 13" iPad), which is
// what App Store Connect takes. Headless Google Chrome draws each picture (its --screenshot, one device pixel per CSS
// pixel); the fonts are the Mac's (Hiragino Sans for Japanese, the system font for English).
// A set with "device": "play" makes Google Play's 9:16 pictures instead: 1080 × 1920, the raw phone screenshot scaled to
// the full height on the same brown, no caption and no drawn device (as the 1080 × 1920 set of 2026-10-05); `out` has
// no {lang} and the shots need no captions.

import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join, resolve } from "node:path";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const args = process.argv.slice(2);
const flag = (name) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1].split(",") : null;
};
const configPath = resolve(args.find((a, i) => !a.startsWith("--") && !args[i - 1]?.startsWith("--")) ?? new URL("../../../docs/store/store-frames.json", import.meta.url).pathname);
const onlySets = flag("--only");
const onlyLangs = flag("--lang") ?? ["ja", "en"];
const home = (p) => p.replace(/^~(?=\/)/, homedir());

/** PNG width and height from the IHDR chunk. */
function pngSize(path) {
  const b = readFileSync(path);
  return { width: b.readUInt32BE(16), height: b.readUInt32BE(20) };
}

const escape = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

/**
 * The page for one picture. Geometry is in fractions of the canvas width so the iPhone and iPad sets share it: the
 * caption block on top, then the device, centred, running a little past the bottom margin as in 1.0.1.
 */
/** Google Play's 9:16 picture: the screenshot at the canvas's full height, centred on the background. */
function playPage({ image, width, height }) {
  return `<!doctype html><html><head><meta charset="utf-8"><style>
  html, body { margin: 0; width: ${width}px; height: ${height}px; overflow: hidden; background: #5a4334; }
  img { display: block; height: ${height}px; margin: 0 auto; }
</style></head><body><img src="${image}"></body></html>`;
}

function page({ image, width, height, device, caption, lang }) {
  const landscape = width > height;
  const phone = device === "iphone";
  const deviceWidth = Math.round(width * (phone ? 0.81 : landscape ? 0.758 : 0.8));
  const ring = Math.round(width * (phone ? 0.0068 : 0.0034));
  const bezel = Math.round(width * (phone ? 0.0235 : 0.0125));
  const screenWidth = deviceWidth - 2 * (ring + bezel);
  const screenHeight = Math.round((screenWidth * height) / width);
  const radius = Math.round(screenWidth * (phone ? 0.118 : 0.03));
  const top = Math.round(phone ? height * 0.162 : landscape ? height * 0.191 : height * 0.15);
  const lines = caption.split("／");
  const fontSize = Math.round(width * (phone ? 0.065 : landscape ? 0.035 : 0.046));
  const captionTop = Math.round(phone ? height * 0.049 : height * 0.073);
  const island = phone
    ? `<div class="island" style="width:${Math.round(screenWidth * 0.262)}px;height:${Math.round(screenWidth * 0.076)}px;top:${Math.round(screenWidth * 0.028)}px"></div>`
    : "";
  return `<!doctype html><html lang="${lang}"><head><meta charset="utf-8"><style>
  html, body { margin: 0; width: ${width}px; height: ${height}px; overflow: hidden; background: #5a4334; }
  body { position: relative; font-family: ${lang === "ja" ? '"Hiragino Sans", -apple-system' : '-apple-system, "Helvetica Neue"'}, sans-serif; }
  .caption { position: absolute; left: 0; right: 0; top: ${captionTop}px; text-align: center; color: #fff;
    font-size: ${fontSize}px; font-weight: ${lang === "ja" ? 700 : 600}; line-height: 1.26; letter-spacing: 0;
    -webkit-font-smoothing: antialiased; }
  .device { position: absolute; left: ${Math.round((width - deviceWidth) / 2)}px; top: ${top}px; width: ${deviceWidth - 2 * ring}px;
    height: ${screenHeight + 2 * bezel}px; padding: 0; border: ${ring}px solid #8a6f5c; border-radius: ${radius + bezel + ring}px;
    background: #16161a; box-shadow: 0 ${Math.round(width * 0.012)}px ${Math.round(width * 0.04)}px rgba(40, 26, 18, 0.55); }
  .screen { position: absolute; left: ${bezel}px; top: ${bezel}px; width: ${screenWidth}px; height: ${screenHeight}px;
    border-radius: ${radius}px; overflow: hidden; background: #fff; }
  .screen img { display: block; width: 100%; height: 100%; }
  .island { position: absolute; left: 50%; transform: translateX(-50%); background: #000; border-radius: 999px; }
</style></head><body>
  <div class="caption">${lines.map(escape).join("<br>")}</div>
  <div class="device"><div class="screen"><img src="${image}">${island}</div></div>
</body></html>`;
}

const config = JSON.parse(readFileSync(configPath, "utf8"));
const work = mkdtempSync(join(tmpdir(), "taylis-store-frames-"));
let made = 0;
try {
  for (const set of config.sets) {
    if (onlySets && !onlySets.includes(set.name)) continue;
    const play = set.device === "play";
    for (const lang of play ? ["play"] : onlyLangs) {
      const out = home(set.out.replace("{lang}", lang));
      mkdirSync(out, { recursive: true });
      for (const shot of set.shots) {
        const caption = shot[lang];
        if (!play && !caption) continue;
        const source = join(home(set.src), shot.file);
        const { width, height } = play ? { width: 1080, height: 1920 } : pngSize(source);
        const html = join(work, `${set.name}-${lang}-${shot.file}.html`);
        writeFileSync(html, play ? playPage({ image: `file://${source}`, width, height }) : page({ image: `file://${source}`, width, height, device: set.device, caption, lang }));
        const target = join(out, shot.file);
        const r = spawnSync(CHROME, ["--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1", "--allow-file-access-from-files", `--window-size=${width},${height}`, `--screenshot=${target}`, `file://${html}`], { encoding: "utf8" });
        if (r.status !== 0) throw new Error(`Chrome failed for ${target}: ${r.stderr}`);
        const got = pngSize(target);
        if (got.width !== width || got.height !== height) throw new Error(`${target} is ${got.width}×${got.height}, not ${width}×${height}`);
        console.log("made", target);
        made++;
      }
    }
  }
} finally {
  rmSync(work, { recursive: true, force: true });
}
console.log(`${made} pictures`);
