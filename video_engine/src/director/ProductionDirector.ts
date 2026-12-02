import type { ScenePayload, DialogueLine, CaptionLine } from "../types";

export interface CueState {
  activeSpeaker: string | null;
  viseme: number;
  keywords: string[];
  suspense: number;
}

export class ProductionDirector {
  private payload: ScenePayload;

  constructor(payload: ScenePayload) {
    this.payload = payload;
  }

  cuesForFrame(frame: number): CueState {
    const activeDialogue = this.payload.dialogue.find(
      (d) => frame >= d.start_frame && frame <= d.end_frame
    );
    const activeSpeaker = activeDialogue ? activeDialogue.character_id : null;

    // Viseme: simple mouth-open oscillation driven by audio envelope if timestamps exist
    const viseme = activeSpeaker
      ? 0.25 + 0.75 * Math.abs(Math.sin(frame / 3.2))
      : 0.12;

    const caption = this.payload.captions.find(
      (c) => frame >= c.start_frame && frame <= c.end_frame
    );
    const keywords = caption?.keyword ? [caption.keyword] : [];

    // Suspense timing: slow build then release
    const t = frame / Math.max(1, this.payload.duration_frames);
    const suspense =
      this.payload.pacing.tension_curve === "rise"
        ? Math.min(1, t * 1.3)
        : this.payload.pacing.tension_curve === "spike"
        ? Math.max(0, 1 - Math.abs(t - 0.8) * 4)
        : this.payload.pacing.suspense;

    return { activeSpeaker, viseme, keywords, suspense };
  }
}
