// Module 2: Physics & VFX simulation (matter-js rigid bodies, cloth, rope/chain, fracture, particles, water, fire,
// lightning, explosions). All simulation is deterministic and frame-addressable (safe for Remotion's parallel rendering).
import React, { useMemo } from "react";
import { random, useCurrentFrame } from "remotion";
import type { PhysicsSpec } from "../types";
import { FPS } from "../types";
import { clamp, lerp, rgba, shade, TAU, useStage, useScene } from "../util";
import { makeShards, simulateCloth, simulateWorld } from "./physicsCore";

export { simulateWorld } from "./physicsCore";

const R = (...a: (string | number)[]) => random(a.join("|"));

export const RigidBodyLayer: React.FC<{ spec: PhysicsSpec }> = ({ spec }) => {
  const f = useCurrentFrame(); const st = useStage(); const { durationFrames } = useScene();
  const sim = useMemo(() => simulateWorld(spec, st.w, st.h, durationFrames), [spec, st.w, st.h, durationFrames]);
  const u = Math.min(st.w, st.h);
  return (
    <g>
      {sim.ropes.length > 0 && spec.rope ? (() => {
        const pts = sim.ropes[Math.min(sim.ropes.length - 1, f)];
        if (spec.rope!.chain) return <g>{pts.map((p, i) => <ellipse key={i} cx={p.x} cy={p.y} rx={u * 0.011} ry={u * 0.007} transform={`rotate(${i % 2 ? 90 : 0} ${p.x} ${p.y})`} fill="none" stroke={spec.rope!.color} strokeWidth={u * 0.004} />)}</g>;
        return <polyline points={pts.map((p) => `${p.x},${p.y}`).join(" ")} fill="none" stroke={spec.rope!.color} strokeWidth={u * 0.008} strokeLinecap="round" strokeLinejoin="round" />;
      })() : null}
      {sim.bodies.map((b) => {
        const fr = sim.frames[b.id]?.[Math.min(durationFrames - 1, f)]; if (!fr || fr.y < -5000) return null;
        const bw = b.w * u, bh = b.h * u; const deg = (fr.angle * 180) / Math.PI;
        const body = b.shape === "circle" ? <circle r={bw / 2} fill={b.color} stroke={shade(b.color, -0.35)} strokeWidth={3} />
          : b.shape === "poly" ? <polygon points={Array.from({ length: 5 }, (_, i) => `${Math.cos((i / 5) * TAU - Math.PI / 2) * bw / 2},${Math.sin((i / 5) * TAU - Math.PI / 2) * bw / 2}`).join(" ")} fill={b.color} stroke={shade(b.color, -0.35)} strokeWidth={3} />
            : <rect x={-bw / 2} y={-bh / 2} width={bw} height={bh} rx={6} fill={b.color} stroke={shade(b.color, -0.35)} strokeWidth={3} />;
        return <g key={b.id} transform={`translate(${fr.x} ${fr.y}) rotate(${deg})`}>{body}{b.label ? <text textAnchor="middle" dominantBaseline="central" fontSize={Math.max(14, bw * 0.28)} fill="#fff" fontWeight={700} stroke="rgba(0,0,0,0.4)" strokeWidth={2} paintOrder="stroke" transform={`rotate(${-deg})`}>{b.label}</text> : null}</g>;
      })}
      {sim.collisions.filter((c) => f >= c.frame && f < c.frame + 8).map((c, i) => {
        const k = (f - c.frame) / 8; return <circle key={i} cx={c.x} cy={c.y} r={u * 0.03 * (0.6 + k * 1.4) * clamp(c.speed / 6, 0.4, 1.6)} fill="none" stroke={rgba("#fff", 1 - k)} strokeWidth={3} />;
      })}
    </g>
  );
};

