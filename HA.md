# MicroFlow multi-host High Availability

Several MicroFlow hosts (e.g. Render web services) share ONE PostgreSQL. Exactly one is the
**leader** and runs the workflow engine; the others are lightweight **standbys**. If the leader
dies, a standby takes over, interrupted executions resume from their checkpoints, and a video job
already running on GitHub Actions is **continued, not rendered twice**.

Nothing is hard-coded: every host registers itself in the database (`ha_hosts`). Add a host =
deploy one more service with the same `DATABASE_URL` / `MICROFLOW_MASTER_KEY`. Nothing to list anywhere.

## How it works

| Concern | Mechanism |
|---|---|
| Registry | `ha_hosts` (id, url, priority, role, health, heartbeat, last failure/recovery/switch). Priority is DB-driven (lowest = preferred primary); an operator can `UPDATE ha_hosts SET priority=…`. |
| Election | One row `ha_leader`; one atomic `UPDATE … WHERE free OR expired OR mine RETURNING`. PostgreSQL row locking guarantees a single winner. All time arithmetic uses the **database clock**. |
| Fencing | `fencing_token` increases whenever the holder changes. Run start (scheduler `Guard`), GitHub dispatch (`gh_render` → `/internal/gh/prepare`, checked inside the same DB transaction) verify the token. A returning old leader holds a stale token and is refused. |
| Self-fencing | A leader stops itself if it cannot renew within `LEASE_TTL − SAFETY_MARGIN` (local monotonic clock, independent timer). A standby may only take over after the lease is expired on the DB clock **and** `FAILOVER_CONFIRMATIONS` consecutive observations. So the old leader is always stopped before a new one can start. |
| Failover | Lease expiry + repeated confirmation + rank delay (preferred host first) → `HATryAcquire`. Graceful stop/rolling deploy releases the lease: takeover in seconds. |
| Failback | A preferred (lower-priority-number) host that has been continuously healthy for `STABILITY_WINDOW` and whose predecessor has led ≥ `MIN_SWITCH_INTERVAL` posts a hand-over request. The leader hands over **only when idle** (no live execution). Never forced; request withdrawn after `HANDOVER_MAX_DEFER`. Rate limited → no ping-pong. |
| DB outage | Not a host failure: hosts stay as they are, claim nothing, mark nobody unhealthy. A leader that cannot reach the DB for longer than the safe window stops itself (engine stops; process exits; platform restarts it as a standby). |
| Process model | A standby process runs only the HA agent + a tiny HTTP responder. The engine starts only after leadership is won. Leadership loss ⇒ graceful engine stop ⇒ process exit (Render restarts it as a standby). |
| Legacy lock | The advisory-lock single-instance guard is kept as a second guard. A new leader waits (bounded) for the previous holder's lock; if it is not released it gives the lease back and stays standby. |

### Health endpoints
* `/livez`, `/healthz` – process alive (200). `/healthz` stays 200 even if the DB is down so the platform does not restart a healthy standby for a DB problem.
* `/readyz` – role-aware JSON: standby = registered + DB reachable + healthy; leader = lease valid + engine up. 503 otherwise.
* `/api/ha/status` (authenticated) – full status + registry.

Free-tier note: every host probes every other host's `/readyz` every `PEER_PROBE_EVERY` (5 min), which also keeps free-tier standbys from sleeping.

## GitHub Actions jobs (continuity)
`gh-render` now keeps a persistent **logical job** per node execution (`gh_jobs`, key = `MICROFLOW_OPERATION_ID`, identical after recovery). States:
`CREATED → DISPATCHING → DISPATCHED → RUNNING → COMPLETED → OUTPUT_DOWNLOADED` (+ `FAILED`, `CANCELLED`, `RECOVERY_REQUIRED`).

* The dispatch is written to a durable **outbox** in one transaction with the fencing check *before* the request leaves the host. A crash in between leaves "result unknown" → the next host **verifies** (finds the run by title / the release) and never dispatches blindly.
* A new host re-running the same node finds the job, takes a monitor **claim** (one host at a time) and keeps watching the same run; completed-but-not-downloaded jobs are downloaded; downloaded jobs return their recorded result.
* A GitHub run is cancelled **only** on an explicit failure or the helper's own timeout – never because the host stopped/changed (SIGTERM is handled explicitly).
* The release is deleted **only after** the download is confirmed in the database.
* Retry after failure = new **attempt** of the same job (`<job>-a2`, own release tag); capped by `MICROFLOW_GH_MAX_ATTEMPTS` (5).
* Checkpoint releases are now per execution (`mf-checkpoint-<hash(execution id)>`), so Services/videos no longer share one global checkpoint tag. `MICROFLOW_CKPT_GLOBAL=1` restores the old behaviour.
* `MICROFLOW_GH_REGISTRY=0` (or standalone use without the server) = original behaviour.

