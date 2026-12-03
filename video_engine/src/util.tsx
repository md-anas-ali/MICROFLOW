import React, { createContext, useContext } from "react";
import { random, useCurrentFrame, useVideoConfig } from "remotion";
import { DIMS, FPS, type Aspect, type ScenePayload } from "./types";

export const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));
export const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
export const smooth = (t: number) => { const c = clamp(t); return c * c * (3 - 2 * c); };
export const easeOut = (t: number) => 1 - Math.pow(1 - clamp(t), 3);
export const easeInOut = (t: number) => { const c = clamp(t); return c < 0.5 ? 4 * c * c * c : 1 - Math.pow(-2 * c + 2, 3) / 2; };
export const mapRange = (v: number, a: number, b: number, c: number, d: number) => lerp(c, d, clamp((v - a) / (b - a || 1)));
export const TAU = Math.PI * 2;

/** deterministic hash -> 0..1 (stable across scenes/processes: used for persistent character identity) */
export function hash01(s: string, salt = 0): number {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
  h ^= h >>> 13; h = Math.imul(h, 0x5bd1e995); h ^= h >>> 15;
  return ((h >>> 0) % 100000) / 100000;
}
export const rnd = (seed: string | number) => random(String(seed));
export const pick = <T,>(arr: readonly T[], seed: string, salt = 0): T => arr[Math.floor(hash01(seed, salt) * arr.length) % arr.length];

export function hexToRgb(hex: string): [number, number, number] {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return [16, 24, 40];
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
export const rgbToHex = (r: number, g: number, b: number) =>
  "#" + [r, g, b].map((v) => Math.round(clamp(v, 0, 255)).toString(16).padStart(2, "0")).join("");
export function mix(a: string, b: string, t: number): string {
  const [r1, g1, b1] = hexToRgb(a), [r2, g2, b2] = hexToRgb(b);
  return rgbToHex(lerp(r1, r2, t), lerp(g1, g2, t), lerp(b1, b2, t));
}
export const shade = (c: string, amt: number) => (amt >= 0 ? mix(c, "#ffffff", amt) : mix(c, "#000000", -amt));
export const rgba = (hex: string, a: number) => { const [r, g, b] = hexToRgb(hex); return `rgba(${r},${g},${b},${a})`; };

// ---------- stage / layout (automatic aspect-ratio adaptation) ----------
export interface Stage {
  w: number; h: number; aspect: Aspect; u: number;   // u = min(w,h)/1080, the unit all sizes scale with
  px: (x: number) => number; py: (y: number) => number;
  portrait: boolean; landscape: boolean;
  safe: { top: number; bottom: number; left: number; right: number };
  captionBox: { x: number; y: number; w: number; h: number };
  titleBox: { x: number; y: number; w: number; h: number };
  stageBox: { x: number; y: number; w: number; h: number };   // area where actors live (between title and captions)
}
export function makeStage(w: number, h: number): Stage {
  const aspect: Aspect = w === h ? "1:1" : h > w ? "9:16" : "16:9";
  const u = Math.min(w, h) / 1080;
  const portrait = h > w, landscape = w > h;
  const safe = portrait
    ? { top: h * 0.07, bottom: h * 0.14, left: w * 0.05, right: w * 0.05 }
    : { top: h * 0.06, bottom: h * 0.1, left: w * 0.05, right: w * 0.05 };
  const captionBox = portrait
    ? { x: w * 0.06, y: h * 0.74, w: w * 0.88, h: h * 0.17 }
    : landscape
      ? { x: w * 0.12, y: h * 0.8, w: w * 0.76, h: h * 0.14 }
      : { x: w * 0.06, y: h * 0.76, w: w * 0.88, h: h * 0.18 };
  const titleBox = portrait
    ? { x: w * 0.06, y: h * 0.07, w: w * 0.88, h: h * 0.14 }
    : landscape
      ? { x: w * 0.1, y: h * 0.05, w: w * 0.8, h: h * 0.16 }
      : { x: w * 0.06, y: h * 0.05, w: w * 0.88, h: h * 0.17 };
  const stageBox = { x: w * 0.05, y: titleBox.y + titleBox.h + h * 0.01, w: w * 0.9, h: captionBox.y - (titleBox.y + titleBox.h) - h * 0.02 };
  return { w, h, aspect, u, px: (x) => x * w, py: (y) => y * h, portrait, landscape, safe, captionBox, titleBox, stageBox };
}
const StageCtx = createContext<Stage>(makeStage(1080, 1920));
export const StageProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { width, height } = useVideoConfig();
  const st = React.useMemo(() => makeStage(width, height), [width, height]);
  return <StageCtx.Provider value={st}>{children}</StageCtx.Provider>;
};
export const useStage = () => useContext(StageCtx);

// ---------- scene context (payload, fonts, time) ----------
export interface SceneCtx { payload: ScenePayload; fontFamily: string; fps: number; durationFrames: number }
const SceneContext = createContext<SceneCtx | null>(null);
export const SceneProvider: React.FC<{ value: SceneCtx; children: React.ReactNode }> = ({ value, children }) =>
  <SceneContext.Provider value={value}>{children}</SceneContext.Provider>;
export const useScene = (): SceneCtx => {
  const c = useContext(SceneContext);
  if (!c) throw new Error("useScene outside SceneProvider");
  return c;
};
/** seconds into the scene (0..duration) */
export const useSec = () => useCurrentFrame() / FPS;
/** 0..1 progress through the scene */
export const useProgress = () => { const f = useCurrentFrame(); const { durationFrames } = useScene(); return clamp(f / Math.max(1, durationFrames - 1)); };
export const useEnvelope = () => {
  const f = useCurrentFrame(); const { payload } = useScene();
  const env = payload.voiceEnvelope; if (!env || !env.length) return 0;
  return env[Math.min(env.length - 1, Math.max(0, f))] ?? 0;
};

export function dims(a: Aspect) { return DIMS[a]; }
