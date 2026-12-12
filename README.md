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
