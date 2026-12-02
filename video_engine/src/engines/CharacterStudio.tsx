import React from "react";
import type { CharacterSpec, DialogueBubbleSpec, WordTimestamp } from "../types/studio";

const OUTFIT_COLORS: Record<string, string> = { panjabi: "#fdd835", saree: "#e91e63", shirt: "#42a5f5", jacket: "#5c6bc0", jersey: "#ef5350", uniform: "#8d6e63" };

function skinFor(id: string) {
  const h = id.split("").reduce((a, c) => a + c.charCodeAt(0), 0);
  return ["#C68642", "#B07555", "#8D5524", "#E0AC69", "#C68642", "#F1C27D"][h % 6];
}

function visemeFor(ch: string) {
  if (/[অআা]/.test(ch)) return { openY: 0.9, widthX: 0.7 };
  if (/[ইঈএৈিীে]/.test(ch)) return { openY: 0.35, widthX: 1.0 };
  if (/[উঊওঔুূো]/.test(ch)) return { openY: 0.65, widthX: 0.45 };
  if (/[পফবভম]/.test(ch)) return { openY: 0.0, widthX: 0.6 };
  return { openY: 0.45, widthX: 0.75 };
}

function activeWord(frame: number, fps: number, words: WordTimestamp[]): WordTimestamp | null {
  const t = frame / fps;
  for (const w of words) if (t >= w.start && t <= w.end) return w;
  return null;
}

export const CharacterLayer: React.FC<{ characters: CharacterSpec[]; dialogue: DialogueBubbleSpec[]; words: WordTimestamp[]; frame: number; fps: number; width: number; height: number }> = ({ characters, dialogue, words, frame, fps, width, height }) => {
  const activeSpeaker = dialogue.find((d) => {
    if (typeof d.start_frame === "number" && typeof d.end_frame === "number") return frame >= d.start_frame && frame <= d.end_frame;
    return true;
  })?.character_id || null;
  const word = activeWord(frame, fps, words);
  const viseme = word ? visemeFor(word.word[0] || "ক") : { openY: 0.12, widthX: 0.8 };
  return (
    <svg width={width} height={height} viewBox={"0 0 " + width + " " + height} style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
      {characters.map((c, i) => {
        const cx = (c.x ?? 0.5) * width, cy = (c.y ?? 0.65) * height, scale = c.scale ?? 1;
        const skin = c.skin_tone || skinFor(c.character_id);
        const outfit = OUTFIT_COLORS[c.outfit || "panjabi"] || "#90a4ae";
        const isSpeaking = activeSpeaker === c.character_id;
        const blink = (frame % 95) < 4 ? 0.1 : 1;
        const bodyH = 260 * scale, headR = 58 * scale;
        return (
          <g key={c.character_id + i}>
            <rect x={cx - 55 * scale} y={cy} width={110 * scale} height={bodyH} rx={24 * scale} fill={outfit} />
            <circle cx={cx} cy={cy - 60 * scale} r={headR} fill={skin} />
            <path d={"M " + (cx - 58 * scale) + " " + (cy - 70 * scale) + " Q " + cx + " " + (cy - 140 * scale) + " " + (cx + 58 * scale) + " " + (cy - 70 * scale)} fill="#1a1a1a" />
            <ellipse cx={cx - 20 * scale} cy={cy - 68 * scale} rx={7 * scale} ry={7 * scale * blink} fill="#1a1a1a" />
            <ellipse cx={cx + 20 * scale} cy={cy - 68 * scale} rx={7 * scale} ry={7 * scale * blink} fill="#1a1a1a" />
            <ellipse cx={cx} cy={cy - 30 * scale} rx={16 * scale * viseme.widthX} ry={(4 + (isSpeaking ? viseme.openY : 0.12) * 14) * scale} fill="#5d4037" />
            <text x={cx} y={cy + bodyH + 30} textAnchor="middle" fontSize={26 * scale} fill="#ffffff">{c.character_id}</text>
            {isSpeaking ? <circle cx={cx} cy={cy - 150 * scale} r={8} fill="#00e5ff"><animate attributeName="r" values="6;14;6" dur="1s" repeatCount="indefinite" /></circle> : null}
          </g>
        );
      })}
    </svg>
  );
};
