// Package ghjobs exposes the persistent GitHub-Actions job registry to the
// gh-render helper (a Python child process of the leader) through a small
// loopback-only HTTP API: /internal/gh/<op>.
//
// gh-render has no database driver; this API is how it asks PostgreSQL
// "has this logical video job already been dispatched, by whom, and where is
// its run/release?" BEFORE it creates a release or dispatches anything. That
// check is what lets a new host continue watching the same GitHub run and
// download its output instead of rendering the video a second time.
package ghjobs

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"strings"
	"time"

	"microflow/internal/store"
)

// Backend is the registry surface (implemented by *store.Store).
type Backend interface {
	GHBegin(ctx context.Context, logicalKey, label, repo, executionID, host, checkpointTag string, input map[string]any) (store.GHJob, bool, error)
	GHGet(ctx context.Context, jobID string) (store.GHJob, error)
	GHClaim(ctx context.Context, jobID, owner string, ttl time.Duration) error
	GHUnclaim(ctx context.Context, jobID, owner string)
	GHPrepareDispatch(ctx context.Context, jobID, attemptID, host string, fence int64, payload map[string]any) error
	GHMarkDispatched(ctx context.Context, jobID, attemptID, host string, runID int64, runURL string) error
	GHDispatchFailedDefinitely(ctx context.Context, jobID, attemptID, host, reason string) error
	GHSetRecoveryRequired(ctx context.Context, jobID, host, reason string) error
	GHUpdateRun(ctx context.Context, jobID, host string, runID int64, runURL string, progress map[string]any) error
	GHComplete(ctx context.Context, jobID, host string, outputs []map[string]any) error
	GHOutputDownloaded(ctx context.Context, jobID, host string) error
	GHMarkReleaseDeleted(ctx context.Context, jobID string) error
	GHFail(ctx context.Context, jobID, host, status, reason string) error
	GHNewAttempt(ctx context.Context, jobID, host, reason string, maxAttempts int) (store.GHJob, error)
}

var _ Backend = (*store.Store)(nil)

// Fence supplies leadership proof. nil = HA off (single instance, no fencing).
type Fence interface {
	Token() int64
	Verify(ctx context.Context) error
}

// Service is the API.
type Service struct {
	be          Backend
	host        string
	token       string
	fence       func() Fence
	maxAttempts int
	claimTTL    time.Duration
}

// New creates the service. token is the shared secret handed to child
// processes through their environment; host is this host's id.
func New(be Backend, host, token string, fence func() Fence, maxAttempts int) *Service {
	if maxAttempts <= 0 {
		maxAttempts = 5
	}
	return &Service{be: be, host: host, token: token, fence: fence, maxAttempts: maxAttempts, claimTTL: 120 * time.Second}
}

// Request is the single JSON body shared by all ops.
type Request struct {
	LogicalKey    string           `json:"logical_key,omitempty"`
	Label         string           `json:"label,omitempty"`
	Repo          string           `json:"repo,omitempty"`
	ExecutionID   string           `json:"execution_id,omitempty"`
	CheckpointTag string           `json:"checkpoint_tag,omitempty"`
	JobID         string           `json:"job_id,omitempty"`
	AttemptID     string           `json:"attempt_id,omitempty"`
	RunID         int64            `json:"run_id,omitempty"`
	RunURL        string           `json:"run_url,omitempty"`
	Progress      map[string]any   `json:"progress,omitempty"`
	Outputs       []map[string]any `json:"outputs,omitempty"`
	Payload       map[string]any   `json:"payload,omitempty"`
	Status        string           `json:"status,omitempty"`
	Reason        string           `json:"reason,omitempty"`
	Definite      bool             `json:"definite,omitempty"`
}

