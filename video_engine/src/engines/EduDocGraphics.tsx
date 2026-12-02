import React from "react";
import { geoMercator, geoPath } from "d3-geo";
import { feature } from "topojson-client";
import worldTopo from "world-atlas/countries-110m.json";
import type { EduGraphicsSpec } from "../types/studio";
import type { SceneLayout } from "../director/ProductionDirector";

const worldData = feature(worldTopo as any, (worldTopo as any).objects.countries) as any;

export const EduDocLayer: React.FC<{ spec?: EduGraphicsSpec; frame: number; width: number; height: number; layout: SceneLayout }> = ({ spec, frame, width, height, layout }) => {
  if (!spec) return null;
  if (spec.map_route) {
    const projection = geoMercator().scale(width / 6).translate([width / 2, height / 2]);
    const path = geoPath(projection);
    const from = projection(spec.map_route.from as [number, number]);
    const to = projection(spec.map_route.to as [number, number]);
    const t = Math.min(1, frame / 60);
    const dot = from && to ? { x: from[0] + (to[0] - from[0]) * t, y: from[1] + (to[1] - from[1]) * t } : null;
    return (
      <svg width={width} height={height} viewBox={"0 0 " + width + " " + height} style={{ position: "absolute", inset: 0, opacity: 0.85 }}>
        <rect width={width} height={height} fill="#0d1b2a" opacity={0.25} />
        {(worldData.features || []).map((f: any, i: number) => <path key={i} d={path(f) || ""} fill="#1e88e5" stroke="#90caf9" strokeWidth={0.6} opacity={0.65} />)}
        {from && to ? (<><line x1={from[0]} y1={from[1]} x2={to[0]} y2={to[1]} stroke="#00e5ff" strokeWidth={3} strokeDasharray="8 6" /><circle cx={from[0]} cy={from[1]} r={8} fill="#00e5ff" /><circle cx={to[0]} cy={to[1]} r={8} fill="#ffca28" />{dot ? <circle cx={dot.x} cy={dot.y} r={12} fill="#ffffff" /> : null}</>) : null}
      </svg>
    );
  }
  if (spec.chart) {
    const data = spec.chart.data, max = Math.max(...data, 1);
    return (
      <svg width={width} height={height} viewBox={"0 0 " + width + " " + height} style={{ position: "absolute", inset: 0 }}>
        {data.map((v, i) => {
          const h = (v / max) * (height * 0.3);
          const bw = (width * 0.6) / Math.max(1, data.length * 1.4);
          const x = width * 0.2 + i * (bw * 1.4);
          return <rect key={i} x={x} y={layout.stageMid - h / 2} width={bw} height={h} fill="#66bb6a" rx={10} />;
        })}
      </svg>
    );
  }
  if (spec.timeline) {
    return (
      <svg width={width} height={height} viewBox={"0 0 " + width + " " + height} style={{ position: "absolute", inset: 0 }}>
        <line x1={width * 0.1} y1={height * 0.72} x2={width * 0.9} y2={height * 0.72} stroke="#00e5ff" strokeWidth={6} />
        {spec.timeline.map((item, i) => {
          const x = width * 0.12 + (i * width * 0.76) / Math.max(1, spec.timeline!.length - 1);
          return <g key={i}><circle cx={x} cy={height * 0.72} r={12} fill="#ffeb3b" /><text x={x} y={height * 0.72 + 44} textAnchor="middle" fill="#fff" fontSize={26}>{item.label}</text></g>;
        })}
      </svg>
    );
  }
  return null;
};
