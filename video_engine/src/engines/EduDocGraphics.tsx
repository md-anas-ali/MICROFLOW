// Module 7: Educational & documentary graphics. Scientific diagrams, anatomy, mechanisms (+ exploded views), historical
// timelines, d3-geo + world-atlas maps (country/border drawing, GPS routes, satellite look), data charts, rough.js
// whiteboard sketching and an automatic visual-metaphor generator.
import React, { useMemo } from "react";
import { useCurrentFrame } from "remotion";
import { geoGraticule10, geoMercator, geoNaturalEarth1, geoPath, type GeoPermissibleObjects, geoCentroid } from "d3-geo";
import { arc as d3arc, line as d3line, pie as d3pie, curveMonotoneX } from "d3-shape";
import { scaleBand, scaleLinear } from "d3-scale";
import { feature } from "topojson-client";
import rough from "roughjs";
import type { Feature, FeatureCollection, Geometry } from "geojson";
import world110 from "world-atlas/countries-110m.json";
import world50 from "world-atlas/countries-50m.json";
import type { EduSpec, MapSpec } from "../types";
import { FPS } from "../types";
import { clamp, easeInOut, easeOut, lerp, mix, rgba, shade, smooth, TAU, useScene, useStage } from "../util";
import { DrawPath } from "./KinematicsAndMotion";
import { BN_FONT, measureText } from "./TypographyEngine";

const P = (c: string) => c;
const INK = "#f8fafc", LINE = "#38bdf8", WARM = "#fbbf24", RED = "#f87171", GREEN = "#4ade80";
const font = (family: string) => `"${family}", "${BN_FONT}", sans-serif`;
const Label: React.FC<{ x: number; y: number; text: string; px: number; at?: number; color?: string; anchor?: "middle" | "start" | "end" }> = ({ x, y, text, px, at = 0, color = INK, anchor = "middle" }) => {
  const f = useCurrentFrame(); const { fontFamily } = useScene(); const k = clamp((f / FPS - at) / 0.35); if (k <= 0) return null;
  const w = measureText(text, fontFamily, px, "700") + px * 0.9, bx = anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w : x;
  return <g opacity={k} transform={`translate(0,${(1 - k) * 8})`}><rect x={bx} y={y - px * 0.95} width={w} height={px * 1.35} rx={px * 0.4} fill="rgba(8,12,24,0.8)" stroke={rgba(LINE, 0.6)} strokeWidth={1.5} />
    <text x={bx + w / 2} y={y} textAnchor="middle" fontFamily={font(fontFamily)} fontWeight={700} fontSize={px} fill={color}>{text}</text></g>;
};

// ------------------------------------------------------------------ scientific diagrams
export const Diagram: React.FC<{ kind: NonNullable<EduSpec["diagram"]>; cx: number; cy: number; r: number; labels: string[] }> = ({ kind, cx, cy, r, labels }) => {
  const f = useCurrentFrame(); const t = f / FPS; const { fontFamily } = useScene(); void fontFamily; const lp = Math.max(14, r * 0.1);
  switch (kind) {
    case "atom": return (<g>{[0, 60, 120].map((a, i) => <ellipse key={i} cx={cx} cy={cy} rx={r} ry={r * 0.36} fill="none" stroke={rgba(LINE, 0.8)} strokeWidth={3} transform={`rotate(${a} ${cx} ${cy})`} />)}
      {[0, 60, 120].map((a, i) => { const ang = t * (2 + i * 0.6) + i * 2; const ex = Math.cos(ang) * r, ey = Math.sin(ang) * r * 0.36; const rot = (a * Math.PI) / 180; return <circle key={i} cx={cx + ex * Math.cos(rot) - ey * Math.sin(rot)} cy={cy + ex * Math.sin(rot) + ey * Math.cos(rot)} r={r * 0.07} fill={WARM} />; })}
      {Array.from({ length: 6 }, (_, i) => <circle key={i} cx={cx + Math.cos(i * 1.7) * r * 0.1} cy={cy + Math.sin(i * 1.7) * r * 0.1} r={r * 0.09} fill={i % 2 ? RED : "#94a3b8"} />)}
      {labels[0] ? <Label x={cx} y={cy + r * 0.75} text={labels[0]} px={lp} at={0.5} /> : null}</g>);
    case "cell": return (<g><ellipse cx={cx} cy={cy} rx={r} ry={r * 0.8} fill={rgba("#86efac", 0.25)} stroke={GREEN} strokeWidth={5} /><ellipse cx={cx} cy={cy} rx={r * 0.32} ry={r * 0.27} fill={rgba("#a78bfa", 0.8)} stroke="#6d28d9" strokeWidth={3} /><circle cx={cx} cy={cy} r={r * 0.1} fill="#4c1d95" />
      {Array.from({ length: 6 }, (_, i) => { const a = i * 1.05 + Math.sin(t + i) * 0.1; return <ellipse key={i} cx={cx + Math.cos(a) * r * 0.62} cy={cy + Math.sin(a) * r * 0.5} rx={r * 0.1} ry={r * 0.055} fill="#fb923c" transform={`rotate(${a * 57} ${cx + Math.cos(a) * r * 0.62} ${cy + Math.sin(a) * r * 0.5})`} />; })}
      {labels[0] ? <Label x={cx} y={cy - r * 0.9} text={labels[0]} px={lp} at={0.4} /> : null}{labels[1] ? <Label x={cx} y={cy + r * 0.25} text={labels[1]} px={lp} at={1} /> : null}</g>);
    case "water_cycle": { const sun = { x: cx - r * 0.7, y: cy - r * 0.7 };
      return (<g><circle cx={sun.x} cy={sun.y} r={r * 0.16} fill="#fde047" />{Array.from({ length: 10 }, (_, i) => <line key={i} x1={sun.x + Math.cos(i * 0.63) * r * 0.2} y1={sun.y + Math.sin(i * 0.63) * r * 0.2} x2={sun.x + Math.cos(i * 0.63) * r * 0.3} y2={sun.y + Math.sin(i * 0.63) * r * 0.3} stroke="#fde047" strokeWidth={4} />)}
        <path d={`M ${cx - r} ${cy + r * 0.45} L ${cx - r * 0.3} ${cy - r * 0.1} L ${cx + r * 0.1} ${cy + r * 0.3} L ${cx + r * 0.5} ${cy - r * 0.3} L ${cx + r} ${cy + r * 0.45} Z`} fill="#6b7280" /><rect x={cx - r} y={cy + r * 0.45} width={r * 2} height={r * 0.4} fill="#0ea5e9" />
        {Array.from({ length: 5 }, (_, i) => { const k = (t * 0.35 + i * 0.2) % 1; return <circle key={i} cx={cx + r * (0.3 + i * 0.05)} cy={lerp(cy + r * 0.45, cy - r * 0.6, k)} r={r * 0.03} fill="#bae6fd" opacity={1 - Math.abs(k - 0.5) * 1.2} />; })}
        <g fill="#e2e8f0"><ellipse cx={cx + r * 0.35} cy={cy - r * 0.7} rx={r * 0.3} ry={r * 0.12} /><ellipse cx={cx + r * 0.15} cy={cy - r * 0.65} rx={r * 0.2} ry={r * 0.1} /></g>
        {Array.from({ length: 8 }, (_, i) => { const k = (t * 0.9 + i * 0.125) % 1; return <line key={i} x1={cx + r * 0.2 + i * r * 0.04} y1={cy - r * 0.55 + k * r * 0.9} x2={cx + r * 0.2 + i * r * 0.04 - 4} y2={cy - r * 0.55 + k * r * 0.9 + 14} stroke="#7dd3fc" strokeWidth={3} />; })}
        {labels[0] ? <Label x={cx - r * 0.5} y={cy + r * 0.7} text={labels[0]} px={lp} at={0.5} /> : null}{labels[1] ? <Label x={cx + r * 0.4} y={cy - r * 0.9} text={labels[1]} px={lp} at={1.2} /> : null}</g>); }
    case "solar_system": return (<g><circle cx={cx} cy={cy} r={r * 0.16} fill="#fbbf24" style={{ filter: "drop-shadow(0 0 20px #f59e0b)" }} />
      {[0.32, 0.5, 0.7, 0.92].map((o, i) => { const a = t * (1.4 - i * 0.3) + i; return <g key={i}><ellipse cx={cx} cy={cy} rx={r * o} ry={r * o * 0.4} fill="none" stroke="rgba(148,163,184,0.5)" strokeWidth={2} /><circle cx={cx + Math.cos(a) * r * o} cy={cy + Math.sin(a) * r * o * 0.4} r={r * (0.04 + i * 0.012)} fill={["#9ca3af", "#fb923c", "#38bdf8", "#f87171"][i]} /></g>; })}{labels[0] ? <Label x={cx} y={cy + r * 0.6} text={labels[0]} px={lp} at={0.5} /> : null}</g>);
    case "circuit": return (<g><rect x={cx - r * 0.8} y={cy - r * 0.45} width={r * 1.6} height={r * 0.9} rx={12} fill="none" stroke="#94a3b8" strokeWidth={5} />
      <rect x={cx - r * 0.9} y={cy - r * 0.12} width={r * 0.2} height={r * 0.24} fill="#1e293b" stroke={WARM} strokeWidth={4} /><circle cx={cx + r * 0.2} cy={cy - r * 0.45} r={r * 0.14} fill={rgba("#fde047", 0.4 + 0.5 * Math.abs(Math.sin(t * 3)))} stroke={WARM} strokeWidth={4} />
      {Array.from({ length: 12 }, (_, i) => { const k = (t * 0.5 + i / 12) % 1, per = 2 * (r * 1.6 + r * 0.9); let d = k * per, px = cx - r * 0.8, py = cy - r * 0.45; if (d < r * 1.6) px += d; else if ((d -= r * 1.6) < r * 0.9) { px += r * 1.6; py += d; } else if ((d -= r * 0.9) < r * 1.6) { px += r * 1.6 - d; py += r * 0.9; } else { d -= r * 1.6; py += r * 0.9 - d; } return <circle key={i} cx={px} cy={py} r={5} fill={LINE} />; })}{labels[0] ? <Label x={cx} y={cy + r * 0.75} text={labels[0]} px={lp} at={0.5} /> : null}</g>);
    case "dna": return (<g>{Array.from({ length: 22 }, (_, i) => { const y = cy - r + (i / 21) * r * 2, ph = i * 0.5 + t * 2, x1 = cx + Math.sin(ph) * r * 0.4, x2 = cx - Math.sin(ph) * r * 0.4, depth = Math.cos(ph);
      return <g key={i}><line x1={x1} y1={y} x2={x2} y2={y} stroke={rgba("#e2e8f0", 0.5)} strokeWidth={3} /><circle cx={x1} cy={y} r={r * 0.045 * (1 + depth * 0.3)} fill={RED} /><circle cx={x2} cy={y} r={r * 0.045 * (1 - depth * 0.3)} fill={LINE} /></g>; })}{labels[0] ? <Label x={cx + r * 0.7} y={cy} text={labels[0]} px={lp} at={0.5} /> : null}</g>);
  }
};

