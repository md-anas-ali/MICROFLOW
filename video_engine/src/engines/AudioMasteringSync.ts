export interface FfmpegChainArgs { inputVoice: string; inputSfx?: string | null; outputPath: string; reverbPreset?: string; loudnessLufs?: number; sampleRate?: number; }

export function buildMasteringFfmpegArgs(o: FfmpegChainArgs): string[] {
  const lufs = o.loudnessLufs ?? -14;
  const sr = o.sampleRate ?? 48000;
  const reverbMap: Record<string, string> = { indoor_room: "aecho=0.8:0.85:40:0.35", outdoor_street: "aecho=0.7:0.6:80:0.25", bridge_echo: "aecho=0.75:0.7:120:0.4" };
  const reverb = reverbMap[o.reverbPreset || "none"] || "anull";
  const args = ["-y", "-i", o.inputVoice];
  if (o.inputSfx) args.push("-i", o.inputSfx);
  const filters = ["highpass=f=80", "lowpass=f=12000", "afftdn=nf=-25", "equalizer=f=3000:t=q:w=1:g=2", "acompressor=threshold=-18dB:ratio=3:attack=10:release=200", reverb];
  args.push("-af", filters.join(","));
  args.push("-ar", String(sr));
  args.push("-ac", "2");
  args.push("-c:a", "aac", "-b:a", "192k");
  args.push("-movflags", "+faststart");
  args.push("-metadata", "loudness_target=" + lufs + "LUFS");
  args.push(o.outputPath);
  return args;
}
