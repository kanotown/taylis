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

/** Line icons for the labels (Lucide, the app's icon set; the promo video's scene labels use the same). */
const ICONS = {
  chat: '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>',
  door: '<path d="M10 21H2"/><path d="M10 3H7a2 2 0 00-2 2v16"/><path d="M14 12h.01"/><path d="M19 21V5a2 2 0 00-1.675-1.974l-6.163-1.013A1 1 0 0010 3v18a1 1 0 001.124.992z"/><path d="M22 21h-3"/>',
  docs: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
  sparkles: '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/><path d="M20 3v4"/><path d="M22 5h-4"/><path d="M4 17v2"/><path d="M5 18H3"/>',
  mic: '<path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/>',
  calendar: '<path d="M8 2v3"/><path d="M16 2v3"/><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18"/><path d="M8 13h.01"/><path d="M12 13h.01"/><path d="M16 13h.01"/><path d="M8 17h.01"/><path d="M12 17h.01"/><path d="M16 17h.01"/>',
  phone: '<rect width="14" height="20" x="5" y="2" rx="2" ry="2"/><path d="M12 18h.01"/>',
  newspaper: '<path d="M15 18h-5"/><path d="M18 14h-8"/><path d="M4 22h16a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16a2 2 0 0 1-4 0v-9a2 2 0 0 1 2-2h2"/><rect width="8" height="4" x="10" y="6" rx="1"/>',
  megaphone: '<path d="m3 11 18-5v12L3 14v-3z"/><path d="M11.6 16.8a3 3 0 1 1-5.8-1.6"/>',
  images: '<path d="M18 22H4a2 2 0 0 1-2-2V6"/><path d="m22 13-1.296-1.296a2.41 2.41 0 0 0-3.408 0L11 18"/><circle cx="12" cy="8" r="2"/><rect width="16" height="16" x="6" y="2" rx="2"/>',
  comments: '<path d="M14 9a2 2 0 0 1-2 2H6l-4 4V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2z"/><path d="M18 9h2a2 2 0 0 1 2 2v11l-4-4h-6a2 2 0 0 1-2-2v-1"/>',
};

const escape = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

/** Google Play's 9:16 picture: the screenshot at the canvas's full height, centred on the background. */
function playPage({ image, width, height, background = "#5a4334" }) {
  return `<!doctype html><html><head><meta charset="utf-8"><style>
  html, body { margin: 0; width: ${width}px; height: ${height}px; overflow: hidden; background: ${background}; }
  img { display: block; height: ${height}px; margin: 0 auto; }
</style></head><body><img src="${image}"></body></html>`;
}

/**
 * The page for one picture. Geometry is in fractions of the canvas width so the iPhone and iPad sets share it: the
 * caption block on top, then the device, centred. `style` (a set's, overridden by a shot's) changes the look:
 *   background / caption  CSS colours (default the brown #5a4334 and white of 1.0.1);
 *   ring                  the thin line around the bezel;
 *   large: true           a bigger device that runs off the bottom edge (bigger UI text; the bottom of the screen is cut);
 * and a shot's `zoom: {x, y, w, h}` (screenshot pixels) lifts that part of the screen onto a white card over the device,
 * at the same height as it is in the device, so the part that matters reads at a glance.
 */
