import React from "react";
import { interpolate } from "remotion";
import type { CameraSpec } from "../types";

export const CameraLayer: React.FC<{ spec: CameraSpec; frame: number; children: React.ReactNode }> = ({ spec, frame, children }) => {
  const shot = spec.shots.find((s) => s.frame <= frame) || spec.shots[0] || { type: "wide" };
  const scale = shot.type === "close" ? 1.35 : shot.type === "extreme_close" ? 1.65 : shot.type === "medium" ? 1.12 : 1;
  const translateX = shot.type === "tracking" ? Math.sin(frame / 40) * 40 : 0;
  const translateY = shot.type === "dolly" ? interpolate(frame, [0, 300], [0, -30], { extrapolateRight: "clamp" }) : 0;
  const dofBlur = spec.dof > 0.4 ? 0 : 0; // DOF is approximated by a subtle overlay below

  return (
    <div
      style={{
        position: "absolute",
        inset: 0,
        transform: `scale(${scale}) translate(${translateX}px, ${translateY}px)`,
        filter: dofBlur ? `blur(${dofBlur}px)` : undefined,
        transition: "none",
        overflow: "hidden",
      }}
    >
      {children}
      {/* Parallax foreground layer */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          background: "radial-gradient(circle at 50% 40%, transparent 50%, rgba(0,0,0,0.18))",
          pointerEvents: "none",
        }}
      />
      {/* Film grain: 0 by default */}
      {process.env.MICROFLOW_FILM_GRAIN === "1" ? <Grain /> : null}
      {/* Chromatic aberration on intense shots */}
      {shot.type === "extreme_close" ? <ChromaticAberration /> : null}
    </div>
  );
};

const Grain: React.FC = () => (
  <div
    style={{
      position: "absolute",
      inset: 0,
      opacity: 0.06,
      backgroundImage: "url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==)",
      backgroundRepeat: "repeat",
      pointerEvents: "none",
    }}
  />
);

const ChromaticAberration: React.FC = () => (
  <div
    style={{
      position: "absolute",
      inset: 0,
      boxShadow: "inset 0 0 40px rgba(255,0,0,0.08), inset 0 0 40px rgba(0,0,255,0.08)",
      pointerEvents: "none",
    }}
  />
);
