// Pure (React-free) physics core shared by PhysicsSimulation.tsx (browser) and the ProductionDirector (Node, for
// collision-synced SFX placement). matter-js rigid bodies, verlet cloth, rope/chain, fracture shards.
import Matter from "matter-js";
import type { PhysicsSpec, RigidBody } from "../types";
import { FPS } from "../types";

export interface BodyFrame { x: number; y: number; angle: number }
export interface CollisionEvent { frame: number; x: number; y: number; speed: number; a: string; b: string }
export interface WorldSim {
  frames: Record<string, BodyFrame[]>;
  bodies: RigidBody[];
  collisions: CollisionEvent[];
  ropes: { x: number; y: number }[][];       // per frame: rope points
  w: number; h: number; frameCount: number;
}

const cache = new Map<string, WorldSim>();

export function simulateWorld(spec: PhysicsSpec, w: number, h: number, frameCount: number): WorldSim {
  const key = JSON.stringify([spec.gravity, spec.bodies, spec.walls, spec.rope, w, h, frameCount]);
  const hit = cache.get(key); if (hit) return hit;
  const { Engine, Bodies, Composite, Composites, Constraint, Events, Body } = Matter;
  const engine = Engine.create({ gravity: { x: 0, y: spec.gravity ?? 1.2, scale: 0.0016 } });
  const world = engine.world;
  const u = Math.min(w, h);
  const all = spec.bodies ?? [];
  const sim: WorldSim = { frames: {}, bodies: all, collisions: [], ropes: [], w, h, frameCount };
  const matter = new Map<string, Matter.Body>();
  const pending: RigidBody[] = [];
  const build = (b: RigidBody): Matter.Body => {
    const bw = b.w * u, bh = b.h * u;
    const opts = { isStatic: !!b.isStatic, restitution: b.restitution ?? 0.35, friction: 0.4, frictionAir: 0.004, label: b.id, angle: b.angle ?? 0 };
    const body = b.shape === "circle" ? Bodies.circle(b.x * w, b.y * h, bw / 2, opts)
      : b.shape === "poly" ? Bodies.polygon(b.x * w, b.y * h, 5, bw / 2, opts)
        : Bodies.rectangle(b.x * w, b.y * h, bw, bh, opts);
    if (b.vx || b.vy) Body.setVelocity(body, { x: (b.vx ?? 0) * u / FPS, y: (b.vy ?? 0) * u / FPS });
    return body;
  };
  for (const b of all) { if ((b.spawnAt ?? 0) <= 0) { const m = build(b); matter.set(b.id, m); Composite.add(world, m); } else pending.push(b); }
  if (spec.walls !== false) {
    const t = 80; const st = { isStatic: true, label: "wall", restitution: 0.3 };
    Composite.add(world, [Bodies.rectangle(w / 2, h * 0.9 + t / 2, w * 3, t, { ...st, label: "floor" }), Bodies.rectangle(-t / 2, h / 2, t, h * 3, st), Bodies.rectangle(w + t / 2, h / 2, t, h * 3, st)]);
  }
  let ropeBodies: Matter.Body[] = [];
  if (spec.rope) {
    const r = spec.rope; const links = Math.max(3, r.links);
    const group = Body.nextGroup(true);
    const chain = Composites.stack(r.ax * w, r.ay * h, links, 1, 0, 0, (x: number, y: number) => Bodies.circle(x, y, Math.max(3, u * 0.008), { collisionFilter: { group }, density: 0.002, frictionAir: 0.03 }));
    Composites.chain(chain, 0, 0, 0, 0, { stiffness: 0.9, length: Math.max(2, (Math.hypot((r.bx - r.ax) * w, (r.by - r.ay) * h)) / links * 0.9) });
    Composite.add(chain, Constraint.create({ bodyB: chain.bodies[0], pointA: { x: r.ax * w, y: r.ay * h }, pointB: { x: 0, y: 0 }, stiffness: 1, length: 0 }));
    Composite.add(chain, Constraint.create({ bodyB: chain.bodies[chain.bodies.length - 1], pointA: { x: r.bx * w, y: r.by * h }, pointB: { x: 0, y: 0 }, stiffness: 0.02, length: 0 }));
    Composite.add(world, chain); ropeBodies = chain.bodies;
    // lay the chain out along the anchor line so it starts taut, then it sags naturally
    ropeBodies.forEach((b, i) => Body.setPosition(b, { x: r.ax * w + ((r.bx - r.ax) * w) * (i / (links - 1)), y: r.ay * h + ((r.by - r.ay) * h) * (i / (links - 1)) }));
  }
  let frame = 0;
  Events.on(engine, "collisionStart", (ev: Matter.IEventCollision<Matter.Engine>) => {
    for (const p of ev.pairs) {
      const rel = Math.hypot(p.bodyA.velocity.x - p.bodyB.velocity.x, p.bodyA.velocity.y - p.bodyB.velocity.y);
      if (rel > 1.2 && p.bodyA.label !== "wall" || rel > 1.2) sim.collisions.push({ frame, x: p.collision.supports[0]?.x ?? p.bodyA.position.x, y: p.collision.supports[0]?.y ?? p.bodyA.position.y, speed: rel, a: p.bodyA.label, b: p.bodyB.label });
    }
  });
  for (const b of all) sim.frames[b.id] = [];
  for (frame = 0; frame < frameCount; frame++) {
    for (let i = pending.length - 1; i >= 0; i--) if (frame >= (pending[i].spawnAt ?? 0) * FPS) { const m = build(pending[i]); matter.set(pending[i].id, m); Composite.add(world, m); pending.splice(i, 1); }
    Engine.update(engine, 1000 / FPS);
    for (const b of all) { const m = matter.get(b.id); sim.frames[b.id].push(m ? { x: m.position.x, y: m.position.y, angle: m.angle } : { x: b.x * w, y: -9999, angle: 0 }); }
    if (ropeBodies.length) sim.ropes.push(ropeBodies.map((b) => ({ x: b.position.x, y: b.position.y })));
  }
  // merge near-duplicate collisions (same pair within 6 frames)
  const merged: CollisionEvent[] = [];
  for (const c of sim.collisions) { const last = merged.filter((m) => m.a === c.a && m.b === c.b).pop(); if (!last || c.frame - last.frame > 6) merged.push(c); }
  sim.collisions = merged;
  if (cache.size > 12) cache.clear();
  cache.set(key, sim);
  return sim;
}

