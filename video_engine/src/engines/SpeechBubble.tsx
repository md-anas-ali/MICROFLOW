import React from "react";
import { interpolate } from "remotion";

const EMOTION_COLORS: Record<string, string> = { happy: "#66bb6a", sad: "#42a5f5", angry: "#ef5350", surprised: "#ffca28", thinking: "#ab47bc", neutral: "#ffca28" };

export const SpeechBubble: React.FC<{ text: string; speaker: string; x: number; y: number; frame: number; startFrame: number; endFrame: number; emotion: string }> = ({ text, speaker, x, y, frame, startFrame, endFrame, emotion }) => {
  const appear = interpolate(frame, [startFrame, startFrame + 8], [0, 1], { extrapolateRight: "clamp" });
  const disappear = interpolate(frame, [endFrame - 8, endFrame], [1, 0], { extrapolateLeft: "clamp" });
  const alpha = Math.min(appear, disappear);
  if (alpha <= 0) return null;
  const border = EMOTION_COLORS[emotion] || EMOTION_COLORS.neutral;
  return (
    <div style={{ position: "absolute", left: x - 300, top: y - 100, width: 600, opacity: alpha, transform: "translateY(" + (1 - appear) * 20 + "px) scale(" + (0.9 + appear * 0.1) + ")", background: "#ffffff", borderRadius: 28, padding: "26px 34px", color: "#1a237e", fontSize: 42, fontWeight: 700, lineHeight: 1.4, boxShadow: "0 16px 50px rgba(0,0,0,0.25)", border: "4px solid " + border }}>
      {text}
      <div style={{ position: "absolute", bottom: -22, left: 80, borderLeft: "22px solid transparent", borderRight: "22px solid transparent", borderTop: "22px solid #ffffff" }} />
    </div>
  );
};
