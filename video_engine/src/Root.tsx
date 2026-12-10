import React from "react";
import { Composition } from "remotion";
import { DIMS, FPS, type SceneProps } from "./types";
import { DEFAULT_PAYLOAD, SceneComposition } from "./SceneComposition";
import { LibScene, type LibProps } from "./lib/LibScene";
import { CodeScene, type CodeProps } from "./lib/CodeScene";

const defaults: SceneProps = { payload: DEFAULT_PAYLOAD, audioFile: null, fontFile: null };

/** One dynamic composition: size and length come from the payload (9:16, 16:9 or 1:1 at 30 fps), so any aspect renders without code changes. */
export const RemotionRoot: React.FC = () => (
  <>
    <Composition
      id="Scene" component={SceneComposition} width={1080} height={1920} fps={FPS} durationInFrames={60} defaultProps={defaults}
      calculateMetadata={({ props }) => {
        const d = DIMS[props.payload.aspect] ?? DIMS["9:16"];
        return { durationInFrames: Math.max(2, Math.round(props.payload.durationSec * FPS)), width: d.w, height: d.h, fps: FPS };
      }}
    />
    <Composition
      id="LibScene" component={LibScene} width={1080} height={1920} fps={30} durationInFrames={60}
      defaultProps={{ program: { mode: "storybook", w: 1080, h: 1920, durationSec: 2, palette: { bg_top: "#f6e7c8", bg_bottom: "#e9c98f", accent: "#d2691e", accent2: "#3f7d4e", ink: "#3a2a1a", light: "#fff6e0" }, background: { kind: "rural_day" }, camera: { move: "push_in", zoom: 1.1 }, layers: [], bubbles: [], subs: [], env: [], speakers: [], filters: { paper: true, warm: true }, fontFile: null } } as LibProps}
      calculateMetadata={({ props }) => ({ durationInFrames: Math.max(2, Math.round(props.program.durationSec * 30)), width: props.program.w, height: props.program.h, fps: 30 })}
    />
    <Composition
      id="CodeScene" component={CodeScene} width={1080} height={1920} fps={30} durationInFrames={60}
      defaultProps={{ program: { mode: "storybook", w: 1080, h: 1920, durationSec: 2, palette: { bg_top: "#f6e7c8", bg_bottom: "#e9c98f", accent: "#d2691e", accent2: "#3f7d4e", ink: "#3a2a1a", light: "#fff6e0" }, bg: [], props: [], actors: [], cards: [], chart: null, title: null, camera: { keys: [], shake: 0 }, fx: { particles: "none", intensity: 0, vignette: 0, light: "none", grain: 0 }, bubbles: [], subs: [], env: [], speakers: [], filters: { paper: false, warm: false }, fontFile: null } } as CodeProps}
      calculateMetadata={({ props }) => ({ durationInFrames: Math.max(2, Math.round(props.program.durationSec * 30)), width: props.program.w, height: props.program.h, fps: 30 })}
    />
  </>
);
