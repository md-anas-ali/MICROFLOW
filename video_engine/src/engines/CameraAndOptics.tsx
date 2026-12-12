// Module 5: Camera & Optics. Multi-camera cuts, narrative framing, subject tracking, depth-of-field + focus pulls,
// 2.5D parallax, anamorphic lens + distortion, light bounce + reflections, motion trails (@remotion/motion-blur),
// chromatic aberration, emotion-driven LUT grading, dynamic exposure, vignette and optional film grain (0 by default).
import React, { createContext, useContext } from "react";
import { random, useCurrentFrame } from "remotion";
import { CameraMotionBlur, Trail } from "@remotion/motion-blur";
import type { CameraSpec, EmotionLabel, Framing, ScenePayload } from "../types";
import { FPS } from "../types";
import { clamp, easeInOut, lerp, smooth, useScene, useStage } from "../util";
import { placeCharacters } from "./CharacterStudio";

export const FRAMING_ZOOM: Record<Framing, number> = { extreme_wide: 1, wide: 1.04, medium: 1.3, close_up: 1.75, extreme_close_up: 2.4 };

export interface CamState { z: number; cx: number; cy: number; rot: number; shakeX: number; shakeY: number; cutIndex: number; cutAge: number }

/** Narrative framing: tension (0..1) decides how tight the shot is when the director gave no explicit cut. */
export function narrativeFraming(tension: number): Framing {
  return tension > 0.85 ? "extreme_close_up" : tension > 0.65 ? "close_up" : tension > 0.35 ? "medium" : "wide";
}
export function tensionAt(p: ScenePayload, t: number): number {
  const tn = p.pacing?.tension; if (!tn || !tn.length) return 0.3;
  const i = Math.floor(t), a = tn[Math.min(tn.length - 1, i)], b = tn[Math.min(tn.length - 1, i + 1)];
  return lerp(a, b, t - i);
}

export function cameraStateAt(p: ScenePayload, t: number, dur: number): CamState {
  const cam: CameraSpec = p.camera ?? { move: "zoom_in", amount: 0.3 };
  const k = clamp(t / Math.max(0.1, dur)), amt = cam.amount ?? 0.3;
  let z = 1, cx = 0.5, cy = 0.5, rot = 0;
  switch (cam.move) {
    case "zoom_in": z = 1 + 0.2 * amt * easeInOut(k); break; case "zoom_out": z = 1 + 0.2 * amt * (1 - easeInOut(k)); break;
    case "pan_left": z = 1.12; cx = lerp(0.62, 0.38, easeInOut(k)); break; case "pan_right": z = 1.12; cx = lerp(0.38, 0.62, easeInOut(k)); break;
    case "pan_up": z = 1.12; cy = lerp(0.62, 0.38, easeInOut(k)); break; case "pan_down": z = 1.12; cy = lerp(0.38, 0.62, easeInOut(k)); break;
    case "orbit": z = 1.1; cx = 0.5 + Math.sin(k * Math.PI * 2) * 0.06 * amt * 2; rot = Math.sin(k * Math.PI * 2) * 2 * amt; break;
    default: break;
  }
  // multi-camera cuts
  const cuts = [...(cam.cuts ?? [])].sort((a, b) => a.at - b.at); let ci = -1;
  for (let i = 0; i < cuts.length; i++) if (cuts[i].at <= t) ci = i;
  let cutAge = 99;
  if (ci >= 0) { const c = cuts[ci]; const zz = c.zoom ?? FRAMING_ZOOM[c.framing ?? "medium"]; z = zz * (1 + 0.04 * clamp((t - c.at) / 3)); if (c.focus) { cx = c.focus[0]; cy = c.focus[1]; } rot = c.rotate ?? 0; cutAge = (t - c.at) * FPS; }
  else if (!cam.cuts?.length && p.pacing && (p.pacing.tension?.length ?? 0) > 0) { z = Math.max(z, FRAMING_ZOOM[narrativeFraming(tensionAt(p, t))]) ; }
  // subject tracking (follow, with 0.18 s of smoothing lag so the camera glides)
  if (cam.follow && !(ci >= 0 && cuts[ci].focus)) {
    const pl = placeCharacters(p, Math.max(0, t - 0.18), dur).find((c) => c.id === cam.follow);
    if (pl) { cx = pl.px; cy = pl.py - 0.18; z = Math.max(z, 1.35); }
  }
  const sh = (cam.shake ?? (cam.move === "handheld" ? 0.35 : 0)) * 0.004;
  const shakeX = sh * (Math.sin(t * 7.3) + Math.sin(t * 13.1 + 1)), shakeY = sh * (Math.sin(t * 8.9 + 2) + Math.sin(t * 11.7));
  return { z, cx, cy, rot, shakeX, shakeY, cutIndex: ci, cutAge };
}

