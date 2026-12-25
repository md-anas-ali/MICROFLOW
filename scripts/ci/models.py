#!/usr/bin/env python3
"""Model weights for the 3D pipeline: plan what this runner needs, fetch it (Hugging Face), cache-key it, mirror it through GitHub Releases.

  python3 scripts/ci/models.py plan  [--dry-run]            JSON: tier, bundles, files, GB, cache key   (also writes $GITHUB_OUTPUT: key, bundles, gb)
  python3 scripts/ci/models.py fetch [--bundles a,b] [--snapshots kokoro,whisper_base] [--dry-run]
  python3 scripts/ci/models.py mirror-push --tag models-v1 [--bundles ...]   chunks (<1.9 GB) every file into Release assets (gh CLI)
  python3 scripts/ci/models.py mirror-pull --tag models-v1 [--bundles ...]

actions/cache is limited to 10 GB per repository, so the workflow caches in separate groups (small things always, big weights only when they fit) and this
script downloads whatever is still missing at full runner speed from Hugging Face. A Release mirror covers the case where Hugging Face is blocked.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from engine import modelcatalog as mc, runtime                     # noqa: E402
from engine.render import hardware                               # noqa: E402

CHUNK = 1_900_000_000


def current_plan(dry: bool) -> dict:
    hw = hardware.detect_ml()
    plan = hardware.plan_models(hw, dry_run=dry)
    return {"hw": hw, "plan": plan, "bundles": hardware.bundles_for(plan)}


def files_for(bundles: list[str]) -> list[str]:
    return sorted({k for b in bundles for k in mc.BUNDLES[b]})


def snapshots_for(plan: dict, args_snaps: str | None = None) -> list[str]:
    if args_snaps is not None:
        return [x for x in args_snaps.split(",") if x]
    snaps = ["whisper_tiny"]
    return snaps


def cache_key(parts: list[str]) -> str:
    return "models-v1-" + hashlib.sha1("|".join(sorted(parts)).encode()).hexdigest()[:12]


def present(key: str, root: Path) -> bool:
    _, _, dest, name, _ = mc.FILES[key]
    f = root / dest / name
    return f.is_file() and f.stat().st_size > 1_000_000


def fetch_file(key: str, root: Path) -> None:
    from huggingface_hub import hf_hub_download
    repo, path, dest, name, gb = mc.FILES[key]
    if present(key, root):
        print(f"  have  {name}")
        return
    runtime.ensure_disk(root, gb + 1, name)
    print(f"  fetch {repo}/{path} ({gb} GB)")
    tmp = root / ".dl"
    got = hf_hub_download(repo_id=repo, filename=path, local_dir=str(tmp), token=os.environ.get("HF_TOKEN") or None)
    (root / dest).mkdir(parents=True, exist_ok=True)
    shutil.move(got, root / dest / name)
    shutil.rmtree(tmp, ignore_errors=True)



def fetch_wan_13b_gguf(root: Path) -> None:
    from huggingface_hub import HfApi, hf_hub_download
    unet_dir = root / "unet"
    unet_dir.mkdir(parents=True, exist_ok=True)
    for f in unet_dir.glob("*.gguf"):
        if not mc.is_wan_13b_t2v(f.name):
            print(f"  remove wrong file from unet/: {f.name}")     # e.g. the umt5 text encoder fetched by an older version
            f.unlink()
    have = next((f for f in unet_dir.glob("*.gguf") if f.stat().st_size > 10_000_000), None)
    if have:
        print(f"  have  {have.name}")
        return
    api = HfApi(token=os.environ.get("HF_TOKEN") or None)
    for repo_id in mc.WAN_13B_GGUF_REPOS:
        try:
            files = api.list_repo_files(repo_id)
            match = next((f for f in files if mc.is_wan_13b_t2v(f)), None)
            if match:
                print(f"  fetch {repo_id}/{match}")
                hf_hub_download(repo_id=repo_id, filename=match, local_dir=str(unet_dir), token=os.environ.get("HF_TOKEN") or None)
                return
        except Exception as e:  # noqa: BLE001
            print(f"  skip  {repo_id}: {e}")
    fetch_file("wan_13b_unet_gguf", root)


def fetch_snapshot(name: str, root: Path) -> None:
    from huggingface_hub import snapshot_download
    repo, gb, lic = mc.SNAPSHOTS[name]
    print(f"  snapshot {repo} ({gb} GB, {lic})")
    snapshot_download(repo_id=repo, cache_dir=str(root / "hf" / "hub"), token=os.environ.get("HF_TOKEN") or None)


def gh(*a: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *a], capture_output=True, text=True)


def mirror_push(tag: str, keys: list[str], root: Path) -> None:
    if gh("release", "view", tag).returncode != 0:
        gh("release", "create", tag, "--title", "Model mirror", "--notes", "Chunked model weights for ephemeral runners (scripts/ci/models.py).", "--latest=false")
    for k in keys:
        _, _, dest, name, _ = mc.FILES[k]
        src = root / dest / name
        if not src.is_file():
            continue
        prefix = root / ".mirror" / f"{dest}__{name}.part-"
        prefix.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["split", "-b", str(CHUNK), "-d", "-a", "3", str(src), str(prefix)], check=True)
        parts = sorted(prefix.parent.glob(prefix.name + "*"))
        r = gh("release", "upload", tag, *map(str, parts), "--clobber")
        print(f"  pushed {name}: {len(parts)} part(s) {'ok' if r.returncode == 0 else r.stderr[-120:]}")
        for p in parts:
            p.unlink(missing_ok=True)


def mirror_pull(tag: str, keys: list[str], root: Path) -> None:
    for k in keys:
        _, _, dest, name, _ = mc.FILES[k]
        if present(k, root):
            continue
        pat = f"{dest}__{name}.part-*"
        d = root / ".mirror"
        d.mkdir(parents=True, exist_ok=True)
        if gh("release", "download", tag, "--pattern", pat, "--dir", str(d), "--clobber").returncode != 0:
            print(f"  mirror has no {name}")
            continue
        (root / dest).mkdir(parents=True, exist_ok=True)
        with open(root / dest / name, "wb") as out:
            for part in sorted(d.glob(pat)):
                with open(part, "rb") as f:
                    shutil.copyfileobj(f, out, 16 * 2**20)
                part.unlink()
        print(f"  restored {name} from the mirror")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "fetch", "mirror-push", "mirror-pull"])
    ap.add_argument("--bundles", default=None, help="comma list (default: what this hardware needs)")
    ap.add_argument("--snapshots", default=None)
    ap.add_argument("--tag", default="models-v1")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--root", default=None)
    a = ap.parse_args()
    root = Path(a.root) if a.root else runtime.models_root()
    cur = current_plan(a.dry_run or os.environ.get("ENGINE_DRY_RUN") == "1")
    bundles = [b for b in a.bundles.split(",") if b] if a.bundles is not None else cur["bundles"]
    keys = files_for(bundles)
    snaps = snapshots_for(cur["plan"], a.snapshots)
    gb = round(sum(mc.FILES[k][4] for k in keys) + sum(mc.SNAPSHOTS[s][1] for s in snaps), 1)
    if a.cmd == "plan":
        out = {"tier": cur["plan"]["tier"], "plan": cur["plan"], "bundles": bundles, "files": [mc.FILES[k][3] for k in keys], "snapshots": snaps, "gb": gb,
               "key": cache_key(keys + snaps)}
        print(json.dumps(out, indent=2))
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write(f"key={out['key']}\nbundles={','.join(bundles)}\ngb={gb}\nllm={cur['plan']['llm']}\nwan={cur['plan']['wan']}\ntier={out['tier']}\n")
        return 0
    if a.cmd == "fetch":
        print(f"fetching {len(keys)} file(s) + {len(snaps)} snapshot(s), about {gb} GB, into {root}")
        for k in keys:
            if k == "wan_13b_unet_gguf":
                fetch_wan_13b_gguf(root)
            else:
                fetch_file(k, root)
        os.environ["HF_HOME"] = str(root / "hf")
        for s in snaps:
            fetch_snapshot(s, root)
        return 0
    (mirror_push if a.cmd == "mirror-push" else mirror_pull)(a.tag, keys, root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