// ------------------------------------------------------------------ anatomy
export const Anatomy: React.FC<{ kind: NonNullable<EduSpec["anatomy"]>; cx: number; cy: number; r: number; labels: string[] }> = ({ kind, cx, cy, r, labels }) => {
  const f = useCurrentFrame(); const t = f / FPS; const lp = Math.max(14, r * 0.1);
  switch (kind) {
    case "heart": { const beat = 1 + 0.09 * Math.pow(Math.max(0, Math.sin(t * 7.5)), 3);
      return (<g><g transform={`translate(${cx},${cy}) scale(${beat * r / 100}) translate(-50,-55)`}><path d="M50 95 C 10 65 0 40 10 22 C 20 5 42 8 50 26 C 58 8 80 5 90 22 C 100 40 90 65 50 95 Z" fill="#dc2626" stroke="#7f1d1d" strokeWidth={3} /><path d="M50 26 C 50 12 62 0 72 0 M42 28 C 40 12 28 2 20 4" stroke="#b91c1c" strokeWidth={9} fill="none" strokeLinecap="round" /><path d="M30 38 Q 38 30 46 40" stroke="#fca5a5" strokeWidth={4} fill="none" /></g>
        <path d={`M ${cx - r * 0.9} ${cy + r * 0.75} L ${cx - r * 0.4} ${cy + r * 0.75} L ${cx - r * 0.3} ${cy + r * 0.55 - Math.max(0, Math.sin(t * 7.5)) * r * 0.5} L ${cx - r * 0.2} ${cy + r * 0.85} L ${cx - r * 0.1} ${cy + r * 0.75} L ${cx + r * 0.9} ${cy + r * 0.75}`} stroke={GREEN} strokeWidth={4} fill="none" />{labels[0] ? <Label x={cx} y={cy - r * 0.85} text={labels[0]} px={lp} at={0.5} /> : null}</g>); }
    case "lungs": { const br = 1 + 0.07 * Math.sin(t * 2.2);
      return (<g><rect x={cx - r * 0.04} y={cy - r * 0.9} width={r * 0.08} height={r * 0.6} fill="#fda4af" /><path d={`M ${cx} ${cy - r * 0.3} L ${cx - r * 0.25} ${cy - r * 0.1} M ${cx} ${cy - r * 0.3} L ${cx + r * 0.25} ${cy - r * 0.1}`} stroke="#fda4af" strokeWidth={r * 0.07} strokeLinecap="round" />
        {[-1, 1].map((s) => <path key={s} d={`M ${cx + s * r * 0.1} ${cy - r * 0.25} C ${cx + s * r * 0.9 * br} ${cy - r * 0.4} ${cx + s * r * 0.95 * br} ${cy + r * 0.8} ${cx + s * r * 0.4} ${cy + r * 0.8} C ${cx + s * r * 0.15} ${cy + r * 0.7} ${cx + s * r * 0.1} ${cy + r * 0.2} ${cx + s * r * 0.1} ${cy - r * 0.25} Z`} fill="#f9a8d4" stroke="#be185d" strokeWidth={4} />)}{labels[0] ? <Label x={cx} y={cy + r * 1.0} text={labels[0]} px={lp} at={0.5} /> : null}</g>); }
    case "brain": return (<g><path d={`M ${cx - r * 0.8} ${cy} C ${cx - r * 0.9} ${cy - r * 0.7} ${cx - r * 0.1} ${cy - r * 0.9} ${cx} ${cy - r * 0.6} C ${cx + r * 0.1} ${cy - r * 0.9} ${cx + r * 0.9} ${cy - r * 0.7} ${cx + r * 0.8} ${cy} C ${cx + r * 0.9} ${cy + r * 0.5} ${cx + r * 0.3} ${cy + r * 0.6} ${cx} ${cy + r * 0.45} C ${cx - r * 0.3} ${cy + r * 0.6} ${cx - r * 0.9} ${cy + r * 0.5} ${cx - r * 0.8} ${cy} Z`} fill="#f9a8d4" stroke="#be185d" strokeWidth={5} />
      {Array.from({ length: 7 }, (_, i) => <path key={i} d={`M ${cx - r * 0.6 + i * r * 0.2} ${cy - r * 0.4} q ${r * 0.12} ${r * 0.2} 0 ${r * 0.4}`} stroke="#be185d" strokeWidth={3} fill="none" />)}
      {Array.from({ length: 8 }, (_, i) => <circle key={i} cx={cx + Math.cos(i * 0.8) * r * 0.5} cy={cy + Math.sin(i * 1.3) * r * 0.3} r={r * 0.04} fill="#fde047" opacity={0.3 + 0.7 * Math.abs(Math.sin(t * 3 + i))} />)}{labels[0] ? <Label x={cx} y={cy + r * 0.95} text={labels[0]} px={lp} at={0.5} /> : null}</g>);
    case "skeleton": return (<g stroke="#e2e8f0" strokeWidth={r * 0.06} strokeLinecap="round" fill="none"><circle cx={cx} cy={cy - r * 0.8} r={r * 0.2} fill="#e2e8f0" /><line x1={cx} y1={cy - r * 0.6} x2={cx} y2={cy + r * 0.2} />{[-0.45, -0.3, -0.15, 0].map((o, i) => <path key={i} d={`M ${cx - r * 0.32} ${cy + r * o} Q ${cx} ${cy + r * (o + 0.12)} ${cx + r * 0.32} ${cy + r * o}`} strokeWidth={r * 0.035} />)}
      <path d={`M ${cx - r * 0.3} ${cy - r * 0.55} L ${cx - r * 0.65} ${cy + r * 0.05 + Math.sin(t * 2) * r * 0.05}`} /><path d={`M ${cx + r * 0.3} ${cy - r * 0.55} L ${cx + r * 0.65} ${cy + r * 0.05 - Math.sin(t * 2) * r * 0.05}`} /><path d={`M ${cx - r * 0.2} ${cy + r * 0.2} L ${cx - r * 0.3} ${cy + r * 0.95} M ${cx + r * 0.2} ${cy + r * 0.2} L ${cx + r * 0.3} ${cy + r * 0.95}`} /></g>);
    case "eye": { const open = 1 - Math.max(0, Math.sin(t * 1.3 + 1)) ** 40 * 0.9;
      return (<g><path d={`M ${cx - r} ${cy} Q ${cx} ${cy - r * 0.65 * open} ${cx + r} ${cy} Q ${cx} ${cy + r * 0.65 * open} ${cx - r} ${cy} Z`} fill="#fff" stroke="#0f172a" strokeWidth={5} /><circle cx={cx + Math.sin(t) * r * 0.1} cy={cy} r={r * 0.32 * open} fill="#0ea5e9" stroke="#0c4a6e" strokeWidth={4} /><circle cx={cx + Math.sin(t) * r * 0.1} cy={cy} r={r * 0.15 * open * (1 + 0.2 * Math.sin(t * 2))} fill="#020617" /></g>); }
    case "digestive": return (<g><path d={`M ${cx - r * 0.2} ${cy - r * 0.9} L ${cx - r * 0.2} ${cy - r * 0.35} Q ${cx - r * 0.7} ${cy - r * 0.1} ${cx - r * 0.3} ${cy + r * 0.2} Q ${cx + r * 0.1} ${cy + r * 0.1} ${cx + r * 0.6} ${cy + r * 0.1} Q ${cx + r * 0.8} ${cy + r * 0.5} ${cx + r * 0.3} ${cy + r * 0.55} Q ${cx - r * 0.4} ${cy + r * 0.45} ${cx - r * 0.4} ${cy + r * 0.8}`} stroke="#fb923c" strokeWidth={r * 0.11} fill="none" strokeLinecap="round" />
      {Array.from({ length: 4 }, (_, i) => { const k = (t * 0.25 + i * 0.25) % 1; return <circle key={i} cx={cx - r * 0.2 + k * r * 0.1} cy={cy - r * 0.9 + k * r * 1.7} r={r * 0.05} fill="#fde047" />; })}{labels[0] ? <Label x={cx + r * 0.7} y={cy - r * 0.5} text={labels[0]} px={lp} at={0.5} /> : null}</g>);
  }
};