// Response tells the helper what to do. Action values:
//
//	dispatch  create the release + dispatch attempt_id (first time or a deliberate new attempt)
//	verify    result of an earlier dispatch is unknown: look for an existing run/release, do NOT dispatch blindly
//	monitor   a run exists: keep watching it
//	download  the run succeeded: fetch outputs from the (still existing) release
//	done      outputs already downloaded and confirmed
//	wait      another process/host is handling this job right now
//	failed    attempt limit reached / permanent failure
type Response struct {
	OK             bool             `json:"ok"`
	Error          string           `json:"error,omitempty"`
	Fenced         bool             `json:"fenced,omitempty"`
	Action         string           `json:"action,omitempty"`
	JobID          string           `json:"job_id,omitempty"`
	AttemptID      string           `json:"attempt_id,omitempty"`
	Attempt        int              `json:"attempt,omitempty"`
	ReleaseTag     string           `json:"release_tag,omitempty"`
	Status         string           `json:"status,omitempty"`
	RunID          int64            `json:"run_id,omitempty"`
	RunURL         string           `json:"run_url,omitempty"`
	Outputs        []map[string]any `json:"outputs,omitempty"`
	ReleaseDeleted bool             `json:"release_deleted,omitempty"`
	OutboxState    string           `json:"outbox_state,omitempty"`
	CheckpointTag  string           `json:"checkpoint_tag,omitempty"`
	HostOwner      string           `json:"host_owner,omitempty"`
}

func (s *Service) respFrom(j store.GHJob, action string) Response {
	return Response{OK: true, Action: action, JobID: j.JobID, AttemptID: j.AttemptID, Attempt: j.CurrentAttempt, ReleaseTag: j.ReleaseTag,
		Status: j.Status, RunID: j.RunID, RunURL: j.RunURL, Outputs: j.Outputs, ReleaseDeleted: j.ReleaseDeleted,
		OutboxState: j.OutboxState, CheckpointTag: j.CheckpointTag, HostOwner: j.HostOwner}
}

func loopback(r *http.Request) bool {
	h, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		return false
	}
	ip := net.ParseIP(h)
	return ip != nil && ip.IsLoopback()
}

// Handler serves /internal/gh/<op>.
func (s *Service) Handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if !loopback(r) {
			w.WriteHeader(http.StatusForbidden)
			_ = json.NewEncoder(w).Encode(Response{Error: "loopback only"})
			return
		}
		got := strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
		if s.token == "" || subtle.ConstantTimeCompare([]byte(got), []byte(s.token)) != 1 {
			w.WriteHeader(http.StatusUnauthorized)
			_ = json.NewEncoder(w).Encode(Response{Error: "unauthorized"})
			return
		}
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		op := strings.TrimPrefix(r.URL.Path, "/internal/gh/")
		var req Request
		body, _ := io.ReadAll(io.LimitReader(r.Body, 1<<20))
		if len(body) > 0 {
			if err := json.Unmarshal(body, &req); err != nil {
				w.WriteHeader(http.StatusBadRequest)
				_ = json.NewEncoder(w).Encode(Response{Error: "bad json"})
				return
			}
		}
		ctx, cancel := context.WithTimeout(r.Context(), 20*time.Second)
		defer cancel()
		resp := s.Do(ctx, op, req)
		switch {
		case resp.Fenced:
			w.WriteHeader(http.StatusConflict)
		case !resp.OK:
			w.WriteHeader(http.StatusBadRequest)
		}
		_ = json.NewEncoder(w).Encode(resp)
	})
}

func fail(err error) Response {
	if errors.Is(err, store.ErrGHJobFenced) {
		return Response{Error: err.Error(), Fenced: true}
	}
	return Response{Error: err.Error()}
}

// leaderOK is the fencing gate for operations that create external effects.
func (s *Service) leaderOK(ctx context.Context) (int64, error) {
	if s.fence == nil {
		return 0, nil
	}
	f := s.fence()
	if f == nil {
		return 0, store.ErrGHJobFenced
	}
	if err := f.Verify(ctx); err != nil {
		return 0, errors.Join(store.ErrGHJobFenced, err)
	}
	return f.Token(), nil
}

