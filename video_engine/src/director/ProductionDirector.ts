// ProductionDirector (Node-only). Takes whatever the workflow's Model Controller produced (new engine fields, legacy node_scene
// payloads, or aliases) and turns it into a validated, conflict-free ScenePayload plus a QA report.
//
// Pipeline:  normalize -> asset resolver -> scene director -> pacing -> storyboard/anti-overlap -> continuity -> pose/geometry
//            -> A/V sync -> Bengali subtitle check -> quality optimizer  ...render...  -> visual error guard -> final QA report.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import * as opentype from "opentype.js";
import {
  ASPECTS, DIMS, FPS, MODES,
  type Aspect, type BubbleSpec, type CameraSpec, type CharacterSpec, type EmotionLabel, type EnvSpec, type Expression, type Mode, type Outfit,
  type PacingSpec, type Role, type ScenePayload, type WordTiming,
} from "../types";
import { analyzeAudio, buildAudioSync, probeDuration, run, snapToFrame, type AudioAnalysis } from "../engines/AudioMasteringSync";
import { simulateWorld } from "../engines/physicsCore";
import { autoTrim, hashPayload } from "../engines/nleCore";

// ------------------------------------------------------------------ tiny helpers
const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const num = (v: unknown, d: number) => (typeof v === "number" && Number.isFinite(v) ? v : typeof v === "string" && v.trim() !== "" && Number.isFinite(+v) ? +v : d);
const str = (v: unknown, d = "") => (typeof v === "string" ? v : v == null ? d : String(v));
const oneOf = <T extends string>(v: unknown, list: readonly T[], d: T): T => (list as readonly string[]).includes(String(v)) ? (v as T) : d;
const obj = (v: unknown): Record<string, any> => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, any>) : {});
const arr = <T = any>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
const nfc = (s: string) => s.normalize("NFC");

export type Level = "info" | "warn" | "error";
export interface Issue { level: Level; stage: string; code: string; msg: string; fixed?: boolean }
export interface QualityPlan { scale: number; crf: number; concurrency: number; jpegQuality: number; gl: "swangle" | "angle"; draft: boolean; reason: string[] }
export interface DirectorOptions {
  audioFile?: string | null; fontPath?: string | null; draft?: boolean; preview?: boolean; workDir: string; attempt?: number;
  memGB?: number; cpus?: number; env?: Record<string, string | undefined>;
}
export interface DirectorResult {
  payload: ScenePayload; issues: Issue[]; quality: QualityPlan; analysis: AudioAnalysis | null; assets: AssetReport; continuity: ContinuityReport;
  stages: string[]; hash: string; trim?: { inSec: number; outSec: number };
}

// ------------------------------------------------------------------ 1. normalise (aliases + legacy payloads)
const ASPECT_ALIAS: Record<string, Aspect> = { "9:16": "9:16", "9x16": "9:16", vertical: "9:16", portrait: "9:16", short: "9:16", reel: "9:16", "16:9": "16:9", "16x9": "16:9", horizontal: "16:9", landscape: "16:9", wide: "16:9", youtube: "16:9", "1:1": "1:1", "1x1": "1:1", square: "1:1" };
const MODE_ALIAS: Record<string, Mode> = { story: "2d_story", "2d": "2d_story", animation: "cartoon", edu: "explainer", educational: "explainer", docu: "documentary", chalk: "whiteboard", info: "infographic", maps: "map", motion: "motion_graphics", mograph: "motion_graphics" };
const ROLES: Role[] = ["hero", "friend", "elder", "female", "child"];
const OUTFITS: Outfit[] = ["panjabi", "saree", "shirt", "jacket", "jersey", "uniform"];
const EXPRS: Expression[] = ["neutral", "happy", "worried", "surprised", "sad", "angry", "thinking", "scared"];
const ENV_SETS: EnvSpec["set"][] = ["village", "dhaka", "city", "room", "road", "highway", "bridge", "forest", "mountain", "railway", "airport", "historic", "ocean", "space", "abstract", "lab", "field"];
const ENV_LEGACY: Record<string, EnvSpec["set"]> = { underwater: "ocean", sea: "ocean", river: "ocean", countryside: "village", town: "city", indoor: "room", home: "room", school: "room", station: "railway", fort: "historic", mosque: "historic", sky: "airport", cosmos: "space", whiteboard: "abstract", studio: "abstract", laboratory: "lab" };
const ENV_KEYS: [RegExp, EnvSpec["set"]][] = [
  [/village|গ্রাম|পুকুর|ধানক্ষেত|মাঠ|নৌকা/i, "village"], [/dhaka|ঢাকা|রাজধানী/i, "dhaka"], [/city|শহর|বিল্ডিং|অফিস/i, "city"], [/bridge|সেতু|ব্রিজ/i, "bridge"],
  [/train|রেল|ট্রেন|স্টেশন/i, "railway"], [/plane|airport|বিমান|এয়ারপোর্ট/i, "airport"], [/forest|বন|জঙ্গল|সুন্দরবন/i, "forest"], [/mountain|পাহাড়|পর্বত/i, "mountain"],
  [/sea|ocean|সাগর|সমুদ্র|নদী/i, "ocean"], [/space|মহাকাশ|গ্রহ|নক্ষত্র/i, "space"], [/lab|গবেষণাগার|পরীক্ষাগার/i, "lab"], [/room|ঘর|বাসা|রান্নাঘর|স্কুল|ক্লাস/i, "room"],
  [/road|highway|রাস্তা|সড়ক|হাইওয়ে/i, "road"], [/fort|mosque|মসজিদ|দুর্গ|লালবাগ|ঐতিহাসিক|মিনার/i, "historic"],
];
const EMO_KEYS: [RegExp, EmotionLabel][] = [
  [/মৃত্যু|কান্না|দুঃখ|হারিয়ে|কষ্ট|বিদায|sad|cry/i, "sad"], [/রাগ|ক্ষোভ|চিৎকার|angry|শত্রু/i, "angry"], [/হঠাৎ|ভয়|বিপদ|রহস্য|অন্ধকার|সাবধান|tense|danger/i, "tense"],
  [/আনন্দ|খুশি|জয়|উৎসব|হাসি|joy|happy|সফল/i, "joy"], [/অবাক|আশ্চর্য|দারুণ|excited|বিস্ময়/i, "excited"],
];

/** Accepts the new engine schema (style, aspect_ratio, characters, dialogue_bubbles, environment, camera, physics_vfx, typography, edu_graphics, composition, audio_sync, pacing)
 *  and the legacy node_scene payload, and returns a fully-populated ScenePayload (every optional engine block gets sane defaults). */
