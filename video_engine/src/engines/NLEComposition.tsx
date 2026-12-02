import React from "react";
import { interpolate } from "remotion";
import type { CompositionSpec } from "../types";

export const NLELayer: React.FC<{ spec: CompositionSpec; frame: number; children: React.ReactNode }> = ({ spec, frame, children }) => {
  const opacity = spec.transition === "fade" ? interpolate(frame, [0, 15], [0, 1], { extrapolateRight: "clamp" }) : 1;
  const translate = spec.transition === "slide" ? interpolate(frame, [0, 20], [60, 0], { extrapolateRight: "clamp" }) : 0;
  const clip = spec.transition === "wipe" ? `inset(0 ${Math.max(0, 100 - frame * 5)}% 0 0)` : undefined;

  return (
    <div style={{ position: "absolute", inset: 0, opacity, transform: `translateX(${translate}px)`, clipPath: clip, overflow: "hidden" }}>
      {children}
      {spec.pip ? (
        <div style={{ position: "absolute", right: 40, top: 240, width: 300, height: 220, border: "4px solid #00e5ff", borderRadius: 18, overflow: "hidden", background: "#000" }}>
          <div style={{ width: "100%", height: "100%", background: "linear-gradient(135deg,#1e88e5,#66bb6a)" }} />
        </div>
      ) : null}
      {spec.split_screen ? (
        <div style={{ position: "absolute", inset: 0, display: "flex" }}>
          <div style={{ flex: 1, borderRight: "6px solid #00e5ff", background: "rgba(255,255,255,0.04)" }} />
          <div style={{ flex: 1, background: "rgba(0,0,0,0.08)" }} />
        </div>
      ) : null}
      {spec.flashback ? (
        <div style={{ position: "absolute", inset: 0, background: "rgba(255,235,59,0.08)", mixBlendMode: "overlay" }} />
      ) : null}
    </div>
  );
};
