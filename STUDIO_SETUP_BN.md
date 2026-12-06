# GitHub Studio — ধাপে ধাপে setup (বাংলা)

পুরো ভিডিও (গবেষণা → স্ক্রিপ্ট → স্টোরিবোর্ড → ছবি আঁকা → ভয়েস → লিপ-সিঙ্ক → সাউন্ড → রেন্ডার → QC → মিউজিক → মিক্স) এখন GitHub Actions-এ হয়। শুধু free সেবা ব্যবহার হয়।

## ধাপ ১: কোড GitHub-এ তুলুন
1. আপডেট করা zip খুলে সব ফাইল আপনার GitHub repo-তে push করুন (পুরনো ফাইল replace হবে; বিদ্যমান workflow ফাইল মুছবে না)।
2. **সম্ভব হলে repo Private রাখুন।** Public repo-তে তৈরি ভিডিও artifact হিসেবে (২ দিন) অন্য GitHub ব্যবহারকারীরাও নামাতে পারে।
3. Actions ট্যাব → Actions চালু আছে কিনা দেখুন। `studio-video.yml` অবশ্যই **default branch**-এ থাকতে হবে।

## ধাপ ২: GitHub Secrets
Settings → Secrets and variables → Actions → New repository secret:
- `MF_BUNDLE_KEY` = ১৬+ অক্ষরের একটি দীর্ঘ র‍্যান্ডম পাসওয়ার্ড (কাগজে লিখে রাখুন, ধাপ ৪-এ লাগবে)
- `GEMINI_API_KEY` (aistudio.google.com থেকে free) — অন্তত এটি দিন
- সম্ভব হলে `GROQ_API_KEY`, `OPENROUTER_API_KEY` (দুটোই free)
পুরো তালিকা: `ENV_VARIABLES.md`

## ধাপ ৩: প্রথমে হাতে ৩০ সেকেন্ডের পরীক্ষা (MacroFlow ছাড়া)
1. Actions → **Studio Video (all-in-one AI video)** → Run workflow
2. topic: যেমন `নীল তিমি কেন এত বড়`, scenes: `4` (≈ ২৫-৩০ সেকেন্ড) → Run
3. শেষ হলে run-এর নিচে **Artifacts → studio-…** নামান। ভেতরে `final.mp4`, `thumb.jpg`, `qc_report.json`, `plan.json`
4. `qc_report.json` খুলে দেখুন: কোন দৃশ্য পুনরায় বানানো হয়েছে, কোনটি সীমা পেরিয়েও ত্রুটিসহ গৃহীত (`limits`)
5. ভিডিও ভালো লাগলে scenes `7` (≈ ৫০ সেকেন্ড) দিয়ে আবার চালান

## ধাপ ৪: MacroFlow থেকে চালু করুন
1. MacroFlow-এর Service/Global Environment-এ দিন: `MICROFLOW_STUDIO_MODE=1`, `GITHUB_TOKEN`, `GITHUB_REPO`, `MF_BUNDLE_KEY` (GitHub-এরটার সাথে হুবহু এক) এবং আপনার বিদ্যমান AI key-গুলো
2. `My_workflow_v101_studio.json` import করুন (বা আপনার workflow-তে `python3 scripts/studio/patch_workflow.py পুরনো.json নতুন.json` চালান)
3. `Dockerfile` আপডেট হয়েছে (`openssl` যোগ) — MacroFlow server আবার build/deploy করুন। openssl না থাকলে key পাঠানোই হয় না, নিরাপদ ব্যর্থতা।
4. workflow চালান। নতুন পথ: `Topic Approved? → Studio Mode Check → GH Studio Run → Studio Meta → Parse JSON → … → Check Final Video →` তারপর আগের থাম্বনেইল, YouTube আপলোড, সোশ্যাল, শিট আপডেট একই থাকে।
5. `MICROFLOW_STUDIO_MODE` মুছে দিলে বা `0` করলে আগের পুরনো পথ ফিরে আসে।

## সমস্যা হলে
| লক্ষণ | কারণ/সমাধান |
|---|---|
| `refusing to send keys unencrypted` | server-এ openssl নেই → Dockerfile redeploy |
| `could not decrypt the key bundle` | MacroFlow ও GitHub-এর `MF_BUNDLE_KEY` মেলে না |
| `GitHub did not start a run within 3 minutes` | workflow ফাইল default branch-এ নেই / Actions বন্ধ / token-এ Contents write নেই |
| `no free model produced a valid answer` | সব free provider-এর limit শেষ বা key ভুল → আরেকটি provider-এর key যোগ করুন, কিছুক্ষণ পরে চালান |
| ভিডিও আছে কিন্তু `limits`-এ "accepted with issues" | সীমা (প্রতি দৃশ্যে ২ বার) পেরিয়েও ত্রুটি রয়ে গেছে; `qc_report.json` দেখুন |
