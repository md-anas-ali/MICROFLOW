// Audio-reactive visuals: voice-envelope visualizer, beat pulse (camera/scale), beat-driven particle bursts.
import React from "react";
import { random, useCurrentFrame } from "remotion";
import { FPS } from "../types";
import { clamp, useEnvelope, useScene, useStage } from "../util";

/** 0..1 pulse that spikes on every detected beat and decays over ~0.25 s. */
export function beatPulse(beats: number[] | undefined, t: number): number {
  if (!beats || !beats.length) return 0; let best = 0;
  for (const b of beats) { const d = t - b; if (d >= 0 && d < 0.4) best = Math.max(best, Math.exp(-d * 9)); if (d < 0) break; }
  return best;
}
export const useBeatPulse = () => { const f = useCurrentFrame(); const { payload } = useScene(); return beatPulse(payload.audioSync?.beats, f / FPS); };

export const AudioVisualizer: React.FC<{ bars?: number }> = ({ bars = 28 }) => {
  const f = useCurrentFrame(); const st = useStage(); const { payload } = useScene(); const env = payload.voiceEnvelope ?? []; const pulse = useBeatPulse(); const e0 = useEnvelope();
  const w = st.w * 0.7, x0 = (st.w - w) / 2, y = st.stageBox.y + st.stageBox.h * 0.98, bw = w / bars * 0.62;
  return (<g opacity={0.85}>{Array.from({ length: bars }, (_, i) => {
    const sample = env[Math.max(0, Math.min(env.length - 1, f - i * 2))] ?? e0; const wob = 0.5 + 0.5 * Math.sin(i * 1.7 + f * 0.35 + random(`v${i}`) * 6);
    const h = (st.h * 0.025) + (sample * wob + pulse * 0.4 * wob) * st.h * 0.08;
    return <rect key={i} x={x0 + (i / bars) * w} y={y - h} width={bw} height={h} rx={bw / 2} fill={`hsl(${190 + i * 3},90%,${58 + pulse * 15}%)`} />; })}</g>);
};
export const BeatParticles: React.FC = () => {
  const f = useCurrentFrame(); const st = useStage(); const { payload } = useScene(); const t = f / FPS; const beats = payload.audioSync?.beats ?? []; const out: React.ReactNode[] = [];
  for (const b of beats) { const age = t - b; if (age < 0 || age > 0.9) continue; for (let i = 0; i < 12; i++) { const a = (i / 12) * Math.PI * 2 + random(`bp${b}${i}`), sp = 120 + random(`bs${b}${i}`) * 260, r = (1 - age / 0.9) * 6;
    out.push(<circle key={`${b}-${i}`} cx={st.w * 0.5 + Math.cos(a) * sp * age * st.u * 1.5} cy={st.h * 0.45 + Math.sin(a) * sp * age * st.u * 1.5} r={r * st.u} fill={`hsl(${(i * 30 + b * 90) % 360},95%,65%)`} opacity={clamp(1 - age / 0.9)} />); } }
  return <g>{out}</g>;
};
