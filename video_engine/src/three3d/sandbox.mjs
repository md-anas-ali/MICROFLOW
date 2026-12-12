// Runs the AI-written scene code. Used by the browser renderer AND by the Node dry-run (scene3d_check.mjs), so a scene that
// passes the dry-run behaves the same in Remotion. Everything is deterministic: the picture is a pure function of the frame.
import { cameraAt, trackValue, clamp01 } from "./director.mjs";

// Things scene code must not do. The message is sent back to the model verbatim, so it says what to use instead.
export const DENY = [
  [/\bMath\s*\.\s*random\b/, "Math.random() is not deterministic (frames would flicker): use const rnd = K.rng(seed); rnd()"],
  [/\bDate\b|\bperformance\b|\bTHREE\s*\.\s*Clock\b/, "no clocks (Date / performance / THREE.Clock): the time is ctx.t (seconds) inside update(ctx)"],
  [/\b(fetch|XMLHttpRequest|WebSocket|importScripts|sendBeacon|EventSource)\b/, "no network access: there are no files or URLs, create everything with code"],
  [/\b(eval|Function)\s*\(|\bnew\s+Function\b/, "eval / Function are not allowed"],
  [/\bimport\s*\(|^\s*import\s|\brequire\s*\(|^\s*export\s/m, "no import / export / require: THREE and K are already given; end the code with `return { build(ctx){...}, update(ctx){...} };`"],
  [/\b(window|globalThis|localStorage|sessionStorage|indexedDB)\b/, "no access to window / globals: only THREE, K and ctx exist"],
  [/\bdocument\b/, "no DOM access: for textures use K.tex(w, h, (g2d, w, h) => {...}), K.noiseTex, K.gridTex, K.circuitTex, K.gradTex, K.textTex"],
  [/\b(setTimeout|setInterval|requestAnimationFrame|queueMicrotask)\b/, "no timers: animate inside update(ctx) from ctx.t"],
  [/\bTextureLoader|GLTFLoader|FontLoader|ImageLoader|FileLoader|TextGeometry\b/, "no loaders and no fonts/models: build geometry procedurally (K.rbox, K.slab, THREE.*Geometry, ExtrudeGeometry, LatheGeometry ...)"],
  [/\bctx\s*\.\s*camera\b|\bcamera\s*\.\s*(position|lookAt|fov|rotation)\b/, "do not touch the camera: the director moves it (it looks at the anchors you register with ctx.anchor)"],
];

/** -> [{line, message}] (line is 1-based inside the AI code). Comments and string contents are ignored. */
export function lintCode(code) {
  const out = [];
  const stripped = code.split("\n").map((l) => l.replace(/\/\/.*$/, "").replace(/(["'`])(?:\\.|(?!\1).)*\1/g, '""'));
  const text = stripped.join("\n");
  for (const [re, msg] of DENY) {
    const m = re.exec(text);
    if (m) out.push({ line: text.slice(0, m.index).split("\n").length, message: msg });
  }
  if (!/\bbuild\b/.test(text) || !/\bupdate\b/.test(text)) out.push({ line: 1, message: "the code must define build(ctx) and update(ctx) and end with `return { build, update };`" });
  return out;
}

const HEADER_LINES = 2;     // lines added in front of the AI code by wrapSource (so error lines can be mapped back)
const wrapSource = (code) => `"use strict";\n//# sourceURL=ai-scene.js\n${code}\n;return (typeof build === "function" && typeof update === "function") ? { build, update } : undefined;`;

export class SceneError extends Error {
  constructor(phase, message, line, snippet) { super(`[scene3d] ${phase} failed: ${message}${line ? ` (line ${line}${snippet ? `: ${snippet}` : ""})` : ""}`); this.phase = phase; this.line = line || 0; }
}

function lineOf(err, code) {
  const m = /ai-scene\.js:(\d+):(\d+)/.exec(String(err && err.stack));
  if (!m) return { line: 0, snippet: "" };
  // `new Function` prepends 2 lines ("function anonymous(THREE,K\n) {\n") on top of our own header
  const line = Math.max(1, Number(m[1]) - 2 - HEADER_LINES);
  return { line, snippet: (code.split("\n")[line - 1] || "").trim().slice(0, 110) };
}

/** Compiles the code. Throws SceneError with the line of a syntax error. Returns {build, update}. */
export function compileScene(code, THREE, K) {
  let fn;
  try { fn = new Function("THREE", "K", wrapSource(code)); }
  catch (e) {
    // a SyntaxError from `new Function` carries no line number; re-parse alone to get a message the model can act on
    throw new SceneError("compile", `${e.message}`, 0, "");
  }
  let mod;
  try { mod = fn(THREE, K); } catch (e) { const l = lineOf(e, code); throw new SceneError("load", e.message, l.line, l.snippet); }
  if (!mod) throw new SceneError("load", "build(ctx) and update(ctx) must both be functions and the code must end with `return { build, update };`", 0, "");
  return mod;
}

/** program: {w,h,fps,durationSec,palette,post,tracks,camera,code}. Returns the runtime used by both renderers. */
export function buildRuntime({ THREE, K, program, code }) {
  const src = code ?? program.code, fps = program.fps || 30, dur = Math.max(0.5, program.durationSec || 5), W = program.w, H = program.h;
  const post = program.post || {};
  const scene = new THREE.Scene();
  const bg = new THREE.Color(post.bg || program.palette?.bg || "#06121a");
  scene.background = bg;
  scene.fog = new THREE.FogExp2(bg, post.fog ?? 0.03);
  const camera = new THREE.PerspectiveCamera(35, W / H, 0.01, 300);
  const anchors = new Map(), tracksRead = new Set(), unknownTracks = new Set();
  const palette = program.palette || {};

  const mod = compileScene(src, THREE, K);
  const anchorFn = (name, target, offset) => {
    if (!target) throw new Error(`ctx.anchor('${name}', target): target is ${target} (pass an Object3D or [x,y,z])`);
    anchors.set(String(name), { target, offset: offset || [0, 0, 0] });
    return target;
  };
  const buildCtx = { THREE, K, scene, palette, anchor: anchorFn, dur, fps, W, H };
  try { mod.build(buildCtx); } catch (e) { const l = lineOf(e, src); throw new SceneError("build", e.message, l.line, l.snippet); }

  let hasLight = false;
  scene.traverse((o) => { if (o.isLight) hasLight = true; });
  if (!hasLight) K.studio(scene, { rim: palette.accent || "#38bdf8" });          // safety net: never render an unlit scene

  const tmp = new THREE.Vector3();
  const anchorPos = (name) => {
    const a = anchors.get(name);
    if (!a) return null;
    const t = a.target, o = a.offset;
    if (Array.isArray(t)) return [t[0] + o[0], t[1] + o[1], t[2] + o[2]];
    if (t.isObject3D) { t.updateWorldMatrix(true, false); tmp.set(o[0], o[1], o[2]); t.localToWorld(tmp); return [tmp.x, tmp.y, tmp.z]; }
    if (t.isVector3) return [t.x + o[0], t.y + o[1], t.z + o[2]];
    return null;
  };
  const resolveLook = (l) => (typeof l === "string" ? (anchorPos(l) || [0, 0, 0]) : l);
  const tracks = program.tracks || {};
  const T = (name) => { tracksRead.add(name); if (!(name in tracks)) unknownTracks.add(name); return trackValue(tracks[name], runtime.t); };

  const runtime = {
    scene, camera, anchors, tracksRead, unknownTracks, t: 0, screen: {}, dur, fps,
    anchorNames: () => [...anchors.keys()],
    evaluate(frame) {
      const t = frame / fps; runtime.t = t;
      const ctx = { THREE, K, scene, palette, t, p: clamp01(t / dur), dur, fps, frame, T, anchor: anchorFn };
      try { mod.update(ctx); } catch (e) { const l = lineOf(e, src); throw new SceneError(`update at t=${t.toFixed(2)}s`, e.message, l.line, l.snippet); }
      scene.updateMatrixWorld(true);
      const c = cameraAt(program.camera, t, resolveLook);
      camera.position.set(c.pos[0], c.pos[1], c.pos[2]);
      camera.up.set(0, 1, 0); camera.lookAt(c.look[0], c.look[1], c.look[2]);
      if (c.roll) camera.rotateZ((c.roll * Math.PI) / 180);
      camera.fov = c.fov; camera.aspect = W / H; camera.near = Math.max(0.0005, c.dist * 0.04); camera.far = Math.max(60, c.dist * 400);
      camera.updateProjectionMatrix(); camera.updateMatrixWorld(true);
      const screen = {};
      for (const name of anchors.keys()) {
        const p = anchorPos(name); if (!p) continue;
        tmp.set(p[0], p[1], p[2]).project(camera);
        screen[name] = { x: (tmp.x * 0.5 + 0.5) * W, y: (-tmp.y * 0.5 + 0.5) * H, visible: tmp.z > -1 && tmp.z < 1 && Math.abs(tmp.x) <= 1.02 && Math.abs(tmp.y) <= 1.02 };
      }
      runtime.screen = screen; runtime.cam = c;
      return runtime;
    },
  };
  return runtime;
}
