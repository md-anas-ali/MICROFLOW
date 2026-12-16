---
name: mf-3d
description: 3D mode. Real Blender cartoon scenes.
---
Use $MF_LIB/toon3d.py (read it first). work/render.py MUST import bpy and runs with:
  xvfb-run -a blender -b --factory-startup --python work/render.py
- Build sets and objects from ball/box/tube; characters from character() and animate with key() and talk().
- One scene at a time: scene(), build, camera(), render("work/frames/s01", every=2). Set frame count from the voice length.
- Keep the default 540x960 and every=2 (CPU runner). Join each scene and upscale:
  ffmpeg -framerate 15 -pattern_type glob -i 'work/frames/s01/f_*.png' -vf scale=1080:1920:flags=lanczos -r 30 -c:v libx264 -pix_fmt yuv420p s01.mp4
- Then add captions per frame or as PNG overlays made with toon2d.caption() (Blender cannot shape Bangla).
- First render ONE still per scene and look at it before rendering the animation.