// ------------------------------------------------------------------ mechanisms + exploded view
export const Mechanism: React.FC<{ kind: NonNullable<EduSpec["mechanism"]>; cx: number; cy: number; r: number; exploded: boolean; labels: string[] }> = ({ kind, cx, cy, r, exploded, labels }) => {
  const f = useCurrentFrame(); const t = f / FPS; const { durationFrames } = useScene(); const ex = exploded ? easeInOut(clamp(f / (durationFrames * 0.6))) : 0; const lp = Math.max(14, r * 0.1);
  const gear = (gx: number, gy: number, gr: number, teeth: number, ang: number, col: string) => { const pts: string[] = []; for (let i = 0; i < teeth * 4; i++) { const a = (i / (teeth * 4)) * TAU + ang, rr = i % 4 < 2 ? gr : gr * 0.82; pts.push(`${gx + Math.cos(a) * rr},${gy + Math.sin(a) * rr}`); }
    return <g><polygon points={pts.join(" ")} fill={col} stroke={shade(col, -0.4)} strokeWidth={3} /><circle cx={gx} cy={gy} r={gr * 0.35} fill="#0f172a" stroke={shade(col, 0.3)} strokeWidth={3} /></g>; };
  switch (kind) {
    case "gears": { const a = t * 1.3; return (<g>{gear(cx - r * 0.45 - ex * r * 0.5, cy, r * 0.5, 12, a, "#38bdf8")}{gear(cx + r * 0.45 + ex * r * 0.4, cy - ex * r * 0.1, r * 0.4, 10, -a * 1.2 + 0.26, "#fb923c")}{gear(cx + ex * r * 0.1, cy + r * 0.72 + ex * r * 0.5, r * 0.3, 8, a * 1.5, "#a3e635")}{labels[0] ? <Label x={cx} y={cy - r * 0.85} text={labels[0]} px={lp} at={0.5} /> : null}</g>); }
    case "piston": { const a = t * 5, crankX = cx, crankY = cy + r * 0.7 + ex * r * 0.4, cr = r * 0.22, px = crankX + Math.cos(a) * cr, py = crankY + Math.sin(a) * cr, rod = r * 0.8, topY = py - Math.sqrt(Math.max(0, rod * rod - (px - cx) ** 2)) - ex * r * 0.3;
      return (<g><rect x={cx - r * 0.25} y={cy - r * 0.9 - ex * r * 0.4} width={r * 0.5} height={r * 1.0} fill="none" stroke="#94a3b8" strokeWidth={6} /><rect x={cx - r * 0.23} y={topY - r * 0.12} width={r * 0.46} height={r * 0.2} fill="#cbd5e1" stroke="#64748b" strokeWidth={3} /><line x1={cx} y1={topY} x2={px} y2={py} stroke="#e2e8f0" strokeWidth={r * 0.06} strokeLinecap="round" /><circle cx={crankX} cy={crankY} r={cr} fill="none" stroke="#fb923c" strokeWidth={5} /><circle cx={px} cy={py} r={r * 0.04} fill="#fb923c" />
        {topY < cy - r * 0.55 - ex * r * 0.4 ? <circle cx={cx} cy={cy - r * 0.75 - ex * r * 0.4} r={r * 0.1} fill="#fde047" opacity={0.8} /> : null}{labels[0] ? <Label x={cx + r * 0.7} y={cy - r * 0.3} text={labels[0]} px={lp} at={0.5} /> : null}</g>); }
    case "pulley": { const a = Math.sin(t * 1.3) * 1.6; return (<g><circle cx={cx} cy={cy - r * 0.6 - ex * r * 0.3} r={r * 0.28} fill="#94a3b8" stroke="#475569" strokeWidth={5} /><line x1={cx - r * 0.28} y1={cy - r * 0.6 - ex * r * 0.3} x2={cx - r * 0.28} y2={cy + r * 0.3 + a * r * 0.2} stroke="#fbbf24" strokeWidth={4} /><line x1={cx + r * 0.28} y1={cy - r * 0.6 - ex * r * 0.3} x2={cx + r * 0.28} y2={cy + r * 0.3 - a * r * 0.2} stroke="#fbbf24" strokeWidth={4} /><rect x={cx - r * 0.45} y={cy + r * 0.3 + a * r * 0.2} width={r * 0.34} height={r * 0.3} fill="#ef4444" /><rect x={cx + r * 0.11} y={cy + r * 0.3 - a * r * 0.2} width={r * 0.34} height={r * 0.2} fill="#22c55e" />{labels[0] ? <Label x={cx} y={cy + r * 0.95} text={labels[0]} px={lp} at={0.5} /> : null}</g>); }
    case "lever": { const a = Math.sin(t * 1.2) * 14; return (<g><polygon points={`${cx - r * 0.12},${cy + r * 0.7} ${cx + r * 0.12},${cy + r * 0.7} ${cx},${cy + r * 0.3}`} fill="#94a3b8" /><g transform={`rotate(${a} ${cx} ${cy + r * 0.3})`}><rect x={cx - r} y={cy + r * 0.25} width={r * 2} height={r * 0.1} fill="#fbbf24" stroke="#b45309" strokeWidth={3} /><rect x={cx - r * 0.95} y={cy - r * 0.05} width={r * 0.3} height={r * 0.3} fill="#ef4444" /><circle cx={cx + r * 0.85} cy={cy + r * 0.12} r={r * 0.12} fill="#22c55e" /></g>{labels[0] ? <Label x={cx} y={cy + r * 0.95} text={labels[0]} px={lp} at={0.5} /> : null}</g>); }
    case "turbine": return (<g><polygon points={`${cx - r * 0.05},${cy} ${cx + r * 0.05},${cy} ${cx + r * 0.1},${cy + r} ${cx - r * 0.1},${cy + r}`} fill="#e2e8f0" stroke="#94a3b8" strokeWidth={3} /><g transform={`translate(${cx},${cy - ex * r * 0.2}) rotate(${t * 140})`}>{[0, 120, 240].map((a) => <path key={a} d={`M 0 0 Q ${r * 0.1} ${-r * 0.5} 0 ${-r * 0.95} Q ${-r * 0.08} ${-r * 0.5} 0 0`} fill="#f8fafc" stroke="#94a3b8" strokeWidth={3} transform={`rotate(${a}) translate(${ex * 0}, ${-ex * r * 0.1})`} />)}<circle r={r * 0.08} fill="#38bdf8" /></g>{labels[0] ? <Label x={cx} y={cy + r * 1.1} text={labels[0]} px={lp} at={0.5} /> : null}</g>);
  }
};