interface CamCtx { st: CamState; parallax: number; dofBlur: number; focusDepth: number }
const Cam = createContext<CamCtx>({ st: { z: 1, cx: 0.5, cy: 0.5, rot: 0, shakeX: 0, shakeY: 0, cutIndex: -1, cutAge: 99 }, parallax: 0, dofBlur: 0, focusDepth: 0.6 });

export function focusDepthAt(cam: CameraSpec | undefined, t: number): number {
  if (cam?.focusPull) { const f = cam.focusPull; return lerp(f.from, f.to, easeInOut((t - f.at) / Math.max(0.05, f.dur))); }
  return cam?.focusSubject ? 0.6 : 0.6;
}

/** Wraps the whole stage: applies the camera transform (zoom/pan/rotate/shake) to everything inside. */
export const CameraRig: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const f = useCurrentFrame(); const st = useStage(); const { payload, durationFrames } = useScene();
  const t = f / FPS, dur = durationFrames / FPS; const s = cameraStateAt(payload, t, dur);
  const lo = 0.5 / s.z, cx = clamp(s.cx + s.shakeX, lo, 1 - lo), cy = clamp(s.cy + s.shakeY, lo, 1 - lo);
  const punch = s.cutAge < 3 ? 1 + 0.025 * (1 - s.cutAge / 3) : 1;      // 3-frame punch on every cut
  const tx = st.w * (0.5 - s.z * cx), ty = st.h * (0.5 - s.z * cy);
  const cam = payload.camera;
  return (
    <Cam.Provider value={{ st: s, parallax: cam?.parallax ?? 0.5, dofBlur: cam?.dofBlur ?? 0, focusDepth: focusDepthAt(cam, t) }}>
      <div style={{ position: "absolute", inset: 0, overflow: "hidden" }}>
        <div style={{ position: "absolute", left: 0, top: 0, width: st.w, height: st.h, transformOrigin: "0 0", transform: `translate(${tx}px,${ty}px) scale(${s.z * punch}) rotate(${s.rot}deg)`, willChange: "transform" }}>{children}</div>
      </div>
    </Cam.Provider>
  );
};

/** One 2.5D layer. depth 0 = far background, 1 = foreground. Applies parallax and depth-of-field blur. */
export const DepthLayer: React.FC<{ depth: number; children: React.ReactNode; name?: string }> = ({ depth, children, name }) => {
  const { st: s, parallax, dofBlur, focusDepth } = useContext(Cam); const { w, h } = useStage();
  const dx = -(s.cx - 0.5) * w * parallax * (depth - 0.5) * 0.9, dy = -(s.cy - 0.5) * h * parallax * (depth - 0.5) * 0.5;
  const blur = dofBlur > 0 ? Math.max(0, Math.abs(depth - focusDepth) - 0.12) * dofBlur * 2.2 : 0;
  const grow = 1 + Math.abs(depth - 0.5) * parallax * 0.04;     // keeps edges covered when a layer shifts
  return (
    <div data-layer={name} style={{ position: "absolute", inset: 0, transform: `translate(${dx}px,${dy}px) scale(${grow})`, filter: blur > 0.3 ? `blur(${blur.toFixed(2)}px)` : undefined }}>{children}</div>
  );
};

/** Cinematic motion-trail engine: ghost copies of the subject layer lag behind it (via @remotion/motion-blur). */
export const MotionTrail: React.FC<{ ghosts: number; children: React.ReactNode }> = ({ ghosts, children }) =>
  ghosts <= 0 ? <>{children}</> : <Trail layers={Math.min(8, Math.max(1, Math.round(ghosts)))} lagInFrames={1.2} trailOpacity={0.55}>{children}</Trail>;
