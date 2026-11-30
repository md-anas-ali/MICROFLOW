# Bangla Shorts: Render-driven setup (no GitHub secrets)

Render (MicroFlow) holds every credential. Each run, the Render side packs an
explicit list of settings into one bundle and dispatches the GitHub Actions workflow.
GitHub does the heavy work (AI, voice, 2D vector render, mix, YouTube upload).
The repo has **no** Actions secrets and **no** schedule.

## 1. Remove old GitHub secrets (if you added any)

Settings → Secrets and variables → Actions. Delete every secret you added for this
pipeline. The workflow no longer reads any of them.

## 2. Put the values in MicroFlow (Render)

Use the dashboard's **Global Environment** (it is stored encrypted). Add these names:

**AI providers:** `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`,
`CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `CEREBRAS_API_KEY`, `HF_TOKEN`,
`DEEPINFRA_API_KEY`, `TOGETHER_API_KEY`, `SAMBANOVA_API_KEY`
(optional model overrides: `GROQ_MODEL`, `GEMINI_MODEL`, … same pattern)

**Voice:** `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID` (optional: `ELEVENLABS_MODEL`, `ELEVENLABS_LANGUAGE`, `SFX_ENABLED`)

**Sheet (optional):** `GOOGLE_SHEET_ID`, `GOOGLE_CREDENTIALS_JSON`, `GOOGLE_SHEET_TAB`.
Without these, used topics are kept in `data/used_topics.json` and committed back.

**YouTube:** `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN`,
`YOUTUBE_CATEGORY_ID` (default 27), optional `YOUTUBE_PRIVACY`, `YOUTUBE_PUBLISH_AT_HOURS`

**GitHub dispatch:** `GITHUB_TOKEN` and `GITHUB_REPO` (= `md-anas-ali/MICROFLOW`).
`GITHUB_TOKEN` must be a **fine-grained** personal access token limited to this one
repo, with **Actions: Read and write** and **Contents: Read and write**.

**Optional:** `NOTIFY_EMAIL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`,
`MICROFLOW_SCENE_COUNT`, `MICROFLOW_TARGET_SECONDS`, and `MICROFLOW_TOPIC` (to force a topic once).

**YouTube OAuth tokens:** MicroFlow's saved Google connection (vault) is encrypted and is
**not readable from a Code node**. Copy the three YouTube values above into Global
Environment yourself. A fresh refresh token is cheap to generate if needed.

## 3. Import the Render workflow

Import `My_workflow_v78_Render_To_GH_Trigger.json` into MicroFlow. It is **active**
and runs daily at 03:30 UTC (09:30 Dhaka). It has two nodes: a Schedule Trigger and
`Pack Env & Trigger GH Action`, which packs the bundle and dispatches the workflow.
Import it once only.

## 4. First test

1. In MicroFlow, run the service once with `DRY_RUN=true` in Global Environment.
   The dispatch then starts a render-only run.
2. Check the GitHub Actions tab. Download the artifact `bangla-short-<n>` and review it.
3. Remove `DRY_RUN` (or set it to `false`) for real uploads.

The Code node's result shows which names were sent (count) and which were missing
(names only). A missing name is simply not sent.

## What is protected, and what is not

**Protected**
- Only the allowlisted names above are sent. MicroFlow's own internal secrets (vault keys,
  database URLs, and anything else in Render's environment) are never packed.
- Each value is masked in GitHub logs before anything else prints. Multi-line values
  (service-account JSON) are masked line by line.
- The values go to a 0600 file, not `GITHUB_ENV`, so no later step or third-party action
  inherits them. The runner deletes the file on read, and the values are removed from
  the process environment at exit.
- The Code node redacts the token from any error text.

**Not protected: read this before relying on it in a public repo**
- **The bundle is base64, not encryption.** Base64 is a reversible encoding. Anyone who can
  read the dispatched `env_bundle` input can decode every key. I have not verified whether
  GitHub exposes dispatch inputs to people outside your repo. Assume they might.
- GitHub masks a value only in logs, and only once the masking command runs. It cannot stop
  a value from being read out of the input itself.
- If a key ever appears somewhere public, rotate it at the provider and update Global Environment.

**Stronger option (not shipped):** encrypt the bundle with a key that exists only on both
sides. That needs a repo secret (for example `BUNDLE_KEY`), which conflicts with
"no secrets in GitHub", and it needs encryption on the Render side. MicroFlow's Code
node has no crypto library, so that step would have to run through the command node,
which needs operator allowlisting. Tell me if you want that version.

## Other notes

- Scheduling lives on Render now. The GitHub workflow has no cron, so each day runs once.
- Public repo: the artifact videos, `run.json`, and `data/used_topics.json` are public.
- Facebook, Instagram, TikTok and Dailymotion posting are still not in this runner.
  They run from the n8n workflow until they are ported.
