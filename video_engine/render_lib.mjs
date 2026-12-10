#!/usr/bin/env node
// Renders the zero-asset scene programs (composition "CodeScene": art written by the AI model, played by CodeScene.tsx).
//   node render_lib.mjs --jobs jobs.json [--report report.json] [--bundle-dir DIR] [--font FILE] [--draft] [--stills]
// jobs.json = [{ "program": "/tmp/p0.json", "out": "/tmp/anim_0.mp4" }, ...]            (video only; audio is muxed by Python)
//   --stills : render ONE png per job instead (job.frame = frame number): the fast preflight that catches crashes and blank pictures
//   --report : JSON {"jobs":[{"out","ok","error"}]}; the error text is sent back to the model so it can fix its own code
//   --bundle-dir : the webpack bundle is built once into DIR and reused by every later call
// Exit: 0 ok, 2 bad args, 3 a scene failed (the others are kept).
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const log = (...a) => console.error("[render_lib]", ...a);
const args = process.argv.slice(2);
const get = (k) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : null; };
const jobsFile = get("--jobs"), font = get("--font"), reportFile = get("--report"), bundleDir = get("--bundle-dir");
const draft = args.includes("--draft"), stills = args.includes("--stills");
if (!jobsFile) { log("--jobs is required"); process.exit(2); }
const jobs = JSON.parse(fs.readFileSync(jobsFile, "utf8"));
const browser = ["REMOTION_BROWSER_EXECUTABLE", "CHROME_PATH", "PUPPETEER_EXECUTABLE_PATH"].map((k) => process.env[k]).find((p) => p && fs.existsSync(p));

const { bundle } = await import("@remotion/bundler");
const { renderMedia, renderStill, selectComposition } = await import("@remotion/renderer");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "mf-code-"));
let fontName = null, serveUrl;
if (bundleDir && fs.existsSync(path.join(bundleDir, "index.html"))) {
  serveUrl = bundleDir;
  if (font && fs.existsSync(font)) fontName = "font" + path.extname(font);
  log("reusing bundle", bundleDir);
} else {
  const publicDir = path.join(tmp, "public"); fs.mkdirSync(publicDir);
  if (font && fs.existsSync(font)) { fontName = "font" + path.extname(font); fs.copyFileSync(font, path.join(publicDir, fontName)); }
  serveUrl = await bundle({ entryPoint: path.join(HERE, "src", "index.ts"), publicDir, rootDir: HERE, onProgress: () => {}, ...(bundleDir ? { outDir: bundleDir } : {}) });
}
const results = []; let failed = 0;
for (const [i, j] of jobs.entries()) {
  const browserLogs = [];
  const onBrowserLog = (l) => { if (l && /error|warn/i.test(String(l.type))) browserLogs.push(String(l.text).slice(0, 200)); };
  try {
    const program = JSON.parse(fs.readFileSync(j.program, "utf8")); program.fontFile = fontName;
    const inputProps = { program };
    const composition = await selectComposition({ serveUrl, id: "CodeScene", inputProps, browserExecutable: browser, onBrowserLog });
    fs.mkdirSync(path.dirname(path.resolve(j.out)), { recursive: true });
    if (stills) {
      const frame = Math.max(0, Math.min(composition.durationInFrames - 1, Number(j.frame) || Math.floor(composition.durationInFrames / 2)));
      await renderStill({ composition, serveUrl, output: j.out, frame, inputProps, imageFormat: "png", browserExecutable: browser, overwrite: true, onBrowserLog });
    } else {
      await renderMedia({ composition, serveUrl, codec: "h264", outputLocation: j.out, inputProps, muted: true, overwrite: true, pixelFormat: "yuv420p",
        crf: draft ? 30 : 20, scale: draft ? 0.5 : 1, concurrency: Math.max(1, Math.min(4, os.cpus().length)), x264Preset: draft ? "ultrafast" : "medium", browserExecutable: browser, onBrowserLog,
        onProgress: ({ renderedFrames }) => { if (renderedFrames % 120 === 0) log(`scene ${i + 1}/${jobs.length} frame ${renderedFrames}/${composition.durationInFrames}`); } });
    }
    log(`scene ${i + 1}/${jobs.length} ${stills ? "still" : "video"} done`);
    results.push({ out: j.out, ok: true, error: "" });
  } catch (e) {
    failed++;
    const msg = (e && e.message ? e.message : String(e)).slice(0, 380) + (browserLogs.length ? " | browser: " + browserLogs.slice(-2).join(" | ") : "");
    log(`scene ${i + 1} FAILED: ${msg}`);
    results.push({ out: j.out, ok: false, error: msg });
  }
}
if (reportFile) fs.writeFileSync(reportFile, JSON.stringify({ jobs: results }));
if (!bundleDir) fs.rmSync(tmp, { recursive: true, force: true });
process.exit(failed ? 3 : 0);
