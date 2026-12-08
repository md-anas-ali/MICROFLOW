#!/usr/bin/env node
// Renders the scene programs of the library pipeline (composition "LibScene").
//   node render_lib.mjs --jobs jobs.json [--font FILE] [--draft]
// jobs.json = [{ "program": "/tmp/p0.json", "out": "/tmp/anim_0.mp4" }, ...]   (video only; audio is muxed by Python)
// One webpack bundle is built once and reused for every scene. Exit: 0 ok, 2 bad args, 3 a scene failed (others are kept).
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const log = (...a) => console.error("[render_lib]", ...a);
const args = process.argv.slice(2);
const get = (k) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : null; };
const jobsFile = get("--jobs"), font = get("--font"), draft = args.includes("--draft");
if (!jobsFile) { log("--jobs is required"); process.exit(2); }
const jobs = JSON.parse(fs.readFileSync(jobsFile, "utf8"));
const browser = ["REMOTION_BROWSER_EXECUTABLE", "CHROME_PATH", "PUPPETEER_EXECUTABLE_PATH"].map((k) => process.env[k]).find((p) => p && fs.existsSync(p));

const { bundle } = await import("@remotion/bundler");
const { renderMedia, selectComposition } = await import("@remotion/renderer");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "mf-lib-"));
const publicDir = path.join(tmp, "public"); fs.mkdirSync(publicDir);
let fontName = null;
if (font && fs.existsSync(font)) { fontName = "font" + path.extname(font); fs.copyFileSync(font, path.join(publicDir, fontName)); }
const serveUrl = await bundle({ entryPoint: path.join(HERE, "src", "index.ts"), publicDir, rootDir: HERE, onProgress: () => {} });
let failed = 0;
for (const [i, j] of jobs.entries()) {
  try {
    const program = JSON.parse(fs.readFileSync(j.program, "utf8")); program.fontFile = fontName;
    const inputProps = { program };
    const composition = await selectComposition({ serveUrl, id: "LibScene", inputProps, browserExecutable: browser });
    fs.mkdirSync(path.dirname(path.resolve(j.out)), { recursive: true });
    await renderMedia({ composition, serveUrl, codec: "h264", outputLocation: j.out, inputProps, muted: true, overwrite: true, pixelFormat: "yuv420p",
      crf: draft ? 30 : 20, scale: draft ? 0.5 : 1, concurrency: Math.max(1, Math.min(4, os.cpus().length)), x264Preset: draft ? "ultrafast" : "medium", browserExecutable: browser,
      onProgress: ({ renderedFrames }) => { if (renderedFrames % 120 === 0) log(`scene ${i + 1}/${jobs.length} frame ${renderedFrames}/${composition.durationInFrames}`); } });
    log(`scene ${i + 1}/${jobs.length} done`);
  } catch (e) { failed++; log(`scene ${i + 1} FAILED: ${e && e.message ? e.message.slice(0, 400) : e}`); }
}
fs.rmSync(tmp, { recursive: true, force: true });
process.exit(failed ? 3 : 0);
