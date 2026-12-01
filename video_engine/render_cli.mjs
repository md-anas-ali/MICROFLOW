#!/usr/bin/env node
// Renders one scene: node video_engine/render_cli.mjs --payload P.json --audio A.mp3 --out O.mp4 [--draft]
// Exit codes: 0 ok, 2 bad arguments or payload, 3 render failure.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { bundle } from "@remotion/bundler";
import { renderMedia, selectComposition } from "@remotion/renderer";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ENTRY = path.join(HERE, "src", "index.ts");
const ASPECTS = new Set(["9:16", "16:9", "1:1"]);
const MODES = new Set([
  "2d_story", "cartoon", "explainer", "documentary",
  "whiteboard", "infographic", "map", "motion_graphics",
]);

function parseArgs(argv) {
  const out = { payload: null, audio: null, out: null, draft: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--draft") out.draft = true;
    else if (a === "--payload") out.payload = argv[++i];
    else if (a === "--audio") out.audio = argv[++i];
    else if (a === "--out") out.out = argv[++i];
    else throw new Error(`unknown argument: ${a}`);
  }
  if (!out.payload || !out.out) throw new Error("--payload and --out are required");
  return out;
}

function validatePayload(p) {
  if (!ASPECTS.has(p.aspect)) throw new Error(`aspect must be 9:16, 16:9 or 1:1, got ${p.aspect}`);
  if (!MODES.has(p.mode)) throw new Error(`unknown mode ${p.mode}`);
  if (typeof p.durationSec !== "number" || !(p.durationSec > 0 && p.durationSec <= 120)) {
    throw new Error("durationSec must be a number in (0, 120]");
  }
  if (!Array.isArray(p.lines)) throw new Error("lines must be an array");
  if (typeof p.background !== "string" || !/^#[0-9a-fA-F]{6}$/.test(p.background)) {
    throw new Error("background must be #rrggbb");
  }
}

async function main() {
  let args;
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (e) {
    console.error(`[render] ${e.message}`);
    return 2;
  }

  let payload;
  try {
    payload = JSON.parse(fs.readFileSync(args.payload, "utf8"));
    validatePayload(payload);
  } catch (e) {
    console.error(`[render] bad payload: ${e.message}`);
    return 2;
  }

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "mf-scene-"));
  const publicDir = path.join(tmp, "public");
  fs.mkdirSync(publicDir);
  try {
    let audioFile = null;
    if (args.audio) {
      if (!fs.existsSync(args.audio) || fs.statSync(args.audio).size === 0) {
        console.error(`[render] audio missing or empty: ${args.audio}`);
        return 2;
      }
      audioFile = "voice" + path.extname(args.audio);
      fs.copyFileSync(args.audio, path.join(publicDir, audioFile));
    }
    if (payload.image) {
      const src = path.resolve(payload.image);
      if (!fs.existsSync(src)) {
        console.error(`[render] image missing: ${src}`);
        return 2;
      }
      const name = "bg" + path.extname(src);
      fs.copyFileSync(src, path.join(publicDir, name));
      payload.image = name;
    }

    const serveUrl = await bundle({ entryPoint: ENTRY, publicDir, onProgress: () => {} });
    const inputProps = { payload, audioFile };
    const composition = await selectComposition({ serveUrl, id: "Scene", inputProps });

    await renderMedia({
      composition,
      serveUrl,
      codec: "h264",
      outputLocation: args.out,
      inputProps,
      scale: args.draft ? 0.5 : 1,
      crf: args.draft ? 28 : 18,
      overwrite: true,
      onProgress: ({ renderedFrames, encodedFrames }) => {
        if (renderedFrames % 60 === 0) console.error(`[render] frame ${renderedFrames} encoded ${encodedFrames}`);
      },
    });
    const size = fs.existsSync(args.out) ? fs.statSync(args.out).size : 0;
    if (size === 0) {
      console.error("[render] output file is empty");
      return 3;
    }
    console.log(JSON.stringify({ ok: true, out: args.out, bytes: size, aspect: payload.aspect, mode: payload.mode }));
    return 0;
  } catch (e) {
    console.error(`[render] failed: ${e && e.stack ? e.stack : e}`);
    return 3;
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

main().then((code) => process.exit(code));
