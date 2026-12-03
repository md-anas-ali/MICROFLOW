// Module 3: Character Studio. Persistent South-Asian character generator with IK/FK rigs, outfit layers, Bangla
// phoneme->viseme lip-sync (voice-energy corrected), facial-muscle (FACS-style) simulation, gaze, blinks, articulated
// hands, group choreography and dialogue-driven active-speaker switching.
import React, { useMemo } from "react";
import { useCurrentFrame } from "remotion";
import type { BubbleSpec, CharacterSpec, DialogueLine, Expression, Gesture, GroupChoreo, Outfit, Role, ScenePayload, WordTiming } from "../types";
import { FPS } from "../types";
import { clamp, hash01, lerp, mix, pick, shade, smooth, TAU, useEnvelope, useScene, useStage } from "../util";
import { proceduralPose, shoulderOf, skeletonFor, solveFK, type Cycle, type Pose, type V2 } from "./KinematicsAndMotion";
import { buildVisemeTimeline, mouthAt, type VisemeSeg } from "./visemes";

// ---------------------------------------------------------------- persistent identity
export const SKIN = ["#f3d2b3", "#e7b88e", "#d29d6e", "#b97e51", "#9b6340", "#7a4a2e"];
export const HAIRC = ["#17120f", "#231a14", "#2b1d16", "#3a2a1f"];
export interface Identity {
  skin: string; hair: string; hairStyle: "short" | "side" | "curly" | "bald" | "long" | "braid" | "bun" | "pony";
  face: number; moustache: boolean; beard: boolean; glasses: boolean; cap: boolean; bindi: boolean; build: number;
  top: string; bottom: string; accent: string; eye: string; height: number; headRatio: number;
}
const BASE_H: Record<Role, number> = { hero: 1.72, friend: 1.68, elder: 1.62, female: 1.58, child: 1.1 };
export function identityOf(c: Pick<CharacterSpec, "id" | "role" | "outfit" | "height" | "gender">): Identity {
  const id = c.id.replace(/^c\d+_/, "");          // identity ignores the per-scene index prefix: same character_id => same person
  const female = c.role === "female" || c.gender === "female" || c.outfit === "saree";
  const elder = c.role === "elder", child = c.role === "child";
  const skin = pick(SKIN, id, 1);
  const styles: Identity["hairStyle"][] = female ? ["long", "braid", "bun"] : child ? ["short", "pony", "side"] : elder ? ["bald", "short", "side"] : ["short", "side", "curly"];
  const hairStyle = child && female ? "pony" : pick(styles, id, 2);
  const hair = elder ? "#cfd2d6" : pick(HAIRC, id, 3);
  const top = ({
    panjabi: ["#f8fafc", "#fde68a", "#bae6fd", "#bbf7d0", "#fecdd3"], saree: ["#dc2626", "#16a34a", "#2563eb", "#9333ea", "#ea580c", "#0d9488"],
    shirt: ["#2563eb", "#0ea5e9", "#16a34a", "#f59e0b", "#e11d48", "#7c3aed"], jacket: ["#334155", "#1e3a8a", "#064e3b", "#7f1d1d", "#44403c"],
    jersey: ["#15803d", "#dc2626", "#1d4ed8", "#ea580c"], uniform: ["#f8fafc", "#e0f2fe", "#fef9c3"],
  } as Record<Outfit, string[]>)[c.outfit];
  const bottom = ({
    panjabi: ["#f1f5f9", "#e2e8f0"], saree: [], shirt: ["#1f2937", "#374151", "#1e3a8a", "#57534e"], jacket: ["#111827", "#1f2937"],
    jersey: ["#0f172a", "#166534", "#1e3a8a"], uniform: ["#1e3a8a", "#111827", "#14532d"],
  } as Record<Outfit, string[]>)[c.outfit];
  const h = (c.height ?? BASE_H[c.role]) * (0.97 + hash01(id, 9) * 0.06);
  return {
    skin, hair, hairStyle, face: 0.9 + hash01(id, 4) * 0.2, moustache: !female && !child && hash01(id, 5) > (elder ? 0.25 : 0.55),
    beard: !female && !child && (elder ? hash01(id, 6) > 0.4 : hash01(id, 6) > 0.85), glasses: hash01(id, 7) > (elder ? 0.4 : 0.78),
    cap: elder && !female && hash01(id, 8) > 0.45, bindi: female && !child && hash01(id, 10) > 0.35, build: 0.9 + hash01(id, 11) * 0.2,
    top: pick(top, id, 12), bottom: bottom.length ? pick(bottom, id, 13) : "#fff", accent: pick(["#f59e0b", "#ef4444", "#22c55e", "#3b82f6", "#a855f7"], id, 14),
    eye: pick(["#2b1b12", "#3b2a1d", "#1c1917"], id, 15), height: h, headRatio: child ? 0.27 : 0.2,
  };
}

