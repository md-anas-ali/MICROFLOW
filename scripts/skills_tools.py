#!/usr/bin/env python3
"""Skills কে ব্যবহার করতে বাধ্য করার টুল।

  skills_tools.py index <out.md>                 # সব skill এর তালিকা + group বানায়
  skills_tools.py check <claude_log.jsonl> [--plan work/skills_plan.json] [--extra-min N]
        # required = BASE (সব ভিডিওতে লাগে) + Claude এর বাছা plan (এই ভিডিওর সাথে মানানসই)।
        # required এর প্রতিটা skill সত্যিই খোলা হয়েছে কিনা log থেকে যাচাই; ভুল হলে exit 1 + কী করতে হবে ছাপে
"""
import json, os, re, sys

SKILLS_DIR = os.environ.get("CLAUDE_SKILLS_DIR", os.path.expanduser("~/.claude/skills"))

# প্রতিটা group থেকে কমপক্ষে ১টা skill বাধ্যতামূলক (নাম না থাকলে ওই name চুপচাপ বাদ যায়)
GROUPS = {
    "story":          ["faceless-explainer", "crayon-storybook", "vox-explainer", "2d-animation-skill", "director", "video-shotcraft"],
    "visual-style":   ["anime-cel", "paper-cutout", "painted-animation", "pixel-art", "stick-figure", "whiteboard", "claude-animated-shorts"],
    "motion":         ["motion-effects", "motion-graphics", "motion-doctrine", "particle-system", "camera-arc", "fx"],
    "sound-captions": ["sound", "embedded-captions", "captions-overlay", "music-to-video"],
    "quality-export": ["qa", "ffmpeg", "reel-export", "reels"],
}

# যেকোনো ভার্টিক্যাল faceless explainer ভিডিওতে সবসময় লাগে — এগুলো সবাইকে পড়তেই হবে
BASE = ["faceless-explainer", "2d-animation-skill", "motion-doctrine", "motion-graphics", "theme",
        "sound", "captions-overlay", "qa", "reel-export", "ffmpeg"]
MAX_EXTRA = 10   # topic অনুযায়ী Claude এর বাছা অতিরিক্ত skill এর সর্বোচ্চ সংখ্যা


def installed():
    if not os.path.isdir(SKILLS_DIR):
        return {}
    return {d: os.path.join(SKILLS_DIR, d, "SKILL.md")
            for d in sorted(os.listdir(SKILLS_DIR))
            if os.path.isfile(os.path.join(SKILLS_DIR, d, "SKILL.md"))}


def description(path):
    try:
        text = open(path, encoding="utf-8", errors="ignore").read()
    except OSError:
        return ""
    m = re.match(r"---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return ""
    fm = m.group(1)
    d = re.search(r"^description:\s*(.*?)(?=^\S+:|\Z)", fm, re.S | re.M)
    if not d:
        return ""
    s = re.sub(r"\s+", " ", d.group(1)).strip().strip("'\"|>-").strip()
    return s[:230]


def cmd_index(out):
    sk = installed()
    lines = ["# ALL INSTALLED SKILLS (%d)" % len(sk), "",
             "## Required groups (open at least ONE skill from EACH group, more is better)"]
    for g, names in GROUPS.items():
        have = [n for n in names if n in sk]
        lines.append("- %s: %s" % (g, ", ".join(have)))
    lines += ["", "## ALWAYS REQUIRED for this kind of video (open ALL of them): " + ", ".join(n for n in BASE if n in sk)]
    lines += ["", "## Full list: name — what it does — file to open", ""]
    for n, p in sk.items():
        lines.append("- %s — %s — %s" % (n, description(p), p))
    open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("index written: %d skills -> %s" % (len(sk), out))


def used_skills(log):
    names = set(installed())
    seen = set()
    rx = re.compile(r"skills/([A-Za-z0-9_.\-]+)/SKILL\.md")
    for line in open(log, encoding="utf-8", errors="ignore"):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if obj.get("type") != "assistant":
            continue
        content = (obj.get("message") or {}).get("content") or []
        if not isinstance(content, list):
            continue
        for b in content:
            if not isinstance(b, dict) or b.get("type") != "tool_use":
                continue
            inp = b.get("input") or {}
            blob = json.dumps(inp, ensure_ascii=False)
            seen.update(rx.findall(blob))          # Read / cat / sed ... SKILL.md
            if b.get("name") == "Skill":           # Claude এর নিজস্ব Skill tool
                for k in ("skill", "command", "name"):
                    if isinstance(inp.get(k), str):
                        seen.add(inp[k].split(":")[-1].strip())
    seen = {s for s in seen if s in names}
    seen.discard("")
    return seen


def read_plan(path, sk):
    """plan = [{"skill": name, "why": ...}] অথবা ["name", ...]; শুধু বৈধ নাম রাখে"""
    try:
        data = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    out = []
    if isinstance(data, dict):
        data = data.get("skills") or []
    for it in data if isinstance(data, list) else []:
        n = it.get("skill") if isinstance(it, dict) else it
        if isinstance(n, str) and n in sk and n not in BASE and n not in out:
            out.append(n)
    return out[:MAX_EXTRA]


def cmd_check(log, plan_path, extra_min):
    sk = installed()
    base = [n for n in BASE if n in sk]
    seen = used_skills(log) if os.path.isfile(log) else set()
    problems = []

    plan = read_plan(plan_path, sk)
    if plan is None:
        problems.append("work/skills_plan.json is missing or not valid JSON. Write it: choose %d-%d skills (besides the always-required ones) "
                        "that fit THIS video's topic, visual style, and scene types, as [{\"skill\":\"name\",\"why\":\"...\"}]." % (extra_min, MAX_EXTRA))
        plan = []
    else:
        if len(plan) < extra_min:
            problems.append("work/skills_plan.json has only %d valid extra skill(s); need at least %d that fit this video." % (len(plan), extra_min))
        if not any(n in GROUPS["visual-style"] for n in plan):
            cands = [n for n in GROUPS["visual-style"] if n in sk]
            problems.append("plan has no visual-style skill. Add at least one of: %s" % ", ".join(cands))

    required = base + plan
    unopened = [n for n in required if n not in seen]
    if unopened:
        problems.append("These required skills were NOT opened yet: %s. Open (cat) every one of them (%s/<name>/SKILL.md) and apply them."
                        % (", ".join(unopened), SKILLS_DIR))

    ok = not problems
    print("SKILLS CHECK %s: required %d (always %d + this-video %d), opened %d of them."
          % ("PASSED" if ok else "FAILED", len(required), len(base), len(plan), len(required) - len(unopened)))
    print("Opened in total: %s" % (", ".join(sorted(seen)) or "none"))
    for p in problems:
        print("PROBLEM: " + p)
    if not ok:
        print("Fix it now, apply the techniques to work/render.py, render output/final.mp4 again and update work/skills_used.json.")
    return 0 if ok else 1


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) >= 2 and a[0] == "index":
        cmd_index(a[1])
    elif len(a) >= 2 and a[0] == "check":
        plan = a[a.index("--plan") + 1] if "--plan" in a else "work/skills_plan.json"
        em = int(a[a.index("--extra-min") + 1]) if "--extra-min" in a else 4
        sys.exit(cmd_check(a[1], plan, em))
    else:
        print(__doc__)
        sys.exit(2)
