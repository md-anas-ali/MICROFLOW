// Module 8: Non-Linear Editing composition. Multi-track timeline, keyframes + scene markers, scene versioning and
// diffing, automatic clip trimming, blend modes, alpha/polygon/contour masks, chroma key, split-screen, picture-in-picture,
// parallel storylines / flashbacks (with @remotion/transitions), and nested compositions.
import React from "react";
import { Img, Sequence, interpolate, staticFile, useCurrentFrame } from "remotion";
import { TransitionSeries, linearTiming } from "@remotion/transitions";
import { fade } from "@remotion/transitions/fade";
import { slide } from "@remotion/transitions/slide";
import { wipe } from "@remotion/transitions/wipe";
import { flip } from "@remotion/transitions/flip";
import type { ClipMask, CompositionSpec, ScenePayload, TimelineClip } from "../types";
import { FPS } from "../types";
import { clamp, lerp, useScene, useStage } from "../util";

// ------------------------------------------------------------------ timeline model
export interface Timeline { clips: TimelineClip[]; tracks: number; markers: { at: number; label: string }[]; duration: number }
export function buildTimeline(p: ScenePayload): Timeline {
  const c = p.composition ?? {}; const dur = p.durationSec; const clips: TimelineClip[] = [];
  const layout = c.layout ?? "single";
  const hasMain = (c.clips ?? []).some((k) => k.track === 0);
  if (!hasMain) clips.push({ id: "main", track: 0, from: 0, dur, kind: "world" });
  if (layout === "split_h" || layout === "split_v" || layout === "parallel") {
    const h = layout === "split_h" || layout === "parallel";
    clips.push({ id: "splitA", track: 1, from: 0, dur, kind: "world", rect: h ? [0, 0, 0.5, 1] : [0, 0, 1, 0.5], keyframes: [{ at: 0, scale: 1.25, x: h ? -0.12 : 0, y: h ? 0 : -0.12 }, { at: dur, scale: 1.4, x: h ? -0.12 : 0, y: h ? 0 : -0.12 }] });
    clips.push({ id: "splitB", track: 2, from: 0, dur, kind: "world", rect: h ? [0.5, 0, 0.5, 1] : [0, 0.5, 1, 0.5], keyframes: [{ at: 0, scale: 1.4, x: h ? 0.12 : 0, y: h ? 0 : 0.12 }, { at: dur, scale: 1.25, x: h ? 0.12 : 0, y: h ? 0 : 0.12 }], blend: "normal" });
  }
  if (c.flashbackAt) clips.push({ id: "flashback", track: 3, from: c.flashbackAt[0], dur: Math.max(0.2, c.flashbackAt[1] - c.flashbackAt[0]), kind: "flashback", transition: { kind: "fade", dur: 0.25 } });
  clips.push(...(c.clips ?? []));
  return { clips: clips.sort((a, b) => a.track - b.track || a.from - b.from), tracks: Math.max(1, ...clips.map((k) => k.track + 1)), markers: c.markers ?? [], duration: dur };
}

export * from "./nleCore";
import { type VersionEntry as _V } from "./nleCore";
void (null as unknown as _V);

