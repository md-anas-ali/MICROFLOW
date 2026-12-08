"""The two video modes (workflow input / env STUDIO_VIDEO_MODE)."""
from __future__ import annotations

MODES = {
    "storybook": {
        "label": "Storybook Mode",
        "look": "hand-drawn storybook: Open Peeps / Open Doodles characters, rural nature backgrounds, paper texture (SVG feTurbulence) and a warm colour filter over the whole scene",
        "palette": {"bg_top": "#f6e7c8", "bg_bottom": "#e9c98f", "accent": "#d2691e", "accent2": "#3f7d4e", "ink": "#3a2a1a", "light": "#fff6e0"},
        "filters": {"paper": True, "warm": True},
        "bgm": "warm acoustic",
        "default_bg": "rural_day",
    },
    "modern": {
        "label": "Modern Motion Mode",
        "look": "modern motion graphics: Humaaans / drop-in flat illustrations, speech-bubble dialogue, map route animation, UI cards, data charts, animated Lucide icons",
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
