package store

// ghjobs.go: persistent registry of GitHub Actions video jobs.
//
// A LOGICAL job (gh_jobs row, permanent job_id) is what the workflow wants
// rendered. Every dispatch of it is an ATTEMPT (gh_job_attempts, own
// attempt_id + release tag). Host failover and GitHub-job recovery are
// separate lifecycles: a new host reads this table, finds the logical job and
// keeps WATCHING the existing run; it dispatches again only when the registry
// proves a new attempt is needed (failed/cancelled, or outputs lost).
//
// Lifecycle: CREATED -> DISPATCHING -> DISPATCHED -> RUNNING -> COMPLETED ->
// OUTPUT_DOWNLOADED, plus FAILED, CANCELLED and RECOVERY_REQUIRED.

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// Job states.
const (
	GHCreated          = "CREATED"
	GHDispatching      = "DISPATCHING"
	GHDispatched       = "DISPATCHED"
	GHRunning          = "RUNNING"
	GHCompleted        = "COMPLETED"
	GHOutputDownloaded = "OUTPUT_DOWNLOADED"
	GHFailed           = "FAILED"
	GHCancelled        = "CANCELLED"
	GHRecoveryRequired = "RECOVERY_REQUIRED"
)

// ErrGHJobFenced: the caller is not (or no longer) the leader of its epoch.
var ErrGHJobFenced = errors.New("ghjobs: caller is not the current leader (fencing check failed)")

// ErrGHJobClaimed: another process currently watches this job.
var ErrGHJobClaimed = errors.New("ghjobs: job is being handled by another host")

// ErrGHBadTransition: the requested state change is not allowed from the current state.
var ErrGHBadTransition = errors.New("ghjobs: invalid state transition")

// GHJob is one logical job.
type GHJob struct {
	JobID          string
	LogicalKey     string
	Repo           string
	Status         string
	HostOwner      string
	FencingToken   int64
	CurrentAttempt int
	AttemptID      string
	ReleaseTag     string
	RunID          int64
	RunURL         string
	OutputStatus   string
	CheckpointTag  string
	ExecutionID    string
	Input          map[string]any
	Progress       map[string]any
	Outputs        []map[string]any
	Error          string
	ReleaseDeleted bool
	CreatedAt      time.Time
	UpdatedAt      time.Time
	DispatchedAt   *time.Time
	CompletedAt    *time.Time
	DownloadedAt   *time.Time
	OutboxState    string // state of the CURRENT attempt's outbox row ("" if none)
}

const ghCols = `j.job_id, j.logical_key, j.repo, j.status, j.host_owner, j.fencing_token, j.current_attempt, j.attempt_id,
	j.release_tag, j.run_id, j.run_url, j.output_status, j.checkpoint_tag, j.execution_id, j.input, j.progress, j.outputs,
	j.error, j.release_deleted, j.created_at, j.updated_at, j.dispatched_at, j.completed_at, j.downloaded_at,
	COALESCE((SELECT o.state FROM gh_job_outbox o WHERE o.attempt_id = j.attempt_id), '')`

func scanGH(row pgx.Row) (GHJob, error) {
	var j GHJob
	var in, pr, out []byte
	err := row.Scan(&j.JobID, &j.LogicalKey, &j.Repo, &j.Status, &j.HostOwner, &j.FencingToken, &j.CurrentAttempt, &j.AttemptID,
		&j.ReleaseTag, &j.RunID, &j.RunURL, &j.OutputStatus, &j.CheckpointTag, &j.ExecutionID, &in, &pr, &out,
		&j.Error, &j.ReleaseDeleted, &j.CreatedAt, &j.UpdatedAt, &j.DispatchedAt, &j.CompletedAt, &j.DownloadedAt, &j.OutboxState)
	if err != nil {
		return j, err
	}
	_ = json.Unmarshal(in, &j.Input)
	_ = json.Unmarshal(pr, &j.Progress)
	_ = json.Unmarshal(out, &j.Outputs)
	return j, nil
}

var jobSafe = regexp.MustCompile(`[^A-Za-z0-9_-]`)

// GHStableJobID derives the permanent logical job id from the logical key.
// Short, GitHub-tag-safe and the same on every host.
func GHStableJobID(label, logicalKey string) string {
	sum := sha256.Sum256([]byte(logicalKey))
	l := jobSafe.ReplaceAllString(label, "")
	if len(l) > 18 {
		l = l[:18]
	}
	if l == "" {
		l = "job"
	}
	return l + "-" + hex.EncodeToString(sum[:])[:10]
}

