// Module 1: Kinematics & Motion.
// Two-bone IK / FK, procedural walk-run-sit cycles, motion-capture retargeting, time remapping, variable frame
// interpolation, cubic-bezier keyframe graph + editor overlay, follow-through physics, soft-body deformation,
// frame-by-frame sprite sequencing, flubber morphing and @remotion/paths drawing.
import React from "react";
import { useCurrentFrame } from "remotion";
import { evolvePath, getLength, getPointAtLength } from "@remotion/paths";
import { interpolate as flubberInterpolate } from "flubber";
import { clamp, lerp, TAU } from "../util";
import { FPS } from "../types";

export interface V2 { x: number; y: number }

// ------------------------------------------------------------------ inverse / forward kinematics
export interface IKResult { joint: V2; end: V2; reachable: boolean; a1: number; a2: number }
/** Two-bone IK (law of cosines). bend = +1 / -1 chooses the elbow/knee side. Unreachable targets are clamped to full extension. */
export function solveTwoBoneIK(root: V2, target: V2, l1: number, l2: number, bend: 1 | -1 = 1): IKResult {
  const dx = target.x - root.x, dy = target.y - root.y;
  const dist = Math.max(1e-6, Math.hypot(dx, dy));
  const maxReach = l1 + l2 - 1e-4, minReach = Math.abs(l1 - l2) + 1e-4;
  const d = clamp(dist, minReach, maxReach);
  const reachable = dist <= maxReach && dist >= minReach;
  const base = Math.atan2(dy, dx);
  const cosA = clamp((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d), -1, 1);
  const a1 = base + bend * Math.acos(cosA);
  const joint = { x: root.x + Math.cos(a1) * l1, y: root.y + Math.sin(a1) * l1 };
  const a2 = Math.atan2(root.y + Math.sin(base) * d - joint.y, root.x + Math.cos(base) * d - joint.x);
  const end = { x: joint.x + Math.cos(a2) * l2, y: joint.y + Math.sin(a2) * l2 };
  return { joint, end, reachable, a1, a2 };
}
/** Forward kinematics for a chain of (length, angle) links; angles are relative to the previous bone. */
export function solveFK(root: V2, links: { len: number; angle: number }[], rootAngle = 0): V2[] {
  const pts: V2[] = [root];
  let a = rootAngle, p = root;
  for (const l of links) {
    a += l.angle;
    p = { x: p.x + Math.cos(a) * l.len, y: p.y + Math.sin(a) * l.len };
    pts.push(p);
  }
  return pts;
}

// ------------------------------------------------------------------ skeleton + procedural cycles
export interface Pose {
  hip: V2; chest: V2; head: V2;
  handL: V2; handR: V2; footL: V2; footR: V2;
  elbowL: V2; elbowR: V2; kneeL: V2; kneeR: V2;
  lean: number; bob: number;
}
export interface Skeleton { torso: number; neck: number; upperArm: number; foreArm: number; thigh: number; shin: number; }
export const skeletonFor = (height: number): Skeleton => ({
  torso: height * 0.30, neck: height * 0.06, upperArm: height * 0.17, foreArm: height * 0.16, thigh: height * 0.245, shin: height * 0.245,
});