// ----------------------------------------------------------------- verlet cloth
export interface ClothSim { frames: { x: number; y: number }[][]; cols: number; rows: number }
const clothCache = new Map<string, ClothSim>();
export function simulateCloth(c: NonNullable<PhysicsSpec["cloth"]>, w: number, h: number, frameCount: number): ClothSim {
  const key = JSON.stringify([c, w, h, frameCount]); const hit = clothCache.get(key); if (hit) return hit;
  const u = Math.min(w, h), cols = Math.max(3, c.cols), rows = Math.max(3, c.rows), gap = (c.size * u) / (cols - 1);
  const pts = Array.from({ length: cols * rows }, (_, i) => { const x = c.x * w + (i % cols) * gap - (c.size * u) / 2, y = c.y * h + Math.floor(i / cols) * gap; return { x, y, px: x, py: y, pin: Math.floor(i / cols) === 0 && (i % cols) % 2 === 0 }; });
  const frames: ClothSim["frames"] = [];
  for (let f = 0; f < frameCount; f++) {
    const t = f / FPS, wind = (c.wind ?? 0.6) * (0.5 + 0.5 * Math.sin(t * 1.7)) * 0.5 + Math.sin(t * 5.1) * 0.08 * (c.wind ?? 0.6);
    for (const p of pts) {
      if (p.pin) continue;
      const vx = (p.x - p.px) * 0.985, vy = (p.y - p.py) * 0.985; p.px = p.x; p.py = p.y;
      p.x += vx + wind * 0.6 * (u / 600); p.y += vy + 0.45 * (u / 900);
    }
    for (let it = 0; it < 5; it++) {
      const link = (a: number, b: number) => {
        const A = pts[a], B = pts[b], dx = B.x - A.x, dy = B.y - A.y, d = Math.hypot(dx, dy) || 1e-6, diff = (d - gap) / d * 0.5;
        if (!A.pin) { A.x += dx * diff; A.y += dy * diff; } if (!B.pin) { B.x -= dx * diff; B.y -= dy * diff; }
      };
      for (let r = 0; r < rows; r++) for (let q = 0; q < cols; q++) { const i = r * cols + q; if (q < cols - 1) link(i, i + 1); if (r < rows - 1) link(i, i + cols); }
    }
    frames.push(pts.map((p) => ({ x: p.x, y: p.y })));
  }
  const out = { frames, cols, rows }; clothCache.set(key, out); if (clothCache.size > 6) clothCache.clear(); return out;
}

// ----------------------------------------------------------------- fracture shards
export interface Shard { pts: [number, number][]; cx: number; cy: number; vx: number; vy: number; vr: number; shade: number }
export function makeShards(x: number, y: number, w: number, h: number, pieces: number, seed: (n: number) => number): Shard[] {
  const cols = Math.max(2, Math.round(Math.sqrt(pieces * (w / (h || 1))))), rows = Math.max(2, Math.round(pieces / cols));
  const grid: [number, number][][] = [];
  for (let r = 0; r <= rows; r++) { grid.push([]); for (let c = 0; c <= cols; c++) {
    const jx = r === 0 || r === rows || c === 0 || c === cols ? 0 : (seed(r * 31 + c) - 0.5) * (w / cols) * 0.7;
    const jy = r === 0 || r === rows || c === 0 || c === cols ? 0 : (seed(r * 17 + c * 5) - 0.5) * (h / rows) * 0.7;
    grid[r].push([x - w / 2 + (c / cols) * w + jx, y - h / 2 + (r / rows) * h + jy]); } }
  const shards: Shard[] = []; let n = 0;
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
    const a = grid[r][c], b = grid[r][c + 1], d = grid[r + 1][c], e = grid[r + 1][c + 1];
    for (const tri of (seed(r * 7 + c) > 0.5 ? [[a, b, e], [a, e, d]] : [[a, b, d], [b, e, d]])) {
      const cx = (tri[0][0] + tri[1][0] + tri[2][0]) / 3, cy = (tri[0][1] + tri[1][1] + tri[2][1]) / 3;
      const dx = cx - x, dy = cy - y, len = Math.hypot(dx, dy) || 1; n++;
      shards.push({ pts: tri.map(([px, py]) => [px - cx, py - cy] as [number, number]), cx, cy, vx: (dx / len) * (5 + seed(n) * 9), vy: (dy / len) * (5 + seed(n + 99) * 9) - 6, vr: (seed(n + 7) - 0.5) * 0.5, shade: seed(n + 3) * 0.4 - 0.2 });
    }
  }
  return shards;
}
