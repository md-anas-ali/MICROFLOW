# ৩টি লোকাল মডেল GitHub Releases-এ তোলা (একবারের কাজ) + নতুন পাইপলাইন চালানো

## ক) মডেল আপলোড — সবচেয়ে সহজ পথ (আপনার নিজের ইন্টারনেট লাগে না)
GitHub-এর নিজের সার্ভারই Hugging Face থেকে নামিয়ে আপনার Release-এ তুলে দেয়।
1. কোড repo-তে push করুন (`.github/workflows/upload-models.yml` সহ)। Actions চালু থাকতে হবে।
2. repo → **Actions** → **Upload models to Releases** → **Run workflow**
   - tag: `models-v1` (বদলাতে চাইলে পরে `STUDIO_MODELS_TAG` variable-ও বদলাবেন)
   - models: `all three` → **Run workflow**
3. তিনটি মডেল একটার পর একটা তোলা হয় (মোট আনুমানিক ৩০–৯০ মিনিট)। শেষে repo → **Releases → models-v1**-এ দেখবেন:
   - `gemma-3-12b-it-Q4_K_M.gguf.part000 … part003` + `.manifest.json`
   - `Qwen3-14B-Q4_K_M.gguf.part000 … part004` + `.manifest.json`
   - `Qwen3-8B-Q4_K_M.gguf.part000 … part002` + `.manifest.json`
   প্রতিটি অংশ ১.৯ GB (২ GB-এর নিচে)। রানের সময় পাইপলাইন নিজেই অংশগুলো নামায়, SHA-256 মিলিয়ে জোড়া লাগায় (merge) এবং জোড়া লাগানো প্রতিটি অংশ সাথে সাথে মুছে ফেলে (ডিস্ক বাঁচাতে)।
4. নিজের কম্পিউটার থেকে করতে চাইলে: `gh auth login` করে `bash scripts/models/upload_models.sh gemma owner/repo` (তারপর `qwen14`, `qwen8`)।

> Gemma-এর ব্যবহার-শর্ত (Gemma Terms of Use) আছে; Qwen3 Apache-2.0। Public repo-তে Release-এ রাখলে সবাই নামাতে পারবে।

## খ) ⚠️ RAM নিয়ে সত্য কথা (জরুরি)
- **Public repo**-র ubuntu-latest runner: ৪ CPU, **১৬ GB RAM** → ৩টি মডেলই (একটা একটা করে) চলে।
- **Private repo**-র ubuntu-latest runner: ২ CPU, **~৭ GB RAM** → Gemma-12B (~১০ GB) ও Qwen3-14B (~১১ GB) ঢোকে না। পাইপলাইন এটা আগেই ধরে সেই ধাপ **Gemini/Groq ব্যাকআপে** চালায় এবং `qc_report.json`-এ লেখে।
- CPU-তে এই মডেলগুলো ধীর (১২–১৪B ≈ ১–৩ token/সেকেন্ড অনুমান; আমি মাপিনি)। তাই ৭ দৃশ্যের ভিডিওতে কয়েক ঘণ্টা লাগতে পারে। প্রতি ধাপের সময়সীমা আছে (`STUDIO_STAGE_MIN_GEMMA/QWEN14/QWEN8`, ডিফল্ট ৬০/৬০/১৫০ মিনিট); পার হলে ওই ধাপ ব্যাকআপে যায়। প্রথমে ৪ দৃশ্য + `draft=1` দিয়ে পরীক্ষা করুন।

## গ) পরীক্ষা চালানো
Actions → **Studio Video** → Run workflow: topic লিখুন, `video_mode` = `storybook` বা `modern`, scenes = `4`, draft = `1`। শেষে Artifact → `final.mp4`, `qc_report.json` (কোন মডেল কী করল, কোথায় ব্যাকআপ লাগল সব লেখা থাকে)।

## ঘ) MacroFlow থেকে (Repository Dispatch)
- Service/Global Environment: `MICROFLOW_STUDIO_MODE=1`, `MICROFLOW_VIDEO_MODE=storybook` (বা `modern`), `GITHUB_TOKEN`, `GITHUB_REPO`, `MF_BUNDLE_KEY`, `GEMINI_API_KEY`/`GROQ_API_KEY` (ব্যাকআপ)।
- workflow JSON-এ সংযোগ বসাতে: `python3 scripts/studio/patch_workflow.py আপনার_৮০_নোড.json নতুন.json`। এতে `GH Studio Run` নোড যোগ হয়, যা `repository_dispatch (studio_video)` পাঠায়; payload-এ `video_mode` ও `local_models` যায়।
- ⚠️ আপনার ৮০ নোডের JSON এই সেশনে আপলোড ছিল না, তাই patch সেটার ওপর চালিয়ে দেখা হয়নি (patch স্ক্রিপ্ট আগের মতোই; শুধু dispatch.py-তে `video_mode` যোগ হয়েছে)।

## ঙ) দুটি মোড
| | storybook | modern |
|---|---|---|
| চরিত্র | Open Peeps (১০ জন × ৮ আবেগ), Open Doodles (৩৩টি) | Humaaans (৩২ ভঙ্গি × ৩ রঙ), চাইলে Illlustrations ড্রপ-ইন |
| প্রকৃতি | কোডে আঁকা গ্রাম/নদী/মাঠ/রাত (CC0 লাইব্রেরিতে বাংলার গ্রামীণ দৃশ্য নেই) | সাদামাটা/শহর/ঘর |
| ফিল্টার | SVG `feTurbulence` কাগজের টেক্সচার + উষ্ণ রং | পরিষ্কার |
| মোশন | ভেসে চলা, দোলা | স্পিচ বাবল, ম্যাপ রুট, UI কার্ড, চার্ট, আঁকা-হওয়া Lucide আইকন |
| সবসময় | চরিত্রভেদে আলাদা Edge-TTS কণ্ঠ, দৃশ্য অনুযায়ী SFX (১৮ রকম), BGM, নিচে বাংলা সাবটাইটেল (বর্তমান শব্দ হাইলাইট) | একই |

লাইসেন্স: Open Peeps/Open Doodles CC0। Humaaans-এর লাইসেন্স সূত্রভেদে CC0 বা CC BY 4.0 পাওয়া গেছে, তাই ভিডিওর description-এ ক্রেডিট লাইন নিজে থেকে যোগ হয়।
