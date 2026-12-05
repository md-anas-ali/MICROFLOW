-- High-availability schema (multi-host leader election + GitHub job registry).
-- Purely additive and idempotent: only CREATE ... IF NOT EXISTS. It never
-- alters or drops an existing table, so workflows, credentials, executions
-- and checkpoints are untouched. Rollback = DROP the ha_* / gh_* tables below
-- (nothing else references them); the server then behaves like the old
-- single-instance build.

CREATE TABLE IF NOT EXISTS ha_hosts (
    host_id            TEXT PRIMARY KEY,
    host_name          TEXT NOT NULL DEFAULT '',
    host_url           TEXT NOT NULL DEFAULT '',
    render_service_id  TEXT NOT NULL DEFAULT '',
    host_status        TEXT NOT NULL DEFAULT 'registered',  -- registered | active | standby | draining | removed
    health_status      TEXT NOT NULL DEFAULT 'unknown',     -- unknown | healthy | degraded | unhealthy
    priority           INT  NOT NULL DEFAULT 100,           -- lower = preferred primary
    role               TEXT NOT NULL DEFAULT 'standby',     -- leader | standby
    verified           BOOLEAN NOT NULL DEFAULT FALSE,      -- TRUE only after the host itself heartbeated
    source             TEXT NOT NULL DEFAULT 'self',        -- self | render_api
    consecutive_failures INT NOT NULL DEFAULT 0,
    first_healthy_at   TIMESTAMPTZ,                         -- start of the current uninterrupted healthy streak
    last_heartbeat     TIMESTAMPTZ,
    last_health_check  TIMESTAMPTZ,
    last_failure       TIMESTAMPTZ,
    last_recovery      TIMESTAMPTZ,
    last_switch        TIMESTAMPTZ,
    detail             JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_ha_hosts_priority ON ha_hosts(priority, host_id);

-- Exactly one row (id = 1): the leadership lease. fencing_token only ever
-- increases and is bumped whenever the holder changes.
CREATE TABLE IF NOT EXISTS ha_leader (
    id               INT PRIMARY KEY CHECK (id = 1),
    holder_id        TEXT,                                   -- process incarnation: <host_id>~<boot>
    holder_host      TEXT,                                   -- stable ha_hosts.host_id of the holder
    fencing_token    BIGINT NOT NULL DEFAULT 0,
    lease_expires_at TIMESTAMPTZ,
    acquired_at      TIMESTAMPTZ,
    renewed_at       TIMESTAMPTZ,
    handover_to      TEXT,                                   -- failback hand-over target (advisory)
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO ha_leader (id) VALUES (1) ON CONFLICT (id) DO NOTHING;

-- Small, pruned audit trail of every HA decision (kept to a few hundred rows).
CREATE TABLE IF NOT EXISTS ha_events (
    id        BIGSERIAL PRIMARY KEY,
    at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    host_id   TEXT NOT NULL DEFAULT '',
    kind      TEXT NOT NULL,
    detail    TEXT NOT NULL DEFAULT ''
);

-- GitHub Actions video-job registry. One row per LOGICAL video job; every
-- (re)dispatch is an attempt with its own attempt_id / release tag.
CREATE TABLE IF NOT EXISTS gh_jobs (
    job_id           TEXT PRIMARY KEY,                       -- permanent logical id
    logical_key      TEXT NOT NULL UNIQUE,                   -- e.g. op:<MICROFLOW_OPERATION_ID> or job:<--job-id>
    repo             TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL DEFAULT 'CREATED',        -- CREATED DISPATCHING DISPATCHED RUNNING COMPLETED OUTPUT_DOWNLOADED FAILED CANCELLED RECOVERY_REQUIRED
    host_owner       TEXT NOT NULL DEFAULT '',
    claim_until      TIMESTAMPTZ,                            -- monitor lease: one process at a time watches a job
    release_deleted  BOOLEAN NOT NULL DEFAULT FALSE,
    fencing_token    BIGINT NOT NULL DEFAULT 0,
    current_attempt  INT NOT NULL DEFAULT 0,
    attempt_id       TEXT NOT NULL DEFAULT '',
    release_tag      TEXT NOT NULL DEFAULT '',
    run_id           BIGINT NOT NULL DEFAULT 0,
    run_url          TEXT NOT NULL DEFAULT '',
    output_status    TEXT NOT NULL DEFAULT 'none',           -- none | pending | downloaded
    checkpoint_tag   TEXT NOT NULL DEFAULT '',
    execution_id     TEXT NOT NULL DEFAULT '',
    input            JSONB NOT NULL DEFAULT '{}'::jsonb,
    manifest         JSONB NOT NULL DEFAULT '{}'::jsonb,
    progress         JSONB NOT NULL DEFAULT '{}'::jsonb,
    outputs          JSONB NOT NULL DEFAULT '[]'::jsonb,
    error            TEXT NOT NULL DEFAULT '',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    dispatched_at    TIMESTAMPTZ,
    completed_at     TIMESTAMPTZ,
    downloaded_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_gh_jobs_status ON gh_jobs(status, updated_at);

CREATE TABLE IF NOT EXISTS gh_job_attempts (
    attempt_id   TEXT PRIMARY KEY,
    job_id       TEXT NOT NULL REFERENCES gh_jobs(job_id) ON DELETE CASCADE,
    attempt_no   INT NOT NULL,
    release_tag  TEXT NOT NULL,
    run_id       BIGINT NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'CREATED',
    host_id      TEXT NOT NULL DEFAULT '',
    error        TEXT NOT NULL DEFAULT '',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (job_id, attempt_no)
);

-- Durable outbox for the repository_dispatch request. The row is written in
-- the SAME transaction that moves the job to DISPATCHING; "sent_at" is set
-- only after GitHub answered. A row in state 'sending' after a crash means
-- "result uncertain": the new host must look for an existing run/release
-- before it ever dispatches again.
CREATE TABLE IF NOT EXISTS gh_job_outbox (
    outbox_id   BIGSERIAL PRIMARY KEY,
    job_id      TEXT NOT NULL REFERENCES gh_jobs(job_id) ON DELETE CASCADE,
    attempt_id  TEXT NOT NULL UNIQUE,
    kind        TEXT NOT NULL DEFAULT 'dispatch',
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    state       TEXT NOT NULL DEFAULT 'pending',             -- pending | sending | sent | confirmed | abandoned
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at     TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS gh_job_events (
    id        BIGSERIAL PRIMARY KEY,
    job_id    TEXT NOT NULL,
    at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    host_id   TEXT NOT NULL DEFAULT '',
    kind      TEXT NOT NULL,
    detail    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_gh_job_events_job ON gh_job_events(job_id, id);