export type Cycle = "idle" | "walk" | "run" | "sit" | "point" | "wave" | "talk" | "cheer";
/** Procedural pose for any cycle at time t (seconds). Origin = standing feet line (0,0), y up is negative. */
export function proceduralPose(cycle: Cycle, t: number, sk: Skeleton, facing: 1 | -1 = 1, pointAt?: V2, intensity = 1): Pose {
  const legLen = sk.thigh + sk.shin;
  const speed = cycle === "run" ? 2.6 : cycle === "walk" ? 1.45 : 0;
  const ph = t * speed * TAU;
  const stride = cycle === "run" ? sk.thigh * 1.15 : cycle === "walk" ? sk.thigh * 0.62 : 0;
  const lift = cycle === "run" ? sk.shin * 0.75 : cycle === "walk" ? sk.shin * 0.28 : 0;
  const bob = cycle === "walk" ? Math.abs(Math.sin(ph)) * sk.torso * 0.05 : cycle === "run" ? Math.abs(Math.sin(ph)) * sk.torso * 0.11 : Math.sin(t * 1.6) * sk.torso * 0.012;
  const sitting = cycle === "sit";
  const hipY = sitting ? -legLen * 0.5 : -legLen + bob;
  const lean = (cycle === "run" ? 0.2 : cycle === "walk" ? 0.05 : sitting ? 0.04 : 0) * facing;
  const hip: V2 = { x: 0, y: hipY };
  const chest: V2 = { x: Math.sin(lean) * sk.torso, y: hip.y - Math.cos(lean) * sk.torso };
  const head: V2 = { x: chest.x + Math.sin(lean * 0.6) * sk.neck, y: chest.y - sk.neck - sk.torso * 0.16 };
  const f = facing;

  const foot = (side: 1 | -1): V2 => {
    if (sitting) return { x: f * (legLen * 0.55) + side * f * sk.thigh * 0.08, y: 0 };
    const p = ph + (side === 1 ? 0 : Math.PI);
    return { x: f * Math.sin(p) * stride + side * 0 , y: -Math.max(0, Math.cos(p)) * lift };
  };
  const footL = foot(1), footR = foot(-1);
  const hipJoint = (s: 1 | -1): V2 => ({ x: hip.x + s * sk.torso * 0.02, y: hip.y });
  const legL = solveTwoBoneIK(hipJoint(1), footL, sk.thigh, sk.shin, f === 1 ? -1 : 1);
  const legR = solveTwoBoneIK(hipJoint(-1), footR, sk.thigh, sk.shin, f === 1 ? -1 : 1);

  const shoulder = (s: 1 | -1): V2 => ({ x: chest.x + s * sk.torso * 0.2, y: chest.y + sk.torso * 0.04 });
  const swing = (side: 1 | -1) => Math.sin(ph + (side === 1 ? Math.PI : 0)) * (cycle === "run" ? sk.upperArm * 1.1 : sk.upperArm * 0.6);
  let handL: V2, handR: V2;
  const rest = (s: 1 | -1): V2 => ({ x: shoulder(s).x + f * swing(s) * (speed ? 1 : 0.1) + s * sk.upperArm * 0.42, y: shoulder(s).y + sk.upperArm + sk.foreArm * 0.9 - (cycle === "run" ? sk.foreArm * 0.5 : 0) });
  handL = rest(1); handR = rest(-1);
  const near: 1 | -1 = f === 1 ? -1 : 1;     // the arm closest to the viewer's pointing side
  const armIdx = (s: 1 | -1) => s === near;
  if (cycle === "point") {
    const tgt = pointAt ?? { x: f * (sk.upperArm + sk.foreArm) * 0.95, y: shoulder(near).y - sk.upperArm * 0.1 };
    const h = armIdx(1) ? "L" : "R";
    if (h === "L") handL = tgt; else handR = tgt;
  } else if (cycle === "wave") {
    const w = shoulder(near);
    const hp: V2 = { x: w.x + f * sk.foreArm * 0.55 + Math.sin(t * 9) * sk.foreArm * 0.35, y: w.y - sk.upperArm * 0.95 };
    if (near === 1) handL = hp; else handR = hp;
  } else if (cycle === "cheer") {
    const up = (s: 1 | -1): V2 => ({ x: shoulder(s).x + s * sk.upperArm * 0.5 + Math.sin(t * 7 + s) * sk.foreArm * 0.1, y: shoulder(s).y - (sk.upperArm + sk.foreArm) * (0.85 + 0.1 * Math.sin(t * 8)) });
    handL = up(1); handR = up(-1);
  } else if (cycle === "talk") {
    // v104: BOTH hands talk (the far hand used to hang folded on the chest): near hand leads, far hand answers a beat later, and every few seconds both rise together for emphasis
    const g = Math.sin(t * 3.1) * 0.5 + 0.5, g2 = Math.sin(t * 2.3 + 1.7) * 0.5 + 0.5, emph = Math.pow(Math.max(0, Math.sin(t * 0.9)), 2);
    const far = (near === 1 ? -1 : 1) as 1 | -1;
    const hp: V2 = { x: shoulder(near).x + f * sk.foreArm * (0.55 + 0.5 * g) * intensity, y: shoulder(near).y + sk.upperArm * (0.8 - 0.65 * g - 0.3 * emph) };
    const hf: V2 = { x: shoulder(far).x + f * sk.foreArm * (0.4 + 0.45 * g2) * intensity, y: shoulder(far).y + sk.upperArm * (0.85 - 0.6 * g2 - 0.3 * emph) };
    if (near === 1) { handL = hp; handR = hf; } else { handR = hp; handL = hf; }
  } else if (cycle === "sit") {
    handL = { x: footL.x * 0.45, y: hip.y - sk.thigh * 0.1 }; handR = { x: footR.x * 0.4, y: hip.y - sk.thigh * 0.12 };
  }
  const armL = solveTwoBoneIK(shoulder(1), handL, sk.upperArm, sk.foreArm, -1);
  const armR = solveTwoBoneIK(shoulder(-1), handR, sk.upperArm, sk.foreArm, 1);
  return {
    hip, chest, head, handL: armL.end, handR: armR.end, footL: legL.end, footR: legR.end,
    elbowL: armL.joint, elbowR: armR.joint, kneeL: legL.joint, kneeR: legR.joint, lean, bob,
  };
}
/** Shoulder anchor points of a pose (s = +1 left side, -1 right side). */
export const shoulderOf = (pose: Pose, sk: Skeleton, s: 1 | -1): V2 => ({ x: pose.chest.x + s * sk.torso * 0.2, y: pose.chest.y + sk.torso * 0.04 });
/** Blend between two poses (FK-style interpolation of every joint). */
export function blendPose(a: Pose, b: Pose, t: number): Pose {
  const m = (p: V2, q: V2): V2 => ({ x: lerp(p.x, q.x, t), y: lerp(p.y, q.y, t) });
  return {
    hip: m(a.hip, b.hip), chest: m(a.chest, b.chest), head: m(a.head, b.head), handL: m(a.handL, b.handL), handR: m(a.handR, b.handR),
    footL: m(a.footL, b.footL), footR: m(a.footR, b.footR), elbowL: m(a.elbowL, b.elbowL), elbowR: m(a.elbowR, b.elbowR),
    kneeL: m(a.kneeL, b.kneeL), kneeR: m(a.kneeR, b.kneeR), lean: lerp(a.lean, b.lean, t), bob: lerp(a.bob, b.bob, t),
  };
}

