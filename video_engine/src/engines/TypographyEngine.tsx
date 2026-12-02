import React from "react";
import type { DialogueBubbleSpec, TypographySpec, WordTimestamp } from "../types/studio";
import type { SceneLayout } from "../director/ProductionDirector";
import { SpeechBubble } from "./SpeechBubble";
import { BottomCaptions } from "./BottomCaptions";
import { LocationPin } from "./LocationPin";

export const TypographyLayer: React.FC<{ spec?: TypographySpec; words: WordTimestamp[]; dialogue: DialogueBubbleSpec[]; frame: number; fps: number; width: number; height: number; layout: SceneLayout }> = ({ spec, words, dialogue, frame, fps, width, height, layout }) => {
  const t = frame / fps;
  const visibleDialogue = dialogue.find((d) => {
    if (typeof d.start_frame === "number" && typeof d.end_frame === "number") return frame >= d.start_frame && frame <= d.end_frame;
    return true;
  });
  return (
    <div style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
      {spec?.location_pin ? <LocationPin text={spec.location_pin.text} x={spec.location_pin.x * width} y={spec.location_pin.y * height} frame={frame} /> : null}
      {visibleDialogue ? <SpeechBubble text={visibleDialogue.text} speaker={visibleDialogue.character_id} x={width / 2} y={layout.stageMid - 80} frame={frame} startFrame={visibleDialogue.start_frame ?? 0} endFrame={visibleDialogue.end_frame ?? 300} emotion={visibleDialogue.emotion || "neutral"} /> : null}
      <BottomCaptions words={words} currentTime={t} width={width} topY={layout.captionsTop} bottomY={layout.captionsBottom} />
      {spec?.badge_text ? <div style={{ position: "absolute", left: layout.safeLeft, top: layout.cardsTop, background: "rgba(0,0,0,0.7)", color: "#fff", padding: "12px 20px", borderRadius: 12, fontSize: 32, fontWeight: 700 }}>{spec.badge_text}</div> : null}
      {spec?.text_3d ? <div style={{ position: "absolute", left: 0, right: 0, top: layout.stageMid * 0.5, textAlign: "center", fontSize: 72, fontWeight: 800, color: "#fff", textShadow: "3px 3px 0 rgba(0,229,255,0.85), 6px 6px 0 rgba(0,0,0,0.45)" }}>{spec.text_3d}</div> : null}
    </div>
  );
};