export const ClothLayer: React.FC<{ spec: NonNullable<PhysicsSpec["cloth"]> }> = ({ spec }) => {
  const f = useCurrentFrame(); const st = useStage(); const { durationFrames } = useScene();
  const sim = useMemo(() => simulateCloth(spec, st.w, st.h, durationFrames), [spec, st.w, st.h, durationFrames]);
  const pts = sim.frames[Math.min(sim.frames.length - 1, f)]; const quads: React.ReactNode[] = [];
  for (let r = 0; r < sim.rows - 1; r++) for (let c = 0; c < sim.cols - 1; c++) {
    const i = r * sim.cols + c, a = pts[i], b = pts[i + 1], d = pts[i + sim.cols + 1], e = pts[i + sim.cols];
    const nx = (b.y - a.y) - (e.y - a.y) * 0.3; const k = clamp(0.5 + nx / 60, 0, 1);
    quads.push(<polygon key={i} points={`${a.x},${a.y} ${b.x},${b.y} ${d.x},${d.y} ${e.x},${e.y}`} fill={shade(spec.color, (k - 0.5) * 0.5)} stroke={shade(spec.color, (k - 0.5) * 0.5)} strokeWidth={1} />);
  }
  return <g>{quads}</g>;
};

export const FractureLayer: React.FC<{ spec: NonNullable<PhysicsSpec["fracture"]> }> = ({ spec }) => {
  const f = useCurrentFrame(); const st = useStage(); const u = Math.min(st.w, st.h);
  const x = spec.x * st.w, y = spec.y * st.h, w = spec.w * u, h = spec.h * u;
  const shards = useMemo(() => makeShards(x, y, w, h, spec.pieces ?? 24, (n) => R("shard", spec.x, spec.y, n)), [x, y, w, h, spec.pieces, spec.x, spec.y]);
  const t = (f - spec.at * FPS) / FPS;
  if (t < 0) return <rect x={x - w / 2} y={y - h / 2} width={w} height={h} fill={spec.color} stroke={shade(spec.color, -0.4)} strokeWidth={3} rx={4} />;
  const g = 28 * u / 600;
  return (
    <g>{shards.map((s, i) => {
      const px = s.cx + s.vx * t * 24 * u / 900, py = s.cy + s.vy * t * 24 * u / 900 + 0.5 * g * t * t * 60;
      return <polygon key={i} points={s.pts.map((p) => p.join(",")).join(" ")} transform={`translate(${px} ${py}) rotate(${s.vr * t * 180})`} fill={shade(spec.color, s.shade)} stroke={shade(spec.color, -0.45)} strokeWidth={2} opacity={clamp(1.4 - t * 0.5, 0, 1)} />;
    })}</g>
  );
};

type EmitKind = NonNullable<PhysicsSpec["particles"]>[number]["kind"];
const PSTYLE: Record<EmitKind, { life: number; grav: number; col: string; size: [number, number]; blur: number; vy: number; drift: number }> = {
  smoke: { life: 3.2, grav: -0.15, col: "#94a3b8", size: [18, 70], blur: 6, vy: -1.2, drift: 1.2 },
  sand: { life: 1.8, grav: 1.4, col: "#d6b370", size: [2, 5], blur: 0, vy: -1.5, drift: 2.4 },
  soil: { life: 1.6, grav: 1.8, col: "#6b4f3a", size: [3, 8], blur: 0, vy: -3, drift: 2 },
  dust: { life: 2.4, grav: -0.02, col: "#c8b9a3", size: [6, 22], blur: 3, vy: -0.4, drift: 1 },
  debris: { life: 1.8, grav: 2.2, col: "#78716c", size: [4, 14], blur: 0, vy: -4.5, drift: 3 },
  snow: { life: 7, grav: 0.18, col: "#f8fafc", size: [3, 7], blur: 0, vy: 0.4, drift: 0.6 },
  sparks: { life: 1.0, grav: 1.2, col: "#fbbf24", size: [2, 4], blur: 0, vy: -4, drift: 3 },
};
export const ParticleLayer: React.FC<{ emitters: NonNullable<PhysicsSpec["particles"]> }> = ({ emitters }) => {
  const f = useCurrentFrame(); const st = useStage(); const t = f / FPS; const u = Math.min(st.w, st.h) / 1080;
  const out: React.ReactNode[] = [];
  emitters.forEach((em, ei) => {
    const S = PSTYLE[em.kind], at = em.at ?? 0, until = em.until ?? 1e9, rate = Math.max(1, em.rate);
    const first = Math.max(0, Math.floor((t - at - S.life) * rate)), last = Math.floor((Math.min(t, until) - at) * rate);
    for (let i = first; i <= last && i - first < 400; i++) {
      const age = t - at - i / rate; if (age < 0 || age > S.life) continue; const k = age / S.life;
      const sx = em.x * st.w + (R("px", ei, i) - 0.5) * em.spread * st.w, sy = em.y * st.h + (em.kind === "snow" ? 0 : (R("py", ei, i) - 0.5) * 8);
      const vx = (R("vx", ei, i) - 0.5) * S.drift * 90 * u, vy = (S.vy * (0.6 + R("vy", ei, i) * 0.8)) * 90 * u;
      const x = sx + vx * age + (em.kind === "snow" ? Math.sin(age * 2 + i) * 22 * u : 0);
      const y = em.kind === "snow" ? (-20 + (age / S.life) * (st.h + 40) + R("sy", ei, i) * 0) : sy + vy * age + 0.5 * S.grav * 900 * u * age * age * 0.12;
      const sz = lerp(S.size[0], S.size[1], em.kind === "smoke" || em.kind === "dust" ? k : R("sz", ei, i)) * u;
      const op = em.kind === "smoke" || em.kind === "dust" ? 0.55 * (1 - k) * Math.min(1, k * 8) : em.kind === "snow" ? 0.9 : 1 - k * k;
      const col = em.color ?? S.col;
      out.push(<circle key={`${ei}-${i}`} cx={x} cy={y} r={sz} fill={em.kind === "sparks" ? "#fde68a" : col} opacity={op} style={S.blur ? { filter: `blur(${S.blur}px)` } : undefined} />);
    }
  });
  return <g>{out}</g>;
};

