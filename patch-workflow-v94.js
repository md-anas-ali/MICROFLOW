const fs = require("fs");
const SRC = "My_workflow_v93_Universal_Studio.json";
const DST = "My_workflow_v94_Universal_Studio.json";
if (!fs.existsSync(SRC)) { console.log("Source JSON missing"); process.exit(0); }
const wf = JSON.parse(fs.readFileSync(SRC, "utf8"));
const node = wf.nodes.find(n => n.name === "Render 2D Scene");
if (node) {
  const oldCode = node.parameters.args[1];
  const prepend = `import os, sys, subprocess
if os.environ.get("MICROFLOW_RENDER_ENGINE", "remotion") == "remotion":
    try:
        r = subprocess.run(["python", "scripts/gh_render/gh_render.py"], capture_output=True)
        if r.returncode == 0:
            sys.exit(0)
    except: pass
`;
  node.parameters.args[1] = prepend + oldCode;
}
fs.writeFileSync(DST, JSON.stringify(wf, null, 2));
console.log("Patched JSON created");
