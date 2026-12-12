declare module "flubber" {
  export function interpolate(from: string, to: string, opts?: { maxSegmentLength?: number; string?: boolean }): (t: number) => string;
  export function toPathString(ring: number[][]): string;
  export function combine(from: string[], to: string, opts?: Record<string, unknown>): ((t: number) => string)[];
  export function separate(from: string, to: string[], opts?: Record<string, unknown>): ((t: number) => string)[];
}
declare module "world-atlas/countries-110m.json" {
  const v: import("topojson-specification").Topology;
  export default v;
}
declare module "world-atlas/countries-50m.json" {
  const v: import("topojson-specification").Topology;
  export default v;
}
