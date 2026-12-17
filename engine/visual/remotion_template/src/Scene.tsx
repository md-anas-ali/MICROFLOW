import React from 'react';
import {AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig, Easing} from 'remotion';

export type Item = {label: string; value: number};
export type Word = {w: string; start: number; end: number};
export type SceneProps = {
  kind: 'bar_chart' | 'line_chart' | 'counter' | 'steps' | 'compare' | 'formula' | 'title' | 'kinetic_text';
  title: string;
  unit: string;
  items: Item[];
  steps: string[];
  text: string;
  caption: string;
  number: number | null;
  words?: Word[];
  palette: {bg: string; accent: string; accent2: string; ink: string};
  font: string;
  fps: number;
  width: number;
  height: number;
  durationInFrames: number;
};

export const defaultProps: SceneProps = {
  kind: 'title', title: 'Title', unit: '', items: [], steps: [], text: '', caption: '', number: null,
  palette: {bg: '#0b1020', accent: '#38bdf8', accent2: '#fb923c', ink: '#ffffff'},
  font: 'Noto Sans', fps: 30, width: 1080, height: 1920, durationInFrames: 150,
};

const BASE_W = 1080, BASE_H = 1920;            // everything is laid out on a 1080 x 1920 canvas and scaled to the real size
const COLORS = ['#38bdf8', '#fb923c', '#a3e635', '#f472b6', '#facc15', '#60a5fa'];
const fmt = (v: number, unit: string) => (Math.abs(v - Math.round(v)) < 1e-9 ? Math.round(v).toLocaleString('en-US') : v.toFixed(1)) + unit;

const useIn = (delay: number, dur = 18) => {
  const f = useCurrentFrame();
  return interpolate(f, [delay, delay + dur], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.out(Easing.cubic)});
};

const Backdrop: React.FC<{p: SceneProps}> = ({p}) => {
  const f = useCurrentFrame();
  const t = f / p.fps;
  return (
    <AbsoluteFill style={{background: `linear-gradient(180deg, ${p.palette.bg} 0%, #05070f 100%)`}}>
      {[0, 1, 2].map((k) => (
        <div key={k} style={{
          position: 'absolute', width: 700, height: 700, borderRadius: 700,
          left: 100 + 380 * Math.sin(t * 0.5 + k * 2.1), top: 300 + 520 * Math.cos(t * 0.4 + k * 1.7) + k * 380,
          background: k % 2 ? p.palette.accent2 : p.palette.accent, opacity: 0.12, filter: 'blur(120px)',
        }} />
      ))}
    </AbsoluteFill>
  );
};

const Heading: React.FC<{p: SceneProps}> = ({p}) => {
  const a = useIn(0);
  return p.title ? (
    <div style={{position: 'absolute', top: 150, left: 60, right: 60, textAlign: 'center', fontSize: 92, fontWeight: 800, color: p.palette.ink,
      opacity: a, transform: `translateY(${(1 - a) * -40}px)`}}>{p.title}</div>
  ) : null;
};

const Caption: React.FC<{p: SceneProps}> = ({p}) => {
  const a = useIn(Math.round(p.fps * 1.6));
  return p.caption ? (
    <div style={{position: 'absolute', top: 1430, left: 60, right: 60, textAlign: 'center', fontSize: 52, color: p.palette.accent2, opacity: a}}>{p.caption}</div>
  ) : null;
};

const Bars: React.FC<{p: SceneProps; two?: boolean}> = ({p, two}) => {
  const items = p.items.slice(0, two ? 2 : 6);
  const vmax = Math.max(...items.map((i) => Math.abs(i.value)), 1e-9);
  const f = useCurrentFrame();
  const W = 960, H = 760, gap = 28, bw = (W - gap * (items.length - 1)) / items.length;
  return (
    <div style={{position: 'absolute', left: 60, top: 420, width: W, height: H + 150}}>
      {items.map((it, k) => {
        const grow = spring({frame: f - k * 6, fps: p.fps, config: {damping: 14, stiffness: 90}});
        const h = Math.max(14, (H * Math.abs(it.value)) / vmax) * grow;
        return (
          <div key={k} style={{position: 'absolute', left: k * (bw + gap), width: bw, bottom: 100, height: h, background: two ? COLORS[k] : COLORS[k % COLORS.length], borderRadius: 18}}>
            <div style={{position: 'absolute', top: -78, width: '100%', textAlign: 'center', fontSize: 62, fontWeight: 700, color: p.palette.ink, opacity: grow}}>{fmt(it.value, p.unit)}</div>
            <div style={{position: 'absolute', bottom: -92, width: '100%', textAlign: 'center', fontSize: 44, color: p.palette.ink, opacity: grow}}>{it.label}</div>
          </div>
        );
      })}
    </div>
  );
};

