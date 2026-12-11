#!/usr/bin/env node
// Renders the zero-asset scene programs. program.kind === "explainer3d" -> composition "Explainer3D" (AI-written Three.js code, WebGL on the
// CPU via ANGLE/SwiftShader); anything else -> the old "CodeScene" composition (not part of this build).
//   node render_lib.mjs --jobs jobs.json [--report report.json] [--bundle-dir DIR] [--font FILE] [--draft] [--stills]
// jobs.json = [{ "program": "/tmp/p0.json", "out": "/tmp/anim_0.mp4" }, ...]            (video only; audio is muxed by Python)
//   --stills : render ONE png per job instead (job.frame = frame number): the fast preflight that catches crashes and blank pictures
//   MF_GL=swangle|angle|angle-egl|egl|vulkan : WebGL backend of headless Chrome (default swangle = SwiftShader on the CPU)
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
// WebGL backend of headless Chrome. "swangle" = ANGLE on top of SwiftShader (CPU WebGL2): the only backend that works on a GitHub runner
// without a GPU. MF_GL may override it, but only with a value Remotion knows (a typo would silently give a black canvas).
const GL_MODES = ["swangle", "angle", "angle-egl", "egl", "vulkan"];
const GL = GL_MODES.includes(process.env.MF_GL) ? process.env.MF_GL : "swangle";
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
  try {
    serveUrl = await bundle({ entryPoint: path.join(HERE, "src", "index.ts"), publicDir, rootDir: HERE, onProgress: () => {}, ...(bundleDir ? { outDir: bundleDir } : {}) });
  } catch (e) {
    const msg = String(e && e.stack ? e.stack : e).slice(0, 2400);
    console.error("[render_lib] BUNDLE FAILED (webpack could not build the engine):\n" + msg);
    if (reportFile) fs.writeFileSync(reportFile, JSON.stringify({ fatal: msg, jobs: [] }));
    process.exit(4);
  }
}
const results = []; let failed = 0;
for (const [i, j] of jobs.entries()) {
  const browserLogs = [];
  const onBrowserLog = (l) => { if (l && (/error|warn/i.test(String(l.type)) || /scene3d|mf-gl|THREE\./.test(String(l.text)))) browserLogs.push(String(l.text).slice(0, 600)); };
  try {
    const program = JSON.parse(fs.readFileSync(j.program, "utf8")); program.fontFile = fontName;
    const inputProps = { program };
    const is3d = program.kind === "explainer3d";
    const chromiumOptions = is3d ? { gl: GL, enableMultiProcessOnLinux: true } : undefined;   // WebGL without a GPU (SwiftShader)
    const timeoutInMilliseconds = is3d ? 240000 : undefined;                                // first frame compiles shaders on the CPU
    const composition = await selectComposition({ serveUrl, id: is3d ? "Explainer3D" : "CodeScene", inputProps, browserExecutable: browser, onBrowserLog, chromiumOptions, timeoutInMilliseconds });
    fs.mkdirSync(path.dirname(path.resolve(j.out)), { recursive: true });
    if (stills) {
      const frame = Math.max(0, Math.min(composition.durationInFrames - 1, Number(j.frame) || Math.floor(composition.durationInFrames / 2)));
      await renderStill({ composition, serveUrl, output: j.out, frame, inputProps, imageFormat: "png", browserExecutable: browser, overwrite: true, onBrowserLog, chromiumOptions, timeoutInMilliseconds });
    } else {
      await renderMedia({ composition, serveUrl, codec: "h264", outputLocation: j.out, inputProps, muted: true, overwrite: true, pixelFormat: "yuv420p",
        crf: draft ? 30 : 20, scale: draft ? 0.5 : 1, concurrency: Math.max(1, Math.min(is3d ? Number(process.env.MF_3D_CONCURRENCY || 3) : 4, os.cpus().length)), x264Preset: draft ? "ultrafast" : "medium", browserExecutable: browser, onBrowserLog, chromiumOptions, timeoutInMilliseconds,
        onProgress: ({ renderedFrames }) => { if (renderedFrames % 120 === 0) log(`scene ${i + 1}/${jobs.length} frame ${renderedFrames}/${composition.durationInFrames}`); } });
    }
    if (is3d) { const bad = browserLogs.filter((x) => /THREE\.WebGL(Program|Renderer|Shader)|Shader Error|\[scene3d\]|GL_INVALID|WebGL: INVALID|CONTEXT_LOST|BLANK_CANVAS/.test(x)); if (bad.length) throw new Error("WebGL/three.js reported errors: " + bad.slice(0, 2).join(" | ")); }
    log(`scene ${i + 1}/${jobs.length} ${stills ? "still" : "video"} done`);
    results.push({ out: j.out, ok: true, error: "" });
  } catch (e) {
    failed++;
    const msg = (e && e.message ? e.message : String(e)).slice(0, 900) + (browserLogs.length ? " | browser: " + browserLogs.slice(-3).join(" | ") : "");
    log(`scene ${i + 1} FAILED: ${msg}`);
    results.push({ out: j.out, ok: false, error: msg });
  }
}
if (reportFile) fs.writeFileSync(reportFile, JSON.stringify({ jobs: results }));
if (!bundleDir) fs.rmSync(tmp, { recursive: true, force: true });
process.exit(failed ? 3 : 0);
