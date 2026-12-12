# Environment variable-এর নামের তালিকা (শুধু নাম, মান নয়)

## ক) GitHub → Settings → Secrets and variables → Actions → **Repository secrets**
| নাম | কখন লাগে |
|---|---|
| `MF_BUNDLE_KEY` | **MacroFlow থেকে চালালে বাধ্যতামূলক।** ১৬+ অক্ষরের যেকোনো দীর্ঘ র‍্যান্ডম পাসওয়ার্ড। MacroFlow-এও **হুবহু একই মান** দিতে হবে |
| `GEMINI_API_KEY` | **সবচেয়ে প্রস্তাবিত** (স্ক্রিপ্ট + ভয়েস + ছবি-যাচাই, সবই free tier-এ) |
| `GROQ_API_KEY` | প্রস্তাবিত (দ্রুত, free) |
| `OPENROUTER_API_KEY` | প্রস্তাবিত (শুধু `:free` মডেল চলে, ভিশন QC-র জন্যও কাজে লাগে) |
| `MISTRAL_API_KEY`, `CEREBRAS_API_KEY`, `SAMBANOVA_API_KEY`, `TOGETHER_API_KEY` | ঐচ্ছিক ব্যাকআপ |
| `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID` | ঐচ্ছিক ব্যাকআপ |
| `HF_TOKEN`, `DEEPINFRA_API_KEY` | ঐচ্ছিক; এদের free-প্রমাণ নেই, তাই মডেলের নাম নিজে `STUDIO_HUGGINGFACE_MODELS` / `STUDIO_DEEPINFRA_MODELS`-এ না দিলে ব্যবহারই হয় না |

(হাতে `Run workflow` চালালে এই secret-গুলো সরাসরি ব্যবহার হয়। MacroFlow থেকে চালালে একই key MacroFlow-এর Environment থেকে এনক্রিপ্ট হয়ে যায়, তাই GitHub-এ আবার না দিলেও চলে — শুধু `MF_BUNDLE_KEY` লাগবেই।)

## খ) MacroFlow → Service Environment বা Global Environment
| নাম | কাজ |
|---|---|
| `MICROFLOW_STUDIO_MODE` | `1` দিলে নতুন GitHub Studio পথ চালু। না দিলে/`0` হলে আগের পথই চলে |
| `GITHUB_TOKEN` | fine-grained token: Repository → Contents **Read & write** + Actions **Read** (আগে থেকেই থাকলে একই) |
| `GITHUB_REPO` | `owner/repo` |
| `MF_BUNDLE_KEY` | ক-এর সাথে হুবহু এক |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `CEREBRAS_API_KEY`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `SAMBANOVA_API_KEY`, `TOGETHER_API_KEY`, `HF_TOKEN`, `DEEPINFRA_API_KEY` | আপনার বিদ্যমান Environment-এর মান; `dispatch.py` এগুলো পড়ে এনক্রিপ্ট করে পাঠায় |

## গ) ঐচ্ছিক টিউনিং (সবই default-সহ)
`STUDIO_SCENES` (7), `STUDIO_SCENE_RETRIES` (2, প্রতি দৃশ্যে সর্বোচ্চ পুনঃতৈরি), `STUDIO_MAX_AI_CALLS` (160, পুরো রানে AI কলের সীমা),
`STUDIO_RUNNER_MODEL` (0; `1` = runner-এ open model আগে চেষ্টা), `STUDIO_RUNNER_REPO` / `STUDIO_RUNNER_FILE` (GGUF মডেল বদলাতে),
`STUDIO_<PROVIDER>_MODELS` (যেমন `STUDIO_GROQ_MODELS`, কমা দিয়ে মডেল নিজে ঠিক করতে), `STUDIO_ALLOW_ELEVENLABS` (0; `1` দিলে ElevenLabs free tier শেষ ভরসা),
`GEMINI_TTS_VOICE` (Kore), `EDGE_TTS_VOICE` (bn-BD-PradeepNeural), `STUDIO_WORDS_MIN` / `STUDIO_WORDS_MAX`, `MICROFLOW_STUDIO_TIMEOUT` (6600 সেকেন্ড)।


## Library pipeline (3 local models, two modes)
| Variable | Default | Meaning |
|---|---|---|
| `MICROFLOW_VIDEO_MODE` / `STUDIO_VIDEO_MODE` | `storybook` | `storybook`, `modern` or `legacy` (old pipeline) |
| `STUDIO_LOCAL_MODELS` | `1` | `0` = skip local models, use Gemini/Groq only |
| `STUDIO_MODELS_TAG` / `STUDIO_MODELS_REPO` | `models-v1` / current repo | where the model parts live |
| `STUDIO_BACKUP_PROVIDERS` | `google,groq` | the only cloud providers used as backup |
| `STUDIO_STAGE_MIN_GEMMA` / `_QWEN14` / `_QWEN8` | 60 / 60 / 150 | minutes a local model may work before its stage moves to the backup |
| `STUDIO_LOCAL_MAX_TOKENS`, `STUDIO_LOCAL_CTX`, `STUDIO_LOCAL_THREADS` | 4500 / per model / all CPUs | speed knobs |
| `STUDIO_MODEL_HF_FALLBACK` | `1` | if the release copy is missing, download from Hugging Face |
| `STUDIO_DRAFT` | off | `1` = half-size render for a quick look |
