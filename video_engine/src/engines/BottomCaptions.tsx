import React from "react";
// Local word type (the shared engine type is WordTiming with `text`; this component reads `word`).
export interface WordTimestamp { start: number; end: number; word: string }

const GROUP = 5;

export const BottomCaptions: React.FC<{ words: WordTimestamp[]; currentTime: number; width: number; topY: number; bottomY: number }> = ({ words, currentTime, width, topY, bottomY }) => {
  if (!words.length) return null;
  const activeIdx = words.findIndex((w) => currentTime >= w.start && currentTime <= w.end);
  const idx = activeIdx >= 0 ? activeIdx : words.findIndex((w) => currentTime < w.start);
  const anchor = idx >= 0 ? idx : words.length - 1;
  const groupStart = Math.floor(anchor / GROUP) * GROUP;
  const group = words.slice(groupStart, groupStart + GROUP);
  const pillHeight = bottomY - topY;
  return (
    <div style={{ position: "absolute", left: "6%", right: "6%", top: topY, height: pillHeight, background: "rgba(0,0,0,0.78)", borderRadius: 999, display: "flex", alignItems: "center", justifyContent: "center", padding: "0 32px", boxSizing: "border-box", boxShadow: "0 10px 32px rgba(0,0,0,0.35)" }}>
      <div style={{ fontSize: Math.min(52, Math.max(28, width / 22)), color: "#fff", fontWeight: 700, textAlign: "center", lineHeight: 1.4 }}>
        {group.map((w, i) => {
          const absolute = groupStart + i;
          const isActive = absolute === anchor;
          const isKeyword = w.word.startsWith("*") || w.word.startsWith("^");
          const clean = w.word.replace(/[\*\^]/g, "");
          const color = isActive ? "#FFEB3B" : isKeyword ? "#00E5FF" : "#FFFFFF";
          return <span key={absolute} style={{ color, marginRight: 10, textShadow: isKeyword ? "0 0 16px rgba(0,229,255,0.9)" : undefined }}>{clean}</span>;
        })}
      </div>
    </div>
  );
};
