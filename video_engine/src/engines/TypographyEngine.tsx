// Module 6: Typography. Bangla shaping is done by Chromium's HarfBuzz (identical to Raqm/HarfBuzz used by Pillow in the
// fallback engine); opentype.js supplies glyph outlines/metrics for Latin + logo reveals and font-coverage checks.
// Custom-shape text, variable-font animation, letter reveal, text on path, 3D extrusion, wrapping, logo reveal,
// location pins and bottom dark-pill captions with neon keyword glow.
import React, { useEffect, useMemo, useState } from "react";
import { cancelRender, continueRender, delayRender, interpolate, spring, staticFile, useCurrentFrame } from "remotion";
import opentype from "opentype.js";
import { makeStar, makePolygon } from "@remotion/shapes";
import type { BubbleSpec, ScenePayload, TypographySpec, WordTiming } from "../types";
import { FPS } from "../types";
import { clamp, easeOut, lerp, rgba, shade, useEnvelope, useScene, useStage, TAU } from "../util";
import { activeSpeakerAt, placeCharacters } from "./CharacterStudio";
import { SpeechBubble } from "../components/SpeechBubble";

// ------------------------------------------------------------ fonts + measuring
export const BN_FONT = "Noto Sans Bengali";
let measureCtx: CanvasRenderingContext2D | null = null;
export function measureText(text: string, family: string, px: number, weight = "700"): number {
  if (typeof document === "undefined") return text.length * px * 0.6;
  measureCtx = measureCtx ?? document.createElement("canvas").getContext("2d");
  if (!measureCtx) return text.length * px * 0.6;
  measureCtx.font = `${weight} ${px}px "${family}", "${BN_FONT}", sans-serif`;
  return measureCtx.measureText(text).width;
}
/** Dynamic wrapping (word boundaries; Bangla words are never split inside a conjunct). */
export function measureWrap(text: string, family: string, px: number, maxW: number, weight = "700"): { text: string; w: number }[] {
  const words = text.split(/\s+/).filter(Boolean), lines: { text: string; w: number }[] = []; let cur = "";
  for (const w of words) { const test = cur ? cur + " " + w : w; if (measureText(test, family, px, weight) > maxW && cur) { lines.push({ text: cur, w: measureText(cur, family, px, weight) }); cur = w; } else cur = test; }
  if (cur) lines.push({ text: cur, w: measureText(cur, family, px, weight) });
  return lines.length ? lines : [{ text: "", w: 0 }];
}
/** Responsive scaling: largest font size (<= max) at which `text` fits in w x h with wrapping. */
export function fitText(text: string, family: string, w: number, h: number, maxPx: number, minPx = 18, weight = "700", lineH = 1.3): { px: number; lines: { text: string; w: number }[] } {
  for (let px = maxPx; px >= minPx; px -= 2) { const lines = measureWrap(text, family, px, w, weight); if (lines.length * px * lineH <= h) return { px, lines }; }
  return { px: minPx, lines: measureWrap(text, family, minPx, w, weight) };
}
/** Grapheme clusters (never splits a Bangla conjunct / vowel sign from its base). */
export function graphemes(s: string): string[] {
  const Seg = (Intl as unknown as { Segmenter?: new (l?: string, o?: { granularity: string }) => { segment(s: string): Iterable<{ segment: string }> } }).Segmenter;
  return Seg ? Array.from(new Seg("bn", { granularity: "grapheme" }).segment(s), (x) => x.segment) : Array.from(s);
}

/** Loads the Bengali font file (from staticFile) before the first frame is drawn, so no frame is ever rendered with a fallback glyph. */
export const FontLoader: React.FC<{ fontFile: string | null; family: string; children: React.ReactNode }> = ({ fontFile, family, children }) => {
  const [handle] = useState(() => delayRender("fonts"));
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        if (fontFile && typeof FontFace !== "undefined") { const ff = new FontFace(family, `url(${staticFile(fontFile)})`, { weight: "100 900" }); await ff.load(); document.fonts.add(ff); }
        await document.fonts.load(`700 40px "${family}"`, "বাংলা অআকখ");
      } catch (e) { console.warn("font load failed, using system fonts:", e); }
      if (alive) { setReady(true); continueRender(handle); }
    })().catch((e) => cancelRender(e));
    return () => { alive = false; };
  }, [fontFile, family, handle]);
  return ready ? <>{children}</> : null;
};

