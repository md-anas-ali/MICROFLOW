# MicroFlow 2D Vector / SVG Engine (`scripts/vector_director/`)

Studio-style 2D vector animation (1080×1920, 30 FPS) with correct Bangladeshi
Bengali typography, built to cost almost nothing when idle.

```
scene JSON / env ──► renderer.py ──► /tmp/scene_<idx>_anim.mp4
                      │  svg_engine.py   SVG building blocks, easing, cairosvg glue
                      │  illustrators.py 13 animated illustrations + particles
                      │  captions.py     Pillow+RAQM Bangla captions / titles / cards
                      └► ffmpeg (raw-frame pipe, libx264)
```

## Zero idle cost (how it is guaranteed)

* **No daemon, no browser, no port.** `renderer.py` is a one-shot process:
  it renders one scene, deletes its scratch dir (`/tmp/mf_vec_*`, also on
  error/SIGTERM), publishes the mp4 atomically, and exits. Idle RAM/CPU = 0.
* `import vector_director` starts nothing; cairosvg/numpy/Pillow are imported
  lazily, only inside a render.
* Stale scratch dirs from a hard-killed run (>1 h old) are swept on next start.
* Not installed, ever: `chromium`, `playwright`, `puppeteer`, `manim`,
  `opencv-python`. (The old Playwright-based `renderer/render.py` and
  `template.html` were replaced.)

## Disk footprint added to the image

`cairo` apk (Alpine's name for Debian's `libcairo2`) + wheels `cairosvg`,
`cairocffi`, `numpy` (Pillow was already present) + 3 fonts (~1–2 MB) baked
into `/usr/share/fonts/custom/`. Expected total is well under 50 MB; numpy is
the largest piece (test dirs and `.pyi` files are stripped in the build).
Verify on your build with `docker image ls` / `docker history`.

## CLI

```sh
python3 /app/scripts/vector_director/renderer.py \
    --idx 2 --total 7 --scene-json scene.json \
    [--audio /tmp/scene_2.mp3] [--duration 6.8] \
    [--out /tmp/scene_2_anim.mp4] [--thumb /tmp/scene_2.jpg]
```

Scene input, first match wins: `--scene-json FILE|-` (a scene object, a list,
or `{"scenes":[…]}` with `--idx` picking one) → env `SCENE_JSON` → env
`PAYLOAD_JSON` → legacy env `SCENE_TEXT` (+ `SCENE_KEYWORDS=a,b`,
`SCENE_VISUAL`, `SCENE_IDX`). Output is video-only unless `--audio` is given.

Duration: `--duration` → `scene.duration` → length of `--audio` /
`scene.audio` / `/tmp/scene_<idx>.mp3|wav|m4a` (via ffprobe) →
`MICROFLOW_TARGET_SECONDS / MICROFLOW_SCENE_COUNT`.

Exit codes: `0` ok (or disabled), `2` bad input, `5` render failure.
Stdout is one JSON line (`{"ok":true,"out":…,"frames":…}`).

### Scene keys

| key | meaning |
|---|---|
| `caption` / `text` / `voice` | Bangla caption; `*word*` = neon keyword |
| `keywords` | list of words to highlight |
| `title` | big Hind Siliguri headline |
| `badge` | top-left orange topic badge (default `জানেন কি?`) |
| `visual` | `shark` `satellite` `anchor` `volcano` `wind_turbine` `solar_panel` `heart` `microscope` `server` `tower` `line_chart` `pie_chart` `character` — auto-picked from the text (English/Bangla keywords) when absent |
| `chart` | `{"values":[…]}` for `line_chart` / `pie_chart` |
| `emotion` | character: `happy` `surprised` `sad` `thinking` |
| `cards` | `[{title,value,color,meter}]` stat cards (up to 4; 1 when a `visual` is also shown) |
| `theme` | `dark` (default) / `light` |
| `particles` | `dust` (default) / `confetti` / `none` |

## Environment flags

| flag | default | effect |
|---|---|---|
| `MICROFLOW_ANIM` | `1` | `0` ⇒ renderer exits immediately, writes nothing (lets a workflow fall back to its old inline path) |
| `MICROFLOW_HD` | `1` | `1` ⇒ 1080×1920, `0` ⇒ 720×1280 (≈ 2.2× less CPU/RAM) |
| `MICROFLOW_SCENE_COUNT` | `7` | scenes per video (progress dots + duration fallback) |
| `MICROFLOW_TARGET_SECONDS` | `48` | video length; per-scene fallback = target ÷ count |
| `MICROFLOW_FPS` | `30` | frame rate |
| `MICROFLOW_FFMPEG_THREADS` | `2` | libx264 threads |
| `MICROFLOW_FONT_DIR` | `/usr/share/fonts/custom` | where the 3 fonts live |
| `MICROFLOW_BANGLA_FONT` | `noto` | `noto` or `hind` for captions |

## Bangla typography

All text is drawn by Pillow's RAQM layout engine (HarfBuzz + FriBiDi), never
by SVG `<text>` or libass, so conjuncts (ক্ষ জ্ঞ দ্র) and pre-base vowel signs
(ি ে ৈ) shape correctly. Captions = `NotoSansBengali-Bold`; titles, badge and
cards = `HindSiliguri-Bold`; `DejaVuSans-Bold` is the Latin fallback. If RAQM
or the Bangla fonts are missing the renderer prints a warning, and the
Docker build / Actions self-test **fail** instead of shipping broken text.

## cairosvg limits the illustrations are designed around

cairosvg has no blur/drop-shadow filters, so "shadows" and "glows" are stacked
translucent shapes (SVG) or a Gaussian blur in Pillow (caption glow). SVG
`<text>` is never used. Gradients, patterns, clip paths, dashes and
transforms all work.

## GitHub Actions offload

`.github/workflows/render-video.yml` installs the same stack
(`libcairo2`, `cairosvg`, `pillow`, `numpy`, the same fonts via
`scripts/vector_director/fetch_fonts.sh`) and runs `renderer/render.py`, which
renders scenes one at a time through `vector_director`. It only runs when
`scripts/gh_render` dispatches a `render_short` event.