// ------------------------------------------------------------------ motion capture retargeting
export interface MocapFrame { t: number; joints: Record<string, V2> }
export interface MocapClip { skeletonHeight: number; frames: MocapFrame[]; loop?: boolean }
/** Retarget a captured clip made for one body height onto another (scale about the root joint, keep timing). */
export function retargetMocap(clip: MocapClip, targetHeight: number, root = "hip"): MocapClip {
  const s = targetHeight / (clip.skeletonHeight || 1);
  return {
    skeletonHeight: targetHeight, loop: clip.loop,
    frames: clip.frames.map((fr) => {
      const r = fr.joints[root] ?? { x: 0, y: 0 };
      const joints: Record<string, V2> = {};
      for (const k of Object.keys(fr.joints)) joints[k] = { x: r.x + (fr.joints[k].x - r.x) * s, y: r.y + (fr.joints[k].y - r.y) * s };
      return { t: fr.t, joints };
    }),
  };
}
/** Sample a mocap clip at time t with linear interpolation of every joint. */
export function sampleMocap(clip: MocapClip, t: number): Record<string, V2> {
  const fr = clip.frames; if (!fr.length) return {};
  const end = fr[fr.length - 1].t;
  let tt = clip.loop && end > 0 ? t % end : clamp(t, 0, end);
  let i = 0; while (i < fr.length - 2 && fr[i + 1].t < tt) i++;
  const a = fr[i], b = fr[Math.min(fr.length - 1, i + 1)];
  const k = b.t === a.t ? 0 : clamp((tt - a.t) / (b.t - a.t));
  const out: Record<string, V2> = {};
  for (const j of Object.keys(a.joints)) { const p = a.joints[j], q = b.joints[j] ?? p; out[j] = { x: lerp(p.x, q.x, k), y: lerp(p.y, q.y, k) }; }
  return out;
}
/** Bake a procedural cycle into a mocap clip (used by the director to hand the same data to the rig). */
export function bakeCycle(cycle: Cycle, height: number, seconds: number, fps = FPS): MocapClip {
  const sk = skeletonFor(height); const frames: MocapFrame[] = [];
  for (let i = 0; i <= seconds * fps; i++) {
    const t = i / fps; const p = proceduralPose(cycle, t, sk);
    frames.push({ t, joints: { hip: p.hip, chest: p.chest, head: p.head, handL: p.handL, handR: p.handR, footL: p.footL, footR: p.footR } });
  }
  return { skeletonHeight: height, frames, loop: cycle === "walk" || cycle === "run" };
}

