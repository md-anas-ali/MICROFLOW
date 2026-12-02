import React from "react";
import { geoPath, geoMercator } from "d3-geo";
import { json } from "d3-fetch";
import type { EduGraphicSpec } from "../types";

/* world-atlas is bundled at build time; for runtime we use a static import */
import worldData from "world-atlas/countries-110m.json";

export const EduDocLayer: React.FC<{ spec: EduGraphicSpec; frame: number }> = ({ spec, frame }) => {
  if (spec.type === "none") return null;

  if (spec.type === "map") {
    const projection = geoMercator().scale(280).translate([540, 960]);
    const path = geoPath(projection);
    const features = (worldData as any).features || [];
    return (
      <svg width="100%" height="100%" viewBox="0 0 1080 1920" style={{ position: "absolute", inset: 0 }}>
        <rect width={1080} height={1920} fill="#0d1b2a" opacity={0.35} />
        {features.map((f: any, i: number) => (
          <path key={i} d={path(f) || ""} fill="#1e88e5" stroke="#90caf9" strokeWidth={1} opacity={0.6} />
        ))}
      </svg>
    );
  }

  if (spec.type === "timeline") {
    const items = (spec.data as { label: string }[]) || [];
    return (
      <svg width="100%" height="100%" viewBox="0 0 1080 1920" style={{ position: "absolute", inset: 0 }}>
        <line x1={100} y1={1400} x2={980} y2={1400} stroke="#00e5ff" strokeWidth={8} />
        {items.map((it, i) => {
          const x = 140 + i * 160;
          return (
            <g key={i}>
              <circle cx={x} cy={1400} r={14} fill="#ffeb3b" />
              <text x={x} y={1460} textAnchor="middle" fill="#ffffff" fontSize={28}>
                {it.label}
              </text>
            </g>
          );
        })}
      </svg>
    );
  }

  if (spec.type === "chart") {
    const data = (spec.data as number[]) || [40, 65, 30, 80, 55];
    const max = Math.max(...data, 1);
    return (
      <svg width="100%" height="100%" viewBox="0 0 1080 1920" style={{ position: "absolute", inset: 0 }}>
        {data.map((v, i) => {
          const h = (v / max) * 500;
          return <rect key={i} x={160 + i * 150} y={1400 - h} width={90} height={h} fill="#66bb6a" rx={12} />;
        })}
      </svg>
    );
  }

  return null;
};
