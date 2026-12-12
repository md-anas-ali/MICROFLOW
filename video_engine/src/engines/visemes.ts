// Bangla phoneme -> viseme engine (pure, no React). Used by CharacterStudio (browser) and the subtitle/A-V sync validators (Node).
import type { Viseme, WordTiming } from "../types";

export interface VisemeSeg { t0: number; t1: number; v: Viseme }
export interface MouthShape { open: number; wide: number; round: number; press: number; teeth: number; tongue: number }

export const MOUTH: Record<Viseme, MouthShape> = {
  sil: { open: 0.02, wide: 0.5, round: 0, press: 0.3, teeth: 0, tongue: 0 },
  aa: { open: 1, wide: 0.6, round: 0.1, press: 0, teeth: 0.3, tongue: 0.3 },
  ee: { open: 0.35, wide: 1, round: 0, press: 0, teeth: 0.9, tongue: 0 },
  oo: { open: 0.42, wide: 0.1, round: 1, press: 0, teeth: 0, tongue: 0 },
  eh: { open: 0.62, wide: 0.82, round: 0, press: 0, teeth: 0.5, tongue: 0.1 },
  ow: { open: 0.72, wide: 0.3, round: 0.75, press: 0, teeth: 0, tongue: 0.1 },
  mbp: { open: 0, wide: 0.5, round: 0, press: 1, teeth: 0, tongue: 0 },
  fv: { open: 0.14, wide: 0.62, round: 0, press: 0, teeth: 1, tongue: 0 },
  tdn: { open: 0.3, wide: 0.62, round: 0, press: 0, teeth: 0.8, tongue: 1 },
  sh: { open: 0.22, wide: 0.45, round: 0.4, press: 0, teeth: 0.7, tongue: 0 },
};

const IND_VOWEL: Record<string, Viseme> = { "অ": "ow", "আ": "aa", "ই": "ee", "ঈ": "ee", "উ": "oo", "ঊ": "oo", "ঋ": "ee", "এ": "eh", "ঐ": "eh", "ও": "ow", "ঔ": "ow" };
const VOWEL_SIGN: Record<string, Viseme> = { "া": "aa", "ি": "ee", "ী": "ee", "ু": "oo", "ূ": "oo", "ৃ": "ee", "ে": "eh", "ৈ": "eh", "ো": "ow", "ৌ": "ow" };
const CONS: Record<string, Viseme> = {
  "ম": "mbp", "প": "mbp", "ব": "mbp", "ভ": "mbp", "ফ": "fv",
  "ত": "tdn", "থ": "tdn", "দ": "tdn", "ধ": "tdn", "ন": "tdn", "ল": "tdn", "র": "tdn", "ড": "tdn", "ঢ": "tdn", "ট": "tdn", "ঠ": "tdn", "ণ": "tdn", "ড়": "tdn", "ঢ়": "tdn",
  "শ": "sh", "ষ": "sh", "স": "sh", "চ": "sh", "ছ": "sh", "জ": "sh", "ঝ": "sh", "য": "sh", "য়": "sh", "হ": "eh", "ক": "eh", "খ": "eh", "গ": "eh", "ঘ": "eh", "ঙ": "eh", "ঞ": "tdn", "ং": "tdn", "ঃ": "eh", "ঁ": "oo",
};
const HASANTA = "্";
const NUM: Record<string, Viseme> = {};