// ---------------------------------------------------------------- facial muscle simulation (FACS action units)
export interface AU { au1: number; au2: number; au4: number; au5: number; au6: number; au7: number; au9: number; au12: number; au15: number; au17: number; au26: number; lidClose: number }
const Z: AU = { au1: 0, au2: 0, au4: 0, au5: 0, au6: 0, au7: 0, au9: 0, au12: 0, au15: 0, au17: 0, au26: 0, lidClose: 0 };
export const EXPR_AU: Record<Expression, Partial<AU>> = {
  neutral: {}, happy: { au6: 0.8, au12: 0.9, au2: 0.2 }, worried: { au1: 0.9, au4: 0.4, au15: 0.4, au7: 0.2 }, surprised: { au1: 0.8, au2: 0.9, au5: 1, au26: 0.7 },
  sad: { au1: 0.9, au4: 0.3, au15: 0.9, au17: 0.5, lidClose: 0.2 }, angry: { au4: 1, au5: 0.4, au7: 0.7, au9: 0.4, au17: 0.4, au15: 0.2 }, thinking: { au1: 0.3, au4: 0.2, au17: 0.4 }, scared: { au1: 1, au2: 0.7, au5: 0.9, au26: 0.4, au15: 0.3 },
};
export function faceAU(expr: Expression, energy: number, t: number, id: string, listening: boolean): AU {
  const e = EXPR_AU[expr] ?? {}; const out: AU = { ...Z };
  (Object.keys(out) as (keyof AU)[]).forEach((k) => { out[k] = (e[k] ?? 0) * (0.85 + 0.15 * Math.min(1, energy * 2)); });
  const mic = Math.sin(t * 1.3 + hash01(id) * 9) * 0.04;
  out.au1 += mic + (energy > 0.55 ? 0.15 : 0); out.au2 += Math.max(0, Math.sin(t * 0.9 + hash01(id, 3) * 7)) * 0.05 + (energy > 0.7 ? 0.2 : 0);   // emphasis brow flashes
  if (listening) { out.au12 = Math.max(out.au12, 0.15); out.au1 += 0.05; }
  return out;
}
export function blinkAt(id: string, frame: number): number {
  const period = Math.round(FPS * (2.2 + hash01(id, 21) * 2.4)), off = Math.floor(hash01(id, 22) * period), ph = (frame + off) % period;
  const d = 5; if (ph >= d) return 0; const k = ph / d; return Math.sin(k * Math.PI);
}

// ---------------------------------------------------------------- dialogue / active speaker
export function activeSpeakerAt(t: number, p: ScenePayload): string | null {
  const d = (p.dialogue ?? []).find((l) => t >= l.start && t <= l.end + 0.15); if (d) return d.speaker;
  const b = (p.bubbles ?? []).filter((x) => x.at != null).find((x) => t >= (x.at ?? 0) && t <= (x.until ?? (x.at ?? 0) + 2.6)); if (b) return b.speaker;
  const spk = (p.characters ?? []).filter((c) => c.speaking); return spk.length === 1 ? spk[0].id : null;
}
/** Words that belong to one character, derived from dialogue lines (time windows) – used to build per-character lip-sync. */
export function wordsFor(id: string, words: WordTiming[] | undefined, dialogue: DialogueLine[] | undefined): WordTiming[] | null {
  if (!words || !words.length) return null;
  if (!dialogue || !dialogue.length) return words;
  const mine = dialogue.filter((d) => d.speaker === id); if (!mine.length) return [];
  return words.filter((w) => mine.some((d) => w.start >= d.start - 0.05 && w.end <= d.end + 0.1));
}

// ---------------------------------------------------------------- group choreography
export function formationSlots(g: GroupChoreo): [number, number][] {
  const n = g.members.length, out: [number, number][] = [];
  for (let i = 0; i < n; i++) {
    const k = n === 1 ? 0.5 : i / (n - 1);
    if (g.formation === "line" || g.formation === "march") out.push([g.cx + (k - 0.5) * g.spread * 2, g.cy]);
    else if (g.formation === "circle") out.push([g.cx + Math.cos((i / n) * TAU - Math.PI / 2) * g.spread, g.cy + Math.sin((i / n) * TAU - Math.PI / 2) * g.spread * 0.18]);
    else if (g.formation === "vee") out.push([g.cx + (k - 0.5) * g.spread * 2, g.cy + Math.abs(k - 0.5) * g.spread * 0.4]);
    else if (g.formation === "conversation") out.push([g.cx + (i % 2 ? 1 : -1) * g.spread * (0.4 + 0.2 * Math.floor(i / 2)), g.cy + (Math.floor(i / 2)) * 0.015]);
    else out.push([g.cx + (hash01(g.members[i], 31) - 0.5) * g.spread * 2, g.cy + (hash01(g.members[i], 32) - 0.5) * 0.04]);
  }
  return out;
}
export interface Placed extends CharacterSpec { px: number; py: number; moving: boolean; speed: number; face: 1 | -1 }
export function placeCharacters(p: ScenePayload, t: number, dur: number): Placed[] {
  const chars = p.characters ?? []; const groups = p.groups ?? [];
  const spk = activeSpeakerAt(t, p); const spkChar = chars.find((c) => c.id === spk);
  const placed = chars.map((c): Placed => {
    let tx = c.x, ty = c.y;
    const g = groups.find((gg) => gg.members.includes(c.id));
    if (g) { const slot = formationSlots(g)[g.members.indexOf(c.id)]; const k = smooth(t / Math.max(0.2, g.arriveAt ?? 1.2)); tx = lerp(c.x, slot[0], k); ty = lerp(c.y, slot[1], k); }
    let moving = false, speed = 0;
    if (c.walkTo) {
      const k = clamp(t / Math.max(0.5, dur * 0.85)); tx = lerp(tx, c.walkTo[0], k); ty = lerp(ty, c.walkTo[1], k);
      moving = k > 0 && k < 1; speed = Math.hypot((c.walkTo[0] - c.x), (c.walkTo[1] - c.y)) / Math.max(0.5, dur * 0.85);
    }
    let face: 1 | -1 = c.facing;
    if (c.walkTo && moving) face = c.walkTo[0] >= tx ? 1 : -1;
    else if (spkChar && spkChar.id !== c.id) { const sx = spkChar === c ? tx : spkChar.x; face = sx >= tx ? 1 : -1; }
    return { ...c, px: tx, py: ty, moving, speed, face };
  });
  return placed;
}

