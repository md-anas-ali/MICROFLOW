package store

// ha.go: PostgreSQL side of multi-host high availability.
//
//   * ha_hosts   - database-driven host registry (nothing is hard-coded).
//   * ha_leader  - ONE row: the leadership lease + monotonically increasing
//                  fencing token. All decisions use the DATABASE clock (now()),
//                  never a host's wall clock.
//   * ha_events  - small pruned audit trail.
//
// Leadership is won only by a single atomic UPDATE ... WHERE (lease free OR
// expired OR already mine) RETURNING: PostgreSQL row locking serialises two
// hosts that race for it, so exactly one gets the row. The fencing token is
// bumped on every change of holder; every guarded write can therefore prove
// "I am still the leader of THIS epoch" (HAVerifyFence), and a host that
// comes back late holds a smaller token that no longer verifies.
//
// This is independent of (and complementary to) the session advisory lock in
// instancelock.go, which stays as a second, belt-and-braces guard.

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

//go:embed ha_schema.sql
var haSchemaSQL string

// haMigrationLockKey serialises concurrent first-time migrations from
// several hosts (CREATE TABLE IF NOT EXISTS is not race-free on its own).
const haMigrationLockKey int64 = 0x4D46484153 // "MFHAS"

// ApplyHASchema creates the HA tables. Idempotent, additive, safe to run from
// every host at startup (it takes a transaction-scoped advisory lock).
func (s *Store) ApplyHASchema(ctx context.Context) error {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, `SELECT pg_advisory_xact_lock($1)`, haMigrationLockKey); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, haSchemaSQL); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// HAHost is one row of the host registry.
type HAHost struct {
	HostID              string
	HostName            string
	HostURL             string
	RenderServiceID     string
	HostStatus          string
	HealthStatus        string
	Priority            int
	Role                string
	Verified            bool
	Source              string
	ConsecutiveFailures int
	FirstHealthyAt      *time.Time
	LastHeartbeat       *time.Time
	LastHealthCheck     *time.Time
	LastFailure         *time.Time
	LastRecovery        *time.Time
	LastSwitch          *time.Time
	Detail              map[string]any
	CreatedAt           time.Time
	UpdatedAt           time.Time
	HeartbeatAge        time.Duration // computed with the DB clock; -1 if never
}

// HASelf is what a host reports about itself at registration/heartbeat.
type HASelf struct {
	HostID          string
	HostName        string
	HostURL         string
	RenderServiceID string
	DefaultPriority int // used ONLY when the host is new; the DB value wins afterwards
	Detail          map[string]any
}

const hostCols = `host_id, host_name, host_url, render_service_id, host_status, health_status, priority, role,
	verified, source, consecutive_failures, first_healthy_at, last_heartbeat, last_health_check, last_failure,
	last_recovery, last_switch, detail, created_at, updated_at,
	COALESCE(EXTRACT(EPOCH FROM (now() - last_heartbeat)), -1)`

func scanHost(row pgx.Row) (HAHost, error) {
	var h HAHost
	var detail []byte
	var age float64
	err := row.Scan(&h.HostID, &h.HostName, &h.HostURL, &h.RenderServiceID, &h.HostStatus, &h.HealthStatus,
		&h.Priority, &h.Role, &h.Verified, &h.Source, &h.ConsecutiveFailures, &h.FirstHealthyAt, &h.LastHeartbeat,
		&h.LastHealthCheck, &h.LastFailure, &h.LastRecovery, &h.LastSwitch, &detail, &h.CreatedAt, &h.UpdatedAt, &age)
	if err != nil {
		return h, err
	}
	if len(detail) > 0 {
		_ = json.Unmarshal(detail, &h.Detail)
	}
	if age < 0 {
		h.HeartbeatAge = -1
	} else {
		h.HeartbeatAge = time.Duration(age * float64(time.Second))
	}
	return h, nil
}

