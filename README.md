# MicroFlow — Universal AI Video Engine

MacroFlow (Go server) sends a topic; a GitHub Actions runner makes the whole 9:16 video with Blender and free AI APIs.

```
cmd/, internal/        MacroFlow server
workflows/             universal-video.json  (import this into MacroFlow)
engine/
  pipeline.py, cli.py  orchestration
  languages.py         the only language table
  ai/                  provider router, local fallback model, the five AI agents
  story/               prompts, validators, director timing, four looks
  render/              Blender scene runtime, code checks, overlay, fonts
  audio/  quality/  design/  assets/
  evolution/           learned memory + GitHub Release `engine-assets`
  remote/              dispatch.py (server side), unseal.py (runner side)
```

## Setup

1. GitHub: add repository secret `MF_BUNDLE_KEY` (16+ characters) and enable Actions.
2. MacroFlow environment: `GITHUB_TOKEN` (Contents read/write, Actions read), `GITHUB_REPO` (`owner/repo`), the same `MF_BUNDLE_KEY`, and your AI keys:
   `GEMINI_API_KEY`, `GROQ_API_KEY`, `CEREBRAS_API_KEY`, `MISTRAL_API_KEY`, `OPENROUTER_API_KEY`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`.
3. Rebuild the server image, import `workflows/universal-video.json`, set its schedule.

By hand: Actions → *Universal AI Video Engine* → Run workflow. Locally: `python3 -m engine --topic "..." --language bn`.

## Antigravity: Google login, many accounts

The runner (`engine/remote/antigravity_runner.py`) signs in to Antigravity with Google accounts and switches to the next account by itself when one is out of quota or its login has expired. Gemini API keys (`GEMINI_API_KEYS`) are only used after every account is used up.

```
python3 engine/remote/agy_accounts.py add main      # Google sign-in in the browser (run on Linux / WSL / Codespaces)
python3 engine/remote/agy_accounts.py add second
python3 engine/remote/agy_accounts.py list          # which logins still work
python3 engine/remote/agy_accounts.py export        # prints the AGY_ACCOUNTS value
```

**Easiest: the dashboard.** Settings (gear) -> *Antigravity accounts* -> type a name -> *Sign in with Google* -> open the link, choose the account, paste the code Google shows. The login is saved encrypted in Global Environment as `AGY_ACCOUNTS` and goes to the GitHub runner with every video job; nothing else to copy. The first sign-in installs the official Antigravity CLI on the server (needs internet, `curl`, `bash`; the Dockerfile adds them).

Command-line alternative (Linux / WSL / Codespaces): put the exported line in the GitHub secret `AGY_ACCOUNTS` (manual runs) and in the MacroFlow environment variable `AGY_ACCOUNTS`. To add an account later: `add`, `export`, replace both values.

## Languages

`bn` (default), `en hi mr ta te ur ar es fr de pt id tr ru`.

## AI

Order: Gemini → Groq → Cerebras → Mistral → OpenRouter → Cloudflare → local Qwen3-4B (only when all others are exhausted).
Vision self-review needs a model that reads images (Gemini or a free OpenRouter vision model); otherwise pixel checks decide.

## Self-improvement

Each run saves lessons, high-scoring scene recipes and CC0 assets to the `engine-assets` release and reuses them.
Saved recipes are only prompt examples; the engine never rewrites or executes its own source from a release.
Release files of a public repository are public. Switch off with `ENGINE_EVOLVE=0`.

## Main knobs

`ENGINE_SCENES`, `ENGINE_STYLE` (tech/nature/data/story), `ENGINE_RENDER_MIN`, `ENGINE_FIX_ROUNDS`, `ENGINE_LOCAL_MODELS`, `ENGINE_BRAND`, `ENGINE_DRAFT`.

## FreeLLMAPI hybrid factory (claude-video.yml)

`.github/workflows/claude-video.yml` runs the whole factory on a headless runner: FreeLLMAPI gateway on `:8000` ->
`scripts/trend_researcher.py` (browser-use, writes `researched_topic.json`) -> `python -m engine --topic-file researched_topic.json`
-> `scripts/finalize.py` -> GitHub Release. The previous Claude-Code-agent workflow is in `docs/legacy/claude-video-agent.yml.bak`.

- **LLM routing**: `engine/config.py` + tier 0 of `engine/ai/router.py` (`FREELLMAPI_BASE_URL`, `FREELLMAPI_API_KEY`, `ENGINE_GATEWAY_FALLBACK`).
- **Visuals** (`engine/visual/`): each scene goes to `blender`, `manim`, `remotion` or `cinematic` (ComfyUI -> Pollinations -> Ken Burns). `ENGINE_VISUALS=blender` restores the old all-Blender behaviour.
- **Voice** (`engine/audio/voice.py`): Gemini TTS first, edge-tts fallback (`ENGINE_TTS_ORDER`).
- Optional secrets: `COMFYUI_URL` (GPU endpoint), `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`.
