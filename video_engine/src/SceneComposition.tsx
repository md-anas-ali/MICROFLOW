import React from "react";
import { AbsoluteFill, Audio, staticFile, useVideoConfig, useCurrentFrame } from "remotion";
import type { ScenePayload } from "./types/studio";
import { WorldEnvironment } from "./engines/WorldEnvironment";
import { EduDocLayer } from "./engines/EduDocGraphics";
import { PhysicsLayer } from "./engines/PhysicsSimulation";
import { CharacterLayer } from "./engines/CharacterStudio";
import { CameraLayer } from "./engines/CameraAndOptics";
import { TypographyLayer } from "./engines/TypographyEngine";
import { NLELayer } from "./engines/NLEComposition";
import { planSceneLayout } from "./director/ProductionDirector";

export const SceneComposition: React.FC<{ payload: ScenePayload }> = ({ payload }) => {
  const { fps, width, height, durationInFrames } = useVideoConfig();
  const frame = useCurrentFrame();
  const layout = React.useMemo(() => planSceneLayout({ width, height, payload }), [width, height, payload]);
  const voiceSrc = payload.audioPath ? staticFile(payload.audioPath) : null;
  const sfxSrc = payload.sfxPath ? staticFile(payload.sfxPath) : null;
  return (
    <AbsoluteFill style={{ backgroundColor: "#0b1020", overflow: "hidden" }}>
      <NLELayer spec={payload.composition} frame={frame} durationInFrames={durationInFrames}>
        <CameraLayer spec={payload.camera} frame={frame} width={width} height={height}>
          <WorldEnvironment spec={payload.environment} frame={frame} width={width} height={height} />
          <EduDocLayer spec={payload.edu_graphics} frame={frame} width={width} height={height} layout={layout} />
          <PhysicsLayer spec={payload.physics_vfx} frame={frame} fps={fps} width={width} height={height} />
          <CharacterLayer characters={payload.characters || []} dialogue={payload.dialogue_bubbles || []} words={payload.words || []} frame={frame} fps={fps} width={width} height={height} />
          <TypographyLayer spec={payload.typography} words={payload.words || []} dialogue={payload.dialogue_bubbles || []} frame={frame} fps={fps} width={width} height={height} layout={layout} />
        </CameraLayer>
      </NLELayer>
      {voiceSrc ? <Audio src={voiceSrc} /> : null}
      {sfxSrc ? <Audio src={sfxSrc} /> : null}
    </AbsoluteFill>
  );
};
