"""Global configuration: the ONE place that knows where the central FreeLLMAPI gateway lives.

Every LLM call of the engine (script, research, visual direction, scene code, vision QC, thumbnails) goes through
`engine.ai.router.Finder`, which tries this gateway FIRST. scripts/trend_researcher.py talks to the same gateway.

  FREELLMAPI_BASE_URL     OpenAI-compatible base, default http://localhost:8000/v1
  FREELLMAPI_API_KEY      unified key of the gateway (FREELLMAPI_UNIFIED_KEY is accepted too)
  FREELLMAPI_MODEL        model id sent to the gateway, default "auto" (the gateway picks a free model)
  ENGINE_USE_GATEWAY      1 (default) / 0: switch the gateway tier off completely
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


def gateway_enabled() -> bool:
    return truthy("ENGINE_USE_GATEWAY", True)


def gateway_fallback() -> bool:
    """Direct provider tiers / local model as a backup route. Off by default: every LLM call goes through the gateway."""
    return truthy("ENGINE_GATEWAY_FALLBACK", False)


def gateway_strict() -> bool:
    """True = ENGINE_USE_GATEWAY=1 and no fallback: 100% of LLM calls are routed through FreeLLMAPI."""
    return gateway_enabled() and not gateway_fallback()