// ---------------------------------------------------------------- drawing helpers
const Limb: React.FC<{ a: V2; b: V2; w: number; c: string; o?: string }> = ({ a, b, w, c, o }) => (
  <g>{o ? <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={o} strokeWidth={w + 3} strokeLinecap="round" /> : null}<line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={c} strokeWidth={w} strokeLinecap="round" /></g>
);
const FINGER_CURL: Record<Gesture, number[]> = {   // thumb,index,middle,ring,pinky : 0 straight .. 1 fully curled
  open: [0.1, 0, 0, 0, 0.05], point: [0.7, 0, 1, 1, 1], fist: [0.8, 1, 1, 1, 1], wave: [0.1, 0, 0, 0, 0], thumbs_up: [0, 1, 1, 1, 1], count: [0.5, 0, 0, 1, 1], pinch: [0.5, 0.55, 0, 0, 0],
};
export const Hand: React.FC<{ at: V2; angle: number; r: number; skin: string; gesture: Gesture; t: number; side: 1 | -1 }> = ({ at, angle, r, skin, gesture, t, side }) => {
  const base = FINGER_CURL[gesture] ?? FINGER_CURL.open; let curl = base;
  if (gesture === "count") { const n = 1 + Math.floor(t * 1.3) % 5; curl = [n >= 5 ? 0 : 1, n >= 1 ? 0 : 1, n >= 2 ? 0 : 1, n >= 3 ? 0 : 1, n >= 4 ? 0 : 1]; }
  const spread = [-1.05, -0.38, -0.05, 0.28, 0.6].map((a) => a * side);
  const lens = [0.8, 1, 1.1, 1, 0.78];
  return (
    <g transform={`translate(${at.x},${at.y}) rotate(${(angle * 180) / Math.PI - 90})`}>
      <ellipse cx={0} cy={-r * 0.3} rx={r * 0.72} ry={r * 0.82} fill={skin} stroke={shade(skin, -0.25)} strokeWidth={1} />
      {curl.map((cv, i) => {
        const bx = (i - 2) * r * 0.32 * (i === 0 ? 1.5 : 1), by = -r * (i === 0 ? 0.2 : 0.85), L = r * 0.62 * lens[i];
        const links = [{ len: L, angle: spread[i] * (i === 0 ? 0.9 : 0.35) - Math.PI / 2 + cv * 0.2 }, { len: L * 0.8, angle: cv * 1.35 * side }, { len: L * 0.6, angle: cv * 1.1 * side }];
        const pts = solveFK({ x: bx, y: by }, links, 0);
        return <polyline key={i} points={pts.map((p) => `${p.x},${p.y}`).join(" ")} fill="none" stroke={skin} strokeWidth={r * 0.3} strokeLinecap="round" strokeLinejoin="round" />;
      })}
    </g>
  );
};

const Eye: React.FC<{ cx: number; cy: number; r: number; gaze: V2; lid: number; eye: string; side: 1 | -1; au: AU }> = ({ cx, cy, r, gaze, lid, eye, side, au }) => {
  const open = clamp(1 - lid - au.lidClose + au.au5 * 0.25 - au.au7 * 0.25, 0.04, 1.15);
  const ir = r * 0.5, gx = clamp(gaze.x, -1, 1) * r * 0.42, gy = clamp(gaze.y, -1, 1) * r * 0.3;
  return (
    <g>
      <ellipse cx={cx} cy={cy} rx={r} ry={r * 0.78 * open} fill="#fff" stroke="#3f2d22" strokeWidth={r * 0.1} />
      <clipPath id={`eyeclip-${Math.round(cx)}-${Math.round(cy)}-${side}`}><ellipse cx={cx} cy={cy} rx={r} ry={r * 0.78 * open} /></clipPath>
      <g clipPath={`url(#eyeclip-${Math.round(cx)}-${Math.round(cy)}-${side})`}>
        <circle cx={cx + gx} cy={cy + gy} r={ir} fill={eye} /><circle cx={cx + gx} cy={cy + gy} r={ir * 0.5} fill="#050505" />
        <circle cx={cx + gx - ir * 0.28} cy={cy + gy - ir * 0.3} r={ir * 0.22} fill="#fff" />
      </g>
    </g>
  );
};

const mouthPath = (cx: number, cy: number, w: number, m: ReturnType<typeof mouthAt>, au: AU) => {
  const half = (w / 2) * (0.62 + 0.55 * m.wide) * (1 - 0.32 * m.round), corner = (au.au12 * -0.22 + au.au15 * 0.2) * w;
  const open = (m.open + au.au26 * 0.5) * w * 0.55, lx = cx - half, rx = cx + half, cyc = cy + corner * 0.4;
  const upperLift = au.au12 * 0.06 * w, lowerDrop = open;
  const upper = `M ${lx} ${cyc + corner} Q ${cx - half * 0.5} ${cy - upperLift - w * 0.05 * (1 - m.press)} ${cx} ${cy - w * 0.035 - upperLift} Q ${cx + half * 0.5} ${cy - upperLift - w * 0.05 * (1 - m.press)} ${rx} ${cyc + corner}`;
  const lower = ` Q ${cx + half * 0.55} ${cy + lowerDrop * 1.45 + w * 0.05} ${cx} ${cy + lowerDrop * 1.5 + w * 0.04} Q ${cx - half * 0.55} ${cy + lowerDrop * 1.45 + w * 0.05} ${lx} ${cyc + corner} Z`;
  return { shape: upper + lower, open, half, line: `M ${lx} ${cyc + corner} Q ${cx} ${cy + corner * 0.2 + (au.au12 > 0.3 ? w * 0.12 * au.au12 : au.au15 > 0.3 ? -w * 0.05 : w * 0.015)} ${rx} ${cyc + corner}` };
};

