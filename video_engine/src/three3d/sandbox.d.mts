/* eslint-disable @typescript-eslint/no-explicit-any */
export const DENY: [RegExp, string][];
export function lintCode(code: string): { line: number; message: string }[];
export class SceneError extends Error { phase: string; line: number }
export function compileScene(code: string, THREE: any, K: any): { build: (ctx: any) => void; update: (ctx: any) => void };
export interface Runtime {
  scene: any; camera: any; anchors: Map<string, any>; tracksRead: Set<string>; unknownTracks: Set<string>; t: number;
  screen: Record<string, { x: number; y: number; visible: boolean }>; cam?: { pos: number[]; look: number[]; dist: number; fov: number; roll: number };
  dur: number; fps: number; anchorNames(): string[]; evaluate(frame: number): Runtime;
}
export function buildRuntime(o: { THREE: any; K: any; program: any; code?: string }): Runtime;