export const WaterLayer: React.FC<{ spec: NonNullable<PhysicsSpec["water"]> }> = ({ spec }) => {
  const f = useCurrentFrame(); const st = useStage(); const t = f / FPS; const ocean = spec.kind === "ocean";
  const layers = ocean ? 4 : 2;
  return (
    <g>{Array.from({ length: layers }, (_, L) => {
      const base = spec.level * st.h + L * st.h * 0.025, amp = spec.amplitude * st.h * (1 + L * 0.3);
      let d = `M 0 ${st.h}`; for (let x = 0; x <= st.w + 20; x += 20) { const y = base + Math.sin(x / (110 + L * 40) + t * (1.6 + L * 0.4) + L) * amp + Math.sin(x / 47 - t * 2.3) * amp * 0.35 + (ocean ? Math.sin(x / 330 + t * 0.8) * amp * 1.2 : 0); d += ` L ${x} ${y}`; }
      d += ` L ${st.w + 20} ${st.h} Z`;
      return <path key={L} d={d} fill={shade(spec.color, L * 0.07 - 0.08)} opacity={0.55 + L * 0.12} />;
    })}
      {ocean ? Array.from({ length: 14 }, (_, i) => { const x = (R("foam", i) * st.w + t * 30 * (1 + i % 3)) % st.w; const y = spec.level * st.h + Math.sin(x / 110 + t * 1.6) * spec.amplitude * st.h; return <ellipse key={i} cx={x} cy={y} rx={14 + R("fr", i) * 22} ry={3} fill="rgba(255,255,255,0.55)" />; }) : null}
    </g>
  );
};