// ---------------------------------------------------------------- Head
interface HeadProps { id: Identity; cx: number; cy: number; r: number; au: AU; mouth: ReturnType<typeof mouthAt>; gaze: V2; blink: number; tilt: number; role: Role; female: boolean }
const Head: React.FC<HeadProps> = ({ id, cx, cy, r, au, mouth, gaze, blink, tilt, female }) => {
  const rx = r * 0.88 * id.face, ry = r * 1.04, eyeY = cy - ry * 0.04, eyeDx = rx * 0.42, er = r * 0.2;
  const skinD = shade(id.skin, -0.18), mw = rx * 0.9;
  const m = mouthPath(cx, cy + ry * 0.46, mw, mouth, au);
  const browY = eyeY - er * 1.5 - au.au2 * er * 0.5 - au.au1 * er * 0.35 + au.au4 * er * 0.55;
  const brow = (s: 1 | -1) => {
    const inner = browY - au.au1 * er * 0.2 + au.au4 * er * 0.35, outer = browY - au.au2 * er * 0.55 + au.au4 * -er * 0.1 + au.au15 * er * 0.2;
    const x0 = cx + s * eyeDx * 0.4, x1 = cx + s * eyeDx * 1.55;
    return <path key={s} d={`M ${x0} ${inner + (au.au4 > 0.3 ? er * 0.3 : 0)} Q ${(x0 + x1) / 2} ${Math.min(inner, outer) - er * 0.35} ${x1} ${outer + (au.au15 > 0.2 ? er * 0.35 : 0)}`} stroke={id.hair === "#cfd2d6" ? "#9aa0a6" : "#1a120d"} strokeWidth={r * 0.095} fill="none" strokeLinecap="round" />;
  };
  const hairBack = () => {
    const c = id.hair;
    if (id.hairStyle === "long") return <path d={`M ${cx - rx * 1.12} ${cy - ry * 0.2} Q ${cx - rx * 1.3} ${cy + ry * 1.9} ${cx - rx * 0.5} ${cy + ry * 2.1} L ${cx + rx * 0.5} ${cy + ry * 2.1} Q ${cx + rx * 1.3} ${cy + ry * 1.9} ${cx + rx * 1.12} ${cy - ry * 0.2} Z`} fill={c} />;
    if (id.hairStyle === "braid") return <g>{Array.from({ length: 6 }, (_, i) => <ellipse key={i} cx={cx - rx * 0.9 + Math.sin(i * 1.4) * r * 0.08} cy={cy + ry * (0.8 + i * 0.33)} rx={r * (0.17 - i * 0.012)} ry={r * 0.22} fill={c} />)}</g>;
    if (id.hairStyle === "bun") return <circle cx={cx} cy={cy - ry * 1.18} r={r * 0.38} fill={c} />;
    if (id.hairStyle === "pony") return <path d={`M ${cx + rx * 0.9} ${cy - ry * 0.6} Q ${cx + rx * 1.8} ${cy - ry * 0.3} ${cx + rx * 1.3} ${cy + ry * 0.9} Q ${cx + rx * 1.1} ${cy + ry * 0.2} ${cx + rx * 0.8} ${cy - ry * 0.1} Z`} fill={c} />;
    return null;
  };
  const hairFront = () => {
    const c = id.hair, top = cy - ry;
    if (id.hairStyle === "bald") return <path d={`M ${cx - rx * 1.0} ${cy - ry * 0.25} Q ${cx - rx * 1.05} ${cy - ry * 0.6} ${cx - rx * 0.75} ${cy - ry * 0.55} Q ${cx - rx * 0.95} ${cy - ry * 0.4} ${cx - rx * 1.0} ${cy - ry * 0.25} Z`} fill={c} />;
    if (id.hairStyle === "curly") return <g>{Array.from({ length: 9 }, (_, i) => { const a = Math.PI + (i / 8) * Math.PI; return <circle key={i} cx={cx + Math.cos(a) * rx * 1.02} cy={cy - ry * 0.12 + Math.sin(a) * ry * 1.0} r={r * 0.27} fill={c} />; })}</g>;
    const fringeX = id.hairStyle === "side" ? rx * 0.35 : 0;
    return <path d={`M ${cx - rx * 1.08} ${cy - ry * 0.1} Q ${cx - rx * 1.15} ${top - r * 0.22} ${cx} ${top - r * 0.16} Q ${cx + rx * 1.15} ${top - r * 0.22} ${cx + rx * 1.08} ${cy - ry * 0.1} Q ${cx + rx * 0.9} ${cy - ry * 0.62} ${cx + fringeX} ${cy - ry * 0.72} Q ${cx - rx * 0.6} ${cy - ry * 0.55} ${cx - rx * 1.08} ${cy - ry * 0.1} Z`} fill={c} />;
  };
  const gazeEye = { x: gaze.x, y: gaze.y };
  return (
    <g transform={`rotate(${tilt} ${cx} ${cy + ry})`}>
      {hairBack()}
      <ellipse cx={cx - rx * 1.02} cy={cy + ry * 0.05} rx={r * 0.15} ry={r * 0.25} fill={id.skin} stroke={skinD} strokeWidth={1.5} />
      <ellipse cx={cx + rx * 1.02} cy={cy + ry * 0.05} rx={r * 0.15} ry={r * 0.25} fill={id.skin} stroke={skinD} strokeWidth={1.5} />
      <ellipse cx={cx} cy={cy} rx={rx} ry={ry} fill={id.skin} stroke={skinD} strokeWidth={2} />
      {au.au6 > 0.1 ? <><ellipse cx={cx - eyeDx * 1.15} cy={cy + ry * 0.22} rx={r * 0.2} ry={r * 0.13} fill="#e11d48" opacity={0.18 * au.au6} /><ellipse cx={cx + eyeDx * 1.15} cy={cy + ry * 0.22} rx={r * 0.2} ry={r * 0.13} fill="#e11d48" opacity={0.18 * au.au6} /></> : null}
      {hairFront()}
      {id.cap ? <g><path d={`M ${cx - rx * 1.02} ${cy - ry * 0.45} Q ${cx} ${cy - ry * 1.45} ${cx + rx * 1.02} ${cy - ry * 0.45} Z`} fill="#f8fafc" stroke="#cbd5e1" strokeWidth={2} /><rect x={cx - rx * 1.04} y={cy - ry * 0.52} width={rx * 2.08} height={r * 0.12} fill="#e2e8f0" /></g> : null}
      <Eye cx={cx - eyeDx} cy={eyeY} r={er} gaze={gazeEye} lid={blink} eye={id.eye} side={-1} au={au} />
      <Eye cx={cx + eyeDx} cy={eyeY} r={er} gaze={gazeEye} lid={blink} eye={id.eye} side={1} au={au} />
      {brow(-1)}{brow(1)}
      {id.glasses ? <g stroke="#111" strokeWidth={r * 0.05} fill="rgba(186,230,253,0.18)"><circle cx={cx - eyeDx} cy={eyeY} r={er * 1.55} /><circle cx={cx + eyeDx} cy={eyeY} r={er * 1.55} /><line x1={cx - eyeDx + er * 1.55} y1={eyeY} x2={cx + eyeDx - er * 1.55} y2={eyeY} /></g> : null}
      {id.bindi ? <circle cx={cx} cy={eyeY - er * 1.9} r={r * 0.055} fill="#dc2626" /> : null}
      <path d={`M ${cx - r * 0.07} ${eyeY + er * 0.9 - au.au9 * er * 0.2} Q ${cx - r * 0.13} ${cy + ry * 0.22} ${cx} ${cy + ry * 0.24} Q ${cx + r * 0.13} ${cy + ry * 0.22} ${cx + r * 0.07} ${eyeY + er * 0.9 - au.au9 * er * 0.2}`} stroke={skinD} strokeWidth={r * 0.06} fill="none" strokeLinecap="round" />
      {au.au9 > 0.2 ? <path d={`M ${cx - r * 0.2} ${eyeY + er * 1.4} q ${r * 0.06} ${-r * 0.05} ${r * 0.12} 0 M ${cx + r * 0.08} ${eyeY + er * 1.4} q ${r * 0.06} ${-r * 0.05} ${r * 0.12} 0`} stroke={skinD} strokeWidth={2} fill="none" /> : null}
      {id.beard ? <path d={`M ${cx - rx * 0.95} ${cy + ry * 0.2} Q ${cx - rx * 0.9} ${cy + ry * 1.25} ${cx} ${cy + ry * 1.18} Q ${cx + rx * 0.9} ${cy + ry * 1.25} ${cx + rx * 0.95} ${cy + ry * 0.2} Q ${cx + rx * 0.5} ${cy + ry * 0.62} ${cx} ${cy + ry * 0.6} Q ${cx - rx * 0.5} ${cy + ry * 0.62} ${cx - rx * 0.95} ${cy + ry * 0.2} Z`} fill={id.hair} opacity={0.95} /> : null}
      {/* mouth */}
      {m.open > r * 0.03 ? (
        <g><path d={m.shape} fill="#5b1d28" stroke="#3b0f18" strokeWidth={r * 0.05} strokeLinejoin="round" />
          {mouth.teeth > 0.2 ? <rect x={cx - m.half * 0.7} y={cy + ry * 0.46 - r * 0.045} width={m.half * 1.4} height={Math.max(r * 0.05, m.open * 0.45 * mouth.teeth)} fill="#fff" rx={2} clipPath="none" /> : null}
          {mouth.tongue > 0.2 ? <ellipse cx={cx} cy={cy + ry * 0.46 + m.open * 0.95} rx={m.half * 0.5} ry={Math.max(2, m.open * 0.32)} fill="#e56b7a" /> : null}</g>
      ) : <path d={m.line} stroke="#7f1d1d" strokeWidth={r * 0.075} fill="none" strokeLinecap="round" />}
      {id.moustache ? <path d={`M ${cx - mw * 0.62} ${cy + ry * 0.4} Q ${cx - mw * 0.3} ${cy + ry * 0.3} ${cx} ${cy + ry * 0.38} Q ${cx + mw * 0.3} ${cy + ry * 0.3} ${cx + mw * 0.62} ${cy + ry * 0.4} Q ${cx + mw * 0.3} ${cy + ry * 0.45} ${cx} ${cy + ry * 0.42} Q ${cx - mw * 0.3} ${cy + ry * 0.45} ${cx - mw * 0.62} ${cy + ry * 0.4} Z`} fill={id.hair === "#cfd2d6" ? "#aab0b6" : "#17120f"} /> : null}
      {female && id.hairStyle === "long" ? null : null}
    </g>
  );
};

