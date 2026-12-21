"""Global configuration: the ONE place that knows where the central FreeLLMAPI gateway lives.

Every LLM call of the engine (script, research, visual direction, scene code, vision QC, thumbnails) goes through
`engine.ai.router.Finder`, which tries this gateway FIRST. scripts/trend_researcher.py talks to the same gateway.

  FREELLMAPI_BASE_URL     OpenAI-compatible base, default http://localhost:8000/v1
  FREELLMAPI_API_KEY      unified key of the gateway (FREELLMAPI_UNIFIED_KEY is accepted too)
  FREELLMAPI_MODEL        model id sent to the gateway, default "auto" (the gateway picks a free model)
  ENGINE_USE_GATEWAY      1 (default) / 0: switch the gateway tier off completely
  LLM_BACKEND             gateway (default, unchanged behaviour) | ollama (local Qwen 2.5 via Ollama, no gateway) | auto (gateway when it answers, else Ollama)
  ENABLE_AI_BROWSER       1 = headless Playwright research / fact-check agent (engine/browser) feeds the script stage   (default 0)
  VIDEO_BACKEND           auto (default) | wan (FLUX.1 keyframe -> Wan 2.2 clip, via ComfyUI) | blender (the original renderer) | cinematic
  IMAGE_BACKEND           auto | flux (diffusers FLUX.1 schnell) | comfy (ComfyUI FLUX workflow) | pollinations
  TTS_BACKEND             auto (default) | kokoro | qwen3 | edge        (edge-tts is ALWAYS the last fallback; auto picks by language + hardware)
  SFX_BACKEND             auto (default) | tangoflux | synth             (synth = the numpy foley of audio/sfx.py; tangoflux needs TANGOFLUX_NONCOMMERCIAL_OK=1)
  CAPTION_BACKEND         auto (default) | whisper | off                 (word-level .srt/.ass from Faster-Whisper; ENGINE_CAPTIONS_BURN=ass burns them with FFmpeg)
  ENGINE_DRY_RUN          1 = smoke test: tiny models, 2 scenes, short clips, no uploads
  ENGINE_GATEWAY_FALLBACK 0 (default): STRICT - the gateway is the ONLY LLM route. Model fallback / rotation happens INSIDE the
                          gateway; the engine never contacts a provider SDK / API or a local model directly.
                          1: legacy escape hatch - when the gateway is down, the old direct free-tier provider chain may still run
"""
from __future__ import annotations

from .core import env, truthy

DEFAULT_GATEWAY = "http://localhost:8000/v1"      # same default in scripts/trend_researcher.py and scripts/auto_inject_keys.py


def gateway_base() -> str:
    base = env("FREELLMAPI_BASE_URL") or env("ENGINE_GATEWAY_URL") or DEFAULT_GATEWAY
    base = base.rstrip("/")
    return base if base.endswith("/v1") else base + "/v1"


def gateway_root() -> str:
    """http://localhost:8000 (without /v1) - for health checks."""
    return gateway_base()[: -len("/v1")]


def gateway_key() -> str:
    return env("FREELLMAPI_API_KEY") or env("FREELLMAPI_UNIFIED_KEY") or "local"


def gateway_model() -> str:
    return env("FREELLMAPI_MODEL", "auto") or "auto"


def _choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    v = env(name, default).lower()
    return v if v in allowed else default


_EFFECTIVE_LLM: str | None = None      # set by the CLI when LLM_BACKEND=auto has probed the gateway


def llm_backend() -> str:
    """gateway | ollama | auto  (auto = gateway first, Ollama as the runner tier behind it)."""
    return _EFFECTIVE_LLM or _choice("LLM_BACKEND", "gateway", ("gateway", "ollama", "auto"))


def set_effective_llm(value: str | None) -> None:
    global _EFFECTIVE_LLM
    _EFFECTIVE_LLM = value


def uses_ollama() -> bool:
    return llm_backend() in ("ollama", "auto")


def gateway_enabled() -> bool:
    return truthy("ENGINE_USE_GATEWAY", True) and llm_backend() != "ollama"


def gateway_fallback() -> bool:
    """Direct provider tiers / local model as a backup route. Off by default: every LLM call goes through the gateway."""
    return truthy("ENGINE_GATEWAY_FALLBACK", False)


def gateway_strict() -> bool:
    """True = ENGINE_USE_GATEWAY=1 and no fallback: 100% of LLM calls are routed through FreeLLMAPI. Never strict when Ollama is a configured route."""
    return gateway_enabled() and not gateway_fallback() and llm_backend() == "gateway"


# ------------------------------------------------------------------ 3D pipeline toggles
def ai_browser_enabled() -> bool:
    return truthy("ENABLE_AI_BROWSER", False)


def video_backend() -> str:
    return _choice("VIDEO_BACKEND", "auto", ("auto", "wan", "blender", "cinematic"))


def image_backend() -> str:
    return _choice("IMAGE_BACKEND", "auto", ("auto", "flux", "comfy", "pollinations"))


def tts_backend() -> str:
    return _choice("TTS_BACKEND", "auto", ("auto", "kokoro", "qwen3", "edge"))


def sfx_backend() -> str:
    return _choice("SFX_BACKEND", "auto", ("auto", "tangoflux", "synth"))


def caption_backend() -> str:
    return _choice("CAPTION_BACKEND", "auto", ("auto", "whisper", "off"))


def dry_run() -> bool:
    return truthy("ENGINE_DRY_RUN", False)


def summary() -> dict:
    """What the toggles resolve to (written into qc_report.json so a run can be audited afterwards)."""
    return {"llm": llm_backend(), "browser": ai_browser_enabled(), "video": video_backend(), "image": image_backend(), "tts": tts_backend(),
            "sfx": sfx_backend(), "captions": caption_backend(), "dry_run": dry_run(), "gateway": gateway_enabled(), "gateway_strict": gateway_strict()}


# ------------------------------------------------------------------ Creative Brain (:8090/v1) & sidecars
DEFAULT_BRAIN = "http://localhost:8090/v1"
DEFAULT_CRAWL4AI = "http://localhost:11235"
DEFAULT_OPTILLM = "http://localhost:8001/v1"
DEFAULT_BRAIN_REDIS = "redis://localhost:6379/0"


def brain_enabled() -> bool:
    return truthy("ENABLE_CREATIVE_BRAIN", False)


def brain_base() -> str:
    base = (env("CREATIVE_BRAIN_URL") or DEFAULT_BRAIN).rstrip("/")
    return base if base.endswith("/v1") else base + "/v1"


def crawl4ai_url() -> str:
    return (env("CRAWL4AI_URL") or DEFAULT_CRAWL4AI).rstrip("/")


def optillm_url() -> str:
    base = (env("OPTILLM_URL") or DEFAULT_OPTILLM).rstrip("/")
    return base if base.endswith("/v1") else base + "/v1"


def brain_redis_url() -> str:
    return env("BRAIN_REDIS_URL") or DEFAULT_BRAIN_REDIS