// ------------------------------------------------------------------ masks / keys / blend
const polygonCss = (pts: [number, number][]) => `polygon(${pts.map(([x, y]) => `${(x * 100).toFixed(2)}% ${(y * 100).toFixed(2)}%`).join(",")})`;
export function maskPointsAt(m: ClipMask, t: number): [number, number][] | undefined {
  if (m.kind === "contour" && m.keyframes && m.keyframes.length) {    // rotoscoping-style: per-keyframe contour interpolated point by point
    const ks = [...m.keyframes].sort((a, b) => a.at - b.at); let i = 0; while (i < ks.length - 1 && ks[i + 1].at <= t) i++;
    const a = ks[i], b = ks[Math.min(ks.length - 1, i + 1)], k = b.at === a.at ? 0 : clamp((t - a.at) / (b.at - a.at)); const n = Math.min(a.points.length, b.points.length);
    return Array.from({ length: n }, (_, j) => [lerp(a.points[j][0], b.points[j][0], k), lerp(a.points[j][1], b.points[j][1], k)] as [number, number]);
  }
  return m.points;
}
export function maskStyle(m: ClipMask | undefined, t: number): React.CSSProperties {
  if (!m) return {};
  const feather = Math.round((m.feather ?? 0) * 100);
  if (m.kind === "circle") { const [cx, cy, r] = [m.points?.[0]?.[0] ?? 0.5, m.points?.[0]?.[1] ?? 0.5, m.points?.[1]?.[0] ?? 0.4]; const g = `radial-gradient(circle at ${cx * 100}% ${cy * 100}%, #000 ${Math.max(0, r * 100 - feather)}%, transparent ${r * 100}%)`; return { WebkitMaskImage: g, maskImage: g }; }
  if (m.kind === "alpha") { const g = `linear-gradient(90deg, transparent, #000 ${Math.max(5, feather)}%, #000 ${100 - Math.max(5, feather)}%, transparent)`; return { WebkitMaskImage: g, maskImage: g }; }
  const pts = maskPointsAt(m, t); return pts && pts.length >= 3 ? { clipPath: polygonCss(pts) } : {};
}
/** Chroma key filter: removes the key colour (green/blue dominant) with soft tolerance and mild despill. */
export const ChromaKeyDefs: React.FC<{ id: string; key_: string; tolerance: number }> = ({ id, key_, tolerance }) => {
  const m = /^#?([0-9a-f]{6})$/i.exec(key_); const n = m ? parseInt(m[1], 16) : 0x00ff00; const r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
  const ch = g >= r && g >= b ? "g" : b >= r ? "b" : "r"; const tol = clamp(tolerance, 0, 1) * 0.5;
  const row = ch === "g" ? `4 -8 4 0 ${1 + 8 * tol}` : ch === "b" ? `4 4 -8 0 ${1 + 8 * tol}` : `-8 4 4 0 ${1 + 8 * tol}`;
  const sp = ch === "g" ? "1 0 0 0 0  0 0.82 0 0 0  0 0 1 0 0" : ch === "b" ? "1 0 0 0 0  0 1 0 0 0  0 0 0.82 0 0" : "0.82 0 0 0 0  0 1 0 0 0  0 0 1 0 0";
  return <svg width={0} height={0} style={{ position: "absolute" }}><defs><filter id={id} colorInterpolationFilters="sRGB"><feColorMatrix type="matrix" values={`${sp} 0 0 0 1 0`} result="d" /><feColorMatrix in="SourceGraphic" type="matrix" values={`0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  ${row}`} result="a" /><feComposite in="d" in2="a" operator="in" /></filter></defs></svg>;
};

// ------------------------------------------------------------------ clip rendering
const evalKeys = (keys: NonNullable<TimelineClip["keyframes"]>, t: number) => {
  const ks = [...keys].sort((a, b) => a.at - b.at); const f = (get: (k: (typeof ks)[number]) => number | undefined, d: number) => { const pts = ks.filter((k) => get(k) !== undefined); if (!pts.length) return d; return interpolate(t, pts.map((k) => k.at), pts.map((k) => get(k) as number), { extrapolateLeft: "clamp", extrapolateRight: "clamp" }); };
  return { x: f((k) => k.x, 0), y: f((k) => k.y, 0), scale: f((k) => k.scale, 1), rotate: f((k) => k.rotate, 0), opacity: f((k) => k.opacity, 1) };
};
export type WorldRenderer = () => React.ReactNode;

