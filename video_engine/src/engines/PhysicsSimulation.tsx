import React, { useRef } from "react";
import Matter from "matter-js";
import type { PhysicsVfxSpec } from "../types/studio";

function useMatterSimulation(spec: PhysicsVfxSpec | undefined, frame: number, fps: number, width: number, height: number) {
  const engineRef = useRef<Matter.Engine | null>(null);
  const lastFrameRef = useRef(0);
  if (!engineRef.current) {
    const engine = Matter.Engine.create({ gravity: { x: 0, y: 1, scale: 0.001 } });
    const walls = [
      Matter.Bodies.rectangle(width / 2, height - 30, width, 60, { isStatic: true }),
      Matter.Bodies.rectangle(30, height / 2, 60, height, { isStatic: true }),
      Matter.Bodies.rectangle(width - 30, height / 2, 60, height, { isStatic: true }),
    ];
    const bodies = (spec?.rigid_bodies || []).map((b) => {
      const o = { mass: b.mass ?? 1, restitution: b.restitution ?? 0.4 };
      return b.type === "circle" ? Matter.Bodies.circle(b.x, b.y, b.w / 2, o) : Matter.Bodies.rectangle(b.x, b.y, b.w, b.h, o);
    });
    Matter.Composite.add(engine.world, [...walls, ...bodies]);
    engineRef.current = engine;
  }
  if (frame > lastFrameRef.current && engineRef.current) {
    const steps = Math.min(frame - lastFrameRef.current, 3);
    for (let i = 0; i < steps; i++) Matter.Engine.update(engineRef.current, 1000 / fps);
    lastFrameRef.current = frame;
  }
  const bodies = engineRef.current ? Matter.Composite.allBodies(engineRef.current.world).filter((b) => !b.isStatic) : [];
  return { bodies };
}

export const PhysicsLayer: React.FC<{ spec?: PhysicsVfxSpec; frame: number; fps: number; width: number; height: number }> = ({ spec, frame, fps, width, height }) => {
  const { bodies } = useMatterSimulation(spec, frame, fps, width, height);
  return (
    <svg width={width} height={height} viewBox={"0 0 " + width + " " + height} style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
      {bodies.map((b, i) => {
        const w = b.bounds.max.x - b.bounds.min.x, h = b.bounds.max.y - b.bounds.min.y;
        return <rect key={i} x={b.position.x - w / 2} y={b.position.y - h / 2} width={w} height={h} fill="#4DD0E1" stroke="#006064" strokeWidth={3} rx={6} transform={"rotate(" + (b.angle * 180) / Math.PI + " " + b.position.x + " " + b.position.y + ")"} />;
      })}
      {spec?.particles && spec.particles !== "none" ? <Particles type={spec.particles} frame={frame} width={width} height={height} /> : null}
    </svg>
  );
};

const Particles: React.FC<{ type: string; frame: number; width: number; height: number }> = ({ type, frame, width, height }) => {
  const color = type === "fire" ? "#ff7043" : type === "snow" ? "#ffffff" : type === "smoke" ? "#9e9e9e" : type === "sparks" ? "#ffeb3b" : type === "ocean" ? "#4fc3f7" : "#ffd54f";
  return (
    <g>
      {Array.from({ length: 50 }).map((_, i) => {
        const x = ((i * 73) % 1) * width + Math.sin(frame / 20 + i) * 18;
        const y = ((i * 137) % height + frame * (0.8 + (i % 4) * 0.3)) % height;
        return <circle key={i} cx={x} cy={y} r={2 + (i % 4)} fill={color} opacity={0.4 + (i % 5) / 10} />;
      })}
    </g>
  );
};
