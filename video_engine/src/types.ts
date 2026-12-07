// Shared types for the MicroFlow Universal Studio engine. Everything the workflow's Model Controller can direct
// is described here; the ProductionDirector normalises raw payloads into exactly these shapes before rendering.

export const FPS = 30;
export type Aspect = "9:16" | "16:9" | "1:1";
export const ASPECTS: Aspect[] = ["9:16", "16:9", "1:1"];
export const DIMS: Record<Aspect, { w: number; h: number }> = {
  "9:16": { w: 1080, h: 1920 },
  "16:9": { w: 1920, h: 1080 },
  "1:1": { w: 1080, h: 1080 },
};
export type Mode =
  | "2d_story" | "cartoon" | "explainer" | "documentary"
  | "whiteboard" | "infographic" | "map" | "motion_graphics";
export const MODES: Mode[] = [
  "2d_story", "cartoon", "explainer", "documentary", "whiteboard", "infographic", "map", "motion_graphics",
];

export type Role = "hero" | "friend" | "elder" | "female" | "child";
export type Outfit = "panjabi" | "saree" | "shirt" | "jacket" | "jersey" | "uniform";
export type Expression =
  | "neutral" | "happy" | "worried" | "surprised" | "sad" | "angry" | "thinking" | "scared";
export type Action = "idle" | "walk" | "run" | "sit" | "point" | "wave" | "talk" | "cheer";
export type Gesture = "open" | "point" | "fist" | "wave" | "thumbs_up" | "count" | "pinch";
export type Viseme = "sil" | "aa" | "ee" | "oo" | "eh" | "ow" | "mbp" | "fv" | "tdn" | "sh";

export interface CharacterSpec {
  id: string;                 // persistent identity (character_id): same id => same face, hair, skin, build in every scene
  role: Role;
  outfit: Outfit;
  x: number;                  // 0..1 stage position
  y: number;                  // 0.6..0.95 (feet line)
  scale: number;
  height?: number;            // metres, default by role (proportion scaling)
  facing: 1 | -1;
  expression: Expression;
  speaking: boolean;
  walking: boolean;
  action?: Action;
  gesture?: Gesture;
  gazeTarget?: string;        // character id | "camera" | "x,y"
  walkTo?: [number, number];  // destination x,y while walking/running
  group?: string;             // choreography group id
  gender?: "male" | "female";
  name?: string;
}

export interface BubbleSpec {
  text: string;
  speaker: string;
  side: "left" | "right" | "up" | "down";
  at?: number;                // seconds
  until?: number;
  tone?: "say" | "shout" | "whisper" | "think";
}

export interface DialogueLine {
  speaker: string;
  text: string;
  start: number;              // seconds in the scene audio
  end: number;
  emotion?: string;
  gender?: "male" | "female";
}

export interface WordTiming { start: number; end: number; text: string }

export interface GroupChoreo {
  id: string;
  formation: "line" | "circle" | "vee" | "cluster" | "conversation" | "march";
  cx: number; cy: number; spread: number;
  members: string[];
  arriveAt?: number;
}

export interface EnvSpec {
  set:
    | "village" | "dhaka" | "city" | "room" | "road" | "highway" | "bridge" | "forest" | "mountain"
    | "railway" | "airport" | "historic" | "ocean" | "space" | "abstract" | "lab" | "field";
  timeOfDay: "dawn" | "day" | "dusk" | "night";
  timeTo?: "dawn" | "day" | "dusk" | "night";     // day-to-night shift across the scene
  season?: "summer" | "monsoon" | "autumn" | "winter" | "spring";
  weather: "none" | "fog" | "rain" | "snow" | "fire" | "sparks" | "ocean_waves" | "storm";
  weatherTo?: EnvSpec["weather"];                  // weather transition target
  crowd?: number;                                  // 0..80 people
  traffic?: number;                                // 0..20 vehicles
  furniture?: string[];                            // interior: sofa, table, bed, shelf, window, fan, lamp
  landmark?: "lalbagh" | "sixty_dome" | "shaheed_minar" | "dome" | "minaret" | "gate";
  bridgeProgress?: [number, number];               // construction 0..1 from..to
  vehicle?: "train" | "plane" | "bus" | "car";
}