// HARegisterHost upserts THIS host as a verified registry row. An operator
// may change priority/host_name in the database; later registrations never
// overwrite those. A new host gets DefaultPriority (or max+10 when 0), so no
// host list has to be written anywhere.
func (s *Store) HARegisterHost(ctx context.Context, me HASelf) (HAHost, error) {
	if strings.TrimSpace(me.HostID) == "" {
		return HAHost{}, errors.New("ha: empty host id")
	}
	detail, _ := json.Marshal(me.Detail)
	if len(detail) == 0 {
		detail = []byte("{}")
	}
	row := s.pool.QueryRow(ctx, `
		INSERT INTO ha_hosts (host_id, host_name, host_url, render_service_id, priority, verified, source,
		                      host_status, last_heartbeat, detail, last_recovery)
		VALUES ($1, $2, $3, $4,
		        CASE WHEN $5 > 0 THEN $5 ELSE COALESCE((SELECT max(priority) + 10 FROM ha_hosts WHERE priority < 1000), 10) END,
		        TRUE, 'self', 'standby', now(), $6::jsonb, now())
		ON CONFLICT (host_id) DO UPDATE SET
		    host_name         = CASE WHEN ha_hosts.host_name = '' THEN EXCLUDED.host_name ELSE ha_hosts.host_name END,
		    host_url          = CASE WHEN EXCLUDED.host_url <> '' THEN EXCLUDED.host_url ELSE ha_hosts.host_url END,
		    render_service_id = CASE WHEN EXCLUDED.render_service_id <> '' THEN EXCLUDED.render_service_id ELSE ha_hosts.render_service_id END,
		    verified          = TRUE,
		    source            = 'self',
		    host_status       = CASE WHEN ha_hosts.host_status IN ('removed','offline','discovered','suspended') THEN 'standby' ELSE ha_hosts.host_status END,
		    last_heartbeat    = now(),
		    last_recovery     = CASE WHEN ha_hosts.health_status = 'unhealthy' OR ha_hosts.host_status IN ('removed','offline') THEN now() ELSE ha_hosts.last_recovery END,
		    first_healthy_at  = NULL, -- a new process restarts the failback stability clock
		    consecutive_failures = 0,
		    detail            = EXCLUDED.detail,
		    updated_at        = now()
		RETURNING `+hostCols, me.HostID, me.HostName, me.HostURL, me.RenderServiceID, me.DefaultPriority, string(detail))
	return scanHost(row)
}

// HAHeartbeat records liveness + this host's self-assessed health. A healthy
// report extends the "healthy streak" (used by failback stability windows);
// any non-healthy report resets it and counts a failure.
func (s *Store) HAHeartbeat(ctx context.Context, hostID, health string, role string, detail map[string]any) error {
	if health == "" {
		health = "healthy"
	}
	d, _ := json.Marshal(detail)
	if len(d) == 0 {
		d = []byte("{}")
	}
	tag, err := s.pool.Exec(ctx, `
		UPDATE ha_hosts SET
		    last_heartbeat    = now(),
		    last_health_check = now(),
		    health_status     = $2,
		    role              = $3,
		    host_status       = CASE WHEN $3 = 'leader' THEN 'active' ELSE 'standby' END,
		    consecutive_failures = CASE WHEN $2 = 'healthy' THEN 0 ELSE consecutive_failures + 1 END,
		    first_healthy_at  = CASE WHEN $2 = 'healthy' THEN COALESCE(first_healthy_at, now()) ELSE NULL END,
		    last_failure      = CASE WHEN $2 = 'healthy' THEN last_failure ELSE now() END,
		    last_recovery     = CASE WHEN $2 = 'healthy' AND health_status <> 'healthy' AND health_status <> 'unknown' THEN now() ELSE last_recovery END,
		    detail            = $4::jsonb,
		    updated_at        = now()
		WHERE host_id = $1`, hostID, health, role, string(d))
	if err != nil {
		return err
	}
	if tag.RowsAffected() == 0 {
		return fmt.Errorf("ha: host %q is not registered", hostID)
	}
	return nil
}

// HADiscovered is a service found through the hosting API. It is stored as
// UNVERIFIED: it can never be promoted until the process itself registers.
type HADiscovered struct {
	RenderServiceID string
	Name            string
	URL             string
	Suspended       bool
}

