// Module 9: Audio mastering & sync (Node-only: uses ffmpeg/ffprobe; never imported by the browser bundle).
// Frame-accurate editing, voice-emotion detection (pitch/energy curves), automatic SFX placement synced to on-screen
// actions, environmental reverb presets, beat detection, spatial panning, noise reduction, compression, crossfades and
// two-pass -14 LUFS loudness normalisation.
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import type { AudioSyncSpec, EmotionLabel, ReverbPreset, ScenePayload, SfxCue } from "../types";
import { FPS } from "../types";

const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));
export const SR = 16000;

export function run(cmd: string, args: string[], opts: { maxBuffer?: number; input?: Buffer } = {}) {
  const r = spawnSync(cmd, args, { maxBuffer: opts.maxBuffer ?? 512 * 1024 * 1024, input: opts.input });
  return { code: r.status ?? -1, stdout: r.stdout as Buffer, stderr: (r.stderr as Buffer)?.toString("utf8") ?? "" };
}
export function probeDuration(file: string): number {
  const r = run("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", file]);
  const d = parseFloat(r.stdout?.toString().trim() ?? ""); return Number.isFinite(d) ? d : 0;
}

// ------------------------------------------------------------------ frame-accurate editing
export const snapToFrame = (sec: number, fps = FPS) => Math.round(sec * fps) / fps;
export const secToSamples = (sec: number, sr = 48000) => Math.round(snapToFrame(sec) * sr);
/** Cut [startFrame, endFrame) out of an audio file with sample-exact boundaries and pad/trim to exactly the frame count. */
export function cutFrameAccurate(input: string, output: string, startFrame: number, endFrame: number, fps = FPS): boolean {
  const s = startFrame / fps, d = (endFrame - startFrame) / fps;
  const r = run("ffmpeg", ["-y", "-v", "error", "-i", input, "-af", `atrim=start=${s.toFixed(6)},asetpts=PTS-STARTPTS,apad=whole_dur=${d.toFixed(6)},atrim=duration=${d.toFixed(6)}`, "-ar", "48000", "-ac", "2", output]);
  return r.code === 0 && fs.existsSync(output);
}

