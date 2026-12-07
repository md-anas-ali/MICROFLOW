#!/usr/bin/env node
// MicroFlow Universal Studio renderer (runs on GitHub Actions only).
//
//   node video_engine/render_cli.mjs --payload /tmp/scene_N_payload.json --audio /tmp/scene_N_trim.mp3 --out /tmp/scene_N_anim.mp4
//        [--draft] [--preview] [--formats 9:16,16:9,1:1] [--apply-trim] [--keep-temp] [--qa FILE] [--font FILE] [--attempts N]
//
// Steps: director (validate + fix payload) -> audio mastering (voice chain, SFX, reverb, pan, -14 LUFS) -> Remotion bundle/render
//        -> mux mastered audio -> visual QA (blank/clipped/frozen) -> QA report -> temp cleanup.
// Exit codes: 0 ok, 2 bad arguments / payload / missing audio, 3 render failure (callers fall back to the Pillow engine).
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { pathToFileURL, fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ENTRY = path.join(HERE, "src", "index.ts");
const log = (...a) => console.error("[render]", ...a);
const ASPECT_FILE = { "9:16": "9x16", "16:9": "16x9", "1:1": "1x1" };

function parseArgs(argv) {
  const o = { payload: null, audio: null, out: null, draft: false, preview: false, formats: [], applyTrim: false, keepTemp: false, qa: null, font: null, attempts: 3 };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]; const val = () => { if (i + 1 >= argv.length) throw new Error(`${a} needs a value`); return argv[++i]; };
    if (a === "--draft") o.draft = true;
    else if (a === "--preview") o.preview = true;
    else if (a === "--apply-trim") o.applyTrim = true;
    else if (a === "--keep-temp") o.keepTemp = true;
    else if (a === "--payload") o.payload = val();
    else if (a === "--audio") o.audio = val();
    else if (a === "--out") o.out = val();
    else if (a === "--qa") o.qa = val();
    else if (a === "--font") o.font = val();
    else if (a === "--formats") o.formats = val().split(",").map((s) => s.trim()).filter(Boolean);
    else if (a === "--attempts") o.attempts = Math.max(1, Math.min(5, parseInt(val(), 10) || 3));
    else throw new Error(`unknown argument: ${a}`);
  }
  if (!o.payload || !o.out) throw new Error("--payload and --out are required");
  for (const f of o.formats) if (!(f in ASPECT_FILE)) throw new Error(`--formats: unsupported aspect ${f} (use 9:16, 16:9, 1:1)`);
  return o;
}

/** Compile the Node-only TypeScript modules (director + audio mastering) with esbuild next to node_modules, then import them. */
async function loadNodeModules(buildDir) {
  const { build } = await import("esbuild");
  fs.mkdirSync(buildDir, { recursive: true });
  const outfile = path.join(buildDir, "studio_node.mjs");
  await build({
    stdin: {
      contents: `export * from "./src/director/ProductionDirector.ts"; export * from "./src/engines/AudioMasteringSync.ts";`,
      resolveDir: HERE, loader: "ts", sourcefile: "studio_node_entry.ts",
    },
    bundle: true, platform: "node", format: "esm", target: "node20", outfile, packages: "external", logLevel: "error", sourcemap: false,
  });
  return import(pathToFileURL(outfile).href + "?v=" + Date.now());
}

function ffmpeg(args) {
  const r = spawnSync("ffmpeg", ["-y", "-v", "error", ...args], { encoding: "utf8", maxBuffer: 1 << 26 });
  return { ok: r.status === 0, err: (r.stderr || "").slice(-600) };
}
function browserExecutable() {
  for (const k of ["REMOTION_BROWSER_EXECUTABLE", "CHROME_PATH", "PUPPETEER_EXECUTABLE_PATH", "CHROMIUM_PATH"]) if (process.env[k] && fs.existsSync(process.env[k])) return process.env[k];
  return undefined;
}