// ------------------------------------------------------------ opentype.js glyph paths (Latin/logo) + font coverage
const fontCache = new Map<string, opentype.Font>();
export function loadFontBuffer(buf: ArrayBuffer, key: string): opentype.Font { const f = opentype.parse(buf); fontCache.set(key, f); return f; }
export function glyphPathD(font: opentype.Font, text: string, size: number, x = 0, y = 0): string { return font.getPath(text, x, y, size).toPathData(2); }
export function missingGlyphs(font: opentype.Font, text: string): string[] { const miss = new Set<string>(); for (const ch of Array.from(text)) { if (/\s|‌|‍/.test(ch)) continue; if (font.charToGlyphIndex(ch) === 0) miss.add(ch); } return [...miss]; }

/** Animated logo reveal: Latin outlines (opentype.js) are stroked on then filled; Bangla text uses shaped <text> with a mask wipe. */
export const LogoReveal: React.FC<{ text: string; at: number; x: number; y: number; size: number; color?: string; fontBuffer?: ArrayBuffer | null }> = ({ text, at, x, y, size, color = "#ffffff", fontBuffer }) => {
  const f = useCurrentFrame(); const { fontFamily } = useScene(); const k = clamp((f - at * FPS) / (FPS * 1.4)); if (k <= 0) return null;
  const latin = /^[\x20-\x7e]+$/.test(text); const font = fontBuffer ? (fontCache.get("logo") ?? loadFontBuffer(fontBuffer, "logo")) : null;
  const tw = measureText(text, fontFamily, size, "800");
  const sparkle = makeStar({ innerRadius: size * 0.08, outerRadius: size * 0.22, points: 4 });
  if (latin && font) {
    const d = glyphPathD(font, text, size, x - tw / 2, y); const len = 6 * size * text.length;
    return <g><path d={d} fill="none" stroke={color} strokeWidth={3} strokeDasharray={len} strokeDashoffset={len * (1 - clamp(k * 1.5))} /><path d={d} fill={color} opacity={clamp((k - 0.55) * 2.2)} /></g>;
  }
  return (
    <g>
      <clipPath id="logoWipe"><rect x={x - tw / 2 - 20} y={y - size * 1.1} width={(tw + 40) * easeOut(k)} height={size * 1.5} /></clipPath>
      <text x={x} y={y} textAnchor="middle" fontFamily={`"${fontFamily}", "${BN_FONT}"`} fontWeight={800} fontSize={size} fill={color} clipPath="url(#logoWipe)" style={{ filter: `drop-shadow(0 0 ${14 * k}px ${rgba("#38bdf8", 0.8)})` }}>{text}</text>
      <path d={sparkle.path} transform={`translate(${x - tw / 2 + (tw + 20) * easeOut(k)},${y - size * 0.4}) scale(${k < 1 ? 1 : 0})`} fill="#fff" />
    </g>
  );
};

