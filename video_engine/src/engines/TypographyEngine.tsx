import React from "react";
import { interpolate } from "remotion";
import type { CaptionLine, DialogueLine, TypographySpec } from "../types";
import { SpeechBubble } from "./SpeechBubble";

export const TypographyLayer: React.FC<{
  spec: TypographySpec;
  captions: CaptionLine[];
  dialogue: DialogueLine[];
  frame: number;
  fps: number;
  keywords: string[];
  activeSpeaker: string | null;
}> = ({ spec, captions, dialogue, frame, fps, keywords, activeSpeaker }) => {
  const visibleCaption = captions.find((c) => frame >= c.start_frame && frame <= c.end_frame);
  const visibleDialogue = dialogue.find((d) => frame >= d.start_frame && frame <= d.end_frame);

  return (
    <div style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
      {/* Headline */}
      {spec.headline ? (
        <AnimatedText
          text={spec.headline}
          startFrame={0}
          endFrame={Math.min(90, fps * 3)}
          frame={frame}
          style={{ top: 120, left: 0, right: 0, textAlign: "center", fontSize: 72, fontWeight: 800, color: "#ffffff", textShadow: "0 4px 18px rgba(0,0,0,0.55)" }}
        />
      ) : null}

      {/* Dialogue speech bubble */}
      {visibleDialogue ? (
        <SpeechBubble
          text={visibleDialogue.text}
          speaker={visibleDialogue.character_id}
          x={activeSpeaker ? 540 : 540}
          y={900}
          frame={frame}
          startFrame={visibleDialogue.start_frame}
          endFrame={visibleDialogue.end_frame}
          emotion={visibleDialogue.emotion}
        />
      ) : null}

      {/* Bottom caption pill */}
      {visibleCaption ? (
        <CaptionPill
          text={visibleCaption.text}
          keyword={visibleCaption.keyword}
          frame={frame}
          startFrame={visibleCaption.start_frame}
          endFrame={visibleCaption.end_frame}
        />
      ) : null}
    </div>
  );
};

const AnimatedText: React.FC<{ text: string; startFrame: number; endFrame: number; frame: number; style: React.CSSProperties }> = ({
  text,
  startFrame,
  endFrame,
  frame,
  style,
}) => {
  const chars = text.split("");
  const progress = interpolate(frame, [startFrame, endFrame], [0, 1], { extrapolateRight: "clamp" });
  const visible = Math.floor(chars.length * progress);
  return (
    <div style={{ position: "absolute", ...style }}>
      {chars.slice(0, visible).join("")}
    </div>
  );
};

const CaptionPill: React.FC<{ text: string; keyword?: string; frame: number; startFrame: number; endFrame: number }> = ({
  text,
  keyword,
  frame,
  startFrame,
  endFrame,
}) => {
  const words = text.split(" ");
  const progress = interpolate(frame, [startFrame, endFrame], [0, 1], { extrapolateRight: "clamp" });
  const idx = Math.min(words.length - 1, Math.floor(progress * words.length));
  return (
    <div
      style={{
        position: "absolute",
        left: 60,
        right: 60,
        bottom: 260,
        background: "rgba(0,0,0,0.78)",
        borderRadius: 999,
        padding: "26px 40px",
        textAlign: "center",
        color: "#ffffff",
        fontSize: 46,
        fontWeight: 700,
        lineHeight: 1.5,
        boxShadow: "0 10px 40px rgba(0,0,0,0.35)",
      }}
    >
      {words.map((w, i) => {
        const isKey = keyword && w.replace(/[।,.!?]/g, "") === keyword;
        return (
          <span
            key={i}
            style={{
              color: isKey ? "#00e5ff" : i === idx ? "#ffeb3b" : "#ffffff",
              textShadow: isKey ? "0 0 18px rgba(0,229,255,0.9)" : undefined,
              marginRight: 10,
            }}
          >
            {w}
          </span>
        );
      })}
    </div>
  );
};
