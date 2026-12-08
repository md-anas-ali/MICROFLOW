import React from "react";
import { AbsoluteFill, Easing, interpolate, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { geoMercator, geoPath } from "d3-geo";
import { feature } from "topojson-client";
// eslint-disable-next-line @typescript-eslint/no-explicit-any
import world from "world-atlas/countries-110m.json";

/** Scene program written by scripts/studio (validated in Python). Everything here is deterministic per frame. */
export interface LibLayer {
  type: "peep" | "asset" | "icon" | "svg" | "card" | "chart" | "map" | "title";
  x: number; y: number; h: number; anim: string; from: number; to: number; flip: boolean; actor?: string;
  svg?: string; vbw?: number; vbh?: number; markup?: string; color?: string;
  title?: string; value?: string; meter?: number; kind?: string; labels?: string[]; values?: number[];
  frm?: [number, number]; dest?: [number, number]; vehicle?: string; text?: string;
}
export interface LibBubble { x: number; y: number; text: string; start: number; end: number; side: "left" | "right"; }
export interface LibSub { start: number; end: number; words: { w: string; start: number; end: number }[]; }
export interface LibProgram {
  mode: "storybook" | "modern"; w: number; h: number; durationSec: number;
  palette: Record<string, string>; background: { kind: string }; camera: { move: string; zoom: number };
  layers: LibLayer[]; bubbles: LibBubble[]; subs: LibSub[]; env: number[]; speakers: { actor: string; start: number; end: number }[];
  filters: { paper: boolean; warm: boolean }; fontFile: string | null;
}
export interface LibProps { program: LibProgram; [k: string]: unknown }

const ease = Easing.bezier(0.22, 1, 0.36, 1);
const clamp01 = (v: number) => Math.max(0, Math.min(1, v));

function animState(anim: string, t: number, from: number, speak: number) {
  const k = clamp01((t - from) / 0.6);
  let tx = 0, ty = 0, sc = 1, rot = 0, op = t < from ? 0 : 1;
  const e = ease(k);
  if (anim === "pop") { sc = 0.6 + 0.4 * e + 0.06 * Math.sin(k * Math.PI); op = e; }
  else if (anim === "slide_left") { tx = (1 - e) * -0.35; op = e; }
  else if (anim === "slide_right") { tx = (1 - e) * 0.35; op = e; }
  else if (anim === "slide_up") { ty = (1 - e) * 0.25; op = e; }
  else if (anim === "float") { ty = Math.sin((t - from) * 2.2) * 0.008; op = clamp01(k * 2); }
  else if (anim === "sway") { rot = Math.sin((t - from) * 1.8) * 3; op = clamp01(k * 2); }
  else if (anim === "pulse") { sc = 1 + 0.05 * Math.sin((t - from) * 5); op = clamp01(k * 2); }
  else op = clamp01(k * 3);
  sc *= 1 + 0.04 * speak;                      // speaking actors bounce with the voice
  ty -= 0.006 * speak;
  return { tx, ty, sc, rot, op };
}

const Sky: React.FC<{ kind: string; p: Record<string, string>; W: number; H: number }> = ({ kind, p, W, H }) => {
  const night = kind === "night", dusk = kind === "rural_dusk";
  const top = night ? "#0f1b3d" : dusk ? "#f2a65a" : p.bg_top, bot = night ? "#2b3a67" : dusk ? "#f7d08a" : p.bg_bottom;
  const ground = night ? "#1d2b2a" : kind === "river" ? "#7fb4c9" : kind === "city" ? "#8d99ae" : "#7fae6b";
  const rural = ["rural_day", "rural_dusk", "night", "river", "field"].includes(kind);
  return (
    <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ position: "absolute", inset: 0 }}>
      <defs><linearGradient id="bgg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={top} /><stop offset="1" stopColor={bot} /></linearGradient></defs>
      <rect width={W} height={H} fill="url(#bgg)" />
      {rural && <>
        <circle cx={W * 0.8} cy={H * 0.14} r={W * 0.07} fill={night ? "#f5f1d0" : dusk ? "#e4572e" : "#ffd166"} opacity={0.95} />
        <path d={`M0 ${H * 0.6} Q ${W * 0.3} ${H * 0.52} ${W * 0.6} ${H * 0.6} T ${W} ${H * 0.58} V ${H} H 0 Z`} fill={ground} opacity={0.75} />
        <path d={`M0 ${H * 0.7} Q ${W * 0.4} ${H * 0.64} ${W} ${H * 0.72} V ${H} H 0 Z`} fill={ground} />
        {kind === "river" && <path d={`M${W * 0.2} ${H} Q ${W * 0.5} ${H * 0.72} ${W * 0.85} ${H * 0.6} L ${W * 0.95} ${H * 0.6} Q ${W * 0.6} ${H * 0.78} ${W * 0.55} ${H} Z`} fill="#5aa9d6" opacity={0.85} />}
        {[0.08, 0.9, 0.62].map((x, i) => (<g key={i} transform={`translate(${W * x} ${H * (0.6 + i * 0.015)})`}><rect x={-6} y={-H * 0.07} width={12} height={H * 0.07} fill="#6b4a2b" /><circle cy={-H * 0.09} r={W * 0.06} fill="#3f7d4e" /></g>))}
      </>}
      {kind === "city" && [0.05, 0.22, 0.4, 0.62, 0.8].map((x, i) => <rect key={i} x={W * x} y={H * (0.35 + (i % 3) * 0.06)} width={W * 0.13} height={H * 0.4} fill="#5c677d" opacity={0.55} />)}
      {kind === "room" && <rect x={0} y={H * 0.72} width={W} height={H * 0.28} fill="#b08968" />}
    </svg>
  );
};