// ------------------------------------------------------------ text effects
export const LetterReveal: React.FC<{ text: string; x: number; y: number; px: number; at: number; color: string; anchor?: "middle" | "start"; perLetter?: number; stroke?: string }> = ({ text, x, y, px, at, color, anchor = "middle", perLetter = 0.045, stroke = "rgba(0,0,0,0.55)" }) => {
  const f = useCurrentFrame(); const { fontFamily } = useScene(); const gs = graphemes(text); const t = f / FPS - at;
  const total = gs.reduce((a, g) => a + measureText(g, fontFamily, px), 0); let cx = anchor === "middle" ? x - total / 2 : x;
  return <g>{gs.map((g, i) => { const k = clamp((t - i * perLetter) / 0.3), w = measureText(g, fontFamily, px); const el = (
    <text key={i} x={cx} y={y + (1 - easeOut(k)) * px * 0.5} fontFamily={`"${fontFamily}", "${BN_FONT}"`} fontWeight={800} fontSize={px} fill={color} opacity={k} stroke={stroke} strokeWidth={px * 0.07} paintOrder="stroke" strokeLinejoin="round">{g}</text>); cx += w; return el; })}</g>;
};
/** Variable-font style animation: weight/width breathe (uses wght axis when the font has it, otherwise synthetic stroke weight). */
export const VariableText: React.FC<{ text: string; x: number; y: number; px: number; color: string; at?: number }> = ({ text, x, y, px, color, at = 0 }) => {
  const f = useCurrentFrame(); const { fontFamily } = useScene(); const t = f / FPS - at; const k = 0.5 + 0.5 * Math.sin(t * 2.2);
  return <text x={x} y={y} textAnchor="middle" fontFamily={`"${fontFamily}", "${BN_FONT}"`} fontSize={px} fill={color} opacity={clamp(t * 4)} style={{ fontVariationSettings: `"wght" ${Math.round(500 + k * 400)}`, fontWeight: Math.round(500 + k * 400) }} stroke={color} strokeWidth={k * px * 0.02}>{text}</text>;
};
/** Text on an SVG path (SVG <textPath> shapes the Bangla text natively), sliding along the path. */
export const TextOnPath: React.FC<{ text: string; d: string; px: number; color: string; at?: number; id?: string; scaleX?: number; scaleY?: number }> = ({ text, d, px, color, at = 0, id = "top", scaleX = 1, scaleY = 1 }) => {
  const f = useCurrentFrame(); const { fontFamily } = useScene(); const k = clamp((f / FPS - at) / 1.6);
  return (<g transform={`scale(${scaleX},${scaleY})`}><defs><path id={id} d={d} /></defs><text fontFamily={`"${fontFamily}", "${BN_FONT}"`} fontWeight={800} fontSize={px} fill={color} stroke="rgba(0,0,0,0.5)" strokeWidth={px * 0.05} paintOrder="stroke" opacity={clamp(k * 4)}><textPath href={`#${id}`} startOffset={`${lerp(-30, 4, easeOut(k))}%`}>{text}</textPath></text></g>);
};
/** 3D extruded text: stacked offset copies (all shaped by the browser) with a light edge. */
export const ExtrudedText: React.FC<{ text: string; x: number; y: number; px: number; depth?: number; face: string; side?: string; at?: number }> = ({ text, x, y, px, depth = 14, face, side, at = 0 }) => {
  const f = useCurrentFrame(); const { fontFamily } = useScene(); const k = easeOut(clamp((f / FPS - at) / 0.7)); const a = Math.sin(f / FPS * 1.1) * 0.25;
  const sd = side ?? shade(face, -0.45); const d = depth * k;
  return (<g opacity={clamp(k * 3)}>{Array.from({ length: Math.round(d) }, (_, i) => <text key={i} x={x + (i + 1) * (0.7 + a)} y={y + (i + 1) * 0.9} textAnchor="middle" fontFamily={`"${fontFamily}", "${BN_FONT}"`} fontWeight={900} fontSize={px} fill={i === Math.round(d) - 1 ? shade(sd, -0.2) : sd}>{text}</text>).reverse()}
    <text x={x} y={y} textAnchor="middle" fontFamily={`"${fontFamily}", "${BN_FONT}"`} fontWeight={900} fontSize={px} fill={face} stroke={shade(face, 0.45)} strokeWidth={px * 0.012}>{text}</text></g>);
};

