# Free Multi-GPU Pool for MICROFLOW (hardware-agnostic, auto-wake, zero-waste)

Video jobs run on a free cloud GPU whenever one can be had, and on `ubuntu-latest` (CPU) only as a last resort.
Nothing here names a GPU model: the provider hands out whatever it has today, and the runner detects it at runtime
(nvidia-smi / CUDA / OptiX / ROCm), so future hardware works without edits.

```
 workflow dispatch
        │
        ▼
 check-gpu-runner (ubuntu-latest)
   1. idle gpu runner already online? ──yes──► run the job on it
        │ no
   2. wake ONE free GPU, in priority order, rotating the accounts of each secret
        P1  Modal · Hugging Face Spaces
        P2  Kaggle · Lightning AI
        P3  Saturn Cloud · Colab (check) · Paperspace · custom webhooks
   3. poll up to 120 s for its runner to register ──yes──► run the job on it
        │ no (all candidates failed / quota gone)
        ▼
   ubuntu-latest (CPU)

 woken runner:  gpu-<platform>-<random_id>   labels: self-hosted, linux, x64, gpu
                --ephemeral: ONE job → GitHub deregisters it → the machine shuts itself down
```

## 1. GitHub secrets

Settings → Secrets and variables → Actions → **New repository secret**. Only `GPU_RUNNER_PAT` is mandatory; add the providers you have.

| Secret | Format | Priority |
|---|---|---|
| `GPU_RUNNER_PAT` | fine-grained PAT, repo `md-anas-ali/MICROFLOW`, **Administration: Read and write** (classic: `repo`) | required |
| `MODAL_TOKENS` | `token_id:token_secret` | 1 |
| `HF_TOKENS` (+ existing `HF_TOKEN`) | `hf_xxx` – tokens need **write** access | 1 |
| `KAGGLE_KEYS` | `username:key` | 2 |
| `LIGHTNING_API_KEYS` | `user_id:api_key` | 2 |
| `SATURN_API_TOKENS` | `token` | 3 |
| `PAPERSPACE_API_KEYS` | `key` | 3 |
| `CUSTOM_GPU_WAKE_WEBHOOKS` | `https://your.host/wake` | 3 |
| *(Colab)* | no secret – open the notebook (see §3) | 3 |

`GPU_RUNNER_PAT` changed: it now needs **write** on Administration (it mints the short-lived registration token that is handed to the
woken machine). Providers never receive this PAT – only a one-hour, single-use registration token.
Without `GPU_RUNNER_PAT` the workflows still run, on CPU.

### Several accounts per provider

Put them in one secret, separated by commas (new lines also work):

```
MODAL_TOKENS      = ak-AAA:as-AAA,ak-BBB:as-BBB
HF_TOKENS         = hf_xxx,hf_yyy,hf_zzz        # HF_TOKEN is merged in and de-duplicated
KAGGLE_KEYS       = alice:key1,bob:key2
LIGHTNING_API_KEYS= uid1:key1,uid2:key2
SATURN_API_TOKENS = tok1,tok2
PAPERSPACE_API_KEYS = key1,key2
CUSTOM_GPU_WAKE_WEBHOOKS = https://a.example/wake,https://b.example/wake
```

Accounts of a provider are tried starting at `run_id mod N` (spreads usage evenly). If a wake call fails (limit reached, bad key,
no quota) the next account is used immediately, then the next provider. Secrets are never printed; logs show only `account #2 (ab12)`.

### Optional repository variables (Settings → … → Variables; leave empty to let the provider decide)

`MODAL_GPU` (default `any`) · `HF_SPACE_NAME` (default `microflow-gpu-runner`) · `HF_SPACE_HARDWARE` · `LIGHTNING_MACHINE`
(default: cheapest single-GPU machine the SDK lists) · `LIGHTNING_STUDIO_NAME` · `LIGHTNING_TEAMSPACE` · `SATURN_BASE_URL` ·
`SATURN_RESOURCE_NAME` · `PAPERSPACE_NOTEBOOK_ID`. These are *your* pins; no model name is in the code.

## 2. What each provider needs (one-time)

| Provider | How the wake works | One-time setup | Notes |
|---|---|---|---|
| **Modal** | `modal run --detach` spawns a GPU function (`gpu="any"`) that runs the runner; the container ends with the job | none – the app is generated per wake | Free monthly credit; the first wake builds the image (slower), later ones are cached |
| **Hugging Face** | creates/updates a private Docker Space, writes the run's tokens as Space secrets, restarts it; after the job the Space pauses itself | none – created automatically | **Free Docker Spaces have no GPU.** It only counts if the Space has GPU hardware (paid, or a community GPU grant) – set it in the Space UI or via `HF_SPACE_HARDWARE`. On CPU hardware it registers nothing and the engine moves on |
| **Kaggle** | `kaggle kernels push` of a private GPU script kernel that embeds the runner; it ends with the job | phone-verified account (needed for Internet) | A cold kernel can take longer than 120 s to start; if so it is skipped and the idle timeout releases it |
| **Lightning AI** | starts (creating once) a Studio on a GPU machine and launches the runner in it; the runner stops the Studio afterwards | none | Machine is the cheapest single-GPU the SDK lists unless you set `LIGHTNING_MACHINE` |
| **Saturn Cloud** | starts a pre-configured resource through its REST API | create a GPU Jupyter resource; make its start script run `python3 connect_gpu_runner.py --ephemeral`; store `GITHUB_PAT` as a resource secret | endpoints **unverified** – see §6 |
| **Colab** | cannot be started remotely; an open notebook shows up as an online runner and is used by step 1 | §3 | – |
| **Paperspace** | starts the notebook in `PAPERSPACE_NOTEBOOK_ID` through its REST API | notebook whose start command runs the runner; store `GITHUB_PAT` there | endpoint **unverified** – see §6 |
| **Custom webhook** | `POST` with `{repo, run_id, runner_label, env:{RUNNER_TOKEN, RUNNER_REMOVE_TOKEN, …}}`; any 2xx = woken | your endpoint must export `env` and run `python3 connect_gpu_runner.py --ephemeral`, then stop itself | for any future free provider; set `CUSTOM_GPU_WAKE_AUTH` to send an `Authorization` header |

