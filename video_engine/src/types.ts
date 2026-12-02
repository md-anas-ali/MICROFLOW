export type Aspect = "9:16" | "16:9" | "1:1";

export interface ScenePayload {
  scene_id: string;
  aspect: Aspect;
  duration_frames: number;
  fps: number;
  style: string;
  environment: EnvironmentSpec;
  characters: CharacterSpec[];
  camera: CameraSpec;
  physics: PhysicsSpec;
  typography: TypographySpec;
  edu_graphics: EduGraphicSpec;
  composition: CompositionSpec;
  audio_sync: AudioSyncSpec;
  pacing: PacingSpec;
  dialogue: DialogueLine[];
  captions: CaptionLine[];
  /** Optional: pre-computed word timestamps from Edge TTS/ElevenLabs */
  word_timestamps?: { word: string; start: number; end: number }[];
}

export interface EnvironmentSpec {
  type: "village" | "city" | "room" | "road" | "bridge" | "forest" | "mountain" | "station" | "airport" | "crowd" | "weather";
  time_of_day: "dawn" | "day" | "dusk" | "night";
  season: "spring" | "summer" | "monsoon" | "autumn" | "winter";
  weather: "clear" | "rain" | "fog" | "storm" | "snow";
  palette: string[];
}

export interface CharacterSpec {
  id: string;
  name: string;
  role: "hero" | "friend" | "elder" | "child" | "crowd";
  outfit: "panjabi" | "saree" | "shirt" | "jacket" | "jersey" | "uniform";
  height: number;
  skin_tone: string;
  hair: string;
}

export interface CameraSpec {
  shots: { frame: number; type: "wide" | "medium" | "close" | "extreme_close" | "tracking" | "dolly" }[];
  dof: number;
  parallax: number;
  lens: "35mm" | "50mm" | "85mm" | "anamorphic";
  grade: "warm_peach" | "teal_calm" | "indigo_modern" | "sunny_yellow" | "forest_green" | "rose_pop";
}

export interface PhysicsSpec {
  enabled: boolean;
  bodies: { type: "box" | "circle" | "polygon"; x: number; y: number; w: number; h: number; vx: number; vy: number; mass: number; restitution: number }[];
  cloth: boolean;
  rope: boolean;
  particles: "none" | "smoke" | "sand" | "dust" | "snow" | "debris" | "fire" | "lightning" | "explosion";
  fluid: boolean;
}

export interface TypographySpec {
  font: "NotoSansBengali-Bold" | "HindSiliguri-Bold";
  headline: string;
  subheadline: string;
  keyword: string;
  caption_style: "pill" | "neon" | "comic";
}

export interface EduGraphicSpec {
  type: "diagram" | "timeline" | "map" | "chart" | "none";
  data: unknown;
}

export interface CompositionSpec {
  transition: "cut" | "fade" | "slide" | "wipe";
  pip: boolean;
  split_screen: boolean;
  flashback: boolean;
}

export interface AudioSyncSpec {
  beat_bpm: number;
  reverb: "indoor" | "street" | "bridge" | "none";
  sfx: { frame: number; name: string }[];
  loudness_lufs: number;
}

export interface PacingSpec {
  suspense: number; // 0..1
  tension_curve: "flat" | "rise" | "spike" | "wave";
}

export interface DialogueLine {
  character_id: string;
  text: string;
  start_frame: number;
  end_frame: number;
  emotion: string;
}

export interface CaptionLine {
  text: string;
  start_frame: number;
  end_frame: number;
  keyword?: string;
}