const Texture: React.FC<{ W: number; H: number; paper: boolean; warm: boolean }> = ({ W, H, paper, warm }) => (
  <>
    {paper && (
      <svg width={W} height={H} style={{ position: "absolute", inset: 0, mixBlendMode: "multiply", opacity: 0.55, pointerEvents: "none" }}>
        <filter id="paper" x="0" y="0" width="100%" height="100%">
          <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="3" seed="7" result="n" />
          <feColorMatrix in="n" type="matrix" values="0 0 0 0 0.55  0 0 0 0 0.45  0 0 0 0 0.32  0 0 0 0.9 -0.25" />
        </filter>
        <rect width={W} height={H} filter="url(#paper)" />
      </svg>
    )}
    {warm && <AbsoluteFill style={{ background: "linear-gradient(180deg, rgba(255,170,80,0.16), rgba(255,120,40,0.12))", mixBlendMode: "soft-light", pointerEvents: "none" }} />}
    {warm && <AbsoluteFill style={{ background: "radial-gradient(ellipse at center, rgba(0,0,0,0) 55%, rgba(60,30,0,0.28) 100%)", pointerEvents: "none" }} />}
  </>
);

const Chart: React.FC<{ L: LibLayer; k: number; p: Record<string, string>; font: string }> = ({ L, k, p, font }) => {
  const v = L.values ?? [], lab = L.labels ?? [], W = 400, H = 260, mx = Math.max(...v.map(Math.abs), 1);
  const bw = W / (v.length * 1.6);
  const pts = v.map((a, i) => [30 + (i * (W - 60)) / Math.max(1, v.length - 1), H - 40 - (Math.abs(a) / mx) * (H - 80) * k] as const);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "100%", overflow: "visible" }}>
      <rect width={W} height={H} rx={18} fill={p.light} opacity={0.92} />
      {L.kind === "line" ? <polyline points={pts.map((q) => q.join(",")).join(" ")} fill="none" stroke={L.color} strokeWidth={6} strokeLinecap="round" strokeLinejoin="round" />
        : v.map((a, i) => { const hh = (Math.abs(a) / mx) * (H - 80) * k; return <rect key={i} x={20 + i * (W - 40) / v.length + bw * 0.3} y={H - 40 - hh} width={bw} height={hh} rx={6} fill={L.color} />; })}
      {lab.map((s, i) => <text key={i} x={v.length > 1 && L.kind === "line" ? pts[i][0] : 20 + i * (W - 40) / v.length + bw * 0.8} y={H - 14} textAnchor="middle" fontSize={20} fill={p.ink} fontFamily={font}>{s}</text>)}
    </svg>
  );
};

