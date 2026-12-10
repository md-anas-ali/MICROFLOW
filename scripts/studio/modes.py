"""The two video modes (workflow input / env STUDIO_VIDEO_MODE). They are only ART DIRECTIONS for the model: nothing is a stock library."""
from __future__ import annotations

MODES = {
    "storybook": {
        "label": "Storybook Mode",
        "look": "hand-drawn storybook: soft rounded shapes, warm layered rural backgrounds with atmospheric depth, gentle shading, paper texture and a warm colour filter over the whole scene (all drawn from scratch)",
        "palette": {"bg_top": "#f6e7c8", "bg_bottom": "#e9c98f", "accent": "#d2691e", "accent2": "#3f7d4e", "ink": "#3a2a1a", "light": "#fff6e0"},
        "filters": {"paper": True, "warm": True},
        "bgm": "warm acoustic",
        "default_bg": "rural_day",
    },
    "modern": {
        "label": "Modern Motion Mode",
        "look": "modern motion graphics: clean flat vector shapes with subtle gradients, bold clear silhouettes, speech-bubble dialogue, UI info cards, animated data charts (all drawn from scratch)",
        "palette": {"bg_top": "#f4f7fb", "bg_bottom": "#dfe8f5", "accent": "#3b6cf6", "accent2": "#f97316", "ink": "#16213a", "light": "#ffffff"},
        "filters": {"paper": False, "warm": False},
        "bgm": "upbeat modern",
        "default_bg": "plain",
    },
}
ALIASES = {"1": "storybook", "story": "storybook", "storybook": "storybook", "mode1": "storybook", "mode 1": "storybook", "storybook mode": "storybook",
           "2": "modern", "modern": "modern", "motion": "modern", "mode2": "modern", "mode 2": "modern", "modern motion mode": "modern", "modern_motion": "modern"}


def resolve(value: str | None, default: str = "storybook") -> str:
    v = (value or "").strip().lower()
    return ALIASES.get(v, default if not v else default)
