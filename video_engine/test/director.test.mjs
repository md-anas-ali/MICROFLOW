// Logic tests for the ProductionDirector (no browser needed): node --test test/
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { build } from "esbuild";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const out = path.join(fs.mkdtempSync(path.join(ROOT, ".t-")), "d.mjs");
await build({ stdin: { contents: `export * from "./src/director/ProductionDirector.ts";`, resolveDir: ROOT, loader: "ts" }, bundle: true, platform: "node", format: "esm", outfile: out, packages: "external", logLevel: "error" });
const D = await import(pathToFileURL(out).href);
test.after(() => fs.rmSync(path.dirname(out), { recursive: true, force: true }));
const work = fs.mkdtempSync(path.join(os.tmpdir(), "dt-"));

test("normalize accepts aliases and clamps", () => {
  const p = D.normalizePayload({ aspect_ratio: "vertical", style: "chalk", durationSec: 500, environment: "village", physics_vfx: { gravity: 1 }, characters: [{ id: "a b", role: "zzz", x: 9 }] });
  assert.equal(p.aspect, "9:16"); assert.equal(p.mode, "whiteboard"); assert.equal(p.durationSec, 120);
  assert.equal(p.env.set, "village"); assert.ok(p.physics); assert.equal(p.characters[0].id, "a_b"); assert.ok(p.characters[0].x <= 0.96);
  assert.equal(p.camera, undefined);
});
test("director fixes overlap, forces grain 0 and keeps pacing", () => {
  const r = D.direct({ durationSec: 6, aspect: "16:9", mode: "2d_story", background: "#123456", lines: [], caption: "রহিম বাজারে যাচ্ছে", characters: [{ id: "a", x: 0.5 }, { id: "b", x: 0.51 }, { id: "c", x: 0.5 }], bubbles: [{ text: "হ্যালো", speaker: "ghost" }] }, { workDir: work });
  const cs = r.payload.characters; assert.ok(cs[1].x - cs[0].x > 0.02 || Math.abs(cs[2].x - cs[1].x) > 0.02);
  assert.equal(r.payload.camera.grain, 0); assert.equal(r.payload.pacing.tension.length, 6);
  assert.equal(r.payload.bubbles[0].speaker, "a"); assert.ok(r.stages.includes("storyboard"));
});
test("continuity reverts outfit drift across scenes", () => {
  D.direct({ idx: 1, durationSec: 3, characters: [{ id: "rahim", outfit: "panjabi", role: "hero" }] }, { workDir: work });
  const r = D.direct({ idx: 2, durationSec: 3, characters: [{ id: "rahim", outfit: "jersey", role: "hero" }] }, { workDir: work });
  assert.equal(r.payload.characters[0].outfit, "panjabi"); assert.ok(r.continuity.conflicts.length === 1);
});
test("subtitle checker flags caption/speech mismatch and normalises", () => {
  const r = D.direct({ durationSec: 3, caption: "সম্পূর্ণ আলাদা বাক্য এখানে", words: [{ start: 0, end: 1, text: "রহিম" }, { start: 1, end: 2, text: "বাজারে" }] }, { workDir: work });
  assert.equal(r.subtitle.ok, false);
});
test("quality plan downgrades on retry and keeps integer scales", () => {
  const p = D.normalizePayload({ durationSec: 5 });
  const a = D.planQuality(p, { workDir: work, memGB: 7, cpus: 2 }), b = D.planQuality(p, { workDir: work, memGB: 7, cpus: 2, attempt: 2 });
  assert.ok(b.scale < a.scale && b.crf > a.crf); assert.equal((1080 * b.scale) % 1, 0);
});
