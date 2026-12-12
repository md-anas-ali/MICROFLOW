#!/usr/bin/env node
// Dry-run of one AI-written 3D scene WITHOUT a browser: lint -> syntax -> build -> evaluate at several times -> sanity checks.
// It uses the real `three` package (pure JS, needs no GPU), so API mistakes in the AI code (wrong method, undefined variable,
// NaN transforms, state that accumulates between frames ...) surface here in milliseconds, with the exact line, and the error
// text goes straight back to the model. Expensive browser stills are only rendered for code that already passes.
//   node scene3d_check.mjs --program program.json [--times 0.08,0.5,0.92] [--stub]
// stdout: ONE json object {ok, errors:[...], warnings:[...], offscreen:[...], stats:{...}}.  Exit code is always 0 unless the script itself crashes (2).
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const get = (k, d = null) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const out = (o) => { process.stdout.write(JSON.stringify(o) + "\n"); };

const programFile = get("--program");
if (!programFile) { out({ ok: false, errors: ["--program is required"], warnings: [], offscreen: [], stats: {} }); process.exit(2); }
const program = JSON.parse(fs.readFileSync(programFile, "utf8"));
const fractions = (get("--times", "0.08,0.5,0.92") || "").split(",").map(Number).filter((x) => x >= 0 && x <= 1);
const errors = [], warnings = [], offscreen = [], stats = {};

const { lintCode, buildRuntime, SceneError } = await import(pathToFileURL(path.join(HERE, "src/three3d/sandbox.mjs")).href);
const { makeKit } = await import(pathToFileURL(path.join(HERE, "src/three3d/kit.mjs")).href);
const code = String(program.code || "");

// 1. lint (things the sandbox forbids)
for (const l of lintCode(code)) errors.push(`line ${l.line}: ${l.message}`);

// 2. syntax (V8 gives an exact line)
try { new vm.Script("(function(THREE,K){" + code + "\n})", { filename: "ai-scene.js" }); }
catch (e) {
  const m = /ai-scene\.js:(\d+)/.exec(String(e.stack));
  const line = m ? Number(m[1]) : 0;
  errors.push(`syntax error${line ? ` at line ${line}` : ""}: ${e.message}${line ? ` -> ${JSON.stringify((code.split("\n")[line - 1] || "").trim().slice(0, 120))}` : ""}`);
}
if (errors.length) { out({ ok: false, errors, warnings, offscreen, stats }); process.exit(0); }

// 3. THREE
let THREE = null;
try { THREE = await import("three"); } catch { /* not installed */ }
if (!THREE && args.includes("--stub")) THREE = (await import(pathToFileURL(path.join(HERE, "test/three_stub.mjs")).href)).THREE;
if (!THREE) { out({ ok: true, skipped: "the `three` package is not installed here: dry-run skipped, browser stills will check the scene", errors, warnings, offscreen, stats }); process.exit(0); }
const real = !args.includes("--stub");
const K = makeKit(THREE);

// 4. build + evaluate
const fps = program.fps || 30, dur = program.durationSec || 5;
const frames = [...new Set(fractions.map((f) => Math.max(0, Math.min(Math.round(dur * fps) - 1, Math.round(f * dur * fps)))))];
let rt = null;
try {
  rt = buildRuntime({ THREE, K, program });
  let worst = 0;
  for (const f of frames) { const t0 = performance.now(); rt.evaluate(f); worst = Math.max(worst, performance.now() - t0); }
  stats.ms_per_frame = Math.round(worst);
  if (worst > 200) warnings.push(`update() is slow (${Math.round(worst)} ms per frame in Node): avoid loops over thousands of objects every frame`);
} catch (e) {
  errors.push(e instanceof SceneError ? e.message : `[scene3d] ${e && e.message ? e.message : e}`);
}

