// Module 4: World & Environment. Procedural Bangladeshi village, Dhaka/city, interiors, roads, bridge construction,
// forests, mountains, traffic, railway, airport, historic architecture, crowds, weather and day/night/season shifts.
import React from "react";
import { random, useCurrentFrame } from "remotion";
import type { EnvSpec } from "../types";
import { FPS } from "../types";
import { clamp, hash01, lerp, mix, rgba, shade, smooth, TAU, useScene, useStage } from "../util";
import { ParticleLayer } from "./PhysicsSimulation";

const R = (...a: (string | number)[]) => random(a.join("|"));
type TOD = EnvSpec["timeOfDay"];
const SKY: Record<TOD, [string, string, string]> = {   // top, horizon, ambient overlay
  dawn: ["#6d5a9c", "#f7b27a", "#ffb4803a"], day: ["#4aa3e8", "#bfe6fb", "#00000000"], dusk: ["#3b3470", "#f4845f", "#ff6a3d33"], night: ["#050a1f", "#1c2a52", "#0a123c66"],
};
const SEASON: Record<NonNullable<EnvSpec["season"]>, { leaf: string; ground: string; skyTint: string }> = {
  summer: { leaf: "#2f8f3a", ground: "#5ea24a", skyTint: "#ffd27a" }, monsoon: { leaf: "#1f7a3a", ground: "#3f8f4a", skyTint: "#8da2b3" },
  autumn: { leaf: "#d9822b", ground: "#b99a4a", skyTint: "#ffb877" }, winter: { leaf: "#7a9a6a", ground: "#a7b49a", skyTint: "#cfe3f1" }, spring: { leaf: "#7ccf5a", ground: "#7bc062", skyTint: "#ffe6a8" },
};
const todOrder: TOD[] = ["dawn", "day", "dusk", "night"];

export interface Atmos { top: string; horizon: string; overlay: string; night: number; sunK: number; leaf: string; ground: string; rain: number; fog: number; snow: number; storm: number }
/** Resolve sky, ambient light, season colours and weather intensities at progress k (0..1) -> smooth day/night + weather transitions. */
export function atmosphere(env: EnvSpec, k: number): Atmos {
  const a = SKY[env.timeOfDay], b = SKY[env.timeTo ?? env.timeOfDay]; const s = smooth(k);
  const sea = SEASON[env.season ?? "summer"];
  const w0 = env.weather, w1 = env.weatherTo ?? env.weather;
  const wv = (w: EnvSpec["weather"]) => ({ rain: w === "rain" || w === "storm" ? 1 : 0, fog: w === "fog" ? 1 : w === "rain" ? 0.25 : 0, snow: w === "snow" ? 1 : 0, storm: w === "storm" ? 1 : 0 });
  const A = wv(w0), B = wv(w1);
  const nightOf = (t: TOD) => (t === "night" ? 1 : t === "dusk" ? 0.45 : t === "dawn" ? 0.3 : 0);
  const gray = env.weather === "rain" || env.weather === "storm" ? 0.35 : 0;
  return {
    top: mix(mix(a[0], "#5b6572", gray), mix(b[0], "#5b6572", gray), s), horizon: mix(mix(a[1], sea.skyTint, 0.2), mix(b[1], sea.skyTint, 0.2), s), overlay: s < 0.5 ? a[2] : b[2],
    night: lerp(nightOf(env.timeOfDay), nightOf(env.timeTo ?? env.timeOfDay), s), sunK: s, leaf: sea.leaf, ground: sea.ground,
    rain: lerp(A.rain, B.rain, s), fog: lerp(A.fog, B.fog, s), snow: lerp(A.snow, B.snow, s), storm: lerp(A.storm, B.storm, s),
  };
}

export const Sky: React.FC<{ at: Atmos; env: EnvSpec; horizonY: number }> = ({ at, env, horizonY }) => {
  const st = useStage(); const f = useCurrentFrame(); const t = f / FPS;
  const o = at.night; const sunAng = lerp(env.timeOfDay === "dawn" ? 0.05 : env.timeOfDay === "dusk" ? 0.9 : 0.4, env.timeTo === "dusk" ? 0.9 : env.timeTo === "night" ? 1.1 : env.timeTo === "day" ? 0.4 : env.timeOfDay === "dawn" ? 0.05 : env.timeOfDay === "dusk" ? 0.9 : 0.4, at.sunK);
  const sx = lerp(st.w * 0.12, st.w * 0.88, clamp(sunAng)), sy = horizonY * (0.9 - Math.sin(clamp(sunAng) * Math.PI) * 0.75);
  return (
    <g>
      <defs><linearGradient id="skyg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={at.top} /><stop offset="1" stopColor={at.horizon} /></linearGradient></defs>
      <rect width={st.w} height={horizonY + 4} fill="url(#skyg)" />
      {o > 0.4 ? Array.from({ length: 70 }, (_, i) => <circle key={i} cx={R("sx", i) * st.w} cy={R("sy", i) * horizonY * 0.9} r={0.8 + R("sr", i) * 1.8} fill="#fff" opacity={clamp((o - 0.4) * 1.6) * (0.4 + 0.6 * Math.abs(Math.sin(t * 1.2 + i)))} />) : null}
      {o > 0.6 ? <g><circle cx={st.w * 0.78} cy={horizonY * 0.28} r={st.w * 0.05} fill="#fefce8" opacity={clamp((o - 0.6) * 2.5)} /><circle cx={st.w * 0.78 + st.w * 0.015} cy={horizonY * 0.28 - st.w * 0.006} r={st.w * 0.045} fill={at.top} opacity={clamp((o - 0.6) * 2.5) * 0.45} /></g> : null}
      {o < 0.85 ? <g opacity={1 - o}><circle cx={sx} cy={sy} r={st.w * 0.09} fill="#fff3b0" opacity={0.25} /><circle cx={sx} cy={sy} r={st.w * 0.05} fill="#fde68a" /></g> : null}
      {[0, 1, 2, 3].map((i) => { const x = ((R("cl", i) * st.w * 1.4 + t * (6 + i * 3)) % (st.w * 1.4)) - st.w * 0.2, y = horizonY * (0.12 + 0.18 * i / 3 + R("cy", i) * 0.15), s = st.w * (0.08 + R("cs", i) * 0.06);
        return <g key={i} opacity={(0.9 - o * 0.55) * (1 - at.rain * 0.2)} fill={mix("#ffffff", "#5b6572", at.rain * 0.7)}><ellipse cx={x} cy={y} rx={s} ry={s * 0.32} /><ellipse cx={x - s * 0.5} cy={y + s * 0.06} rx={s * 0.6} ry={s * 0.26} /><ellipse cx={x + s * 0.55} cy={y + s * 0.05} rx={s * 0.65} ry={s * 0.28} /></g>; })}
    </g>
  );
};

