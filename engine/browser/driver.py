"""Headless Chromium for GitHub Actions / Docker. One `BrowserSession` = one browser + one context, always closed in `finally`."""
from __future__ import annotations

import asyncio
import atexit
import ipaddress
import json
import os
import re
import socket
import urllib.parse
from pathlib import Path

from ..core import PipelineError, env, env_int, log, truthy

CHROMIUM_ARGS = ["--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--disable-extensions",
                 "--disable-background-networking", "--disable-renderer-backgrounding", "--mute-audio", "--no-first-run",
                 "--disable-blink-features=AutomationControlled"]
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
window.chrome = window.chrome || {runtime: {}};
"""
_LIVE: "set[BrowserSession]" = set()


# ------------------------------------------------------------------ SSRF guard
def is_public_url(url: str) -> bool:
    """http(s) only, and the host must resolve to PUBLIC addresses (no localhost / LAN / link-local / cloud-metadata)."""
    try:
        u = urllib.parse.urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            return False
        host = u.hostname
        if host.lower() in ("localhost", "metadata.google.internal") or host.endswith((".local", ".internal")):
            return False
        try:
            ips = [ipaddress.ip_address(host)]
        except ValueError:
            ips = [ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)]
        return bool(ips) and all(ip.is_global for ip in ips)
    except (OSError, ValueError):
        return False


def clean_url(url: str) -> str:
    u = urllib.parse.urlparse(url.strip())
    q = [(k, v) for k, v in urllib.parse.parse_qsl(u.query) if not k.lower().startswith(("utm_", "fbclid", "gclid", "ref"))]
    return urllib.parse.urlunparse(u._replace(query=urllib.parse.urlencode(q), fragment=""))


def state_path() -> Path:
    """Cookie / storage state. Lives in the work area or the runner cache, NEVER in a GitHub Release (a release of a public repo is public)."""
    return Path(env("BROWSER_STATE_FILE") or Path(env("ENGINE_BROWSER_DIR") or Path(env("RUNNER_TEMP", "/tmp")) / "engine_browser") / "state.json")


class BrowserSession:
    """async with BrowserSession() as b:  page = await b.goto(url)  ...  The browser is closed on exit, whatever happened inside."""

    def __init__(self, *, persist: bool | None = None, block_heavy: bool = True, timeout_ms: int | None = None, locale: str = "en-US"):
        self.persist = truthy("BROWSER_PERSIST_SESSION", False) if persist is None else persist
        self.block_heavy, self.locale = block_heavy, locale
        self.timeout_ms = timeout_ms or env_int("BROWSER_TIMEOUT_MS", 25000)
        self.pw = self.browser = self.context = self.page = None
        self.blocked: list[str] = []

    async def __aenter__(self) -> "BrowserSession":
        try:
            await self.start()
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def start(self) -> None:
        try:
            from playwright.async_api import async_playwright
        except ImportError as e:
            raise PipelineError("Playwright is not installed (pip install playwright && playwright install --with-deps chromium)") from e
        self.pw = await async_playwright().start()
        launch = {"headless": True, "args": CHROMIUM_ARGS}
        if env("REMOTION_BROWSER_EXECUTABLE") and truthy("BROWSER_USE_SYSTEM_CHROMIUM", False):
            launch["executable_path"] = env("REMOTION_BROWSER_EXECUTABLE")
        self.browser = await self.pw.chromium.launch(**launch)
        ctx = {"user_agent": env("BROWSER_USER_AGENT", USER_AGENT), "locale": self.locale, "viewport": {"width": 1280, "height": 900},
               "extra_http_headers": {"Accept-Language": f"{self.locale},en;q=0.9", "DNT": "1"}, "accept_downloads": False, "java_script_enabled": True}
        sp = state_path()
        if self.persist and sp.is_file():
            ctx["storage_state"] = str(sp)
        self.context = await self.browser.new_context(**ctx)
        await self.context.add_init_script(STEALTH_JS)
        self.context.set_default_timeout(self.timeout_ms)
        self.context.set_default_navigation_timeout(self.timeout_ms)
        await self.context.route("**/*", self._route)                 # every request, including redirects and sub-resources, passes the SSRF guard
        self.page = await self.context.new_page()
        _LIVE.add(self)

    async def _route(self, route) -> None:
        req = route.request
        if not is_public_url(req.url) and not req.url.startswith(("data:", "blob:", "about:")):
            self.blocked.append(req.url[:120])
            await route.abort("blockedbyclient")
        elif self.block_heavy and req.resource_type in ("image", "media", "font"):
            await route.abort()
        else:
            await route.continue_()

    async def goto(self, url: str, wait: str = "domcontentloaded"):
        if not is_public_url(url):
            raise PipelineError(f"refused to open a non-public or non-http(s) URL: {url[:100]}")
        await self.page.goto(clean_url(url), wait_until=wait, timeout=self.timeout_ms)
        try:
            await self.page.wait_for_load_state("networkidle", timeout=min(6000, self.timeout_ms))
        except Exception:  # noqa: BLE001 - chatty pages never go idle; the DOM is good enough
            pass
        return self.page

    async def html(self) -> str:
        return await self.page.content()

    async def screenshot(self, path: Path, full_page: bool = False) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.page.screenshot(path=str(path), full_page=full_page, type="png")
        return path

    async def save_state(self) -> None:
        if self.persist and self.context:
            sp = state_path()
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text(json.dumps(await self.context.storage_state()), encoding="utf-8")
            try:
                os.chmod(sp, 0o600)
            except OSError:
                pass

    async def close(self) -> None:
        """Strict teardown: state saved (if asked), page / context / browser closed, the Playwright driver stopped. Safe to call twice."""
        try:
            if self.context is not None:
                try:
                    await self.save_state()
                except Exception as e:  # noqa: BLE001
                    log("browser", f"state not saved ({type(e).__name__})")
                await self.context.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.browser is not None:
                await self.browser.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.pw is not None:
                await self.pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self.page = self.context = self.browser = self.pw = None
        _LIVE.discard(self)


def run_sync(coro, timeout: float | None = None):
    """Run a coroutine from the (synchronous) pipeline on a fresh event loop, even when called from inside a running loop."""
    limit = timeout or env_int("BROWSER_TOTAL_TIMEOUT_S", 240)

    async def guarded():
        return await asyncio.wait_for(coro, timeout=limit)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(guarded())
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(1) as ex:
        return ex.submit(lambda: asyncio.run(guarded())).result()


def shutdown_all_sync() -> int:
    """Close every browser that is still open (registered as a memory unloader and as an atexit hook). Returns how many were open."""
    live = list(_LIVE)
    for b in live:
        try:
            asyncio.run(b.close())
        except Exception:  # noqa: BLE001
            pass
    return len(live)


atexit.register(shutdown_all_sync)
