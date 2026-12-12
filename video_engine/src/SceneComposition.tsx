// The master scene composition: assembles the 8 visual modules (+ NLE, optics, typography, audio) for one scene, in any
// of the 3 aspect ratios and 8 production modes.
import React from "react";
import { AbsoluteFill, Audio, Img, OffthreadVideo, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { DIMS, FPS, type ScenePayload, type SceneProps } from "./types";
import { clamp, easeOut, SceneProvider, StageProvider, useScene, useStage, mix, shade } from "./util";
import { CameraRig, DepthLayer, LightBounce, MotionTrail, PostFX, Reflection } from "./engines/CameraAndOptics";
import { CharacterStage } from "./engines/CharacterStudio";
import { EduStage, WhiteboardPaper } from "./engines/EduDocGraphics";
import { NLETimeline } from "./engines/NLEComposition";
import { PhysicsStage } from "./engines/PhysicsSimulation";
import { FontLoader, TypographyLayer } from "./engines/TypographyEngine";
import { WorldEnvironment, WeatherLayer, atmosphere } from "./engines/WorldEnvironment";
import { AudioVisualizer, BeatParticles, useBeatPulse } from "./components/AudioReactive";
import { LottieOverlay } from "./components/LottieOverlay";

export const DEFAULT_PAYLOAD: ScenePayload = {
  idx: 0, durationSec: 2, aspect: "9:16", mode: "2d_story", background: "#101828", image: null, lines: [], caption: "", glow: [], fontFamily: "Noto Sans Bengali",
};

const Svg: React.FC<{ children: React.ReactNode; style?: React.CSSProperties }> = ({ children, style }) => {
  const st = useStage();
  return <svg width={st.w} height={st.h} viewBox={`0 0 ${st.w} ${st.h}`} style={{ position: "absolute", left: 0, top: 0, ...style }}>{children}</svg>;
};

/** Mode-specific backdrop. */
const Backdrop: React.FC = () => {
  const { payload } = useScene(); const st = useStage(); const f = useCurrentFrame(); const t = f / FPS; const m = payload.mode;
  if (payload.bgVideo && m !== "whiteboard" && m !== "map" && m !== "infographic") return (
    <>
      <OffthreadVideo src={staticFile(payload.bgVideo)} muted style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover", filter: "blur(2px) saturate(1.1)", transform: `scale(${1.04 + 0.03 * Math.sin(t * 0.4)})` }} />
      <AbsoluteFill style={{ background: "linear-gradient(180deg, rgba(8,12,24,0.55) 0%, rgba(8,12,24,0.35) 45%, rgba(8,12,24,0.6) 100%)" }} />
      {payload.env ? <Svg><WeatherLayer at={atmosphere(payload.env, 0.5)} /></Svg> : null}
    </>
  );
  if (payload.image && m !== "whiteboard" && m !== "map" && m !== "infographic") return (
    <>
      <Img src={staticFile(payload.image)} style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover" }} />
      {payload.env ? <Svg><WeatherLayer at={atmosphere(payload.env, 0.5)} /></Svg> : null}
    </>
  );
  if (m === "whiteboard") return <Svg><WhiteboardPaper /></Svg>;
  if (m === "infographic") return (<Svg><defs><linearGradient id="ig" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor={shade(payload.background, 0.08)} /><stop offset="1" stopColor={shade(payload.background, -0.25)} /></linearGradient></defs><rect width={st.w} height={st.h} fill="url(#ig)" />
    {Array.from({ length: 20 }, (_, i) => <line key={`v${i}`} x1={(i / 19) * st.w} x2={(i / 19) * st.w} y1={0} y2={st.h} stroke="rgba(148,163,184,0.09)" strokeWidth={2} />)}{Array.from({ length: 30 }, (_, i) => <line key={`h${i}`} y1={(i / 29) * st.h} y2={(i / 29) * st.h} x1={0} x2={st.w} stroke="rgba(148,163,184,0.09)" strokeWidth={2} />)}</Svg>);
  if (m === "motion_graphics") return (<Svg><rect width={st.w} height={st.h} fill={payload.background} />{Array.from({ length: 9 }, (_, i) => { const x = ((i * 0.13 + t * 0.03) % 1.2 - 0.1) * st.w, y = (0.1 + ((i * 0.37) % 0.9)) * st.h, r = st.w * (0.06 + (i % 4) * 0.035); return <circle key={i} cx={x} cy={y} r={r} fill={mix(payload.background, ["#38bdf8", "#f472b6", "#facc15", "#4ade80"][i % 4], 0.22)} />; })}</Svg>);
  if (payload.env) return <Svg><WorldEnvironment env={payload.env} /></Svg>;
  return (<Svg><defs><linearGradient id="bgd" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={shade(payload.background, 0.12)} /><stop offset="1" stopColor={shade(payload.background, -0.3)} /></linearGradient></defs><rect width={st.w} height={st.h} fill="url(#bgd)" /></Svg>);
};

const PhoneMock: React.FC<{ text: string }> = ({ text }) => {
  const st = useStage(); const f = useCurrentFrame(); const k = clamp(f / 12); const w = st.w * 0.3, h = w * 1.9, x = st.w * 0.64, y = st.stageBox.y + st.stageBox.h * 0.1;
  return (<g opacity={k} transform={`translate(0,${(1 - k) * 30})`}><rect x={x} y={y} width={w} height={h} rx={w * 0.14} fill="#0f172a" stroke="#cbd5e1" strokeWidth={6} /><rect x={x + w * 0.06} y={y + h * 0.05} width={w * 0.88} height={h * 0.9} rx={w * 0.09} fill="#1e293b" />
    <foreignObject x={x + w * 0.1} y={y + h * 0.2} width={w * 0.8} height={h * 0.6}><div style={{ color: "#e2e8f0", fontFamily: "'Noto Sans Bengali',sans-serif", fontWeight: 700, fontSize: w * 0.12, textAlign: "center", display: "flex", alignItems: "center", justifyContent: "center", height: "100%" }}>{text}</div></foreignObject></g>);
};

/** Everything that lives inside the camera (world, graphics, actors, physics). */
const WorldStack: React.FC = () => {
  const { payload } = useScene(); const st = useStage(); const pulse = useBeatPulse();
  const hasChars = (payload.characters?.length ?? 0) > 0; const cam = payload.camera;
  const floorY = st.stageBox.y + st.stageBox.h * 0.93;
  const chars = hasChars ? <Svg><CharacterStage /></Svg> : null;
  const wb = payload.mode === "whiteboard";
  return (
    <div style={{ position: "absolute", inset: 0, transform: `scale(${1 + pulse * 0.012})`, transformOrigin: "50% 50%" }}>
      <DepthLayer depth={0.05} name="backdrop"><Backdrop /></DepthLayer>
      {payload.edu || payload.map ? <DepthLayer depth={0.3} name="edu"><Svg style={wb ? { filter: "invert(1) hue-rotate(180deg)" } : undefined}><EduStage edu={payload.edu} map={payload.map} topic={payload.topic} /></Svg></DepthLayer> : null}
      {hasChars ? (
        <DepthLayer depth={0.6} name="characters">
          {cam?.reflections ? <Reflection floorY={floorY}><MotionTrail ghosts={cam.trail ?? 0}>{chars}</MotionTrail></Reflection> : <MotionTrail ghosts={cam?.trail ?? 0}>{chars}</MotionTrail>}
          {cam?.reflections ? <LightBounce points={(payload.characters ?? []).map((c) => ({ x: c.x, y: floorY / st.h, r: 0.12 }))} /> : null}
        </DepthLayer>
      ) : null}
      {payload.physics ? <DepthLayer depth={0.75} name="physics"><Svg><PhysicsStage spec={payload.physics} /></Svg></DepthLayer> : null}
      {payload.phoneText ? <DepthLayer depth={0.7} name="phone"><Svg><PhoneMock text={payload.phoneText} /></Svg></DepthLayer> : null}
      {payload.audioSync?.visualizer || (payload.audioSync?.beats?.length ?? 0) > 0 ? <DepthLayer depth={0.9} name="react"><Svg>{payload.audioSync?.visualizer ? <AudioVisualizer /> : null}<BeatParticles /></Svg></DepthLayer> : null}
    </div>
  );
};

const renderWorld = () => <PostFX><CameraRig><WorldStack /></CameraRig></PostFX>;

const Overlay: React.FC = () => {
  const { payload } = useScene(); const st = useStage(); const f = useCurrentFrame();
  const doc = payload.mode === "documentary"; const logo = payload.typography?.logo;
  return (
    <>
      {doc ? <><div style={{ position: "absolute", left: 0, top: 0, width: "100%", height: st.h * 0.045, background: "#000" }} /><div style={{ position: "absolute", left: 0, bottom: 0, width: "100%", height: st.h * 0.045, background: "#000" }} /></> : null}
      <Svg><TypographyLayer /></Svg>
      {logo && f >= logo.at * FPS ? <LottieOverlay x={st.w / 2} y={st.h * 0.5} size={st.w * 0.7} /> : null}
    </>
  );
};

/** v104: every scene gets an intro and an outro so cuts between scenes are visible transitions (kind rotates with the scene index unless set). */
const TransitionWrap: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { payload } = useScene(); const f = useCurrentFrame(); const { durationInFrames } = useVideoConfig();
  const kinds = ["slide", "zoom", "wipe", "fade"] as const; const kind = payload.sceneTransition ?? kinds[payload.idx % 4];
  if (kind === "none") return <>{children}</>;
  const inK = clamp(f / (0.45 * FPS)), outK = clamp((durationInFrames - 1 - f) / (0.25 * FPS)); const e = easeOut(inK);
  const tf = kind === "slide" ? `translateX(${(1 - e) * 9}%)` : kind === "zoom" ? `scale(${1 + (1 - e) * 0.12})` : undefined;
  const dark = Math.max(kind === "fade" || kind === "zoom" || kind === "slide" ? 1 - e : 0, 1 - outK) * 0.92;
  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      <AbsoluteFill style={{ transform: tf, transformOrigin: "50% 50%" }}>{children}</AbsoluteFill>
      {kind === "wipe" && inK < 1 ? <AbsoluteFill style={{ background: "linear-gradient(90deg,#0b1220 0 92%,#38bdf8 92% 100%)", transform: `translateX(${e * 105}%)` }} /> : null}
      {dark > 0.01 ? <AbsoluteFill style={{ background: "#0b1220", opacity: dark }} /> : null}
    </AbsoluteFill>
  );
};

export const SceneComposition: React.FC<SceneProps> = ({ payload, audioFile, fontFile }) => {
  const { durationInFrames, width, height } = useVideoConfig();
  const family = payload.fontFamily || "Noto Sans Bengali";
  void width; void height; void DIMS;
  return (
    <StageProvider>
      <SceneProvider value={{ payload, fontFamily: family, fps: FPS, durationFrames: durationInFrames }}>
        <FontLoader fontFile={fontFile} family={family}>
          <AbsoluteFill style={{ backgroundColor: payload.background, overflow: "hidden" }}>
            <TransitionWrap><NLETimeline renderWorld={renderWorld} /><Overlay /></TransitionWrap>
            {audioFile ? <Audio src={staticFile(audioFile)} /> : null}
          </AbsoluteFill>
        </FontLoader>
      </SceneProvider>
    </StageProvider>
  );
};
