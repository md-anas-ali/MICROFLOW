#!/usr/bin/env python3
"""Adds the GitHub Studio branch to the MacroFlow workflow JSON. Idempotent and non-destructive.

  python3 patch_workflow.py IN.json OUT.json

Default behaviour is unchanged. With the env variable MICROFLOW_STUDIO_MODE=1 the run goes:
  Topic Approved? -> Studio Mode Check -> Studio Mode? -> GH Studio Run -> Studio Meta -> Parse JSON
  -> Studio Item? -> Script Quality Gate -> (Record Topic (Reserve) | Studio After Gate -> Studio Gate? -> Check Final Video)
  and from there the existing tail (thumbnail, YouTube upload, social posts, sheet update) runs as before.
Otherwise the original path (Model Controller ... scenes ... Concat) runs exactly as before.
"""
import json, sys, uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
NS = uuid.UUID("6f1c2f2e-5a11-4d6f-9a52-0a7e1c0de001")


def nid(name):
    return str(uuid.uuid5(NS, name))


def code_node(name, js, pos, mode=None):
    p = {"jsCode": js}
    if mode:
        p["mode"] = mode
    return {"id": nid(name), "name": name, "type": "n8n-nodes-base.code", "typeVersion": 2, "position": pos, "parameters": p, "waitBetweenTries": 1000}


def if_node(name, left, pos):
    return {"id": nid(name), "name": name, "type": "n8n-nodes-base.if", "typeVersion": 2, "position": pos, "waitBetweenTries": 1000,
            "parameters": {"combinator": "and", "conditions": [{"left": left, "operator": "equals", "right": "yes"}]}}


MODE_CHECK = """// Studio switch: MICROFLOW_STUDIO_MODE=1 (Service or Global Environment) sends the video to GitHub Actions.
let on = 'no';
try { const v = String($env.MICROFLOW_STUDIO_MODE || '').trim().toLowerCase(); if (v === '1' || v === 'true' || v === 'on') on = 'yes'; } catch (e) { on = 'no'; }
return [{ json: Object.assign({}, $json || {}, { studioOn: on }) }];
"""

STUDIO_META = """// Reads the metadata written by the GitHub Studio run and shapes it like the script writer's output,
// so every downstream node (quality gate, thumbnail, YouTube meta, sheet) works unchanged.
let m = {};
try { m = JSON.parse(String($readFileText('/tmp/studio_meta.json') || '{}')); } catch (e) { throw new Error('STUDIO_META_MISSING: /tmp/studio_meta.json could not be read'); }
if (!m || !m.title || !Array.isArray(m.scenes) || !m.scenes.length) throw new Error('STUDIO_META_INVALID: title/scenes missing');
try { const w = $getWorkflowStaticData('global'); let e = 'na'; try { e = String(($execution && $execution.id) || 'na'); } catch (x) {} w.studioExec = e; w.finalSceneCount = m.scenes.length; } catch (e) {}
return [{ json: Object.assign({}, m, { studioFlag: 'yes' }) }];
"""

AFTER_GATE = """// Marks items that belong to a Studio run so they skip the scene loop and go straight to the final-video check.
let route = 'no';
try { const w = $getWorkflowStaticData('global'); let e = 'na'; try { e = String(($execution && $execution.id) || 'na'); } catch (x) {} if (w.studioExec && w.studioExec === e) route = 'yes'; } catch (e) { route = 'no'; }
return [{ json: Object.assign({}, $json || {}, { studioRoute: route }) }];
"""


def run_node():
    src = (HERE / "dispatch.py").read_text(encoding="utf-8")
    for bad in ("{{", "}}", "'''", "$"):
        assert bad not in src, f"dispatch.py contains {bad!r}, unsafe to embed"
    code = ("import os, subprocess, sys\n"
            "SRC = r'''" + src + "'''\n"
            "open('/tmp/studio_dispatch.py', 'w', encoding='utf-8').write(SRC)\n"
            "TOPIC = r\"\"\"{{ $node[\"Pick Story Topic\"].json.category }}\"\"\"\n"
            "CAT = r\"\"\"{{ $node[\"Pick Story Topic\"].json.category }}\"\"\"\n"
            "print('STUDIO_RUN_START (all steps run on GitHub Actions)', flush=True)\n"
            "sys.exit(subprocess.run(['python3', '/tmp/studio_dispatch.py', '--topic', TOPIC.strip(), '--category', CAT.strip(), '--out', '/tmp']).returncode)\n")
    return {"id": nid("GH Studio Run"), "name": "GH Studio Run", "type": "n8n-nodes-base.executeCommand", "typeVersion": 1,
            "position": [800, 1500], "retryOnFail": False, "waitBetweenTries": 3000,
            "parameters": {"args": ["-c", code], "binary": "python3"}}