export interface MapSpec {
  region: "world" | "bangladesh";
  route?: { from: [number, number]; to: [number, number]; vehicle: "bus" | "plane" | "train" | "car" };
  highlight?: string[];       // country names to fill
  satellite?: boolean;
  label?: string;
  pins?: { lon: number; lat: number; label: string }[];
}

export interface CameraCut { at: number; focus?: [number, number]; zoom?: number; framing?: Framing; rotate?: number }
export type Framing = "extreme_wide" | "wide" | "medium" | "close_up" | "extreme_close_up";
export interface CameraSpec {
  move: "zoom_in" | "zoom_out" | "pan_left" | "pan_right" | "pan_up" | "pan_down" | "hold" | "orbit" | "handheld";
  amount: number;
  cuts?: CameraCut[];                 // multi-camera cuts
  follow?: string;                    // subject id to track
  focusSubject?: string;              // depth-of-field focus target (character id)
  dofBlur?: number;                   // px blur at max defocus
  focusPull?: { from: number; to: number; at: number; dur: number }; // depth 0..1
  anamorphic?: number;                // 0..1
  parallax?: number;                  // 0..1
  trail?: number;                     // motion trail ghosts 0..8
  chromatic?: number;                 // px
  lut?: "neutral" | "warm" | "cool" | "teal_orange" | "noir" | "sad" | "joy" | "tension" | "dream" | "auto";
  exposure?: number;                  // EV offset
  exposureTo?: number;
  vignette?: number;
  grain?: number;                     // 0 default: crystal-clear 2D
  shake?: number;
  reflections?: boolean;
}

export interface RigidBody {
  id: string;
  shape: "box" | "circle" | "poly";
  x: number; y: number;               // 0..1 stage
  w: number; h: number;               // fraction of min(stage)
  color: string;
  isStatic?: boolean;
  restitution?: number;
  vx?: number; vy?: number;
  label?: string;
  spawnAt?: number;                   // seconds
  angle?: number;
}
export interface PhysicsSpec {
  gravity?: number;
  bodies?: RigidBody[];
  walls?: boolean;
  cloth?: { x: number; y: number; cols: number; rows: number; size: number; color: string; wind?: number };
  rope?: { ax: number; ay: number; bx: number; by: number; links: number; color: string; chain?: boolean };
  fracture?: { x: number; y: number; w: number; h: number; at: number; color: string; pieces?: number };
  particles?: { kind: "smoke" | "sand" | "soil" | "dust" | "debris" | "snow" | "sparks"; x: number; y: number; rate: number; spread: number; at?: number; until?: number; color?: string }[];
  water?: { level: number; amplitude: number; color: string; kind?: "water" | "ocean" };
  fire?: { x: number; y: number; size: number };
  lightning?: { x: number; at: number; count?: number };
  explosion?: { x: number; y: number; at: number; size: number };
  softbody?: { x: number; y: number; r: number; color: string; dropAt?: number };
}

export interface SfxCue { at: number; prompt: string; on?: string; gain?: number; pan?: number }
export type ReverbPreset = "none" | "indoor_room" | "outdoor_street" | "bridge_echo";
export interface AudioSyncSpec {
  reverb: ReverbPreset;
  sfxCues?: SfxCue[];
  beats?: number[];                   // seconds, filled by the audio analyser
  bpm?: number;
  emotionCurve?: { t: number; label: EmotionLabel; energy: number; pitch: number }[];
  panByCharacter?: boolean;
  visualizer?: boolean;
  duckMusic?: boolean;
}
export type EmotionLabel = "calm" | "excited" | "sad" | "angry" | "tense" | "joy";

export interface TypographySpec {
  titleStyle?: "plain" | "extrude" | "shape" | "path" | "variable" | "letters" | "logo";
  shape?: "badge" | "star" | "hexagon" | "ribbon" | "circle" | "custom";
  customPolygon?: [number, number][];  // normalised 0..1 polygon for "custom"
  path?: string;                       // svg path (viewBox 0 0 1000 1000) for text-on-path
  pins?: { text: string; x: number; y: number; at?: number }[];
  logo?: { text: string; at: number };
  wrap?: boolean;
  captionStyle?: "pill" | "plain";
  keywords?: string[];
}