// HAUpsertDiscovered records a hosting-API finding without ever touching a
// verified row's priority/role. Returns the host_id used.
func (s *Store) HAUpsertDiscovered(ctx context.Context, d HADiscovered) (string, error) {
	if d.RenderServiceID == "" {
		return "", errors.New("ha: discovered service without id")
	}
	status := "discovered"
	if d.Suspended {
		status = "suspended"
	}
	// A self-registered row for the same Render service wins; just enrich it.
	var existing string
	err := s.pool.QueryRow(ctx, `SELECT host_id FROM ha_hosts WHERE render_service_id = $1 ORDER BY verified DESC LIMIT 1`, d.RenderServiceID).Scan(&existing)
	if err == nil {
		_, err = s.pool.Exec(ctx, `UPDATE ha_hosts SET
			host_name = CASE WHEN host_name = '' THEN $2 ELSE host_name END,
			host_url  = CASE WHEN host_url  = '' THEN $3 ELSE host_url  END,
			host_status = CASE WHEN verified THEN host_status WHEN $4 THEN 'suspended' ELSE host_status END,
			updated_at = now() WHERE host_id = $1`, existing, d.Name, d.URL, d.Suspended)
		return existing, err
	}
	if !errors.Is(err, pgx.ErrNoRows) {
		return "", err
	}
	id := "render:" + d.RenderServiceID
	_, err = s.pool.Exec(ctx, `
		INSERT INTO ha_hosts (host_id, host_name, host_url, render_service_id, host_status, verified, source, priority, role)
		VALUES ($1,$2,$3,$4,$5,FALSE,'render_api', COALESCE((SELECT max(priority) + 10 FROM ha_hosts WHERE priority < 1000), 10), 'standby')
		ON CONFLICT (host_id) DO UPDATE SET host_name=EXCLUDED.host_name, host_url=EXCLUDED.host_url,
		    host_status=CASE WHEN ha_hosts.verified THEN ha_hosts.host_status ELSE EXCLUDED.host_status END, updated_at=now()`,
		id, d.Name, d.URL, d.RenderServiceID, status)
	return id, err
}