if (rt && !errors.length) {
  // 5. anchors / tracks the director relies on
  const have = new Set(rt.anchorNames());
  const needA = (program.requiredAnchors || []).filter((a) => !have.has(a));
  if (needA.length) errors.push(`ctx.anchor(name, target) was never called for: ${needA.join(", ")}. Registered anchors: [${[...have].join(", ") || "none"}]. Register EXACTLY these names in build(ctx) (the callouts and the camera point at them).`);
  const needT = (program.requiredTracks || []).filter((t) => !rt.tracksRead.has(t));
  if (needT.length) errors.push(`the director's track(s) ${needT.join(", ")} are never read: call ctx.T('${needT[0]}') inside update(ctx) and use the value (0..1) to drive the animation.`);
  if (rt.unknownTracks.size) warnings.push(`update() reads unknown track(s): ${[...rt.unknownTracks].join(", ")} (they stay 0)`);

  // 6. geometry budget, NaN, emptiness
  let meshes = 0, tris = 0, lights = 0, bad = null; const box = new THREE.Box3();
  rt.scene.traverse((o) => {
    if (o.isLight) lights++;
    if (o.isMesh || o.isInstancedMesh) {
      meshes++;
      const g = o.geometry; const n = g ? (g.index ? g.index.count : g.attributes?.position?.count || 0) / 3 : 0;
      tris += n * (o.isInstancedMesh ? o.count : 1);
    }
    const p = o.position; if (p && !bad && (!Number.isFinite(p.x) || !Number.isFinite(p.y) || !Number.isFinite(p.z))) bad = o.name || o.type;
    if (o.scale && !bad && !(Number.isFinite(o.scale.x) && Number.isFinite(o.scale.y) && Number.isFinite(o.scale.z))) bad = o.name || o.type;
  });
  stats.meshes = meshes; stats.triangles = Math.round(tris); stats.lights = lights; stats.anchors = [...have];
  if (bad) errors.push(`object "${bad}" has a NaN/Infinity position or scale (check divisions by zero and K.explode / ctx.T values)`);
  if (!meshes) errors.push("the scene contains no mesh: build(ctx) must add visible objects to ctx.scene (scene.add(...))");
  if (meshes > 4000) errors.push(`${meshes} separate meshes is too many to render: use K.instanced(...) for repeated parts (one draw call for thousands of copies)`);
  if (tris > 1_500_000) errors.push(`about ${Math.round(tris / 1000)}k triangles is too heavy for the renderer (limit 1500k): lower segment counts or use fewer instances`);
  else if (tris > 600_000) warnings.push(`${Math.round(tris / 1000)}k triangles: rendering will be slow`);
  if (real) {
    try { box.setFromObject(rt.scene, true); const sz = box.getSize(new THREE.Vector3()); const m = Math.max(sz.x, sz.y, sz.z); if (m > 400) warnings.push(`the scene spans ${m.toFixed(0)} units; keep the hero object within about 3 units`); } catch { /* ignore */ }

    // 7. update() must be a pure function of time (no state that accumulates between frames)
    const sig = () => { let h = 0; rt.scene.traverse((o) => { const e = o.matrixWorld && o.matrixWorld.elements; if (e) for (let i = 0; i < 16; i++) h = (h * 31 + Math.round(e[i] * 1e4)) | 0; }); return h; };
    try {
      const f = frames[Math.min(1, frames.length - 1)] ?? 0, g = frames[frames.length - 1] ?? 0;
      rt.evaluate(f); const a = sig(); rt.evaluate(g); rt.evaluate(f); const b = sig();
      if (a !== b) errors.push("update(ctx) is not a pure function of ctx.t: rendering the same time twice gives different poses (state accumulates, e.g. `obj.position.y += ...` or `rotation.y += ...`). Always ASSIGN absolute values computed from ctx.t / ctx.T(...).");
    } catch (e) { errors.push(e instanceof SceneError ? e.message : String(e.message || e)); }

    // 8. do the director's callouts point at something that is on screen when they are shown?
    for (const c of program.callouts || []) {
      try {
        const tm = (c.from + Math.min(c.to, c.from + 2.0)) / 2; rt.evaluate(Math.round(tm * fps));
        const s = rt.screen[c.anchor];
        if (s && !s.visible) offscreen.push({ id: c.id, anchor: c.anchor, t: tm });
      } catch { /* the earlier evaluate would already have reported it */ }
    }
  }
}
out({ ok: errors.length === 0, errors, warnings, offscreen, stats });