// ------------------------------------------------------------------ decoding + analysis
export function decodePcm(file: string, sr = SR): Float32Array {
  const r = run("ffmpeg", ["-v", "error", "-i", file, "-f", "f32le", "-ac", "1", "-ar", String(sr), "-"]);
  if (r.code !== 0 || !r.stdout?.length) return new Float32Array(0);
  const b = r.stdout; return new Float32Array(b.buffer, b.byteOffset, Math.floor(b.byteLength / 4)).slice();
}
/** Per-video-frame loudness envelope (0..1), smoothed and normalised to the 95th percentile. */
export function envelopePerFrame(pcm: Float32Array, frames: number, sr = SR, fps = FPS): number[] {
  const spf = sr / fps, raw: number[] = [];
  for (let f = 0; f < frames; f++) { const a = Math.floor(f * spf), b = Math.min(pcm.length, Math.floor((f + 1) * spf)); let s = 0; for (let i = a; i < b; i++) s += pcm[i] * pcm[i]; raw.push(b > a ? Math.sqrt(s / (b - a)) : 0); }
  const sorted = [...raw].sort((x, y) => x - y), p95 = sorted[Math.floor(sorted.length * 0.95)] || 1e-6;
  const norm = raw.map((v) => clamp(v / p95)); const out: number[] = [];
  for (let i = 0; i < norm.length; i++) { const prev = out[i - 1] ?? 0; out.push(norm[i] > prev ? prev + (norm[i] - prev) * 0.7 : prev + (norm[i] - prev) * 0.35); }
  return out.map((v) => Math.round(v * 1000) / 1000);
}
/** Autocorrelation pitch tracker (50-420 Hz). Returns Hz per hop (0 = unvoiced). */
export function pitchCurve(pcm: Float32Array, sr = SR, hopSec = 0.02, winSec = 0.04): number[] {
  const hop = Math.round(hopSec * sr), win = Math.round(winSec * sr), minLag = Math.floor(sr / 420), maxLag = Math.floor(sr / 50), out: number[] = [];
  for (let s = 0; s + win + maxLag < pcm.length; s += hop) {
    let e0 = 0; for (let i = 0; i < win; i++) e0 += pcm[s + i] * pcm[s + i];
    if (e0 / win < 1e-5) { out.push(0); continue; }
    let best = 0, bestLag = 0;
    for (let lag = minLag; lag <= maxLag; lag++) { let c = 0, e1 = 0; for (let i = 0; i < win; i++) { c += pcm[s + i] * pcm[s + i + lag]; e1 += pcm[s + i + lag] * pcm[s + i + lag]; } const n = c / Math.sqrt(e0 * e1 + 1e-9); if (n > best) { best = n; bestLag = lag; } }
    out.push(best > 0.5 && bestLag ? sr / bestLag : 0);
  }
  return out;
}
export interface EmotionPoint { t: number; label: EmotionLabel; energy: number; pitch: number }
/** Voice emotion detection from pitch + energy statistics over 0.5 s windows, relative to the speaker's own baseline. */
export function detectEmotion(pcm: Float32Array, sr = SR, winSec = 0.5): EmotionPoint[] {
  const pitch = pitchCurve(pcm, sr), hop = 0.02, voiced = pitch.filter((p) => p > 0).sort((a, b) => a - b);
  if (!voiced.length) return [{ t: 0, label: "calm", energy: 0.2, pitch: 0 }];
  const med = voiced[Math.floor(voiced.length / 2)], rms = (a: number, b: number) => { let s = 0; for (let i = a; i < b; i++) s += pcm[i] * pcm[i]; return Math.sqrt(s / Math.max(1, b - a)); };
  const wins = Math.ceil(pcm.length / sr / winSec); const eAll: number[] = []; for (let w = 0; w < wins; w++) eAll.push(rms(Math.floor(w * winSec * sr), Math.min(pcm.length, Math.floor((w + 1) * winSec * sr))));
  const eSorted = [...eAll].sort((a, b) => a - b), eHi = eSorted[Math.floor(eSorted.length * 0.9)] || 1e-6, eMed = eSorted[Math.floor(eSorted.length / 2)] || 1e-6;
  const out: EmotionPoint[] = []; let prevPitch = med;
  for (let w = 0; w < wins; w++) {
    const a = Math.floor((w * winSec) / hop), b = Math.floor(((w + 1) * winSec) / hop), ps = pitch.slice(a, b).filter((p) => p > 0);
    const energy = clamp(eAll[w] / eHi), p = ps.length ? ps.reduce((x, y) => x + y, 0) / ps.length : prevPitch; prevPitch = p;
    const rel = p / med, spread = ps.length > 2 ? Math.sqrt(ps.reduce((s, v) => s + (v - p) ** 2, 0) / ps.length) / p : 0, quiet = eAll[w] < eMed * 0.55;
    let label: EmotionLabel = "calm";
    if (quiet && rel < 0.97) label = "sad"; else if (energy > 0.8 && rel > 1.08) label = spread > 0.1 ? "joy" : "excited"; else if (energy > 0.8 && rel <= 1.08) label = "angry"; else if (rel > 1.12 && energy < 0.6) label = "tense"; else if (energy > 0.55 && spread > 0.12) label = "joy";
    out.push({ t: Math.round(w * winSec * 100) / 100, label, energy: Math.round(energy * 100) / 100, pitch: Math.round(p) });
  }
  return out;
}
/** Onset detection (spectral-flux style on energy) + tempo estimate. Beat times in seconds. */
export function detectBeats(pcm: Float32Array, sr = SR): { beats: number[]; bpm: number } {
  const hop = Math.round(sr * 0.01), win = hop * 2, e: number[] = [];
  for (let s = 0; s + win < pcm.length; s += hop) { let x = 0; for (let i = 0; i < win; i++) x += pcm[s + i] * pcm[s + i]; e.push(Math.sqrt(x / win)); }
  const flux = e.map((v, i) => Math.max(0, v - (e[i - 1] ?? v))), beats: number[] = []; let last = -1;
  for (let i = 3; i < flux.length - 3; i++) {
    const lo = Math.max(0, i - 40), hi = Math.min(flux.length, i + 40); let m = 0; for (let j = lo; j < hi; j++) m += flux[j]; m /= hi - lo;
    let isPeak = true; for (let j = i - 3; j <= i + 3; j++) if (flux[j] > flux[i]) isPeak = false;
    if (isPeak && flux[i] > m * 2.2 + 1e-4 && (last < 0 || (i - last) * 0.01 > 0.18)) { beats.push(Math.round(i * 0.01 * 1000) / 1000); last = i; }
  }
  let bpm = 0; if (beats.length > 3) { const ivs = beats.slice(1).map((b, i) => b - beats[i]).sort((a, b) => a - b); const med = ivs[Math.floor(ivs.length / 2)]; bpm = Math.round(60 / Math.max(0.2, med)); while (bpm > 180) bpm = Math.round(bpm / 2); while (bpm && bpm < 60) bpm *= 2; }
  return { beats, bpm };
}
export interface AudioAnalysis { durationSec: number; envelope: number[]; emotionCurve: EmotionPoint[]; beats: number[]; bpm: number; silence: { start: number; end: number } }
export function analyzeAudio(file: string, frames: number): AudioAnalysis {
  const pcm = decodePcm(file), dur = pcm.length / SR || probeDuration(file);
  const envelope = envelopePerFrame(pcm, frames); const { beats, bpm } = detectBeats(pcm);
  let a = 0; while (a < envelope.length && envelope[a] < 0.04) a++; let b = envelope.length - 1; while (b > a && envelope[b] < 0.04) b--;
  return { durationSec: dur, envelope, emotionCurve: detectEmotion(pcm), beats, bpm, silence: { start: a / FPS, end: (envelope.length - 1 - b) / FPS } };
}

