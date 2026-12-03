import React from "react";
import { Composition } from "remotion";
import { DIMS, FPS, type SceneProps } from "./types";
import { DEFAULT_PAYLOAD, SceneComposition } from "./SceneComposition";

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
  </>
);