// ------------------------------------------------------------------ timeline
export const Timeline: React.FC<{ items: NonNullable<EduSpec["timeline"]>; box: { x: number; y: number; w: number; h: number }; vertical: boolean }> = ({ items, box, vertical }) => {
  const f = useCurrentFrame(); const t = f / FPS; const { fontFamily, durationFrames } = useScene(); const dur = durationFrames / FPS; const n = items.length; if (!n) return null;
  const x0 = vertical ? box.x + box.w * 0.22 : box.x, y0 = vertical ? box.y : box.y + box.h / 2, x1 = vertical ? x0 : box.x + box.w, y1 = vertical ? box.y + box.h : y0;
  const prog = easeOut(clamp(t / (dur * 0.7))); const px = Math.max(16, Math.min(box.w, box.h) * (vertical ? 0.085 : 0.12));
  return (<g><line x1={x0} y1={y0} x2={lerp(x0, x1, prog)} y2={lerp(y0, y1, prog)} stroke={LINE} strokeWidth={8} strokeLinecap="round" />
    {items.map((it, i) => { const k = (i + 0.5) / n, x = lerp(x0, x1, k), y = lerp(y0, y1, k), shown = prog >= k - 0.02, pop = clamp((prog - k + 0.06) / 0.1);
      const up = i % 2 === 0; return shown ? (<g key={i} opacity={pop}><circle cx={x} cy={y} r={px * 0.45 * pop} fill={WARM} stroke="#fff" strokeWidth={4} />
        {vertical ? <g><text x={x + px} y={y - px * 0.05} fontFamily={font(fontFamily)} fontWeight={900} fontSize={px * 1.0} fill={WARM}>{it.year}</text><text x={x + px} y={y + px * 0.95} fontFamily={font(fontFamily)} fontWeight={600} fontSize={px * 0.8} fill={INK}>{it.label}</text></g>
          : <g><text x={x} y={y + (up ? -px * 1.5 : px * 1.9)} textAnchor="middle" fontFamily={font(fontFamily)} fontWeight={900} fontSize={px * 0.9} fill={WARM}>{it.year}</text><text x={x} y={y + (up ? -px * 0.55 : px * 2.8)} textAnchor="middle" fontFamily={font(fontFamily)} fontWeight={600} fontSize={px * 0.65} fill={INK}>{it.label}</text></g>}</g>) : null; })}</g>);
};

// ------------------------------------------------------------------ maps (d3-geo + world-atlas)
type Feat = Feature<Geometry, { name?: string }>;
const countries = (src: typeof world110): Feat[] => (feature(src, src.objects.countries as never) as unknown as FeatureCollection<Geometry, { name?: string }>).features as Feat[];
let c110: Feat[] | null = null, c50: Feat[] | null = null;
const NEIGHBOURS = new Set(["356", "050", "104", "524", "064", "156", "144", "462"]);
export const MapView: React.FC<{ spec: MapSpec; box: { x: number; y: number; w: number; h: number } }> = ({ spec, box }) => {
  const f = useCurrentFrame(); const t = f / FPS; const { fontFamily, durationFrames } = useScene(); const dur = durationFrames / FPS;
  const bd = spec.region === "bangladesh";
  const model = useMemo(() => {
    c110 = c110 ?? countries(world110); c50 = c50 ?? countries(world50);
    const feats = bd ? c50.filter((c) => NEIGHBOURS.has(String(c.id))) : c110;
    const focus = bd ? (feats.find((c) => String(c.id) === "050") as Feat) : null;
    const proj = bd ? geoMercator().fitExtent([[box.x + box.w * 0.08, box.y + box.h * 0.08], [box.x + box.w * 0.92, box.y + box.h * 0.92]], focus as GeoPermissibleObjects) : geoNaturalEarth1().fitExtent([[box.x, box.y + box.h * 0.1], [box.x + box.w, box.y + box.h * 0.9]], { type: "Sphere" });
    if (bd) {   // v106: rescaling after fitExtent shifts the map off-stage; re-centre the country in the box
      proj.scale(proj.scale() * 0.78);
      const c = proj(geoCentroid(focus as GeoPermissibleObjects)); const tr = proj.translate();
      if (c) proj.translate([tr[0] + (box.x + box.w / 2 - c[0]), tr[1] + (box.y + box.h / 2 - c[1])]);
    }
    const path = geoPath(proj);
    return { feats, proj, path, d: feats.map((c) => ({ id: String(c.id), name: c.properties?.name ?? "", d: path(c as GeoPermissibleObjects) ?? "" })), grat: path(geoGraticule10()) ?? "", sphere: path({ type: "Sphere" } as GeoPermissibleObjects) ?? "" };
  }, [bd, box.x, box.y, box.w, box.h]);
  const draw = easeOut(clamp(t / Math.max(1.2, dur * 0.35)));
  const sat = !!spec.satellite; const hl = new Set((spec.highlight ?? (bd ? ["Bangladesh"] : [])).map((s) => s.toLowerCase()));
  const route = spec.route; let rd = "", pts: [number, number][] = [];
  if (route) { const a = model.proj(route.from), b = model.proj(route.to); if (a && b) { const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2 - Math.hypot(b[0] - a[0], b[1] - a[1]) * (route.vehicle === "plane" ? 0.28 : 0.12); rd = `M ${a[0]} ${a[1]} Q ${mx} ${my} ${b[0]} ${b[1]}`; pts = [a, b]; } }
  const rs = (route ? easeInOut(clamp((t - 0.6) / Math.max(1, dur * 0.7))) : 0);
  const veh = route?.vehicle ?? "car";
  const gid = `sat${spec.region}`;
  return (
    <g>
      <clipPath id={`mapclip-${gid}`}><rect x={box.x} y={box.y} width={box.w} height={box.h} rx={24} /></clipPath>
      <g clipPath={`url(#mapclip-${gid})`}>
        <rect x={box.x} y={box.y} width={box.w} height={box.h} fill={sat ? "#06121f" : "#0b2a4a"} />
        {sat ? <defs><filter id={`terrain-${gid}`}><feTurbulence type="fractalNoise" baseFrequency="0.012 0.02" numOctaves="5" seed="7" /><feColorMatrix values="0 0 0 0 0.18  0 0 0 0 0.3  0 0 0 0 0.14  0 0 0 0.9 0" /><feComposite in2="SourceGraphic" operator="in" /></filter></defs> : null}
        <path d={model.grat} fill="none" stroke={rgba("#7dd3fc", sat ? 0.18 : 0.25)} strokeWidth={1} />
        {model.d.map((c) => { const isHl = hl.has(c.name.toLowerCase()); return (<g key={c.id}>
          <path d={c.d} fill={isHl ? (sat ? "#1d6b3a" : "#16a34a") : sat ? "#2b3d28" : "#1e3a5f"} fillOpacity={clamp(draw * 2 - 0.4)} />
          {sat ? <path d={c.d} filter={`url(#terrain-${gid})`} fill="#2f4a2a" opacity={clamp(draw * 2 - 0.4) * 0.9} /> : null}
          <path d={c.d} pathLength={1} fill="none" stroke={isHl ? WARM : "#7dd3fc"} strokeWidth={isHl ? 3.5 : 1.3} strokeDasharray={1} strokeDashoffset={1 - draw} strokeLinejoin="round" /></g>); })}
        {sat ? <g opacity={0.35}>{Array.from({ length: 40 }, (_, i) => <line key={i} x1={box.x} x2={box.x + box.w} y1={box.y + (i / 40) * box.h + (t * 20) % (box.h / 40)} y2={box.y + (i / 40) * box.h + (t * 20) % (box.h / 40)} stroke="#000" strokeWidth={1} />)}</g> : null}
        {rd ? (<g><DrawPath d={rd} start={0.6 * FPS} end={(0.6 + Math.max(1, dur * 0.7)) * FPS} stroke={RED} strokeWidth={Math.max(4, box.w * 0.006)} />
          {pts.map((p, i) => <g key={i}><circle cx={p[0]} cy={p[1]} r={box.w * 0.012} fill="#fff" stroke={RED} strokeWidth={4} /><circle cx={p[0]} cy={p[1]} r={box.w * 0.012 + (t * 14) % (box.w * 0.03)} fill="none" stroke={rgba(RED, 0.5)} strokeWidth={2} /></g>)}
          {rs > 0 && rs < 1 ? <VehicleDot d={rd} k={rs} kind={veh} s={box.w * 0.035} /> : null}</g>) : null}
        {(spec.pins ?? []).map((pin, i) => { const p = model.proj([pin.lon, pin.lat]); if (!p) return null; const k = clamp((t - 0.8 - i * 0.3) / 0.3); return k > 0 ? <g key={i} opacity={k}><circle cx={p[0]} cy={p[1]} r={7} fill={RED} stroke="#fff" strokeWidth={2} /><Label x={p[0]} y={p[1] - 18} text={pin.label} px={Math.max(16, box.w * 0.032)} at={0.8 + i * 0.3} /></g> : null; })}
        {spec.label ? <Label x={box.x + box.w / 2} y={box.y + box.h * 0.95} text={spec.label} px={Math.max(18, box.w * 0.04)} at={0.3} color={WARM} /> : null}
      </g>
      <rect x={box.x} y={box.y} width={box.w} height={box.h} rx={24} fill="none" stroke={rgba("#7dd3fc", 0.5)} strokeWidth={3} />
      {sat ? <text x={box.x + 18} y={box.y + 30} fontFamily="monospace" fontSize={16} fill="#86efac">{`SAT-VIEW  ${(t * 24).toFixed(0).padStart(3, "0")}`}</text> : null}
      <text x={-9999} y={-9999} fontFamily={fontFamily}> </text>
    </g>
  );
};
const VehicleDot: React.FC<{ d: string; k: number; kind: "bus" | "plane" | "train" | "car"; s: number }> = ({ d, k, kind, s }) => {
  const ref = React.useRef<SVGPathElement>(null); const [pt, setPt] = React.useState<{ x: number; y: number; a: number } | null>(null);
  React.useLayoutEffect(() => { const p = ref.current; if (!p) return; const L = p.getTotalLength(), a = p.getPointAtLength(L * k), b = p.getPointAtLength(Math.min(L, L * k + 2)); setPt({ x: a.x, y: a.y, a: (Math.atan2(b.y - a.y, b.x - a.x) * 180) / Math.PI }); }, [d, k]);
  return (<g><path ref={ref} d={d} fill="none" stroke="none" />{pt ? <g transform={`translate(${pt.x},${pt.y}) rotate(${kind === "plane" ? pt.a : 0})`}>
    {kind === "plane" ? <path d={`M ${s * 0.6} 0 L ${-s * 0.4} ${-s * 0.35} L ${-s * 0.2} 0 L ${-s * 0.4} ${s * 0.35} Z`} fill="#fff" stroke="#0f172a" strokeWidth={2} />
      : <g><rect x={-s * 0.5} y={-s * 0.3} width={s} height={s * 0.45} rx={s * 0.1} fill={kind === "train" ? "#2563eb" : kind === "bus" ? "#facc15" : "#ef4444"} stroke="#0f172a" strokeWidth={2} /><circle cx={-s * 0.28} cy={s * 0.18} r={s * 0.1} fill="#111" /><circle cx={s * 0.28} cy={s * 0.18} r={s * 0.1} fill="#111" /></g>}</g> : null}</g>);
};

