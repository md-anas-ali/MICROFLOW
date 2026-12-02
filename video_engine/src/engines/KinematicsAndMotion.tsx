import React from "react";
import { interpolate, spring, useVideoConfig } from "remotion";
import { interpolatePath, parsePath } from "@remotion/paths";
import { interpolate as flubberInterpolate } from "flubber";
import type { ScenePayload } from "../types";

/* ---------- Two-bone IK ---------- */
export function solveTwoBoneIK(
  root: { x: number; y: number },
  target: { x: number; y: number },
  l1: number,
  l2: number,
  bendDir: 1 | -1 = 1
) {
  const dx = target.x - root.x;
  const dy = target.y - root.y;
  const dist = Math.min(Math.max(Math.hypot(dx, dy), Math.abs(l1 - l2) + 0.01), l1 + l2 - 0.01);
  const a = Math.acos((l1 * l1 + dist * dist - l2 * l2) / (2 * l1 * dist));
  const base = Math.atan2(dy, dx);
  const jointAngle = base + bendDir * a;
  const joint = { x: root.x + Math.cos(jointAngle) * l1, y: root.y + Math.sin(jointAngle) * l1 };
  const endAngle = Math.atan2(target.y - joint.y, target.x - joint.x);
  const end = { x: joint.x + Math.cos(endAngle) * l2, y: joint.y + Math.sin(endAngle) * l2 };
  return { joint, end };
}

/* ---------- Forward kinematics chain ---------- */
export function solveFK(
  root: { x: number; y: number },
  angles: number[],
  lengths: number[]
) {
  let x = root.x;
  let y = root.y;
  const joints = [{ x, y }];
  for (let i = 0; i < angles.length; i++) {
    x += Math.cos(angles[i]) * lengths[i];
    y += Math.sin(angles[i]) * lengths[i];
    joints.push({ x, y });
  }
  return joints;
}

/* ---------- Procedural walk cycle ---------- */
export function walkCycle(t: number, stride = 1) {
  const phase = t * Math.PI * 2;
  return {
    hip: Math.sin(phase) * 8 * stride,
    knee: Math.max(0, Math.sin(phase + Math.PI / 2)) * 35 * stride,
    ankle: Math.sin(phase + Math.PI) * 10 * stride,
    arm: Math.sin(phase + Math.PI) * 22 * stride,
  };
}

/* ---------- Shape morphing with flubber ---------- */
export function morphPaths(from: string, to: string, t: number): string {
  const interpolator = flubberInterpolate(from, to, { maxSegmentLength: 2 });
  return interpolator(t);
}

/* ---------- Motion path drawing ---------- */
export function motionPathProgress(path: string, t: number) {
  const parsed = parsePath(path);
  const point = interpolatePath(parsed, t);
  return point;
}

export const KinematicsLayer: React.FC<{ payload: ScenePayload; frame: number; fps: number }> = ({ payload, frame, fps }) => {
  const t = frame / fps;
  const walk = walkCycle(t);
  const show = payload.style !== "documentary" && payload.style !== "infographic";

  if (!show) return null;

  return (
    <svg
      width="100%"
      height="100%"
      viewBox="0 0 1080 1920"
      style={{ position: "absolute", inset: 0, pointerEvents: "none" }}
    >
      {/* Procedural motion trail */}
      <defs>
        <linearGradient id="trail" x1="0" x2="1">
          <stop offset="0%" stopColor="rgba(0,229,255,0)" />
          <stop offset="100%" stopColor="rgba(0,229,255,0.85)" />
        </linearGradient>
      </defs>
      <path
        d={`M 120 1500 Q ${540 + walk.hip * 2} ${1350 + Math.sin(t * 3) * 40} 960 1500`}
        stroke="url(#trail)"
        strokeWidth={12}
        fill="none"
        strokeLinecap="round"
        opacity={0.5}
      />
      {/* Simple IK legs for the hero */}
      {payload.characters.slice(0, 1).map((c) => {
        const root = { x: 540, y: 1200 };
        const target = { x: 540 + Math.sin(t * 2) * 40, y: 1600 };
        const ik = solveTwoBoneIK(root, target, 220, 220, 1);
        return (
          <g key={c.id}>
            <line x1={root.x} y1={root.y} x2={ik.joint.x} y2={ik.joint.y} stroke="#ffcc80" strokeWidth={22} strokeLinecap="round" />
            <line x1={ik.joint.x} y1={ik.joint.y} x2={ik.end.x} y2={ik.end.y} stroke="#ffcc80" strokeWidth={20} strokeLinecap="round" />
          </g>
        );
      })}
    </svg>
  );
};