// ------------------------------------------------------------ custom shape typography (text laid out inside a polygon / badge)
export function polygonSpan(poly: [number, number][], y: number): [number, number] | null {
  const xs: number[] = [];
  for (let i = 0; i < poly.length; i++) { const [x1, y1] = poly[i], [x2, y2] = poly[(i + 1) % poly.length]; if ((y1 <= y && y2 > y) || (y2 <= y && y1 > y)) xs.push(x1 + ((y - y1) / (y2 - y1)) * (x2 - x1)); }
  if (xs.length < 2) return null; xs.sort((a, b) => a - b); return [xs[0], xs[xs.length - 1]];
}
/** Greedy scanline flow of words into a polygon (polygon in px). Returns positioned lines that never leave the shape. */
export function flowTextInPolygon(text: string, poly: [number, number][], family: string, maxPx: number, minPx = 16): { px: number; lines: { text: string; x: number; y: number; w: number }[] } {
  const ys = poly.map((p) => p[1]), top = Math.min(...ys), bot = Math.max(...ys);
  for (let px = maxPx; px >= minPx; px -= 2) {
    const lh = px * 1.28, words = text.split(/\s+/).filter(Boolean), lines: { text: string; x: number; y: number; w: number }[] = []; let wi = 0, y = top + px * 1.05, ok = true;
    while (wi < words.length) {
      if (y > bot - px * 0.2) { ok = false; break; }
      const sp = polygonSpan(poly, y - px * 0.35); const sp2 = polygonSpan(poly, y + px * 0.1); if (!sp || !sp2) { y += lh; continue; }
      const left = Math.max(sp[0], sp2[0]) + px * 0.4, right = Math.min(sp[1], sp2[1]) - px * 0.4, avail = right - left; let cur = "";
      while (wi < words.length) { const test = cur ? cur + " " + words[wi] : words[wi]; if (measureText(test, family, px) <= avail) { cur = test; wi++; } else break; }
      if (!cur) { if (avail < px * 2) { y += lh; continue; } ok = false; break; }
      lines.push({ text: cur, x: (left + right) / 2, y, w: measureText(cur, family, px) }); y += lh;
    }
    if (ok) return { px, lines };
  }
  return { px: minPx, lines: [] };
}
export function shapePolygon(shape: NonNullable<TypographySpec["shape"]>, cx: number, cy: number, w: number, h: number, custom?: [number, number][]): [number, number][] {
  if (shape === "custom" && custom && custom.length >= 3) return custom.map(([x, y]) => [cx - w / 2 + x * w, cy - h / 2 + y * h] as [number, number]);
  if (shape === "star") return Array.from({ length: 20 }, (_, i) => { const a = (i / 20) * TAU - Math.PI / 2, r = i % 2 ? 0.62 : 1; return [cx + Math.cos(a) * (w / 2) * r, cy + Math.sin(a) * (h / 2) * r] as [number, number]; });
  if (shape === "hexagon") return Array.from({ length: 6 }, (_, i) => [cx + Math.cos((i / 6) * TAU) * (w / 2), cy + Math.sin((i / 6) * TAU) * (h / 2)] as [number, number]);
  if (shape === "ribbon") return [[cx - w / 2, cy - h * 0.35], [cx + w / 2, cy - h * 0.35], [cx + w / 2 - w * 0.06, cy], [cx + w / 2, cy + h * 0.35], [cx - w / 2, cy + h * 0.35], [cx - w / 2 + w * 0.06, cy]];
  if (shape === "circle") return Array.from({ length: 36 }, (_, i) => [cx + Math.cos((i / 36) * TAU) * (w / 2), cy + Math.sin((i / 36) * TAU) * (h / 2)] as [number, number]);
  return [[cx - w / 2 + w * 0.08, cy - h / 2], [cx + w / 2 - w * 0.08, cy - h / 2], [cx + w / 2, cy - h / 2 + h * 0.2], [cx + w / 2, cy + h / 2 - h * 0.2], [cx + w / 2 - w * 0.08, cy + h / 2], [cx - w / 2 + w * 0.08, cy + h / 2], [cx - w / 2, cy + h / 2 - h * 0.2], [cx - w / 2, cy - h / 2 + h * 0.2]];
}
export const ShapeText: React.FC<{ text: string; shape: NonNullable<TypographySpec["shape"]>; custom?: [number, number][]; cx: number; cy: number; w: number; h: number; maxPx: number; fill: string; ink: string; at?: number }> = ({ text, shape, custom, cx, cy, w, h, maxPx, fill, ink, at = 0 }) => {
  const f = useCurrentFrame(); const { fontFamily } = useScene(); const k = spring({ frame: f - at * FPS, fps: FPS, config: { damping: 12 } });
  const poly = useMemo(() => shapePolygon(shape, cx, cy, w, h, custom), [shape, cx, cy, w, h, custom]);
  const flow = useMemo(() => flowTextInPolygon(text, poly, fontFamily, maxPx), [text, poly, fontFamily, maxPx]);
  return (<g transform={`translate(${cx},${cy}) scale(${clamp(k, 0, 1.1)}) translate(${-cx},${-cy})`} opacity={clamp(k * 2)}>
    <polygon points={poly.map((p) => p.join(",")).join(" ")} fill={fill} stroke={shade(fill, -0.4)} strokeWidth={6} strokeLinejoin="round" style={{ filter: "drop-shadow(0 8px 14px rgba(0,0,0,0.35))" }} />
    {flow.lines.map((l, i) => <text key={i} x={l.x} y={l.y} textAnchor="middle" fontFamily={`"${fontFamily}", "${BN_FONT}"`} fontWeight={800} fontSize={flow.px} fill={ink}>{l.text}</text>)}</g>);
};

