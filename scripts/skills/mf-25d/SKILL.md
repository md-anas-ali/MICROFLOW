---
name: mf-25d
description: 2.5D mode. Layered parallax cartoon with a moving camera in Python.
---
Use $MF_LIB/toon2d.py (read it first), function compose().
- Every scene has at least 4 layers: sky (depth 0.2), far scenery (0.5), characters/subject (1.0), foreground (1.6).
- The camera always pans or pushes in (ease cam_x, cam_y, zoom); layers move at different speeds.
- Soft shadow under characters, blur=4 for depth of field, particles (dust, rain, leaves) in front.
- Flip the character's width (cos) for a card-turn effect.
