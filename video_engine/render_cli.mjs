#!/usr/bin/env node
import path from "node:path";
import fs from "node:fs";
import { fileURLToPath } from "node:url";
import { bundle } from "@remotion/bundler";
import { renderMedia, selectComposition } from "@remotion/renderer";
import { spawn } from "node:child_process";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
function arg(n, f = null) { const i = process.argv.indexOf("--" + n); return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : f; }

const payloadPath = arg("payload");
const audioPath = arg("audio");
const outPath = arg("out", "out/scene.mp4");
const compId = arg("comp", "Scene-9x16");
const quality = arg("quality", "production");

if (!payloadPath || !fs.existsSync(payloadPath)) { console.error("[render_cli] payload not found: " + payloadPath); process.exit(2); }

const raw = JSON.parse(fs.readFileSync(payloadPath, "utf8"));
const sceneIdx = raw.idx ?? "0";
const qaDir = path.join(path.dirname(path.resolve(outPath)), "..");
const payload = { ...raw };
if (!payload.aspectRatio) payload.aspectRatio = compId === "Scene-16x9" ? "16:9" : compId === "Scene-1x1" ? "1:1" : "9:16";
if (!payload.durationSec) payload.durationSec = 10;

const publicDir = path.join(__dirname, "public");
fs.mkdirSync(publicDir, { recursive: true });
let audioFile = null;
if (audioPath && fs.existsSync(audioPath)) {
  audioFile = path.basename(audioPath);
  fs.copyFileSync(audioPath, path.join(publicDir, audioFile));
  payload.audioPath = audioFile;
}

const qa = { scene: sceneIdx, quality, started_at: new Date().toISOString(), errors: [] };
try {
  const entry = path.join(__dirname, "src", "index.ts");
  const bundleLocation = await bundle(entry, undefined, { onProgress: () => {} });
  const composition = await selectComposition({ serveUrl: bundleLocation, id: compId, inputProps: { payload } });
  const crf = quality === "preview" ? 23 : quality === "draft" ? 20 : 16;
  const concurrency = quality === "preview" ? 4 : quality === "draft" ? 3 : 2;
  fs.mkdirSync(path.dirname(path.resolve(outPath)), { recursive: true });
  const tmpOut = path.resolve(outPath).replace(/\.mp4$/, ".video-only.mp4");
  await renderMedia({ composition, serveUrl: bundleLocation, codec: "h264", outputLocation: tmpOut, inputProps: { payload }, chromiumOptions: { gl: "angle", args: ["--no-sandbox", "--disable-dev-shm-usage"] }, concurrency, crf, onProgress: ({ progress }) => { const pct = Math.round(progress * 100); if (pct % 10 === 0) process.stdout.write("\r[render] " + pct + "%"); } });
  process.stdout.write("\n");
  if (audioFile) {
    await new Promise((res, rej) => {
      const ff = spawn("ffmpeg", ["-y", "-i", tmpOut, "-i", path.join(publicDir, audioFile), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-movflags", "+faststart", "-shortest", path.resolve(outPath)], { stdio: ["ignore", "ignore", "pipe"] });
      let err = ""; ff.stderr.on("data", (d) => { err += d.toString(); });
      ff.on("close", (code) => (code === 0 ? res() : rej(new Error("ffmpeg failed: " + err.slice(-400)))));
    });
    fs.unlinkSync(tmpOut);
  } else {
    fs.renameSync(tmpOut, path.resolve(outPath));
  }
  qa.ok = true; qa.finished_at = new Date().toISOString(); qa.output = path.resolve(outPath); qa.bytes = fs.statSync(path.resolve(outPath)).size;
} catch (err) {
  qa.ok = false; qa.errors.push(String(err && err.stack || err).slice(0, 2000));
  fs.mkdirSync(qaDir, { recursive: true });
  fs.writeFileSync(path.join(qaDir, "qa_report_scene_" + sceneIdx + ".json"), JSON.stringify(qa, null, 2));
  console.error("[render_cli] FAILED: " + String(err).slice(0, 800));
  process.exit(1);
}
fs.mkdirSync(qaDir, { recursive: true });
fs.writeFileSync(path.join(qaDir, "qa_report_scene_" + sceneIdx + ".json"), JSON.stringify(qa, null, 2));
console.log("[render_cli] OK → " + path.resolve(outPath) + " (" + qa.bytes + " bytes)");
