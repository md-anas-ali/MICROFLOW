import React from "react";
import { Composition } from "remotion";
import { SceneComposition } from "./SceneComposition";
import type { ScenePayload } from "./types/studio";

const fallback: ScenePayload = {
  idx: 1, total: 1, aspectRatio: "9:16", quality: "production", style: "2d_story", durationSec: 10,
  characters: [{ character_id: "hero", role: "hero", outfit: "panjabi", x: 0.5, y: 0.65, scale: 1, facing: "right", expression: "neutral", speaking: false, gesture: "idle" }],
  environment: { env: "village", time_of_day: "day", weather: "clear" },
  camera: { move: "hold", amount: 0, dof: 0.2, grade: "warm_peach" },
  physics_vfx: { particles: "none" },
  composition: { transition: "fade", layout_mode: "full" },
  audio_sync: { reverb_preset: "none", loudness_lufs: -14, beat_bpm: 90 },
  pacing: { tension: 0.3, beat_sync: false },
  dialogue_bubbles: [],
};

const sizes: Record<string, { width: number; height: number }> = { "9:16": { width: 1080, height: 1920 }, "16:9": { width: 1920, height: 1080 }, "1:1": { width: 1080, height: 1080 } };

export const RemotionRoot: React.FC = () => (
  <>
    <Composition id="Scene-9x16" component={SceneComposition} durationInFrames={300} fps={30} width={sizes["9:16"].width} height={sizes["9:16"].height} defaultProps={{ payload: fallback }}
      calculateMetadata={({ props }) => { const p = (props.payload as ScenePayload) || fallback; const s = sizes[p.aspectRatio || "9:16"]; return { durationInFrames: Math.max(30, Math.round((p.durationSec || 10) * 30)), fps: 30, width: s.width, height: s.height }; }} />
    <Composition id="Scene-16x9" component={SceneComposition} durationInFrames={300} fps={30} width={sizes["16:9"].width} height={sizes["16:9"].height} defaultProps={{ payload: { ...fallback, aspectRatio: "16:9" } }}
      calculateMetadata={({ props }) => { const p = (props.payload as ScenePayload) || fallback; const s = sizes[p.aspectRatio || "16:9"]; return { durationInFrames: Math.max(30, Math.round((p.durationSec || 10) * 30)), fps: 30, width: s.width, height: s.height }; }} />
    <Composition id="Scene-1x1" component={SceneComposition} durationInFrames={300} fps={30} width={sizes["1:1"].width} height={sizes["1:1"].height} defaultProps={{ payload: { ...fallback, aspectRatio: "1:1" } }}
      calculateMetadata={({ props }) => { const p = (props.payload as ScenePayload) || fallback; const s = sizes[p.aspectRatio || "1:1"]; return { durationInFrames: Math.max(30, Math.round((p.durationSec || 10) * 30)), fps: 30, width: s.width, height: s.height }; }} />
  </>
);