// ----------------------------------------------------------- reusable procedural props
export const Tree: React.FC<{ x: number; y: number; s: number; leaf: string; kind?: "banana" | "coconut" | "round" | "pine" | "sal"; sway?: number; seed?: number }> = ({ x, y, s, leaf, kind = "round", sway = 0, seed = 0 }) => {
  const f = useCurrentFrame(); const w = Math.sin(f / FPS * 1.4 + seed) * sway;
  const trunk = "#6b4a2b";
  if (kind === "banana") return (
    <g transform={`translate(${x},${y})`}><rect x={-s * 0.03} y={-s * 0.5} width={s * 0.06} height={s * 0.5} fill="#8a9a4a" />
      {[-70, -35, 0, 35, 70].map((a, i) => <path key={i} d={`M 0 ${-s * 0.5} Q ${Math.sin((a + w * 10) * Math.PI / 180) * s * 0.4} ${-s * 0.8} ${Math.sin((a + w * 10) * Math.PI / 180) * s * 0.7} ${-s * 0.55 + Math.abs(a) * 0.0025 * s}`} stroke={leaf} strokeWidth={s * 0.11} fill="none" strokeLinecap="round" />)}</g>);
  if (kind === "coconut") return (
    <g transform={`translate(${x},${y})`}><path d={`M 0 0 Q ${s * 0.1 + w * 4} ${-s * 0.5} ${s * 0.05 + w * 8} ${-s}`} stroke={trunk} strokeWidth={s * 0.06} fill="none" strokeLinecap="round" />
      <g transform={`translate(${s * 0.05 + w * 8},${-s})`}>{[-80, -45, -10, 25, 60, 95, 130].map((a, i) => <path key={i} d={`M 0 0 Q ${Math.cos((a + w * 6) * Math.PI / 180) * s * 0.25} ${-s * 0.18} ${Math.cos((a + w * 6) * Math.PI / 180) * s * 0.5} ${Math.sin((a + w * 6) * Math.PI / 180) * s * 0.18}`} stroke={leaf} strokeWidth={s * 0.05} fill="none" strokeLinecap="round" />)}<circle cx={0} cy={s * 0.03} r={s * 0.03} fill="#6b4f2a" /></g></g>);
  if (kind === "pine") return (<g transform={`translate(${x},${y})`}><rect x={-s * 0.025} y={-s * 0.2} width={s * 0.05} height={s * 0.2} fill={trunk} />{[0, 1, 2, 3].map((i) => <polygon key={i} points={`${-s * (0.22 - i * 0.04)},${-s * (0.15 + i * 0.2)} ${s * (0.22 - i * 0.04)},${-s * (0.15 + i * 0.2)} ${w * 3},${-s * (0.45 + i * 0.2)}`} fill={shade(leaf, -0.1 + i * 0.05)} />)}</g>);
  return (<g transform={`translate(${x},${y})`}><path d={`M ${-s * 0.04} 0 L ${-s * 0.02} ${-s * 0.4} L ${s * 0.02} ${-s * 0.4} L ${s * 0.04} 0 Z`} fill={trunk} />
    {[[-0.14, -0.55, 0.24], [0.14, -0.55, 0.24], [0, -0.7, 0.3], [0, -0.48, 0.27]].map(([dx, dy, r], i) => <circle key={i} cx={dx * s + w * 2} cy={dy * s} r={r * s} fill={shade(leaf, i === 2 ? 0.08 : -0.04 * i)} />)}</g>);
};
export const Hut: React.FC<{ x: number; y: number; s: number; seed: number; night: number }> = ({ x, y, s, seed, night }) => {
  const wall = ["#c9a46a", "#b98d56", "#d2b27f"][seed % 3], roof = seed % 2 ? "#9a6b3a" : "#7d8791";
  return (<g transform={`translate(${x},${y})`}><rect x={-s * 0.5} y={-s * 0.5} width={s} height={s * 0.5} fill={wall} stroke={shade(wall, -0.3)} strokeWidth={2} />
    <polygon points={`${-s * 0.62},${-s * 0.48} ${s * 0.62},${-s * 0.48} ${s * 0.38},${-s * 0.88} ${-s * 0.38},${-s * 0.88}`} fill={roof} stroke={shade(roof, -0.3)} strokeWidth={2} />
    {Array.from({ length: 6 }, (_, i) => <line key={i} x1={-s * 0.55 + i * s * 0.22} y1={-s * 0.5} x2={-s * 0.38 + i * s * 0.15} y2={-s * 0.88} stroke={shade(roof, -0.25)} strokeWidth={1.5} />)}
    <rect x={-s * 0.1} y={-s * 0.34} width={s * 0.2} height={s * 0.34} fill="#5b3b1d" /><rect x={s * 0.22} y={-s * 0.4} width={s * 0.14} height={s * 0.14} fill={night > 0.4 ? "#fde68a" : "#7dd3fc"} />
    {night > 0.4 ? <circle cx={s * 0.29} cy={-s * 0.33} r={s * 0.22} fill="#fde68a" opacity={0.25} /> : null}</g>);
};
export const Building: React.FC<{ x: number; y: number; w: number; h: number; seed: number; night: number; tone?: string }> = ({ x, y, w, h, seed, night, tone }) => {
  const base = tone ?? ["#8794a8", "#a4a09a", "#7b8da5", "#b3a9a0", "#6f7f94", "#97a7b3"][seed % 6]; const cols = Math.max(2, Math.round(w / 26)), rows = Math.max(3, Math.round(h / 32));
  return (<g transform={`translate(${x},${y})`}><rect x={-w / 2} y={-h} width={w} height={h} fill={base} stroke={shade(base, -0.3)} strokeWidth={2} />
    <rect x={-w / 2} y={-h} width={w * 0.12} height={h} fill={shade(base, -0.12)} />
    {Array.from({ length: rows * cols }, (_, i) => { const cx = -w / 2 + w * 0.14 + ((i % cols) + 0.5) * (w * 0.8 / cols), cy = -h + h * 0.06 + (Math.floor(i / cols) + 0.5) * (h * 0.86 / rows); const lit = R("win", seed, i) > 0.45;
      return <rect key={i} x={cx - w / cols * 0.28} y={cy - h / rows * 0.28} width={w / cols * 0.56} height={h / rows * 0.5} fill={night > 0.4 ? (lit ? "#fde68a" : "#334155") : "#bfdbfe"} opacity={0.95} />; })}
    {seed % 3 === 0 ? <rect x={-w * 0.05} y={-h - 14} width={w * 0.1} height={14} fill={shade(base, -0.2)} /> : null}</g>);
};
export const Person: React.FC<{ x: number; y: number; s: number; seed: number; walk?: number; face?: 1 | -1 }> = ({ x, y, s, seed, walk = 0, face = 1 }) => {
  const f = useCurrentFrame(); const ph = f / FPS * 6 * walk + seed * 3; const col = ["#2563eb", "#dc2626", "#16a34a", "#f59e0b", "#7c3aed", "#0ea5e9", "#e11d48"][seed % 7], skin = ["#f1c9a5", "#d29d6e", "#b97e51", "#9b6340"][seed % 4];
  const legs = Math.sin(ph) * s * 0.12 * walk;
  return (<g transform={`translate(${x},${y}) scale(${face},1)`}><line x1={0} y1={-s * 0.45} x2={legs} y2={0} stroke="#1f2937" strokeWidth={s * 0.09} strokeLinecap="round" /><line x1={0} y1={-s * 0.45} x2={-legs} y2={0} stroke="#374151" strokeWidth={s * 0.09} strokeLinecap="round" />
    <rect x={-s * 0.15} y={-s * 0.85} width={s * 0.3} height={s * 0.45} rx={s * 0.08} fill={col} /><circle cx={0} cy={-s * 0.97} r={s * 0.14} fill={skin} /><path d={`M ${-s * 0.14} ${-s * 0.99} Q 0 ${-s * 1.2} ${s * 0.14} ${-s * 0.99} Z`} fill="#1c1917" /></g>);
};
export const CrowdLayer: React.FC<{ n: number; y: number; spread: [number, number]; s: number; walking?: boolean; seed?: string }> = ({ n, y, spread, s, walking = true, seed = "crowd" }) => {
  const st = useStage(); const f = useCurrentFrame(); const t = f / FPS;
  const people = Array.from({ length: n }, (_, i) => {
    const dir: 1 | -1 = R(seed, "d", i) > 0.5 ? 1 : -1, speed = walking ? (18 + R(seed, "s", i) * 28) : 0, lane = R(seed, "l", i);
    const span = (spread[1] - spread[0]) * st.w; const x = spread[0] * st.w + (((R(seed, "x", i) * span + dir * speed * t) % span) + span) % span;
    return { i, x, y: y * st.h + lane * st.h * 0.05, s: s * (0.8 + lane * 0.5), dir };
  }).sort((a, b) => a.y - b.y);
  return <g>{people.map((p) => <Person key={p.i} x={p.x} y={p.y} s={p.s} seed={p.i} walk={walking ? 1 : 0} face={p.dir} />)}</g>;
};
export const Vehicle: React.FC<{ x: number; y: number; s: number; kind: "car" | "bus" | "rickshaw" | "truck"; dir: 1 | -1; color: string; wheel: number }> = ({ x, y, s, kind, dir, color, wheel }) => {
  const W = kind === "bus" ? s * 2.4 : kind === "truck" ? s * 2.2 : kind === "rickshaw" ? s * 1.2 : s * 1.6, H = kind === "bus" ? s * 0.9 : kind === "rickshaw" ? s * 0.8 : s * 0.62;
  const wheelEl = (cx: number) => <g transform={`translate(${cx},0)`}><circle r={s * 0.17} fill="#111827" /><g transform={`rotate(${wheel})`}><line x1={-s * 0.13} y1={0} x2={s * 0.13} y2={0} stroke="#9ca3af" strokeWidth={2} /><line y1={-s * 0.13} y2={s * 0.13} x1={0} x2={0} stroke="#9ca3af" strokeWidth={2} /></g></g>;
  return (<g transform={`translate(${x},${y}) scale(${dir},1)`}>
    {kind === "rickshaw" ? <g><path d={`M ${-W * 0.5} ${-s * 0.25} Q ${-W * 0.5} ${-H} 0 ${-H} L ${W * 0.1} ${-s * 0.25} Z`} fill="#f59e0b" stroke="#92400e" strokeWidth={2} /><rect x={-W * 0.5} y={-s * 0.35} width={W * 0.62} height={s * 0.12} fill={color} />{wheelEl(-W * 0.3)}{wheelEl(W * 0.35)}</g>
      : <g><rect x={-W / 2} y={-H} width={W} height={H - s * 0.15} rx={s * 0.1} fill={color} stroke={shade(color, -0.35)} strokeWidth={2} />
        {kind === "car" ? <path d={`M ${-W * 0.28} ${-H} L ${-W * 0.18} ${-H - s * 0.3} L ${W * 0.2} ${-H - s * 0.3} L ${W * 0.32} ${-H} Z`} fill={color} stroke={shade(color, -0.35)} strokeWidth={2} /> : null}
        {Array.from({ length: kind === "bus" ? 5 : 2 }, (_, i) => <rect key={i} x={-W / 2 + W * 0.08 + i * (W * 0.84 / (kind === "bus" ? 5 : 2))} y={-H * 0.85} width={W * (kind === "bus" ? 0.13 : 0.3)} height={H * 0.32} fill="#bae6fd" />)}
        {wheelEl(-W * 0.3)}{wheelEl(W * 0.3)}</g>}
  </g>);
};

