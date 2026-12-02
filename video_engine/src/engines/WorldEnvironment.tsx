import React from "react";
import type { EnvironmentSpec } from "../types/studio";

const PALETTES: Record<string, [string, string, string]> = {
  village: ["#FFE0B2", "#4DB6AC", "#FFF8E1"],
  city: ["#B0BEC5", "#546E7A", "#ECEFF1"],
  dhaka: ["#B0BEC5", "#546E7A", "#ECEFF1"],
  bridge: ["#90CAF9", "#1565C0", "#E3F2FD"],
  interior: ["#FFF3E0", "#BCAAA4", "#EFEBE9"],
  nature: ["#C8E6C9", "#2E7D32", "#F1F8E9"],
  forest: ["#C8E6C9", "#2E7D32", "#F1F8E9"],
  mountain: ["#B3E5FC", "#37474F", "#E1F5FE"],
  road: ["#B0BEC5", "#455A64", "#ECEFF1"],
  ocean: ["#81D4FA", "#0277BD", "#E1F5FE"],
  underwater: ["#4FC3F7", "#01579B", "#E1F5FE"],
  space: ["#263238", "#000000", "#37474F"],
  abstract: ["#E1BEE7", "#6A1B9A", "#F3E5F5"],
};

export const WorldEnvironment: React.FC<{ spec?: EnvironmentSpec; frame: number; width: number; height: number }> = ({ spec, frame, width, height }) => {
  const env = spec?.env || "village";
  const [bg, mid, accent] = (spec?.palette as [string, string, string]) || PALETTES[env] || PALETTES.village;
  const night = spec?.time_of_day === "night";
  const horizon = Math.round(height * 0.62);
  return (
    <svg width={width} height={height} viewBox={"0 0 " + width + " " + height} style={{ position: "absolute", inset: 0 }}>
      <defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={night ? "#0d1b2a" : bg} /><stop offset="100%" stopColor={night ? "#1b263b" : accent} /></linearGradient></defs>
      <rect width={width} height={height} fill="url(#sky)" />
      <circle cx={width * 0.82} cy={height * 0.15} r={70} fill={night ? "#E0E0E0" : "#FFD54F"} />
      <path d={"M 0 " + (horizon + 180) + " Q " + width * 0.3 + " " + (horizon - 60) + " " + width * 0.6 + " " + (horizon + 120) + " T " + width + " " + horizon + " L " + width + " " + height + " L 0 " + height + " Z"} fill={mid} opacity={0.55} />
      <rect y={horizon + 240} width={width} height={height - horizon - 240} fill={night ? "#1b2a1b" : "#7cb342"} opacity={0.85} />
      {env === "village" || env === "forest" ? (
        <g>
          <polygon points={(width * 0.1) + "," + (horizon + 240) + " " + (width * 0.18) + "," + (horizon + 130) + " " + (width * 0.26) + "," + (horizon + 240)} fill="#8d6e63" />
          <rect x={width * 0.12} y={horizon + 240} width={width * 0.16} height={100} fill="#a1887f" />
        </g>
      ) : null}
      {(env === "city" || env === "dhaka") ? (
        <g>{[0.08, 0.22, 0.36, 0.5, 0.64, 0.78].map((f, i) => (
          <g key={i}>
            <rect x={width * f} y={horizon - 110 + (i % 3) * 60} width={width * 0.11} height={350 - (i % 3) * 60} fill="#546e7a" />
          </g>
        ))}</g>
      ) : null}
      {env === "road" ? (<g><rect y={height - 300} width={width} height={300} fill="#424242" /></g>) : null}
      {env === "bridge" ? (<g><rect y={height - 320} width={width} height={100} fill="#78909c" /><line x1={0} y1={height - 520} x2={width} y2={height - 520} stroke="#b0bec5" strokeWidth={16} /></g>) : null}
      {(env === "ocean" || env === "underwater") ? (
        <g>{(() => { let d = "M 0 " + height * 0.68; for (let x = 0; x <= width; x += 40) d += " L " + x + " " + (height * 0.68 + Math.sin(x / 80 + frame / 20) * 30); d += " L " + width + " " + height + " L 0 " + height + " Z"; return <path d={d} fill="rgba(3,169,244,0.55)" />; })()}</g>
      ) : null}
      {spec?.weather === "rain" ? (<g opacity={0.5}>{Array.from({ length: 60 }).map((_, i) => { const x = (i * 73) % width, y = (i * 137) % height; return <line key={i} x1={x} y1={y} x2={x - 10} y2={y + 40} stroke="#90caf9" strokeWidth={3} />; })}</g>) : null}
      {spec?.weather === "snow" ? (<g opacity={0.75}>{Array.from({ length: 50 }).map((_, i) => <circle key={i} cx={(i * 97) % width} cy={(i * 173) % height} r={4} fill="#ffffff" />)}</g>) : null}
      {spec?.weather === "fog" ? (<rect width={width} height={height} fill="#ffffff" opacity={0.15} />) : null}
    </svg>
  );
};