// HAListHosts returns the registry ordered by priority (lowest first).
func (s *Store) HAListHosts(ctx context.Context) ([]HAHost, error) {
	rows, err := s.pool.Query(ctx, `SELECT `+hostCols+` FROM ha_hosts ORDER BY priority, host_id`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []HAHost
	for rows.Next() {
		h, err := scanHost(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, h)
	}
	return out, rows.Err()
}

// HAMarkHostStatus sets host_status/health for another host (peer probe,
// Render API says the service is gone, stale heartbeat, ...).
func (s *Store) HAMarkHostStatus(ctx context.Context, hostID, hostStatus, health, failure string) error {
	_, err := s.pool.Exec(ctx, `UPDATE ha_hosts SET
		host_status = COALESCE(NULLIF($2,''), host_status),
		health_status = COALESCE(NULLIF($3,''), health_status),
		last_health_check = now(),
		last_failure = CASE WHEN $4 <> '' THEN now() ELSE last_failure END,
		consecutive_failures = CASE WHEN $4 <> '' THEN consecutive_failures + 1 ELSE 0 END,
		first_healthy_at = CASE WHEN $4 <> '' THEN NULL ELSE first_healthy_at END,
		detail = CASE WHEN $4 <> '' THEN jsonb_set(detail, '{last_error}', to_jsonb($4::text)) ELSE detail END,
		updated_at = now() WHERE host_id = $1`, hostID, hostStatus, health, failure)
	return err
}

// HASetPriority lets an operator (or API) change a host's priority.
func (s *Store) HASetPriority(ctx context.Context, hostID string, priority int) error {
	_, err := s.pool.Exec(ctx, `UPDATE ha_hosts SET priority=$2, updated_at=now() WHERE host_id=$1`, hostID, priority)
	return err
}

// HALease is a snapshot of the leadership row plus the DB clock.
type HALease struct {
	HolderID     string
	HolderHost   string
	FencingToken int64
	ExpiresAt    *time.Time
	RenewedAt    *time.Time
	AcquiredAt   *time.Time
	HandoverTo   string
	DBNow        time.Time
	ExpiresIn    time.Duration // negative = expired; meaningless when HolderID == ""
}

// Free reports whether nobody currently holds a valid lease (DB clock).
func (l HALease) Free() bool {
	return l.HolderID == "" || l.ExpiresAt == nil || l.ExpiresIn <= 0
}

const leaseCols = `COALESCE(holder_id,''), COALESCE(holder_host,''), fencing_token, lease_expires_at, renewed_at, acquired_at,
	COALESCE(handover_to,''), now(), COALESCE(EXTRACT(EPOCH FROM (lease_expires_at - now())), 0)`

func scanLease(row pgx.Row) (HALease, error) {
	var l HALease
	var secs float64
	err := row.Scan(&l.HolderID, &l.HolderHost, &l.FencingToken, &l.ExpiresAt, &l.RenewedAt, &l.AcquiredAt, &l.HandoverTo, &l.DBNow, &secs)
	l.ExpiresIn = time.Duration(secs * float64(time.Second))
	return l, err
}

// HAGetLease reads the current lease.
func (s *Store) HAGetLease(ctx context.Context) (HALease, error) {
	return scanLease(s.pool.QueryRow(ctx, `SELECT `+leaseCols+` FROM ha_leader WHERE id = 1`))
}

// HATryAcquire atomically takes the lease if it is free, expired, or already
// ours. ok=false means somebody else holds a valid lease. The fencing token
// increases whenever the holder changes.
func (s *Store) HATryAcquire(ctx context.Context, holderID, hostID string, ttl time.Duration) (HALease, bool, error) {
	secs := ttl.Seconds()
	row := s.pool.QueryRow(ctx, `
		UPDATE ha_leader SET
		    fencing_token    = CASE WHEN holder_id IS NOT DISTINCT FROM $1 THEN fencing_token ELSE fencing_token + 1 END,
		    acquired_at      = CASE WHEN holder_id IS NOT DISTINCT FROM $1 THEN acquired_at ELSE now() END,
		    holder_id        = $1,
		    holder_host      = $2,
		    lease_expires_at = now() + make_interval(secs => $3),
		    renewed_at       = now(),
		    handover_to      = NULL,
		    updated_at       = now()
		WHERE id = 1 AND (holder_id IS NULL OR lease_expires_at IS NULL OR lease_expires_at <= now() OR holder_id = $1)
		RETURNING `+leaseCols, holderID, hostID, secs)
	l, err := scanLease(row)
	if errors.Is(err, pgx.ErrNoRows) {
		cur, gerr := s.HAGetLease(ctx)
		return cur, false, gerr
	}
	if err != nil {
		return HALease{}, false, err
	}
	return l, true, nil
}

// HARenew extends the lease only if this exact incarnation still holds it
// with this exact token. ok=false means leadership was lost.
func (s *Store) HARenew(ctx context.Context, holderID string, token int64, ttl time.Duration) (HALease, bool, error) {
	row := s.pool.QueryRow(ctx, `
		UPDATE ha_leader SET lease_expires_at = now() + make_interval(secs => $3), renewed_at = now(), updated_at = now()
		WHERE id = 1 AND holder_id = $1 AND fencing_token = $2
		RETURNING `+leaseCols, holderID, token, ttl.Seconds())
	l, err := scanLease(row)
	if errors.Is(err, pgx.ErrNoRows) {
		cur, gerr := s.HAGetLease(ctx)
		return cur, false, gerr
	}
	if err != nil {
		return HALease{}, false, err
	}
	return l, true, nil
}

// HARelease gives the lease up immediately (graceful shutdown / hand-over).
// handoverTo (optional) tells the named host it may take over without waiting.
func (s *Store) HARelease(ctx context.Context, holderID string, token int64, handoverTo string) (bool, error) {
	tag, err := s.pool.Exec(ctx, `
		UPDATE ha_leader SET holder_id = NULL, holder_host = NULL, lease_expires_at = now(), handover_to = NULLIF($3,''), updated_at = now()
		WHERE id = 1 AND holder_id = $1 AND fencing_token = $2`, holderID, token, handoverTo)
	if err != nil {
		return false, err
	}
	return tag.RowsAffected() == 1, nil
}

// HAVerifyFence is the fencing check: true only if token is still the
// current epoch AND its lease is still valid on the DB clock.
func (s *Store) HAVerifyFence(ctx context.Context, token int64) (bool, error) {
	var ok bool
	err := s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM ha_leader WHERE id = 1 AND fencing_token = $1
		AND holder_id IS NOT NULL AND lease_expires_at > now())`, token).Scan(&ok)
	return ok, err
}

// HARequestHandover marks hostID as the preferred next leader (advisory; the
// current leader decides when it is safe to act on it).
func (s *Store) HARequestHandover(ctx context.Context, hostID string) error {
	_, err := s.pool.Exec(ctx, `UPDATE ha_leader SET handover_to = $1, updated_at = now() WHERE id = 1 AND handover_to IS NULL`, hostID)
	return err
}

// HAClearHandover removes the hand-over request.
func (s *Store) HAClearHandover(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, `UPDATE ha_leader SET handover_to = NULL, updated_at = now() WHERE id = 1`)
	return err
}

// HAMarkLeader records which host is the leader in the registry and stamps
// last_switch on the host that changed role.
func (s *Store) HAMarkLeader(ctx context.Context, hostID string) error {
	_, err := s.pool.Exec(ctx, `UPDATE ha_hosts SET
		role = CASE WHEN host_id = $1 THEN 'leader' ELSE 'standby' END,
		host_status = CASE WHEN host_id = $1 THEN 'active' WHEN host_status = 'active' THEN 'standby' ELSE host_status END,
		last_switch = CASE WHEN host_id = $1 AND role <> 'leader' THEN now() ELSE last_switch END,
		updated_at = now()
		WHERE role = 'leader' OR host_id = $1`, hostID)
	return err
}

// HALogEvent appends to the audit trail and prunes it to the newest 500 rows.
func (s *Store) HALogEvent(ctx context.Context, hostID, kind, detail string) {
	if len(detail) > 400 {
		detail = detail[:400]
	}
	_, _ = s.pool.Exec(ctx, `INSERT INTO ha_events (host_id, kind, detail) VALUES ($1,$2,$3)`, hostID, kind, detail)
	_, _ = s.pool.Exec(ctx, `DELETE FROM ha_events WHERE id < (SELECT COALESCE(max(id),0) - 500 FROM ha_events)`)
}

// HAEvent is one audit row.
type HAEvent struct {
	At     time.Time
	HostID string
	Kind   string
	Detail string
}

// HARecentEvents returns the newest n audit rows (newest first).
func (s *Store) HARecentEvents(ctx context.Context, n int) ([]HAEvent, error) {
	rows, err := s.pool.Query(ctx, `SELECT at, host_id, kind, detail FROM ha_events ORDER BY id DESC LIMIT $1`, n)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []HAEvent
	for rows.Next() {
		var e HAEvent
		if err := rows.Scan(&e.At, &e.HostID, &e.Kind, &e.Detail); err != nil {
			return nil, err
		}
		out = append(out, e)
	}
	return out, rows.Err()
}

// HAPing is the cheapest possible DB round trip (liveness of the database
// connection for readiness checks).
func (s *Store) HAPing(ctx context.Context) error {
	var one int
	return s.pool.QueryRow(ctx, `SELECT 1`).Scan(&one)
}

// TestResetHA empties the HA tables. Used by tests only (never called by the server).
func (s *Store) TestResetHA(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, `TRUNCATE ha_hosts, ha_events, gh_job_events, gh_job_outbox, gh_job_attempts, gh_jobs RESTART IDENTITY CASCADE;
		UPDATE ha_leader SET holder_id=NULL, holder_host=NULL, fencing_token=0, lease_expires_at=NULL, acquired_at=NULL, renewed_at=NULL, handover_to=NULL WHERE id=1`)
	return err
}