def link(c, src, outs):
    c[src] = {"main": [[{"node": t, "type": "main", "index": 0} for t in o] for o in outs]}


def patch(wf):
    names = {n["name"] for n in wf["nodes"]}
    if "GH Studio Run" in names:
        return wf, False
    by = {n["name"]: n for n in wf["nodes"]}
    c = wf["connections"]
    assert c["Topic Approved?"]["main"][0][0]["node"] == "Model Controller", "unexpected graph: Topic Approved? -> Model Controller"
    assert [t["node"] for t in c["Parse JSON"]["main"][0]] == ["QC Precheck"], "unexpected graph at Parse JSON"
    assert {t["node"] for t in c["Script Quality Gate"]["main"][0]} == {"Record Topic (Reserve)", "Ensure Scenes Data"}, "unexpected graph at Script Quality Gate"
    # 1) Parse JSON passes a Studio item through untouched (every other node keeps reading $node("Parse JSON").json)
    pj = by["Parse JSON"]["parameters"]["jsCode"]
    pj = "if ($json && $json.studioFlag === 'yes') { return { json: $json }; }   // Studio run: script already built on GitHub\n" + pj
    by["Parse JSON"]["parameters"]["jsCode"] = pj
    # 2) Execution Log no longer depends on a node that does not run in Studio mode
    el = by["Execution Log"]["parameters"]["jsCode"]
    old = '$node("Wait All Scenes").json.sceneCount'
    assert el.count(old) == 1
    by["Execution Log"]["parameters"]["jsCode"] = el.replace(old, '(()=>{try{return $node("Wait All Scenes").json.sceneCount;}catch(e){try{return ($node("Parse JSON").json.scenes||[]).length;}catch(e2){return 0;}}})()')
    # 3) new nodes
    new = [code_node("Studio Mode Check", MODE_CHECK, [640, 1500]),
           if_node("Studio Mode?", "{{ $json.studioOn }}", [720, 1500]),
           run_node(),
           code_node("Studio Meta", STUDIO_META, [960, 1500]),
           if_node("Studio Item?", "{{ $json.studioFlag }}", [1100, 1500]),
           code_node("Studio After Gate", AFTER_GATE, [1240, 1500]),
           if_node("Studio Gate?", "{{ $json.studioRoute }}", [1380, 1500])]
    wf["nodes"].extend(new)
    # 4) wiring
    link(c, "Topic Approved?", [["Studio Mode Check"], [t["node"] for t in c["Topic Approved?"]["main"][1]]])
    link(c, "Studio Mode Check", [["Studio Mode?"]])
    link(c, "Studio Mode?", [["GH Studio Run"], ["Model Controller"]])
    link(c, "GH Studio Run", [["Studio Meta"]])
    link(c, "Studio Meta", [["Parse JSON"]])
    link(c, "Parse JSON", [["Studio Item?"]])
    link(c, "Studio Item?", [["Script Quality Gate"], ["QC Precheck"]])
    link(c, "Script Quality Gate", [["Record Topic (Reserve)", "Studio After Gate"]])
    link(c, "Studio After Gate", [["Studio Gate?"]])
    link(c, "Studio Gate?", [["Check Final Video"], ["Ensure Scenes Data"]])
    wf["name"] = wf.get("name", "") + " + GitHub Studio"
    return wf, True


if __name__ == "__main__":
    wf = json.load(open(sys.argv[1], encoding="utf-8"))
    wf, changed = patch(wf)
    json.dump(wf, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("patched" if changed else "already patched", "->", sys.argv[2])
