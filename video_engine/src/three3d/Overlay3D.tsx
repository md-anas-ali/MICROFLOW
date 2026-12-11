import React from "react";
import { clamp01, formatBn, toBnDigits, windowOpacity, EASE } from "./director.mjs";
import type { Program3D } from "./types3d";
import type { Runtime } from "./sandbox.mjs";

const FONT = "'X3DBangla','Noto Sans Bengali','Hind Siliguri','Noto Sans',sans-serif";

/** Crisp 2D layer on top of the WebGL picture: callouts with leader lines pinned to 3D anchors, number counters, captions.
 *  (Bangla text is shaped by the browser here; it never goes through a WebGL texture.) */
export const Overlay3D: React.FC<{ P: Program3D; rt: Runtime; t: number }> = ({ P, rt, t }) => {
  const W = P.w, H = P.h, k = W / 1080, accent = P.palette.accent || "#38bdf8", accent2 = P.palette.accent2 || "#fb923c";

  const callouts = P.callouts.map((c) => {
    const op = windowOpacity(t, c.from, c.to, 0.35, 0.3);
    const s = rt.screen[c.anchor];
    if (op <= 0 || !s || !s.visible) return null;
    const draw = EASE.out(clamp01((t - c.from) / 0.55));
    const bw = W * 0.4, bh = (c.sub ? 150 : 100) * k;
    let side = c.side;
    if (side === "right" && s.x + W * 0.1 + bw > W * 0.97) side = "left";
    if (side === "left" && s.x - W * 0.1 - bw < W * 0.03) side = "right";
    const bx = side === "right" ? Math.min(W * 0.97 - bw, s.x + W * 0.1) : Math.max(W * 0.03, s.x - W * 0.1 - bw);
    const by = Math.max(H * 0.1, Math.min(H * 0.7 - bh, s.y - bh * 1.15));
    const ex = side === "right" ? bx : bx + bw, ey = by + bh * 0.5, dir = side === "right" ? 1 : -1;
    const col = c.color || accent;
    return (
      <g key={c.id} opacity={op}>
        <path d={`M ${s.x} ${s.y} L ${ex - dir * 36 * k} ${ey} L ${ex} ${ey}`} fill="none" stroke={col} strokeWidth={3 * k} strokeLinecap="round" strokeLinejoin="round" pathLength={1} strokeDasharray={1} strokeDashoffset={1 - draw} style={{ filter: `drop-shadow(0 0 ${6 * k}px ${col})` }} />
        <circle cx={s.x} cy={s.y} r={(9 + 4 * Math.sin(t * 6)) * k} fill="none" stroke={col} strokeWidth={2.5 * k} />
        <circle cx={s.x} cy={s.y} r={5 * k} fill={col} />
        <foreignObject x={bx} y={by} width={bw} height={bh} style={{ overflow: "visible" }}>
          <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", justifyContent: "center", alignItems: side === "right" ? "flex-start" : "flex-end", fontFamily: FONT, opacity: draw, transform: `translateX(${(1 - draw) * 24 * dir * k}px)` }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 * k, flexDirection: side === "right" ? "row" : "row-reverse" }}>
              {c.n ? <div style={{ minWidth: 52 * k, height: 52 * k, borderRadius: "50%", background: col, color: "#04121a", fontWeight: 900, fontSize: 32 * k, display: "flex", alignItems: "center", justifyContent: "center" }}>{toBnDigits(c.n)}</div> : null}
              <div style={{ color: "#fff", fontWeight: 800, fontSize: 46 * k, lineHeight: 1.2, textShadow: "0 3px 14px rgba(0,0,0,0.85)", textAlign: side === "right" ? "left" : "right" }}>{c.title}</div>
            </div>
            {c.sub ? <div style={{ color: col, fontWeight: 600, fontSize: 32 * k, marginTop: 6 * k, lineHeight: 1.25, textShadow: "0 2px 10px rgba(0,0,0,0.85)", textAlign: side === "right" ? "left" : "right" }}>{c.sub}</div> : null}
          </div>
        </foreignObject>
      </g>
    );
  });

  const counters = P.counters.map((c) => {
    const op = windowOpacity(t, c.from, c.to, 0.3, 0.3);
    if (op <= 0) return null;
    const e = EASE.out(clamp01((t - c.from) / 1.4));
    const txt = c.count && typeof c.value === "number" ? formatBn(c.value * e) : (c.text ?? "");
    const col = c.color || "#ffffff";
    return (
      <div key={c.id} style={{ position: "absolute", left: 0, right: 0, top: H * c.y, display: "flex", flexDirection: "column", alignItems: "center", opacity: op, transform: `translateY(${(1 - EASE.out(clamp01((t - c.from) / 0.4))) * 30 * k}px) scale(${0.92 + 0.08 * e})`, fontFamily: FONT }}>
        <div style={{ color: col, fontWeight: 900, fontSize: 150 * k, lineHeight: 1.05, letterSpacing: 2 * k, textShadow: `0 0 ${40 * k}px rgba(255,255,255,0.35), 0 6px 24px rgba(0,0,0,0.8)` }}>{txt}</div>
        {c.label ? <div style={{ marginTop: 10 * k, color: accent, fontWeight: 700, fontSize: 44 * k, textShadow: "0 2px 12px rgba(0,0,0,0.9)" }}>{c.label}</div> : null}
        {c.sub ? <div style={{ marginTop: 4 * k, color: "#cfe9f5", fontWeight: 500, fontSize: 32 * k, textShadow: "0 2px 12px rgba(0,0,0,0.9)" }}>{c.sub}</div> : null}
      </div>
    );
  });

  const sub = P.subs.find((s) => t >= s.start && t <= s.end + 0.05);
  const fs = Math.round(W * 0.056), kw = new Set(P.keywords || []);
  const isKw = (w: string) => { const b = w.replace(/[।,?!.…]/g, ""); for (const x of kw) if (b.includes(x) || x.includes(b)) return b.length > 1; return false; };

  return (
    <>
      <div style={{ position: "absolute", inset: 0, pointerEvents: "none", background: `radial-gradient(ellipse at 50% 45%, rgba(0,0,0,0) 55%, rgba(0,0,0,${P.post.vignette ?? 0.45}) 100%), linear-gradient(to top, rgba(0,0,0,0.5), rgba(0,0,0,0) 26%)` }} />
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ position: "absolute", inset: 0, overflow: "visible" }}>{callouts}</svg>
      {counters}
      {P.brand ? <div style={{ position: "absolute", left: 36 * k, top: 40 * k, color: "#fff", opacity: 0.85, fontFamily: FONT, fontWeight: 700, fontSize: 30 * k, textShadow: "0 2px 8px rgba(0,0,0,0.8)" }}>{P.brand}</div> : null}
      {sub && (
        <div style={{ position: "absolute", left: "5%", right: "5%", bottom: H * 0.085, display: "flex", justifyContent: "center" }}>
          <div style={{ background: "rgba(8,14,20,0.72)", borderRadius: 30 * k, padding: `${14 * k}px ${30 * k}px`, fontFamily: FONT, fontSize: fs, fontWeight: 800, lineHeight: 1.4, textAlign: "center", color: "#fff", maxWidth: "100%", boxShadow: "0 8px 30px rgba(0,0,0,0.45)" }}>
            {sub.words.map((w, i) => {
              const on = t >= w.start && t <= w.end;
              return <span key={i} style={{ color: isKw(w.w) ? accent2 : "#fff", marginRight: fs * 0.2, display: "inline-block", transform: on ? "scale(1.06)" : "none", opacity: t >= w.start - 0.02 ? 1 : 0.55 }}>{w.w}</span>;
            })}
          </div>
        </div>
      )}
    </>
  );
};