// GHAttemptID is the per-dispatch id; attempt 1 keeps the plain job id so the
// existing release tag layout (render-<job>) is unchanged.
func GHAttemptID(jobID string, attemptNo int) string {
	if attemptNo <= 1 {
		return jobID
	}
	return fmt.Sprintf("%s-a%d", jobID, attemptNo)
}

// GHBegin finds or creates the logical job for logicalKey. created=true means
// a brand-new row (attempt 1 prepared, status CREATED).
func (s *Store) GHBegin(ctx context.Context, logicalKey, label, repo, executionID, host, checkpointTag string, input map[string]any) (GHJob, bool, error) {
	if strings.TrimSpace(logicalKey) == "" {
		return GHJob{}, false, errors.New("ghjobs: empty logical key")
	}
	jobID := GHStableJobID(label, logicalKey)
	attemptID := GHAttemptID(jobID, 1)
	in, _ := json.Marshal(input)
	if len(in) == 0 {
		in = []byte("{}")
	}
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return GHJob{}, false, err
	}
	defer tx.Rollback(ctx)
	tag, err := tx.Exec(ctx, `
		INSERT INTO gh_jobs (job_id, logical_key, repo, status, host_owner, current_attempt, attempt_id, release_tag, checkpoint_tag, execution_id, input)
		VALUES ($1,$2,$3,'CREATED',$4,1,$5,'render-'||$5,$6,$7,$8::jsonb)
		ON CONFLICT (logical_key) DO NOTHING`, jobID, logicalKey, repo, host, attemptID, checkpointTag, executionID, string(in))
	if err != nil {
		return GHJob{}, false, err
	}
	created := tag.RowsAffected() == 1
	if created {
		if _, err := tx.Exec(ctx, `INSERT INTO gh_job_attempts (attempt_id, job_id, attempt_no, release_tag, host_id)
			VALUES ($1,$2,1,'render-'||$1,$3) ON CONFLICT DO NOTHING`, attemptID, jobID, host); err != nil {
			return GHJob{}, false, err
		}
		if _, err := tx.Exec(ctx, `INSERT INTO gh_job_events (job_id, host_id, kind, detail) VALUES ($1,$2,'created',$3)`, jobID, host, logicalKey); err != nil {
			return GHJob{}, false, err
		}
	}
	j, err := scanGH(tx.QueryRow(ctx, `SELECT `+ghCols+` FROM gh_jobs j WHERE j.logical_key = $1`, logicalKey))
	if err != nil {
		return GHJob{}, false, err
	}
	return j, created, tx.Commit(ctx)
}

// GHGet loads a job by id.
func (s *Store) GHGet(ctx context.Context, jobID string) (GHJob, error) {
	return scanGH(s.pool.QueryRow(ctx, `SELECT `+ghCols+` FROM gh_jobs j WHERE j.job_id = $1`, jobID))
}