// ------------------------------------------------------------------ automatic SFX placement (synced to on-screen actions)
export interface ActionEvent { at: number; kind: "collision" | "explosion" | "lightning" | "fracture" | "bubble" | "cut" | "step" | "reveal"; x?: number; strength?: number }
/** Turn the visual timeline into SFX cues: every action that is visible on screen gets a frame-snapped sound. */
export function placeSfx(p: ScenePayload, collisions: { frame: number; x: number; speed: number }[] = []): SfxCue[] {
  const ev: ActionEvent[] = []; const w = 1080;
  for (const c of collisions) ev.push({ at: c.frame / FPS, kind: "collision", x: c.x / w, strength: clamp(c.speed / 12) });
  const ph = p.physics;
  if (ph?.explosion) ev.push({ at: ph.explosion.at, kind: "explosion", x: ph.explosion.x }); if (ph?.lightning) for (let i = 0; i < (ph.lightning.count ?? 3); i++) ev.push({ at: ph.lightning.at + i * 0.55, kind: "lightning", x: ph.lightning.x });
  if (ph?.fracture) ev.push({ at: ph.fracture.at, kind: "fracture", x: ph.fracture.x });
  for (const b of p.bubbles ?? []) if (b.at != null) ev.push({ at: b.at, kind: "bubble", x: (p.characters ?? []).find((c) => c.id === b.speaker)?.x });
  for (const c of p.camera?.cuts ?? []) if (c.at > 0.05) ev.push({ at: c.at, kind: "cut" });
  for (const c of p.characters ?? []) if (c.walkTo || c.action === "walk" || c.action === "run") { const cad = c.action === "run" ? 0.28 : 0.5, dur = p.durationSec * 0.85; for (let t = 0.3; t < dur; t += cad) ev.push({ at: t, kind: "step", x: c.x, strength: 0.35 }); }
  if (p.pacing?.revealAt != null) ev.push({ at: p.pacing.revealAt, kind: "reveal" });
  const PROMPT: Record<ActionEvent["kind"], string> = { collision: "short wooden thud impact", explosion: "big explosion boom", lightning: "thunder crack", fracture: "glass shatter", bubble: "soft comic pop", cut: "quick whoosh", step: "soft footstep", reveal: "cinematic riser hit" };
  const cues: SfxCue[] = ev.filter((e) => e.at >= 0 && e.at < p.durationSec).sort((a, b) => a.at - b.at).map((e) => ({ at: snapToFrame(e.at), prompt: PROMPT[e.kind], on: e.kind, gain: e.kind === "step" ? 0.25 : e.kind === "bubble" ? 0.35 : e.kind === "explosion" ? 0.9 : 0.55 * (0.6 + (e.strength ?? 0.5)), pan: e.x != null ? clamp(e.x * 2 - 1, -1, 1) * 0.8 : 0 }));
  const merged: SfxCue[] = []; for (const c of cues) { const l = merged[merged.length - 1]; if (l && l.on === c.on && c.at - l.at < 0.08) continue; merged.push(c); }
  return [...merged, ...(p.audioSync?.sfxCues ?? [])].sort((a, b) => a.at - b.at).slice(0, 40);
}
/** Procedural fallback SFX (ffmpeg lavfi) used when an ElevenLabs SFX file for the cue is not available. */
export const SFX_SYNTH: Record<string, string> = {
  collision: "sine=f=95:d=0.22,afade=t=out:st=0.02:d=0.2,volume=1.6", explosion: "anoisesrc=d=1.4:c=brown:a=0.9,lowpass=f=420,afade=t=out:st=0.1:d=1.3",
  lightning: "anoisesrc=d=0.9:c=white:a=0.7,highpass=f=1200,afade=t=out:st=0.02:d=0.85", fracture: "anoisesrc=d=0.5:c=white:a=0.5,highpass=f=3000,afade=t=out:st=0.02:d=0.45",
  bubble: "sine=f=620:d=0.09,afade=t=out:st=0.01:d=0.08", cut: "anoisesrc=d=0.35:c=pink:a=0.5,bandpass=f=1800:w=900,afade=t=in:st=0:d=0.12,afade=t=out:st=0.14:d=0.2",
  step: "anoisesrc=d=0.09:c=brown:a=0.8,lowpass=f=300,afade=t=out:st=0:d=0.09", reveal: "sine=f=220:d=0.8,vibrato=f=6:d=0.4,afade=t=in:st=0:d=0.6,afade=t=out:st=0.6:d=0.2",
};
export function synthSfx(kind: string, out: string): boolean {
  const g = SFX_SYNTH[kind] ?? SFX_SYNTH.collision; const r = run("ffmpeg", ["-y", "-v", "error", "-f", "lavfi", "-i", g, "-ar", "48000", "-ac", "1", out]); return r.code === 0 && fs.existsSync(out);
}

