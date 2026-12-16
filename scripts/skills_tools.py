#!/usr/bin/env python3
"""Skills কে ব্যবহার করতে বাধ্য করার টুল।

  skills_tools.py index <out.md>                 # সব skill এর তালিকা + group বানায়
  skills_tools.py check <claude_log.jsonl> [--plan work/skills_plan.json] [--extra-min N]
        # required = BASE (সব ভিডিওতে লাগে) + Claude এর বাছা plan (এই ভিডিওর সাথে মানানসই)।
        # required এর প্রতিটা skill সত্যিই খোলা হয়েছে কিনা log থেকে যাচাই; ভুল হলে exit 1 + কী করতে হবে ছাপে
"""
import json, os, re, sys

SKILLS_DIR = os.environ.get("CLAUDE_SKILLS_DIR", os.path.expanduser("~/.claude/skills"))

# আমাদের নিজের একটাই বাধ্যতামূলক skill। বাইরের skill শুধু visual style এর ধারণা নিতে, সর্বোচ্চ ১টা।
# (HyperFrames / Edit Kit / footage editing skill গুলো Python render এর সাথে সংঘর্ষ করে, তাই বাদ)
GROUPS = {"visual-style": ["whiteboard", "stick-figure", "paper-cutout", "crayon-storybook"]}
BASE = ["mf-explainer", "mf-clarity"]
MAX_EXTRA = 1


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
    lines = ["# SKILLS FOR THIS JOB", "",
             "Required: " + ", ".join("%s (%s)" % (n, sk[n]) for n in BASE if n in sk),
             "", "Optional, pick at most 1 as a LOOK reference:"]
    lines += ["- %s — %s — %s" % (n, description(sk[n]), sk[n]) for n in GROUPS["visual-style"] if n in sk]
    open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("index written -> %s" % out)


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

    plan = [n for n in (read_plan(plan_path, sk) or []) if n in GROUPS["visual-style"]]
    for need in ("mf-explainer", "mf-clarity"):
        if need not in base:
            problems.append("%s skill is not installed." % need)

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
        em = int(a[a.index("--extra-min") + 1]) if "--extra-min" in a else 0
        sys.exit(cmd_check(a[1], plan, em))
    else:
        print(__doc__)
        sys.exit(2)
