---
name: mf-explainer
description: The only required skill. Turns one topic into a clear narrated 9:16 explainer rendered by a Python script.
---
# Order of work (do not skip)
1. UNDERSTAND. Write work/research.md: the real question in the topic, the true answer, the cause -> effect chain,
   one everyday analogy, one common wrong idea. Use only facts you are sure of. Leave out doubtful numbers.
2. SCRIPT. Write output/video_meta.json before any drawing code.
   Story order: hook question -> why it matters -> how it works, one step per scene -> analogy -> answer to the hook.
   Each scene: 1-2 spoken sentences that follow from the previous scene ("so", "but", "because").
   Spoken total: 100-150 words (about 45-75 seconds). Explain every hard word the first time.
3. PICTURES. Open ~/.claude/skills/mf-clarity/SKILL.md now and follow it for every element (labels, colours, order of appearance, focus). For each scene write in work/storyboard.md: what is on screen, what MOVES, what changes from
   start to end, and how that proves the sentence. A still picture with a zoom does not count.
   Keep the same object/character design across scenes.
4. VOICE FIRST. Make one edge-tts file per scene (bn: bn-BD-NabanitaNeural), check it is not empty (retry 3 times),
   measure it with ffprobe. Scene length = audio length + 0.3 s.
5. RENDER work/render.py (Python: Pillow/numpy/cairosvg -> raw frames piped to ffmpeg), 1080x1920, 30 fps,
   H.264 yuv420p + AAC, loudness -14 LUFS (ffmpeg loudnorm).
   Bangla text: font /usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf with layout_engine=ImageFont.Layout.RAQM.
   Never draw Bangla letter by letter. Captions: max 2 lines, inside x 90-990, y 1300-1550.
   Main picture: inside y 250-1250, large. Ease all motion.
6. LOOK. ffmpeg one frame from the middle of every scene into work/frames/, open each image and fix:
   broken Bangla, overlap, cut-off, empty area, picture not matching the voice, unlabeled object, label too small
   (<44 px) or low contrast, arrow pointing at the wrong thing, too many things at once (max 4 objects).