## 3. Manual / pre-configured machines (Colab, Saturn, Paperspace)

Upload `scripts/Free_GPU_Runner.ipynb`, switch the runtime to a GPU, store `GITHUB_PAT` as a secret (or paste it), **Run All**.
It detects the GPU, registers as `gpu-<platform>-<random_id>`, takes one job, deregisters and calls the platform's stop hook
(Colab: `runtime.unassign()`). If no job arrives within `IDLE_TIMEOUT` (900 s) it releases the GPU on its own.
Without the notebook: `GITHUB_PAT=… python3 scripts/connect_gpu_runner.py` does the same. Add `--persistent` for a long-lived runner.

For providers without a built-in stop call, set `GPU_SHUTDOWN_WEBHOOK` (POSTed when the runner finishes) or `GPU_SHUTDOWN_COMMAND`.

## 4. Zero-waste behaviour

- `--ephemeral`: the runner accepts one job, GitHub removes it, the script exits, the machine is stopped (HF pause · Lightning stop ·
  Colab unassign · Modal/Kaggle container ends · webhook/command hook for the rest).
- Idle guard: a woken runner that never receives a job gives up after `GPU_RUNNER_IDLE_TIMEOUT` (600 s from the engine, 900 s from the notebook),
  deregisters itself and shuts down.
- Per-run label: a woken runner carries `mf-<run_id>-<attempt>` and the job asks for `[self-hosted, gpu, mf-…]`, so parallel runs can neither
  steal each other's GPU nor leave a job waiting for a runner that someone else took.
- A busy runner does not count as available: if every online GPU runner is busy, a fresh one is woken for the new run.

## 5. Verify

1. Preview the wake order without waking anything (Actions shell or locally):
   `GPU_WAKE_DRY_RUN=1 GH_TOKEN=x GITHUB_REPOSITORY=md-anas-ali/MICROFLOW MODAL_TOKENS=a:b,c:d HF_TOKENS=hf_1,hf_2 python3 scripts/wake_gpu_pool.py`
2. Dispatch one run. In **check-gpu-runner** the log shows `waking modal account #1 (ab12) …` and the summary names the provider that won.
3. Run several at once with different `job_id`s – each wakes its own runner:
   `for i in 1 2 3; do gh workflow run claude-video.yml -R md-anas-ali/MICROFLOW -f job_id="batch-$i"; done`
4. Settings → Actions → Runners: `gpu-<platform>-<id>` appears, runs one job, and disappears.

Tuning (workflow env of the wake step): `GPU_WAKE_POLL_SECONDS` (120), `GPU_WAKE_MAX_ATTEMPTS` (3 woken-but-silent candidates),
`GPU_WAKE_TOTAL_SECONDS` (600), `GPU_RUNNER_IDLE_TIMEOUT` (600).

## 6. Honest limits

- **"Never CPU" is a goal, not a guarantee.** When every account's free quota is gone, or every provider is unavailable, jobs go to
  `ubuntu-latest` by design. Add accounts / providers / a custom webhook to make that rarer.
- **Free allowances change often**; check each provider's current page. Multiple accounts to multiply a free tier may breach a provider's terms –
  that is your call and your account risk; use accounts you legitimately own.
- **Secrets reach the machine** that runs the job (Gemini keys etc.). Keep the repo private and never add `pull_request` triggers to workflows that use
  self-hosted runners (yours are `workflow_dispatch` / `repository_dispatch` only).
- **Root / apt.** The workflows run `apt-get`. Modal, Kaggle, Lightning and Colab run as root (the script adds a `sudo` shim); machines without root
  need ffmpeg/xvfb/blender preinstalled.
- **Jobs die with the session** if a provider kills it mid-job; re-run the workflow.
- **Provider API drift.** Modal, Hugging Face, Kaggle and Lightning adapters use their official Python SDK/CLI. The Saturn and Paperspace adapters call REST
  endpoints that were not verifiable when written: if one fails it logs a warning and rotates on; use a custom webhook if you prefer your own wake logic.

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `GPU_RUNNER_PAT is not set` | Add the secret (§1). Jobs use CPU until then |
| `Resource not accessible` / HTTP 403 on registration-token | PAT lacks **Administration: Read and write** |
| `… failed, rotating to the next` | Read the scrubbed reason; usually a wrong key format, exhausted quota, or no GPU hardware on that Space |
| Wake accepted but `no runner registered within 120s` | Slow cold start (Kaggle) or no GPU on that machine; it will self-release after the idle timeout |
| `no GPU detected on platform …` | The machine has no accelerator exposed; pick a GPU runtime / hardware |
| `apt-get: permission denied` | Machine has no root; preinstall packages |
| Runner stays **Offline** in the list | Session was killed before it could deregister; remove it in Settings → Runners |
