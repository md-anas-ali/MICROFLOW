import React from "react";

export interface IKResult { jointX: number; jointY: number; angle1: number; angle2: number }

export function solveTwoBoneIK(rootX: number, rootY: number, targetX: number, targetY: number, len1: number, len2: number, bendDir: 1 | -1 = 1): IKResult {
  const dx = targetX - rootX, dy = targetY - rootY;
  const dist = Math.min(Math.max(Math.hypot(dx, dy), Math.abs(len1 - len2) + 0.001), len1 + len2 - 0.001);
  const cosA = Math.max(-1, Math.min(1, (len1 * len1 + dist * dist - len2 * len2) / (2 * len1 * dist)));
  const cosB = Math.max(-1, Math.min(1, (len1 * len1 + len2 * len2 - dist * dist) / (2 * len1 * len2)));
  const base = Math.atan2(dy, dx);
  const a = Math.acos(cosA);
  const theta1 = base + bendDir * a;
  const theta2 = theta1 + bendDir * (Math.PI - Math.acos(cosB));
  return { jointX: rootX + Math.cos(theta1) * len1, jointY: rootY + Math.sin(theta1) * len1, angle1: theta1, angle2: theta2 };
}

export function computeGaitCycle(frame: number, fps: number, mode: string, speed = 1) {
  const t = (frame / fps) * speed, p = t * Math.PI * 2, amp = mode === "run" ? 1.6 : 1;
  return { hipBob: Math.sin(p * 2) * 4 * amp, torsoLean: mode === "run" ? 0.15 : 0.05, kneeL: Math.max(0, Math.sin(p)) * 40 * amp, kneeR: Math.max(0, Math.sin(p + Math.PI)) * 40 * amp, armL: Math.sin(p + Math.PI) * 22 * amp, armR: Math.sin(p) * 22 * amp, mode };
}

export function cubicBezier(t: number, p1x: number, p1y: number, p2x: number, p2y: number): number {
  const c = (tt: number, a: number, b: number) => 3 * a * (1 - tt) * (1 - tt) * tt + 3 * b * (1 - tt) * tt * tt + tt * tt * tt;
  return c(t, p1y, p2y) / Math.max(0.0001, c(t, p1x, p2x));
}

export const KinematicsLayer: React.FC<{ frame: number; fps: number; width: number; height: number }> = ({ frame, fps, width, height }) => {
  const g = computeGaitCycle(frame, fps, "walk");
  return (
    <svg width={width} height={height} viewBox={"0 0 " + width + " " + height} style={{ position: "absolute", inset: 0, pointerEvents: "none", opacity: 0.4 }}>
      <defs>
        <linearGradient id="trail" x1="0" x2="1">
          <stop offset="0%" stopColor="rgba(0,229,255,0)" />
          <stop offset="100%" stopColor="rgba(0,229,255,0.85)" />
        </linearGradient>
      </defs>
      <path d={"M " + width * 0.12 + " " + height * 0.78 + " Q " + width * 0.5 + " " + (height * 0.7 + g.hipBob * 2) + " " + width * 0.88 + " " + height * 0.78} stroke="url(#trail)" strokeWidth={10} fill="none" strokeLinecap="round" />
    </svg>
  );
};