async function renderOne({ mods, payloadRaw, args, outFile, aspect, tmp, serveCache }) {
  const raw = { ...payloadRaw, ...(aspect ? { aspect } : {}) };
  const workDir = path.join(tmp, "work"); fs.mkdirSync(workDir, { recursive: true });
  let lastErr = null; const t0 = Date.now();
  for (let attempt = 0; attempt < args.attempts; attempt++) {
    const d = mods.direct(raw, { audioFile: args.audio, fontPath: args.font, draft: args.draft, preview: args.preview, workDir, attempt });
    const p = d.payload; const q = d.quality;
    const sceneTmp = path.join(tmp, `s${attempt}_${(aspect || p.aspect).replace(":", "x")}`); const publicDir = path.join(sceneTmp, "public"); fs.mkdirSync(publicDir, { recursive: true });
    try {
      // --- audio: trim (optional) + mastering (voice chain + SFX + reverb + panning + two-pass loudnorm)
      let masteredName = null; let masterRep = null; let voice = args.audio;
      if (voice && d.trim && args.applyTrim) {
        const trimmed = path.join(sceneTmp, "voice_trim.wav"); const r = ffmpeg(["-i", voice, "-ss", d.trim.inSec.toFixed(3), "-to", d.trim.outSec.toFixed(3), "-ar", "48000", trimmed]);
        if (r.ok) { voice = trimmed; p.durationSec = Math.round((d.trim.outSec - d.trim.inSec) * 30) / 30; p.words = (p.words || []).map((w) => ({ ...w, start: Math.max(0, w.start - d.trim.inSec), end: Math.max(0, w.end - d.trim.inSec) })); log(`auto-trim applied: ${d.trim.inSec.toFixed(2)}-${d.trim.outSec.toFixed(2)}s`); }
      }
      if (voice) {
        const mastered = path.join(sceneTmp, "mastered.wav"); const spec = p.audioSync || { reverb: "none" };
        const panLines = spec.panByCharacter && (p.dialogue || []).length ? p.dialogue.filter((l) => l.end > l.start).map((l) => ({ start: l.start, end: l.end, pan: Math.max(-0.8, Math.min(0.8, ((p.characters || []).find((c) => c.id === l.speaker)?.x ?? 0.5) * 2 - 1)) })) : undefined;
        masterRep = mods.masterScene({ voice, out: mastered, sfxCues: spec.sfxCues || [], sfxDir: process.env.SFX_DIR || "/tmp", reverb: spec.reverb || "none", durationSec: p.durationSec, panLines });
        if (!masterRep.ok) { log("mastering failed, using raw voice:", masterRep.error); const raw48 = path.join(sceneTmp, "raw48.wav"); if (ffmpeg(["-i", voice, "-ar", "48000", "-ac", "2", raw48]).ok) fs.copyFileSync(raw48, mastered); }
        if (fs.existsSync(mastered)) { masteredName = "mastered.wav"; fs.copyFileSync(mastered, path.join(publicDir, masteredName)); }
      }
      // --- assets into the Remotion public dir
      let fontFile = null; if (d.assets.font) { fontFile = "font" + path.extname(d.assets.font); fs.copyFileSync(d.assets.font, path.join(publicDir, fontFile)); }
      if (d.assets.bgVideo) { const n = "bgv" + path.extname(d.assets.bgVideo); fs.copyFileSync(d.assets.bgVideo, path.join(publicDir, n)); p.bgVideo = n; }
      if (d.assets.image) { const n = "bg" + path.extname(d.assets.image); fs.copyFileSync(d.assets.image, path.join(publicDir, n)); p.image = n; }
      // --- bundle once per public dir (public dir differs per attempt/format, so bundle is cheap-cached by webpack in the tmp dir)
      const { bundle } = await import("@remotion/bundler"); const { renderMedia, selectComposition } = await import("@remotion/renderer");
      const serveUrl = await bundle({ entryPoint: ENTRY, publicDir, onProgress: () => {}, rootDir: HERE }); serveCache.push(serveUrl);
      const inputProps = { payload: p, audioFile: null, fontFile };
      const browser = browserExecutable();
      const composition = await selectComposition({ serveUrl, id: "Scene", inputProps, browserExecutable: browser, chromiumOptions: { gl: q.gl } });
      const silent = path.join(sceneTmp, "video.mp4");
      log(`render ${p.aspect} ${composition.width}x${composition.height} ${composition.durationInFrames}f scale=${q.scale} crf=${q.crf} workers=${q.concurrency} (${q.reason.join("; ")})`);
      await renderMedia({
        composition, serveUrl, codec: "h264", outputLocation: silent, inputProps, scale: q.scale, crf: q.crf, jpegQuality: q.jpegQuality, concurrency: q.concurrency,
        muted: true, overwrite: true, x264Preset: q.draft ? "ultrafast" : "medium", pixelFormat: "yuv420p", browserExecutable: browser, chromiumOptions: { gl: q.gl },
        onProgress: ({ renderedFrames }) => { if (renderedFrames % 90 === 0) log(`frame ${renderedFrames}/${composition.durationInFrames}`); },
      });
      // --- mux the mastered audio (video stream copied, audio AAC 192k) – exact duration, faststart
      fs.mkdirSync(path.dirname(path.resolve(outFile)), { recursive: true });
      const dur = composition.durationInFrames / composition.fps;
      const mux = masteredName
        ? ffmpeg(["-i", silent, "-i", path.join(publicDir, masteredName), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", dur.toFixed(3), "-movflags", "+faststart", outFile])
        : ffmpeg(["-i", silent, "-c:v", "copy", "-an", "-movflags", "+faststart", outFile]);
      if (!mux.ok) throw new Error("mux failed: " + mux.err);
      const bytes = fs.existsSync(outFile) ? fs.statSync(outFile).size : 0; if (!bytes) throw new Error("output file is empty");
      // --- visual error detection (expected size accounts for the draft scale)
      const sc = q.scale; const probe = mods.inspectVideo(outFile, { w: Math.round(composition.width * sc), h: Math.round(composition.height * sc), durationSec: dur, audio: !!masteredName });
      const blankMajor = probe.frames.length > 0 && probe.blank.length > probe.frames.length * 0.5;
      const qa = mods.buildQa(d, probe, { attempts: attempt + 1, seconds: +((Date.now() - t0) / 1000).toFixed(1), bytes });
      if (masterRep) qa.audio = { ...(qa.audio || { analysed: false, bpm: 0, emotion: p.emotion || "calm", beats: 0, silenceStart: 0 }), mastering: masterRep };
      if ((blankMajor || !probe.ok) && attempt + 1 < args.attempts) { lastErr = new Error("visual QA failed: " + probe.notes.join("; ")); log(String(lastErr), "- retrying with a lighter profile"); continue; }
      if (blankMajor) { const e = new Error("rendered video is blank: " + probe.notes.join("; ")); e.qa = qa; throw e; }
      return { qa, outFile, bytes, p };
    } catch (e) {
      lastErr = e; log(`attempt ${attempt + 1}/${args.attempts} failed: ${e && e.message ? e.message : e}`);
      if (e && e.qa) throw e;
    } finally { if (!args.keepTemp) fs.rmSync(sceneTmp, { recursive: true, force: true }); }
  }
  throw lastErr || new Error("render failed");
}

async function main() {
  let args;
  try { args = parseArgs(process.argv.slice(2)); } catch (e) { log(e.message); return 2; }
  let payloadRaw;
  try { payloadRaw = JSON.parse(fs.readFileSync(args.payload, "utf8")); if (!payloadRaw || typeof payloadRaw !== "object" || Array.isArray(payloadRaw)) throw new Error("payload must be a JSON object"); } catch (e) { log("bad payload:", e.message); return 2; }
  if (args.audio && (!fs.existsSync(args.audio) || fs.statSync(args.audio).size < 256)) { log(`audio missing or empty: ${args.audio}`); return 2; }

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "mf-scene-"));
  const buildDir = path.join(HERE, ".build-" + process.pid);
  const prevTmp = process.env.TMPDIR; process.env.TMPDIR = tmp; // Remotion/webpack temp bundles land inside our tmp dir and get cleaned with it
  const serveCache = [];
  try {
    let mods;
    try { mods = await loadNodeModules(buildDir); } catch (e) { log("cannot compile studio modules:", e && e.stack ? e.stack : e); return 3; }
    const probeDirect = mods.normalizePayload(payloadRaw);
    const primary = probeDirect.aspect; const wanted = args.formats.length ? [...new Set([primary, ...args.formats])] : [primary];
    const results = [];
    for (const asp of wanted) {
      const out = asp === primary ? args.out : args.out.replace(/(\.mp4)?$/, `_${ASPECT_FILE[asp]}.mp4`);
      try { const r = await renderOne({ mods, payloadRaw, args, outFile: out, aspect: asp === primary ? undefined : asp, tmp, serveCache }); results.push({ aspect: asp, out, bytes: r.bytes, qa: r.qa }); }
      catch (e) {
        log(`render failed for ${asp}:`, e && e.stack ? e.stack : e);
        if (asp === primary) { if (e && e.qa) fs.writeFileSync(args.qa || args.out + ".qa.json", JSON.stringify(e.qa, null, 1)); return 3; }
        results.push({ aspect: asp, out, bytes: 0, error: String(e && e.message ? e.message : e) });
      }
    }
    const main1 = results[0];
    const qaFile = args.qa || args.out.replace(/\.mp4$/, "") + ".qa.json";
    const report = { ...main1.qa, formats: results.map((r) => ({ aspect: r.aspect, out: r.out, bytes: r.bytes, error: r.error || null })) };
    fs.writeFileSync(qaFile, JSON.stringify(report, null, 1));
    console.log(JSON.stringify({ ok: true, out: args.out, bytes: main1.bytes, aspect: primary, mode: main1.qa.mode, qa: qaFile, qaOk: report.ok, warnings: report.counts.warn, errors: report.counts.error, formats: report.formats }));
    return 0;
  } catch (e) {
    log("failed:", e && e.stack ? e.stack : e); return 3;
  } finally {
    if (prevTmp === undefined) delete process.env.TMPDIR; else process.env.TMPDIR = prevTmp;
    if (!args.keepTemp) { for (const d of [tmp, buildDir]) fs.rmSync(d, { recursive: true, force: true }); for (const u of serveCache) { try { if (u && fs.existsSync(u)) fs.rmSync(u, { recursive: true, force: true }); } catch { /* ignore */ } } }
    else log(`temp kept: ${tmp}`);
  }
}

main().then((code) => process.exit(code));
