import React from "react";
import { AbsoluteFill, Audio, Sequence, staticFile, useVideoConfig, useCurrentFrame } from "remotion";
import type { ScenePayload } from "./types";
import { KinematicsLayer } from "./engines/KinematicsAndMotion";
import { PhysicsLayer } from "./engines/PhysicsSimulation";
import { CharacterLayer } from "./engines/CharacterStudio";
import { WorldEnvironment } from "./engines/WorldEnvironment";
import { CameraLayer } from "./engines/CameraAndOptics";
import { TypographyLayer } from "./engines/TypographyEngine";
import { EduDocLayer } from "./engines/EduDocGraphics";
import { NLELayer } from "./engines/NLEComposition";
import { AudioMastering } from "./engines/AudioMasteringSync";
import { ProductionDirector } from "./director/ProductionDirector";

export const SceneComposition: React.FC<{ payload: ScenePayload; audioSrc?: string }> = ({ payload, audioSrc }) => {
  const { fps } = useVideoConfig();
  const frame = useCurrentFrame();
  const director = React.useMemo(() => new ProductionDirector(payload), [payload]);
  const cues = director.cuesForFrame(frame);

  return (
    <AbsoluteFill style={{ backgroundColor: "#0b1020", fontFamily: payload.typography.font }}>
      {/* 1. World & environment */}
      <WorldEnvironment spec={payload.environment} />

      {/* 2. Camera & optics wrapper */}
      <CameraLayer spec={payload.camera} frame={frame}>
        {/* 3. NLE composition (PiP, split-screen, masks, transitions) */}
        <NLELayer spec={payload.composition} frame={frame}>
          {/* 4. Physics */}
          <PhysicsLayer spec={payload.physics} frame={frame} fps={fps} />

          {/* 5. Characters + dialogue bubbles */}
          <CharacterLayer
            characters={payload.characters}
            dialogue={payload.dialogue}
            frame={frame}
            fps={fps}
            activeSpeaker={cues.activeSpeaker}
            viseme={cues.viseme}
          />

          {/* 6. Kinematics / motion graphics */}
          <KinematicsLayer payload={payload} frame={frame} fps={fps} />

          {/* 7. Educational graphics */}
          <EduDocLayer spec={payload.edu_graphics} frame={frame} />

          {/* 8. Typography & captions */}
          <TypographyLayer
            spec={payload.typography}
            captions={payload.captions}
            dialogue={payload.dialogue}
            frame={frame}
            fps={fps}
            keywords={cues.keywords}
            activeSpeaker={cues.activeSpeaker}
          />
        </NLELayer>
      </CameraLayer>

      {/* 9. Audio mastering */}
      {audioSrc ? <Audio src={staticFile(audioSrc)} /> : null}
      <AudioMastering spec={payload.audio_sync} frame={frame} fps={fps} />

      {/* 10. QA overlay (only in draft mode) */}
      {process.env.REMOTION_DRAFT === "1" ? <QAOverlay payload={payload} frame={frame} /> : null}
    </AbsoluteFill>
  );
};

const QAOverlay: React.FC<{ payload: ScenePayload; frame: number }> = ({ payload, frame }) => (
  <div style={{ position: "absolute", top: 8, left: 8, background: "rgba(0,0,0,0.6)", color: "#0f0", fontSize: 18, padding: 6, borderRadius: 6 }}>
    {payload.scene_id} · f{frame} · {payload.style} · {payload.aspect}
  </div>
);
