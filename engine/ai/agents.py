"""The five AI sub-engines (ScriptWriter, SceneDirector, CodeGenerator, VisionCritic, ThumbnailDesigner). Each owns its prompt, its
validator and its budget; all share ONE router, and in the default strict mode (ENGINE_USE_GATEWAY=1) that router talks ONLY to the
FreeLLMAPI gateway (engine/config.py), which does the model fallback itself. No agent holds a provider key or imports a provider SDK."""
from __future__ import annotations

from .. import config
from ..core import PipelineError, env_int
from ..story import direction, prompts, scene_prompts, styles, validators
from ..render import code_lab
from .router import Finder


class Agent:
    def __init__(self, router: Finder, report: dict, lang):
        self.router, self.report, self.lang = router, report, lang

    def ask(self, task: str, pair: tuple, key: str | None = None, **kw):
        kw.setdefault("runner_ok", not config.gateway_strict())      # a local model is a second LLM route: never in gateway-only mode
        result, who = self.router.ask(task, *pair, **kw)
        stages = self.report["stages"]
        if key is None:
            stages[task] = who
        else:
            stages.setdefault(task, {})[key] = who
        return result


class ScriptWriter(Agent):
    def classify(self, topic):
        return self.ask("classify", prompts.classify(topic, self.lang), validate=validators.style_validator, max_attempts=6, max_tokens=700, repair_rounds=1)

    def research(self, topic):
        return self.ask("research", prompts.research(topic, self.lang), validate=validators.research_validator, max_attempts=8, max_tokens=1800, repair_rounds=1)

    def write(self, topic, research, n, wmin, wmax, style, lessons):
        look = styles.STYLES.get(style, {})
        hook_max, loop = (10, True) if look.get("loop") else (14, False)      # zack_3d: 2-second hook + seamless loop ending
        return self.ask("script", prompts.script(topic, research, n, wmin, wmax, style, self.lang, lessons),
                        validate=validators.script_validator(n, wmin, wmax, self.lang, hook_max=hook_max, loop=loop),
                        max_attempts=12, max_tokens=4200, repair_rounds=2, timeout=100)


class SceneDirector(Agent):
    def world(self, topic, script, style, base_palette):
        n = len(script["scenes"])
        return self.ask("world", prompts.bible(topic, script, style, self.lang), validate=validators.bible_validator(n, base_palette),
                        max_attempts=8, max_tokens=2600, repair_rounds=1)

    def direct(self, i, n, topic, scene, words, bible, dur, style):
        pair = prompts.director(i, n, topic, scene["narration"], [w["w"] for w in words], scene["show"], scene["numbers"], bible, dur, style, self.lang)
        return self.ask("director", pair, key=str(i + 1), validate=lambda o: direction.normalize_directives(o, words, dur, self.lang),
                        max_attempts=8, max_tokens=3000, repair_rounds=1)


class CodeGenerator(Agent):
    @staticmethod
    def _validate(raw):
        code = code_lab.extract_py(raw)
        errors = code_lab.py_lint(code)
        if errors:
            raise ValueError("; ".join(errors))
        return code

    def write(self, i, pair):
        return self.ask("scene_code", pair, key=str(i + 1), json_mode=False, validate=self._validate, max_attempts=10, max_tokens=16000,
                        thinking=env_int("ENGINE_3D_THINKING", 1024))


class VisionCritic(Agent):
    """Needs a vision model (Gemini, or a free OpenRouter vision model). Without one the pixel checks decide alone."""
    available = True

    def review(self, i, pair, frames):
        if not self.available:
            return None
        try:
            return self.ask("vision_qc", pair, key=str(i + 1), images=frames, runner_ok=False, validate=code_lab.critic_validator,
                            max_attempts=4, max_tokens=900, repair_rounds=1, timeout=90)
        except PipelineError as e:
            self.available = False
            self.report["limits"].append(f"vision self-review unavailable ({str(e)[:80]}); pixel checks only")
            return None


class ThumbnailDesigner(Agent):
    def design(self, topic, title, draft, briefs):
        return self.ask("thumbnail", prompts.thumbnail(topic, title, draft, briefs, self.lang),
                        validate=validators.thumbnail_validator(len(briefs), self.lang), max_attempts=6, max_tokens=500, repair_rounds=1)


class ScenePrompter(Agent):
    """Stage 1b (3D open-source pipeline): FLUX keyframe prompt + Wan motion prompt + SFX cues for every scene. Falls back to script-derived prompts."""

    def prompts(self, topic, script, style, durations, clip_s):
        n = len(script["scenes"])
        try:
            return self.ask("scene_prompts", scene_prompts.prompt(topic, script, style, durations, clip_s), validate=scene_prompts.validator(n, durations),
                            max_attempts=8, max_tokens=3200, repair_rounds=1, timeout=120)
        except PipelineError as e:
            self.report["limits"].append("scene prompts built from the script text (" + str(e)[:80] + ")")
            return scene_prompts.fallback(script, style, durations)
