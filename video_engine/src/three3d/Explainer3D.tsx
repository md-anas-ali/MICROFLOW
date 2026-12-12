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
  const direct = useRef(false);                         // true once the composer path proved blank: plain renderer.render() from then on
  const lost = useRef(false);                           // WebGL context lost (SwiftShader out of memory)
  const commits = useRef(0);
  const probeCanvas = useRef<HTMLCanvasElement | null>(null);

  React.useEffect(() => {                               // the Bangla font used by the overlay (the canvas does not need it)
    const done = () => continueRender(fontHandle);
    if (!P.fontFile || typeof document === "undefined" || !document.fonts) { done(); return; }
    const timer = setTimeout(done, 5000);
    document.fonts.load("800 40px X3DBangla").then(() => { clearTimeout(timer); done(); }).catch(done);
    return () => clearTimeout(timer);
  }, [fontHandle, P.fontFile]);

  /** Downscaled copy of the WebGL canvas through a 2D canvas (safe: it never touches three.js' framebuffer state; needs
   *  preserveDrawingBuffer). Returns the brightest pixel sum (r+g+b) of a 12x20 grid: ~0 means a cleared / black canvas. */
  const brightest = (g: THREE.WebGLRenderer): number => {
    try {
      const pc = probeCanvas.current || (probeCanvas.current = document.createElement("canvas"));
      pc.width = 12; pc.height = 20;
      const c2 = pc.getContext("2d", { willReadFrequently: true });
      if (!c2) return 999;
      c2.drawImage(g.domElement, 0, 0, 12, 20);
      const d = c2.getImageData(0, 0, 12, 20).data;
      let m = 0;
      for (let i = 0; i < d.length; i += 4) m = Math.max(m, d[i] + d[i + 1] + d[i + 2]);
      return m;
    } catch { return 999; }                              // the probe itself failed: do not block the render
  };
  const bgSum = useMemo(() => { const c = new THREE.Color(P.post?.bg || P.palette.bg || "#06121a"); return (c.r + c.g + c.b) * 255; }, [P.post?.bg, P.palette.bg]);

  useLayoutEffect(() => {
    if (!gl) return;
    if (!comp.current) {
      const post = P.post || {};
      const el = gl.domElement;
      el.addEventListener("webglcontextlost", (e) => { e.preventDefault(); lost.current = true; console.error("[scene3d] CONTEXT_LOST: the WebGL context was lost (CPU/SwiftShader ran out of memory); lower renderScale or post.msaa"); });
      gl.shadowMap.enabled = true; gl.shadowMap.type = THREE.PCFSoftShadowMap;
      gl.toneMapping = THREE.ACESFilmicToneMapping; gl.toneMappingExposure = post.exposure ?? 1;
      gl.setPixelRatio(P.renderScale || 1); gl.setSize(W, H, true);
      try {                                                                      // procedural studio reflections (no HDRI file)
        const pm = new THREE.PMREMGenerator(gl);
        rt.scene.environment = pm.fromScene(new RoomEnvironment(), 0.04).texture;
        (rt.scene as unknown as { environmentIntensity: number }).environmentIntensity = post.env ?? 0.45;
        pm.dispose();
      } catch (e) { console.warn("[mf-gl] environment map skipped: " + String(e).slice(0, 160)); }
      const pr = gl.getPixelRatio();
      // SwiftShader can lack renderable half-float / multisample targets: ask the context instead of assuming
      const half = gl.capabilities.isWebGL2 && (gl.extensions.has("EXT_color_buffer_float") || gl.extensions.has("EXT_color_buffer_half_float"));
      const samples = half ? Math.min(post.msaa ?? 4, gl.capabilities.maxSamples || 0) : 0;
      const target = new THREE.WebGLRenderTarget(Math.round(W * pr), Math.round(H * pr), { type: half ? THREE.HalfFloatType : THREE.UnsignedByteType, samples });
      if (!half) console.warn("[mf-gl] no half-float render target in this WebGL: using 8-bit target without MSAA");
      const c = new EffectComposer(gl, target);
      const b = post.bloom || { strength: 0.8, radius: 0.55, threshold: 0.85 };
      c.addPass(new RenderPass(rt.scene, rt.camera));
      c.addPass(new UnrealBloomPass(new THREE.Vector2(W * pr, H * pr), b.strength, b.radius, b.threshold));
      c.addPass(new OutputPass());
      c.setPixelRatio(pr); c.setSize(W, H);
      comp.current = { c, pr };
    }
    const draw = () => {
      if (lost.current) return;
      if (direct.current) { gl.setRenderTarget(null); gl.render(rt.scene, rt.camera); }
      else comp.current!.c.render();                   // every commit = every Remotion frame
    };
    draw();
    // Blank-canvas guard: a dark-but-lit scene always has some bright pixel; a cleared canvas is pure (0,0,0).
    // Probe the first frames of every page (a still = exactly one), then every 60th. Recover once, else fail loudly.
    const n = commits.current++;
    if (bgSum > 12 && !lost.current && (n < 3 || n % 60 === 0) && brightest(gl) <= 3) {
      draw();                                           // 1) plain second render (a late R3F resize clears the canvas after our first draw)
      if (brightest(gl) <= 3 && !direct.current) {
        console.warn("[mf-gl] composer output is blank: falling back to a direct render (no bloom) for this scene");
        direct.current = true; draw();                  // 2) skip EffectComposer (half-float / MSAA / bloom targets)
      }
      if (brightest(gl) <= 3) console.error("[scene3d] BLANK_CANVAS: WebGL produced a black picture even with the direct renderer (GL backend problem, not the scene code)");
    }
    if (lost.current) console.error("[scene3d] CONTEXT_LOST: WebGL context lost before the frame was drawn");
    if (!released.current) { released.current = true; continueRender(handle); }
  });

  // R3F may resize its canvas after our first layout-effect draw (a resize clears the drawing buffer): draw again after the commit
  React.useEffect(() => {
    if (!gl || !comp.current || lost.current || commits.current > 3) return;
    if (direct.current) { gl.setRenderTarget(null); gl.render(rt.scene, rt.camera); } else comp.current.c.render();
  });

  const font = P.fontFile ? <style>{`@font-face{font-family:'X3DBangla';src:url('${staticFile(P.fontFile)}');font-weight:100 900;}`}</style> : null;
  return (
    <AbsoluteFill style={{ background: P.post?.bg || P.palette.bg || "#06121a", overflow: "hidden" }}>
      {font}
      <ThreeCanvas
        width={W} height={H} dpr={P.renderScale || 1}
        {...({ frameloop: "never" } as Record<string, unknown>)}
        gl={{ preserveDrawingBuffer: true, antialias: false, alpha: false, stencil: false, depth: true, powerPreference: "high-performance", failIfMajorPerformanceCaveat: false }}
        onCreated={(state: { gl: THREE.WebGLRenderer }) => setGl(state.gl)}
      >
        <group />
      </ThreeCanvas>
      <Overlay3D P={P as Program3D} rt={rt} t={t} />
    </AbsoluteFill>
  );
};