/** Shutter-style camera motion blur for fast pans (@remotion/motion-blur). */
export const ShutterBlur: React.FC<{ samples?: number; children: React.ReactNode }> = ({ samples = 6, children }) =>
  <CameraMotionBlur shutterAngle={140} samples={samples}>{children}</CameraMotionBlur>;

// ------------------------------------------------------------ colour grading: emotion-driven LUT (real per-channel transfer tables)
type Curve = (x: number) => number;
const S = (a: number): Curve => (x) => clamp(x + a * Math.sin((x - 0.5) * Math.PI * 2) * -0.5 / 2 * 1);   // soft-contrast helper
const contrast = (c: number): Curve => (x) => clamp((x - 0.5) * c + 0.5);
const gamma = (g: number): Curve => (x) => Math.pow(clamp(x), g);
const chain = (...fs: Curve[]): Curve => (x) => fs.reduce((v, f) => f(v), x);
const lift = (a: number, b: number): Curve => (x) => clamp(a + (b - a) * x);
export type LutName = NonNullable<CameraSpec["lut"]>;
export const LUTS: Record<Exclude<LutName, "auto">, [Curve, Curve, Curve]> = {
  neutral: [chain(), chain(), chain()],
  warm: [chain(gamma(0.92), contrast(1.05)), chain(gamma(1.0)), chain(gamma(1.12), lift(0, 0.94))],
  cool: [chain(gamma(1.1), lift(0, 0.95)), chain(), chain(gamma(0.9), contrast(1.04))],
  teal_orange: [chain(contrast(1.12), gamma(0.9), lift(0.02, 1)), chain(contrast(1.08), gamma(1.02)), chain(contrast(1.1), gamma(1.14), lift(0.05, 0.9))],
  noir: [chain(contrast(1.35), gamma(1.1)), chain(contrast(1.35), gamma(1.1)), chain(contrast(1.35), gamma(1.1))],
  sad: [chain(gamma(1.14), contrast(0.92)), chain(gamma(1.06), contrast(0.92)), chain(gamma(0.92), contrast(0.95))],
  joy: [chain(gamma(0.88), contrast(1.08)), chain(gamma(0.9), contrast(1.08)), chain(gamma(1.02), contrast(1.05))],
  tension: [chain(contrast(1.3), gamma(1.05)), chain(contrast(1.25), gamma(1.12)), chain(contrast(1.2), gamma(1.14))],
  dream: [chain(lift(0.06, 1), gamma(0.9)), chain(lift(0.04, 1), gamma(0.95)), chain(lift(0.08, 1), gamma(0.88))],
};
export const EMOTION_LUT: Record<EmotionLabel, Exclude<LutName, "auto">> = { calm: "neutral", excited: "warm", sad: "sad", angry: "tension", tense: "teal_orange", joy: "joy" };
const SAMPLES = 17;
export function lutTable(weights: Partial<Record<Exclude<LutName, "auto">, number>>): [string, string, string] {
  const entries = Object.entries(weights).filter(([, w]) => (w ?? 0) > 0) as [Exclude<LutName, "auto">, number][];
  const tot = entries.reduce((a, [, w]) => a + w, 0) || 1; const out: string[] = ["", "", ""];
  for (let ch = 0; ch < 3; ch++) {
    const vals: number[] = [];
    for (let i = 0; i < SAMPLES; i++) { const x = i / (SAMPLES - 1); vals.push(entries.length ? entries.reduce((a, [n, w]) => a + LUTS[n][ch](x) * w, 0) / tot : x); }
    out[ch] = vals.map((v) => v.toFixed(4)).join(" ");
  }
  return out as [string, string, string];
}
/** Resolve LUT weights at time t: explicit preset, or "auto" -> interpolate the emotion curve (smooth crossfades between moods). */
export function lutWeightsAt(p: ScenePayload, t: number): Partial<Record<Exclude<LutName, "auto">, number>> {
  const cam = p.camera, want = cam?.lut ?? "auto";
  if (want !== "auto") return { [want]: 1 };
  const curve = p.audioSync?.emotionCurve;
  if (curve && curve.length) {
    let i = 0; while (i < curve.length - 1 && curve[i + 1].t <= t) i++;
    const a = curve[i], b = curve[Math.min(curve.length - 1, i + 1)], k = b.t === a.t ? 0 : smooth((t - a.t) / (b.t - a.t));
    const w: Partial<Record<Exclude<LutName, "auto">, number>> = {}; w[EMOTION_LUT[a.label]] = (w[EMOTION_LUT[a.label]] ?? 0) + 1 - k; w[EMOTION_LUT[b.label]] = (w[EMOTION_LUT[b.label]] ?? 0) + k; return w;
  }
  return { [p.emotion ? EMOTION_LUT[p.emotion] : "neutral"]: 1 };
}