// ------------------------------------------------------------------ charts (d3-scale / d3-shape)
export const Chart: React.FC<{ spec: NonNullable<EduSpec["chart"]>; box: { x: number; y: number; w: number; h: number } }> = ({ spec, box }) => {
  const f = useCurrentFrame(); const t = f / FPS; const { fontFamily } = useScene(); const n = spec.values.length; if (!n) return null;
  const pal = ["#38bdf8", "#fbbf24", "#4ade80", "#f87171", "#a78bfa", "#fb923c", "#2dd4bf"]; const px = Math.max(14, Math.min(box.w / (n + 1) * 0.5, box.h * 0.08));
  const grow = (i: number) => easeOut(clamp((t - 0.3 - i * 0.12) / 0.7));
  if (spec.type === "pie") {
    const r = Math.min(box.w, box.h) * 0.4, cx = box.x + box.w / 2, cy = box.y + box.h / 2; const arcs = d3pie().sort(null)(spec.values); const gen = d3arc<{ startAngle: number; endAngle: number }>().innerRadius(r * 0.45).outerRadius(r);
    const tot = spec.values.reduce((a, b) => a + b, 0) || 1; const sweep = easeOut(clamp(t / 1.4));
    return <g transform={`translate(${cx},${cy})`}>{arcs.map((a, i) => { const end = lerp(a.startAngle, a.endAngle, sweep); const d = gen({ startAngle: a.startAngle * sweep, endAngle: end * 1 }) ?? ""; const mid = (a.startAngle + a.endAngle) / 2 * sweep;
      return <g key={i}><path d={gen({ startAngle: a.startAngle * sweep, endAngle: a.endAngle * sweep }) ?? d} fill={pal[i % pal.length]} stroke="#0f172a" strokeWidth={3} />{sweep > 0.9 ? <text x={Math.sin(mid) * r * 1.2} y={-Math.cos(mid) * r * 1.2} textAnchor="middle" fontFamily={font(fontFamily)} fontWeight={700} fontSize={px} fill={INK}>{spec.labels[i]} {Math.round((spec.values[i] / tot) * 100)}%</text> : null}</g>; })}</g>;
  }
  const m = { l: box.w * 0.1, r: box.w * 0.04, t: box.h * 0.08, b: box.h * 0.2 };
  const xb = scaleBand<number>().domain(spec.values.map((_, i) => i)).range([box.x + m.l, box.x + box.w - m.r]).padding(0.25);
  const maxV = Math.max(...spec.values) * 1.1 || 1, y = scaleLinear().domain([0, maxV]).range([box.y + box.h - m.b, box.y + m.t]);
  return (<g>
    {y.ticks(4).map((tk) => <g key={tk}><line x1={box.x + m.l} x2={box.x + box.w - m.r} y1={y(tk)} y2={y(tk)} stroke="rgba(148,163,184,0.3)" strokeWidth={1.5} /><text x={box.x + m.l - 8} y={y(tk) + px * 0.3} textAnchor="end" fontFamily={font(fontFamily)} fontSize={px * 0.7} fill="#94a3b8">{tk}</text></g>)}
    {spec.type === "bar" ? spec.values.map((v, i) => { const h = (y(0) - y(v)) * grow(i); return <g key={i}><rect x={xb(i)} y={y(0) - h} width={xb.bandwidth()} height={h} rx={8} fill={pal[i % pal.length]} /><text x={(xb(i) ?? 0) + xb.bandwidth() / 2} y={y(0) - h - 8} textAnchor="middle" fontFamily={font(fontFamily)} fontWeight={800} fontSize={px * 0.85} fill={INK} opacity={grow(i)}>{v}{spec.unit ?? ""}</text></g>; })
      : (() => { const ln = d3line<number>().x((_, i) => (xb(i) ?? 0) + xb.bandwidth() / 2).y((v) => y(v)).curve(curveMonotoneX); const d = ln(spec.values) ?? ""; return <g><path d={d} pathLength={1} fill="none" stroke={LINE} strokeWidth={7} strokeLinecap="round" strokeDasharray={1} strokeDashoffset={1 - easeOut(clamp(t / 1.6))} />{spec.values.map((v, i) => <circle key={i} cx={(xb(i) ?? 0) + xb.bandwidth() / 2} cy={y(v)} r={9 * grow(i)} fill={WARM} stroke="#fff" strokeWidth={3} />)}</g>; })()}
    {spec.labels.map((l, i) => <text key={i} x={(xb(i) ?? 0) + xb.bandwidth() / 2} y={box.y + box.h - m.b + px * 1.2} textAnchor="middle" fontFamily={font(fontFamily)} fontWeight={700} fontSize={px * 0.8} fill={INK}>{l}</text>)}</g>);
};