const MapRoute: React.FC<{ L: LibLayer; k: number; p: Record<string, string> }> = ({ L, k, p }) => {
  const W = 400, H = 400, a = L.frm ?? [0, 0], t = L.dest ?? [0, 0];
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const land = feature(world as any, (world as any).objects.countries) as any;
  const mid = [(a[0] + t[0]) / 2, (a[1] + t[1]) / 2];
  const span = Math.max(Math.abs(a[0] - t[0]), Math.abs(a[1] - t[1]), 4);
  const proj = geoMercator().center(mid as [number, number]).scale(Math.min(4000, (W / (span * 1.8)) * 57.3)).translate([W / 2, H / 2]);
  const path = geoPath(proj), pa = proj(a as [number, number]) ?? [0, 0], pb = proj(t as [number, number]) ?? [0, 0];
  const cx = (pa[0] + pb[0]) / 2, cy = Math.min(pa[1], pb[1]) - 50 - Math.abs(pa[0] - pb[0]) * 0.1;
  const px = (1 - k) * (1 - k) * pa[0] + 2 * (1 - k) * k * cx + k * k * pb[0], py = (1 - k) * (1 - k) * pa[1] + 2 * (1 - k) * k * cy + k * k * pb[1];
  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "100%" }}>
      <rect width={W} height={H} rx={22} fill={p.bg_bottom} />
      <path d={path(land) ?? ""} fill={p.light} stroke={p.ink} strokeWidth={0.6} opacity={0.95} />
      <path d={`M${pa[0]} ${pa[1]} Q ${cx} ${cy} ${pb[0]} ${pb[1]}`} fill="none" stroke={p.accent} strokeWidth={4} strokeDasharray="1" pathLength={1} strokeDashoffset={1 - k} strokeLinecap="round" />
      <circle cx={pa[0]} cy={pa[1]} r={7} fill={p.accent2} /><circle cx={pb[0]} cy={pb[1]} r={7} fill={p.accent} />
      <circle cx={px} cy={py} r={9} fill={p.ink} />
    </svg>
  );
};

