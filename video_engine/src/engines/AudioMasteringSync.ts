import { interpolate } from "remotion";
import type { AudioSyncSpec } from "../types";

export const AudioMastering: React.FC<{ spec: AudioSyncSpec; frame: number; fps: number }> = ({ spec, frame, fps }) => {
  // Visual metronome / beat-reactive indicator for QA and motion-graphics style
  const beat = (frame / fps) * (spec.beat_bpm / 60);
  const pulse = Math.abs(Math.sin(beat * Math.PI));
  return (
    <div
      style={{
        position: "absolute",
        right: 40,
        bottom: 40,
        width: 24,
        height: 24,
        borderRadius: "50%",
        background: "#00e5ff",
        opacity: 0.25 + pulse * 0.55,
        boxShadow: `0 0 ${12 + pulse * 24}px rgba(0,229,255,0.8)`,
        pointerEvents: "none",
      }}
    />
  );
};
