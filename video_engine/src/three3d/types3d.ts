// Scene program for the "Explainer3D" composition. Written by scripts/studio (Python), validated there AND by scene3d_check.mjs.
export interface Key { t: number; v: number; e?: string }
export interface CamKey { t: number; look: string | number[]; dist: number; az: number; el: number; fov?: number; roll?: number; e?: string }
export interface Callout { id: string; anchor: string; title: string; sub?: string; n?: number | null; from: number; to: number; side: "left" | "right"; color?: string }
export interface Counter { id: string; text?: string; value?: number; count?: boolean; label?: string; sub?: string; from: number; to: number; y: number; color?: string }
export interface SubChunk { start: number; end: number; words: { w: string; start: number; end: number }[] }
export interface Post {
  bg?: string; fog?: number; exposure?: number; env?: number; msaa?: number; vignette?: number;
  bloom?: { strength: number; radius: number; threshold: number };
}
export interface Program3D {
  kind: "explainer3d"; w: number; h: number; fps: number; durationSec: number;
  palette: Record<string, string>; post: Post; code: string;
  tracks: Record<string, Key[]>; camera: CamKey[]; callouts: Callout[]; counters: Counter[];
  subs: SubChunk[]; keywords: string[]; fontFile: string | null; renderScale: number; brand?: string;
  requiredAnchors?: string[]; requiredTracks?: string[];
}
export interface Props3D { program: Program3D; [k: string]: unknown }

export const DEFAULT_CODE = `
function build(ctx) {
  K.studio(ctx.scene, { rim: ctx.palette.accent });
  const g = new THREE.Group(); ctx.scene.add(g);
  const cols = ['#1f2937', '#334155', '#0f766e'];
  cols.forEach((c, i) => g.add(K.mesh(K.slab(1.6, 0.12, 1.1, 0.05), K.mat({ color: c, metal: 0.6, rough: 0.35, clearcoat: 0.6 }), { pos: [0, i * 0.14, 0] })));
  g.add(K.mesh(K.slab(0.5, 0.02, 0.5, 0.01), K.glow('#38bdf8', 3), { pos: [0, 0.31, 0], cast: false }));
  ctx.anchor('core', g.children[2], [0, 0.1, 0]);
}
function update(ctx) {
  const g = ctx.scene.children.find((o) => o.isGroup);
  if (g) K.explode(g, { gap: 0.5, p: ctx.T('explode') });
}`;

export const DEFAULT_PROGRAM3D: Program3D = {
  kind: "explainer3d", w: 1080, h: 1920, fps: 30, durationSec: 4,
  palette: { bg: "#06121a", accent: "#38bdf8", accent2: "#fb923c", ink: "#e6f1f7" },
  post: { bloom: { strength: 0.8, radius: 0.55, threshold: 0.85 }, exposure: 1, fog: 0.03 },
  code: DEFAULT_CODE,
  tracks: { explode: [{ t: 0.4, v: 0 }, { t: 2.2, v: 1, e: "inOut" }] },
  camera: [{ t: 0, look: "core", dist: 4.2, az: 25, el: 22, fov: 35 }, { t: 4, look: "core", dist: 2.6, az: -15, el: 18, fov: 35 }],
  callouts: [{ id: "c1", anchor: "core", title: "এটাই কেন্দ্র", sub: "Studio preview", n: 1, from: 1.2, to: 3.6, side: "right" }],
  counters: [], subs: [{ start: 0.2, end: 3.5, words: [{ w: "স্টুডিও", start: 0.2, end: 1 }, { w: "প্রিভিউ", start: 1, end: 2 }] }],
  keywords: ["প্রিভিউ"], fontFile: null, renderScale: 1,
};
