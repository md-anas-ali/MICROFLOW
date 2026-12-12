package runner

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"microflow/internal/model"
)

const checkpointVersion = 1

// ErrCheckpointTooLarge re-exports model.ErrCheckpointTooLarge under the
// runner package so existing errors.Is(err, ErrCheckpointTooLarge) call
// sites in this package keep working, while store/postgres.go (which
// produces the error) and this package (which checks for it) share the
// same identity via model.
var ErrCheckpointTooLarge = model.ErrCheckpointTooLarge
var ErrInvalidCheckpoint = errors.New("invalid execution checkpoint")

// CheckpointStore is the narrow persistence contract used by Runner/Manager.
// PostgreSQL is the production implementation; no second database or queue is
// introduced.
type CheckpointStore interface {
	SaveExecutionCheckpoint(context.Context, *model.ExecutionCheckpoint) error
	DeleteExecutionCheckpoint(context.Context, string) error
	ClaimRecoverableExecutionCheckpoints(context.Context, string, int, time.Duration) ([]*model.ExecutionCheckpoint, error)
	ClearExecutionCheckpointLease(context.Context, string, string) error
	CleanupOrphanedExecutionCheckpoints(context.Context, int, time.Time) (int64, error)
}

func checkpointMaxBytes() int {
	const def = 512 * 1024
	if v := os.Getenv("MICROFLOW_MAX_CHECKPOINT_BYTES"); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n >= 64*1024 && n <= 4*1024*1024 {
			return n
		}
	}
	return def
}

func recoveryLease() time.Duration {
	const def = 1 * time.Hour
	if v := os.Getenv("MICROFLOW_RECOVERY_LEASE_SECONDS"); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n >= 60 && n <= 24*60*60 {
			return time.Duration(n) * time.Second
		}
	}
	return def
}

func recoveryBatchSize(maxQueued int) int {
	if maxQueued < 1 {
		return 1
	}
	if maxQueued > 16 {
		return 16
	}
	return maxQueued
}

// workflowHash fingerprints what a checkpoint's pending work actually depends
// on: the nodes (type, parameters, retry/disable settings) and their
// connections. Bookkeeping that changes without altering how the workflow runs
// -- updatedAt/createdAt, the Active flag, workflow Settings (schedule
// toggles live there), node canvas positions -- is deliberately left out.
// Hashing the whole struct made an unrelated save (e.g. enabling a schedule)
// "change" the workflow and get a perfectly good checkpoint thrown away.
func workflowHash(wf *model.Workflow) (string, error) {
	type hashedNode struct {
		ID, Name, Type, OriginalType string
		TypeVersion                  float64
		Parameters                   map[string]any
		Credentials                  map[string]string
		Disabled                     bool
		RetryOnFail                  bool
		MaxTries, WaitBetweenTriesMs int
		ContinueOnFail               bool
		OnErrorMode                  string
	}
	nodes := make(map[string]hashedNode, len(wf.Nodes))
	for k, n := range wf.Nodes {
		if n == nil {
			continue
		}
		nodes[k] = hashedNode{
			ID: n.ID, Name: n.Name, Type: string(n.Type), OriginalType: n.OriginalType, TypeVersion: n.TypeVersion,
			Parameters: n.Parameters, Credentials: n.Credentials, Disabled: n.Disabled,
			RetryOnFail: n.RetryOnFail, MaxTries: n.MaxTries, WaitBetweenTriesMs: n.WaitBetweenTriesMs,
			ContinueOnFail: n.ContinueOnFail, OnErrorMode: n.OnErrorMode,
		}
	}
	b, err := json.Marshal(struct {
		ID          string
		Nodes       map[string]hashedNode
		Connections map[string][]model.Connection
	}{wf.ID, nodes, wf.Connections})
	if err != nil {
		return "", err
	}
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:]), nil
}

// validateCheckpoint checks that cp may be resumed against wf. It only reports
// problems that make the checkpoint unusable; see resolveCheckpoint for how
// recoverable problems (changed workflow, vanished scratch files) are handled.
func validateCheckpoint(cp *model.ExecutionCheckpoint, wf *model.Workflow, scratchRoot string) error {
	if err := checkpointIdentity(cp, wf); err != nil {
		return err
	}
	if err := stateBounds(&cp.State); err != nil {
		return err
	}
	return stateResumable(&cp.State, wf, scratchRoot, cp.ExecutionID)
}

func checkpointIdentity(cp *model.ExecutionCheckpoint, wf *model.Workflow) error {
	if cp == nil || cp.State.Version != checkpointVersion || cp.ExecutionID == "" || cp.WorkflowID == "" || cp.WorkflowID != wf.ID {
		return ErrInvalidCheckpoint
	}
	return nil
}

