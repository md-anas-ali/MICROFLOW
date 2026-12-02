declare module "flubber" {
  export function interpolate(fromShape: string, toShape: string, options?: any): (t: number) => string;
  export function toCircle(fromShape: string, cx: number, cy: number, r: number): (t: number) => string;
}
declare module "world-atlas/countries-110m.json" {
  const value: any;
  export default value;
}
declare module "roughjs" {
  const rough: any;
  export default rough;
}
