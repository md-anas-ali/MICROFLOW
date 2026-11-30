#!/usr/bin/env python3
"""gh-render worker: runs INSIDE the GitHub Actions job (.github/workflows/render-video.yml).

Reads manifest.json and the uploaded scripts/inputs from the job's release, puts each input at
its original path (/tmp/...), runs the scripts in order with python3 (cwd /tmp, output goes to
this Actions log live), writes progress.json after every step, then uploads the outputs and
done.json to the same release. The first script is required; a failing later script is
recorded in done.json but does not fail the job. It holds no credentials: the only token used
is GH_TOKEN, which the workflow provides for the release.
"""
import argparse, glob, json, os, shutil, subprocess, sys, time

IN = "/tmp/mf_in"
RUN = "/tmp/mf_run"


def gh(args):
    return subprocess.run(["gh"] + args, capture_output=True, text=True)


def upload(tag, path, repo):
    r = gh(["release", "upload", tag, path, "--clobber", "--repo", repo])
    if r.returncode != 0:
        print(f"[worker] upload {os.path.basename(path)} failed: {(r.stderr or '')[-300:]}", flush=True)
    return r.returncode == 0


def progress(tag, repo, phase, detail):
    p = os.path.join(RUN, "progress.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"phase": phase, "detail": detail, "t": int(time.time())}, fh)
    print(f"MF_PROGRESS {phase}: {detail}", flush=True)
    upload(tag, p, repo)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    a = ap.parse_args()
    repo = os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        sys.exit("GH_REPO missing")
    t_start = time.time()
    shutil.rmtree(IN, ignore_errors=True)
    shutil.rmtree(RUN, ignore_errors=True)
    os.makedirs(IN)
    os.makedirs(RUN)

    r = gh(["release", "download", a.tag, "--pattern", "*", "--dir", IN, "--repo", repo])
    if r.returncode != 0:
        sys.exit("release download failed: " + (r.stderr or "")[-400:])
    with open(os.path.join(IN, "manifest.json"), encoding="utf-8") as fh:
        m = json.load(fh)

    for inp in m["inputs"]:
        dest = inp["dest"]
        os.makedirs(os.path.dirname(dest) or "/tmp", exist_ok=True)
        shutil.copyfile(os.path.join(IN, inp["asset"]), dest)
    print(f"[worker] {len(m['inputs'])} input file(s) placed", flush=True)

    scripts = []
    for s in m["scripts"]:
        dst = os.path.join(RUN, s["name"])
        shutil.copyfile(os.path.join(IN, s["asset"]), dst)
        scripts.append(dst)

    env = dict(os.environ)
    env.update(m.get("env", {}))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MF_GH_WORKER"] = "1"

    steps, ok, outputs = [], False, []
    try:
        n = len(scripts)
        for i, sp in enumerate(scripts):
            name = os.path.basename(sp)
            progress(a.tag, repo, "step", f"{i + 1}/{n} {name} running")
            t0 = time.time()
            rc = subprocess.run(["python3", "-u", sp], cwd="/tmp", env=env).returncode
            steps.append({"name": name, "rc": rc, "seconds": round(time.time() - t0)})
            progress(a.tag, repo, "step", f"{i + 1}/{n} {name} finished rc={rc}")
            if rc != 0 and i == 0:
                break
        seen = set()
        for pattern in m["outputs"]:
            for f in sorted(glob.glob(pattern)):
                base = os.path.basename(f)
                if base in seen or not os.path.isfile(f) or os.path.getsize(f) == 0:
                    continue
                seen.add(base)
                if upload(a.tag, f, repo):
                    outputs.append({"name": base, "path": f})
        ok = bool(steps) and steps[0]["rc"] == 0 and bool(outputs)
    except Exception as e:  # always report back, so the Render side does not wait for the timeout
        print(f"[worker] crashed: {e!r}", flush=True)
    finally:
        done = {"ok": ok, "job_id": m.get("job_id"), "steps": steps, "outputs": outputs,
                "seconds": round(time.time() - t_start)}
        dp = os.path.join(RUN, "done.json")
        with open(dp, "w", encoding="utf-8") as fh:
            json.dump(done, fh)
        upload(a.tag, dp, repo)
        print(f"[worker] done ok={ok} steps={steps} outputs={[o['name'] for o in outputs]}", flush=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