const Line: React.FC<{p: SceneProps}> = ({p}) => {
  const items = p.items.slice(0, 8);
  const vs = items.map((i) => i.value);
  const lo = Math.min(...vs), span = Math.max(...vs) - lo || 1;
  const W = 900, H = 700, n = items.length;
  const pts = items.map((it, k) => [(W * k) / Math.max(1, n - 1), H - (H * (it.value - lo)) / span] as [number, number]);
  const d = pts.map((q, k) => `${k ? 'L' : 'M'}${q[0]},${q[1]}`).join(' ');
  const draw = useIn(4, Math.round(p.fps * 2.2));
  return (
    <svg style={{position: 'absolute', left: 90, top: 440}} width={W + 40} height={H + 160} viewBox={`-20 -40 ${W + 40} ${H + 160}`}>
      <path d={d} fill="none" stroke={p.palette.accent} strokeWidth={14} strokeLinecap="round" strokeLinejoin="round"
        pathLength={1} strokeDasharray={1} strokeDashoffset={1 - draw} />
      {pts.map((q, k) => (
        <g key={k} opacity={draw * n > k ? 1 : 0}>
          <circle cx={q[0]} cy={q[1]} r={16} fill={p.palette.accent2} />
          {(k === 0 || k === n - 1 || k === Math.floor(n / 2)) && (
            <text x={q[0]} y={H + 70} textAnchor="middle" fontSize={40} fill={p.palette.ink} fontFamily={p.font}>{items[k].label}</text>
          )}
        </g>
      ))}
      {draw > 0.98 && <text x={pts[n - 1][0]} y={pts[n - 1][1] - 36} textAnchor="end" fontSize={64} fontWeight={700} fill={p.palette.accent2} fontFamily={p.font}>{fmt(vs[n - 1], p.unit)}</text>}
    </svg>
  );
};

const Counter: React.FC<{p: SceneProps}> = ({p}) => {
  const f = useCurrentFrame();
  const target = p.number ?? 0;
  const t = interpolate(f, [4, p.fps * 2.6], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.out(Easing.cubic)});
  const pop = spring({frame: f - p.fps * 2.6, fps: p.fps, config: {damping: 8}});
  return (
    <div style={{position: 'absolute', top: 640, left: 0, right: 0, textAlign: 'center', fontSize: 220, fontWeight: 800, color: p.palette.accent,
      transform: `scale(${1 + 0.06 * pop})`}}>{fmt(target * t, p.unit)}</div>
  );
};

const Steps: React.FC<{p: SceneProps}> = ({p}) => {
  const f = useCurrentFrame();
  const steps = p.steps.slice(0, 5);
  const each = Math.max(8, Math.min(p.fps * 1.2, (p.durationInFrames * 0.6) / steps.length));
  return (
    <div style={{position: 'absolute', left: 90, right: 90, top: 440}}>
      {steps.map((s, k) => {
        const a = interpolate(f, [k * each, k * each + 14], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});
        return (
          <div key={k} style={{display: 'flex', alignItems: 'center', gap: 36, marginBottom: 64, opacity: a, transform: `translateX(${(1 - a) * 80}px)`}}>
            <div style={{width: 110, height: 110, borderRadius: 110, background: p.palette.accent, color: p.palette.bg, fontSize: 64, fontWeight: 800,
              display: 'flex', alignItems: 'center', justifyContent: 'center', flex: 'none'}}>{k + 1}</div>
            <div style={{fontSize: 62, color: p.palette.ink, lineHeight: 1.2}}>{s}</div>
          </div>
        );
      })}
    </div>
  );
};