export const FireLayer: React.FC<{ spec: NonNullable<PhysicsSpec["fire"]> }> = ({ spec }) => {
  const f = useCurrentFrame(); const st = useStage(); const t = f / FPS; const s = spec.size * Math.min(st.w, st.h);
  const cx = spec.x * st.w, cy = spec.y * st.h; const tongues = 7;
  const flame = (i: number, scale: number, c1: string, c2: string) => {
    const ph = t * (7 + i) + i * 1.9, hgt = s * scale * (0.75 + 0.35 * Math.sin(ph) * Math.sin(ph * 0.43 + i)), wd = s * 0.2 * scale * (1 + 0.15 * Math.sin(ph * 1.3));
    const ox = (i - (tongues - 1) / 2) * s * 0.14 * scale + Math.sin(ph * 0.7) * s * 0.04;
    const d = `M ${cx + ox - wd} ${cy} C ${cx + ox - wd} ${cy - hgt * 0.5}, ${cx + ox - wd * 0.2 + Math.sin(ph) * wd * 0.8} ${cy - hgt * 0.7}, ${cx + ox + Math.sin(ph * 1.1) * wd * 0.5} ${cy - hgt} C ${cx + ox + wd * 0.2 + Math.sin(ph) * wd * 0.8} ${cy - hgt * 0.7}, ${cx + ox + wd} ${cy - hgt * 0.5}, ${cx + ox + wd} ${cy} Z`;
    return <path key={`${scale}-${i}`} d={d} fill={`url(#${c1})`} opacity={0.92} />;
  };
  return (
    <g>
      <defs>
        <linearGradient id="fireOuter" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stopColor="#ef4444" /><stop offset="0.55" stopColor="#f97316" /><stop offset="1" stopColor="#fde047" stopOpacity="0.1" /></linearGradient>
        <linearGradient id="fireInner" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stopColor="#fde047" /><stop offset="0.7" stopColor="#fef08a" /><stop offset="1" stopColor="#fff" stopOpacity="0" /></linearGradient>
        <radialGradient id="fireGlow"><stop offset="0" stopColor="#fb923c" stopOpacity={0.55 + 0.1 * Math.sin(t * 18)} /><stop offset="1" stopColor="#fb923c" stopOpacity="0" /></radialGradient>
      </defs>
      <circle cx={cx} cy={cy - s * 0.4} r={s * 1.5} fill="url(#fireGlow)" />
      {Array.from({ length: tongues }, (_, i) => flame(i, 1, "fireOuter", ""))}
      {Array.from({ length: tongues - 2 }, (_, i) => flame(i + 1, 0.55, "fireInner", ""))}
      <ParticleLayer emitters={[{ kind: "sparks", x: spec.x, y: spec.y - spec.size * 0.1, rate: 14, spread: spec.size * 0.5 * Math.min(st.w, st.h) / st.w }]} />
    </g>
  );
};

/** Lightning bolt via recursive midpoint displacement (seeded per flash so it is deterministic). */
function bolt(x1: number, y1: number, x2: number, y2: number, disp: number, seed: string, depth = 0): [number, number][] {
  if (depth > 6 || Math.hypot(x2 - x1, y2 - y1) < 8) return [[x1, y1], [x2, y2]];
  const mx = (x1 + x2) / 2 + (R(seed, depth, x1 | 0, y1 | 0) - 0.5) * disp, my = (y1 + y2) / 2 + (R(seed, depth, "y", x1 | 0) - 0.5) * disp * 0.4;
  const a = bolt(x1, y1, mx, my, disp / 2, seed + "a", depth + 1), b = bolt(mx, my, x2, y2, disp / 2, seed + "b", depth + 1);
  return [...a.slice(0, -1), ...b];
}
export const LightningLayer: React.FC<{ spec: NonNullable<PhysicsSpec["lightning"]> }> = ({ spec }) => {
  const f = useCurrentFrame(); const st = useStage(); const count = spec.count ?? 3; const out: React.ReactNode[] = []; let flash = 0;
  for (let n = 0; n < count; n++) {
    const start = (spec.at + n * 0.55) * FPS, k = f - start; if (k < 0 || k > 10) continue;
    const vis = k % 4 < 3; const x0 = (spec.x + (R("lx", n) - 0.5) * 0.25) * st.w;
    const pts = bolt(x0, 0, x0 + (R("lx2", n) - 0.5) * st.w * 0.3, st.h * 0.62, st.w * 0.22, `L${n}`);
    flash = Math.max(flash, (1 - k / 10) * 0.45);
    if (vis) {
      const d = "M " + pts.map((p) => p.join(" ")).join(" L ");
      out.push(<g key={n}><path d={d} stroke="#a5b4fc" strokeWidth={14} fill="none" opacity={0.35} style={{ filter: "blur(6px)" }} /><path d={d} stroke="#ffffff" strokeWidth={4} fill="none" strokeLinejoin="round" /></g>);
      const mid = pts[Math.floor(pts.length / 2)]; const br = bolt(mid[0], mid[1], mid[0] + (R("b", n) > 0.5 ? 1 : -1) * st.w * 0.18, mid[1] + st.h * 0.2, st.w * 0.1, `B${n}`);
      out.push(<path key={`b${n}`} d={"M " + br.map((p) => p.join(" ")).join(" L ")} stroke="#e0e7ff" strokeWidth={2.5} fill="none" />);
    }
  }
  return <g>{flash > 0 ? <rect width={st.w} height={st.h} fill={`rgba(220,230,255,${flash})`} /> : null}{out}</g>;
};