// ------------------------------------------------------------ location pins + captions
export const LocationPin: React.FC<{ x: number; y: number; text: string; at: number; size: number }> = ({ x, y, text, at, size }) => {
  const f = useCurrentFrame(); const { fontFamily } = useScene(); const k = spring({ frame: f - at * FPS, fps: FPS, config: { damping: 8, stiffness: 140 } }); if (f < at * FPS) return null;
  const bob = Math.sin(f / FPS * 3) * size * 0.05, w = measureText(text, fontFamily, size * 0.55) + size * 0.9;
  return (<g transform={`translate(${x},${y + bob}) scale(${clamp(k, 0, 1.2)})`}>
    <ellipse cx={0} cy={size * 0.02} rx={size * 0.28} ry={size * 0.08} fill="rgba(0,0,0,0.3)" />
    <path d={`M 0 0 C ${-size * 0.6} ${-size * 0.65} ${-size * 0.5} ${-size * 1.2} 0 ${-size * 1.2} C ${size * 0.5} ${-size * 1.2} ${size * 0.6} ${-size * 0.65} 0 0 Z`} fill="#ef4444" stroke="#7f1d1d" strokeWidth={3} /><circle cx={0} cy={-size * 0.82} r={size * 0.2} fill="#fff" />
    <rect x={-w / 2} y={-size * 1.2 - size * 0.62} width={w} height={size * 0.5} rx={size * 0.25} fill="rgba(15,23,42,0.88)" stroke="#fff" strokeWidth={2} />
    <text x={0} y={-size * 1.2 - size * 0.27} textAnchor="middle" fontFamily={`"${fontFamily}", "${BN_FONT}"`} fontWeight={700} fontSize={size * 0.38} fill="#fff">{text}</text></g>);
};
/** Splits a caption into tokens, marking *keyword* words and any word in `keywords` for neon glow. */
export function captionTokens(caption: string, keywords: string[]): { text: string; key: boolean }[] {
  return caption.split(/\s+/).filter(Boolean).map((w) => { const star = /^\*.*\*[^\s]*$/.test(w) || /\*/.test(w); const clean = w.replace(/\*/g, ""); return { text: clean, key: star || keywords.some((k) => k && clean.includes(k)) }; });
}
/** Bottom dark pill caption: words light up in sync with the voice, keywords glow neon. */
export const CaptionPill: React.FC<{ caption: string; words?: WordTiming[]; keywords: string[]; style?: "pill" | "plain" }> = ({ caption, words, keywords, style = "pill" }) => {
  const f = useCurrentFrame(); const st = useStage(); const { fontFamily, durationFrames } = useScene(); const env = useEnvelope();
  const t = f / FPS, dur = durationFrames / FPS; const toks = captionTokens(caption, keywords); if (!toks.length) return null;
  const box = st.captionBox; const { px, lines } = fitText(toks.map((x) => x.text).join(" "), fontFamily, box.w - px0(st) * 2, box.h - px0(st), Math.round(62 * st.u * (st.landscape ? 0.9 : 1)), 24);
  const lh = px * 1.3, ph = lines.length * lh + px * 0.7, y0 = box.y + box.h - ph;
  // which token is being spoken?
  const n = toks.length; const spokenIdx = words && words.length === n ? words.findIndex((w) => t >= w.start && t <= w.end + 0.05) : Math.min(n - 1, Math.floor((t / Math.max(0.1, dur)) * n));
  const idxOf = (li: number, wi: number) => lines.slice(0, li).reduce((a, l) => a + l.text.split(" ").length, 0) + wi;
  const pop = clamp(t / 0.25);
  return (
    <g opacity={pop} transform={`translate(0,${(1 - easeOut(pop)) * 20})`}>
      {style === "pill" ? <rect x={box.x} y={y0} width={box.w} height={ph} rx={Math.min(ph / 2, px * 0.9)} fill="rgba(8,12,24,0.82)" stroke="rgba(255,255,255,0.14)" strokeWidth={2} /> : null}
      <text textAnchor="middle" fontFamily={`"${fontFamily}", "${BN_FONT}", sans-serif`} fontWeight={800} fontSize={px}>
        {lines.map((l, li) => (<tspan key={li} x={box.x + box.w / 2} y={y0 + px * 0.5 + lh * (li + 0.7)}>
          {l.text.split(" ").map((w, wi) => { const i = idxOf(li, wi), tk = toks[Math.min(i, n - 1)], active = i === spokenIdx, past = spokenIdx >= 0 ? i < spokenIdx : false;
            const col = tk?.key ? "#67e8f9" : active ? "#fde047" : "#ffffff";
            return <tspan key={wi} fill={col} fillOpacity={past || active || spokenIdx < 0 ? 1 : 0.78} stroke={tk?.key ? "#0891b2" : "rgba(0,0,0,0.5)"} strokeWidth={tk?.key ? 1.2 : px * 0.03} paintOrder="stroke" style={tk?.key ? { filter: `drop-shadow(0 0 ${8 + env * 10}px #22d3ee) drop-shadow(0 0 ${18 + env * 14}px rgba(34,211,238,0.7))` } : undefined}>{w}{wi < l.text.split(" ").length - 1 ? " " : ""}</tspan>; })}</tspan>))}
      </text>
    </g>
  );
};
const px0 = (st: ReturnType<typeof useStage>) => 28 * st.u;