const barrelTable = (k: number) => Array.from({ length: 13 }, (_, i) => { const x = (i / 12) * 2 - 1; return (0.5 + (k * x * x * x + (1 - k) * x) / 2).toFixed(4); }).join(" ");

/** Post processing stack: LUT grade, exposure, anamorphic lens + distortion, chromatic aberration, vignette, grain. */
export const PostFX: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const f = useCurrentFrame(); const st = useStage(); const { payload, durationFrames } = useScene();
  const t = f / FPS, dur = durationFrames / FPS, cam = payload.camera ?? { move: "hold", amount: 0 } as CameraSpec;
  const [r, g, b] = lutTable(lutWeightsAt(payload, t));
  const ev = lerp(cam.exposure ?? 0, cam.exposureTo ?? cam.exposure ?? 0, clamp(t / dur)); const bright = Math.pow(2, ev);
  const ca = (cam.chromatic ?? 0) * (st.w / 1080), ana = clamp(cam.anamorphic ?? 0), grain = payload.grain ?? cam.grain ?? 0, vig = cam.vignette ?? 0.25;
  const fid = `fx${payload.idx}`;
  return (
    <div style={{ position: "absolute", inset: 0, overflow: "hidden" }}>
      <svg width={0} height={0} style={{ position: "absolute" }}>
        <defs>
          <filter id={`${fid}-lut`} colorInterpolationFilters="sRGB" x="0" y="0" width="100%" height="100%">
            <feComponentTransfer><feFuncR type="table" tableValues={r} /><feFuncG type="table" tableValues={g} /><feFuncB type="table" tableValues={b} /></feComponentTransfer>
          </filter>
          <filter id={`${fid}-ca`} colorInterpolationFilters="sRGB" x="-2%" y="-2%" width="104%" height="104%">
            <feColorMatrix in="SourceGraphic" type="matrix" values="1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0" result="R" /><feOffset in="R" dx={ca} dy={0} result="Ro" />
            <feColorMatrix in="SourceGraphic" type="matrix" values="0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0" result="G" />
            <feColorMatrix in="SourceGraphic" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0" result="B" /><feOffset in="B" dx={-ca} dy={0} result="Bo" />
            <feBlend in="Ro" in2="G" mode="screen" result="RG" /><feBlend in="RG" in2="Bo" mode="screen" />
          </filter>
          <filter id={`${fid}-barrel`} colorInterpolationFilters="sRGB" x="0" y="0" width="100%" height="100%">
            <feImage href={`data:image/svg+xml;utf8,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' width='256' height='256'><defs><linearGradient id='x' x1='0' x2='1'><stop offset='0' stop-color='#000'/><stop offset='1' stop-color='#f00'/></linearGradient><linearGradient id='y' x1='0' y1='0' x2='0' y2='1'><stop offset='0' stop-color='#000'/><stop offset='1' stop-color='#0f0'/></linearGradient></defs><rect width='256' height='256' fill='url(#x)'/><rect width='256' height='256' fill='url(#y)' style='mix-blend-mode:screen'/></svg>`)}`} x="0" y="0" width="100%" height="100%" preserveAspectRatio="none" result="map" />
            <feComponentTransfer in="map" result="map2"><feFuncR type="table" tableValues={barrelTable(0.9)} /><feFuncG type="table" tableValues={barrelTable(0.9)} /></feComponentTransfer>
            <feDisplacementMap in="SourceGraphic" in2="map2" scale={ana * 34} xChannelSelector="R" yChannelSelector="G" />
          </filter>
          <filter id={`${fid}-grain`}><feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed={f % 24} /><feColorMatrix type="saturate" values="0" /></filter>
        </defs>
      </svg>
      <div style={{ position: "absolute", inset: 0, filter: `url(#${fid}-lut)${ca > 0.2 ? ` url(#${fid}-ca)` : ""}${ana > 0.02 ? ` url(#${fid}-barrel)` : ""} brightness(${bright.toFixed(3)})` }}>{children}</div>
      {vig > 0 ? <div style={{ position: "absolute", inset: 0, background: `radial-gradient(ellipse at center, rgba(0,0,0,0) ${Math.round(60 - vig * 20)}%, rgba(0,0,0,${(vig * 0.9).toFixed(2)}) 100%)`, pointerEvents: "none" }} /> : null}
      {ana > 0.02 ? <AnamorphicFlares amount={ana} /> : null}
      {grain > 0 ? <div style={{ position: "absolute", inset: 0, mixBlendMode: "overlay", opacity: grain, pointerEvents: "none" }}><svg width={st.w} height={st.h}><rect width={st.w} height={st.h} filter={`url(#${fid}-grain)`} /></svg></div> : null}
    </div>
  );
};

