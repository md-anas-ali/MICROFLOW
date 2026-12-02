import React from "react";
import { Composition } from "remotion";
import { SceneComposition } from "./SceneComposition";
import type { ScenePayload } from "./types";

const FORMATS = [
  { id: "Scene-9x16", width: 1080, height: 1920 },
  { id: "Scene-16x9", width: 1920, height: 1080 },
  { id: "Scene-1x1", width: 1080, height: 1080 },
] as const;

const defaultPayload: ScenePayload = {
  scene_id: "default",
  aspect: "9:16",
  duration_frames: 300,
  fps: 30,
  style: "2d_story",
  environment: { type: "village", time_of_day: "day", season: "summer", weather: "clear", palette: ["#FFE0B2", "#4DB6AC", "#FFF8E1"] },
  characters: [{ id: "hero", name: "রাফি", role: "hero", outfit: "panjabi", height: 1, skin_tone: "#C68642", hair: "#1A1A1A" }],
  camera: { shots: [{ frame: 0, type: "wide" }], dof: 0.2, parallax: 0.3, lens: "50mm", grade: "warm_peach" },
  physics: { enabled: false, bodies: [], cloth: false, rope: false, particles: "none", fluid: false },
  typography: { font: "NotoSansBengali-Bold", headline: "", subheadline: "", keyword: "", caption_style: "pill" },
  edu_graphics: { type: "none", data: null },
  composition: { transition: "fade", pip: false, split_screen: false, flashback: false },
  audio_sync: { beat_bpm: 90, reverb: "none", sfx: [], loudness_lufs: -14 },
  pacing: { suspense: 0.5, tension_curve: "rise" },
  dialogue: [],
  captions: [],
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      {FORMATS.map((f) => (
        <Composition
          key={f.id}
          id={f.id}
          component={SceneComposition}
          durationInFrames={defaultPayload.duration_frames}
          fps={defaultPayload.fps}
          width={f.width}
          height={f.height}
          defaultProps={{ payload: defaultPayload }}
          calculateMetadata={({ props }) => {
            const p = props.payload as ScenePayload;
            return { durationInFrames: p.duration_frames, fps: p.fps };
          }}
        />
      ))}
    </>
  );
};