export function normalizePayload(rawIn: unknown): ScenePayload {
  const r = obj(rawIn);
  const aspect = ASPECT_ALIAS[str(r.aspect ?? r.aspect_ratio ?? r.ratio, "9:16").toLowerCase()] ?? "9:16";
  const styleRaw = str(r.mode ?? r.style, "2d_story").toLowerCase();
  const mode: Mode = (MODES as string[]).includes(styleRaw) ? (styleRaw as Mode) : MODE_ALIAS[styleRaw] ?? "2d_story";
  const durationSec = clamp(num(r.durationSec ?? r.duration ?? r.duration_sec, 5), 0.5, 120);
  const bgRaw = str(r.background ?? r.bg, "#1e3a5f"); const background = /^#[0-9a-f]{6}$/i.test(bgRaw) ? bgRaw : /^#[0-9a-f]{3}$/i.test(bgRaw) ? "#" + [...bgRaw.slice(1)].map((c) => c + c).join("") : "#1e3a5f";
  const lines = arr(r.lines).map((l: any) => (typeof l === "string" ? { text: l, at: 0.2 } : { text: nfc(str(l?.text)), at: clamp(num(l?.at, 0.2), 0, durationSec) })).filter((l) => l.text.trim());
  const characters: CharacterSpec[] = arr(r.characters).map((c: any, i: number) => {
    const role = oneOf(c?.role, ROLES, i === 0 ? "hero" : "friend");
    return {
      id: str(c?.id ?? c?.character_id ?? c?.name, `c${i}`).replace(/\s+/g, "_"), role, outfit: oneOf(c?.outfit, OUTFITS, role === "female" ? "saree" : role === "child" ? "shirt" : "shirt"),
      x: clamp(num(c?.x, (i + 1) / (arr(r.characters).length + 1)), 0.04, 0.96), y: clamp(num(c?.y, 0.82), 0.6, 0.95), scale: clamp(num(c?.scale, 1), 0.4, 2.2),
      height: c?.height != null ? clamp(num(c.height, 1.7), 0.6, 2.2) : undefined, facing: num(c?.facing, i % 2 ? -1 : 1) < 0 ? -1 : 1,
      expression: oneOf(c?.expression, EXPRS, "neutral"), speaking: !!c?.speaking, walking: !!c?.walking,
      action: c?.action, gesture: c?.gesture, gazeTarget: c?.gazeTarget ?? c?.gaze, walkTo: Array.isArray(c?.walkTo) && c.walkTo.length === 2 ? [clamp(num(c.walkTo[0], 0.5), 0, 1), clamp(num(c.walkTo[1], 0.82), 0.6, 0.95)] : undefined,
      group: c?.group, gender: c?.gender === "female" || role === "female" ? "female" : c?.gender === "male" ? "male" : undefined, name: c?.name,
    } as CharacterSpec;
  });
  const bubbles: BubbleSpec[] = arr(r.bubbles ?? r.dialogue_bubbles).map((b: any) => ({
    text: nfc(str(b?.text)), speaker: str(b?.speaker ?? b?.who, characters[0]?.id ?? "c0"), side: oneOf(b?.side, ["left", "right", "up", "down"] as const, "up"),
    at: b?.at != null ? clamp(num(b.at, 0), 0, durationSec) : undefined, until: b?.until != null ? clamp(num(b.until, durationSec), 0, durationSec) : undefined, tone: oneOf(b?.tone, ["say", "shout", "whisper", "think"] as const, "say"),
  })).filter((b) => b.text.trim());
  const envRaw = r.env ?? r.environment; let env: EnvSpec | undefined;
  if (typeof envRaw === "string") env = { set: ENV_LEGACY[envRaw] ?? oneOf(envRaw, ENV_SETS, "abstract"), timeOfDay: "day", weather: "none" };
  else if (envRaw && typeof envRaw === "object") {
    const e = obj(envRaw); const setRaw = str(e.set ?? e.kind ?? e.type, "abstract");
    env = { ...e, set: ENV_LEGACY[setRaw] ?? oneOf(setRaw, ENV_SETS, "abstract"), timeOfDay: oneOf(e.timeOfDay ?? e.time_of_day ?? e.time, ["dawn", "day", "dusk", "night"] as const, "day"),
      weather: oneOf(e.weather, ["none", "fog", "rain", "snow", "fire", "sparks", "ocean_waves", "storm"] as const, "none"), crowd: e.crowd != null ? clamp(Math.round(num(e.crowd, 0)), 0, 80) : undefined, traffic: e.traffic != null ? clamp(Math.round(num(e.traffic, 0)), 0, 20) : undefined } as EnvSpec;
  }
  const cam = r.camera ? { ...obj(r.camera) } : undefined;
  const camera: CameraSpec | undefined = cam ? ({ move: oneOf(cam.move, ["zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "hold", "orbit", "handheld"] as const, "zoom_in"), amount: clamp(num(cam.amount, 0.4), 0, 1.5), ...cam, grain: clamp(num(cam.grain ?? r.grain, 0), 0, 0.3) } as CameraSpec) : undefined;
  const physics = r.physics ?? r.physics_vfx;
  const aud = r.audioSync ?? r.audio_sync;
  return {
    idx: Math.max(0, Math.round(num(r.idx ?? r.scene ?? r.index, 0))), sceneTransition: ["fade", "slide", "zoom", "wipe", "none"].includes(r.sceneTransition) ? r.sceneTransition : undefined, durationSec, aspect, mode, background, image: typeof r.image === "string" && r.image ? r.image : null, bgVideo: typeof r.bgVideo === "string" && r.bgVideo ? r.bgVideo : null, lines,
    caption: nfc(str(r.caption ?? r.subtitle)), glow: arr<string>(r.glow).map((g) => nfc(str(g))).filter(Boolean), fontFamily: str(r.fontFamily, "Noto Sans Bengali"),
    voiceEnvelope: Array.isArray(r.voiceEnvelope) ? r.voiceEnvelope.map((v: unknown) => clamp(num(v, 0))) : undefined,
    words: arr(r.words).map((w: any) => ({ start: num(w?.start, 0), end: num(w?.end, 0), text: nfc(str(w?.text)) })).filter((w) => w.text && w.end >= w.start),
    characters, groups: arr(r.groups), bubbles, dialogue: arr(r.dialogue).map((d: any) => ({ speaker: str(d?.speaker, "narrator"), text: nfc(str(d?.text)), start: num(d?.start, 0), end: num(d?.end, 0), emotion: d?.emotion, gender: d?.gender })),
    env, map: r.map, phoneText: r.phoneText ? nfc(str(r.phoneText)) : undefined, camera, physics: physics ? obj(physics) : undefined, typography: r.typography ? obj(r.typography) : undefined,
    edu: r.edu ?? r.edu_graphics, composition: r.composition ? obj(r.composition) : undefined, audioSync: aud ? { reverb: "none", ...obj(aud) } : undefined, pacing: r.pacing ? obj(r.pacing) : undefined,
    emotion: r.emotion ? oneOf(r.emotion, ["calm", "excited", "sad", "angry", "tense", "joy"] as const, "calm") : undefined, topic: r.topic ? str(r.topic) : undefined, grain: clamp(num(r.grain, 0), 0, 0.3),
  } as ScenePayload;
}

// ------------------------------------------------------------------ 2. asset dependency resolver
export interface AssetReport { audio: string | null; image: string | null; bgVideo?: string | null; font: string | null; fontsTried: string[]; missing: string[]; ok: boolean }
export const FONT_CANDIDATES = ["/tmp/fonts/NotoSansBengali-Bold.ttf", "/usr/share/fonts/custom/NotoSansBengali-Bold.ttf", "/tmp/fonts/HindSiliguri-Bold.ttf", "/usr/share/fonts/custom/HindSiliguri-Bold.ttf"];
export function resolveAssets(p: ScenePayload, o: DirectorOptions, issues: Issue[]): AssetReport {
  const rep: AssetReport = { audio: null, image: null, font: null, fontsTried: [], missing: [], ok: true };
  if (o.audioFile) { if (fs.existsSync(o.audioFile) && fs.statSync(o.audioFile).size > 256) rep.audio = o.audioFile; else { rep.missing.push(o.audioFile); issues.push({ level: "error", stage: "assets", code: "audio_missing", msg: `audio missing/empty: ${o.audioFile}` }); rep.ok = false; } }
  if (p.image) { const img = path.resolve(p.image); if (fs.existsSync(img) && fs.statSync(img).size > 64) rep.image = img; else { rep.missing.push(p.image); p.image = null; issues.push({ level: "warn", stage: "assets", code: "image_missing", msg: `background image missing, using procedural backdrop: ${p.image}`, fixed: true }); } }
  if (p.bgVideo) { const bv = path.resolve(p.bgVideo); if (fs.existsSync(bv) && fs.statSync(bv).size > 2048) rep.bgVideo = bv; else { rep.missing.push(p.bgVideo); issues.push({ level: "warn", stage: "assets", code: "bgvideo_missing", msg: `background footage missing, using procedural backdrop: ${p.bgVideo}`, fixed: true }); p.bgVideo = null; } }
  const cands = [o.fontPath, ...FONT_CANDIDATES].filter(Boolean) as string[]; rep.fontsTried = cands;
  rep.font = cands.find((f) => { try { return fs.statSync(f).size > 1000; } catch { return false; } }) ?? null;
  if (!rep.font) issues.push({ level: "warn", stage: "assets", code: "font_missing", msg: "no Bangla font file found; Chromium system fonts (HarfBuzz) will shape the text", fixed: true });
  return rep;
}

// ------------------------------------------------------------------ 3/4. scene director + pacing
const MODE_CAM: Record<Mode, CameraSpec["move"]> = { "2d_story": "zoom_in", cartoon: "handheld", explainer: "hold", documentary: "pan_right", whiteboard: "hold", infographic: "hold", map: "zoom_in", motion_graphics: "orbit" };
const EMO_LUT: Record<EmotionLabel, NonNullable<CameraSpec["lut"]>> = { calm: "neutral", excited: "warm", sad: "sad", angry: "tension", tense: "tension", joy: "joy" };
const EMO_EXPR: Record<EmotionLabel, Expression> = { calm: "neutral", excited: "surprised", sad: "sad", angry: "angry", tense: "scared", joy: "happy" };
export function inferEmotion(p: ScenePayload, a: AudioAnalysis | null): EmotionLabel {
  if (p.emotion) return p.emotion;
  const text = [p.caption, ...p.lines.map((l) => l.text), ...(p.bubbles ?? []).map((b) => b.text)].join(" ");
  for (const [re, e] of EMO_KEYS) if (re.test(text)) return e;
  if (a?.emotionCurve.length) { const c: Record<string, number> = {}; for (const e of a.emotionCurve) c[e.label] = (c[e.label] ?? 0) + e.energy; const best = Object.entries(c).sort((x, y) => y[1] - x[1])[0]; if (best) return best[0] as EmotionLabel; }
  return "calm";
}
export function directScene(p: ScenePayload, a: AudioAnalysis | null, issues: Issue[]): void {
  p.emotion = inferEmotion(p, a);
  const text = [p.caption, p.topic ?? "", ...p.lines.map((l) => l.text)].join(" ");
  if (!p.env && ["2d_story", "cartoon", "documentary"].includes(p.mode)) { const hit = ENV_KEYS.find(([re]) => re.test(text)); p.env = { set: hit ? hit[1] : "abstract", timeOfDay: "day", weather: "none" }; issues.push({ level: "info", stage: "director", code: "env_inferred", msg: `environment inferred: ${p.env.set}`, fixed: true }); }
  const tension = p.emotion === "tense" || p.emotion === "angry" ? 0.8 : p.emotion === "sad" ? 0.35 : 0.5;
  if (!p.camera) p.camera = { move: MODE_CAM[p.mode], amount: 0.25 + tension * 0.35, vignette: 0.25, lut: "auto", parallax: 0.5, grain: 0 };
  p.camera.grain = clamp(p.camera.grain ?? p.grain ?? 0, 0, 0.3);
  if (p.camera.lut == null) p.camera.lut = EMO_LUT[p.emotion];
  if (p.mode === "whiteboard" && p.camera.move !== "hold") p.camera.move = "hold";
  if (p.characters?.length && p.camera.follow == null && p.camera.focusSubject == null) { const sp = p.characters.find((c) => c.speaking) ?? p.characters[0]; p.camera.focusSubject = sp.id; }
  for (const c of p.characters ?? []) if (c.expression === "neutral" && c.speaking && p.emotion !== "calm") c.expression = EMO_EXPR[p.emotion];
  if (p.mode === "map" && !p.map) p.map = { region: "world" };
  if (p.mode === "explainer" && !p.edu) p.edu = { kind: "metaphor", metaphor: (p.topic ?? p.lines[0]?.text ?? "idea").slice(0, 24) };
  if (!p.audioSync) p.audioSync = { reverb: p.env?.set === "bridge" ? "bridge_echo" : p.env?.set === "room" || p.env?.set === "lab" ? "indoor_room" : p.env && ["road", "highway", "dhaka", "city", "village"].includes(p.env.set) ? "outdoor_street" : "none", panByCharacter: (p.characters?.length ?? 0) > 1 };
}
export function planPacing(p: ScenePayload, issues: Issue[]): PacingSpec {
  const n = Math.max(1, Math.ceil(p.durationSec)); const pc: PacingSpec = { ...(p.pacing ?? {}) };
  const rhythm = pc.rhythm ?? (p.emotion === "tense" ? "building" : p.emotion === "excited" || p.emotion === "joy" ? "fast" : p.emotion === "sad" ? "slow" : "steady");
  pc.rhythm = rhythm;
  if (!pc.tension || pc.tension.length !== n) {
    const peak = pc.revealAt != null ? pc.revealAt / p.durationSec : rhythm === "building" ? 0.78 : 0.6;
    pc.tension = Array.from({ length: n }, (_, i) => { const t = (i + 0.5) / n; const rise = t <= peak ? t / peak : clamp(1 - (t - peak) / Math.max(0.15, 1 - peak) * 0.8);
      return +clamp(rhythm === "slow" ? 0.15 + rise * 0.35 : rhythm === "fast" ? 0.45 + rise * 0.4 : rhythm === "building" ? Math.pow(rise, 1.6) : 0.25 + rise * 0.45).toFixed(3); });
  }
  if (rhythm === "building") { pc.revealAt = pc.revealAt ?? snapToFrame(p.durationSec * 0.78); pc.holdBeforeReveal = pc.holdBeforeReveal ?? Math.min(1.2, p.durationSec * 0.15); }
  if (pc.revealAt != null) { const before = pc.revealAt; pc.revealAt = snapToFrame(clamp(pc.revealAt, 0.3, p.durationSec - 0.2)); if (before !== pc.revealAt) issues.push({ level: "info", stage: "pacing", code: "reveal_clamped", msg: `revealAt ${before} -> ${pc.revealAt}`, fixed: true }); }
  const peakT = Math.max(...pc.tension!); if (p.camera) { p.camera.amount = clamp(p.camera.amount * (0.8 + peakT * 0.5), 0, 1.5); if (rhythm === "building" && p.camera.move === "hold") p.camera.move = "zoom_in"; }
  p.pacing = pc; return pc;
}

// ------------------------------------------------------------------ 5. storyboard layout + anti-overlap
export interface Box { x: number; y: number; w: number; h: number }
const overlap = (a: Box, b: Box) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
export function stageGeometry(aspect: Aspect) {
  const { w, h } = DIMS[aspect]; const portrait = h > w, landscape = w > h;
  const caption = portrait ? { x: 0.06, y: 0.64, w: 0.88, h: 0.18 } : landscape ? { x: 0.12, y: 0.8, w: 0.76, h: 0.14 } : { x: 0.06, y: 0.76, w: 0.88, h: 0.18 };
  const title = portrait ? { x: 0.06, y: 0.07, w: 0.88, h: 0.14 } : landscape ? { x: 0.1, y: 0.05, w: 0.8, h: 0.16 } : { x: 0.06, y: 0.05, w: 0.88, h: 0.17 };
  const stage: Box = { x: 0.05, y: title.y + title.h + 0.01, w: 0.9, h: caption.y - (title.y + title.h) - 0.02 };
  return { w, h, caption, title, stage };
}
/** Approximate on-stage footprint of a character in normalised stage coordinates (matches CharacterStage sizing within a few %). */
export function charBox(c: CharacterSpec, aspect: Aspect): Box {
  const g = stageGeometry(aspect); const hM = c.height ?? ({ hero: 1.72, friend: 1.7, elder: 1.62, female: 1.6, child: 1.1 } as const)[c.role];
  const ph = Math.min(g.stage.h * 0.62, g.stage.h * 0.55 * c.scale * hM / 1.7) ; const hN = ph, wN = ph * 0.46 * (g.h / g.w);
  return { x: c.x - wN / 2, y: c.y - hN, w: wN, h: hN };
}
export function layoutStoryboard(p: ScenePayload, issues: Issue[]): void {
  const g = stageGeometry(p.aspect); const cs = p.characters ?? [];
  // 1. keep characters inside the safe stage and out of the caption/title bands
  for (const c of cs) {
    const b0 = charBox(c, p.aspect); const maxFeet = g.caption.y - 0.005; if (c.y > maxFeet) { issues.push({ level: "info", stage: "layout", code: "feet_above_caption", msg: `${c.id}: feet y ${c.y.toFixed(2)} -> ${maxFeet.toFixed(2)}`, fixed: true }); c.y = maxFeet; }
    const half = b0.w / 2; c.x = clamp(c.x, g.stage.x + half, g.stage.x + g.stage.w - half); if (b0.y < g.stage.y - 0.02) { const k = (c.y - g.stage.y) / Math.max(0.05, b0.h); if (k < 1) { c.scale = +(c.scale * clamp(k, 0.55, 1)).toFixed(3); issues.push({ level: "info", stage: "layout", code: "scaled_to_fit", msg: `${c.id}: scale -> ${c.scale}`, fixed: true }); } }
  }
  // 2. anti-overlap: iteratively push characters apart horizontally (stable order by x, grouped conversation pairs may touch a bit more)
  for (let it = 0; it < 40; it++) {
    let moved = false; const order = [...cs].sort((a, b) => a.x - b.x);
    for (let i = 0; i < order.length - 1; i++) {
      const a = order[i], b = order[i + 1]; const ba = charBox(a, p.aspect), bb = charBox(b, p.aspect); const minGap = (ba.w + bb.w) / 2 * (a.group && a.group === b.group ? 0.78 : 0.95);
      const gap = b.x - a.x; if (gap < minGap && Math.abs(a.y - b.y) < 0.08) { const push = (minGap - gap) / 2 + 0.002; a.x = clamp(a.x - push, 0.05, 0.95); b.x = clamp(b.x + push, 0.05, 0.95); moved = true; }
    }
    if (!moved) break;
  }
  const still = cs.filter((a, i) => cs.some((b, j) => j > i && overlap(charBox(a, p.aspect), charBox(b, p.aspect)) > 0.012 && Math.abs(a.y - b.y) < 0.08));
  if (still.length) { const k = clamp(1 - 0.12 * cs.length / 2, 0.55, 1); for (const c of cs) c.scale = +(c.scale * k).toFixed(3); issues.push({ level: "warn", stage: "layout", code: "crowded_scaled", msg: `${cs.length} characters share the stage; scaled x${k.toFixed(2)}`, fixed: true }); }
  // 3. bubbles: choose a side that keeps the balloon inside the stage and not on top of other characters / each other
  const placed: Box[] = []; const bw = p.aspect === "16:9" ? 0.2 : 0.36, bh = p.aspect === "16:9" ? 0.16 : 0.1;
  for (const b of p.bubbles ?? []) {
    const sp = cs.find((c) => c.id === b.speaker); if (!sp) { issues.push({ level: "warn", stage: "layout", code: "bubble_orphan", msg: `bubble speaker "${b.speaker}" not in characters; reassigned`, fixed: true }); b.speaker = cs[0]?.id ?? b.speaker; }
    const s = cs.find((c) => c.id === b.speaker); if (!s) continue; const cb = charBox(s, p.aspect); const mouth = { x: s.x, y: cb.y + cb.h * 0.16 };
    const cand: Record<BubbleSpec["side"], Box> = { up: { x: mouth.x - bw / 2, y: mouth.y - bh - 0.04, w: bw, h: bh }, right: { x: mouth.x + 0.04, y: mouth.y - bh / 2, w: bw, h: bh }, left: { x: mouth.x - bw - 0.04, y: mouth.y - bh / 2, w: bw, h: bh }, down: { x: mouth.x - bw / 2, y: mouth.y + 0.06, w: bw, h: bh } };
    const score = (side: BubbleSpec["side"]) => { const bx = cand[side]; let pen = 0; if (bx.x < 0.02 || bx.x + bx.w > 0.98) pen += 3; if (bx.y < g.title.y + g.title.h) pen += 2; pen += overlap(bx, g.caption) * 60; for (const o of cs) if (o.id !== s.id) pen += overlap(bx, charBox(o, p.aspect)) * 40; for (const q of placed) pen += overlap(bx, q) * 80; pen += overlap(bx, charBox(s, p.aspect)) * 20; return pen + (side === b.side ? 0 : 0.01); };
    const best = (["up", "right", "left", "down"] as const).reduce((m, s2) => (score(s2) < score(m) ? s2 : m), b.side);
    if (best !== b.side && score(best) + 0.2 < score(b.side)) { issues.push({ level: "info", stage: "layout", code: "bubble_side", msg: `bubble "${b.text.slice(0, 12)}" side ${b.side} -> ${best}`, fixed: true }); b.side = best; }
    placed.push(cand[b.side]);
  }
  // 4. bubble timing: no two simultaneous balloons from different speakers unless the stage is wide
  const bs = [...(p.bubbles ?? [])].filter((b) => b.at != null).sort((a, b) => a.at! - b.at!);
  for (let i = 0; i < bs.length - 1; i++) { const a = bs[i], b = bs[i + 1]; if (a.until == null) a.until = Math.min(p.durationSec, a.at! + Math.max(1.4, a.text.length * 0.07)); if (a.until > b.at! + 0.05 && a.speaker !== b.speaker && p.aspect !== "16:9") { a.until = Math.max(a.at! + 0.6, b.at! - 0.05); issues.push({ level: "info", stage: "layout", code: "bubble_overlap_time", msg: `bubble ${i} ends before next speaker`, fixed: true }); } }
}

// ------------------------------------------------------------------ 6. continuity / character consistency
export interface ContinuityReport { path: string | null; characters: Record<string, { role: string; outfit: string; gender?: string; height?: number; firstScene: number; scenes: number[] }>; conflicts: string[] }
/** Registry file persists across scenes of one video. A character_id must keep role, outfit, gender and height; conflicting values are reverted to the first-seen look. */
export function checkContinuity(p: ScenePayload, registryPath: string | null, issues: Issue[]): ContinuityReport {
  let reg: ContinuityReport["characters"] = {}; if (registryPath) { try { reg = JSON.parse(fs.readFileSync(registryPath, "utf8")).characters ?? {}; } catch { reg = {}; } }
  const conflicts: string[] = [];
  for (const c of p.characters ?? []) {
    const k = reg[c.id];
    if (!k) { reg[c.id] = { role: c.role, outfit: c.outfit, gender: c.gender, height: c.height, firstScene: p.idx, scenes: [p.idx] }; continue; }
    if (!k.scenes.includes(p.idx)) k.scenes.push(p.idx);
    if (k.role !== c.role) { conflicts.push(`${c.id}: role ${k.role} vs ${c.role}`); c.role = k.role as Role; }
    if (k.outfit !== c.outfit) { conflicts.push(`${c.id}: outfit ${k.outfit} vs ${c.outfit}`); c.outfit = k.outfit as Outfit; }
    if (k.gender && c.gender && k.gender !== c.gender) { conflicts.push(`${c.id}: gender ${k.gender} vs ${c.gender}`); c.gender = k.gender as "male" | "female"; }
    if (k.height && c.height && Math.abs(k.height - c.height) > 0.05) { conflicts.push(`${c.id}: height ${k.height} vs ${c.height}`); c.height = k.height; }
    if (c.height == null && k.height) c.height = k.height;
  }
  for (const m of conflicts) issues.push({ level: "warn", stage: "continuity", code: "character_drift", msg: m, fixed: true });
  const rep: ContinuityReport = { path: registryPath, characters: reg, conflicts };
  if (registryPath) { try { fs.mkdirSync(path.dirname(registryPath), { recursive: true }); fs.writeFileSync(registryPath, JSON.stringify({ updated: new Date().toISOString(), characters: reg }, null, 1)); } catch (e) { issues.push({ level: "warn", stage: "continuity", code: "registry_write", msg: String(e) }); } }
  return rep;
}

// ------------------------------------------------------------------ 7. pose + geometry validator
export function validateGeometry(p: ScenePayload, issues: Issue[]): void {
  const g = stageGeometry(p.aspect);
  for (const c of p.characters ?? []) {
    const b = charBox(c, p.aspect);
    if (b.x < -0.01 || b.x + b.w > 1.01) { c.x = clamp(c.x, b.w / 2 + 0.02, 1 - b.w / 2 - 0.02); issues.push({ level: "info", stage: "geometry", code: "clipped_x", msg: `${c.id} clipped horizontally; recentred`, fixed: true }); }
    if (c.walkTo) { const dx = Math.abs(c.walkTo[0] - c.x), dy = Math.abs(c.walkTo[1] - c.y); const speed = Math.hypot(dx, dy * 0.5) / Math.max(0.5, p.durationSec * 0.85); if (speed > 0.45) { issues.push({ level: "warn", stage: "geometry", code: "walk_too_fast", msg: `${c.id} walkTo needs ${speed.toFixed(2)} stage/s; promoted to run`, fixed: true }); c.action = "run"; } c.walking = true; c.facing = c.walkTo[0] >= c.x ? 1 : -1; }
    if (c.action === "sit" && c.walking) { c.walking = false; issues.push({ level: "info", stage: "geometry", code: "sit_walk_conflict", msg: `${c.id} cannot sit and walk`, fixed: true }); }
    if (c.gesture === "point" && c.action === "run") { c.gesture = "open"; issues.push({ level: "info", stage: "geometry", code: "gesture_run", msg: `${c.id}: point gesture dropped while running`, fixed: true }); }
    if (c.gazeTarget && !["camera"].includes(c.gazeTarget) && !/^-?[\d.]+,-?[\d.]+$/.test(c.gazeTarget) && !(p.characters ?? []).some((o) => o.id === c.gazeTarget)) { issues.push({ level: "warn", stage: "geometry", code: "gaze_unknown", msg: `${c.id} gazeTarget ${c.gazeTarget} unknown; looking at camera`, fixed: true }); c.gazeTarget = "camera"; }
    // IK reach sanity: arm length ~0.44*height; a gesture target farther than reach would hyper-extend the limb
    if (c.walkTo && (c.walkTo[1] < g.stage.y || c.walkTo[1] > g.caption.y)) { c.walkTo[1] = clamp(c.walkTo[1], g.stage.y + 0.2, g.caption.y - 0.005); issues.push({ level: "info", stage: "geometry", code: "walk_y", msg: `${c.id} walkTo y clamped to the stage`, fixed: true }); }
  }
  const ids = new Set<string>(); for (const c of p.characters ?? []) { if (ids.has(c.id)) { const nid = `${c.id}_${ids.size}`; issues.push({ level: "warn", stage: "geometry", code: "dup_id", msg: `duplicate character id ${c.id} -> ${nid}`, fixed: true }); c.id = nid; } ids.add(c.id); }
  const ph = p.physics; if (ph?.bodies) for (const b of ph.bodies) { b.x = clamp(b.x, 0.02, 0.98); b.y = clamp(b.y, -0.2, 0.98); b.w = clamp(b.w, 0.01, 0.6); b.h = clamp(b.h, 0.01, 0.6); if (b.spawnAt != null) b.spawnAt = clamp(b.spawnAt, 0, p.durationSec); }
  if (ph) { for (const k of ["explosion", "fracture", "lightning"] as const) { const o = (ph as any)[k]; if (o && typeof o.at === "number" && o.at > p.durationSec - 0.2) { o.at = Math.max(0, p.durationSec - 0.6); issues.push({ level: "info", stage: "geometry", code: "vfx_late", msg: `${k} moved inside the scene`, fixed: true }); } } }
}

// ------------------------------------------------------------------ 8. animation timing + A/V sync validator
export function validateSync(p: ScenePayload, a: AudioAnalysis | null, issues: Issue[]): void {
  const dur = p.durationSec;
  if (a) {
    const pad = dur - a.durationSec; // a tail pad of up to 0.6 s after the voice is intentional (breathing room before the next scene)
    if (pad < -1 / FPS * 2 || pad > 0.6) { issues.push({ level: "warn", stage: "sync", code: "duration_mismatch", msg: `payload ${dur.toFixed(3)}s vs audio ${a.durationSec.toFixed(3)}s -> using audio length`, fixed: true }); p.durationSec = clamp(snapToFrame(a.durationSec), 0.5, 120); }
    if (a.silence.start > 0.6) issues.push({ level: "info", stage: "sync", code: "late_voice", msg: `voice starts after ${a.silence.start.toFixed(2)}s of silence` });
    if (a.envelope.every((v) => v < 0.02)) issues.push({ level: "error", stage: "sync", code: "audio_silent", msg: "audio track is silent" });
    p.voiceEnvelope = a.envelope.slice(0, Math.round(p.durationSec * FPS));
  }
  const D = p.durationSec;
  p.lines = p.lines.map((l) => ({ ...l, at: snapToFrame(clamp(l.at, 0, Math.max(0, D - 0.3))) }));
  if (p.words?.length) {
    const ws: WordTiming[] = []; let last = 0;
    for (const w of [...p.words].sort((x, y) => x.start - y.start)) { const s = Math.max(last, w.start), e = Math.max(s + 0.04, Math.min(D, w.end)); if (s >= D) { issues.push({ level: "warn", stage: "sync", code: "word_after_end", msg: `word "${w.text}" starts after the scene ends; dropped`, fixed: true }); continue; } ws.push({ text: w.text, start: +s.toFixed(3), end: +e.toFixed(3) }); last = e - 0.01; }
    if (ws.length !== p.words.length || ws.some((w, i) => Math.abs(w.start - p.words![i].start) > 0.001)) issues.push({ level: "info", stage: "sync", code: "words_retimed", msg: "word timings made monotonic", fixed: true });
    p.words = ws;
  }
  for (const b of p.bubbles ?? []) { if (b.at != null && b.at >= D) { b.at = Math.max(0, D - 1.2); issues.push({ level: "warn", stage: "sync", code: "bubble_after_end", msg: "bubble start after scene end", fixed: true }); } if (b.until != null) b.until = Math.min(b.until, D); if (b.at != null) b.at = snapToFrame(b.at); }
  const sorted = [...(p.dialogue ?? [])].sort((x, y) => x.start - y.start);
  for (let i = 0; i < sorted.length - 1; i++) if (sorted[i].end > sorted[i + 1].start + 0.05) { issues.push({ level: "warn", stage: "sync", code: "dialogue_overlap", msg: `dialogue ${i} overlaps ${i + 1}`, fixed: true }); sorted[i].end = sorted[i + 1].start - 0.02; }
  p.dialogue = sorted;
  // speaking flags follow the dialogue timeline: a character that speaks in this scene must be marked speaking
  for (const c of p.characters ?? []) if (!c.speaking && sorted.some((d) => d.speaker === c.id)) c.speaking = true;
  const unknown = sorted.filter((d) => d.speaker !== "narrator" && !(p.characters ?? []).some((c) => c.id === d.speaker));
  if (unknown.length) issues.push({ level: "info", stage: "sync", code: "dialogue_speaker_unknown", msg: `${unknown.length} dialogue line(s) belong to off-screen speakers (voice only)` });
  const c = p.camera; if (c?.cuts) { c.cuts = c.cuts.filter((x) => x.at > 0.05 && x.at < D - 0.1).map((x) => ({ ...x, at: snapToFrame(x.at) })); }
  const pr = p.pacing; if (pr?.revealAt != null && pr.revealAt >= D) pr.revealAt = snapToFrame(D * 0.78);
}

// ------------------------------------------------------------------ 9. Bengali subtitle accuracy checker
export interface SubtitleReport { ok: boolean; nfcFixed: boolean; missingGlyphs: string[]; brokenClusters: string[]; tokenMismatch: { spoken: string; shown: string }[]; coverage: number }
const BN_RANGE = /[ঀ-৿]/;
const ZW = /[​⁠﻿]/g;
export function bnTokens(s: string): string[] { return nfc(s).replace(ZW, "").replace(/[*_~`"'“”‘’।,.!?;:()\[\]{}\-–—…]/g, " ").split(/\s+/).filter(Boolean); }
function editDistance(a: string, b: string) { const m = Array.from(a), n = Array.from(b); const d = Array.from({ length: m.length + 1 }, (_, i) => [i, ...Array(n.length).fill(0)]); for (let j = 1; j <= n.length; j++) d[0][j] = j; for (let i = 1; i <= m.length; i++) for (let j = 1; j <= n.length; j++) d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (m[i - 1] === n[j - 1] ? 0 : 1)); return d[m.length][n.length]; }
export function checkSubtitles(p: ScenePayload, fontPath: string | null, issues: Issue[]): SubtitleReport {
  const rep: SubtitleReport = { ok: true, nfcFixed: false, missingGlyphs: [], brokenClusters: [], tokenMismatch: [], coverage: 1 };
  const texts = [p.caption, ...p.lines.map((l) => l.text), ...(p.bubbles ?? []).map((b) => b.text), p.phoneText ?? ""].filter(Boolean);
  // zero-width junk and decomposed sequences break shaping -> normalise everything that is shown
  const clean = (s: string) => nfc(s).replace(ZW, "").replace(/[ \t]+/g, " ").trim();
  const before = JSON.stringify([p.caption, p.lines, p.bubbles, p.phoneText]);
  p.caption = clean(p.caption); p.lines = p.lines.map((l) => ({ ...l, text: clean(l.text) })); for (const b of p.bubbles ?? []) b.text = clean(b.text); if (p.phoneText) p.phoneText = clean(p.phoneText); p.glow = p.glow.map(clean);
  if (JSON.stringify([p.caption, p.lines, p.bubbles, p.phoneText]) !== before) { rep.nfcFixed = true; issues.push({ level: "info", stage: "subtitle", code: "normalised", msg: "Bangla text normalised (NFC, zero-width junk removed)", fixed: true }); }
  for (const t of texts) { // dangling virama / combining mark at word start = broken grapheme cluster
    for (const w of bnTokens(t)) if (/^[া-্ৗঁ-ঃ]/.test(w) || /্$/.test(w)) { rep.brokenClusters.push(w); }
  }
  if (rep.brokenClusters.length) { rep.ok = false; issues.push({ level: "warn", stage: "subtitle", code: "broken_cluster", msg: `possible broken Bangla clusters: ${[...new Set(rep.brokenClusters)].slice(0, 5).join(", ")}` }); }
  if (fontPath) {
    try { const buf = fs.readFileSync(fontPath); const font = opentype.parse(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) as ArrayBuffer);
      const miss = new Set<string>(); for (const t of texts) for (const ch of Array.from(t)) { if (/\s|[‌‍*]/.test(ch)) continue; if (font.charToGlyphIndex(ch) === 0) miss.add(ch); }
      rep.missingGlyphs = [...miss]; if (miss.size) { rep.ok = false; issues.push({ level: "warn", stage: "subtitle", code: "missing_glyph", msg: `font lacks glyphs: ${[...miss].join(" ")}` }); }
    } catch (e) { issues.push({ level: "warn", stage: "subtitle", code: "font_parse", msg: `cannot inspect font coverage: ${e instanceof Error ? e.message : e}` }); }
  }
  // spoken (word timings) vs shown (caption) comparison, tolerant to single-character edits
  const spoken = (p.words ?? []).map((w) => bnTokens(w.text)).flat(), shown = bnTokens(p.caption);
  if (spoken.length && shown.length) {
    let hit = 0; const used = new Set<number>();
    for (const s of spoken) { let bi = -1, bd = 99; shown.forEach((t, i) => { if (used.has(i)) return; const d = editDistance(s, t); if (d < bd) { bd = d; bi = i; } }); if (bi >= 0 && bd <= Math.max(1, Math.floor(Array.from(s).length / 4))) { hit++; used.add(bi); } else rep.tokenMismatch.push({ spoken: s, shown: bi >= 0 ? shown[bi] : "" }); }
    rep.coverage = +(hit / Math.max(spoken.length, shown.length)).toFixed(3);
    if (rep.coverage < 0.7) { rep.ok = false; issues.push({ level: "warn", stage: "subtitle", code: "caption_mismatch", msg: `caption matches only ${Math.round(rep.coverage * 100)}% of spoken words` }); }
  }
  if (texts.some((t) => BN_RANGE.test(t)) && /[a-zA-Z]{2,}/.test(p.caption) && /[ঀ-৿]/.test(p.caption)) issues.push({ level: "info", stage: "subtitle", code: "mixed_script", msg: "caption mixes Bangla and Latin text; ensure font fallback is available" });
  if (p.caption && !p.lines.length && !p.words?.length) issues.push({ level: "info", stage: "subtitle", code: "no_timing", msg: "caption has no word timings; static caption will be shown" });
  return rep;
}

// ------------------------------------------------------------------ 10. adaptive render quality optimiser
/** Remotion needs integer output sizes: 1080 and 1920 are both divisible by 8, so scales in 1/8 steps are always exact. */
export const snapScale = (s: number) => Math.min(1, Math.max(0.25, Math.round(s * 8) / 8));
export function planQuality(p: ScenePayload, o: DirectorOptions): QualityPlan {
  const mem = o.memGB ?? os.totalmem() / 1073741824, cpus = o.cpus ?? os.cpus().length; const reason: string[] = [];
  const px = DIMS[p.aspect].w * DIMS[p.aspect].h, frames = p.durationSec * FPS;
  let scale = 1, crf = 18, jpegQuality = 92; const draft = !!o.draft || !!o.preview; const attempt = o.attempt ?? 0;
  // heavy-scene score: physics bodies, particles, crowd, post effects
  const load = (p.physics?.bodies?.length ?? 0) * 1.5 + (p.physics?.particles?.length ?? 0) * 6 + (p.env?.crowd ?? 0) * 0.6 + (p.camera?.dofBlur ? 8 : 0) + (p.camera?.trail ?? 0) * 3 + (p.camera?.chromatic ? 4 : 0) + (p.physics?.cloth ? 15 : 0) + (p.physics?.water ? 8 : 0) + (p.characters?.length ?? 0) * 4;
  if (draft) { scale = o.preview ? 0.25 : 0.5; crf = 28; jpegQuality = 70; reason.push(o.preview ? "preview" : "draft"); }
  const budget = mem * 1024; // MB
  const perWorker = 450 + load * 6 + px / 1e6 * 160; let concurrency = Math.max(1, Math.min(cpus, Math.floor((budget * 0.7) / perWorker), 8)); reason.push(`mem ${mem.toFixed(1)}GB cpus ${cpus} load ${load.toFixed(0)} -> ${concurrency} workers`);
  if (!draft && frames * px > 3600 * 1920 * 1080 * 1.2) { scale = 0.75; reason.push("very long scene -> scale 0.75"); }
  if (!draft && mem < 3 && px > 1920 * 1080 * 0.9) { scale = Math.min(scale, 0.75); reason.push("low memory -> scale 0.75"); }
  for (let i = 0; i < attempt; i++) { scale = snapScale(scale * 0.8); crf = Math.min(30, crf + 3); concurrency = Math.max(1, Math.floor(concurrency / 2)); jpegQuality = Math.max(60, jpegQuality - 8); reason.push(`retry ${i + 1}: downgrade (scale ${scale.toFixed(2)}, crf ${crf}, workers ${concurrency})`); }
  return { scale: snapScale(scale), crf, concurrency, jpegQuality, gl: "swangle", draft, reason };
}

// ------------------------------------------------------------------ 11. visual error detection on the rendered video
export interface FrameStat { t: number; ymin: number; ymax: number; yavg: number; ydif: number; satavg: number; edge?: number }
export interface VisualReport { ok: boolean; frames: FrameStat[]; blank: number[]; clipped: number[]; frozen: boolean; duration: number; width: number; height: number; fps: number; hasAudio: boolean; notes: string[] }
/** Sample frames with ffmpeg signalstats: flags blank/flat frames (low luma spread), blown-out/crushed frames (clipped) and a frozen video (zero temporal difference). */
export function inspectVideo(file: string, expect: { w: number; h: number; durationSec: number; audio: boolean }): VisualReport {
  const rep: VisualReport = { ok: true, frames: [], blank: [], clipped: [], frozen: false, duration: 0, width: 0, height: 0, fps: 0, hasAudio: false, notes: [] };
  const pr = run("ffprobe", ["-v", "error", "-show_entries", "stream=codec_type,width,height,r_frame_rate,duration", "-of", "json", file]);
  try { const j = JSON.parse(pr.stdout?.toString("utf8") || "{}"); for (const s of j.streams ?? []) { if (s.codec_type === "video") { rep.width = s.width; rep.height = s.height; const [n, d] = String(s.r_frame_rate).split("/").map(Number); rep.fps = d ? n / d : n; rep.duration = parseFloat(s.duration) || 0; } if (s.codec_type === "audio") rep.hasAudio = true; } } catch { rep.ok = false; rep.notes.push("ffprobe failed"); return rep; }
  if (!rep.duration) rep.duration = probeDuration(file);
  if (Math.abs(rep.width - expect.w) > 2 || Math.abs(rep.height - expect.h) > 2) { rep.ok = false; rep.notes.push(`size ${rep.width}x${rep.height} != expected ${expect.w}x${expect.h}`); }
  if (Math.abs(rep.duration - expect.durationSec) > 0.25) { rep.ok = false; rep.notes.push(`duration ${rep.duration.toFixed(2)}s vs ${expect.durationSec.toFixed(2)}s`); }
  if (expect.audio && !rep.hasAudio) { rep.ok = false; rep.notes.push("missing audio stream"); }
  const rate = Math.min(4, Math.max(1, 12 / Math.max(1, rep.duration)));
  const r = run("ffmpeg", ["-hide_banner", "-nostats", "-i", file, "-vf", `fps=${rate.toFixed(3)},scale=iw/4:ih/4,signalstats,metadata=print:file=-`, "-an", "-f", "null", "-"], { maxBuffer: 1 << 26 });
  const text = (r.stdout?.toString("utf8") ?? "") + "\n" + (r.stderr || ""); let cur: Partial<FrameStat> | null = null;
  for (const line of text.split("\n")) {
    const f = /pts_time:([\d.]+)/.exec(line); if (f) { if (cur && cur.yavg != null) rep.frames.push(cur as FrameStat); cur = { t: +f[1] }; continue; }
    const m = /lavfi\.signalstats\.(YMIN|YMAX|YAVG|YDIF|SATAVG)=([\d.]+)/.exec(line); if (m && cur) (cur as any)[{ YMIN: "ymin", YMAX: "ymax", YAVG: "yavg", YDIF: "ydif", SATAVG: "satavg" }[m[1] as string]!] = +m[2];
  }
  if (cur && cur.yavg != null) rep.frames.push(cur as FrameStat);
  if (!rep.frames.length) { rep.notes.push("no frame statistics available"); return rep; }
  for (const s of rep.frames) { if (s.ymax - s.ymin < 12 && s.satavg < 6) rep.blank.push(s.t); if (s.yavg > 245 || s.yavg < 4) rep.clipped.push(s.t); }
  rep.frozen = rep.frames.length > 4 && rep.frames.slice(1).every((s) => (s.ydif ?? 1) < 0.01);
  if (rep.blank.length) { rep.ok = false; rep.notes.push(`blank frames at ${rep.blank.slice(0, 5).map((t) => t.toFixed(1)).join(", ")}s`); }
  if (rep.clipped.length > rep.frames.length * 0.5) { rep.ok = false; rep.notes.push("frame luma clipped (black/white) for most of the scene"); }
  if (rep.frozen) rep.notes.push("video appears frozen (no temporal change)");
  return rep;
}

// ------------------------------------------------------------------ 12. orchestration + final QA report
export interface QAReport {
  ok: boolean; scene: number; aspect: Aspect; mode: Mode; hash: string; durationSec: number; quality: QualityPlan; stages: string[]; counts: Record<Level, number>; issues: Issue[];
  assets: AssetReport; subtitle: SubtitleReport | null; continuity: ContinuityReport; visual: VisualReport | null; audio: { analysed: boolean; bpm: number; emotion: string; beats: number; silenceStart: number } | null; physics: { bodies: number; collisions: number } | null;
  render: { attempts: number; seconds: number; bytes: number } | null; generatedAt: string;
}
export function direct(raw: unknown, o: DirectorOptions): DirectorResult & { subtitle: SubtitleReport } {
  const issues: Issue[] = []; const stages: string[] = []; const stage = (s: string) => stages.push(s);
  const p = normalizePayload(raw); stage("normalize");
  const assets = resolveAssets(p, o, issues); stage("assets");
  let analysis: AudioAnalysis | null = null;
  if (assets.audio) { try { analysis = analyzeAudio(assets.audio, Math.max(2, Math.round(probeDuration(assets.audio) * FPS))); } catch (e) { issues.push({ level: "warn", stage: "audio", code: "analyse_failed", msg: String(e) }); } }
  validateSync(p, analysis, issues); stage("sync");
  let trim: DirectorResult["trim"];
  if (p.composition?.trim?.auto && analysis) { const t = autoTrim(analysis.envelope); if (t.trimmedStart + t.trimmedEnd > 0.2) { trim = { inSec: t.inSec, outSec: t.outSec }; issues.push({ level: "info", stage: "nle", code: "auto_trim", msg: `silence trim available: ${t.trimmedStart.toFixed(2)}s head / ${t.trimmedEnd.toFixed(2)}s tail (applied by render_cli with --apply-trim)` }); } }
  directScene(p, analysis, issues); stage("scene_director");
  planPacing(p, issues); stage("pacing");
  layoutStoryboard(p, issues); stage("storyboard");
  const continuity = checkContinuity(p, path.join(o.workDir, "continuity.json"), issues); stage("continuity");
  validateGeometry(p, issues); stage("geometry");
  const subtitle = checkSubtitles(p, assets.font, issues); stage("subtitle");
  let collisions: { frame: number; x: number; speed: number }[] = [];
  if (p.physics?.bodies?.length) { try { const { w, h } = DIMS[p.aspect]; const sim = simulateWorld(p.physics, w, h, Math.round(p.durationSec * FPS)); collisions = sim.collisions.map((c) => ({ frame: c.frame, x: c.x, speed: c.speed })); } catch (e) { issues.push({ level: "warn", stage: "physics", code: "sim_failed", msg: String(e) }); } }
  p.audioSync = buildAudioSync(p, analysis, collisions); stage("audio_sync");
  const quality = planQuality(p, o); stage("quality");
  return { payload: p, issues, quality, analysis, assets, continuity, stages, hash: hashPayload(p), trim, subtitle };
}
export function buildQa(d: ReturnType<typeof direct>, visual: VisualReport | null, render: QAReport["render"]): QAReport {
  const counts: Record<Level, number> = { info: 0, warn: 0, error: 0 }; for (const i of d.issues) counts[i.level]++;
  if (visual && !visual.ok) counts.error += visual.notes.length;
  const p = d.payload;
  return { ok: counts.error === 0 && (render?.bytes ?? 1) > 0, scene: p.idx, aspect: p.aspect, mode: p.mode, hash: d.hash, durationSec: p.durationSec, quality: d.quality, stages: d.stages, counts, issues: d.issues, assets: d.assets, subtitle: d.subtitle, continuity: d.continuity, visual, audio: d.analysis ? { analysed: true, bpm: d.analysis.bpm, emotion: p.emotion ?? "calm", beats: d.analysis.beats.length, silenceStart: d.analysis.silence.start } : null, physics: p.physics?.bodies?.length ? { bodies: p.physics.bodies.length, collisions: (p.audioSync?.sfxCues ?? []).filter((c) => c.on === "collision").length } : null, render, generatedAt: new Date().toISOString() };
}