// ------------------------------------------------------------------ automatic visual metaphor / symbolic object generator
const META: [RegExp, string][] = [
  [/time|সময়|ঘড়ি|দেরি|বছর/i, "hourglass"], [/grow|বৃদ্ধি|বাড়|উন্নতি|বিকাশ/i, "plant"], [/money|টাকা|দাম|খরচ|আয়|অর্থ|ব্যবসা/i, "coins"], [/idea|ধারণা|আইডিয়া|চিন্তা|আবিষ্কার/i, "bulb"],
  [/danger|বিপদ|ঝুঁকি|সতর্ক|ভয়/i, "warning"], [/speed|গতি|দ্রুত|জোরে/i, "rocket"], [/secur|নিরাপ|সুরক্ষা|চুরি|হ্যাক/i, "shield"], [/network|সংযোগ|ইন্টারনেট|যোগাযোগ/i, "network"],
  [/know|জ্ঞান|শিক্ষা|বই|পড়/i, "book"], [/health|স্বাস্থ্য|রোগ|ভালোবাসা|প্রাণ/i, "heart"], [/energy|বিদ্যুৎ|শক্তি|ব্যাটারি/i, "bolt"], [/water|পানি|বৃষ্টি|নদী/i, "drop"],
  [/phone|ফোন|মোবাইল|নোটিফিকেশন|স্ক্রিন|রিল/i, "phone"], [/brain|মস্তিষ্ক|মগজ|ডোপামিন|স্নায়ু/i, "brain"], [/people|লোক|মানুষ|বন্ধু|সবাই|সমাজ|ভিড়/i, "people"], [/chat|পরামর্শ|মতামত|উপদেশ|আলোচনা/i, "chat"],
  [/sleep|ঘুম|রাত|বিশ্রাম/i, "moon"], [/decid|সিদ্ধান্ত|পথ|রাস্তা|বেছে/i, "signpost"], [/ভুল|ব্যর্থ|নষ্ট/i, "cross"], [/সঠিক|সমাধান|করণীয়|সফল/i, "check"],
  [/goal|লক্ষ্য|সাফল্য|জয়/i, "target"], [/why|কেন|প্রশ্ন|রহস্য|রহস্যময়/i, "question"], [/compare|তুলনা|ভারসাম্য|বিচার/i, "scale"],
];
export function metaphorFor(text: string): string { for (const [re, k] of META) if (re.test(text)) return k; return "star"; }
export const Metaphor: React.FC<{ keyword: string; cx: number; cy: number; r: number; at?: number }> = ({ keyword, cx, cy, r, at = 0.2 }) => {
  const f = useCurrentFrame(); const t = f / FPS; const k = easeOut(clamp((t - at) / 0.6)); const kind = META.some(([, n]) => n === keyword) ? keyword : metaphorFor(keyword); const bob = Math.sin(t * 2.2) * r * 0.03;
  const body = (() => { switch (kind) {
    case "hourglass": { const fill = (t * 0.25) % 1; return <g><path d={`M ${-r * 0.5} ${-r} L ${r * 0.5} ${-r} L ${r * 0.05} 0 L ${r * 0.5} ${r} L ${-r * 0.5} ${r} L ${-r * 0.05} 0 Z`} fill="rgba(186,230,253,0.25)" stroke="#e2e8f0" strokeWidth={6} /><polygon points={`${-r * 0.4 * (1 - fill)},${-r * 0.85 + r * 0.8 * fill} ${r * 0.4 * (1 - fill)},${-r * 0.85 + r * 0.8 * fill} 0,${-r * 0.05}`} fill="#fbbf24" /><polygon points={`${-r * 0.4 * fill},${r * 0.9} ${r * 0.4 * fill},${r * 0.9} 0,${r * 0.9 - r * 0.8 * fill}`} fill="#fbbf24" /><line x1={0} y1={0} x2={0} y2={r * 0.8} stroke="#fbbf24" strokeWidth={3} /></g>; }
    case "plant": return <g><rect x={-r * 0.45} y={r * 0.5} width={r * 0.9} height={r * 0.5} rx={10} fill="#b45309" /><path d={`M 0 ${r * 0.5} Q ${r * 0.1} ${-r * 0.2 * k} 0 ${-r * 0.6 * k}`} stroke="#16a34a" strokeWidth={r * 0.09} fill="none" strokeLinecap="round" />{[-1, 1].map((s) => <path key={s} d={`M 0 ${-r * 0.1} Q ${s * r * 0.5} ${-r * 0.55} ${s * r * 0.7} ${-r * 0.1}  Q ${s * r * 0.3} ${r * 0.05} 0 ${-r * 0.1}`} fill="#4ade80" stroke="#15803d" strokeWidth={3} transform={`scale(${k})`} />)}</g>;
    case "coins": return <g>{[0, 1, 2, 3].map((i) => <ellipse key={i} cx={i % 2 ? r * 0.08 : -r * 0.05} cy={r * 0.5 - i * r * 0.24} rx={r * 0.55} ry={r * 0.18} fill="#fbbf24" stroke="#b45309" strokeWidth={4} />)}<text y={-r * 0.45} textAnchor="middle" fontSize={r * 0.8} fontWeight={900} fill="#fde047" stroke="#b45309" strokeWidth={3} paintOrder="stroke">৳</text></g>;
    case "bulb": return <g><circle cx={0} cy={-r * 0.2} r={r * 0.6} fill={rgba("#fde047", 0.5 + 0.4 * Math.abs(Math.sin(t * 3)))} stroke="#facc15" strokeWidth={5} /><rect x={-r * 0.25} y={r * 0.35} width={r * 0.5} height={r * 0.35} rx={6} fill="#94a3b8" />{Array.from({ length: 8 }, (_, i) => <line key={i} x1={Math.cos(i * 0.785) * r * 0.75} y1={-r * 0.2 + Math.sin(i * 0.785) * r * 0.75} x2={Math.cos(i * 0.785) * r * 1.0} y2={-r * 0.2 + Math.sin(i * 0.785) * r * 1.0} stroke="#fde047" strokeWidth={5} strokeLinecap="round" />)}</g>;
    case "warning": return <g><polygon points={`0,${-r} ${r},${r * 0.8} ${-r},${r * 0.8}`} fill="#facc15" stroke="#b45309" strokeWidth={7} strokeLinejoin="round" transform={`scale(${1 + 0.05 * Math.sin(t * 6)})`} /><rect x={-r * 0.06} y={-r * 0.35} width={r * 0.12} height={r * 0.6} fill="#111" /><circle cx={0} cy={r * 0.45} r={r * 0.08} fill="#111" /></g>;
    case "rocket": return <g transform={`rotate(-35) translate(0,${-((t * 12) % 6)})`}><path d={`M 0 ${-r} Q ${r * 0.45} ${-r * 0.3} ${r * 0.3} ${r * 0.5} L ${-r * 0.3} ${r * 0.5} Q ${-r * 0.45} ${-r * 0.3} 0 ${-r} Z`} fill="#f1f5f9" stroke="#64748b" strokeWidth={4} /><circle cx={0} cy={-r * 0.2} r={r * 0.15} fill="#38bdf8" stroke="#0369a1" strokeWidth={3} /><polygon points={`${-r * 0.3},${r * 0.2} ${-r * 0.6},${r * 0.65} ${-r * 0.3},${r * 0.5}`} fill="#ef4444" /><polygon points={`${r * 0.3},${r * 0.2} ${r * 0.6},${r * 0.65} ${r * 0.3},${r * 0.5}`} fill="#ef4444" /><path d={`M ${-r * 0.2} ${r * 0.5} Q 0 ${r * (0.9 + 0.3 * Math.sin(t * 25))} ${r * 0.2} ${r * 0.5}`} fill="#fb923c" /></g>;
    case "shield": return <g><path d={`M 0 ${-r} L ${r * 0.8} ${-r * 0.6} Q ${r * 0.8} ${r * 0.5} 0 ${r} Q ${-r * 0.8} ${r * 0.5} ${-r * 0.8} ${-r * 0.6} Z`} fill="#2563eb" stroke="#bfdbfe" strokeWidth={6} /><path d={`M ${-r * 0.3} 0 L ${-r * 0.05} ${r * 0.28} L ${r * 0.38} ${-r * 0.25}`} stroke="#fff" strokeWidth={r * 0.12} fill="none" strokeLinecap="round" strokeLinejoin="round" /></g>;
    case "network": return <g>{[[-0.6, -0.4], [0.6, -0.5], [0, 0.1], [-0.5, 0.6], [0.55, 0.55]].map(([x, y], i, a) => <g key={i}>{a.slice(i + 1).map(([x2, y2], j) => <line key={j} x1={x * r} y1={y * r} x2={x2 * r} y2={y2 * r} stroke={rgba(LINE, 0.6)} strokeWidth={3} />)}<circle cx={x * r} cy={y * r} r={r * 0.12 * (1 + 0.15 * Math.sin(t * 3 + i))} fill={i === 2 ? WARM : LINE} stroke="#fff" strokeWidth={3} /></g>)}</g>;
    case "book": return <g><path d={`M ${-r} ${-r * 0.5} Q ${-r * 0.5} ${-r * 0.7} 0 ${-r * 0.5} Q ${r * 0.5} ${-r * 0.7} ${r} ${-r * 0.5} L ${r} ${r * 0.6} Q ${r * 0.5} ${r * 0.4} 0 ${r * 0.6} Q ${-r * 0.5} ${r * 0.4} ${-r} ${r * 0.6} Z`} fill="#fef3c7" stroke="#92400e" strokeWidth={5} /><line x1={0} y1={-r * 0.5} x2={0} y2={r * 0.6} stroke="#92400e" strokeWidth={4} />{[0, 1, 2].map((i) => <line key={i} x1={-r * 0.8} y1={-r * 0.2 + i * r * 0.25} x2={-r * 0.15} y2={-r * 0.25 + i * r * 0.25} stroke="#a16207" strokeWidth={3} />)}</g>;
    case "heart": return <g transform={`scale(${1 + 0.1 * Math.pow(Math.max(0, Math.sin(t * 6)), 3)})`}><path d={`M 0 ${r * 0.9} C ${-r * 1.2} ${r * 0.1} ${-r * 0.9} ${-r * 0.9} 0 ${-r * 0.35} C ${r * 0.9} ${-r * 0.9} ${r * 1.2} ${r * 0.1} 0 ${r * 0.9} Z`} fill="#ef4444" stroke="#7f1d1d" strokeWidth={6} /></g>;
    case "bolt": return <polygon points={`${r * 0.2},${-r} ${-r * 0.6},${r * 0.1} ${-r * 0.05},${r * 0.1} ${-r * 0.3},${r} ${r * 0.6},${-r * 0.2} ${r * 0.05},${-r * 0.2}`} fill="#fde047" stroke="#b45309" strokeWidth={5} strokeLinejoin="round" style={{ filter: "drop-shadow(0 0 16px #facc15)" }} />;
    case "drop": return <path d={`M 0 ${-r} C ${r * 0.9} ${r * 0.1} ${r * 0.7} ${r * 0.9} 0 ${r * 0.9} C ${-r * 0.7} ${r * 0.9} ${-r * 0.9} ${r * 0.1} 0 ${-r} Z`} fill="#38bdf8" stroke="#0369a1" strokeWidth={6} />;
    case "target": return <g>{[1, 0.7, 0.4, 0.15].map((s, i) => <circle key={i} r={r * s} fill={i % 2 ? "#fff" : "#ef4444"} stroke="#7f1d1d" strokeWidth={3} />)}<line x1={0} y1={0} x2={r * 0.9 * (1 - easeOut(clamp(t / 1)))} y2={-r * 0.9 * (1 - easeOut(clamp(t / 1)))} stroke="#fbbf24" strokeWidth={8} strokeLinecap="round" /></g>;
    case "phone": { const pulse = 1 + 0.12 * Math.max(0, Math.sin(t * 7)); return <g><rect x={-r * 0.5} y={-r} width={r} height={r * 1.9} rx={r * 0.14} fill="#0f172a" stroke="#cbd5e1" strokeWidth={6} /><rect x={-r * 0.41} y={-r * 0.86} width={r * 0.82} height={r * 1.6} rx={r * 0.08} fill="#1e293b" />{[0, 1, 2].map((i) => <rect key={i} x={-r * 0.33} y={-r * 0.7 + i * r * 0.42 + Math.max(0, 1 - ((t * 1.2 + i * 0.3) % 1.6)) * 0} width={r * 0.66} height={r * 0.3} rx={r * 0.06} fill={["#38bdf8", "#f472b6", "#facc15"][i]} opacity={0.35 + 0.65 * Math.abs(Math.sin(t * 2 + i))} />)}<g transform={`translate(${r * 0.5},${-r * 0.95}) scale(${pulse})`}><circle r={r * 0.24} fill="#ef4444" stroke="#fff" strokeWidth={4} /><text y={r * 0.1} textAnchor="middle" fontSize={r * 0.3} fontWeight={900} fill="#fff" fontFamily="sans-serif">{1 + Math.floor(t * 3) % 9}</text></g></g>; }
    case "brain": { const glow = 0.5 + 0.5 * Math.sin(t * 3); return <g style={{ filter: `drop-shadow(0 0 ${14 + glow * 16}px #f472b6)` }}><path d={`M 0 ${-r * 0.75} C ${-r * 0.5} ${-r * 1.0} ${-r * 1.05} ${-r * 0.55} ${-r * 0.85} ${-r * 0.1} C ${-r * 1.15} ${r * 0.15} ${-r * 0.9} ${r * 0.65} ${-r * 0.45} ${r * 0.6} C ${-r * 0.3} ${r * 0.95} ${r * 0.25} ${r * 0.95} ${r * 0.35} ${r * 0.6} C ${r * 0.9} ${r * 0.7} ${r * 1.15} ${r * 0.15} ${r * 0.85} ${-r * 0.1} C ${r * 1.05} ${-r * 0.55} ${r * 0.5} ${-r * 1.0} 0 ${-r * 0.75} Z`} fill="#f9a8d4" stroke="#be185d" strokeWidth={6} strokeLinejoin="round" /><path d={`M 0 ${-r * 0.7} C ${r * 0.1} ${-r * 0.3} ${-r * 0.1} ${r * 0.2} 0 ${r * 0.7}`} stroke="#be185d" strokeWidth={5} fill="none" />{[[-0.55, -0.35], [-0.45, 0.15], [0.5, -0.4], [0.45, 0.2]].map(([x, y], i) => <path key={i} d={`M ${x * r - r * 0.18} ${y * r} q ${r * 0.1} ${-r * 0.16} ${r * 0.18} 0 t ${r * 0.18} 0`} stroke="#be185d" strokeWidth={4} fill="none" strokeLinecap="round" />)}{[0, 1, 2].map((i) => <circle key={i} cx={(-0.5 + i * 0.5) * r} cy={-r * 1.1 - ((t * 0.8 + i * 0.33) % 1) * r * 0.3} r={r * 0.06} fill="#fde047" opacity={1 - ((t * 0.8 + i * 0.33) % 1)} />)}</g>; }
    case "people": return <g>{[[-0.62, 0.2, 0.7], [0.62, 0.2, 0.7], [0, 0, 1]].map(([x, y, s], i) => <g key={i} transform={`translate(${x * r},${y * r + Math.sin(t * 2.4 + i) * r * 0.03}) scale(${s})`}><circle cy={-r * 0.45} r={r * 0.3} fill={["#fbbf24", "#38bdf8", "#f472b6"][i]} stroke="#0f172a" strokeWidth={4} /><path d={`M ${-r * 0.55} ${r * 0.7} Q ${-r * 0.55} ${-r * 0.05} 0 ${-r * 0.05} Q ${r * 0.55} ${-r * 0.05} ${r * 0.55} ${r * 0.7} Z`} fill={["#f59e0b", "#0ea5e9", "#ec4899"][i]} stroke="#0f172a" strokeWidth={4} /></g>)}</g>;
    case "chat": return <g><g transform={`translate(${-r * 0.3},${-r * 0.25 + Math.sin(t * 2.2) * r * 0.03})`}><rect x={-r * 0.7} y={-r * 0.5} width={r * 1.4} height={r * 0.95} rx={r * 0.25} fill="#38bdf8" stroke="#0369a1" strokeWidth={5} /><polygon points={`${-r * 0.35},${r * 0.43} ${-r * 0.5},${r * 0.8} ${-r * 0.05},${r * 0.43}`} fill="#38bdf8" stroke="#0369a1" strokeWidth={5} strokeLinejoin="round" />{[-0.3, 0, 0.3].map((x, i) => <circle key={i} cx={x * r} cy={-r * 0.03} r={r * 0.09 * (1 + 0.3 * Math.max(0, Math.sin(t * 5 - i)))} fill="#fff" />)}</g><g transform={`translate(${r * 0.45},${r * 0.35 - Math.sin(t * 2.2 + 1) * r * 0.03})`}><rect x={-r * 0.55} y={-r * 0.35} width={r * 1.1} height={r * 0.7} rx={r * 0.2} fill="#fbbf24" stroke="#b45309" strokeWidth={5} /><polygon points={`${r * 0.2},${r * 0.33} ${r * 0.38},${r * 0.62} ${r * 0.4},${r * 0.33}`} fill="#fbbf24" stroke="#b45309" strokeWidth={5} strokeLinejoin="round" /></g></g>;
    case "check": return <g transform={`scale(${1 + 0.05 * Math.sin(t * 5)})`}><circle r={r} fill="#22c55e" stroke="#14532d" strokeWidth={7} /><path d={`M ${-r * 0.45} ${r * 0.02} L ${-r * 0.1} ${r * 0.38} L ${r * 0.5} ${-r * 0.32}`} stroke="#fff" strokeWidth={r * 0.2} fill="none" strokeLinecap="round" strokeLinejoin="round" strokeDasharray={r * 2} strokeDashoffset={r * 2 * (1 - easeOut(clamp((t - at) / 0.5)))} /></g>;
    case "cross": return <g transform={`rotate(${Math.sin(t * 8) * 3})`}><circle r={r} fill="#ef4444" stroke="#7f1d1d" strokeWidth={7} /><path d={`M ${-r * 0.4} ${-r * 0.4} L ${r * 0.4} ${r * 0.4} M ${r * 0.4} ${-r * 0.4} L ${-r * 0.4} ${r * 0.4}`} stroke="#fff" strokeWidth={r * 0.2} strokeLinecap="round" /></g>;
    case "moon": return <g><path d={`M ${r * 0.35} ${-r * 0.9} A ${r} ${r} 0 1 0 ${r * 0.35} ${r * 0.9} A ${r * 0.75} ${r * 0.75} 0 1 1 ${r * 0.35} ${-r * 0.9} Z`} fill="#fde68a" stroke="#b45309" strokeWidth={5} />{[[0.6, -0.6], [0.85, 0.1], [0.5, 0.65]].map(([x, y], i) => <polygon key={i} transform={`translate(${x * r},${y * r}) scale(${0.7 + 0.3 * Math.sin(t * 3 + i)})`} points={Array.from({ length: 8 }, (_, j) => `${Math.cos((j / 8) * TAU) * r * (j % 2 ? 0.07 : 0.2)},${Math.sin((j / 8) * TAU) * r * (j % 2 ? 0.07 : 0.2)}`).join(" ")} fill="#fff" />)}<text x={r * 0.55} y={-r * 0.95 - ((t * 0.7) % 1) * r * 0.25} fontSize={r * 0.3} fontWeight={900} fill="#e2e8f0" opacity={1 - ((t * 0.7) % 1)} fontFamily="sans-serif">z</text></g>;
    case "signpost": return <g transform="scale(0.78)"><rect x={-r * 0.07} y={-r} width={r * 0.14} height={r * 1.95} fill="#a16207" stroke="#713f12" strokeWidth={4} /><g transform={`rotate(${Math.sin(t * 2) * 2} 0 ${-r * 0.6})`}><polygon points={`${-r * 0.8},${-r * 0.85} ${r * 0.5},${-r * 0.85} ${r * 0.8},${-r * 0.62} ${r * 0.5},${-r * 0.4} ${-r * 0.8},${-r * 0.4}`} fill="#38bdf8" stroke="#0369a1" strokeWidth={5} strokeLinejoin="round" /></g><polygon points={`${r * 0.8},${-r * 0.25} ${-r * 0.5},${-r * 0.25} ${-r * 0.8},${-r * 0.02} ${-r * 0.5},${r * 0.2} ${r * 0.8},${r * 0.2}`} fill="#f472b6" stroke="#9d174d" strokeWidth={5} strokeLinejoin="round" /></g>;
    case "question": return <text textAnchor="middle" y={r * 0.55} fontSize={r * 1.9} fontWeight={900} fill="#fbbf24" stroke="#b45309" strokeWidth={5} paintOrder="stroke" fontFamily="sans-serif">?</text>;
    case "scale": { const tilt = Math.sin(t * 1.4) * 10; return <g><rect x={-r * 0.06} y={-r * 0.8} width={r * 0.12} height={r * 1.7} fill="#94a3b8" /><g transform={`rotate(${tilt} 0 ${-r * 0.7})`}><rect x={-r} y={-r * 0.74} width={r * 2} height={r * 0.08} fill="#fbbf24" /><path d={`M ${-r} ${-r * 0.66} L ${-r * 1.1} ${r * 0.1} L ${-r * 0.5} ${r * 0.1} Z`} fill="#38bdf8" /><path d={`M ${r} ${-r * 0.66} L ${r * 0.5} ${r * 0.1} L ${r * 1.1} ${r * 0.1} Z`} fill="#f87171" /></g></g>; }
    default: return <polygon points={Array.from({ length: 10 }, (_, i) => `${Math.cos((i / 10) * TAU - Math.PI / 2) * r * (i % 2 ? 0.45 : 1)},${Math.sin((i / 10) * TAU - Math.PI / 2) * r * (i % 2 ? 0.45 : 1)}`).join(" ")} fill="#fde047" stroke="#b45309" strokeWidth={5} strokeLinejoin="round" />;
  } })();
  return <g transform={`translate(${cx},${cy + bob}) scale(${k})`} opacity={k}>{body}</g>;
};