// ----------------------------------------------------------- environment sets
const Ground: React.FC<{ y: number; color: string; h?: number }> = ({ y, color, h }) => { const st = useStage(); return <rect x={0} y={y} width={st.w} height={h ?? st.h - y} fill={color} />; };

const VillageSet: React.FC<{ at: Atmos; env: EnvSpec }> = ({ at, env }) => {
  const st = useStage(); const f = useCurrentFrame(); const t = f / FPS; const hy = st.h * 0.58;
  return (<g>
    <Ground y={hy} color={at.ground} />
    <path d={`M 0 ${hy + st.h * 0.05} Q ${st.w * 0.3} ${hy - 6} ${st.w * 0.6} ${hy + st.h * 0.04} T ${st.w} ${hy + st.h * 0.02} L ${st.w} ${hy + 6} L 0 ${hy + 6} Z`} fill={shade(at.ground, -0.08)} />
    {Array.from({ length: 9 }, (_, i) => <rect key={i} x={0} y={hy + st.h * (0.02 + i * 0.012)} width={st.w} height={st.h * 0.006} fill={shade(at.ground, i % 2 ? 0.12 : -0.1)} opacity={0.6} />)}
    <ellipse cx={st.w * 0.7} cy={hy + st.h * 0.12} rx={st.w * 0.2} ry={st.h * 0.03} fill="#5aa8c8" opacity={0.9} /><ellipse cx={st.w * 0.7 - 20 + Math.sin(t) * 6} cy={hy + st.h * 0.11} rx={st.w * 0.05} ry={st.h * 0.006} fill="#fff" opacity={0.35} />
    {[0.12, 0.34, 0.5, 0.86].map((x, i) => <Hut key={i} x={st.w * x} y={hy + st.h * (0.015 + (i % 2) * 0.02)} s={st.w * (0.13 + (i % 3) * 0.02)} seed={i} night={at.night} />)}
    {[0.05, 0.22, 0.42, 0.62, 0.92].map((x, i) => <Tree key={i} x={st.w * x} y={hy + st.h * (0.02 + (i % 3) * 0.015)} s={st.w * 0.26} leaf={at.leaf} kind={i % 3 === 0 ? "coconut" : i % 3 === 1 ? "banana" : "round"} sway={env.weather === "storm" ? 5 : 1.5} seed={i} />)}
    <g transform={`translate(${((t * 20) % (st.w + 200)) - 100},${hy + st.h * 0.095})`}><path d="M -40 0 Q 0 22 40 0 Z" fill="#7b4a22" /><line x1={0} y1={0} x2={0} y2={-34} stroke="#6b4a2b" strokeWidth={3} /><path d="M 0 -34 L 24 -8 L 0 -8 Z" fill="#fef3c7" /></g>
  </g>);
};
const CitySet: React.FC<{ at: Atmos; env: EnvSpec; dhaka: boolean }> = ({ at, env, dhaka }) => {
  const st = useStage(); const f = useCurrentFrame(); const t = f / FPS; const hy = st.h * 0.62; const n = dhaka ? 16 : 11;
  const lanes = Math.max(0, Math.min(10, env.traffic ?? (dhaka ? 6 : 4)));
  return (<g>
    <Ground y={hy} color="#4b5563" />
    {Array.from({ length: n }, (_, i) => <Building key={`b${i}`} x={(i + 0.5) * (st.w / n) + (R("bx", i) - 0.5) * 30} y={hy - st.h * 0.012} w={st.w / n * (0.9 + R("bw", i) * 0.5)} h={st.h * (dhaka ? 0.16 + R("bh", i) * 0.28 : 0.2 + R("bh", i) * 0.3)} seed={i} night={at.night} />)}
    <rect x={0} y={hy} width={st.w} height={st.h * 0.012} fill="#9ca3af" />
    <rect x={0} y={hy + st.h * 0.1} width={st.w} height={st.h * 0.035} fill="#374151" />
    {Array.from({ length: 12 }, (_, i) => <rect key={i} x={((i * st.w / 6) - (t * 120) % (st.w / 6))} y={hy + st.h * 0.12} width={st.w * 0.07} height={st.h * 0.006} fill="#fde68a" />)}
    {Array.from({ length: lanes }, (_, i) => { const dir: 1 | -1 = i % 2 ? 1 : -1, sp = 90 + R("tv", i) * 140, x = ((R("tx", i) * st.w + dir * sp * t) % (st.w + 300) + st.w + 300) % (st.w + 300) - 150;
      const kinds = ["car", "bus", "rickshaw", "car", "truck"] as const; const k = dhaka ? kinds[i % 5] : (["car", "bus", "car", "truck"] as const)[i % 4];
      return <Vehicle key={i} x={x} y={hy + st.h * (0.095 + (i % 3) * 0.028) + st.h * 0.03} s={st.w * 0.07} kind={k} dir={dir} color={["#ef4444", "#facc15", "#3b82f6", "#22c55e", "#f97316"][i % 5]} wheel={t * sp * 3} />; })}
    <CrowdLayer n={Math.min(60, env.crowd ?? 10)} y={0.69} spread={[0, 1]} s={st.h * 0.08} />
  </g>);
};
const RoadSet: React.FC<{ at: Atmos; env: EnvSpec; highway: boolean }> = ({ at, env, highway }) => {
  const st = useStage(); const f = useCurrentFrame(); const t = f / FPS; const hy = st.h * 0.5; const vx = st.w / 2;
  return (<g>
    <Ground y={hy} color={mix(at.ground, "#1f2937", 0.15)} />
    {Array.from({ length: 9 }, (_, i) => <Tree key={i} x={st.w * (i % 2 ? 0.88 : 0.1) + (i % 2 ? 1 : -1) * ((i * 0.07 + (t * 0.25) % 0.7) * st.w * 0.12)} y={hy + ((i / 9 + (t * 0.35) % 1) % 1) * st.h * 0.4} s={st.h * (0.05 + ((i / 9 + (t * 0.35) % 1) % 1) * 0.3)} leaf={at.leaf} kind={i % 3 ? "round" : "coconut"} />)}
    <polygon points={`${vx - st.w * 0.015},${hy} ${vx + st.w * 0.015},${hy} ${st.w * (highway ? 1.0 : 0.95)},${st.h} ${st.w * (highway ? 0.0 : 0.05)},${st.h}`} fill="#374151" />
    {Array.from({ length: 10 }, (_, i) => { const k = ((i / 10 + t * (highway ? 0.9 : 0.5)) % 1), y = hy + k * k * (st.h - hy), w = 2 + k * k * st.w * 0.025, h = 4 + k * k * st.h * 0.08; return <rect key={i} x={vx - w / 2} y={y} width={w} height={h} fill="#fde68a" />; })}
    {highway ? Array.from({ length: 10 }, (_, i) => { const k = ((i / 10 + t * 0.9) % 1); return <rect key={`l${i}`} x={vx - st.w * 0.25 * k * k - 2} y={hy + k * k * (st.h - hy)} width={2 + k * 3} height={4 + k * k * st.h * 0.08} fill="#fff" opacity={0.7} />; }) : null}
    {Array.from({ length: Math.max(1, Math.min(8, env.traffic ?? 3)) }, (_, i) => { const k = ((R("rv", i) + t * (0.12 + R("rs", i) * 0.15)) % 1), lane = (i % 2 ? 1 : -1) * 0.12 * k; const y = hy + k * k * (st.h - hy) * 0.95 + 8;
      return <Vehicle key={i} x={vx + lane * st.w * 2.2 * (1) + (i % 2 ? 1 : -1) * st.w * 0.04 * k} y={y} s={st.w * (0.02 + k * k * 0.13)} kind={(["car", "bus", "truck", "car"] as const)[i % 4]} dir={1} color={["#ef4444", "#facc15", "#3b82f6", "#22c55e"][i % 4]} wheel={t * 400} />; })}
  </g>);
};
const BridgeSet: React.FC<{ at: Atmos; env: EnvSpec }> = ({ at, env }) => {
  const st = useStage(); const f = useCurrentFrame(); const t = f / FPS; const { durationFrames } = useScene(); const k = f / Math.max(1, durationFrames - 1);
  const [p0, p1] = env.bridgeProgress ?? [0.25, 1]; const prog = lerp(p0, p1, smooth(k)); const hy = st.h * 0.55; const deck = st.h * 0.6;
  const pylons = 4, span = st.w / (pylons + 0.5);
  return (<g>
    <rect x={0} y={hy} width={st.w} height={st.h - hy} fill="#3a7ca5" />
    {Array.from({ length: 8 }, (_, i) => <path key={i} d={`M 0 ${hy + st.h * (0.03 + i * 0.045)} ${Array.from({ length: 12 }, (_, j) => `L ${(j + 1) * st.w / 12} ${hy + st.h * (0.03 + i * 0.045) + Math.sin(j * 1.6 + t * 2 + i) * 4}`).join(" ")}`} stroke="rgba(255,255,255,0.28)" strokeWidth={2} fill="none" />)}
    {Array.from({ length: pylons }, (_, i) => { const px = span * (i + 0.7), pk = clamp(prog * (pylons + 1) - i, 0, 1), h = st.h * 0.4 * pk; return (<g key={i}><rect x={px - st.w * 0.018} y={deck - h * 0.35 + (st.h - deck) * 0.1} width={st.w * 0.036} height={st.h * 0.3 * pk + 2} fill="#9ca3af" stroke="#6b7280" strokeWidth={2} />
      <rect x={px - st.w * 0.015} y={deck - h} width={st.w * 0.03} height={h} fill="#cbd5e1" stroke="#94a3b8" strokeWidth={2} />
      {pk > 0.95 && i < pylons - 1 ? Array.from({ length: 6 }, (_, j) => <line key={j} x1={px} y1={deck - st.h * 0.4} x2={px + span * (0.1 + j * 0.15)} y2={deck} stroke="#e5e7eb" strokeWidth={2} opacity={clamp(prog * 3 - 2)} />) : null}</g>); })}
    <rect x={0} y={deck - 8} width={st.w * clamp(prog * 1.15)} height={14} fill="#4b5563" stroke="#1f2937" strokeWidth={2} />
    {Array.from({ length: 18 }, (_, i) => <rect key={i} x={i * st.w / 18 + (t * 40) % (st.w / 18)} y={deck - 3} width={st.w * 0.02} height={3} fill="#fde68a" opacity={i * st.w / 18 < st.w * prog ? 1 : 0} />)}
    <g transform={`translate(${st.w * clamp(prog * 1.15)},${deck - 8})`}><rect x={-6} y={-st.h * 0.19} width={10} height={st.h * 0.19} fill="#f59e0b" /><line x1={-6} y1={-st.h * 0.19} x2={-st.w * 0.12} y2={-st.h * 0.19 + Math.sin(t * 2) * 4} stroke="#f59e0b" strokeWidth={8} /><line x1={-st.w * 0.12} y1={-st.h * 0.19 + Math.sin(t * 2) * 4} x2={-st.w * 0.12} y2={-st.h * 0.1} stroke="#e5e7eb" strokeWidth={2} /><rect x={-st.w * 0.14} y={-st.h * 0.1} width={st.w * 0.04} height={st.h * 0.025} fill="#64748b" /></g>
  </g>);
};
const MountainSet: React.FC<{ at: Atmos }> = ({ at }) => {
  const st = useStage(); const hy = st.h * 0.62;
  const ridge = (n: number, base: number, amp: number, col: string, seed: number) => { let d = `M 0 ${st.h}`; for (let i = 0; i <= n; i++) { const x = (i / n) * st.w; const y = base - (Math.sin(i * 0.9 + seed) * 0.5 + Math.sin(i * 2.3 + seed * 3) * 0.3 + R("m", seed, i) * 0.4) * amp; d += ` L ${x} ${y}`; } return <path d={`${d} L ${st.w} ${st.h} Z`} fill={col} />; };
  return (<g>{ridge(14, hy * 0.78, st.h * 0.18, mix(at.horizon, "#5a6b86", 0.55), 1)}{ridge(18, hy * 0.9, st.h * 0.15, mix(at.horizon, "#3e5a58", 0.7), 5)}{ridge(24, hy, st.h * 0.1, shade(at.ground, -0.25), 9)}
    <polygon points={`${st.w * 0.46},${hy * 0.48} ${st.w * 0.5},${hy * 0.55} ${st.w * 0.55},${hy * 0.5} ${st.w * 0.5},${hy * 0.46}`} fill="#fff" opacity={0.8} /><Ground y={hy + 6} color={shade(at.ground, -0.2)} />
    {Array.from({ length: 12 }, (_, i) => <Tree key={i} x={R("mt", i) * st.w} y={hy + R("my", i) * st.h * 0.2} s={st.w * 0.12} leaf={shade(at.leaf, -0.2)} kind="pine" />)}</g>);
};
const ForestSet: React.FC<{ at: Atmos; env: EnvSpec }> = ({ at, env }) => {
  const st = useStage(); const hy = st.h * 0.6; const layers = 3;
  return (<g><Ground y={hy} color={shade(at.ground, -0.15)} />
    {Array.from({ length: layers }, (_, L) => Array.from({ length: 10 + L * 3 }, (_, i) => <Tree key={`${L}-${i}`} x={R("f", L, i) * st.w} y={hy + L * st.h * 0.05 + R("fy", L, i) * st.h * 0.03} s={st.h * (0.22 + L * 0.1) * (0.8 + R("fs", L, i) * 0.5)} leaf={shade(at.leaf, -0.25 + L * 0.12)} kind={(["sal", "round", "pine"] as const)[(i + L) % 3]} sway={1.2} seed={i + L * 9} />))}
    {at.night < 0.5 ? Array.from({ length: 5 }, (_, i) => <polygon key={i} points={`${st.w * (0.1 + i * 0.2)},0 ${st.w * (0.14 + i * 0.2)},0 ${st.w * (0.05 + i * 0.2)},${hy} ${st.w * (-0.03 + i * 0.2)},${hy}`} fill="#fff7c2" opacity={0.08} />) : null}</g>);
};
const RailwaySet: React.FC<{ at: Atmos; env: EnvSpec }> = ({ at, env }) => {
  const st = useStage(); const f = useCurrentFrame(); const t = f / FPS; const hy = st.h * 0.55; const ty = st.h * 0.68;
  const trainX = ((t * st.w * 0.3 + st.w * 0.1) % (st.w * 2.4)) - st.w * 0.8;
  return (<g><Ground y={hy} color={at.ground} />{Array.from({ length: 8 }, (_, i) => <Tree key={i} x={R("rt", i) * st.w} y={hy + st.h * 0.02} s={st.w * 0.2} leaf={at.leaf} kind={i % 2 ? "coconut" : "banana"} seed={i} />)}
    <rect x={0} y={ty} width={st.w} height={st.h * 0.1} fill="#6b6259" />{Array.from({ length: 40 }, (_, i) => <rect key={i} x={i * st.w / 20 - 6} y={ty + st.h * 0.02} width={14} height={st.h * 0.05} fill="#5a3d24" />)}
    <rect x={0} y={ty + st.h * 0.02} width={st.w} height={5} fill="#cbd5e1" /><rect x={0} y={ty + st.h * 0.065} width={st.w} height={5} fill="#cbd5e1" />
    <g transform={`translate(${trainX},${ty + st.h * 0.03})`}>{Array.from({ length: 5 }, (_, i) => <g key={i} transform={`translate(${-i * st.w * 0.34},0)`}><rect x={0} y={-st.h * 0.14} width={st.w * 0.32} height={st.h * 0.13} rx={8} fill={i === 0 ? "#1d4ed8" : "#2563eb"} stroke="#1e3a8a" strokeWidth={3} /><rect x={0} y={-st.h * 0.06} width={st.w * 0.32} height={st.h * 0.012} fill="#facc15" />
      {Array.from({ length: 4 }, (_, j) => <rect key={j} x={st.w * 0.02 + j * st.w * 0.075} y={-st.h * 0.125} width={st.w * 0.05} height={st.h * 0.045} fill={at.night > 0.4 ? "#fde68a" : "#bae6fd"} />)}{[0.06, 0.24].map((x, j) => <circle key={j} cx={st.w * x} cy={0} r={st.h * 0.014} fill="#111827" />)}</g>)}
      <polygon points={`${st.w * 0.32},${-st.h * 0.14} ${st.w * 0.38},${-st.h * 0.08} ${st.w * 0.32},${-st.h * 0.01}`} fill="#1e3a8a" /></g>
    <ParticleLayer emitters={[{ kind: "smoke", x: Math.min(0.95, Math.max(0.05, (trainX + st.w * 0.2) / st.w)), y: (ty - st.h * 0.1) / st.h, rate: 5, spread: 0.02 }]} /></g>);
};
const AirportSet: React.FC<{ at: Atmos; env: EnvSpec }> = ({ at, env }) => {
  const st = useStage(); const f = useCurrentFrame(); const { durationFrames } = useScene(); const k = smooth(f / Math.max(1, durationFrames - 1)); const hy = st.h * 0.55; const rw = st.h * 0.7;
  const px = lerp(-st.w * 0.2, st.w * 1.2, Math.pow(k, 1.6)), py = rw - Math.max(0, k - 0.5) * 2 * st.h * 0.28 * (k > 0.5 ? 1 : 0) ;
  const tilt = k > 0.5 ? -14 * clamp((k - 0.5) * 4) : 0;
  return (<g><Ground y={hy} color={mix(at.ground, "#6b7280", 0.35)} />
    <Building x={st.w * 0.2} y={hy + st.h * 0.02} w={st.w * 0.32} h={st.h * 0.1} seed={2} night={at.night} tone="#cbd5e1" /><rect x={st.w * 0.62} y={hy - st.h * 0.1} width={st.w * 0.02} height={st.h * 0.12} fill="#9ca3af" /><rect x={st.w * 0.6} y={hy - st.h * 0.14} width={st.w * 0.06} height={st.h * 0.045} fill="#64748b" />
    <rect x={0} y={rw - st.h * 0.025} width={st.w} height={st.h * 0.075} fill="#374151" />{Array.from({ length: 12 }, (_, i) => <rect key={i} x={i * st.w / 6 + 10} y={rw + st.h * 0.008} width={st.w * 0.06} height={4} fill="#fff" />)}
    <g transform={`translate(${px},${py}) rotate(${tilt})`}><ellipse cx={0} cy={0} rx={st.w * 0.17} ry={st.h * 0.022} fill="#f8fafc" stroke="#94a3b8" strokeWidth={3} /><polygon points={`${-st.w * 0.15},${-st.h * 0.005} ${-st.w * 0.19},${-st.h * 0.08} ${-st.w * 0.12},${-st.h * 0.005}`} fill="#ef4444" /><polygon points={`${-st.w * 0.03},0 ${st.w * 0.04},0 ${-st.w * 0.04},${st.h * 0.075}`} fill="#cbd5e1" stroke="#94a3b8" strokeWidth={2} />
      {Array.from({ length: 9 }, (_, i) => <circle key={i} cx={-st.w * 0.1 + i * st.w * 0.022} cy={-st.h * 0.004} r={st.h * 0.004} fill="#38bdf8" />)}<rect x={-st.w * 0.17} y={st.h * 0.003} width={st.w * 0.34} height={3} fill="#1d4ed8" /></g></g>);
};
const HistoricSet: React.FC<{ at: Atmos; env: EnvSpec }> = ({ at, env }) => {
  const st = useStage(); const hy = st.h * 0.62; const lm = env.landmark ?? "sixty_dome"; const stone = at.night > 0.4 ? "#8a7c6c" : "#c9a97f", dark = shade(stone, -0.25);
  const dome = (cx: number, base: number, r: number) => <g><path d={`M ${cx - r} ${base} A ${r} ${r} 0 0 1 ${cx + r} ${base} Z`} fill={shade(stone, 0.05)} stroke={dark} strokeWidth={3} /><line x1={cx} y1={base - r} x2={cx} y2={base - r - r * 0.35} stroke={dark} strokeWidth={3} /><circle cx={cx} cy={base - r - r * 0.4} r={r * 0.07} fill="#d4af37" /></g>;
  const arch = (cx: number, base: number, w: number, h: number) => <path d={`M ${cx - w / 2} ${base} L ${cx - w / 2} ${base - h * 0.6} A ${w / 2} ${h * 0.4} 0 0 1 ${cx + w / 2} ${base - h * 0.6} L ${cx + w / 2} ${base} Z`} fill="#3b2f26" />;
  return (<g><Ground y={hy} color={shade(at.ground, -0.05)} /><rect x={0} y={hy} width={st.w} height={st.h * 0.02} fill="#bfa886" />
    {lm === "shaheed_minar" ? <g>{[-0.14, -0.06, 0.06, 0.14].map((d, i) => <polygon key={i} points={`${st.w * (0.5 + d) - st.w * 0.016},${hy} ${st.w * (0.5 + d) + st.w * 0.016},${hy} ${st.w * (0.5 + d * 0.6) + st.w * 0.012},${hy - st.h * 0.28} ${st.w * (0.5 + d * 0.6) - st.w * 0.012},${hy - st.h * 0.28}`} fill="#f1f5f9" stroke="#94a3b8" strokeWidth={3} />)}<circle cx={st.w * 0.5} cy={hy - st.h * 0.3} r={st.h * 0.05} fill="#dc2626" /></g>
      : lm === "lalbagh" ? <g><rect x={st.w * 0.12} y={hy - st.h * 0.17} width={st.w * 0.76} height={st.h * 0.17} fill="#b4533c" stroke="#7f2f1d" strokeWidth={3} />{Array.from({ length: 7 }, (_, i) => arch(st.w * (0.17 + i * 0.105), hy, st.w * 0.06, st.h * 0.13))}{[0.12, 0.88].map((x, i) => <g key={i}><rect x={st.w * x - st.w * 0.025} y={hy - st.h * 0.3} width={st.w * 0.05} height={st.h * 0.3} fill="#b4533c" stroke="#7f2f1d" strokeWidth={3} />{dome(st.w * x, hy - st.h * 0.3, st.w * 0.03)}</g>)}{dome(st.w * 0.5, hy - st.h * 0.17, st.w * 0.1)}</g>
        : <g><rect x={st.w * 0.2} y={hy - st.h * 0.15} width={st.w * 0.6} height={st.h * 0.15} fill={stone} stroke={dark} strokeWidth={3} />{Array.from({ length: 9 }, (_, i) => dome(st.w * (0.26 + (i % 5) * 0.12) , hy - st.h * 0.15 - (i >= 5 ? st.h * 0.0 : 0), st.w * 0.04))}{Array.from({ length: 5 }, (_, i) => arch(st.w * (0.26 + i * 0.12), hy, st.w * 0.06, st.h * 0.12))}{[0.2, 0.8].map((x, i) => <g key={i}><rect x={st.w * x - st.w * 0.018} y={hy - st.h * 0.3} width={st.w * 0.036} height={st.h * 0.3} fill={stone} stroke={dark} strokeWidth={3} />{dome(st.w * x, hy - st.h * 0.3, st.w * 0.025)}</g>)}</g>}
    {[0.1, 0.9, 0.3, 0.72].map((x, i) => <Tree key={i} x={st.w * x} y={hy + st.h * 0.05} s={st.w * 0.18} leaf={at.leaf} kind={i % 2 ? "coconut" : "round"} seed={i} />)}<CrowdLayer n={env.crowd ?? 8} y={0.72} spread={[0.1, 0.9]} s={st.h * 0.07} /></g>);
};
const OceanSet: React.FC<{ at: Atmos }> = ({ at }) => { const st = useStage(); const f = useCurrentFrame(); const t = f / FPS; const hy = st.h * 0.5;
  return (<g><rect x={0} y={hy} width={st.w} height={st.h - hy} fill={mix("#0e7490", "#0b1c3a", 0.2 + at.night * 0.6)} />{Array.from({ length: 10 }, (_, i) => <path key={i} d={`M 0 ${hy + i * st.h * 0.05} ${Array.from({ length: 16 }, (_, j) => `L ${(j + 1) * st.w / 16} ${hy + i * st.h * 0.05 + Math.sin(j * 1.3 + t * 1.8 + i) * (4 + i * 1.4)}`).join(" ")}`} stroke="rgba(255,255,255,0.3)" strokeWidth={2.5} fill="none" />)}</g>); };
