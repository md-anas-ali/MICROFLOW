import React, { useLayoutEffect, useMemo, useRef, useState } from "react";
import { AbsoluteFill, continueRender, delayRender, staticFile, useCurrentFrame } from "remotion";
import { ThreeCanvas } from "@remotion/three";
import * as THREE from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { makeKit } from "./kit.mjs";
import { buildRuntime, type Runtime } from "./sandbox.mjs";
import { Overlay3D } from "./Overlay3D";
import type { Program3D, Props3D } from "./types3d";

/** 100% procedural 3D explainer scene: AI-written Three.js code (build/update) + director tracks + callouts, rendered with bloom.
 *  Per frame (all synchronous, in the DOM React tree, so Remotion always captures the finished frame):
 *    1. rt.evaluate(frame)  -> update(ctx) poses the scene, the director camera moves, anchors are projected to the screen
 *    2. composer.render()   -> physically based lights + soft shadows + bloom
 *    3. <Overlay3D/>        -> crisp Bangla callouts / counters / captions */
export const Explainer3D: React.FC<Props3D> = ({ program: P }) => {
  const frame = useCurrentFrame();
  const t = frame / P.fps;
  const W = P.w, H = P.h;

  const rt: Runtime = useMemo(() => buildRuntime({ THREE, K: makeKit(THREE), program: P }), [P.code]);
  rt.evaluate(frame);                                   // deterministic pose for this frame (also feeds the overlay)

  const [gl, setGl] = useState<THREE.WebGLRenderer | null>(null);
  const [handle] = useState(() => delayRender("Explainer3D: waiting for the WebGL context"));
  const [fontHandle] = useState(() => delayRender("Explainer3D: font"));
  const released = useRef(false);
  const comp = useRef<{ c: EffectComposer; pr: number } | null>(null);

  React.useEffect(() => {                               // the Bangla font used by the overlay (the canvas does not need it)
    const done = () => continueRender(fontHandle);
    if (!P.fontFile || typeof document === "undefined" || !document.fonts) { done(); return; }
    const timer = setTimeout(done, 5000);
    document.fonts.load("800 40px X3DBangla").then(() => { clearTimeout(timer); done(); }).catch(done);
    return () => clearTimeout(timer);
  }, [fontHandle, P.fontFile]);

  useLayoutEffect(() => {
    if (!gl) return;
    if (!comp.current) {
      const post = P.post || {};
      gl.shadowMap.enabled = true; gl.shadowMap.type = THREE.PCFSoftShadowMap;
      gl.toneMapping = THREE.ACESFilmicToneMapping; gl.toneMappingExposure = post.exposure ?? 1;
      gl.setPixelRatio(P.renderScale || 1); gl.setSize(W, H, true);
      const pm = new THREE.PMREMGenerator(gl);                                     // procedural studio reflections (no HDRI file)
      rt.scene.environment = pm.fromScene(new RoomEnvironment(), 0.04).texture;
      (rt.scene as unknown as { environmentIntensity: number }).environmentIntensity = post.env ?? 0.45;
      pm.dispose();
      const pr = gl.getPixelRatio();
      const target = new THREE.WebGLRenderTarget(Math.round(W * pr), Math.round(H * pr), { type: THREE.HalfFloatType, samples: post.msaa ?? 4 });
      const c = new EffectComposer(gl, target);
      const b = post.bloom || { strength: 0.8, radius: 0.55, threshold: 0.85 };
      c.addPass(new RenderPass(rt.scene, rt.camera));
      c.addPass(new UnrealBloomPass(new THREE.Vector2(W * pr, H * pr), b.strength, b.radius, b.threshold));
      c.addPass(new OutputPass());
      c.setPixelRatio(pr); c.setSize(W, H);
      comp.current = { c, pr };
    }
    comp.current.c.render();                            // every commit = every Remotion frame
    if (!released.current) { released.current = true; continueRender(handle); }
  });

  const font = P.fontFile ? <style>{`@font-face{font-family:'X3DBangla';src:url('${staticFile(P.fontFile)}');font-weight:100 900;}`}</style> : null;
  return (
    <AbsoluteFill style={{ background: P.post?.bg || P.palette.bg || "#06121a", overflow: "hidden" }}>
      {font}
      <ThreeCanvas
        width={W} height={H} dpr={P.renderScale || 1}
        {...({ frameloop: "never" } as Record<string, unknown>)}
        gl={{ preserveDrawingBuffer: true, antialias: false, powerPreference: "high-performance" }}
        onCreated={(state: { gl: THREE.WebGLRenderer }) => setGl(state.gl)}
      >
        <group />
      </ThreeCanvas>
      <Overlay3D P={P as Program3D} rt={rt} t={t} />
    </AbsoluteFill>
  );
};