// ------------------------------------------------------------------ timing: easing graph, remap, variable frame rate
export interface Bezier { x1: number; y1: number; x2: number; y2: number }
export const EASES: Record<string, Bezier> = {
  linear: { x1: 0, y1: 0, x2: 1, y2: 1 }, ease: { x1: 0.25, y1: 0.1, x2: 0.25, y2: 1 }, in: { x1: 0.42, y1: 0, x2: 1, y2: 1 },
  out: { x1: 0, y1: 0, x2: 0.58, y2: 1 }, inOut: { x1: 0.42, y1: 0, x2: 0.58, y2: 1 }, back: { x1: 0.34, y1: 1.56, x2: 0.64, y2: 1 },
  snap: { x1: 0.7, y1: 0, x2: 0.2, y2: 1 },
};
/** Solve a CSS-style cubic-bezier for y at progress x (Newton + bisection). */
export function cubicBezier(b: Bezier, x: number): number {
  const cx = 3 * b.x1, bx = 3 * (b.x2 - b.x1) - cx, ax = 1 - cx - bx;
  const cy = 3 * b.y1, by = 3 * (b.y2 - b.y1) - cy, ay = 1 - cy - by;
  const sx = (t: number) => ((ax * t + bx) * t + cx) * t;
  const dsx = (t: number) => (3 * ax * t + 2 * bx) * t + cx;
  const xx = clamp(x); let t = xx;
  for (let i = 0; i < 8; i++) { const e = sx(t) - xx; if (Math.abs(e) < 1e-6) break; const d = dsx(t); if (Math.abs(d) < 1e-6) break; t -= e / d; }
  let lo = 0, hi = 1; if (t < 0 || t > 1) { t = xx; for (let i = 0; i < 30; i++) { const v = sx(t); if (Math.abs(v - xx) < 1e-6) break; if (xx > v) lo = t; else hi = t; t = (lo + hi) / 2; } }
  return ((ay * t + by) * t + cy) * t;
}
export interface Keyframe { t: number; v: number; ease?: Bezier | keyof typeof EASES }
/** Evaluate a keyframe track (per-segment cubic-bezier easing) at time t. */
export function evalTrack(keys: Keyframe[], t: number): number {
  if (!keys.length) return 0;
  if (t <= keys[0].t) return keys[0].v;
  for (let i = 0; i < keys.length - 1; i++) {
    const a = keys[i], b = keys[i + 1];
    if (t <= b.t) {
      const e = typeof a.ease === "string" ? EASES[a.ease] ?? EASES.linear : a.ease ?? EASES.inOut;
      return lerp(a.v, b.v, cubicBezier(e, (t - a.t) / (b.t - a.t || 1)));
    }
  }
  return keys[keys.length - 1].v;
}
/** Time remapping: map output time through a speed curve (ramp, slow-mo, freeze, reverse). */
export function remapTime(t: number, curve: { t: number; src: number }[]): number {
  if (curve.length < 2) return t;
  return evalTrack(curve.map((c) => ({ t: c.t, v: c.src, ease: "linear" as const })), t);
}
/** Procedural retiming: hold-and-snap so animation "plays on twos/threes" (variable frame interpolation). */
export function steppedTime(frame: number, holdFrames: number): number { return Math.floor(frame / Math.max(1, holdFrames)) * Math.max(1, holdFrames); }
/** Variable-rate frame interpolation: blend between the previous and next *key* frame positions. */
export function interpolateKeyFrames(frame: number, every: number, fn: (f: number) => number): number {
  const a = Math.floor(frame / every) * every, b = a + every, k = (frame - a) / every;
  return lerp(fn(a), fn(b), k);
}

