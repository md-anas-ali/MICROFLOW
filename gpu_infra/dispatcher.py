#!/usr/bin/env python3
"""
gpu_infra/dispatcher.py
=======================
Hardware-agnostic, multi-provider, multi-account Cloud GPU dispatcher.

It wakes ONE cloud GPU node that boots `gpu_infra/bootstrap.sh`, registers itself
as an *ephemeral* GitHub Actions self-hosted runner and picks up Job 2 of
`.github/workflows/gpu_t2v_pipeline.yml`.

No GPU model names are hardcoded anywhere. GPU selection is driven by:
  * a minimum VRAM requirement (`min_vram_gb`), and/or
  * provider-specific identifiers that YOU put in the account's "options"
    (e.g. a machine/hardware id) - the code never invents them.

Secret: GPU_ACCOUNTS_JSON  (a JSON list, one entry per account)
-----------------------------------------------------------------
[
  {
    "provider": "runpod",              # see CONNECTORS below
    "name": "runpod-main",             # unique label, used in logs + terminate
    "priority": 10,                    # LOWER number = tried FIRST
    "enabled": true,                   # optional, default true
    "credentials": { "api_key": "..." },
    "options": { "image": "nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04",
                 "min_vram_gb": 16 }
  },
  { "provider": "kaggle", "name": "kaggle-a", "priority": 20,
    "credentials": {"username": "...", "key": "..."} },
  { "provider": "kaggle", "name": "kaggle-b", "priority": 21,
    "credentials": {"username": "...", "key": "..."} }
]

Credentials / options per provider are documented on each connector class.

Commands
--------
  dispatcher.py validate                      # offline sanity check of the secret
  dispatcher.py dispatch  [--min-vram-gb N]   # wake the best available GPU
  dispatcher.py terminate --handle '<json>'   # tear down what dispatch started

Environment (dispatch)
  GPU_ACCOUNTS_JSON   required
  RUNNER_TOKEN        GitHub runner *registration* token (short lived)
  RUNNER_ADMIN_TOKEN  PAT with repo Administration:read, used only to poll
                      "is the runner online yet?" (GITHUB_TOKEN cannot list runners)
  GITHUB_REPOSITORY   owner/repo

HONEST NOTE: connectors talk to 10 different third-party APIs that change often
and I could not exercise them against live accounts. Every connector fails
closed (raises LaunchError -> dispatcher rotates to the next account), so a
broken connector costs you a rotation, never a stuck run. Spots most likely to
need a tweak are marked  # VERIFY.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.error
import urllib.request
from pathlib import Path

# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
SECRETS: set = set()          # every secret value we ever see; scrubbed from logs


def scrub(text: str) -> str:
    for s in SECRETS:
        if s and len(s) > 5:
            text = text.replace(s, "***")
    return text


def log(msg: str) -> None:
    print(scrub(msg), flush=True)


def mask(value: str) -> None:
    """Register a value as secret (also tells GitHub Actions to mask it)."""
    # short values (usernames etc.) are not masked: masking "u" would garble every log line
    if value and len(value) >= 8:
        SECRETS.add(value)
        print(f"::add-mask::{value}", flush=True)


class LaunchError(Exception):
    """Provider could not start a node (any reason) -> rotate."""


class QuotaError(LaunchError):
    """Provider says quota / credits / capacity exhausted -> rotate."""


QUOTA_WORDS = ("quota", "insufficient", "no capacity", "no available", "balance",
               "out of credit", "limit reached", "not enough", "unavailable")


def http(method, url, headers=None, body=None, timeout=60):
    data, h = None, dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    h.setdefault("User-Agent", "gpu-dispatcher/1.0")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode(errors="replace") or "{}"
    except urllib.error.HTTPError as e:
        txt = e.read().decode(errors="replace")[:600]
        cls = QuotaError if (e.code in (402, 429) or
                             any(w in txt.lower() for w in QUOTA_WORDS)) else LaunchError
        raise cls(f"HTTP {e.code} {method} {url.split('?')[0]}: {txt}")
    except (urllib.error.URLError, TimeoutError) as e:
        raise LaunchError(f"network error {method} {url.split('?')[0]}: {e}")
    try:
        return json.loads(txt)
    except ValueError:
        return {"_raw": txt}


class Ctx:
    """Everything a node needs to boot and register as a runner."""

    def __init__(self, repo, run_id, label, runner_token, bootstrap_text,
                 min_vram_gb, max_lifetime_min):
        self.repo, self.run_id, self.label = repo, run_id, label
        self.bootstrap_b64 = base64.b64encode(bootstrap_text.encode()).decode()
        self.min_vram_gb = min_vram_gb
        self.env = {
            "REPO_URL": f"https://github.com/{repo}",
            "RUNNER_TOKEN": runner_token,
            "RUNNER_LABELS": label,
            "RUN_ID": str(run_id),
            "MIN_VRAM_GB": str(min_vram_gb),
            "MAX_LIFETIME_MIN": str(max_lifetime_min),
        }

    def shell_command(self, provider: str) -> str:
        """One-liner for container-style providers: decode + run bootstrap.sh."""
        return ("echo %s | base64 -d > /tmp/bootstrap.sh && "
                "PROVIDER=%s bash /tmp/bootstrap.sh" % (self.bootstrap_b64, provider))

    def python_wrapper(self, provider: str) -> str:
        """Python script (for Kaggle / Modal / Lightning / Beam) that runs bootstrap."""
        payload = json.dumps({"env": {**self.env, "PROVIDER": provider},
                              "script_b64": self.bootstrap_b64})
        return ("import base64, json, os, subprocess\n"
                "P = json.loads(%r)\n" % payload +
                textwrap.dedent("""
                env = dict(os.environ); env.update(P["env"])
                script = base64.b64decode(P["script_b64"]).decode()
                open("/tmp/bootstrap.sh", "w").write(script)
                subprocess.run(["bash", "/tmp/bootstrap.sh"], env=env)
                """))


def opt(acct, key, default=None):
    return (acct.get("options") or {}).get(key, default)


def cred(acct, key):
    v = (acct.get("credentials") or {}).get(key)
    if not v:
        raise LaunchError(f"account '{acct.get('name')}' missing credentials.{key}")
    mask(str(v))
    return str(v)


DEFAULT_IMAGE = "nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04"   # a CUDA base image, not a GPU


# --------------------------------------------------------------------------- #
# connectors  (launch -> ref dict ; terminate(ref))
# --------------------------------------------------------------------------- #
class RunPod:
    """credentials: api_key | options: image, min_vram_gb, gpu_type_ids[], cloud_type, disk_gb
    If gpu_type_ids is omitted the API is asked for every GPU type with >= min VRAM."""

    @staticmethod
    def launch(ctx, a):
        key = cred(a, "api_key")
        ids = opt(a, "gpu_type_ids")
        if not ids:
            q = {"query": "query{gpuTypes{id memoryInGb}}"}
            r = http("POST", f"https://api.runpod.io/graphql?api_key={key}", body=q)
            types = (r.get("data") or {}).get("gpuTypes") or []
            need = opt(a, "min_vram_gb", ctx.min_vram_gb)
            ids = [t["id"] for t in sorted(types, key=lambda t: t.get("memoryInGb", 0))
                   if t.get("memoryInGb", 0) >= need]
            if not ids:
                raise QuotaError("RunPod lists no GPU type meeting the VRAM minimum")
        body = {
            "name": f"t2v-{ctx.run_id}", "imageName": opt(a, "image", DEFAULT_IMAGE),
            "gpuTypeIds": ids, "gpuCount": 1,
            "cloudType": opt(a, "cloud_type", "COMMUNITY"),
            "containerDiskInGb": opt(a, "disk_gb", 80), "volumeInGb": 0,
            "env": {**ctx.env, "PROVIDER": "runpod"},
            "dockerStartCmd": ["bash", "-c", ctx.shell_command("runpod")],
        }
        r = http("POST", "https://rest.runpod.io/v1/pods",
                 {"Authorization": f"Bearer {key}"}, body)
        if not r.get("id"):
            raise LaunchError(f"RunPod: no pod id in response: {r}")
        return {"pod_id": r["id"]}

    @staticmethod
    def terminate(ref, a):
        http("DELETE", f"https://rest.runpod.io/v1/pods/{ref['pod_id']}",
             {"Authorization": f"Bearer {cred(a, 'api_key')}"})


class VastAI:
    """credentials: api_key | options: image, min_vram_gb, disk_gb, max_price_per_hour"""

    @staticmethod
    def launch(ctx, a):                                        # VERIFY (API shapes)
        h = {"Authorization": f"Bearer {cred(a, 'api_key')}"}
        q = {"gpu_ram": {"gte": opt(a, "min_vram_gb", ctx.min_vram_gb) * 1000},
             "rentable": {"eq": True}, "verified": {"eq": True}, "num_gpus": {"eq": 1},
             "order": [["dph_total", "asc"]], "limit": 5, "type": "on-demand"}
        if opt(a, "max_price_per_hour"):
            q["dph_total"] = {"lte": opt(a, "max_price_per_hour")}
        offers = http("POST", "https://console.vast.ai/api/v0/bundles/", h, q).get("offers") or []
        if not offers:
            raise QuotaError("Vast.ai: no offers meet requirements")
        last = None
        for o in offers:
            try:
                r = http("PUT", f"https://console.vast.ai/api/v0/asks/{o['id']}/", h, {
                    "client_id": "me", "image": opt(a, "image", DEFAULT_IMAGE),
                    "disk": opt(a, "disk_gb", 80), "env": {**ctx.env, "PROVIDER": "vastai"},
                    "onstart": ctx.shell_command("vastai")})
                if r.get("new_contract"):
                    return {"instance_id": r["new_contract"]}
            except LaunchError as e:
                last = e
        raise last or LaunchError("Vast.ai: could not rent any offer")

    @staticmethod
    def terminate(ref, a):
        http("DELETE", f"https://console.vast.ai/api/v0/instances/{ref['instance_id']}/",
             {"Authorization": f"Bearer {cred(a, 'api_key')}"})


class Kaggle:
    """credentials: username, key | needs `pip install kaggle` and a phone-verified account
    (GPU + internet). The kernel is private; it ends when bootstrap exits."""

    @staticmethod
    def launch(ctx, a):
        user, key = cred(a, "username"), cred(a, "key")
        slug = re.sub(r"[^a-z0-9-]", "-", f"t2v-runner-{ctx.run_id}-{a['name']}".lower())[:50]
        d = Path(tempfile.mkdtemp())
        (d / "script.py").write_text(ctx.python_wrapper("kaggle"))
        (d / "kernel-metadata.json").write_text(json.dumps({
            "id": f"{user}/{slug}", "title": slug, "code_file": "script.py",
            "language": "python", "kernel_type": "script", "is_private": "true",
            "enable_gpu": "true", "enable_internet": "true"}))
        env = {**os.environ, "KAGGLE_USERNAME": user, "KAGGLE_KEY": key}
        p = subprocess.run(["kaggle", "kernels", "push", "-p", str(d)], env=env,
                           capture_output=True, text=True)
        out = scrub(p.stdout + p.stderr)
        if p.returncode != 0 or "error" in out.lower():
            raise (QuotaError if "quota" in out.lower() else LaunchError)(f"kaggle push: {out[:400]}")
        return {"kernel": f"{user}/{slug}"}

    @staticmethod
    def terminate(ref, a):
        log("kaggle: kernels cannot be cancelled via CLI; bootstrap self-exits (hard cap = Kaggle session limit)")


class Modal:
    """credentials: token_id, token_secret | options: gpu (default "any" = Modal picks),
    needs `pip install modal`."""

    @staticmethod
    def launch(ctx, a):
        env = {**os.environ, "MODAL_TOKEN_ID": cred(a, "token_id"),
               "MODAL_TOKEN_SECRET": cred(a, "token_secret")}
        app = re.sub(r"[^a-z0-9-]", "-", f"t2v-{ctx.run_id}-{a['name']}".lower())[:60]
        code = textwrap.dedent('''
            import modal
            app = modal.App(%r)
            image = modal.Image.debian_slim().apt_install("curl", "git", "jq", "ca-certificates")
            SCRIPT = %r
            @app.function(gpu=%r, image=image, timeout=%d)
            def runner():
                exec(SCRIPT)
            @app.local_entrypoint()
            def main():
                runner.spawn()
        ''') % (app, ctx.python_wrapper("modal"), opt(a, "gpu", "any"),
                int(ctx.env["MAX_LIFETIME_MIN"]) * 60)
        f = Path(tempfile.mkdtemp()) / "app.py"
        f.write_text(code)
        p = subprocess.run(["modal", "run", "--detach", str(f)], env=env,
                           capture_output=True, text=True)
        if p.returncode != 0:
            out = scrub(p.stdout + p.stderr)[-500:]
            raise (QuotaError if "quota" in out.lower() or "limit" in out.lower() else LaunchError)(out)
        return {"app": app}

    @staticmethod
    def terminate(ref, a):                                      # VERIFY (CLI accepts name?)
        env = {**os.environ, "MODAL_TOKEN_ID": cred(a, "token_id"),
               "MODAL_TOKEN_SECRET": cred(a, "token_secret")}
        subprocess.run(["modal", "app", "stop", ref["app"]], env=env, capture_output=True)


class Lightning:
    """credentials: user_id, api_key | options: teamspace, user (owner name), machine
    (a lightning_sdk.Machine member name taken from YOUR config), needs `pip install lightning-sdk`."""

    @staticmethod
    def _studio(a):
        os.environ["LIGHTNING_USER_ID"] = cred(a, "user_id")
        os.environ["LIGHTNING_API_KEY"] = cred(a, "api_key")
        from lightning_sdk import Studio                        # VERIFY (SDK surface)
        return Studio(name=opt(a, "studio", "t2v-runner"), teamspace=opt(a, "teamspace"),
                      user=opt(a, "user"), create_ok=True)

    @staticmethod
    def launch(ctx, a):
        try:
            from lightning_sdk import Machine
            s = Lightning._studio(a)
            m = opt(a, "machine")
            if not m:
                raise LaunchError("lightning: options.machine is required (name of a Machine member)")
            s.start(machine=getattr(Machine, m))
            exports = " ".join(f"{k}={json.dumps(v)}" for k, v in {**ctx.env, "PROVIDER": "lightning"}.items())
            s.run(f"echo {ctx.bootstrap_b64} | base64 -d > /tmp/bootstrap.sh && "
                  f"nohup env {exports} bash /tmp/bootstrap.sh > /tmp/bootstrap.log 2>&1 &")
        except LaunchError:
            raise
        except Exception as e:
            raise LaunchError(f"lightning: {e}")
        return {"studio": opt(a, "studio", "t2v-runner")}

    @staticmethod
    def terminate(ref, a):
        try:
            Lightning._studio(a).stop()
        except Exception as e:
            log(f"lightning stop: {e}")


class Beam:
    """credentials: token | options: gpu (Beam gpu identifier from YOUR config), cpu, memory
    needs `pip install beam-client`."""

    @staticmethod
    def launch(ctx, a):                                         # VERIFY (SDK surface)
        gpu = opt(a, "gpu")
        if not gpu:
            raise LaunchError("beam: options.gpu is required")
        env = {**os.environ, "BEAM_TOKEN": cred(a, "token")}
        code = textwrap.dedent('''
            from beam import function, Image
            SCRIPT = %r
            @function(gpu=%r, cpu=%r, memory=%r, timeout=%d,
                      image=Image(python_version="python3.11").add_commands(
                          ["apt-get update && apt-get install -y curl git jq"]))
            def runner():
                exec(SCRIPT)
            if __name__ == "__main__":
                runner.submit()
        ''') % (ctx.python_wrapper("beam"), gpu, opt(a, "cpu", 4), opt(a, "memory", "16Gi"),
                int(ctx.env["MAX_LIFETIME_MIN"]) * 60)
        f = Path(tempfile.mkdtemp()) / "app.py"
        f.write_text(code)
        p = subprocess.run([sys.executable, str(f)], env=env, capture_output=True, text=True)
        if p.returncode != 0:
            raise LaunchError(scrub(p.stdout + p.stderr)[-500:])
        return {}

    @staticmethod
    def terminate(ref, a):
        log("beam: task ends when bootstrap exits (timeout is set to the max lifetime)")


class Paperspace:
    """credentials: api_key | options: machine_type, template_id, region, disk_size
    (machine_type / template_id come from YOUR Paperspace account)."""

    @staticmethod
    def launch(ctx, a):                                         # VERIFY (field names)
        h = {"Authorization": f"Bearer {cred(a, 'api_key')}"}
        for k in ("machine_type", "template_id", "region"):
            if not opt(a, k):
                raise LaunchError(f"paperspace: options.{k} is required")
        env_lines = "\n".join(f"export {k}={json.dumps(v)}" for k, v in {**ctx.env, "PROVIDER": "paperspace"}.items())
        script = "#!/bin/bash\n" + env_lines + "\n" + base64.b64decode(ctx.bootstrap_b64).decode()
        sc = http("POST", "https://api.paperspace.com/v1/startup-scripts", h,
                  {"name": f"t2v-{ctx.run_id}", "script": script, "isRunOnce": True, "isEnabled": True})
        m = http("POST", "https://api.paperspace.com/v1/machines", h, {
            "name": f"t2v-{ctx.run_id}", "machineType": opt(a, "machine_type"),
            "templateId": opt(a, "template_id"), "region": opt(a, "region"),
            "diskSize": opt(a, "disk_size", 100), "startOnCreate": True,
            "startupScriptId": (sc.get("data") or sc).get("id")})
        mid = (m.get("data") or m).get("id")
        if not mid:
            raise LaunchError(f"paperspace: no machine id: {m}")
        return {"machine_id": mid}

    @staticmethod
    def terminate(ref, a):
        http("DELETE", f"https://api.paperspace.com/v1/machines/{ref['machine_id']}",
             {"Authorization": f"Bearer {cred(a, 'api_key')}"})


class Saturn:
    """credentials: api_token | options: base_url, resource_id, resource_type
    (default "jupyter_servers"). The resource must already exist in Saturn Cloud with a GPU
    instance size; we PATCH its start_script and start it."""

    @staticmethod
    def launch(ctx, a):                                         # VERIFY (endpoints)
        base = opt(a, "base_url", "https://app.community.saturnenterprise.io").rstrip("/")
        rid, rtype = opt(a, "resource_id"), opt(a, "resource_type", "jupyter_servers")
        if not rid:
            raise LaunchError("saturn: options.resource_id is required")
        h = {"Authorization": f"token {cred(a, 'api_token')}"}
        env_lines = "\n".join(f"export {k}={json.dumps(v)}" for k, v in {**ctx.env, "PROVIDER": "saturn"}.items())
        script = env_lines + "\nnohup bash -c \"$(echo %s | base64 -d)\" >/tmp/bootstrap.log 2>&1 &" % ctx.bootstrap_b64
        http("PATCH", f"{base}/api/{rtype}/{rid}", h, {"start_script": script})
        http("POST", f"{base}/api/{rtype}/{rid}/start", h, {})
        return {"base_url": base, "resource_id": rid, "resource_type": rtype}

    @staticmethod
    def terminate(ref, a):
        http("POST", f"{ref['base_url']}/api/{ref['resource_type']}/{ref['resource_id']}/stop",
             {"Authorization": f"token {cred(a, 'api_token')}"}, {})


class ColabBridge:
    """Google Colab cannot be started by API. Run scripts/Free_GPU_Runner.ipynb (or any
    notebook that registers a runner) YOURSELF with a fixed label; this connector only
    checks that such a runner is online and idle, and routes the job to it.
    options: static_label (default "colab-bridge")."""

    @staticmethod
    def launch(ctx, a):
        return {"runner_label": opt(a, "static_label", "colab-bridge")}

    @staticmethod
    def terminate(ref, a):
        log("colab_bridge: nothing to terminate (notebook is user-managed)")


class HuggingFace:
    """credentials: token, username | options: hardware (HF Space hardware flavor from
    YOUR plan), image | needs `pip install huggingface_hub`. Creates a private Docker Space
    that runs bootstrap; terminate deletes the Space."""

    @staticmethod
    def launch(ctx, a):
        from huggingface_hub import HfApi                        # VERIFY (Space runtime behaviour)
        tok, user = cred(a, "token"), cred(a, "username")
        hw = opt(a, "hardware")
        if not hw:
            raise LaunchError("huggingface: options.hardware is required")
        repo = f"{user}/t2v-runner-{ctx.run_id}-{re.sub(r'[^a-z0-9-]', '-', a['name'].lower())}"[:90]
        api = HfApi(token=tok)
        try:
            api.create_repo(repo, repo_type="space", space_sdk="docker", private=True,
                            space_hardware=hw)
            for k, v in {**ctx.env, "PROVIDER": "huggingface"}.items():
                api.add_space_secret(repo, k, v)
            start = ("#!/bin/bash\n(python3 -m http.server 7860 >/dev/null 2>&1 &)\n"
                     + base64.b64decode(ctx.bootstrap_b64).decode())
            api.upload_file(path_or_fileobj=start.encode(), path_in_repo="start.sh",
                            repo_id=repo, repo_type="space")
            dockerfile = (f"FROM {opt(a, 'image', DEFAULT_IMAGE)}\n"
                          "RUN apt-get update && apt-get install -y curl git jq python3 python3-pip\n"
                          "COPY start.sh /start.sh\nCMD [\"bash\", \"/start.sh\"]\n")
            api.upload_file(path_or_fileobj=dockerfile.encode(), path_in_repo="Dockerfile",
                            repo_id=repo, repo_type="space")
        except Exception as e:
            msg = str(e)
            raise (QuotaError if any(w in msg.lower() for w in QUOTA_WORDS) else LaunchError)(f"huggingface: {msg[:300]}")
        return {"repo": repo}

    @staticmethod
    def terminate(ref, a):
        from huggingface_hub import HfApi
        HfApi(token=cred(a, "token")).delete_repo(ref["repo"], repo_type="space")


CONNECTORS = {"kaggle": Kaggle, "modal": Modal, "lightning": Lightning, "beam": Beam,
              "runpod": RunPod, "vastai": VastAI, "paperspace": Paperspace,
              "saturn": Saturn, "colab_bridge": ColabBridge, "huggingface": HuggingFace}


# --------------------------------------------------------------------------- #
# accounts + orchestration
# --------------------------------------------------------------------------- #
def load_accounts():
    raw = os.environ.get("GPU_ACCOUNTS_JSON", "").strip()
    if not raw:
        raise SystemExit("GPU_ACCOUNTS_JSON is empty - add the repository secret")
    try:
        accts = json.loads(raw)
    except ValueError as e:
        raise SystemExit(f"GPU_ACCOUNTS_JSON is not valid JSON: {e}")
    if not isinstance(accts, list):
        raise SystemExit("GPU_ACCOUNTS_JSON must be a JSON list")
    out, names = [], set()
    for i, a in enumerate(accts):
        a.setdefault("name", f"{a.get('provider', '?')}-{i}")
        if a["name"] in names:
            raise SystemExit(f"duplicate account name '{a['name']}'")
        names.add(a["name"])
        if a.get("provider") not in CONNECTORS:
            raise SystemExit(f"account '{a['name']}': unknown provider '{a.get('provider')}'")
        for v in (a.get("credentials") or {}).values():
            mask(str(v))
        if a.get("enabled", True):
            out.append(a)
    return sorted(out, key=lambda a: a.get("priority", 100))   # stable: ties keep list order


def runner_online(repo, label, admin_token):
    r = http("GET", f"https://api.github.com/repos/{repo}/actions/runners?per_page=100",
             {"Authorization": f"Bearer {admin_token}", "Accept": "application/vnd.github+json"})
    for rn in r.get("runners", []):
        if rn.get("status") == "online" and not rn.get("busy") and \
           any(l.get("name") == label for l in rn.get("labels", [])):
            return True
    return False


def cmd_validate(_):
    for a in load_accounts():
        print(f"  prio {a.get('priority', 100):>4}  {a['provider']:<13} {a['name']}")
    print("OK: GPU_ACCOUNTS_JSON parses; providers are known")
    return 0


def cmd_dispatch(args):
    accounts = load_accounts()
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["RUNNER_TOKEN"]
    admin = os.environ.get("RUNNER_ADMIN_TOKEN") or os.environ.get("GH_TOKEN", "")
    mask(token), mask(admin)
    if not admin:
        raise SystemExit("RUNNER_ADMIN_TOKEN is required to confirm the runner came online")
    bootstrap = Path(args.bootstrap).read_text()
    label = f"gpu-{args.run_id}"
    log(f"dispatching run {args.run_id}: {len(accounts)} enabled account(s), min VRAM {args.min_vram_gb} GB")

    for a in accounts:
        conn = CONNECTORS[a["provider"]]
        ctx = Ctx(repo, args.run_id, label, token, bootstrap, args.min_vram_gb, args.max_lifetime_min)
        log(f"-> trying {a['provider']} / {a['name']}")
        ref = None
        try:
            ref = conn.launch(ctx, a)
            want = ref.get("runner_label", label)
            deadline = time.time() + args.wait
            while time.time() < deadline:
                if runner_online(repo, want, admin):
                    handle = {"provider": a["provider"], "account": a["name"], "ref": ref}
                    log(f"runner '{want}' is online on {a['provider']} / {a['name']}")
                    if args.github_output:
                        with open(args.github_output, "a") as f:
                            f.write(f"runner_label={want}\n")
                            f.write(f"handle={json.dumps(handle, separators=(',', ':'))}\n")
                            f.write(f"provider={a['provider']}\n")
                    return 0
                time.sleep(15)
            raise LaunchError(f"runner did not come online within {args.wait}s "
                              "(bad image / too little VRAM / provider queue)")
        except LaunchError as e:
            log(f"   {type(e).__name__}: {e} -> rotating to next account")
            if ref:
                try:
                    conn.terminate(ref, a)
                except Exception as te:
                    log(f"   cleanup warning: {te}")
        except Exception as e:                     # never let one connector kill the run
            log(f"   unexpected {type(e).__name__}: {e} -> rotating")
            if ref:
                try:
                    conn.terminate(ref, a)
                except Exception:
                    pass
    log("ERROR: no account could provide a GPU")
    return 1


def cmd_terminate(args):
    if not args.handle or args.handle.strip() in ("", "null", "{}"):
        log("nothing to terminate (no handle)")
        return 0
    h = json.loads(args.handle)
    accounts = {a["name"]: a for a in load_accounts()}
    a = accounts.get(h.get("account"))
    if not a:
        log(f"account {h.get('account')} not found in secret; cannot terminate")
        return 1
    try:
        CONNECTORS[h["provider"]].terminate(h.get("ref", {}), a)
        log(f"terminated {h['provider']} / {h['account']}")
    except Exception as e:
        log(f"terminate warning ({h['provider']}/{h['account']}): {e}")
        return 1
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate").set_defaults(fn=cmd_validate)
    d = sub.add_parser("dispatch")
    d.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", "local"))
    d.add_argument("--bootstrap", default="gpu_infra/bootstrap.sh")
    d.add_argument("--min-vram-gb", type=int, default=0)
    d.add_argument("--max-lifetime-min", type=int, default=330)
    d.add_argument("--wait", type=int, default=720, help="seconds to wait for runner per account")
    d.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    d.set_defaults(fn=cmd_dispatch)
    t = sub.add_parser("terminate")
    t.add_argument("--handle", default="")
    t.set_defaults(fn=cmd_terminate)
    args = p.parse_args()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