/** Syllable-level viseme units for one word: consonants are short (0.6), vowels are long (1.4). */
export function wordToUnits(word: string): { v: Viseme; w: number }[] {
  const chars = Array.from(word.normalize("NFC")); const out: { v: Viseme; w: number }[] = [];
  for (let i = 0; i < chars.length; i++) {
    const c = chars[i];
    if (IND_VOWEL[c]) { out.push({ v: IND_VOWEL[c], w: 1.4 }); continue; }
    if (VOWEL_SIGN[c]) { out.push({ v: VOWEL_SIGN[c], w: 1.4 }); continue; }
    if (CONS[c]) {
      out.push({ v: CONS[c], w: 0.6 });
      const n = chars[i + 1];
      if (n === HASANTA) { i++; continue; }                         // conjunct: no inherent vowel
      if (n && VOWEL_SIGN[n]) continue;                              // explicit vowel sign follows
      if (i < chars.length - 1 || !/[ংঃঁ]/.test(c)) out.push({ v: "ow", w: 0.9 });  // inherent /ɔ/
      continue;
    }
    if (c === HASANTA || c === "়" || c === "‌" || c === "‍") continue;
    if (/[0-9০-৯]/.test(c)) { out.push({ v: NUM[c] ?? "ee", w: 1 }); continue; }
    if (/[a-z]/i.test(c)) { out.push({ v: /[aeiou]/i.test(c) ? "aa" : /[mbp]/i.test(c) ? "mbp" : /[fv]/i.test(c) ? "fv" : "tdn", w: 0.9 }); continue; }
  }
  return out.length ? out : [{ v: "sil", w: 1 }];
}
/** Build the viseme timeline for spoken words (each word's span is split across its syllable units). */
export function buildVisemeTimeline(words: WordTiming[], offset = 0): VisemeSeg[] {
  const segs: VisemeSeg[] = []; let cursor = 0;
  for (const w of words) {
    const s = w.start + offset, e = Math.max(s + 0.05, w.end + offset);
    if (s > cursor + 0.04) segs.push({ t0: cursor, t1: s, v: "sil" });
    const units = wordToUnits(w.text), tot = units.reduce((a, u) => a + u.w, 0); let t = s;
    for (const u of units) { const d = ((e - s) * u.w) / tot; segs.push({ t0: t, t1: t + d, v: u.v }); t += d; }
    cursor = e;
  }
  return segs;
}
export function visemeAt(segs: VisemeSeg[], t: number): { cur: VisemeSeg | null; next: VisemeSeg | null; k: number } {
  let lo = 0, hi = segs.length - 1, idx = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (segs[m].t0 <= t) { idx = m; lo = m + 1; } else hi = m - 1; }
  if (idx < 0) return { cur: null, next: segs[0] ?? null, k: 0 };
  const cur = segs[idx]; if (t > cur.t1 + 0.12) return { cur: null, next: segs[idx + 1] ?? null, k: 0 };
  const next = segs[idx + 1] ?? null; const k = next && cur.t1 - t < 0.06 ? 1 - (cur.t1 - t) / 0.06 : 0;
  return { cur, next, k };
}
/** Mouth parameters at time t. `energy` (0..1 voice envelope) corrects the phoneme timeline: silence closes the mouth, loud syllables open wider. */
export function mouthAt(segs: VisemeSeg[] | null, t: number, energy: number | null): MouthShape {
  let m: MouthShape;
  if (segs && segs.length) {
    const { cur, next, k } = visemeAt(segs, t);
    const a = MOUTH[cur?.v ?? "sil"], b = next && k > 0 ? MOUTH[next.v] : a;
    m = { open: a.open + (b.open - a.open) * k, wide: a.wide + (b.wide - a.wide) * k, round: a.round + (b.round - a.round) * k, press: a.press + (b.press - a.press) * k, teeth: a.teeth + (b.teeth - a.teeth) * k, tongue: a.tongue + (b.tongue - a.tongue) * k };
    if (energy != null) { const g = Math.min(1.25, 0.35 + energy * 1.1); m = { ...m, open: Math.min(1, m.open * (cur ? g : 1)) * (energy < 0.04 && !cur ? 0.2 : 1) }; if (energy < 0.025) m.open *= 0.35; }
    return m;
  }
  const e = energy ?? 0; const cyc: Viseme[] = ["aa", "eh", "oo", "ee", "ow", "tdn"]; const v = cyc[Math.floor(t * 7) % cyc.length];
  const b = MOUTH[v]; return { ...b, open: b.open * Math.min(1, e * 1.6), press: e < 0.05 ? 0.4 : 0 };
}