export const LibScene: React.FC<LibProps> = ({ program: P }) => {
  const frame = useCurrentFrame(), { fps, width: W, height: H, durationInFrames } = useVideoConfig();
  const t = frame / fps, p = P.palette, font = P.fontFile ? "LibBangla, 'Noto Sans Bengali', sans-serif" : "'Noto Sans Bengali', sans-serif";
  const prog = frame / Math.max(1, durationInFrames - 1);
  const z = P.camera.move === "static" ? 1 : P.camera.move === "pull_out" ? interpolate(prog, [0, 1], [P.camera.zoom, 1]) : interpolate(prog, [0, 1], [1, P.camera.zoom]);
  const pan = P.camera.move === "pan_left" ? interpolate(prog, [0, 1], [0.03, -0.03]) : P.camera.move === "pan_right" ? interpolate(prog, [0, 1], [-0.03, 0.03]) : 0;
  const level = P.env[Math.min(frame, P.env.length - 1)] ?? 0;
  const speaking = (actor?: string) => (actor && P.speakers.some((s) => s.actor === actor && t >= s.start && t <= s.end) ? level : 0);

  const layer = (L: LibLayer, i: number) => {
    if (t < L.from || t > L.to + 0.2) return null;
    const a = animState(L.anim, t, L.from, speaking(L.actor));
    const hh = L.h * H;
    const asp = (L.vbw ?? 1) / (L.vbh ?? 1);
    const isFree = ["card", "chart", "map", "title"].includes(L.type);
    const ww = isFree ? (L.type === "title" ? W * 0.9 : W * 0.72) : hh * asp;
    const box: React.CSSProperties = { position: "absolute", left: (L.x + a.tx) * W - ww / 2, top: (L.y + a.ty) * H - hh / 2, width: ww, height: hh, opacity: a.op,
      transform: `rotate(${a.rot}deg) scale(${a.sc}) scaleX(${L.flip ? -1 : 1})`, transformOrigin: "50% 100%" };
    if (L.type === "icon") {
      const draw = L.anim === "draw" ? 1 - ease(clamp01((t - L.from) / 1.1)) : 0;
      return <div key={i} style={box} dangerouslySetInnerHTML={{ __html: (L.svg ?? "").replace(/\{\{DASH\}\}/g, String(draw)) }} />;
    }
    if (L.type === "peep" || L.type === "asset") return <div key={i} style={box} dangerouslySetInnerHTML={{ __html: (L.svg ?? "").replace(/<svg /, '<svg style="width:100%;height:100%" preserveAspectRatio="xMidYMid meet" ') }} />;
    if (L.type === "svg") return <div key={i} style={{ ...box, width: hh, left: (L.x + a.tx) * W - hh / 2 }}><svg viewBox="-200 -200 400 400" style={{ width: "100%", height: "100%" }} dangerouslySetInnerHTML={{ __html: L.markup ?? "" }} /></div>;
    const k = ease(clamp01((t - L.from) / 1.2));
    if (L.type === "chart") return <div key={i} style={box}><Chart L={L} k={k} p={p} font={font} /></div>;
    if (L.type === "map") return <div key={i} style={{ ...box, width: hh }}><MapRoute L={L} k={k} p={p} /></div>;
    if (L.type === "card") return (
      <div key={i} style={{ ...box, background: p.light, borderRadius: 26, boxShadow: "0 10px 30px rgba(0,0,0,0.18)", padding: "14px 26px", boxSizing: "border-box", fontFamily: font, display: "flex", flexDirection: "column", justifyContent: "center", borderLeft: `10px solid ${L.color}` }}>
        <div style={{ fontSize: 34, color: p.ink, fontWeight: 600 }}>{L.title}</div>
        <div style={{ fontSize: 56, color: L.color, fontWeight: 800 }}>{L.value}</div>
        {(L.meter ?? -1) >= 0 && <div style={{ height: 12, borderRadius: 6, background: "rgba(0,0,0,0.1)" }}><div style={{ width: `${(L.meter ?? 0) * 100 * k}%`, height: "100%", borderRadius: 6, background: L.color }} /></div>}
      </div>);
    return <div key={i} style={{ ...box, fontFamily: font, fontSize: 84, fontWeight: 800, color: L.color, textAlign: "center", lineHeight: 1.15, textShadow: "0 3px 0 rgba(255,255,255,0.6)" }}>{L.text}</div>;
  };

  const bubble = P.bubbles.find((b) => t >= b.start && t <= b.end);
  const sub = P.subs.find((s) => t >= s.start && t <= s.end + 0.05);
  const fs = Math.round(W * 0.058);
  return (
    <AbsoluteFill style={{ background: p.bg_bottom, overflow: "hidden" }}>
      {P.fontFile && <style>{`@font-face{font-family:'LibBangla';src:url('${staticFile(P.fontFile)}');}`}</style>}
      <AbsoluteFill style={{ transform: `scale(${z}) translateX(${pan * W}px)`, transformOrigin: "50% 60%" }}>
        <Sky kind={P.background.kind} p={p} W={W} H={H} />
        {P.layers.map(layer)}
        {bubble && (() => {
          const a = clamp01((t - bubble.start) / 0.25), bw = W * 0.62, left = Math.max(W * 0.04, Math.min(W * 0.96 - bw, bubble.x * W - bw / 2 + (bubble.side === "right" ? bw * 0.2 : -bw * 0.2)));
          const top = Math.max(H * 0.05, bubble.y * H - H * 0.2);
          return (
            <div style={{ position: "absolute", left, top, width: bw, transform: `scale(${0.85 + 0.15 * a})`, opacity: a, transformOrigin: "50% 100%", fontFamily: font }}>
              <div style={{ background: "#fff", color: "#16213a", borderRadius: 34, padding: "22px 30px", fontSize: Math.round(W * 0.046), fontWeight: 700, lineHeight: 1.35, boxShadow: "0 8px 24px rgba(0,0,0,0.22)", border: "4px solid #16213a", textAlign: "center" }}>{bubble.text}</div>
              <div style={{ width: 0, height: 0, margin: `0 auto 0 ${Math.max(10, Math.min(80, (bubble.x * W - left) / bw * 100))}%`, borderLeft: "20px solid transparent", borderRight: "20px solid transparent", borderTop: "30px solid #16213a" }} />
            </div>);
        })()}
      </AbsoluteFill>
      <Texture W={W} H={H} paper={P.filters.paper} warm={P.filters.warm} />
      {sub && (
        <div style={{ position: "absolute", left: "5%", right: "5%", bottom: H * 0.1, display: "flex", justifyContent: "center" }}>
          <div style={{ background: "rgba(10,10,16,0.82)", borderRadius: 28, padding: "16px 30px", fontFamily: font, fontSize: fs, fontWeight: 800, lineHeight: 1.4, textAlign: "center", color: "#fff", maxWidth: "100%" }}>
            {sub.words.map((w, i) => <span key={i} style={{ color: t >= w.start && t <= w.end ? "#ffe066" : "#fff", marginRight: fs * 0.22 }}>{w.w}</span>)}
          </div>
        </div>
      )}
    </AbsoluteFill>
  );
};