const SpaceSet: React.FC = () => { const st = useStage(); const f = useCurrentFrame(); const t = f / FPS;
  return (<g><rect width={st.w} height={st.h} fill="#02030a" />{Array.from({ length: 120 }, (_, i) => <circle key={i} cx={R("s", i) * st.w} cy={R("t", i) * st.h} r={0.6 + R("u", i) * 1.8} fill="#fff" opacity={0.4 + 0.6 * Math.abs(Math.sin(t * 1.5 + i))} />)}
    <circle cx={st.w * 0.72} cy={st.h * 0.3} r={st.w * 0.14} fill="#3b82f6" /><ellipse cx={st.w * 0.72} cy={st.h * 0.3} rx={st.w * 0.22} ry={st.w * 0.035} fill="none" stroke="#fbbf24" strokeWidth={4} transform={`rotate(-18 ${st.w * 0.72} ${st.h * 0.3})`} /></g>); };
export const InteriorSet: React.FC<{ at: Atmos; env: EnvSpec }> = ({ at, env }) => {
  const st = useStage(); const f = useCurrentFrame(); const t = f / FPS; const fl = st.h * 0.66; const items = env.furniture && env.furniture.length ? env.furniture : ["window", "sofa", "table", "fan", "shelf", "lamp"];
  const wallC = at.night > 0.5 ? "#4a4e69" : "#e7d8c3";
  return (<g><rect width={st.w} height={fl} fill={wallC} /><rect y={fl} width={st.w} height={st.h - fl} fill="#a47c52" />{Array.from({ length: 8 }, (_, i) => <line key={i} x1={0} y1={fl + i * st.h * 0.04} x2={st.w} y2={fl + i * st.h * 0.04} stroke="#8b6842" strokeWidth={2} />)}
    <rect y={fl - 16} width={st.w} height={16} fill="#8b6842" />
    {items.includes("window") ? <g><rect x={st.w * 0.62} y={fl * 0.2} width={st.w * 0.26} height={fl * 0.42} fill={mix(SKY[at.night > 0.5 ? "night" : "day"][0], SKY[at.night > 0.5 ? "night" : "day"][1], 0.5)} stroke="#6b4a2b" strokeWidth={8} /><line x1={st.w * 0.75} y1={fl * 0.2} x2={st.w * 0.75} y2={fl * 0.62} stroke="#6b4a2b" strokeWidth={5} /><line x1={st.w * 0.62} y1={fl * 0.41} x2={st.w * 0.88} y2={fl * 0.41} stroke="#6b4a2b" strokeWidth={5} /></g> : null}
    {items.includes("shelf") ? <g><rect x={st.w * 0.06} y={fl * 0.3} width={st.w * 0.2} height={fl * 0.55} fill="#7c5a3a" stroke="#4b3621" strokeWidth={3} />{[0, 1, 2].map((i) => <g key={i}><rect x={st.w * 0.07} y={fl * (0.34 + i * 0.17)} width={st.w * 0.18} height={4} fill="#4b3621" />{Array.from({ length: 5 }, (_, j) => <rect key={j} x={st.w * (0.075 + j * 0.032)} y={fl * (0.34 + i * 0.17) - fl * 0.09} width={st.w * 0.026} height={fl * 0.09} fill={["#ef4444", "#3b82f6", "#22c55e", "#f59e0b", "#a855f7"][(i + j) % 5]} />)}</g>)}</g> : null}
    {items.includes("sofa") ? <g><rect x={st.w * 0.3} y={fl - st.h * 0.1} width={st.w * 0.34} height={st.h * 0.09} rx={14} fill="#be123c" /><rect x={st.w * 0.28} y={fl - st.h * 0.15} width={st.w * 0.38} height={st.h * 0.06} rx={14} fill="#9f1239" /><rect x={st.w * 0.27} y={fl - st.h * 0.1} width={st.w * 0.04} height={st.h * 0.1} rx={8} fill="#9f1239" /><rect x={st.w * 0.63} y={fl - st.h * 0.1} width={st.w * 0.04} height={st.h * 0.1} rx={8} fill="#9f1239" /></g> : null}
    {items.includes("table") ? <g><rect x={st.w * 0.7} y={fl + st.h * 0.02} width={st.w * 0.22} height={st.h * 0.014} fill="#6b4a2b" /><rect x={st.w * 0.71} y={fl + st.h * 0.034} width={st.w * 0.014} height={st.h * 0.09} fill="#6b4a2b" /><rect x={st.w * 0.9} y={fl + st.h * 0.034} width={st.w * 0.014} height={st.h * 0.09} fill="#6b4a2b" /></g> : null}
    {items.includes("bed") ? <g><rect x={st.w * 0.1} y={fl - st.h * 0.06} width={st.w * 0.42} height={st.h * 0.07} rx={8} fill="#93c5fd" /><rect x={st.w * 0.1} y={fl - st.h * 0.1} width={st.w * 0.08} height={st.h * 0.05} rx={8} fill="#f8fafc" /><rect x={st.w * 0.1} y={fl + st.h * 0.01} width={st.w * 0.42} height={st.h * 0.02} fill="#6b4a2b" /></g> : null}
    {items.includes("fan") ? <g transform={`translate(${st.w * 0.4},${fl * 0.1})`}><line x1={0} y1={-fl * 0.1} x2={0} y2={0} stroke="#475569" strokeWidth={5} /><g transform={`rotate(${t * 900})`}>{[0, 120, 240].map((a) => <ellipse key={a} cx={0} cy={-st.w * 0.07} rx={st.w * 0.014} ry={st.w * 0.07} fill="#475569" opacity={0.85} transform={`rotate(${a})`} />)}</g><circle r={st.w * 0.014} fill="#1e293b" /></g> : null}
    {items.includes("lamp") ? <g><rect x={st.w * 0.9} y={fl - st.h * 0.2} width={5} height={st.h * 0.2} fill="#475569" /><polygon points={`${st.w * 0.9 - 24},${fl - st.h * 0.2} ${st.w * 0.9 + 29},${fl - st.h * 0.2} ${st.w * 0.9 + 18},${fl - st.h * 0.26} ${st.w * 0.9 - 13},${fl - st.h * 0.26}`} fill="#fbbf24" />{at.night > 0.3 ? <ellipse cx={st.w * 0.9 + 2} cy={fl - st.h * 0.1} rx={st.w * 0.16} ry={st.h * 0.12} fill="#fde68a" opacity={0.2} /> : null}</g> : null}</g>);
};