const ClipView: React.FC<{ clip: TimelineClip; renderWorld: WorldRenderer }> = ({ clip, renderWorld }) => {
  const f = useCurrentFrame(); const st = useStage(); const t = f / FPS; const dur = clip.dur;
  const kf = clip.keyframes ? evalKeys(clip.keyframes, t) : { x: 0, y: 0, scale: 1, rotate: 0, opacity: 1 };
  const tin = clip.transition && clip.transition.kind !== "none" ? clamp(t / Math.max(0.05, clip.transition.dur)) : 1, tout = clip.transition && clip.transition.kind !== "none" ? clamp((dur - t) / Math.max(0.05, clip.transition.dur)) : 1;
  const edge = Math.min(tin, tout); const kind = clip.transition?.kind ?? "none";
  const rect = clip.rect ?? [0, 0, 1, 1]; const [rx, ry, rw, rh] = rect; const isFull = rw === 1 && rh === 1 && rx === 0 && ry === 0;
  const keyId = `ck-${clip.id}`;
  const inner = (() => {
    switch (clip.kind) {
      case "color": return <div style={{ position: "absolute", inset: 0, background: clip.color ?? "#000" }} />;
      case "image": return clip.src ? <Img src={clip.src.startsWith("http") ? clip.src : staticFile(clip.src)} style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover" }} /> : null;
      case "text": return <div style={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", color: "#fff", fontFamily: "'Noto Sans Bengali', sans-serif", fontWeight: 900, fontSize: st.w * 0.07, textAlign: "center", padding: st.w * 0.05 }}>{clip.text}</div>;
      case "nested": return <NestedTimeline clips={clip.nested ?? []} renderWorld={renderWorld} />;
      case "flashback": return <div style={{ position: "absolute", inset: 0, filter: "sepia(0.85) saturate(0.7) contrast(1.05) blur(1.2px) brightness(0.95)" }}>{renderWorld()}<div style={{ position: "absolute", inset: 0, background: "radial-gradient(ellipse, transparent 50%, rgba(40,25,10,0.65))" }} /></div>;
      default: return <>{renderWorld()}</>;
    }
  })();
  const slideX = kind === "slide" ? (1 - edge) * st.w * (tin < 1 ? 1 : -1) : 0;
  const wipeClip = kind === "wipe" ? `inset(0 ${(1 - edge) * 100}% 0 0)` : undefined;
  const flipR = kind === "flip" ? (1 - edge) * 90 : 0;
  const boxStyle: React.CSSProperties = isFull ? { position: "absolute", inset: 0 } : { position: "absolute", left: rx * st.w, top: ry * st.h, width: rw * st.w, height: rh * st.h, overflow: "hidden", borderRadius: clip.kind === "pip" ? st.w * 0.02 : 0, boxShadow: clip.kind === "pip" ? "0 10px 30px rgba(0,0,0,0.5)" : undefined, outline: clip.kind === "pip" ? "4px solid rgba(255,255,255,0.9)" : "2px solid rgba(0,0,0,0.5)" };
  const boxW = rw * st.w, boxH = rh * st.h, cover = Math.max(rw, rh);
  return (
    <div style={{ ...boxStyle, opacity: (clip.opacity ?? 1) * kf.opacity * (kind === "fade" ? edge : 1), mixBlendMode: clip.blend && clip.blend !== "normal" ? (clip.blend as React.CSSProperties["mixBlendMode"]) : undefined, transform: `translate(${slideX}px,0) rotateY(${flipR}deg)`, clipPath: wipeClip, ...maskStyle(clip.mask, t), filter: clip.chroma ? `url(#${keyId})` : undefined }}>
      {clip.chroma ? <ChromaKeyDefs id={keyId} key_={clip.chroma.key} tolerance={clip.chroma.tolerance} /> : null}
      <div style={{ position: "absolute", left: (boxW - st.w) / 2, top: (boxH - st.h) / 2, width: st.w, height: st.h, transformOrigin: "50% 50%", transform: `translate(${kf.x * boxW}px,${kf.y * boxH}px) scale(${cover * kf.scale}) rotate(${kf.rotate}deg)` }}>{inner}</div>
    </div>
  );
};

const NestedTimeline: React.FC<{ clips: TimelineClip[]; renderWorld: WorldRenderer }> = ({ clips, renderWorld }) => (
  <>{clips.map((c) => <Sequence key={c.id} from={Math.round(c.from * FPS)} durationInFrames={Math.max(1, Math.round(c.dur * FPS))}><ClipView clip={c} renderWorld={renderWorld} /></Sequence>)}</>
);

/** Renders the whole multi-track timeline. Track 0 clips that follow each other are joined with real transitions. */
export const NLETimeline: React.FC<{ renderWorld: WorldRenderer }> = ({ renderWorld }) => {
  const { payload } = useScene(); const tl = buildTimeline(payload);
  const main = tl.clips.filter((c) => c.track === 0), over = tl.clips.filter((c) => c.track > 0);
  const chain = main.length > 1 && main.every((c) => c.transition && c.transition.kind !== "none");
  const pres = (k: string) => (k === "slide" ? slide() : k === "wipe" ? wipe() : k === "flip" ? flip() : fade()) as ReturnType<typeof slide>;
  return (
    <div style={{ position: "absolute", inset: 0 }}>
      <div style={{ position: "absolute", inset: 0 }}>{renderWorld()}</div>
      {chain ? (
        <TransitionSeries>
          {main.flatMap((c, i) => {
            const els = [<TransitionSeries.Sequence key={c.id} durationInFrames={Math.max(2, Math.round(c.dur * FPS))}><ClipView clip={{ ...c, transition: undefined }} renderWorld={renderWorld} /></TransitionSeries.Sequence>];
            if (i < main.length - 1) els.push(<TransitionSeries.Transition key={`t${i}`} presentation={pres(main[i + 1].transition?.kind ?? "fade")} timing={linearTiming({ durationInFrames: Math.max(2, Math.round((main[i + 1].transition?.dur ?? 0.4) * FPS)) })} />);
            return els;
          })}
        </TransitionSeries>
      ) : main.filter((c) => !(c.id === "main")).map((c) => <Sequence key={c.id} from={Math.round(c.from * FPS)} durationInFrames={Math.max(1, Math.round(c.dur * FPS))}><ClipView clip={c} renderWorld={renderWorld} /></Sequence>)}
      {over.map((c) => <Sequence key={c.id} from={Math.round(c.from * FPS)} durationInFrames={Math.max(1, Math.round(c.dur * FPS))}><ClipView clip={c} renderWorld={renderWorld} /></Sequence>)}
      {payload.composition?.layout && payload.composition.layout !== "single" ? <SplitDivider layout={payload.composition.layout} /> : null}
      <MarkerRail markers={tl.markers} duration={tl.duration} version={payload.composition?.versionLabel} />
    </div>
  );
};
const SplitDivider: React.FC<{ layout: NonNullable<CompositionSpec["layout"]> }> = ({ layout }) => {
  const st = useStage(); const h = layout !== "split_v";
  return <div style={{ position: "absolute", left: h ? st.w / 2 - 3 : 0, top: h ? 0 : st.h / 2 - 3, width: h ? 6 : st.w, height: h ? st.h : 6, background: "#fff", boxShadow: "0 0 18px rgba(0,0,0,0.6)" }} />;
};
/** Scene markers (editor flags) + version badge: only drawn when the scene opted in via composition.versionLabel / markers. */
const MarkerRail: React.FC<{ markers: { at: number; label: string }[]; duration: number; version?: string }> = ({ markers, duration, version }) => {
  const f = useCurrentFrame(); const st = useStage(); const t = f / FPS; if (!version) return null;
  return (<div style={{ position: "absolute", left: 0, right: 0, top: 0, height: 28 * st.u, pointerEvents: "none" }}>
    <div style={{ position: "absolute", left: 10, top: 6, color: "#fff", fontFamily: "monospace", fontSize: 16 * st.u, background: "rgba(0,0,0,0.6)", padding: "2px 8px", borderRadius: 6 }}>{version}</div>
    {markers.map((m, i) => <div key={i} style={{ position: "absolute", left: `${(m.at / duration) * 100}%`, top: 0, width: 3, height: 26 * st.u, background: t >= m.at ? "#fbbf24" : "#64748b" }} />)}</div>);
};

/** Side-by-side comparison of two payload versions (diff view): the renderer is called once per side. */
export const VersionCompare: React.FC<{ renderA: WorldRenderer; renderB: WorldRenderer; labelA: string; labelB: string }> = ({ renderA, renderB, labelA, labelB }) => {
  const st = useStage();
  const half = (r: WorldRenderer, left: boolean, label: string) => (<div style={{ position: "absolute", left: left ? 0 : st.w / 2, top: 0, width: st.w / 2, height: st.h, overflow: "hidden" }}><div style={{ position: "absolute", left: left ? 0 : -st.w / 2, top: 0, width: st.w, height: st.h }}>{r()}</div><div style={{ position: "absolute", left: 12, bottom: 12, background: "rgba(0,0,0,0.7)", color: "#fff", padding: "4px 10px", borderRadius: 8, fontFamily: "monospace", fontSize: 18 * st.u }}>{label}</div></div>);
  return <div style={{ position: "absolute", inset: 0 }}>{half(renderA, true, labelA)}{half(renderB, false, labelB)}<div style={{ position: "absolute", left: st.w / 2 - 2, top: 0, width: 4, height: st.h, background: "#fff" }} /></div>;
};