// ---------------------------------------------------------------- Body + outfit
const Torso: React.FC<{ pose: Pose; sk: ReturnType<typeof skeletonFor>; id: Identity; outfit: Outfit; female: boolean; t: number }> = ({ pose, sk, id, outfit, female, t }) => {
  const sL = shoulderOf(pose, sk, 1), sR = shoulderOf(pose, sk, -1), w = sk.torso * 0.46 * id.build, hw = sk.torso * (female ? 0.4 : 0.36) * id.build;
  const top = id.top, edge = shade(top, -0.3), hipL = { x: pose.hip.x - hw, y: pose.hip.y }, hipR = { x: pose.hip.x + hw, y: pose.hip.y };
  const base = `M ${sL.x - w * 0.12} ${sL.y} L ${sR.x + w * 0.12} ${sR.y} L ${hipR.x} ${hipR.y} L ${hipL.x} ${hipL.y} Z`;
  const kneeY = pose.hip.y + sk.thigh * 0.85;
  const n = Math.floor(hash01(id.top, 77) * 90) + 10;
  switch (outfit) {
    case "panjabi": return (
      <g>
        <path d={`M ${sL.x - w * 0.14} ${sL.y} L ${sR.x + w * 0.14} ${sR.y} L ${hipR.x + w * 0.2} ${kneeY} L ${hipL.x - w * 0.2} ${kneeY} Z`} fill={top} stroke={edge} strokeWidth={2} />
        <path d={`M ${pose.chest.x - 4} ${sL.y} L ${pose.chest.x} ${pose.chest.y + sk.torso * 0.35} L ${pose.chest.x + 4} ${sR.y}`} stroke={edge} strokeWidth={3} fill="none" />
        {[0.12, 0.24, 0.36].map((k, i) => <circle key={i} cx={pose.chest.x} cy={pose.chest.y + sk.torso * k} r={2.6} fill={id.accent} />)}
        <path d={`M ${hipL.x - w * 0.2} ${kneeY} L ${hipR.x + w * 0.2} ${kneeY}`} stroke={id.accent} strokeWidth={2.5} />
      </g>);
    case "saree": {
      const hemY = pose.footL.y > pose.footR.y ? pose.footL.y : pose.footR.y;
      return (
        <g>
          <path d={`M ${hipL.x - w * 0.25} ${hipL.y - sk.torso * 0.04} L ${hipR.x + w * 0.25} ${hipR.y - sk.torso * 0.04} L ${Math.max(pose.footL.x, pose.footR.x) + w * 0.35} ${hemY} L ${Math.min(pose.footL.x, pose.footR.x) - w * 0.35} ${hemY} Z`} fill={top} stroke={edge} strokeWidth={2} />
          {[0.2, 0.4, 0.6, 0.8].map((k, i) => <path key={i} d={`M ${lerp(hipL.x, hipR.x, k)} ${hipL.y} L ${lerp(Math.min(pose.footL.x, pose.footR.x) - w * 0.3, Math.max(pose.footL.x, pose.footR.x) + w * 0.3, k)} ${hemY}`} stroke={shade(top, -0.18)} strokeWidth={2} />)}
          <path d={`M ${hipL.x - w * 0.25} ${hemY - 6} L ${hipR.x + w * 0.25} ${hemY - 6}`} stroke={id.accent} strokeWidth={6} />
          <path d={base} fill={shade(top, 0.25)} stroke={edge} strokeWidth={2} />
          <path d={`M ${sL.x} ${sL.y} L ${sL.x + w * 0.5} ${sL.y} L ${hipR.x} ${hipR.y + sk.torso * 0.1} L ${hipR.x - w * 0.5} ${hipR.y + sk.torso * 0.1} Z`} fill={top} stroke={edge} strokeWidth={2} opacity={0.96} />
          <path d={`M ${sL.x + w * 0.24} ${sL.y} L ${hipR.x - w * 0.24} ${hipR.y + sk.torso * 0.1}`} stroke={id.accent} strokeWidth={5} />
        </g>);
    }
    case "jacket": return (
      <g>
        <path d={base} fill={top} stroke={edge} strokeWidth={2} />
        <path d={`M ${pose.chest.x - w * 0.3} ${sL.y} L ${pose.chest.x} ${pose.chest.y + sk.torso * 0.45} L ${pose.chest.x + w * 0.3} ${sR.y} Z`} fill="#e2e8f0" />
        <path d={`M ${pose.chest.x} ${pose.chest.y + sk.torso * 0.1} L ${pose.chest.x} ${pose.hip.y}`} stroke={shade(top, 0.35)} strokeWidth={2.5} />
        <path d={`M ${sL.x} ${sL.y} L ${pose.chest.x - 2} ${pose.chest.y + sk.torso * 0.42}`} stroke={shade(top, -0.4)} strokeWidth={4} /><path d={`M ${sR.x} ${sR.y} L ${pose.chest.x + 2} ${pose.chest.y + sk.torso * 0.42}`} stroke={shade(top, -0.4)} strokeWidth={4} />
      </g>);
    case "jersey": return (
      <g>
        <path d={base} fill={top} stroke={edge} strokeWidth={2} />
        {[0.2, 0.4, 0.6, 0.8].map((k) => <path key={k} d={`M ${lerp(sL.x, hipL.x, k) } ${lerp(sL.y, hipL.y, k)} L ${lerp(sR.x, hipR.x, k)} ${lerp(sR.y, hipR.y, k)}`} stroke={shade(top, 0.28)} strokeWidth={4} />)}
        <text x={pose.chest.x} y={pose.chest.y + sk.torso * 0.5} textAnchor="middle" fontSize={sk.torso * 0.36} fontWeight={900} fill="#fff" stroke={edge} strokeWidth={1.5} paintOrder="stroke" fontFamily="sans-serif">{n}</text>
      </g>);
    case "uniform": return (
      <g>
        <path d={base} fill={top} stroke="#cbd5e1" strokeWidth={2} />
        <path d={`M ${pose.chest.x - 5} ${sL.y} L ${pose.chest.x} ${pose.chest.y + sk.torso * 0.12} L ${pose.chest.x + 5} ${sR.y}`} fill="none" stroke="#94a3b8" strokeWidth={3} />
        {female ? <path d={`M ${sL.x - 2} ${sL.y + 2} Q ${pose.chest.x} ${pose.chest.y + sk.torso * 0.5} ${hipR.x} ${hipR.y - sk.torso * 0.1}`} stroke={id.accent} strokeWidth={9} fill="none" opacity={0.9} /> : <path d={`M ${pose.chest.x - 6} ${pose.chest.y + sk.torso * 0.04} L ${pose.chest.x + 6} ${pose.chest.y + sk.torso * 0.04} L ${pose.chest.x + 3} ${pose.chest.y + sk.torso * 0.58} L ${pose.chest.x} ${pose.chest.y + sk.torso * 0.64} L ${pose.chest.x - 3} ${pose.chest.y + sk.torso * 0.58} Z`} fill={id.accent} />}
        <rect x={pose.chest.x + w * 0.2} y={pose.chest.y + sk.torso * 0.18} width={w * 0.2} height={w * 0.22} rx={3} fill={id.accent} opacity={0.9} />
      </g>);
    default: return (
      <g>
        <path d={base} fill={top} stroke={edge} strokeWidth={2} />
        <path d={`M ${pose.chest.x - w * 0.22} ${sL.y} L ${pose.chest.x} ${pose.chest.y + sk.torso * 0.14} L ${pose.chest.x + w * 0.22} ${sR.y} Z`} fill={shade(top, 0.2)} />
        <rect x={pose.chest.x - 1.5} y={pose.chest.y + sk.torso * 0.15} width={3} height={sk.torso * 0.62} fill={shade(top, -0.2)} />
      </g>);
  }
};

