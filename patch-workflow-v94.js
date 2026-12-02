#!/usr/bin/env node
/**
 * v94 patch — preserves all 80 nodes, IDs, credentials, connections.
 * Changes ONLY: Render 2D Scene gets an env-gated gh-render call PREPENDED.
 * Default: remotion (GH Actions heavy) with local Pillow fallback if gh-render fails.
 * Opt-out: MICROFLOW_RENDER_ENGINE=pillow → v93 behavior (all on Render).
 */
const fs = require("fs");
const SRC = process.argv[2] || "My_workflow_v93_Universal_Studio.json";
const DST = "My_workflow_v94_Universal_Studio.json";

if (!fs.existsSync(SRC)) { console.error(`[patch] source not found: ${SRC}`); process.exit(1); }
const wf = JSON.parse(fs.readFileSync(SRC, "utf8"));
const nodes = wf.nodes || [];
if (nodes.length !== 80) { console.error(`[patch] expected 80 nodes, found ${nodes.length}`); process.exit(1); }

const render = nodes.find(n => n.name === "Render 2D Scene");
if (!render) throw new Error("Render 2D Scene node missing");

const v93Body = render.parameters.args[1];

// Prepend: env-gated gh-render (GH Actions) primary, v93 Pillow fallback.
const prepend = `import os, sys, subprocess
_ENGINE = os.environ.get("MICROFLOW_RENDER_ENGINE", "remotion").lower()
if _ENGINE == "remotion":
    _IDX = {{ $node["Prep Scene"].json.idx }}
    _IN  = f"/tmp/scene_{_IDX}_payload.json"
    _AUD = f"/tmp/scene_{_IDX}_trim.mp3"
    _OUT = f"/tmp/scene_{_IDX}_anim.mp4"
    try:
        _r = subprocess.run(
            ["gh-render",
             "--job-id", str(_IDX),
             "--script", "node_scene.py",
             "--input", _IN,
             "--output", _OUT,
             "--timeout", "1800",
             "--poll"],
            capture_output=True, text=True, timeout=1900, env=os.environ,
        )
        if _r.returncode == 0 and os.path.exists(_OUT) and os.path.getsize(_OUT) > 0:
            print(f"REMOTION_OK_{_IDX}")
            sys.exit(0)
        print(f"REMOTION_FAIL rc={_r.returncode} tail={(_r.stderr or '')[-300:]}")
    except FileNotFoundError:
        print("GH_RENDER_NOT_INSTALLED — falling back to local Pillow")
    except Exception as _e:
        print(f"REMOTION_EXCEPTION {str(_e)[:300]}")
# ── v93 local Pillow path — UNCHANGED below ──
`;

render.parameters.args[1] = prepend + v93Body;

// Size guard
for (const n of nodes) {
  const s = JSON.stringify(n.parameters || {});
  if (s.length > 78000) { console.error(`[patch] ${n.name} params > 78KB (${s.length})`); process.exit(1); }
}

wf.name = "My workflow + Social (Bangla 2D Storytelling) - v94 (GH Actions primary, Pillow fallback)";
fs.writeFileSync(DST, JSON.stringify(wf, null, 2));
console.log(`[patch] Wrote ${DST} — ${nodes.length} nodes preserved`);
