// @remotion/lottie overlay (lottie-web under the hood). Ships one built-in "burst" animation, or accepts any Lottie JSON.
import React from "react";
import { Lottie, type LottieAnimationData } from "@remotion/lottie";
import { FPS } from "../types";

export const BURST: LottieAnimationData = {
  v: "5.7.0", fr: FPS, ip: 0, op: 36, w: 400, h: 400, nm: "burst", ddd: 0, assets: [],
  layers: [{
    ddd: 0, ind: 1, ty: 4, nm: "ring", sr: 1, ip: 0, op: 36, st: 0, bm: 0,
    ks: { o: { a: 1, k: [{ t: 0, s: [100], i: { x: [0.4], y: [1] }, o: { x: [0.6], y: [0] } }, { t: 36, s: [0] }] }, r: { a: 0, k: 0 }, p: { a: 0, k: [200, 200, 0] }, a: { a: 0, k: [0, 0, 0] },
      s: { a: 1, k: [{ t: 0, s: [10, 10, 100], i: { x: [0.2, 0.2, 0.2], y: [1, 1, 1] }, o: { x: [0.7, 0.7, 0.7], y: [0, 0, 0] } }, { t: 36, s: [100, 100, 100] }] } },
    shapes: [{ ty: "gr", nm: "g", it: [
      { ty: "el", p: { a: 0, k: [0, 0] }, s: { a: 0, k: [300, 300] }, nm: "e" },
      { ty: "st", c: { a: 0, k: [1, 0.85, 0.2, 1] }, o: { a: 0, k: 100 }, w: { a: 0, k: 14 }, lc: 2, lj: 2, nm: "s" },
      { ty: "tr", p: { a: 0, k: [0, 0] }, a: { a: 0, k: [0, 0] }, s: { a: 0, k: [100, 100] }, r: { a: 0, k: 0 }, o: { a: 0, k: 100 } },
    ] }],
  }],
} as unknown as LottieAnimationData;

export const LottieOverlay: React.FC<{ x: number; y: number; size: number; data?: LottieAnimationData }> = ({ x, y, size, data }) => (
  <div style={{ position: "absolute", left: x - size / 2, top: y - size / 2, width: size, height: size, pointerEvents: "none" }}><Lottie animationData={data ?? BURST} loop={false} style={{ width: size, height: size }} /></div>
);
