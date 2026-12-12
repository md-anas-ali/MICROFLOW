"""vector_director: on-demand 2D vector / SVG scene renderer for MicroFlow.

Nothing in this package starts at import time: no threads, no daemons, no
browsers. Heavy modules (cairosvg, numpy, Pillow) are imported lazily inside
the functions that need them, and the CLI (renderer.py) is a one-shot process
that renders ONE scene, removes its scratch files and exits.

Public API (all pure functions, safe to call from other scripts):

    from vector_director.renderer import render_scene
    render_scene(scene_dict, idx=0, total=7, out="/tmp/scene_0_anim.mp4")
"""

__version__ = "1.0.0"
__all__ = ["svg_engine", "illustrators", "captions", "renderer"]