// ---------------------------------------------------------------- full character
export interface CharacterViewProps { c: Placed; t: number; frame: number; payload: ScenePayload; ph: number; speaking: boolean; listeningTo?: string | null; segs: VisemeSeg[] | null; energy: number; emotionEnergy: number }
export const CharacterView: React.FC<CharacterViewProps> = ({ c, t, frame, payload, ph, speaking, segs, energy, emotionEnergy, listeningTo }) => {
  const id = useMemo(() => identityOf(c), [c.id, c.role, c.outfit, c.height, c.gender]);   // eslint-disable-line react-hooks/exhaustive-deps
  const female = c.role === "female" || c.gender === "female" || c.outfit === "saree";
  const sk = skeletonFor(ph);
  const cycle: Cycle = (c.moving ? (c.speed > 0.2 ? "run" : "walk") : (c.action as Cycle | undefined) ?? (speaking ? "talk" : "idle")) as Cycle;
  const lookTarget = c.gazeTarget && c.gazeTarget !== "camera" ? (payload.characters ?? []).find((o) => o.id === c.gazeTarget) : null;
  const pointAt: V2 | undefined = cycle === "point" && lookTarget ? { x: (lookTarget.x - c.px) * 900, y: (lookTarget.y - c.py) * 900 - ph * 0.5 } : undefined;
  const pose = proceduralPose(cycle, t + hash01(c.id) * 2, sk, 1, pointAt && pointAt.x < 0 ? { x: -pointAt.x, y: pointAt.y } : pointAt, speaking ? 1 : 0.5);
  const headR = ph * id.headRatio * 0.5 * (female ? 0.95 : 1);
  const headC: V2 = { x: pose.head.x, y: pose.head.y - headR * 0.4 };
  const nod = listeningTo ? Math.sin(t * 2.4 + hash01(c.id) * 5) * 2.2 : speaking ? Math.sin(t * 3.3) * 1.6 : 0;
  const gazeTargetC = lookTarget ?? (listeningTo ? (payload.characters ?? []).find((o) => o.id === listeningTo) : null);
  const gaze: V2 = gazeTargetC ? { x: clamp((gazeTargetC.x - c.px) * 6 * c.face, -1, 1), y: clamp((gazeTargetC.y - c.py) * 3 - 0.1, -1, 1) } : { x: Math.sin(t * 0.5 + hash01(c.id, 5) * 6) * 0.25, y: Math.sin(t * 0.37 + hash01(c.id, 8) * 6) * 0.12 };
  const au = faceAU(c.expression, emotionEnergy, t, c.id, !!listeningTo);
  const m = mouthAt(speaking ? segs : null, t, speaking ? energy : null);
  const blink = blinkAt(c.id, frame);
  const gesture: Gesture = c.gesture ?? (cycle === "point" ? "point" : cycle === "cheer" ? "fist" : cycle === "talk" ? (Math.floor(t * 0.8) % 3 === 0 ? "open" : "count") : cycle === "wave" ? "wave" : "open");
  const sLeft = shoulderOf(pose, sk, 1), sRight = shoulderOf(pose, sk, -1);
  const lw = ph * 0.036, tw = ph * 0.05, skin = id.skin, skinO = shade(skin, -0.25);
  const pants = id.bottom, longSleeve = c.outfit === "panjabi" || c.outfit === "jacket" || c.outfit === "saree" && false;
  const sleeve = c.outfit === "jacket" ? shade(id.top, -0.08) : id.top;
  const handR = ph * 0.034;
  const hAng = (el: V2, h: V2) => Math.atan2(h.y - el.y, h.x - el.x);
  const bare = c.outfit === "saree" || c.outfit === "jersey" || c.outfit === "shirt" || c.outfit === "uniform";
  const legCol = c.outfit === "saree" ? "transparent" : pants;
  const shortsJersey = c.outfit === "jersey";
  const shoeCol = "#1c1917";
  const rootY = pose.bob;
  return (
    <g transform={`translate(0,${-rootY * 0})`}>
      <ellipse cx={0} cy={2} rx={ph * 0.2} ry={ph * 0.022} fill="rgba(0,0,0,0.25)" />
      {/* far arm + far leg */}
      <Limb a={sRight} b={pose.elbowR} w={lw} c={bare && c.outfit !== "uniform" ? skin : sleeve} o={skinO} /><Limb a={pose.elbowR} b={pose.handR} w={lw * 0.88} c={longSleeve ? sleeve : skin} o={skinO} />
      <Hand at={pose.handR} angle={hAng(pose.elbowR, pose.handR)} r={handR} skin={skin} gesture={gesture === "point" && pose.handR === pose.handL ? "open" : "open"} t={t} side={-1} />
      <Limb a={{ x: pose.hip.x - sk.torso * 0.1, y: pose.hip.y }} b={pose.kneeR} w={tw} c={shortsJersey ? skin : legCol} /><Limb a={pose.kneeR} b={pose.footR} w={tw * 0.85} c={shortsJersey ? "#f8fafc" : legCol} />
      <ellipse cx={pose.footR.x + 8} cy={pose.footR.y - 3} rx={ph * 0.04} ry={ph * 0.018} fill={shoeCol} />
      {/* near leg */}
      <Limb a={{ x: pose.hip.x + sk.torso * 0.1, y: pose.hip.y }} b={pose.kneeL} w={tw} c={shortsJersey ? skin : legCol} /><Limb a={pose.kneeL} b={pose.footL} w={tw * 0.85} c={shortsJersey ? "#f8fafc" : legCol} />
      <ellipse cx={pose.footL.x + 8} cy={pose.footL.y - 3} rx={ph * 0.04} ry={ph * 0.018} fill={shoeCol} />
      {shortsJersey ? <g><Limb a={{ x: pose.hip.x - sk.torso * 0.1, y: pose.hip.y }} b={{ x: lerp(pose.hip.x, pose.kneeR.x, 0.55), y: lerp(pose.hip.y, pose.kneeR.y, 0.55) }} w={tw * 1.25} c={id.bottom} /><Limb a={{ x: pose.hip.x + sk.torso * 0.1, y: pose.hip.y }} b={{ x: lerp(pose.hip.x, pose.kneeL.x, 0.55), y: lerp(pose.hip.y, pose.kneeL.y, 0.55) }} w={tw * 1.25} c={id.bottom} /></g> : null}
      {/* neck + torso */}
      <Limb a={pose.chest} b={{ x: headC.x, y: headC.y + headR * 0.9 }} w={ph * 0.04} c={skin} o={skinO} />
      <Torso pose={pose} sk={sk} id={id} outfit={c.outfit} female={female} t={t} />
      {/* near arm */}
      <Limb a={sLeft} b={pose.elbowL} w={lw} c={bare && c.outfit !== "uniform" ? sleeve : sleeve} o={shade(sleeve, -0.3)} /><Limb a={pose.elbowL} b={pose.handL} w={lw * 0.88} c={longSleeve ? sleeve : skin} o={longSleeve ? shade(sleeve, -0.3) : skinO} />
      <Hand at={pose.handL} angle={hAng(pose.elbowL, pose.handL)} r={handR} skin={skin} gesture={gesture} t={t} side={1} />
      <Head id={id} cx={headC.x} cy={headC.y} r={headR} au={au} mouth={m} gaze={gaze} blink={blink} tilt={(emotionEnergy - 0.5) * 2 + nod + (c.expression === "thinking" ? -5 : 0) + (c.expression === "sad" ? 4 : 0)} role={c.role} female={female} />
    </g>
  );
};

