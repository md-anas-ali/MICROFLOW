import fs from "node:fs";
import type { ScenePayload } from "../types/studio";

export interface SceneLayout {
  cardsTop: number; stageMid: number;
  captionsTop: number; captionsBottom: number;
  safeLeft: number; safeRight: number; safeTop: number; safeBottom: number;
  characterZone: { x0: number; x1: number; y0: number; y1: number };
}

export function planSceneLayout(o: { width: number; height: number; payload: ScenePayload }): SceneLayout {
  const { width, height } = o;
  const isShort = o.payload.aspectRatio !== "16:9";
  return {
    cardsTop: Math.round(height * 0.10),
    stageMid: Math.round(height * (isShort ? 0.42 : 0.52)),
    captionsTop: Math.round(height * 0.78),
    captionsBottom: Math.round(height * 0.94),
    safeLeft: Math.round(width * 0.05), safeRight: Math.round(width * 0.95),
    safeTop: Math.round(height * 0.05), safeBottom: Math.round(height * 0.95),
    characterZone: {
      x0: Math.round(width * 0.10), x1: Math.round(width * 0.90),
      y0: Math.round(height * 0.30), y1: Math.round(height * 0.75),
    },
  };
}

export function validateContinuityAndGeometry(p: ScenePayload): { ok: boolean; errors: string[] } {
  const errors: string[] = [];
  const seen = new Set<string>();
  for (const c of p.characters || []) {
    if (!c.character_id) errors.push("character missing character_id");
    if (seen.has(c.character_id)) errors.push("duplicate character_id " + c.character_id);
    seen.add(c.character_id);
    if (typeof c.x === "number" && (c.x < 0 || c.x > 1)) errors.push("character x out of range");
    if (typeof c.y === "number" && (c.y < 0 || c.y > 1)) errors.push("character y out of range");
  }
  for (const d of p.dialogue_bubbles || []) {
    if (!seen.has(d.character_id)) errors.push("dialogue for unknown character " + d.character_id);
  }
  return { ok: errors.length === 0, errors };
}

export function writeQaReport(sceneIdx: number | string, outDir: string, report: Record<string, unknown>) {
  try {
    fs.mkdirSync(outDir, { recursive: true });
    fs.writeFileSync(outDir + "/qa_report_scene_" + sceneIdx + ".json", JSON.stringify(report, null, 2));
  } catch {}
}

export function adaptiveQualityOptimizer(q: string): { crf: number; concurrency: number } {
  if (q === "preview") return { crf: 23, concurrency: 4 };
  if (q === "draft") return { crf: 20, concurrency: 3 };
  return { crf: 16, concurrency: 2 };
}
