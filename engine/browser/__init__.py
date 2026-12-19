"""Autonomous headless AI browser (Playwright + DOM distillation + the engine's own LLM router).

  driver.py  BrowserSession: Chromium for ephemeral Linux containers (--no-sandbox, --disable-dev-shm-usage), stealth headers, cookie persistence,
             SSRF-safe navigation, timeouts, and a strict `await browser.close()` in `finally` (plus an atexit registry as a last line of defence)
  agent.py   BrowserAgent: observe (clean Markdown + numbered interactive elements) -> LLM picks ONE action from a fixed schema -> act. Page text is
             UNTRUSTED data: the model can never run code, only choose goto / click / fill / extract / done.
  tools.py   plain synchronous functions for the pipeline: search_web, browse_and_extract, download_web_asset, capture_page_screenshot,
             research_topic, fact_check. Each call opens and closes its own browser, so nothing stays resident between pipeline stages.

Nothing here is imported unless ENABLE_AI_BROWSER=1 (or a tool is called), so the base install does not need Playwright.
"""
