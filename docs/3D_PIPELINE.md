# MicroFlow open-source 3D pipeline + AI browser

All new behaviour sits behind toggles; with none set, `python -m engine ...` behaves exactly as before (gateway LLM, Blender / cinematic visuals, edge-tts).

| Toggle | Values | Effect |
|---|---|---|
| `LLM_BACKEND` | `gateway` (default) / `ollama` / `auto` | Stage 1: local **Qwen 2.5** through Ollama (`qwen2.5:7b` on a GPU, `qwen2.5:1.5b` on CPU; override with `OLLAMA_MODEL`) |
| `ENABLE_AI_BROWSER` | `0` / `1` | Playwright agent researches + fact-checks before the script (`engine/browser/`) |
| `VIDEO_BACKEND` | `auto` / `wan` / `blender` / `cinematic` | Stages 2-3: FLUX.1 schnell keyframe -> Wan 2.2 clip through ComfyUI. `auto` uses it when the runner has >= 6 GB VRAM, ComfyUI and the weights; otherwise the old Blender route |
| `IMAGE_BACKEND` | `auto` / `comfy` / `flux` / `pollinations` | keyframe route (ComfyUI GGUF/fp8, or diffusers in-process) |
| `TTS_BACKEND` | `auto` / `kokoro` / `qwen3` / `edge` | Stage 4. `edge` is always the last fallback. Kokoro: en es fr hi pt. Qwen3-TTS: en es fr de pt ru (+ cloning with `QWEN3_REF_AUDIO`/`QWEN3_REF_TEXT`). Bangla and other languages -> edge-tts |
| `SFX_BACKEND` | `auto` / `tangoflux` / `synth` | Stage 5. TangoFlux needs a GPU **and** `TANGOFLUX_NONCOMMERCIAL_OK=1` (its weights are non-commercial) |
| `CAPTION_BACKEND`, `ENGINE_CAPTIONS_BURN` | `auto`/`whisper`/`off`; `overlay`/`ass`/`off` | Stage 6: `captions.srt` + `captions.ass` from Faster-Whisper; `ass` burns them with FFmpeg |
| `ENGINE_DRY_RUN` / `--dry-run` | `0` / `1` | 2 scenes, tiny models, short clips, nothing published |

`python -m engine --print-config` shows what a machine resolves to.

## Memory discipline
`engine/runtime.py`: every heavy stage runs in `with runtime.stage(...)`, which unloads Ollama (`keep_alive: 0`), ComfyUI (`POST /free`), the Playwright registry and the TTS/SFX caches, runs `gc.collect()` and `torch.cuda.empty_cache()`, before **and** after. The FLUX stage and the Wan stage are separate batches over all scenes, so each model loads once and never coexists with the other. Every browser tool opens and closes its own Chromium (`async with BrowserSession()` -> `await browser.close()` in `finally`).

## Browser safety
Page text is untrusted: the model may only emit `search | goto | click | fill | extract | done` (no code, no selectors of its own). Every request, including redirects and sub-resources, passes an SSRF guard (public http(s) only). Downloads are limited to media types and size. Cookies are persisted only when `BROWSER_PERSIST_SESSION=1`, only to the runner (`BROWSER_STATE_FILE`), never into the Release that `releases.py` publishes; only sourced facts go into `memory.py`.

## Weights and caching
`python3 scripts/ci/models.py plan|fetch|mirror-push|mirror-pull`. `actions/cache` is capped at 10 GB per repository, so only the small models (Ollama, Kokoro, Whisper, SFX cache) are cached reliably; the FLUX/Wan weights (12-35 GB depending on tier) are downloaded from Hugging Face on each run unless they fit, or are mirrored into chunked Release assets (`mirror-push`).