export interface EduSpec {
  kind?: "diagram" | "anatomy" | "mechanism" | "timeline" | "map" | "chart" | "metaphor" | "none";
  diagram?: "atom" | "cell" | "water_cycle" | "solar_system" | "circuit" | "dna";
  anatomy?: "heart" | "lungs" | "brain" | "skeleton" | "eye" | "digestive";
  mechanism?: "gears" | "piston" | "pulley" | "lever" | "turbine";
  exploded?: boolean;
  timeline?: { year: string; label: string }[];
  chart?: { type: "bar" | "line" | "pie"; labels: string[]; values: number[]; unit?: string };
  metaphor?: string;                   // keyword -> symbolic object
  sequence?: { metaphor: string; at: number; until?: number; svg?: string }[];   // v104: one icon per phrase, swapped in time with the voice
  labels?: string[];
}

export type BlendMode = "normal" | "multiply" | "screen" | "overlay" | "lighten" | "darken" | "color-dodge" | "soft-light" | "difference";
export interface ClipMask { kind: "alpha" | "polygon" | "circle" | "contour"; points?: [number, number][]; keyframes?: { at: number; points: [number, number][] }[]; feather?: number }
export interface TimelineClip {
  id: string;
  track: number;
  from: number;                        // seconds
  dur: number;
  kind: "world" | "image" | "color" | "text" | "pip" | "nested" | "flashback";
  src?: string;
  text?: string;
  color?: string;
  blend?: BlendMode;
  opacity?: number;
  mask?: ClipMask;
  chroma?: { key: string; tolerance: number };
  rect?: [number, number, number, number]; // x,y,w,h in 0..1 (pip / split)
  nested?: TimelineClip[];
  transition?: { kind: "fade" | "slide" | "wipe" | "flip" | "none"; dur: number };
  keyframes?: { at: number; x?: number; y?: number; scale?: number; rotate?: number; opacity?: number }[];
}
export interface CompositionSpec {
  layout?: "single" | "split_h" | "split_v" | "pip" | "parallel";
  clips?: TimelineClip[];
  markers?: { at: number; label: string }[];
  versionLabel?: string;
  flashbackAt?: [number, number];
  trim?: { auto: boolean };
}

export interface PacingSpec {
  tension?: number[];                  // one value 0..1 per second
  holdBeforeReveal?: number;           // seconds of suspense hold
  revealAt?: number;                   // seconds
  rhythm?: "slow" | "steady" | "fast" | "building";
}

export interface VObj {
  id: string; type: string; x: number; y: number; size: number; color: string; text: string; props: Record<string, unknown>;
}

export interface LineSpec { text: string; at: number }

export interface ScenePayload {
  idx: number;
  sceneTransition?: "fade" | "slide" | "zoom" | "wipe" | "none";   // v104: intro/outro between scenes (default: rotates by scene index)
  durationSec: number;
  aspect: Aspect;
  mode: Mode;
  background: string;
  image: string | null;
  bgVideo?: string | null;   // v105: looping stock-footage backdrop (copied into the render by render_cli)
  lines: LineSpec[];
  caption: string;
  glow: string[];
  fontFamily: string;
  voiceEnvelope?: number[];
  words?: WordTiming[];
  characters?: CharacterSpec[];
  groups?: GroupChoreo[];
  bubbles?: BubbleSpec[];
  dialogue?: DialogueLine[];
  env?: EnvSpec;
  map?: MapSpec;
  phoneText?: string;
  camera?: CameraSpec;
  physics?: PhysicsSpec;
  typography?: TypographySpec;
  edu?: EduSpec;
  composition?: CompositionSpec;
  audioSync?: AudioSyncSpec;
  pacing?: PacingSpec;
  emotion?: EmotionLabel;
  topic?: string;
  grain?: number;
}

export type SceneProps = {
  payload: ScenePayload;
  audioFile: string | null;
  fontFile: string | null;
  fontFamily?: string;
};

export interface Rect { x: number; y: number; w: number; h: number }