/** v104: one icon per phrase. The icon that is active at time t is shown; it pops in at its own `at` and fades just before the next one. */
const MetaphorSequence: React.FC<{ seq: { metaphor: string; at: number; until?: number; svg?: string }[]; cx: number; cy: number; r: number }> = ({ seq, cx: cx0, cy, r: r0 }) => {
  let cx = cx0, r = r0;
  const { payload } = useScene(); const side = (payload.characters?.length ?? 0) > 0 ? 1 : 0; cx -= side * r * 0.35; r *= side ? 0.85 : 1;   // leave room for the narrator
  const f = useCurrentFrame(); const t = f / FPS; let i = 0; for (let k = 0; k < seq.length; k++) if (t >= seq[k].at - 0.02) i = k;
  const cur = seq[i]; const nextAt = seq[i + 1]?.at; const fade = nextAt != null ? clamp((nextAt - t) / 0.18) : 1;
  if (cur.svg) {   // an icon fetched from the icon library: pop in, gentle float, never wider than the stage
    const k = easeOut(clamp((t - Math.max(0, cur.at)) / 0.4)); const s = 0.6 + 0.4 * k; const float = Math.sin(t * 2.2) * r * 0.03;
    return <g key={i} opacity={fade * k} transform={`translate(${cx},${cy + float}) scale(${s}) translate(${-r},${-r})`}><svg width={2 * r} height={2 * r} viewBox={(/viewBox="([^"]+)"/.exec(cur.svg)?.[1]) ?? "0 0 24 24"} dangerouslySetInnerHTML={{ __html: cur.svg.replace(/^[\s\S]*?<svg[^>]*>/i, "").replace(/<\/svg>\s*$/i, "") }} /></g>;
  }
  return <g key={i} opacity={fade}><Metaphor keyword={cur.metaphor} cx={cx} cy={cy} r={r} at={Math.max(0, cur.at)} /></g>;
};

