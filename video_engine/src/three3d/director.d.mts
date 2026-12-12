export const clamp01: (v: number) => number;
export const lerp: (a: number, b: number, t: number) => number;
export const EASE: Record<string, (t: number) => number>;
export function easeFn(name?: string): (t: number) => number;
export function trackValue(keys: { t: number; v: number; e?: string }[] | undefined, t: number): number;
export interface CamKey { t: number; look: string | number[]; dist?: number; az?: number; el?: number; fov?: number; roll?: number; e?: string }
export function cameraAt(keys: CamKey[] | undefined, t: number, resolve: (look: string | number[]) => number[]): { pos: number[]; look: number[]; dist: number; fov: number; roll: number };
export function windowOpacity(t: number, from: number, to: number, fin?: number, fout?: number): number;
export function toBnDigits(s: string | number): string;
export function formatBn(n: number): string;