/** Draws every character of the scene (persistent identity, choreography, active-speaker switching). */
export const CharacterStage: React.FC = () => {
  const frame = useCurrentFrame(); const st = useStage(); const { payload, durationFrames } = useScene(); const env = useEnvelope();
  const t = frame / FPS, dur = durationFrames / FPS;
  const chars = payload.characters ?? [];
  const placed = useMemo(() => placeCharacters(payload, t, dur), [payload, t, dur]);
  const spk = activeSpeakerAt(t, payload);
  const seg = useMemo(() => {
    const out: Record<string, VisemeSeg[] | null> = {};
    for (const c of chars) { const w = wordsFor(c.id, payload.words, payload.dialogue); out[c.id] = w ? buildVisemeTimeline(w) : null; }
    return out;
  }, [chars, payload.words, payload.dialogue]);
  const emo = (payload.audioSync?.emotionCurve ?? []); const cur = emo.length ? emo.reduce((a, b) => (Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a)) : null;
  const sorted = [...placed].sort((a, b) => a.py - b.py);
  const maxH = st.stageBox.h * 0.86;
  return (
    <g>
      {sorted.map((c) => {
        const base = (payload.camera?.focusSubject === c.id ? 1.02 : 1) * st.stageBox.h * 0.62;
        const ph = Math.min(maxH, base * c.scale * (c.height ?? BASE_H[c.role]) / 1.7);
        const speaking = spk ? spk === c.id : c.speaking && env > 0.05;
        const heldDialogue = (payload.dialogue ?? []).length > 0;
        const talking = heldDialogue ? spk === c.id : speaking;
        return (
          <g key={c.id} transform={`translate(${c.px * st.w},${c.py * st.h}) scale(${c.face},1)`}>
            <CharacterView c={c} t={t} frame={frame} payload={payload} ph={ph} speaking={talking} listeningTo={spk && spk !== c.id ? spk : null}
              segs={seg[c.id] ?? null} energy={heldDialogue ? (talking ? Math.max(env, 0.35) : 0) : env} emotionEnergy={cur ? cur.energy : 0.4} />
          </g>
        );
      })}
    </g>
  );
};