// ------------------------------------------------------------------ secondary follow-through (spring chains) + soft body
export interface SpringState { x: number; v: number }
/** Critically-underdamped spring follow-through, closed form, so it is stateless per frame. */
export function springFollow(target: (t: number) => number, t: number, freq = 4, damp = 0.35, dt = 1 / FPS): number {
  let x = target(0), v = 0;
  const steps = Math.max(1, Math.round(t / dt));
  const k = (TAU * freq) ** 2, c = 2 * damp * TAU * freq;
  for (let i = 1; i <= steps; i++) { const goal = target(i * dt); const a = k * (goal - x) - c * v; v += a * dt; x += v * dt; }
  return x;
}
/** Chain of followers (hair, scarf, tail): each segment lags the one before it. */
export function followChain(target: (t: number) => V2, t: number, n: number, lag = 0.07): V2[] {
  return Array.from({ length: n }, (_, i) => target(Math.max(0, t - lag * (i + 1))));
}
export interface SoftBody { pts: V2[]; vel: V2[]; rest: V2[]; }
export function createSoftBody(cx: number, cy: number, r: number, n = 14): SoftBody {
  const rest = Array.from({ length: n }, (_, i) => ({ x: Math.cos((i / n) * TAU) * r, y: Math.sin((i / n) * TAU) * r }));
  return { pts: rest.map((p) => ({ x: cx + p.x, y: cy + p.y })), vel: rest.map(() => ({ x: 0, y: 0 })), rest };
}
/** Step a mass-spring jelly: every point is pulled to its rest offset around the (moving) centre; impacts squash it. */
export function stepSoftBody(sb: SoftBody, cx: number, cy: number, impact: V2 = { x: 0, y: 0 }, dt = 1 / FPS, k = 90, d = 7): void {
  for (let i = 0; i < sb.pts.length; i++) {
    const tx = cx + sb.rest[i].x, ty = cy + sb.rest[i].y;
    const ax = k * (tx - sb.pts[i].x) - d * sb.vel[i].x + impact.x, ay = k * (ty - sb.pts[i].y) - d * sb.vel[i].y + impact.y;
    sb.vel[i].x += ax * dt; sb.vel[i].y += ay * dt; sb.pts[i].x += sb.vel[i].x * dt; sb.pts[i].y += sb.vel[i].y * dt;
  }
}
export const softBodyPath = (pts: V2[]): string => {
  const n = pts.length; if (n < 3) return "";
  const mid = (a: V2, b: V2): V2 => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
  let d = `M ${mid(pts[n - 1], pts[0]).x} ${mid(pts[n - 1], pts[0]).y}`;
  for (let i = 0; i < n; i++) { const m = mid(pts[i], pts[(i + 1) % n]); d += ` Q ${pts[i].x} ${pts[i].y} ${m.x} ${m.y}`; }
  return d + " Z";
};
/** Squash & stretch factors from vertical velocity (volume-preserving). */
export function squashStretch(vy: number, max = 0.35): { sx: number; sy: number } {
  const s = clamp(Math.abs(vy) / 40, 0, max); return { sx: 1 / (1 + s), sy: 1 + s };
}