// GHList returns the newest jobs (for status pages / tests).
func (s *Store) GHList(ctx context.Context, limit int) ([]GHJob, error) {
	if limit < 1 || limit > 200 {
		limit = 50
	}
	rows, err := s.pool.Query(ctx, `SELECT `+ghCols+` FROM gh_jobs j ORDER BY j.updated_at DESC LIMIT $1`, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []GHJob
	for rows.Next() {
		j, err := scanGH(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, j)
	}
	return out, rows.Err()
}

// GHClaim takes (or renews) the monitor lease on a job: only one process
// watches/recovers a logical job at a time. Uses the DB clock.
func (s *Store) GHClaim(ctx context.Context, jobID, owner string, ttl time.Duration) error {
	tag, err := s.pool.Exec(ctx, `UPDATE gh_jobs SET host_owner=$2, claim_until = now() + make_interval(secs => $3), updated_at = now()
		WHERE job_id = $1 AND (claim_until IS NULL OR claim_until <= now() OR host_owner = $2)`, jobID, owner, ttl.Seconds())
	if err != nil {
		return err
	}
	if tag.RowsAffected() == 0 {
		return ErrGHJobClaimed
	}
	return nil
}

// GHUnclaim drops the monitor lease (only if still ours).
func (s *Store) GHUnclaim(ctx context.Context, jobID, owner string) {
	_, _ = s.pool.Exec(ctx, `UPDATE gh_jobs SET claim_until = NULL, updated_at = now() WHERE job_id=$1 AND host_owner=$2`, jobID, owner)
}

func ghEvent(ctx context.Context, tx pgx.Tx, jobID, host, kind, detail string) error {
	if len(detail) > 400 {
		detail = detail[:400]
	}
	_, err := tx.Exec(ctx, `INSERT INTO gh_job_events (job_id, host_id, kind, detail) VALUES ($1,$2,$3,$4)`, jobID, host, kind, detail)
	return err
}

// GHPrepareDispatch is the atomic "outbox" step. In ONE transaction it checks
// the fencing token (when fence > 0), moves the job CREATED/RECOVERY_REQUIRED ->
// DISPATCHING and writes the outbox row in state 'sending'. Only after this
// commits may the caller send repository_dispatch. If the host dies afterwards
// the row stays 'sending' = "result unknown": the next host must verify the
// run/release before dispatching anything.
func (s *Store) GHPrepareDispatch(ctx context.Context, jobID, attemptID, host string, fence int64, payload map[string]any) error {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	if fence > 0 {
		var ok bool
		if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM ha_leader WHERE id=1 AND fencing_token=$1
			AND holder_id IS NOT NULL AND lease_expires_at > now() FOR SHARE)`, fence).Scan(&ok); err != nil {
			return err
		}
		if !ok {
			return ErrGHJobFenced
		}
	}
	pj, _ := json.Marshal(payload)
	if len(pj) == 0 {
		pj = []byte("{}")
	}
	tag, err := tx.Exec(ctx, `UPDATE gh_jobs SET status='DISPATCHING', host_owner=$3, fencing_token=$4, updated_at=now()
		WHERE job_id=$1 AND attempt_id=$2 AND status IN ('CREATED','RECOVERY_REQUIRED')`, jobID, attemptID, host, fence)
	if err != nil {
		return err
	}
	if tag.RowsAffected() == 0 {
		return fmt.Errorf("%w: job %s attempt %s is not dispatchable", ErrGHBadTransition, jobID, attemptID)
	}
	if _, err := tx.Exec(ctx, `INSERT INTO gh_job_outbox (job_id, attempt_id, kind, payload, state)
		VALUES ($1,$2,'dispatch',$3::jsonb,'sending') ON CONFLICT (attempt_id) DO NOTHING`, jobID, attemptID, string(pj)); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, `UPDATE gh_job_attempts SET status='DISPATCHING', host_id=$2, updated_at=now() WHERE attempt_id=$1`, attemptID, host); err != nil {
		return err
	}
	if err := ghEvent(ctx, tx, jobID, host, "dispatch_prepared", attemptID); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// GHMarkDispatched records that GitHub accepted the dispatch (or that a
// verified existing run/release proves it was already sent).
func (s *Store) GHMarkDispatched(ctx context.Context, jobID, attemptID, host string, runID int64, runURL string) error {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	status := GHDispatched
	if runID > 0 {
		status = GHRunning
	}
	tag, err := tx.Exec(ctx, `UPDATE gh_jobs SET status=$3, run_id=GREATEST(run_id,$4), run_url=CASE WHEN $5<>'' THEN $5 ELSE run_url END,
		dispatched_at=COALESCE(dispatched_at, now()), updated_at=now(), error=''
		WHERE job_id=$1 AND attempt_id=$2 AND status IN ('DISPATCHING','RECOVERY_REQUIRED','DISPATCHED')`, jobID, attemptID, status, runID, runURL)
	if err != nil {
		return err
	}
	if tag.RowsAffected() == 0 {
		return fmt.Errorf("%w: mark dispatched %s", ErrGHBadTransition, jobID)
	}
	if _, err := tx.Exec(ctx, `UPDATE gh_job_outbox SET state='sent', sent_at=COALESCE(sent_at, now()) WHERE attempt_id=$1`, attemptID); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, `UPDATE gh_job_attempts SET status=$2, run_id=GREATEST(run_id,$3), updated_at=now() WHERE attempt_id=$1`, attemptID, status, runID); err != nil {
		return err
	}
	if err := ghEvent(ctx, tx, jobID, host, "dispatched", fmt.Sprintf("run=%d", runID)); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// GHDispatchFailedDefinitely: GitHub answered with a rejection, so nothing was
// started. The attempt is abandoned and the job goes back to CREATED so the
// same attempt can be tried again (no new attempt id is burnt).
func (s *Store) GHDispatchFailedDefinitely(ctx context.Context, jobID, attemptID, host, reason string) error {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, `DELETE FROM gh_job_outbox WHERE attempt_id=$1 AND state='sending'`, attemptID); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, `UPDATE gh_jobs SET status='CREATED', error=$3, updated_at=now() WHERE job_id=$1 AND attempt_id=$2 AND status='DISPATCHING'`, jobID, attemptID, reason); err != nil {
		return err
	}
	if err := ghEvent(ctx, tx, jobID, host, "dispatch_rejected", reason); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// GHSetRecoveryRequired parks a job whose real state must be verified against
// GitHub before anything else happens (uncertain dispatch, host change).
func (s *Store) GHSetRecoveryRequired(ctx context.Context, jobID, host, reason string) error {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, `UPDATE gh_jobs SET status='RECOVERY_REQUIRED', error=$2, updated_at=now()
		WHERE job_id=$1 AND status IN ('DISPATCHING','DISPATCHED','RUNNING','COMPLETED')`, jobID, reason); err != nil {
		return err
	}
	if err := ghEvent(ctx, tx, jobID, host, "recovery_required", reason); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// GHUpdateRun records the GitHub run that belongs to the current attempt.
func (s *Store) GHUpdateRun(ctx context.Context, jobID, host string, runID int64, runURL string, progress map[string]any) error {
	pj, _ := json.Marshal(progress)
	if len(pj) == 0 {
		pj = []byte("{}")
	}
	_, err := s.pool.Exec(ctx, `UPDATE gh_jobs SET
		run_id = CASE WHEN $2::bigint > 0 THEN $2::bigint ELSE run_id END,
		run_url = CASE WHEN $3::text <> '' THEN $3::text ELSE run_url END,
		progress = CASE WHEN $4::jsonb <> '{}'::jsonb THEN $4::jsonb ELSE progress END,
		status = CASE WHEN status IN ('DISPATCHED','RECOVERY_REQUIRED') AND $2::bigint > 0 THEN 'RUNNING' ELSE status END,
		updated_at = now()
		WHERE job_id = $1 AND status IN ('DISPATCHED','RUNNING','RECOVERY_REQUIRED','DISPATCHING')`, jobID, runID, runURL, string(pj))
	_ = host
	return err
}

// GHComplete records a successful remote job and the outputs to download.
func (s *Store) GHComplete(ctx context.Context, jobID, host string, outputs []map[string]any) error {
	oj, _ := json.Marshal(outputs)
	if len(oj) == 0 {
		oj = []byte("[]")
	}
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	tag, err := tx.Exec(ctx, `UPDATE gh_jobs SET status='COMPLETED', output_status='pending', outputs=$2::jsonb, completed_at=COALESCE(completed_at, now()), updated_at=now(), error=''
		WHERE job_id=$1 AND status IN ('DISPATCHED','RUNNING','RECOVERY_REQUIRED','COMPLETED','DISPATCHING')`, jobID, string(oj))
	if err != nil {
		return err
	}
	if tag.RowsAffected() == 0 {
		return fmt.Errorf("%w: complete %s", ErrGHBadTransition, jobID)
	}
	_, _ = tx.Exec(ctx, `UPDATE gh_job_attempts SET status='COMPLETED', updated_at=now() WHERE attempt_id=(SELECT attempt_id FROM gh_jobs WHERE job_id=$1)`, jobID)
	if err := ghEvent(ctx, tx, jobID, host, "completed", fmt.Sprintf("%d output(s)", len(outputs))); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// GHOutputDownloaded confirms the outputs are on disk. Only after this commit
// may the caller delete the GitHub release/assets.
func (s *Store) GHOutputDownloaded(ctx context.Context, jobID, host string) error {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	tag, err := tx.Exec(ctx, `UPDATE gh_jobs SET status='OUTPUT_DOWNLOADED', output_status='downloaded', downloaded_at=COALESCE(downloaded_at, now()), updated_at=now()
		WHERE job_id=$1 AND status IN ('COMPLETED','OUTPUT_DOWNLOADED')`, jobID)
	if err != nil {
		return err
	}
	if tag.RowsAffected() == 0 {
		return fmt.Errorf("%w: output downloaded %s", ErrGHBadTransition, jobID)
	}
	if err := ghEvent(ctx, tx, jobID, host, "output_downloaded", ""); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// GHMarkReleaseDeleted records that the release/tag are gone.
func (s *Store) GHMarkReleaseDeleted(ctx context.Context, jobID string) error {
	_, err := s.pool.Exec(ctx, `UPDATE gh_jobs SET release_deleted=TRUE, updated_at=now() WHERE job_id=$1 AND status='OUTPUT_DOWNLOADED'`, jobID)
	return err
}

// GHFail records a terminal failure of the current attempt (explicit
// failure, never a mere host change). status is FAILED or CANCELLED.
func (s *Store) GHFail(ctx context.Context, jobID, host, status, reason string) error {
	if status != GHFailed && status != GHCancelled {
		return fmt.Errorf("%w: %s", ErrGHBadTransition, status)
	}
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, `UPDATE gh_jobs SET status=$2, error=$3, updated_at=now(), claim_until=NULL
		WHERE job_id=$1 AND status NOT IN ('OUTPUT_DOWNLOADED')`, jobID, status, reason); err != nil {
		return err
	}
	_, _ = tx.Exec(ctx, `UPDATE gh_job_attempts SET status=$2, error=$3, updated_at=now() WHERE attempt_id=(SELECT attempt_id FROM gh_jobs WHERE job_id=$1)`, jobID, status, reason)
	if err := ghEvent(ctx, tx, jobID, host, strings.ToLower(status), reason); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// GHNewAttempt starts attempt N+1 of the SAME logical job (after FAILED /
// CANCELLED, or when downloaded outputs were lost and the release is gone).
// The permanent job_id never changes; attempt id and release tag do.
func (s *Store) GHNewAttempt(ctx context.Context, jobID, host, reason string, maxAttempts int) (GHJob, error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return GHJob{}, err
	}
	defer tx.Rollback(ctx)
	var cur int
	var status string
	if err := tx.QueryRow(ctx, `SELECT current_attempt, status FROM gh_jobs WHERE job_id=$1 FOR UPDATE`, jobID).Scan(&cur, &status); err != nil {
		return GHJob{}, err
	}
	if status != GHFailed && status != GHCancelled && status != GHOutputDownloaded {
		return GHJob{}, fmt.Errorf("%w: new attempt from %s", ErrGHBadTransition, status)
	}
	if maxAttempts > 0 && cur >= maxAttempts {
		return GHJob{}, fmt.Errorf("ghjobs: job %s reached the attempt limit (%d)", jobID, maxAttempts)
	}
	next := cur + 1
	att := GHAttemptID(jobID, next)
	if _, err := tx.Exec(ctx, `INSERT INTO gh_job_attempts (attempt_id, job_id, attempt_no, release_tag, host_id) VALUES ($1,$2,$3,'render-'||$1,$4)`, att, jobID, next, host); err != nil {
		return GHJob{}, err
	}
	if _, err := tx.Exec(ctx, `UPDATE gh_jobs SET status='CREATED', current_attempt=$2, attempt_id=$3, release_tag='render-'||$3, run_id=0, run_url='',
		output_status='none', outputs='[]'::jsonb, progress='{}'::jsonb, release_deleted=FALSE, error='', completed_at=NULL, downloaded_at=NULL,
		dispatched_at=NULL, claim_until=NULL, host_owner=$4, updated_at=now() WHERE job_id=$1`, jobID, next, att, host); err != nil {
		return GHJob{}, err
	}
	if err := ghEvent(ctx, tx, jobID, host, "new_attempt", fmt.Sprintf("%d: %s", next, reason)); err != nil {
		return GHJob{}, err
	}
	j, err := scanGH(tx.QueryRow(ctx, `SELECT `+ghCols+` FROM gh_jobs j WHERE j.job_id=$1`, jobID))
	if err != nil {
		return GHJob{}, err
	}
	return j, tx.Commit(ctx)
}

// GHJobEvents returns the audit rows of one job (oldest first).
func (s *Store) GHJobEvents(ctx context.Context, jobID string) ([]string, error) {
	rows, err := s.pool.Query(ctx, `SELECT kind || ':' || detail FROM gh_job_events WHERE job_id=$1 ORDER BY id`, jobID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []string
	for rows.Next() {
		var s string
		if err := rows.Scan(&s); err != nil {
			return nil, err
		}
		out = append(out, s)
	}
	return out, rows.Err()
}

// GHPruneOld deletes finished jobs older than the cutoff (bounded growth).
func (s *Store) GHPruneOld(ctx context.Context, cutoff time.Time) (int64, error) {
	tag, err := s.pool.Exec(ctx, `DELETE FROM gh_jobs WHERE updated_at < $1 AND status IN ('OUTPUT_DOWNLOADED','FAILED','CANCELLED')`, cutoff)
	if err != nil {
		return 0, err
	}
	return tag.RowsAffected(), nil
}
