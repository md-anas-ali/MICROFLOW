// Directional comic speech bubble with auto-fit text, pop-in animation and word-synced reveal.
import React from "react";
import { spring, useCurrentFrame } from "remotion";
import type { BubbleSpec } from "../types";
import { FPS } from "../types";
import { clamp, useScene, useStage } from "../util";
import { measureWrap } from "../engines/TypographyEngine";

export interface BubbleProps { b: BubbleSpec; x: number; y: number; maxW: number; fontPx: number; at: number; until: number }
/** (x,y) = tip of the tail (the speaker's mouth). The balloon is placed on the `side` the director chose. */
export const SpeechBubble: React.FC<BubbleProps> = ({ b, x, y, maxW, fontPx, at, until }) => {
  const f = useCurrentFrame(); const { fontFamily } = useScene(); const st = useStage();
  const t = f / FPS; if (t < at || t > until) return null;
  const pop = spring({ frame: f - at * FPS, fps: FPS, config: { damping: 11, stiffness: 160 } });
  const out = clamp((until - t) / 0.18);
  const lines = measureWrap(b.text, fontFamily, fontPx, maxW - fontPx * 1.6, "700");
  const lh = fontPx * 1.32, tw = Math.min(maxW, Math.max(...lines.map((l) => l.w), fontPx * 2) + fontPx * 1.6), th = lines.length * lh + fontPx * 1.0;
  const gap = fontPx * 1.3;
  let bx = x - tw / 2, by = y - th - gap;
  if (b.side === "down") by = y + gap; if (b.side === "left") { bx = x - tw - gap; by = y - th / 2; } if (b.side === "right") { bx = x + gap; by = y - th / 2; }
  bx = clamp(bx, st.w * 0.03, st.w * 0.97 - tw); by = clamp(by, st.h * 0.04, st.h * 0.95 - th);
  const cx = bx + tw / 2, cy = by + th / 2;
  // tail base on the balloon edge nearest the tip
  const dx = x - cx, dy = y - cy; const horizontal = Math.abs(dx) / tw > Math.abs(dy) / th;
  const base = horizontal ? { x: dx > 0 ? bx + tw : bx, y: clamp(y, by + th * 0.25, by + th * 0.75) } : { x: clamp(x, bx + tw * 0.25, bx + tw * 0.75), y: dy > 0 ? by + th : by };
  const w1 = horizontal ? { x: 0, y: -fontPx * 0.55 } : { x: -fontPx * 0.7, y: 0 }, w2 = horizontal ? { x: 0, y: fontPx * 0.55 } : { x: fontPx * 0.7, y: 0 };
  const fill = b.tone === "think" ? "#f1f5f9" : b.tone === "shout" ? "#fef08a" : "#ffffff";
  const spiky = b.tone === "shout";
  const rx = b.tone === "think" ? th / 2 : fontPx * 0.9;
  const typed = Math.ceil(((t - at) / Math.max(0.3, Math.min(1.6, (until - at) * 0.6))) * Array.from(b.text).length);
  let remaining = Math.max(0, typed);
  return (
    <g transform={`translate(${cx},${cy}) scale(${clamp(pop, 0, 1.15) * (0.6 + 0.4 * out)}) translate(${-cx},${-cy})`} opacity={out} style={{ filter: "drop-shadow(0 6px 10px rgba(0,0,0,0.35))" }}>
      {b.tone === "think" ? <g>{[0.25, 0.5, 0.78].map((k, i) => <circle key={i} cx={base.x + (x - base.x) * k} cy={base.y + (y - base.y) * k} r={fontPx * (0.32 - i * 0.07)} fill={fill} stroke="#0f172a" strokeWidth={3} />)}</g>
        : <polygon points={`${base.x + w1.x},${base.y + w1.y} ${x},${y} ${base.x + w2.x},${base.y + w2.y}`} fill={fill} stroke="#0f172a" strokeWidth={4} strokeLinejoin="round" />}
      {spiky ? <polygon points={Array.from({ length: 24 }, (_, i) => { const a = (i / 24) * Math.PI * 2, r = i % 2 ? 1 : 1.12; return `${cx + Math.cos(a) * tw * 0.5 * r},${cy + Math.sin(a) * th * 0.56 * r}`; }).join(" ")} fill={fill} stroke="#0f172a" strokeWidth={4} strokeLinejoin="round" />
        : <rect x={bx} y={by} width={tw} height={th} rx={rx} fill={fill} stroke="#0f172a" strokeWidth={4} strokeDasharray={b.tone === "whisper" ? "10 8" : undefined} />}
      <rect x={base.x - (horizontal ? 3 : fontPx * 0.62)} y={base.y - (horizontal ? fontPx * 0.5 : 3)} width={horizontal ? 6 : fontPx * 1.24} height={horizontal ? fontPx * 1.0 : 6} fill={fill} />
      <text textAnchor="middle" fontFamily={`"${fontFamily}", "Noto Sans Bengali", sans-serif`} fontWeight={b.tone === "whisper" ? 500 : 700} fontSize={fontPx * (b.tone === "whisper" ? 0.88 : b.tone === "shout" ? 1.08 : 1)} fill="#0f172a">
        {lines.map((l, i) => { const chars = Array.from(l.text); const take = Math.min(chars.length, remaining); remaining -= take; return <tspan key={i} x={cx} y={by + fontPx * 0.5 + lh * (i + 0.72)}>{chars.slice(0, take).join("")}</tspan>; })}
      </text>
    </g>
  );
};