func stateBounds(st *model.ExecutionCheckpointState) error {
	if st.Steps < 0 || st.Steps > 1000000 || len(st.Pending) > 4096 || len(st.NodeAttempts) > 2048 || len(st.NodeOutputs) > 2048 {
		return fmt.Errorf("%w: bounded state limits exceeded", ErrInvalidCheckpoint)
	}
	if st.Status != model.StatusQueued && st.Status != model.StatusRunning && st.Status != model.StatusWaiting && st.Status != model.StatusSuccess && st.Status != model.StatusError && st.Status != model.StatusCancelled {
		return fmt.Errorf("%w: unknown execution status", ErrInvalidCheckpoint)
	}
	return nil
}

// stateResumable reports whether st can be executed as it is on THIS host: every
// pending node still exists and every spooled file it references is present.
func stateResumable(st *model.ExecutionCheckpointState, wf *model.Workflow, scratchRoot, executionID string) error {
	if st.Wait != nil {
		if st.Status != model.StatusWaiting || len(st.Pending) == 0 {
			return fmt.Errorf("%w: invalid waiting state", ErrInvalidCheckpoint)
		}
		if n, ok := wf.Nodes[st.Pending[0].NodeName]; !ok || n.Type != model.TypeWait {
			return fmt.Errorf("%w: waiting checkpoint does not point to a wait node", ErrInvalidCheckpoint)
		}
	}
	for _, item := range st.Pending {
		if item.NodeName == "" {
			return fmt.Errorf("%w: empty pending node", ErrInvalidCheckpoint)
		}
		if _, ok := wf.Nodes[item.NodeName]; !ok {
			return fmt.Errorf("%w: pending node %q no longer exists", ErrInvalidCheckpoint, item.NodeName)
		}
		for _, branch := range item.Input {
			for _, it := range branch {
				for _, br := range it.Binary {
					if !validScratchRef(br.FileName, scratchRoot, executionID) {
						return fmt.Errorf("%w: missing/unsafe binary reference", ErrInvalidCheckpoint)
					}
					if br.SizeBytes < 0 {
						return fmt.Errorf("%w: negative binary size", ErrInvalidCheckpoint)
					}
				}
			}
		}
	}
	return nil
}

// resolveCheckpoint decides WHERE a recovered execution continues. It replaces
// the old all-or-nothing validation, which deleted the checkpoint and failed
// the execution for problems that do not actually prevent recovery:
//
//   - The workflow was saved/changed since the checkpoint: the run continues as
//     long as the pending nodes still exist (logged, not fatal).
//   - The spooled files the pending work refers to are gone (server restarted,
//     or the run moved to another host with its own empty disk): the run
//     re-enters at the checkpoint's Fallback -- the last state that needed no
//     files -- and the nodes that made the files run again. Nothing before
//     that point is repeated.
//
// cp.State is replaced in place when the fallback is used. Only a checkpoint
// with no usable state at all returns an error.
func resolveCheckpoint(cp *model.ExecutionCheckpoint, wf *model.Workflow, scratchRoot string) error {
	if err := checkpointIdentity(cp, wf); err != nil {
		return err
	}
	if err := stateBounds(&cp.State); err != nil {
		return err
	}
	if h, err := workflowHash(wf); err != nil || !strings.EqualFold(h, cp.WorkflowHash) {
		log.Printf("recovery: execution=%s workflow definition changed since the checkpoint; continuing from the saved position", cp.ExecutionID)
	}
	if cp.State.Status == model.StatusSuccess || cp.State.Status == model.StatusError || cp.State.Status == model.StatusCancelled {
		return nil // terminal: handled by the caller
	}
	primaryErr := stateResumable(&cp.State, wf, scratchRoot, cp.ExecutionID)
	if primaryErr == nil {
		return nil
	}
	if fb := cp.State.Fallback; fb != nil {
		cand := *fb
		cand.Fallback = nil
		if cand.Version == 0 {
			cand.Version = checkpointVersion
		}
		if cand.Status == model.StatusWaiting && cand.Wait == nil {
			cand.Status = model.StatusRunning
		}
		if err := stateBounds(&cand); err == nil && len(cand.Pending) > 0 {
			if fbErr := stateResumable(&cand, wf, scratchRoot, cp.ExecutionID); fbErr == nil {
				log.Printf("recovery: execution=%s cannot resume exactly (%v); re-entering at the last file-independent step %d (nodes after it run again)", cp.ExecutionID, primaryErr, cand.Steps)
				cp.State = cand
				return nil
			} else {
				log.Printf("recovery: execution=%s fallback state is not usable either: %v", cp.ExecutionID, fbErr)
			}
		}
	}
	return primaryErr
}

func validScratchRef(name, scratchRoot, executionID string) bool {
	if name == "" {
		return true
	}
	base := filepath.Join(scratchRoot, executionID)
	cleanBase, _ := filepath.Abs(base)
	cleanName, _ := filepath.Abs(name)
	if cleanBase == "" || cleanName == "" {
		return false
	}
	rel, err := filepath.Rel(cleanBase, cleanName)
	if err != nil || rel == "." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) || rel == ".." {
		return false
	}
	_, err = os.Stat(cleanName)
	return err == nil
}
