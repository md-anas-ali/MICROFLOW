// Pure (React-free) NLE helpers shared by the browser composition and the Node director: auto trim + scene versioning.
import type { ScenePayload } from "../types";
import { FPS } from "../types";
const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));

// ------------------------------------------------------------------ automatic clip trimming (silence/energy based)
export interface TrimResult { inFrame: number; outFrame: number; inSec: number; outSec: number; trimmedStart: number; trimmedEnd: number }
/** Trim leading/trailing silence of a per-frame voice envelope; keeps `padSec` of room so speech is never clipped. */
export function autoTrim(envelope: number[], opts: { thresh?: number; padSec?: number; minKeepSec?: number } = {}): TrimResult {
  const th = opts.thresh ?? 0.04, pad = Math.round((opts.padSec ?? 0.12) * FPS), n = envelope.length;
  let a = 0; while (a < n && envelope[a] < th) a++; let b = n - 1; while (b > a && envelope[b] < th) b--;
  if (a >= b || (b - a + 1) / FPS < (opts.minKeepSec ?? 0.5)) return { inFrame: 0, outFrame: n, inSec: 0, outSec: n / FPS, trimmedStart: 0, trimmedEnd: 0 };
  const i = Math.max(0, a - pad), o = Math.min(n, b + 1 + pad);
  return { inFrame: i, outFrame: o, inSec: i / FPS, outSec: o / FPS, trimmedStart: i / FPS, trimmedEnd: (n - o) / FPS };
}

// ------------------------------------------------------------------ versioning + diff
export interface VersionEntry { v: number; at: string; hash: string; label: string; changes: string[] }
const stable = (o: unknown): string => JSON.stringify(o, (_, v) => (v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, v[k]])) : v));
export function hashPayload(p: unknown): string { const s = stable(p); let h = 5381; for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0; return (h >>> 0).toString(16).padStart(8, "0"); }
/** Deep diff of two payloads -> list of changed JSON paths ("characters[0].x: 0.3 -> 0.5"). */
export function diffPayloads(a: unknown, b: unknown, path = "", out: string[] = []): string[] {
  if (a === b) return out;
  if (typeof a !== "object" || typeof b !== "object" || !a || !b) { out.push(`${path || "$"}: ${stable(a)?.slice(0, 40)} -> ${stable(b)?.slice(0, 40)}`); return out; }
  const keys = new Set([...Object.keys(a as object), ...Object.keys(b as object)]);
  for (const k of keys) diffPayloads((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k], Array.isArray(a) ? `${path}[${k}]` : path ? `${path}.${k}` : k, out);
  return out;
}
/** Snapshot log: append a version when the payload changed; returns the updated log (kept to the last 20). */
export function snapshotVersion(log: VersionEntry[], payload: ScenePayload, label = "auto", prev?: ScenePayload | null, now = new Date().toISOString()): VersionEntry[] {
  const hash = hashPayload({ ...payload, voiceEnvelope: undefined, words: payload.words }); const last = log[log.length - 1];
  if (last && last.hash === hash) return log;
  return [...log, { v: (last?.v ?? 0) + 1, at: now, hash, label, changes: prev ? diffPayloads({ ...prev, voiceEnvelope: undefined }, { ...payload, voiceEnvelope: undefined }).slice(0, 40) : ["initial"] }].slice(-20);
}