/** Anamorphic streak flares (horizontal blue streak + oval highlights) anchored to the key light. */
export const AnamorphicFlares: React.FC<{ amount: number }> = ({ amount }) => {
  const st = useStage(); const f = useCurrentFrame(); const x = st.w * (0.78 + Math.sin(f / 90) * 0.02), y = st.h * 0.2;
  return (
    <div style={{ position: "absolute", inset: 0, mixBlendMode: "screen", pointerEvents: "none", opacity: amount }}>
      <div style={{ position: "absolute", left: 0, top: y - 3, width: st.w, height: 6, background: `linear-gradient(90deg, transparent, rgba(96,165,250,0.0) 10%, rgba(125,190,255,0.75) ${(x / st.w * 100).toFixed(0)}%, rgba(96,165,250,0.0) 90%, transparent)`, filter: "blur(2px)" }} />
      {[0.12, 0.3, 0.55].map((d, i) => <div key={i} style={{ position: "absolute", left: lerp(x, st.w - x, d) - st.w * 0.03, top: lerp(y, st.h - y, d) - st.w * 0.012, width: st.w * (0.06 - i * 0.012), height: st.w * (0.02 - i * 0.003), borderRadius: "50%", background: ["rgba(255,160,90,0.35)", "rgba(120,200,255,0.3)", "rgba(190,140,255,0.28)"][i], filter: "blur(3px)" }} />)}
    </div>
  );
};

/** Screen-space-style floor reflection (flipped, faded, blurred copy under the subjects) + warm light bounce. */
export const Reflection: React.FC<{ floorY: number; children: React.ReactNode }> = ({ floorY, children }) => {
  const st = useStage();
  return (
    <>
      {children}
      <div style={{ position: "absolute", left: 0, top: floorY, width: st.w, height: st.h - floorY, overflow: "hidden", pointerEvents: "none", WebkitMaskImage: "linear-gradient(rgba(0,0,0,0.38), rgba(0,0,0,0))", maskImage: "linear-gradient(rgba(0,0,0,0.38), rgba(0,0,0,0))" }}>
        <div style={{ position: "absolute", left: 0, top: -floorY, width: st.w, height: st.h }}>
          <div style={{ position: "absolute", left: 0, top: 0, width: st.w, height: st.h, transformOrigin: "0 0", transform: `translateY(${floorY * 2}px) scaleY(-1)`, filter: "blur(2.5px)" }}>{children}</div>
        </div>
      </div>
    </>
  );
};
export const LightBounce: React.FC<{ points: { x: number; y: number; color?: string; r?: number }[]; strength?: number }> = ({ points, strength = 0.35 }) => {
  const st = useStage();
  return (
    <div style={{ position: "absolute", inset: 0, mixBlendMode: "screen", pointerEvents: "none" }}>
      {points.map((p, i) => <div key={i} style={{ position: "absolute", left: p.x * st.w - (p.r ?? 0.2) * st.w, top: p.y * st.h - (p.r ?? 0.2) * st.w * 0.35, width: (p.r ?? 0.2) * st.w * 2, height: (p.r ?? 0.2) * st.w * 0.7, borderRadius: "50%", background: `radial-gradient(ellipse, ${p.color ?? "rgba(255,200,140,0.9)"}, rgba(255,200,140,0) 70%)`, opacity: strength }} />)}
    </div>
  );
};
export const grainSeed = (f: number) => random(`grain${f}`);