## Configuration (all optional)
| Variable | Default | Meaning |
|---|---|---|
| `MICROFLOW_HA` | on | `0/false/off` = previous single-instance behaviour |
| `MICROFLOW_HOST_ID` / `_NAME` / `_URL` | `RENDER_SERVICE_ID` / `RENDER_SERVICE_NAME` / `RENDER_EXTERNAL_URL` | identity (auto on Render) |
| `MICROFLOW_HOST_PRIORITY` | next free (10, 20, …) | seed for a NEW host only; DB value wins afterwards |
| `MICROFLOW_HA_LEASE_TTL` | 45 s | lease validity |
| `MICROFLOW_HA_RENEW_EVERY` / `_SAFETY_MARGIN` | 10 s / 10 s | renewal period / self-fence margin |
| `MICROFLOW_HA_FAILOVER_CONFIRMATIONS` | 3 (min 2) | consecutive expired-lease observations |
| `MICROFLOW_HA_OBSERVE_EVERY`, `_RANK_DELAY` | 5 s, 4 s | standby poll, per-rank head start |
| `MICROFLOW_HA_STABILITY_WINDOW` | 10 min | healthy streak before failback |
| `MICROFLOW_HA_MIN_SWITCH_INTERVAL` | 30 min | no voluntary switch sooner |
| `MICROFLOW_HA_MEM_CRITICAL_MB` | 470 | sustained RSS above this = "critical" → hand over if a healthy peer exists |
| `RENDER_API_KEY` (or `MICROFLOW_RENDER_API_KEY`) | – | enables Render API discovery |
| `MICROFLOW_HA_DISCOVERY_NAME_FILTER` | – | name filter if the fleet cannot be derived from the repo |
| `MICROFLOW_INSTANCE_LOCK_WAIT_SECONDS` | 60 (HA) / 120 (legacy) | wait for the previous leader's legacy lock |

Typical failover time with defaults: lease TTL (45 s) + 2 confirmations (≈10 s) + rank delay ≈ **55–65 s**; graceful stop: **a few seconds**.

## Adding a backup host
1. Create a second Render web service from the same repo/Dockerfile.
2. Give it the **same** `DATABASE_URL` and `MICROFLOW_MASTER_KEY` (and the same Global Environment values/credentials – they live in the database).
3. Optionally set `RENDER_API_KEY` for discovery. Done: it registers itself and becomes a standby.

## Honest limitations
* **What is not tested**: nothing here was run on real Render, real GitHub Actions or a real Render API. Tests use a real PostgreSQL 16, real server processes (kill -9 / SIGTERM), the real `gh_render.py`, and a *fake* GitHub / Render API implemented from the public API shapes.
* **Fencing scope**: the token is enforced at run start (scheduler guard) and GitHub dispatch (inside the DB transaction). Other individual DB writes of a leader that already lost its lease are *not* each fenced; the protection there is self-fencing (the process stops before any other host may start) plus the legacy advisory lock.
* **Files on disk are per host.** A recovered execution continues from its DB checkpoint; files that only existed in the old host's `/tmp` are restored only by the existing checkpoint-release mechanism (now per execution). Provider rate limits/OAuth tokens are DB-backed as before.
* **Render API discovery** can only *register* services that already exist (unverified, never promoted); it cannot create/deploy a service. A discovered host becomes eligible only after it starts and registers itself.
* **Free-tier** services spin down when idle; the peer probes (5 min) keep standbys awake but a cold start can take a minute.
* A leader that stops (lost lease/hand-over) **exits**; it relies on the platform restarting the process (Render does).
* Failback needs an idle moment; with a never-idle workload it is postponed (the leader is never interrupted).
* Reconnecting a standby's database pool after a long outage relies on pgx's pool reconnect (exercised in tests by simulating the outage at the HA call layer and by a real Postgres restart in a manual run).
* Rollback: `MICROFLOW_HA=0` restores the old behaviour; the `ha_*` / `gh_*` tables are purely additive and can be dropped.
