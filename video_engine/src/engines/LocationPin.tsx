import React from "react";
import { interpolate } from "remotion";

export const LocationPin: React.FC<{ text: string; x: number; y: number; frame: number }> = ({ text, x, y, frame }) => {
  const drop = interpolate(frame, [0, 15], [-60, 0], { extrapolateRight: "clamp" });
  return (
    <div style={{ position: "absolute", left: x - 130, top: y - 80 + drop, width: 260, textAlign: "center" }}>
      <div style={{ fontSize: 56 }}>📍</div>
      <div style={{ marginTop: 4, background: "rgba(0,0,0,0.75)", color: "#fff", padding: "8px 16px", borderRadius: 12, fontSize: 26, fontWeight: 700, display: "inline-block" }}>{text}</div>
    </div>
  );
};
