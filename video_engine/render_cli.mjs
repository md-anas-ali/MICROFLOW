#!/usr/bin/env node
import { bundle } from "@remotion/bundler";
import { renderMedia, selectComposition } from "@remotion/renderer";
import path from "node:path";
import fs from "node:fs";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function arg(name, fallback = null) {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

const payloadPath = arg("payload");
const audioPath = arg("audio");
const outPath = arg("out", "out/scene.mp4");
const compId = arg("comp", "Scene-9x16");

if (!payloadPath || !fs.existsSync(payloadPath)) {
  console.error(`Payload not found: ${payloadPath}`);
  process.exit(1);
}

const payload = JSON.parse(fs.readFileSync(payloadPath, "utf-8"));

// Copy audio next to the public folder so staticFile() can resolve it
const publicDir = path.join(__dirname, "public");
fs.mkdirSync(publicDir, { recursive: true });
let audioFile = null;
if (audioPath && fs.existsSync(audioPath)) {
  audioFile = path.basename(audioPath);
  fs.copyFileSync(audioPath, path.join(publicDir, audioFile));
}

const entry = path.join(__dirname, "src", "index.ts");
const bundleLocation = await bundle(entry);
const composition = await selectComposition({
  serveUrl: bundleLocation,
  id: compId,
  inputProps: { payload, audioSrc: audioFile },
});

const outDir = path.dirname(path.resolve(outPath));
fs.mkdirSync(outDir, { recursive: true });

await renderMedia({
  composition,
  serveUrl: bundleLocation,
  codec: "h264",
  outputLocation: outPath,
  inputProps: { payload, audioSrc: audioFile },
  chromiumOptions: { gl: "angle" },
  concurrency: 2,
  onProgress: ({ progress }) => {
    if (Math.round(progress * 100) % 10 === 0) process.stdout.write(`\rRendering ${Math.round(progress * 100)}%`);
  },
});

console.log(`\nRendered → ${outPath}`);
