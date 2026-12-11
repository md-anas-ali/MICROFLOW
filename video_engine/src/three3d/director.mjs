// Pure, deterministic helpers shared by the browser renderer (Explainer3D.tsx) and the Node dry-run (scene3d_check.mjs).
// No THREE import here: everything works on plain numbers/arrays, so it can be unit-tested without WebGL.

export const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);
export const lerp = (a, b, t) => a + (b - a) * t;

export const EASE = {
  linear: (t) => t,
  in: (t) => t * t * t,
  out: (t) => 1 - Math.pow(1 - t, 3),
  inOut: (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2),
  soft: (t) => t * t * (3 - 2 * t),
  back: (t) => { const c1 = 1.70158, c3 = c1 + 1; return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2); },
};
export const easeFn = (name) => EASE[name] || EASE.inOut;

/** keys: [{t, v, e?}] sorted by t. Value before the first key = first value, after the last = last value. */
export function trackValue(keys, t) {
  if (!keys || !keys.length) return 0;
  if (t <= keys[0].t) return keys[0].v;
  const last = keys[keys.length - 1];
  if (t >= last.t) return last.v;
  for (let i = 0; i < keys.length - 1; i++) {
    const a = keys[i], b = keys[i + 1];
    if (t >= a.t && t < b.t) {
      const u = (t - a.t) / Math.max(1e-6, b.t - a.t);
      return a.v + (b.v - a.v) * easeFn(b.e)(u);
    }
  }
  return last.v;
}

const DEG = Math.PI / 180;

/** Orbit camera around a (possibly moving) look target. Distance is interpolated in log space = a natural, exponential zoom.
 *  keys: [{t, look: 'anchor_name' | [x,y,z], dist, az, el, fov?, roll?, e?}]. resolve(look) -> [x,y,z]. */
export function cameraAt(keys, t, resolve) {
  const R = (l) => { const p = resolve(l); return p && p.length === 3 && p.every(Number.isFinite) ? p : [0, 0, 0]; };
  if (!keys || !keys.length) keys = [{ t: 0, look: [0, 0, 0], dist: 4, az: 20, el: 15, fov: 35 }];
  let a = keys[0], b = keys[0], u = 0;
  if (t >= keys[keys.length - 1].t) { a = b = keys[keys.length - 1]; }
  else if (t > keys[0].t) {
    for (let i = 0; i < keys.length - 1; i++) {
      if (t >= keys[i].t && t < keys[i + 1].t) {
        a = keys[i]; b = keys[i + 1];
        u = easeFn(b.e)((t - a.t) / Math.max(1e-6, b.t - a.t));
        break;
      }
    }
  }
  const la = R(a.look), lb = R(b.look);
  const look = [lerp(la[0], lb[0], u), lerp(la[1], lb[1], u), lerp(la[2], lb[2], u)];
  const da = Math.max(0.01, a.dist ?? 4), db = Math.max(0.01, b.dist ?? 4);
  const dist = Math.exp(lerp(Math.log(da), Math.log(db), u));
  const az = lerp(a.az ?? 0, b.az ?? 0, u) * DEG, el = lerp(a.el ?? 10, b.el ?? 10, u) * DEG;
  const fov = lerp(a.fov ?? 35, b.fov ?? 35, u), roll = lerp(a.roll ?? 0, b.roll ?? 0, u);
  const pos = [look[0] + dist * Math.sin(az) * Math.cos(el), look[1] + dist * Math.sin(el), look[2] + dist * Math.cos(az) * Math.cos(el)];
  return { pos, look, dist, fov, roll };
}

/** 0..1 opacity of an overlay that is visible in [from, to] with soft fades. */
export function windowOpacity(t, from, to, fin = 0.25, fout = 0.25) {
  if (t < from || t > to) return 0;
  return Math.min(clamp01((t - from) / Math.max(1e-3, fin)), clamp01((to - t) / Math.max(1e-3, fout)));
}

const BN = ["০", "১", "২", "৩", "৪", "৫", "৬", "৭", "৮", "৯"];
export const toBnDigits = (s) => String(s).replace(/[0-9]/g, (d) => BN[+d]);

/** 494513 -> "৪,৯৪,৫১৩" (Indian grouping, which is what Bangla readers expect). */
export function formatBn(n) {
  const neg = n < 0;
  let s = String(Math.round(Math.abs(n)));
  if (s.length > 3) {
    const last3 = s.slice(-3);
    let rest = s.slice(0, -3);
    const parts = [];
    while (rest.length > 2) { parts.unshift(rest.slice(-2)); rest = rest.slice(0, -2); }
    if (rest) parts.unshift(rest);
    s = parts.join(",") + "," + last3;
  }
  return (neg ? "-" : "") + toBnDigits(s);
}
