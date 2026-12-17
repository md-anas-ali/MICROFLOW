"""Global configuration: the ONE place that knows where the central FreeLLMAPI gateway lives.

Every LLM call of the engine (script, research, visual direction, scene code, vision QC, thumbnails) goes through
`engine.ai.router.Finder`, which tries this gateway FIRST. scripts/trend_researcher.py talks to the same gateway.

  FREELLMAPI_BASE_URL     OpenAI-compatible base, default http://localhost:8000/v1
  FREELLMAPI_API_KEY      unified key of the gateway (FREELLMAPI_UNIFIED_KEY is accepted too)
  FREELLMAPI_MODEL        model id sent to the gateway, default "auto" (the gateway picks a free model)
  ENGINE_USE_GATEWAY      1 (default) / 0: switch the gateway tier off completely
  ENGINE_GATEWAY_FALLBACK 1 (default): when the gateway is down or fails, the old direct provider tiers may still run
                          0: gateway only (the direct provider tiers are never contacted)
"""
from __future__ import annotations

from .core import env, truthy

DEFAULT_GATEWAY = "http://localhost:8000/v1"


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


def gateway_enabled() -> bool:
    return truthy("ENGINE_USE_GATEWAY", True)


def gateway_fallback() -> bool:
    return truthy("ENGINE_GATEWAY_FALLBACK", True)