export const WeatherLayer: React.FC<{ at: Atmos }> = ({ at }) => {
  const st = useStage(); const f = useCurrentFrame(); const t = f / FPS; const out: React.ReactNode[] = [];
  if (at.rain > 0.02) { const n = Math.round(160 * at.rain); for (let i = 0; i < n; i++) { const x = (R("r", i) * (st.w + 200) + t * 90) % (st.w + 200) - 100, y = ((R("ry", i) * st.h + t * (1200 + R("rs", i) * 500)) % (st.h + 100)) - 50; out.push(<line key={`r${i}`} x1={x} y1={y} x2={x - 10} y2={y + 38} stroke="#cfe3f5" strokeWidth={2} opacity={0.5 * at.rain} />); } out.push(<rect key="rt" width={st.w} height={st.h} fill={`rgba(40,60,80,${0.22 * at.rain})`} />); }
  if (at.snow > 0.02) { const n = Math.round(120 * at.snow); for (let i = 0; i < n; i++) { const x = (R("s", i) * st.w + Math.sin(t * 1.5 + i) * 26) % st.w, y = ((R("sy", i) * st.h + t * (60 + R("ss", i) * 80)) % (st.h + 20)) - 10; out.push(<circle key={`s${i}`} cx={x} cy={y} r={2 + R("sr", i) * 4} fill="#fff" opacity={0.85 * at.snow} />); } }
  if (at.fog > 0.02) { out.push(<rect key="fg" width={st.w} height={st.h} fill={`rgba(220,226,232,${0.5 * at.fog})`} />); for (let i = 0; i < 5; i++) out.push(<ellipse key={`fb${i}`} cx={((R("fx", i) * st.w + t * 14 * (1 + i * 0.3)) % (st.w * 1.4)) - st.w * 0.2} cy={st.h * (0.45 + i * 0.1)} rx={st.w * 0.5} ry={st.h * 0.05} fill="rgba(235,240,245,0.35)" style={{ filter: "blur(18px)" }} />); }
  if (at.night > 0.35) out.push(<rect key="nt" width={st.w} height={st.h} fill={`rgba(8,14,50,${0.38 * at.night})`} />);
  return <g pointerEvents="none">{out}</g>;
};

