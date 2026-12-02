import React from "react";
import { interpolate } from "remotion";
import type { CharacterSpec, DialogueLine } from "../types";

export const CharacterLayer: React.FC<{
  characters: CharacterSpec[];
  dialogue: DialogueLine[];
  frame: number;
  fps: number;
  activeSpeaker: string | null;
  viseme: number;
}> = ({ characters, dialogue, frame, fps, activeSpeaker, viseme }) => {
  return (
    <svg width="100%" height="100%" viewBox="0 0 1080 1920" style={{ position: "absolute", inset: 0 }}>
      {characters.map((c, i) => {
        const x = 300 + i * 380;
        const y = 1180;
        const isSpeaking = activeSpeaker === c.id;
        const mouthOpen = isSpeaking ? viseme : 0.12;
        const blink = Math.sin(frame / (fps * 3) + i) > 0.95 ? 0.1 : 1;
        return (
          <g key={c.id}>
            {/* Body */}
            <rect x={x - 55} y={y} width={110} height={260} rx={24} fill={outfitColor(c.outfit)} />
            {/* Head */}
            <circle cx={x} cy={y - 60} r={58} fill={c.skin_tone} />
            {/* Hair */}
            <path d={`M ${x - 58} ${y - 70} Q ${x} ${y - 140} ${x + 58} ${y - 70}`} fill={c.hair} />
            {/* Eyes */}
            <ellipse cx={x - 20} cy={y - 68} rx={7} ry={7 * blink} fill="#1a1a1a" />
            <ellipse cx={x + 20} cy={y - 68} rx={7} ry={7 * blink} fill="#1a1a1a" />
            {/* Mouth (viseme) */}
            <ellipse cx={x} cy={y - 30} rx={16} ry={4 + mouthOpen * 14} fill="#5d4037" />
            {/* Outfit label */}
            <text x={x} y={y + 290} textAnchor="middle" fontSize={26} fill="#ffffff">
              {c.name}
            </text>
            {isSpeaking ? <SpeechIndicator x={x} y={y - 150} /> : null}
          </g>
        );
      })}
    </svg>
  );
};

const SpeechIndicator: React.FC<{ x: number; y: number }> = ({ x, y }) => (
  <g>
    <circle cx={x} cy={y} r={6} fill="#00e5ff">
      <animate attributeName="r" values="6;14;6" dur="1s" repeatCount="indefinite" />
    </circle>
  </g>
);

function outfitColor(o: string) {
  switch (o) {
    case "panjabi": return "#fdd835";
    case "saree": return "#e91e63";
    case "shirt": return "#42a5f5";
    case "jacket": return "#5c6bc0";
    case "jersey": return "#ef5350";
    case "uniform": return "#8d6e63";
    default: return "#90a4ae";
  }
}