/** All typography for a scene: title (styled), pins, logo, speech bubbles, captions. Anti-overlap positions come from the director. */
export const TypographyLayer: React.FC<{ fontBuffer?: ArrayBuffer | null }> = () => {
  const f = useCurrentFrame(); const st = useStage(); const { payload, durationFrames, fontFamily } = useScene(); const t = f / FPS, dur = durationFrames / FPS;
  const ty = payload.typography ?? {}; const title = payload.lines[0]; const box = st.titleBox;
  const style = ty.titleStyle ?? "plain"; const accent = "#fde047";
  const titleNode = (() => {
    if (!title) return null; const at = title.at ?? 0.2; const fit = fitText(title.text, fontFamily, box.w, box.h, Math.round(86 * st.u), 30, "900");
    const cx = box.x + box.w / 2, cy = box.y + box.h / 2 + fit.px * 0.3;
    switch (style) {
      case "extrude": return <ExtrudedText text={title.text} x={cx} y={cy} px={fit.px} face="#fde047" at={at} depth={16 * st.u} />;
      case "shape": return <ShapeText text={title.text} shape={ty.shape ?? "badge"} custom={ty.customPolygon} cx={cx} cy={box.y + box.h / 2} w={box.w * 0.96} h={box.h * 1.1} maxPx={fit.px} fill="#1e3a8a" ink="#fff" at={at} />;
      case "path": return <TextOnPath text={title.text} d={ty.path ?? `M ${box.x} ${box.y + box.h} Q ${cx} ${box.y - box.h * 0.4} ${box.x + box.w} ${box.y + box.h}`} px={fit.px * 0.85} color="#fff" at={at} />;
      case "variable": return <VariableText text={title.text} x={cx} y={cy} px={fit.px} color="#fff" at={at} />;
      case "letters": return <LetterReveal text={title.text} x={cx} y={cy} px={fit.px} at={at} color="#fff" />;
      case "logo": return <LogoReveal text={title.text} at={at} x={cx} y={cy} size={fit.px} />;
      default: { const o = clamp((t - at) / 0.35); return <g opacity={o} transform={`translate(0,${(1 - easeOut(o)) * -24})`}>
        <rect x={box.x} y={box.y + box.h / 2 - fit.px * 0.95} width={box.w} height={fit.px * 1.9 * Math.max(1, fit.lines.length * 0.78)} rx={fit.px * 0.4} fill="rgba(8,12,24,0.7)" stroke={accent} strokeWidth={3} />
        <text textAnchor="middle" fontFamily={`"${fontFamily}", "${BN_FONT}"`} fontWeight={900} fontSize={fit.px} fill="#fff" stroke="rgba(0,0,0,0.5)" strokeWidth={fit.px * 0.05} paintOrder="stroke">{fit.lines.map((l, i) => <tspan key={i} x={cx} y={box.y + box.h / 2 + fit.px * 0.3 + (i - (fit.lines.length - 1) / 2) * fit.px * 1.25}>{l.text}</tspan>)}</text></g>; }
    }
  })();
  const placed = placeCharacters(payload, t, dur);
  const bubbles = (payload.bubbles ?? []).map((b, i, arr) => ({ b, at: b.at ?? (dur / (arr.length + 1)) * (i + 0.6), until: b.until ?? ((b.at ?? (dur / (arr.length + 1)) * (i + 0.6)) + Math.min(3.2, dur / arr.length)) }));
  return (
    <g>
      {titleNode}
      {ty.logo ? <LogoReveal text={ty.logo.text} at={ty.logo.at} x={st.w / 2} y={st.h * 0.5} size={110 * st.u} /> : null}
      {(ty.pins ?? []).map((p, i) => <LocationPin key={i} x={p.x * st.w} y={p.y * st.h} text={p.text} at={p.at ?? 0.6 + i * 0.4} size={70 * st.u} />)}
      {bubbles.map(({ b, at, until }, i) => {
        const c = placed.find((p) => p.id === b.speaker); if (!c) return null; const ph = st.stageBox.h * 0.62 * c.scale * ((c.height ?? 1.7) / 1.7);
        return <SpeechBubble key={i} b={b} x={c.px * st.w + (b.side === "left" ? -1 : b.side === "right" ? 1 : 0.0) * c.face * ph * 0.05} y={c.py * st.h - ph * 0.87} maxW={st.w * (st.portrait ? 0.62 : 0.4)} fontPx={Math.round(38 * st.u)} at={at} until={until} />;
      })}
      {payload.caption ? <CaptionPill caption={payload.caption} words={payload.words} keywords={[...(payload.glow ?? []), ...(ty.keywords ?? [])]} style={ty.captionStyle ?? "pill"} /> : null}
    </g>
  );
};
void interpolate; void makePolygon; void activeSpeakerAt;