// ------------------------------------------------------------------ React components
/** Frame-by-frame sprite sequencing from an array of SVG/React frames, or from a sprite sheet image. */
export const SpriteSequence: React.FC<{
  frames?: React.ReactNode[]; sheet?: { src: string; cols: number; rows: number; frameW: number; frameH: number; count?: number };
  fps?: number; loop?: boolean; width?: number; height?: number; start?: number;
}> = ({ frames, sheet, fps = 12, loop = true, width = 200, height = 200, start = 0 }) => {
  const f = useCurrentFrame();
  const n = frames ? frames.length : sheet ? sheet.count ?? sheet.cols * sheet.rows : 1;
  let idx = Math.floor(Math.max(0, f - start) / (FPS / fps));
  idx = loop ? idx % n : Math.min(n - 1, idx);
  if (frames) return <div style={{ width, height }}>{frames[idx]}</div>;
  if (!sheet) return null;
  const col = idx % sheet.cols, row = Math.floor(idx / sheet.cols);
  return <div style={{ width, height, backgroundImage: `url(${sheet.src})`, backgroundSize: `${sheet.cols * width}px ${sheet.rows * height}px`, backgroundPosition: `-${col * width}px -${row * height}px` }} />;
};

/** flubber shape-to-shape morphing between two SVG paths over [from,to] frames. */
export const MorphPath: React.FC<{ from: string; to: string; start: number; end: number; fill?: string; stroke?: string; strokeWidth?: number; ease?: Bezier }> =
  ({ from, to, start, end, fill = "none", stroke = "#fff", strokeWidth = 4, ease = EASES.inOut }) => {
    const f = useCurrentFrame();
    const interp = React.useMemo(() => flubberInterpolate(from, to, { maxSegmentLength: 6 }), [from, to]);
    const k = cubicBezier(ease, clamp((f - start) / Math.max(1, end - start)));
    return <path d={interp(k)} fill={fill} stroke={stroke} strokeWidth={strokeWidth} strokeLinejoin="round" strokeLinecap="round" />;
  };

/** Animated SVG path drawing with @remotion/paths (stroke evolves from 0 to 100 %). */
export const DrawPath: React.FC<{ d: string; start: number; end: number; stroke?: string; strokeWidth?: number; fill?: string; ease?: Bezier; marker?: React.ReactNode }> =
  ({ d, start, end, stroke = "#fff", strokeWidth = 6, fill = "none", ease = EASES.inOut, marker }) => {
    const f = useCurrentFrame();
    const k = cubicBezier(ease, clamp((f - start) / Math.max(1, end - start)));
    const ev = evolvePath(k, d);
    const len = React.useMemo(() => getLength(d), [d]);
    const pt = k > 0 ? getPointAtLength(d, Math.max(0.001, len * k)) : null;
    return (
      <g>
        <path d={d} fill={fill} stroke={stroke} strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round" strokeDasharray={ev.strokeDasharray} strokeDashoffset={ev.strokeDashoffset} />
        {marker && pt ? <g transform={`translate(${pt.x},${pt.y})`}>{marker}</g> : null}
      </g>
    );
  };