function page({ image, width, height, device, caption, lang, style = {}, zoom = null, label = null, shotWidth = width, shotHeight = height, hero = null, app = null }) {
  const landscape = width > height;
  const android = device === "android";
  const phone = device === "iphone" || android;
  const large = !!style.large;
  const deviceWidth = Math.round(width * (phone ? (large ? 0.9 : 0.81) : landscape ? (large ? 0.84 : 0.758) : large ? 0.88 : 0.8));
  const ring = Math.round(width * (phone ? 0.0068 : 0.0034));
  const bezel = Math.round(width * (phone ? 0.0235 : 0.0125));
  const screenWidth = deviceWidth - 2 * (ring + bezel);
  const screenHeight = Math.round((screenWidth * shotHeight) / shotWidth);
  // "duo": the iPhone Duo's inner screen (2007 x 2853), drawn like the iPad with rounder corners.
  const radius = Math.round(screenWidth * (android ? 0.07 : phone ? 0.118 : device === "duo" ? 0.055 : 0.03));
  const lines = caption.split("／");
  const fontSize = Math.round(width * (phone ? 0.065 : landscape ? 0.035 : 0.046));
  // A shot's `label: {icon, text}`: a small line above the caption (an icon of ICONS and the feature's name).
  const labelSize = Math.round(fontSize * 0.5);
  const labelTop = Math.round(phone ? height * 0.045 : height * 0.06);
  // A shot's `hero: "row" | "stack"` (the first picture): the app's icon and name, larger, above the caption (the set's
  // `app: {icon, name}`; the name in the promo video's wordmark type).
  const unit = phone ? width : Math.min(width, height) * 0.8;
  const iconSize = hero ? Math.round(unit * (hero === "stack" ? 0.17 : 0.14)) : 0;
  const nameSize = hero ? Math.round(hero === "stack" ? iconSize * 0.5 : iconSize * 0.62) : 0;
  const heroTop = Math.round(phone ? height * 0.04 : height * 0.055);
  const heroHeight = hero === "stack" ? iconSize + Math.round(nameSize * 1.45) : iconSize;
  const captionTop = hero ? heroTop + heroHeight + Math.round(unit * 0.035)
    : label ? labelTop + Math.round(labelSize * 2.1) : Math.round(phone ? height * 0.049 : height * 0.073);
  const captionBottom = captionTop + Math.round(fontSize * 1.26 * lines.length);
  const top = large ? captionBottom + Math.round(width * (phone ? 0.07 : 0.035)) : Math.round(phone ? height * 0.162 : landscape ? height * 0.191 : height * 0.15);
  const background = style.background ?? "#5a4334";
  const captionColor = style.caption ?? "#fff";
  const ringColor = style.ring ?? "#8a6f5c";
  const shadow = style.shadow ?? "rgba(40, 26, 18, 0.55)";
  const labelColor = style.label ?? "#e6b48a";
  const island = android
    ? `<div class="island" style="width:${Math.round(screenWidth * 0.032)}px;height:${Math.round(screenWidth * 0.032)}px;top:${Math.round(screenWidth * 0.022)}px"></div>`
    : phone
    ? `<div class="island" style="width:${Math.round(screenWidth * 0.262)}px;height:${Math.round(screenWidth * 0.076)}px;top:${Math.round(screenWidth * 0.028)}px"></div>`
    : "";
  let card = "";
  if (zoom) {
    // The card: the region at `cardScale` of the screenshot's own pixels, centred where the region sits in the device.
    const inDevice = screenWidth / shotWidth;
    const cardWidth = Math.round(Math.min(width * (phone ? 0.94 : 0.7), zoom.w * (zoom.scale ?? 1)));
    const cardScale = cardWidth / zoom.w;
    const cardHeight = Math.round(zoom.h * cardScale);
    const pad = Math.round(width * 0.012);
    const centreY = top + ring + bezel + (zoom.y + zoom.h / 2) * inDevice;
    const cardTop = Math.round(Math.min(height - cardHeight - 2 * pad - width * 0.04, Math.max(captionBottom + width * 0.02, centreY - cardHeight / 2 - pad)));
    card = `<div class="card" style="left:${Math.round((width - cardWidth) / 2 - pad)}px;top:${cardTop}px;padding:${pad}px">
      <div class="cut" style="width:${cardWidth}px;height:${cardHeight}px"><img src="${image}" style="width:${Math.round(shotWidth * cardScale)}px;left:${Math.round(-zoom.x * cardScale)}px;top:${Math.round(-zoom.y * cardScale)}px"></div></div>`;
  }
  return `<!doctype html><html lang="${lang}"><head><meta charset="utf-8"><style>
  html, body { margin: 0; width: ${width}px; height: ${height}px; overflow: hidden; background: ${background}; }
  body { position: relative; font-family: ${lang === "ja" ? '"Hiragino Sans", -apple-system' : '-apple-system, "Helvetica Neue"'}, sans-serif; }
  .caption { position: absolute; left: 0; right: 0; top: ${captionTop}px; text-align: center; color: ${captionColor};
    font-size: ${fontSize}px; font-weight: ${lang === "ja" ? 700 : 600}; line-height: 1.26; letter-spacing: 0;
    -webkit-font-smoothing: antialiased; }
  .device { position: absolute; left: ${Math.round((width - deviceWidth) / 2)}px; top: ${top}px; width: ${deviceWidth - 2 * ring}px;
    height: ${screenHeight + 2 * bezel}px; padding: 0; border: ${ring}px solid ${ringColor}; border-radius: ${radius + bezel + ring}px;
    background: #16161a; box-shadow: 0 ${Math.round(width * 0.012)}px ${Math.round(width * 0.04)}px ${shadow}; }
  .screen { position: absolute; left: ${bezel}px; top: ${bezel}px; width: ${screenWidth}px; height: ${screenHeight}px;
    border-radius: ${radius}px; overflow: hidden; background: #fff; }
  .screen img { display: block; width: 100%; height: 100%; }
  .island { position: absolute; left: 50%; transform: translateX(-50%); background: #000; border-radius: 999px; }
  .label { position: absolute; left: 0; right: 0; top: ${labelTop}px; display: flex; justify-content: center; align-items: center;
    gap: ${Math.round(labelSize * 0.45)}px; color: ${labelColor}; font-size: ${labelSize}px; font-weight: 600; letter-spacing: ${lang === "ja" ? "0.06em" : "0.02em"}; }
  .label svg { width: ${Math.round(labelSize * 1.3)}px; height: ${Math.round(labelSize * 1.3)}px; fill: none; stroke: currentColor; stroke-width: 2;
    stroke-linecap: round; stroke-linejoin: round; }
  .hero { position: absolute; left: 0; right: 0; top: ${heroTop}px; display: flex; justify-content: center; align-items: center;
    flex-direction: ${hero === "stack" ? "column" : "row"}; gap: ${hero === "stack" ? Math.round(nameSize * 0.25) : Math.round(iconSize * 0.2)}px; }
  .hero img { width: ${iconSize}px; height: ${iconSize}px; border-radius: ${Math.round(iconSize * 0.226)}px;
    box-shadow: 0 ${Math.round(iconSize * 0.04)}px ${Math.round(iconSize * 0.12)}px rgba(60, 40, 28, 0.18); }
  .hero span { font: 600 ${nameSize}px/1 "Avenir Next", "Helvetica Neue", sans-serif; color: ${captionColor}; letter-spacing: .005em; }
  .card { position: absolute; background: #fff; border-radius: ${Math.round(width * 0.03)}px;
    box-shadow: 0 ${Math.round(width * 0.02)}px ${Math.round(width * 0.06)}px rgba(30, 20, 14, 0.35), 0 0 0 1px rgba(30, 20, 14, 0.06); }
  .cut { position: relative; overflow: hidden; border-radius: ${Math.round(width * 0.018)}px; }
  .cut img { position: absolute; display: block; }
</style></head><body>
  ${hero && app ? `<div class="hero"><img src="file://${app.icon}"><span>${escape(app.name)}</span></div>` : ""}
  ${label && !hero ? `<div class="label"><svg viewBox="0 0 24 24">${ICONS[label.icon] ?? ""}</svg>${escape(label.text)}</div>` : ""}
  <div class="caption">${lines.map(escape).join("<br>")}</div>
  <div class="device"><div class="screen"><img src="${image}">${island}</div></div>
  ${card}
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
        const shotSize = pngSize(source);
        const { width, height } = play ? { width: 1080, height: 1920 } : set.canvas ? { width: set.canvas[0], height: set.canvas[1] } : shotSize;
        const html = join(work, `${set.name}-${lang}-${shot.file}.html`);
        writeFileSync(html, play ? playPage({ image: `file://${source}`, width, height, background: set.style?.background }) : page({ image: `file://${source}`, width, height, device: set.device, caption, lang, style: { ...set.style, ...shot.style }, zoom: shot.zoom ?? null, label: shot.label?.[lang] ?? null, shotWidth: shotSize.width, shotHeight: shotSize.height, hero: shot.hero ?? null,
          app: set.app ? { ...set.app, icon: resolve(new URL("../../..", import.meta.url).pathname, home(set.app.icon)) } : null }));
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