const Formula: React.FC<{p: SceneProps}> = ({p}) => {
  const a = useIn(6, 24);
  return (
    <div style={{position: 'absolute', left: 90, right: 90, top: 560, padding: 70, textAlign: 'center', fontSize: 120, fontWeight: 700, color: p.palette.ink,
      border: `10px solid ${p.palette.accent}`, borderRadius: 48, opacity: a, transform: `scale(${0.92 + 0.08 * a})`}}>{p.text || p.title}</div>
  );
};

const BigTitle: React.FC<{p: SceneProps}> = ({p}) => {
  const a = useIn(2, 22), b = useIn(16, 22);
  return (
    <div style={{position: 'absolute', left: 70, right: 70, top: 620, textAlign: 'center'}}>
      <div style={{fontSize: 130, fontWeight: 800, color: p.palette.ink, opacity: a, transform: `translateY(${(1 - a) * 50}px)`}}>{p.title || p.text}</div>
      <div style={{height: 14, width: 560 * b, margin: '40px auto', background: p.palette.accent, borderRadius: 14}} />
      {p.title && p.text ? <div style={{fontSize: 66, color: p.palette.accent2, opacity: b}}>{p.text}</div> : null}
    </div>
  );
};

// Kinetic subtitles: the narration words pop in time with the voice (word timings come from the TTS stage).
const Kinetic: React.FC<{p: SceneProps}> = ({p}) => {
  const f = useCurrentFrame();
  const {fps} = useVideoConfig();
  const t = f / fps;
  const words = p.words && p.words.length ? p.words : (p.text || p.title).split(/\s+/).map((w, k, a) => ({w, start: (k / a.length) * (p.durationInFrames / fps), end: ((k + 1) / a.length) * (p.durationInFrames / fps)}));
  const CH = 4;
  const chunks: Word[][] = [];
  for (let i = 0; i < words.length; i += CH) chunks.push(words.slice(i, i + CH));
  let cur = chunks.findIndex((c) => t >= c[0].start && t <= c[c.length - 1].end + 0.25);
  if (cur < 0) cur = Math.max(0, chunks.findIndex((c) => t < c[0].start) - 1);
  if (cur < 0) cur = chunks.length - 1;
  const chunk = chunks[cur] ?? [];
  return (
    <div style={{position: 'absolute', left: 60, right: 60, top: 560, textAlign: 'center', display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: '10px 34px'}}>
      {chunk.map((w, k) => {
        const s = spring({frame: f - Math.round(w.start * fps), fps, config: {damping: 10, stiffness: 160}});
        const active = t >= w.start && t <= w.end;
        return (
          <span key={`${cur}-${k}`} style={{fontSize: 140, fontWeight: 800, color: active ? p.palette.accent2 : p.palette.ink,
            opacity: t >= w.start - 0.05 ? 1 : 0.18, transform: `scale(${active ? 0.9 + 0.2 * s : 1})`, display: 'inline-block'}}>{w.w}</span>
        );
      })}
    </div>
  );
};

export const SceneView: React.FC<SceneProps> = (props) => {
  const p = {...defaultProps, ...props};
  const {width, height} = useVideoConfig();
  const s = Math.min(width / BASE_W, height / BASE_H);
  const body = (() => {
    switch (p.kind) {
      case 'bar_chart': return <Bars p={p} />;
      case 'compare': return <Bars p={p} two />;
      case 'line_chart': return <Line p={p} />;
      case 'counter': return <Counter p={p} />;
      case 'steps': return <Steps p={p} />;
      case 'formula': return <Formula p={p} />;
      case 'kinetic_text': return <Kinetic p={p} />;
      default: return <BigTitle p={p} />;
    }
  })();
  const showHeading = !['title', 'kinetic_text'].includes(p.kind);
  return (
    <AbsoluteFill style={{fontFamily: `'${p.font}', 'Noto Sans', sans-serif`}}>
      <Backdrop p={p} />
      <div style={{width: BASE_W, height: BASE_H, transform: `scale(${s})`, transformOrigin: 'top left', position: 'absolute', left: 0, top: 0}}>
        {showHeading && <Heading p={p} />}
        {body}
        {showHeading && <Caption p={p} />}
      </div>
    </AbsoluteFill>
  );
};
