const fs = require("fs");
const SRC = "My_workflow_v93_Universal_Studio.json";
const DST = "My_workflow_v94_Universal_Studio.json";

if (!fs.existsSync(SRC)) {
  console.log("❌ Source v93 JSON missing from repo root.");
  console.log("👉 আপনি কি My_workflow_v93_Universal_Studio.json ফাইলটি রিপোজিটরির মেইন ফোল্ডারে আপলোড করেছেন?");
  process.exit(1);
}

const wf = JSON.parse(fs.readFileSync(SRC, "utf8"));
const node = wf.nodes.find(n => n.name === "Render 2D Scene");
if (!node) {
  console.log("❌ Render 2D Scene node not found inside JSON.");
  process.exit(1);
}

const oldCode = node.parameters.args[1];
const prepend = `import os, sys, subprocess
if os.environ.get("MICROFLOW_RENDER_ENGINE", "remotion").lower() == "remotion":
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
            capture_output=True, text=True, timeout=1900, env=os.environ
        )
        if _r.returncode == 0 and os.path.exists(_OUT) and os.path.getsize(_OUT) > 0:
            print(f"REMOTION_OK_{_IDX}")
            sys.exit(0)
        print(f"REMOTION_FAIL rc={_r.returncode} tail={(_r.stderr or '')[-300:]}")
    except FileNotFoundError:
        print("GH_RENDER_NOT_FOUND — falling back to local Pillow")
    except Exception as _e:
        print(f"REMOTION_EXCEPTION {str(_e)[:300]}")
# --- v93 local Pillow path (UNCHANGED) ---
`;
node.parameters.args[1] = prepend + oldCode;

fs.writeFileSync(DST, JSON.stringify(wf, null, 2));
console.log("✅ Successfully created:", DST);
