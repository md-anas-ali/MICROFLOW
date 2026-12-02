export type AspectRatioMode = "9:16" | "16:9" | "1:1";
export type RenderQuality = "preview" | "draft" | "production";
export type VisualStyle = "2d_story" | "cartoon" | "explainer" | "documentary" | "whiteboard" | "infographic" | "map" | "motion_graphics";

export interface CharacterSpec {
  character_id: string;
  role?: "hero" | "friend" | "elder" | "female" | "child" | "crowd";
  outfit?: "panjabi" | "saree" | "shirt" | "jacket" | "jersey" | "uniform";
  x?: number; y?: number; scale?: number;
  facing?: "left" | "right";
  expression?: "neutral" | "happy" | "sad" | "angry" | "surprised" | "thinking";
  speaking?: boolean;
  gesture?: "pointing" | "explain" | "worried" | "happy" | "thinking" | "shock" | "cheer" | "idle";
  height?: number; skin_tone?: string; hair?: string;
}

export interface DialogueBubbleSpec {
  character_id: string; text: string;
  start_frame?: number; end_frame?: number; emotion?: string;
}

export interface EnvironmentSpec {
  env?: string;
  time_of_day?: "dawn" | "day" | "dusk" | "night";
  weather?: "clear" | "rain" | "fog" | "storm" | "snow";
  crowd?: boolean; palette?: string[];
}

export interface CameraSpec {
  move?: string; amount?: number;
  focus_target?: { x: number; y: number };
  dof?: number; grade?: string;
}

export interface PhysicsVfxSpec {
  rigid_bodies?: { type: string; x: number; y: number; w: number; h: number; vx?: number; vy?: number; mass?: number; restitution?: number }[];
  particles?: "none" | "smoke" | "sand" | "soil" | "dust" | "debris" | "snow" | "sparks" | "fire" | "lightning" | "explosion" | "ocean";
  weather_fx?: string;
}

export interface TypographySpec {
  location_pin?: { text: string; x: number; y: number };
  badge_text?: string; text_3d?: string;
  font?: "NotoSansBengali-Bold" | "HindSiliguri-Bold";
}

export interface EduGraphicsSpec {
  map_route?: { from: [number, number]; to: [number, number]; icon?: string };
  diagram?: { kind: string; data?: any };
  chart?: { kind: "bar" | "line" | "pie"; data: number[] };
  timeline?: { label: string }[];
}

export interface CompositionSpec {
  transition?: "cut" | "fade" | "slide" | "wipe" | "zoom" | "whip_pan" | "morph" | "match_cut";
  layout_mode?: "full" | "split" | "pip" | "flashback";
}

export interface AudioSyncSpec {
  reverb_preset?: "indoor_room" | "outdoor_street" | "bridge_echo" | "none";
  sfx_cues?: { frame: number; name: string }[];
  loudness_lufs?: number; beat_bpm?: number;
}

export interface PacingSpec {
  tension?: number; beat_sync?: boolean;
  shot_type?: "establishing" | "wide" | "medium" | "close" | "cutaway";
  shot_duration?: number;
}

export interface WordTimestamp { word: string; start: number; end: number }

export interface ScenePayload {
  idx: number; total?: number;
  voice?: string; voiceSrtSafe?: string; voiceTts?: string;
  emphasis?: string; card_title?: string; card_value?: string;
  hook_text?: string; look_id?: string; grade?: string; cap_color?: string;
  camera_motion?: string; scene_emotion?: string; sfx_prompt?: string;
  vector_scene?: any; words?: WordTimestamp[];
  durationSec?: number; aspectRatio?: AspectRatioMode; quality?: RenderQuality;
  style?: VisualStyle; audioPath?: string; sfxPath?: string;
  characters?: CharacterSpec[]; dialogue_bubbles?: DialogueBubbleSpec[];
  environment?: EnvironmentSpec; camera?: CameraSpec;
  physics_vfx?: PhysicsVfxSpec; typography?: TypographySpec;
  edu_graphics?: EduGraphicsSpec; composition?: CompositionSpec;
  audio_sync?: AudioSyncSpec; pacing?: PacingSpec;
}