/** The complete world: picks the procedural set, applies day/night, season and weather transitions. */
export const WorldEnvironment: React.FC<{ env: EnvSpec; withSky?: boolean }> = ({ env, withSky = true }) => {
  const f = useCurrentFrame(); const { durationFrames } = useScene(); const st = useStage();
  const k = f / Math.max(1, durationFrames - 1); const at = atmosphere(env, k);
  const horizon = ["room", "space", "ocean"].includes(env.set) ? st.h * 0.5 : st.h * 0.58;
  let set: React.ReactNode;
  switch (env.set) {
    case "village": case "field": set = <VillageSet at={at} env={env} />; break;
    case "dhaka": set = <CitySet at={at} env={env} dhaka />; break;
    case "city": set = <CitySet at={at} env={env} dhaka={false} />; break;
    case "road": set = <RoadSet at={at} env={env} highway={false} />; break;
    case "highway": set = <RoadSet at={at} env={env} highway />; break;
    case "bridge": set = <BridgeSet at={at} env={env} />; break;
    case "mountain": set = <MountainSet at={at} />; break;
    case "forest": set = <ForestSet at={at} env={env} />; break;
    case "railway": set = <RailwaySet at={at} env={env} />; break;
    case "airport": set = <AirportSet at={at} env={env} />; break;
    case "historic": set = <HistoricSet at={at} env={env} />; break;
    case "ocean": set = <OceanSet at={at} />; break;
    case "space": set = <SpaceSet />; break;
    case "room": case "lab": set = <InteriorSet at={at} env={env} />; break;
    default: set = <rect width={st.w} height={st.h} fill={at.top} />;
  }
  const indoor = env.set === "room" || env.set === "lab" || env.set === "space" || env.set === "abstract";
  return (<g>{withSky && !indoor ? <Sky at={at} env={env} horizonY={horizon} /> : null}{set}{!indoor && env.set !== "ocean" && (env.crowd ?? 0) > 0 && env.set !== "dhaka" && env.set !== "city" && env.set !== "historic" ? <CrowdLayer n={Math.min(60, env.crowd ?? 0)} y={0.72} spread={[0, 1]} s={st.h * 0.075} /> : null}<WeatherLayer at={at} /></g>);
};

export const ENV_KEYWORDS: [RegExp, EnvSpec["set"]][] = [
  [/village|গ্রাম|পুকুর|ধানক্ষেত|মাঠ|নৌকা/i, "village"], [/dhaka|ঢাকা|রাজধানী/i, "dhaka"], [/city|শহর|বিল্ডিং|অফিস/i, "city"],
  [/bridge|সেতু|ব্রিজ/i, "bridge"], [/train|রেল|ট্রেন|স্টেশন/i, "railway"], [/plane|airport|বিমান|এয়ারপোর্ট/i, "airport"], [/forest|বন|জঙ্গল|সুন্দরবন/i, "forest"],
  [/mountain|পাহাড়|পর্বত/i, "mountain"], [/sea|ocean|সাগর|সমুদ্র|নদী/i, "ocean"], [/space|মহাকাশ|গ্রহ|নক্ষত্র/i, "space"], [/room|ঘর|বাসা|রান্নাঘর|স্কুল|ক্লাস/i, "room"],
  [/road|highway|রাস্তা|সড়ক|হাইওয়ে/i, "road"], [/fort|mosque|মসজিদ|দুর্গ|লালবাগ|ঐতিহাসিক|মিনার/i, "historic"],
];
