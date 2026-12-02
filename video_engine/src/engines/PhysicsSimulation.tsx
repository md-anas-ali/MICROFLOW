import React, { useMemo, useRef } from "react";
import Matter from "matter-js";
import type { PhysicsSpec } from "../types";

export const PhysicsLayer: React.FC<{ spec: PhysicsSpec; frame: number; fps: number }> = ({ spec, frame, fps }) => {
  const engineRef = useRef<Matter.Engine | null>(null);
  const lastFrame = useRef(0);

  const bodies = useMemo(() => {
    if (!spec.enabled) return [];
    return spec.bodies.map((b) => {
      if (b.type === "circle") return Matter.Bodies.circle(b.x, b.y, b.w / 2, { restitution: b.restitution, mass: b.mass });
      return Matter.Bodies.rectangle(b.x, b.y, b.w, b.h, { restitution: b.restitution, mass: b.mass });
    });
  }, [spec]);

  if (!engineRef.current && spec.enabled) {
    const engine = Matter.Engine.create();
    engine.gravity.y = 1;
    Matter.Composite.add(engine.world, [
      ...bodies,
      Matter.Bodies.rectangle(540, 1900, 1080, 40, { isStatic: true }),
    ]);
    engineRef.current = engine;
  }

  // Step deterministically from last rendered frame to current frame
  if (engineRef.current && frame > lastFrame.current) {
    const steps = Math.min(frame - lastFrame.current, 4);
    for (let i = 0; i < steps; i++) Matter.Engine.update(engineRef.current, 1000 / fps);
    lastFrame.current = frame;
  }

  if (!spec.enabled) return null;

  return (
    <svg width="100%" height="100%" viewBox="0 0 1080 1920" style={{ position: "absolute", inset: 0 }}>
      {bodies.map((b, i) => {
        const pos = b.position;
        const angle = b.angle;
        const w = (b.bounds.max.x - b.bounds.min.x) || 40;
        const h = (b.bounds.max.y - b.bounds.min.y) || 40;
        return (
          <rect
            key={i}
            x={pos.x - w / 2}
            y={pos.y - h / 2}
            width={w}
            height={h}
            fill="#4DD0E1"
            stroke="#006064"
            strokeWidth={4}
            transform={`rotate(${(angle * 180) / Math.PI} ${pos.x} ${pos.y})`}
          />
        );
      })}
      {spec.particles !== "none" ? <ParticleSystem type={spec.particles} frame={frame} /> : null}
      {spec.cloth ? <ClothSimulation frame={frame} /> : null}
      {spec.rope ? <RopeSimulation frame={frame} /> : null}
      {spec.fluid ? <FluidWave frame={frame} /> : null}
    </svg>
  );
};

const ParticleSystem: React.FC<{ type: string; frame: number }> = ({ type, frame }) => {
  const count = 40;
  const color = type === "fire" ? "#ff7043" : type === "snow" ? "#ffffff" : type === "smoke" ? "#9e9e9e" : "#ffd54f";
  return (
    <g>
      {Array.from({ length: count }).map((_, i) => {
        const seed = i * 137.5;
        const x = 540 + Math.sin(seed + frame / 30) * 260;
        const y = 1600 - ((frame * (2 + (i % 3))) % 1200) - (seed % 300);
        return <circle key={i} cx={x} cy={y} r={4 + (i % 4)} fill={color} opacity={0.3 + (i % 5) / 10} />;
      })}
    </g>
  );
};

const ClothSimulation: React.FC<{ frame: number }> = ({ frame }) => {
  const cols = 8;
  const rows = 6;
  const points = [];
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const x = 300 + c * 40 + Math.sin(frame / 10 + c) * 12;
      const y = 400 + r * 40 + Math.cos(frame / 12 + r) * 10;
      points.push(<circle key={`${r}-${c}`} cx={x} cy={y} r={5} fill="#ef5350" />);
    }
  }
  return <g>{points}</g>;
};

const RopeSimulation: React.FC<{ frame: number }> = ({ frame }) => {
  const segs = Array.from({ length: 12 }).map((_, i) => {
    const x = 200 + i * 60;
    const y = 800 + Math.sin(frame / 15 + i * 0.6) * 40;
    return `${x},${y}`;
  }).join(" ");
  return <polyline points={segs} fill="none" stroke="#8d6e63" strokeWidth={8} strokeLinecap="round" />;
};

const FluidWave: React.FC<{ frame: number }> = ({ frame }) => {
  let d = "M 0 1600";
  for (let x = 0; x <= 1080; x += 40) {
    const y = 1600 + Math.sin(x / 80 + frame / 20) * 30;
    d += ` L ${x} ${y}`;
  }
  d += " L 1080 1920 L 0 1920 Z";
  return <path d={d} fill="rgba(3,169,244,0.55)" />;
};
