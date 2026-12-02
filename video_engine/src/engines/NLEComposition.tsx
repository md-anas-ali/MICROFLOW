import React from "react";
import { interpolate } from "remotion";
import type { CompositionSpec } from "../types/studio";

export const NLELayer: React.FC<{ spec?: CompositionSpec; frame: number; durationInFrames: number; children: React.ReactNode }> = ({ spec, frame, durationInFrames, children }) => {
  const tr = spec?.transition || "fade";
  const layout = spec?.layout_mode || "full";
  const opacity = tr === "fade" ? interpolate(frame, [0, 15], [0, 1], { extrapolateRight: "clamp" }) : 1;
  const slideX = tr === "slide" ? interpolate(frame, [0, 20], [80, 0], { extrapolateRight: "clamp" }) : 0;
  const wipeRight = tr === "wipe" ? interpolate(frame, [0, 20], [100, 0], { extrapolateRight: "clamp" }) : 0;
  const clipPath = wipeRight ? "inset(0 " + wipeRight + "% 0 0)" : undefined;
  const zoomScale = tr === "zoom" ? interpolate(frame, [0, 30], [1.25, 1], { extrapolateRight: "clamp" }) : 1;
  const whipX = tr === "whip_pan" ? interpolate(frame, [0, 12], [400, 0], { extrapolateRight: "clamp" }) : 0;
  return (
    <div style={{ position: "absolute", inset: 0, overflow: "hidden", opacity, transform: "translateX(" + (slideX + whipX) + "px) scale(" + zoomScale + ")", clipPath }}>
      {children}
      {layout === "pip" ? <div style={{ position: "absolute", right: "4%", top: "14%", width: "28%", aspectRatio: "16 / 9", border: "4px solid #00e5ff", borderRadius: 12, overflow: "hidden", background: "#000" }} /> : null}
      {layout === "split" ? <div style={{ position: "absolute", inset: 0, display: "flex", pointerEvents: "none" }}><div style={{ flex: 1, borderRight: "4px solid #00e5ff", background: "rgba(255,255,255,0.03)" }} /><div style={{ flex: 1 }} /></div> : null}
      {layout === "flashback" ? <div style={{ position: "absolute", inset: 0, background: "rgba(255,235,59,0.08)", mixBlendMode: "overlay", pointerEvents: "none" }} /> : null}
    </div>
  );
};