// ------------------------------------------------------------------ reverb presets + mastering
export const REVERB: Record<ReverbPreset, string> = {
  none: "",
  indoor_room: "aecho=0.8:0.88:40|70|110:0.28|0.2|0.12",
  outdoor_street: "aecho=0.8:0.85:180|360|620:0.25|0.16|0.08,lowpass=f=9000",
  bridge_echo: "aecho=0.8:0.9:350|700|1200|1900:0.38|0.3|0.2|0.12,highpass=f=120",
};
export const panGains = (p: number): [number, number] => { const a = ((clamp(p, -1, 1) + 1) * Math.PI) / 4; return [Math.cos(a), Math.sin(a)]; };

export interface MasterOpts {
  voice: string; out: string; sfxCues?: SfxCue[]; sfxDir?: string; reverb?: ReverbPreset; lufs?: number; durationSec: number;
  panLines?: { start: number; end: number; pan: number }[]; denoise?: boolean; compress?: boolean;
}
export interface MasterReport { ok: boolean; measured?: Record<string, string>; steps: string[]; reverb: ReverbPreset; sfxUsed: number; error?: string }
/** Voice chain + SFX mix + (optional) per-line stereo panning, then two-pass loudnorm to the target LUFS. */
export function masterScene(o: MasterOpts): MasterReport {
  const rep: MasterReport = { ok: false, steps: [], reverb: o.reverb ?? "none", sfxUsed: 0 }; const lufs = o.lufs ?? -14, tmp = o.out + ".premix.wav", dir = o.sfxDir ?? "/tmp";
  const voiceChain = ["highpass=f=70", o.denoise === false ? "" : "afftdn=nr=12:nf=-30", o.compress === false ? "" : "acompressor=threshold=0.125:ratio=3:attack=5:release=90:makeup=2", REVERB[o.reverb ?? "none"]].filter(Boolean).join(",");
  const inputs: string[] = ["-i", o.voice]; const fc: string[] = []; const mix: string[] = []; let n = 1;
  if (o.panLines && o.panLines.length) {
    const gate = o.panLines.map((l) => `volume=enable='between(t,${l.start.toFixed(3)},${l.end.toFixed(3)})':volume=0`).join(",");
    fc.push(`[0:a]${voiceChain},${gate},pan=stereo|c0=c0|c1=c0[nar]`); mix.push("[nar]");
    o.panLines.forEach((l, i) => { const [gl, gr] = panGains(l.pan); fc.push(`[0:a]${voiceChain},atrim=start=${l.start.toFixed(3)}:end=${l.end.toFixed(3)},asetpts=PTS-STARTPTS,pan=stereo|c0=${gl.toFixed(3)}*c0|c1=${gr.toFixed(3)}*c0,adelay=${Math.round(l.start * 1000)}|${Math.round(l.start * 1000)}[ln${i}]`); mix.push(`[ln${i}]`); });
    rep.steps.push(`pan:${o.panLines.length}`);
  } else { fc.push(`[0:a]${voiceChain},pan=stereo|c0=c0|c1=c0[nar]`); mix.push("[nar]"); }
  const made = new Map<string, string>();
  for (const c of o.sfxCues ?? []) {
    const kind = c.on ?? "collision"; let file = fs.existsSync(`${dir}/sfx_${kind}.mp3`) ? `${dir}/sfx_${kind}.mp3` : made.get(kind) ?? "";
    if (!file) { const f = `${o.out}.sfx_${kind}.wav`; if (synthSfx(kind, f)) { made.set(kind, f); file = f; } }
    if (!file) continue; inputs.push("-i", file); const [gl, gr] = panGains(c.pan ?? 0), g = (c.gain ?? 0.5), ms = Math.round(c.at * 1000);
    fc.push(`[${n}:a]aformat=channel_layouts=mono,volume=${g.toFixed(2)},pan=stereo|c0=${(gl * 1).toFixed(3)}*c0|c1=${(gr * 1).toFixed(3)}*c0,adelay=${ms}|${ms}[sx${n}]`); mix.push(`[sx${n}]`); n++; rep.sfxUsed++;
  }
  fc.push(`${mix.join("")}amix=inputs=${mix.length}:normalize=0:duration=longest,atrim=duration=${o.durationSec.toFixed(3)},apad=whole_dur=${o.durationSec.toFixed(3)}[mx]`);
  let r = run("ffmpeg", ["-y", "-v", "error", ...inputs, "-filter_complex", fc.join(";"), "-map", "[mx]", "-ar", "48000", "-ac", "2", tmp]);
  if (r.code !== 0) { rep.error = r.stderr.slice(-400); return rep; } rep.steps.push("mix");
  // two-pass loudnorm (measure, then apply with measured values, linear)
  const m = run("ffmpeg", ["-hide_banner", "-nostats", "-i", tmp, "-af", `loudnorm=I=${lufs}:TP=-1.5:LRA=11:print_format=json`, "-f", "null", "-"]);
  const js = /\{[\s\S]*"input_i"[\s\S]*?\}/.exec(m.stderr)?.[0]; let measured: Record<string, string> | undefined;
  try { measured = js ? JSON.parse(js) : undefined; } catch { measured = undefined; }
  const pass2 = measured && Number.isFinite(parseFloat(measured.input_i)) && parseFloat(measured.input_i) > -70
    ? `loudnorm=I=${lufs}:TP=-1.5:LRA=11:measured_I=${measured.input_i}:measured_LRA=${measured.input_lra}:measured_TP=${measured.input_tp}:measured_thresh=${measured.input_thresh}:offset=${measured.target_offset}:linear=true:print_format=summary`
    : `loudnorm=I=${lufs}:TP=-1.5:LRA=11`;
  r = run("ffmpeg", ["-y", "-v", "error", "-i", tmp, "-af", `${pass2},atrim=duration=${o.durationSec.toFixed(3)}`, "-ar", "48000", "-ac", "2", o.out]);
  for (const f of [tmp, ...made.values()]) { try { fs.unlinkSync(f); } catch { /* ignore */ } }
  rep.measured = measured; rep.steps.push("loudnorm2pass"); rep.ok = r.code === 0 && fs.existsSync(o.out); if (!rep.ok) rep.error = r.stderr.slice(-400); return rep;
}
/** Crossfade a list of audio files (equal-power) – used to stitch multi-character dialogue takes without clicks. */
export function crossfadeJoin(files: string[], out: string, fadeSec = 0.06): boolean {
  if (files.length === 1) { fs.copyFileSync(files[0], out); return true; }
  const inputs = files.flatMap((f) => ["-i", f]); let chain = "[0:a]"; const parts: string[] = [];
  for (let i = 1; i < files.length; i++) { parts.push(`${chain}[${i}:a]acrossfade=d=${fadeSec}:c1=qsin:c2=qsin[x${i}]`); chain = `[x${i}]`; }
  const r = run("ffmpeg", ["-y", "-v", "error", ...inputs, "-filter_complex", parts.join(";"), "-map", chain, out]); return r.code === 0;
}
export function buildAudioSync(p: ScenePayload, a: AudioAnalysis | null, collisions: { frame: number; x: number; speed: number }[]): AudioSyncSpec {
  const base = p.audioSync ?? { reverb: "none" as ReverbPreset };
  return { ...base, reverb: base.reverb ?? "none", beats: a?.beats ?? base.beats ?? [], bpm: a?.bpm ?? base.bpm ?? 0, emotionCurve: a?.emotionCurve ?? base.emotionCurve ?? [], sfxCues: placeSfx(p, collisions) };
}