// ------------------------------------------------------------------ rough.js whiteboard sketching
const gen = rough.generator();
export const RoughShape: React.FC<{ kind: "rect" | "ellipse" | "line" | "underline"; x: number; y: number; w: number; h: number; color?: string; seed?: number; at?: number; sw?: number }> = ({ kind, x, y, w, h, color = "#1e293b", seed = 3, at = 0, sw = 4 }) => {
  const f = useCurrentFrame(); const k = clamp((f / FPS - at) / 0.8);
  const paths = useMemo(() => {
    const o = { seed, roughness: 1.6, bowing: 1.4, stroke: color, strokeWidth: sw };
    const d = kind === "rect" ? gen.rectangle(x, y, w, h, o) : kind === "ellipse" ? gen.ellipse(x + w / 2, y + h / 2, w, h, o) : gen.line(x, y + (kind === "underline" ? h : 0), x + w, y + h, o);
    return gen.toPaths(d);
  }, [kind, x, y, w, h, color, seed, sw]);
  if (k <= 0) return null;
  return <g>{paths.map((p, i) => <path key={i} d={p.d} pathLength={1} fill="none" stroke={p.stroke} strokeWidth={p.strokeWidth} strokeLinecap="round" strokeDasharray={1} strokeDashoffset={1 - easeOut(k)} />)}</g>;
};
export const WhiteboardPaper: React.FC = () => {
  const st = useStage();
  return <g><rect width={st.w} height={st.h} fill="#fbfbf6" />{Array.from({ length: 24 }, (_, i) => <line key={i} x1={0} x2={st.w} y1={(i + 1) * st.h / 25} y2={(i + 1) * st.h / 25} stroke="rgba(100,116,139,0.1)" strokeWidth={2} />)}<RoughShape kind="rect" x={st.w * 0.025} y={st.h * 0.015} w={st.w * 0.95} h={st.h * 0.97} color="#64748b" seed={11} sw={5} /></g>;
};

// ------------------------------------------------------------------ stage
/** Picks and lays out the educational graphic requested by the scene's `edu` spec (and the map spec). */
export const EduStage: React.FC<{ edu?: EduSpec; map?: MapSpec; topic?: string }> = ({ edu, map, topic }) => {
  const st = useStage(); const box = st.stageBox; const cx = box.x + box.w / 2, cy = box.y + box.h / 2, r = Math.min(box.w, box.h) * 0.38; const labels = edu?.labels ?? [];
  if (map && (edu?.kind === "map" || !edu || edu.kind === "none")) return <MapView spec={map} box={{ x: box.x, y: box.y + box.h * 0.02, w: box.w, h: box.h * 0.96 }} />;
  if (!edu || edu.kind === "none") return null;
  switch (edu.kind) {
    case "diagram": return <Diagram kind={edu.diagram ?? "atom"} cx={cx} cy={cy} r={r} labels={labels} />;
    case "anatomy": return <Anatomy kind={edu.anatomy ?? "heart"} cx={cx} cy={cy} r={r} labels={labels} />;
    case "mechanism": return <Mechanism kind={edu.mechanism ?? "gears"} cx={cx} cy={cy} r={r} exploded={!!edu.exploded} labels={labels} />;
    case "timeline": return <Timeline items={edu.timeline ?? []} box={box} vertical={st.portrait} />;
    case "chart": return edu.chart ? <Chart spec={edu.chart} box={box} /> : null;
    case "map": return map ? <MapView spec={map} box={box} /> : null;
    case "metaphor": return edu.sequence?.length ? <MetaphorSequence seq={edu.sequence} cx={cx} cy={cy} r={r * 0.8} /> : <Metaphor keyword={edu.metaphor ?? topic ?? ""} cx={cx} cy={cy} r={r * 0.8} />;
    default: return null;
  }
};
void P; void mix; void smooth;