// Do executes one op (exported for tests).
func (s *Service) Do(ctx context.Context, op string, req Request) Response {
	switch op {
	case "begin":
		if req.LogicalKey == "" {
			return Response{Error: "logical_key required"}
		}
		j, _, err := s.be.GHBegin(ctx, req.LogicalKey, req.Label, req.Repo, req.ExecutionID, s.host, req.CheckpointTag, nil)
		if err != nil {
			return fail(err)
		}
		if err := s.be.GHClaim(ctx, j.JobID, s.host, s.claimTTL); err != nil {
			if errors.Is(err, store.ErrGHJobClaimed) {
				return s.respFrom(j, "wait")
			}
			return fail(err)
		}
		switch j.Status {
		case store.GHCreated:
			return s.respFrom(j, "dispatch")
		case store.GHDispatching:
			// A previous host got as far as the outbox row and then vanished:
			// whether GitHub received the request is UNKNOWN.
			_ = s.be.GHSetRecoveryRequired(ctx, j.JobID, s.host, "dispatch result unknown after host change")
			j.Status = store.GHRecoveryRequired
			return s.respFrom(j, "verify")
		case store.GHRecoveryRequired:
			return s.respFrom(j, "verify")
		case store.GHDispatched, store.GHRunning:
			return s.respFrom(j, "monitor")
		case store.GHCompleted:
			return s.respFrom(j, "download")
		case store.GHOutputDownloaded:
			return s.respFrom(j, "done")
		case store.GHFailed, store.GHCancelled:
			nj, err := s.be.GHNewAttempt(ctx, j.JobID, s.host, "retry after "+strings.ToLower(j.Status)+": "+j.Error, s.maxAttempts)
			if err != nil {
				r := s.respFrom(j, "failed")
				r.Error = err.Error()
				return r
			}
			return s.respFrom(nj, "dispatch")
		}
		return Response{Error: "unknown job state " + j.Status}
	case "claim":
		if err := s.be.GHClaim(ctx, req.JobID, s.host, s.claimTTL); err != nil {
			return fail(err)
		}
		return Response{OK: true}
	case "unclaim":
		s.be.GHUnclaim(ctx, req.JobID, s.host)
		return Response{OK: true}
	case "prepare":
		fence, err := s.leaderOK(ctx)
		if err != nil {
			return fail(err)
		}
		if err := s.be.GHPrepareDispatch(ctx, req.JobID, req.AttemptID, s.host, fence, req.Payload); err != nil {
			return fail(err)
		}
		return Response{OK: true}
	case "dispatched":
		if err := s.be.GHMarkDispatched(ctx, req.JobID, req.AttemptID, s.host, req.RunID, req.RunURL); err != nil {
			return fail(err)
		}
		return Response{OK: true}
	case "dispatch_rejected":
		if err := s.be.GHDispatchFailedDefinitely(ctx, req.JobID, req.AttemptID, s.host, req.Reason); err != nil {
			return fail(err)
		}
		return Response{OK: true}
	case "recovery_required":
		if err := s.be.GHSetRecoveryRequired(ctx, req.JobID, s.host, req.Reason); err != nil {
			return fail(err)
		}
		return Response{OK: true}
	case "run":
		if err := s.be.GHUpdateRun(ctx, req.JobID, s.host, req.RunID, req.RunURL, req.Progress); err != nil {
			return fail(err)
		}
		_ = s.be.GHClaim(ctx, req.JobID, s.host, s.claimTTL)
		return Response{OK: true}
	case "complete":
		if err := s.be.GHComplete(ctx, req.JobID, s.host, req.Outputs); err != nil {
			return fail(err)
		}
		return Response{OK: true}
	case "downloaded":
		if err := s.be.GHOutputDownloaded(ctx, req.JobID, s.host); err != nil {
			return fail(err)
		}
		return Response{OK: true}
	case "released":
		if err := s.be.GHMarkReleaseDeleted(ctx, req.JobID); err != nil {
			return fail(err)
		}
		return Response{OK: true}
	case "fail":
		st := store.GHFailed
		if req.Status == store.GHCancelled {
			st = store.GHCancelled
		}
		if err := s.be.GHFail(ctx, req.JobID, s.host, st, req.Reason); err != nil {
			return fail(err)
		}
		return Response{OK: true}
	case "restart": // outputs lost and release gone: deliberate new attempt of the SAME logical job
		nj, err := s.be.GHNewAttempt(ctx, req.JobID, s.host, req.Reason, s.maxAttempts)
		if err != nil {
			return fail(err)
		}
		return s.respFrom(nj, "dispatch")
	}
	return Response{Error: "unknown op " + op}
}