export const ExplosionLayer: React.FC<{ spec: NonNullable<PhysicsSpec["explosion"]> }> = ({ spec }) => {
  const f = useCurrentFrame(); const st = useStage(); const t = (f - spec.at * FPS) / FPS; if (t < 0 || t > 3) return null;
  const s = spec.size * Math.min(st.w, st.h), cx = spec.x * st.w, cy = spec.y * st.h;
  const k = clamp(t / 0.9), fire = 1 - clamp(t / 1.2);
  return (
    <g>
      {t < 0.15 ? <rect width={st.w} height={st.h} fill={`rgba(255,247,214,${0.6 * (1 - t / 0.15)})`} /> : null}
      <circle cx={cx} cy={cy} r={s * (0.15 + k * 0.85)} fill="none" stroke={rgba("#fff7ed", 0.8 * (1 - k))} strokeWidth={s * 0.06 * (1 - k)} />
      <circle cx={cx} cy={cy} r={s * 0.7 * Math.sin(Math.min(1, t * 2.2) * Math.PI / 2)} fill={rgba("#f97316", fire * 0.9)} style={{ filter: "blur(4px)" }} />
      <circle cx={cx} cy={cy} r={s * 0.42 * Math.sin(Math.min(1, t * 3) * Math.PI / 2)} fill={rgba("#fde047", fire)} />
      <ParticleLayer emitters={[{ kind: "smoke", x: spec.x, y: spec.y, rate: 22, spread: spec.size * 0.5, at: spec.at, until: spec.at + 1.2 }, { kind: "sparks", x: spec.x, y: spec.y, rate: 60, spread: spec.size * 0.3, at: spec.at, until: spec.at + 0.4 }, { kind: "debris", x: spec.x, y: spec.y, rate: 30, spread: spec.size * 0.2, at: spec.at, until: spec.at + 0.35 }]} />
    </g>
  );
};

/** Compose every physics/VFX element a scene asked for. */
export const PhysicsStage: React.FC<{ spec: PhysicsSpec }> = ({ spec }) => {
  const { durationFrames } = useScene(); void durationFrames;
  return (
    <g>
      {spec.water ? <WaterLayer spec={spec.water} /> : null}
      {spec.cloth ? <ClothLayer spec={spec.cloth} /> : null}
      {spec.fracture ? <FractureLayer spec={spec.fracture} /> : null}
      {(spec.bodies && spec.bodies.length) || spec.rope ? <RigidBodyLayer spec={spec} /> : null}
      {spec.softbody ? <SoftBlobHost spec={spec.softbody} /> : null}
      {spec.particles && spec.particles.length ? <ParticleLayer emitters={spec.particles} /> : null}
      {spec.fire ? <FireLayer spec={spec.fire} /> : null}
      {spec.lightning ? <LightningLayer spec={spec.lightning} /> : null}
      {spec.explosion ? <ExplosionLayer spec={spec.explosion} /> : null}
    </g>
  );
};
import { SoftBlob } from "./KinematicsAndMotion";
const SoftBlobHost: React.FC<{ spec: NonNullable<PhysicsSpec["softbody"]> }> = ({ spec }) => {
  const st = useStage(); const { durationFrames } = useScene(); const u = Math.min(st.w, st.h);
  return <SoftBlob cx={spec.x * st.w} cy={spec.y * st.h} r={spec.r * u} color={spec.color} floorY={st.h * 0.9} dropAt={spec.dropAt ?? 0} durationFrames={durationFrames} />;
};
