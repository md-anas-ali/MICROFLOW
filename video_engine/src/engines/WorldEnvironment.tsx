import React from "react";
import type { EnvironmentSpec } from "../types";

export const WorldEnvironment: React.FC<{ spec: EnvironmentSpec }> = ({ spec }) => {
  const bg = spec.palette[0] || "#FFE0B2";
  const mid = spec.palette[1] || "#4DB6AC";
  const accent = spec.palette[2] || "#FFF8E1";
  const night = spec.time_of_day === "night";

  return (
    <svg width="100%" height="100%" viewBox="0 0 1080 1920" style={{ position: "absolute", inset: 0 }}>
      <defs>
        <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={night ? "#0d1b2a" : bg} />
          <stop offset="100%" stopColor={night ? "#1b263b" : accent} />
        </linearGradient>
      </defs>
      <rect width="1080" height="1920" fill="url(#sky)" />
      {/* Sun / moon */}
      <circle cx={880} cy={280} r={70} fill={night ? "#e0e0e0" : "#ffd54f"} />
      {/* Far hills */}
      <path d="M 0 1200 Q 250 950 520 1180 T 1080 1120 L 1080 1920 L 0 1920 Z" fill={mid} opacity={0.55} />
      {/* Ground */}
      <rect y={1350} width={1080} height={570} fill={night ? "#1b2a1b" : "#7cb342"} opacity={0.85} />
      {/* Village huts / city blocks */}
      {spec.type === "village" || spec.type === "forest" ? (
        <g>
          <polygon points="120,1350 220,1230 320,1350" fill="#8d6e63" />
          <rect x={140} y={1350} width={160} height={120} fill="#a1887f" />
          <polygon points="620,1350 720,1250 820,1350" fill="#8d6e63" />
          <rect x={640} y={1350} width={160} height={120} fill="#a1887f" />
          {spec.type === "forest" ? <Forest /> : null}
        </g>
      ) : null}
      {spec.type === "city" ? <City /> : null}
      {spec.type === "road" ? <Road /> : null}
      {spec.type === "bridge" ? <Bridge /> : null}
      {/* Weather */}
      {spec.weather === "rain" ? <Rain /> : null}
      {spec.weather === "snow" ? <Snow /> : null}
      {spec.weather === "fog" ? <rect width={1080} height={1920} fill="#ffffff" opacity={0.18} /> : null}
    </svg>
  );
};

const Forest: React.FC = () => (
  <g>
    {[200, 400, 700, 900].map((x, i) => (
      <g key={i}>
        <rect x={x - 12} y={1180} width={24} height={180} fill="#5d4037" />
        <circle cx={x} cy={1140} r={70} fill="#2e7d32" />
      </g>
    ))}
  </g>
);

const City: React.FC = () => (
  <g>
    {[100, 260, 420, 580, 740, 900].map((x, i) => (
      <g key={i}>
        <rect x={x} y={900 + (i % 3) * 80} width={130} height={450 - (i % 3) * 80} fill="#546e7a" />
        {Array.from({ length: 4 }).map((_, r) =>
          Array.from({ length: 3 }).map((__, c) => (
            <rect key={`${r}-${c}`} x={x + 18 + c * 34} y={940 + (i % 3) * 80 + r * 70} width={18} height={26} fill="#ffe082" opacity={0.7} />
          ))
        )}
      </g>
    ))}
  </g>
);

const Road: React.FC = () => (
  <g>
    <rect y={1500} width={1080} height={260} fill="#424242" />
    {[0, 1, 2, 3, 4, 5].map((i) => (
      <rect key={i} x={i * 200 + 40} y={1620} width={100} height={16} fill="#ffffff" opacity={0.8} />
    ))}
  </g>
);

const Bridge: React.FC = () => (
  <g>
    <rect y={1400} width={1080} height={120} fill="#78909c" />
    {[100, 300, 500, 700, 900].map((x, i) => (
      <line key={i} x1={x} y1={1400} x2={x + 80} y2={1200} stroke="#b0bec5" strokeWidth={14} />
    ))}
    <line x1={0} y1={1200} x2={1080} y2={1200} stroke="#b0bec5" strokeWidth={18} />
  </g>
);

const Rain: React.FC = () => (
  <g opacity={0.5}>
    {Array.from({ length: 60 }).map((_, i) => {
      const x = (i * 73) % 1080;
      const y = (i * 137) % 1920;
      return <line key={i} x1={x} y1={y} x2={x - 10} y2={y + 40} stroke="#90caf9" strokeWidth={3} />;
    })}
  </g>
);

const Snow: React.FC = () => (
  <g opacity={0.7}>
    {Array.from({ length: 50 }).map((_, i) => (
      <circle key={i} cx={(i * 97) % 1080} cy={(i * 173) % 1920} r={4} fill="#ffffff" />
    ))}
  </g>
);
