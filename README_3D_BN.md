# 3D এক্সপ্লেইনার মোড (`explainer3d`) — ১০০% প্রসিডিউরাল Three.js

কোনো রেডিমেড SVG, ইমেজ, 3D মডেল, ফন্ট-ফাইল বা লাইব্রেরি-আর্ট নেই। `assets/libs` (Open Peeps, Humaaans, Illlustrations…), `tools/asset_builder`, `assetlib.py`, `scene_program.py`, `LibScene.tsx` মুছে ফেলা হয়েছে।

## কীভাবে কাজ করে
```
টপিক → research → স্ক্রিপ্ট (শুধু ন্যারেটর + প্রতি দৃশ্যে "কী দেখাতে হবে")
     → ভয়েস (Edge-TTS, প্রতিটি শব্দের সময় সহ)
     → 3D bible (সব দৃশ্যে একই বস্তু, একই রং, একই স্তর-ক্রম)
     → প্রতি দৃশ্য:
         DIRECTOR (JSON): ক্যামেরা পথ (anchor-এর চারপাশে orbit + log-zoom = মাইক্রো-জুম),
                          animation track (explode/flow/glow…), বাংলা callout, বড় সংখ্যা (কাউন্ট-আপ)
                          — সবকিছু শব্দ-সূচকে বাঁধা ("সরালেই" শব্দে explode=১)
         ARTIST (Three.js কোড): build(ctx) + update(ctx), সব জ্যামিতি/ম্যাটেরিয়াল/টেক্সচার কোডে
         AUTO-FIX LOOP (নিচে)
     → ব্রাউজার স্টিল (প্রতি দৃশ্যে ৩টি) → পূর্ণ রেন্ডার → QC → মিক্স → final.mp4
```
রেন্ডার: `video_engine/src/three3d/` — `@remotion/three` + Three.js, PCF-soft shadow, PBR, RoomEnvironment (কোড-জেনারেটেড প্রতিফলন), `UnrealBloomPass`, ACES tone-mapping। বাংলা লেখা (callout, সংখ্যা, ক্যাপশন) WebGL-এ নয়, ওপরের 2D লেয়ারে, তাই স্পষ্ট থাকে।

## অটো-ফিক্স লুপ (`STUDIO_3D_FIX_ROUNDS`, ডিফল্ট ৪)
1. মডেল কোড লেখে (Gemini 2.5 Flash → Groq Llama-3.3-70B → Cerebras; লোকাল মডেল কখনো চালু হয় না)।
2. `video_engine/scene3d_check.mjs` আসল three.js দিয়ে ব্রাউজার ছাড়াই (মিলিসেকেন্ডে) চালায়: নিষিদ্ধ কল (Math.random, document, fetch…), সিনট্যাক্স (লাইন নম্বর সহ), build/update রানটাইম এরর (লাইন সহ), ডিরেক্টরের দরকারি anchor/track আছে কি, NaN, ত্রিভুজ-বাজেট, এবং **update() সময়ের খাঁটি ফাংশন কি** (`+=` জমা হচ্ছে কি)।
3. এরর + আগের পুরো কোড মডেলকে ফেরত যায় → সংশোধিত কোড।
4. পাস করলে ব্রাউজারে স্টিল: WebGL/শেডার এরর, কালো/সাদা/ফাঁকা ছবি আবার মডেলকে ফেরত যায়।
5. কলআউটের anchor ফ্রেমের বাইরে থাকলে ক্যামেরা কী কোড দিয়েই ঠিক হয় (মডেল কল লাগে না)।
6. সব চেষ্টার পরও ব্যর্থ হলে `scene3d.fallback_code` (কোড-লেখা স্তরযুক্ত, জ্বলজ্বলে, explode হওয়া বস্তু) — কোনো দৃশ্য ভাঙে না; `qc_report.json`-এ লেখা থাকে।

## চালানো
GitHub → Actions → **Studio Video** → `video_mode = explainer3d` (এখন ডিফল্ট)। প্রথমবার `scenes=4`, `draft=1` দিয়ে দেখুন।
`package.json`-এ `three`, `@react-three/fiber`, `@remotion/three` যোগ হয়েছে; lockfile আমি বানাতে পারিনি, তাই workflow `npm ci || npm install` চালায়। একবার লোকালি `cd video_engine && npm install` করে `package-lock.json` কমিট করুন।

| ভেরিয়েবল | ডিফল্ট | কাজ |
|---|---|---|
| `STUDIO_3D_FIX_ROUNDS` | 4 | প্রতি দৃশ্যে অটো-ফিক্স চেষ্টা |
| `STUDIO_3D_SCALE` | 0.75 | WebGL রেন্ডার স্কেল (CPU-তে দ্রুত; ১ = পূর্ণ) |
| `STUDIO_3D_PROVIDERS` | google,groq,cerebras | AI ক্রম |
| `STUDIO_3D_THINKING` | 1024 | Gemini thinking budget (কোড লেখার সময়) |
| `STUDIO_3D_STILL_AT` | 0.18,0.55,0.9 | স্টিল পরীক্ষার সময়-ভগ্নাংশ |
| `STUDIO_BRAND` | (খালি) | ওপরে-বামে চ্যানেল নাম |
| `MF_3D_CONCURRENCY` | 3 | সমান্তরাল Chromium ট্যাব |

## যা যাচাই হয়েছে / হয়নি (সৎ হিসাব)
**হয়েছে:** পাইথন টেস্ট ১২টি (প্রম্পটের API = কিটের API, ডিরেক্টর নর্মালাইজার, শব্দ-সময়, ড্রাই-রান ত্রুটি-বার্তা, পুরো অটো-ফিক্স লুপ নকল-মডেল দিয়ে, ফলব্যাক পাস করে), JS টেস্ট ৫টি, সব `.mjs`/`.tsx` ফাইলের সিনট্যাক্স। পুরনো ৩৬টি টেস্টের একই ৪টি ব্যর্থতা আগে থেকেই ছিল (লোকাল-মডেল ২, e2e ১, board ১); নতুন কিছু ভাঙেনি।
**হয়নি (এই স্যান্ডবক্সে নেটওয়ার্ক/GPU/Chromium নেই):** আসল `three`, Remotion বা WebGL রেন্ডার কখনো চলেনি; ড্রাই-রান টেস্ট নকল THREE-তে হয়েছে। অর্থাৎ `kit.mjs`, `Explainer3D.tsx` (বিশেষত ThreeCanvas + composer + bloom), `render_lib.mjs`-এর `swangle` ফ্ল্যাগ আসল পরিবেশে প্রথমবার চলবে। সম্ভাব্য সমস্যা: কিটে three API ভুল ব্যবহার (ড্রাই-রান লুপে ধরা পড়বে), CPU-তে রেন্ডার ধীর (`STUDIO_3D_SCALE` কমান), Cerebras-এর ফ্রি টিয়ারে বড় প্রম্পট ফেরত আসতে পারে (তখন পরের মডেলে যায়)। প্রথম রানের লগ পাঠালে আমি ঠিক করে দেব।
**আরও:** আপলোড করা জিপে `video_engine/src/lib/CodeScene.tsx` ছিল না, কিন্তু `Root.tsx` সেটা ইমপোর্ট করত — তাই পুরনো `storybook`/`modern` মোড বান্ডেলই হতো না। `Root.tsx` ঠিক করা হয়েছে (এখন `Scene` + `Explainer3D`); ওই দুই মোড চালাতে হলে `CodeScene.tsx` ফেরত দিতে হবে।