/** Keyframe graph + cubic-bezier easing editor view: draws the curve, its handles and the playhead (also usable as a debug overlay). */
export const KeyframeGraph: React.FC<{ keys: Keyframe[]; x: number; y: number; w: number; h: number; duration: number; color?: string; label?: string }> =
  ({ keys, x, y, w, h, duration, color = "#38bdf8", label }) => {
    const f = useCurrentFrame(); const t = f / FPS;
    const vals = keys.map((k) => k.v), lo = Math.min(...vals, 0), hi = Math.max(...vals, 1);
    const X = (tt: number) => x + (tt / Math.max(0.001, duration)) * w, Y = (v: number) => y + h - ((v - lo) / (hi - lo || 1)) * h;
    const pts = Array.from({ length: 60 }, (_, i) => { const tt = (i / 59) * duration; return `${X(tt)},${Y(evalTrack(keys, tt))}`; }).join(" ");
    return (
      <g>
        <rect x={x} y={y} width={w} height={h} fill="rgba(2,6,23,0.7)" stroke="#334155" rx={8} />
        <polyline points={pts} fill="none" stroke={color} strokeWidth={3} />
        {keys.map((k, i) => (<g key={i}><circle cx={X(k.t)} cy={Y(k.v)} r={6} fill="#fff" stroke={color} strokeWidth={3} />
          {i < keys.length - 1 ? (() => { const e = typeof k.ease === "string" ? EASES[k.ease] ?? EASES.inOut : k.ease ?? EASES.inOut; const nx = keys[i + 1]; return (<g stroke="#94a3b8" strokeWidth={1.5}>
            <line x1={X(k.t)} y1={Y(k.v)} x2={X(lerp(k.t, nx.t, e.x1))} y2={Y(lerp(k.v, nx.v, e.y1))} /><line x1={X(nx.t)} y1={Y(nx.v)} x2={X(lerp(k.t, nx.t, e.x2))} y2={Y(lerp(k.v, nx.v, e.y2))} /></g>); })() : null}</g>))}
        <line x1={X(t)} y1={y} x2={X(t)} y2={y + h} stroke="#f43f5e" strokeWidth={2} />
        {label ? <text x={x + 10} y={y + 22} fill="#cbd5e1" fontSize={16} fontFamily="monospace">{label}</text> : null}
      </g>
    );
  };

/** Wraps children with a secondary-motion follow-through (overshoot) driven by a target offset track. */
export const FollowThrough: React.FC<{ track: (t: number) => V2; freq?: number; damp?: number; children: React.ReactNode }> = ({ track, freq = 3.5, damp = 0.3, children }) => {
  const t = useCurrentFrame() / FPS;
  const x = springFollow((s) => track(s).x, t, freq, damp), y = springFollow((s) => track(s).y, t, freq, damp);
  return <g transform={`translate(${x},${y})`}>{children}</g>;
};

/** Soft-body jelly blob that drops and squashes (deterministic: re-simulated up to the current frame, cached). */
const sbCache = new Map<string, V2[][]>();
export const SoftBlob: React.FC<{ cx: number; cy: number; r: number; color: string; floorY: number; dropAt?: number; durationFrames: number }> =
  ({ cx, cy, r, color, floorY, dropAt = 0, durationFrames }) => {
    const f = useCurrentFrame();
    const key = `${cx}|${cy}|${r}|${floorY}|${dropAt}|${durationFrames}`;
    let frames = sbCache.get(key);
    if (!frames) {
      frames = []; const sb = createSoftBody(cx, cy, r); let y = cy, vy = 0;
      for (let i = 0; i < durationFrames; i++) {
        if (i >= dropAt * FPS) { vy += 2600 / (FPS * FPS) * 3; y += vy / FPS * 30 / 30; }
        let impact: V2 = { x: 0, y: 0 };
        if (y + r > floorY) { y = floorY - r; impact = { x: 0, y: -Math.abs(vy) * 4 }; vy = -vy * 0.45; if (Math.abs(vy) < 6) vy = 0; }
        stepSoftBody(sb, cx, y, impact); frames.push(sb.pts.map((p) => ({ ...p })));
      }
      sbCache.set(key, frames);
    }
    return <path d={softBodyPath(frames[Math.min(frames.length - 1, f)])} fill={color} stroke="rgba(255,255,255,0.35)" strokeWidth={3} />;
  };
