---
name: mf-clarity
description: Required for every video. Makes every on-screen element beautiful, understandable and easy to perceive (labels, colours, size, order of appearance, focus).
---
Goal: someone who knows nothing sees the picture and understands it with the sound OFF. Helpers: $MF_LIB/clarity.py (read it first; `from clarity import *`).

# 1. Beautiful (one look for the whole video)
- Use PALETTE only. Colour = meaning, always the same: cause/start orange, effect/result blue, good green, wrong/danger red, "look here" yellow, idea/analogy purple.
- Calm backdrop() + white stage_panel(). Max 5 colours per frame. Rounded shapes, thick outline, soft shadow, same character and object design in every scene.
- Generous space: leave at least 15% of the stage empty. One idea per scene, at most 4 objects plus labels.
- Never place anything closer than 60 px to the frame edge. Picture inside y 250-1250, captions y 1300-1550.

# 2. Understandable (every element explains itself)
- NAME every object the first time it appears: label() or callout() with a short word (1-3 words, simple, same word as the voice). The arrow must point at the object it names.
- Show relations with arrow() (cause -> effect). Numbers get units and a comparison object (bigger/smaller bar, a known thing next to it). Steps get number_badge() 1, 2, 3 in the order spoken.
- Show the idea, not decoration: each object must be needed by the sentence. If removing it changes nothing, remove it.
- Use symbols with a label: icon_check/icon_cross for right/wrong, never a bare symbol.
- Hard word on screen = its simple meaning next to it.

# 3. Perceivable (the eye finds the right thing at the right time)
- Text: labels >= 44 px, caption >= 60 px, contrast >= 4.5:1 (contrast() / readable_on()). Never text over a busy picture without a pill or stroke.
- One new element per spoken phrase: use reveal(t, start) so the picture builds up in the same order as the voice. Elements appear when named, not before.
- The thing being spoken about right now gets highlight() or spotlight() (draw labels AFTER spotlight so they stay bright). Everything else calms down.
- Motion shows change (grow, move, connect, break). Move slowly enough to follow: 0.4-0.8 s per move, ease() everything, hold the final state 0.5 s.
- progress_dots() shows where we are in the story.

# 4. Check before render (mandatory)
- Make a list of every label box of the busiest frame of each scene and run check_layout(boxes); fix every problem it prints. layout_labels() moves overlapping labels apart.
- Save work/storyboard.md with, for every scene: "shows" (objects), "labels" (exact label words), "focus order" (what appears when).
- video_meta.json: every scene also has "shows" (array of object names) and "labels" (array of label words, at least 2 per scene except the hook).
- After rendering, open one frame per scene and ask: can I name every object? does every arrow point at the right thing? is any text small, cut off or on top of another? Fix and re-render.
