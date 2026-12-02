import React from "react";
import { interpolate } from "remotion";
import type { CameraSpec } from "../types/studio";

const GRADE_LUT: Record<string, string> = {
  warm_peach: "saturate(1.06) contrast(1.03) brightness(1.01)",
  teal_calm: "saturate(1.05) contrast(1.03) hue-rotate(-6deg)",
  indigo_modern: "saturate(1.05) contrast(1.04) hue-rotate(4deg)",
  sunny_yellow: "saturate(1.04) contrast(1.03) brightness(1.02)",
  forest_green: "saturate(1.05) contrast(1.03) hue-rotate(6deg)",
  rose_pop: "saturate(1.06) contrast(1.04) hue-rotate(-10deg)",
};

export const CameraLayer: React.FC<{ spec?: CameraSpec; frame: number; width: number; height: number; children: React.ReactNode }> = ({ spec, frame, width, height, children }) => {
  const move = spec?.move || "hold";
  const amt = spec?.amount ?? 1;
  const zoomIn = interpolate(frame, [0, 300], [1, 1 + 0.15 * amt], { extrapolateRight: "clamp" });
  const zoomOut = interpolate(frame, [0, 300], [1 + 0.15 * amt, 1], { extrapolateRight: "clamp" });
  const panX = Math.sin(frame / 40) * 40 * amt;
  const panY = Math.sin(frame / 55) * 24 * amt;
  const shake = move === "shake" ? Math.sin(frame * 2.7) * 3 : 0;
  const scale = move === "zoom_in" ? zoomIn : move === "zoom_out" ? zoomOut : 1;
  const tx = ["pan_left", "pan_right", "dolly_track", "tracking"].includes(move) ? panX : 0;
  const ty = ["pan_up", "pan_down"].includes(move) ? panY : 0;
  const gradeFilter = GRADE_LUT[spec?.grade || "warm_peach"] || "";
  return (
    <div style={{ position: "absolute", inset: 0, overflow: "hidden", filter: gradeFilter, transform: "scale(" + scale + ") translate(" + (tx + shake) + "px, " + ty + "px)", transformOrigin: "center center" }}>
      {children}
      <div style={{ position: "absolute", inset: 0, background: "radial-gradient(circle at 50% 40%, transparent 55%, rgba(0,0,0,0.16))", pointerEvents: "none" }} />
    </div>
  );
};
