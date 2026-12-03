// Package engine is MicroFlow's execution engine. It is a dataflow
// work-queue interpreter, not a strict topological-sort DAG runner --
// that choice is deliberate: the sample workflow contains genuine
// cycles (e.g. "Retry New Topic (loop back)" -> NoOp -> back upstream,
// and every Model-Controller/Validate/Router/Wait retry loop). A
// work-queue naturally supports that without special-casing "loop
// nodes"; a topo-sort engine would not.
package engine

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"log"
	"os"
	"sort"
	"strings"
	"sync"
	"time"

	"microflow/internal/autoopt"
	"microflow/internal/expr"
	"microflow/internal/model"
)

// NodeExecutor is implemented once per model.NodeType (see internal/nodes).
type NodeExecutor interface {
	Execute(ctx context.Context, rc *RunContext, node *model.Node, input model.NodeOutput) (model.NodeOutput, error)
}

// StaticDataStore backs n8n's $getWorkflowStaticData('global') equivalent.
// Implementations MUST make Get+mutate+Set safe under concurrent runs of
// the same workflow (row-level locking in the Postgres implementation --
// see internal/store) since the spec explicitly calls out race
// conditions on shared counters/dedup state/retry queues.
type StaticDataStore interface {
	// WithLock runs fn while holding an exclusive lock on the workflow's
	// static data row, passing the current data and expecting the
	// (possibly mutated) data back to persist.
	WithLock(ctx context.Context, workflowID string, fn func(data map[string]any) (map[string]any, error)) error
}

// CredentialResolver looks up a decrypted secret for (workflowID, logicalName).
// Never logs, never returns secrets in error messages.
type CredentialResolver interface {
	Resolve(ctx context.Context, workflowID, logicalName string) (map[string]string, error)
}

// RunContext is passed to every node executor: it carries the workflow,
// the live execution log, the static-data/credential backends, a
// per-run scratch directory for spooled binaries, and cancellation.
type RunContext struct {
	Workflow    *model.Workflow
	Execution   *model.Execution
	StaticData  StaticDataStore
	Credentials CredentialResolver
	ScratchDir  string // per-execution temp dir; engine removes it on completion (rule 7: cleanup)

	// Owned is this execution's Auto Optimize ownership record (child
	// processes, HTTP bodies, ... it started). Optional: nil is a safe no-op
	// everywhere, so callers/tests that never set it behave exactly as before.
	Owned *autoopt.ServiceContext

	// ServiceEnv/GlobalEnv back Env(key) below: this Service's own
	// Environment overrides and the deployment-wide Global Environment,
	// both already decrypted once per run (see vault.EnvVault.ResolveAll
	// via runner.Runner) rather than per lookup. Nil-safe: a Runner that
	// never wires an env resolver (e.g. an older test helper) leaves
	// both nil, and Env falls straight through to the process
	// environment, exactly matching pre-Service-isolation behavior.
	ServiceEnv map[string]string
	GlobalEnv  map[string]string

	mu          sync.Mutex
	nodeOutputs map[string]map[string]any // last output's $json per node name, for $node[...] expressions

	// resourceGate bounds concurrent heavy work (FFmpeg/TTS/HTTP) so a
	// single execution never spins up unbounded child processes -- rule
	// 20 (no unbounded concurrency) and rule 19 (RAM-aware throttling).
	HeavyWorkGate chan struct{}

	// MemGuard, if set, lets node executors back off (via
	// MemGuard.WaitIfThrottled) before starting new heavy work when the
	// process is already near its RAM ceiling. Optional: nil is safe
	// (WaitIfThrottled/ShouldThrottle no-op on a nil receiver), so
	// callers/tests that don't wire one still work unchanged.
	MemGuard *MemGuard

	// NodeRunCap bounds how many NodeRunResult entries are kept live in
	// rc.Execution.NodeRuns during a run, so a workflow with a long
	// retry/loop pattern (up to MaxSteps steps) never accumulates
	// thousands of full input/output JSON snapshots in RAM before the
	// DB-side truncation in internal/store even gets a chance to run
	// (rule 18: don't let logs/JSON pile up in memory). Older entries are
	// dropped once the cap is exceeded; the most recent entries (which is
	// what an error/status needs) are always kept. Zero/unset falls back
	// to 500 in appendNodeRun. On a tight RAM budget this is one of the
	// biggest real (live, GC-tuning-proof) memory line items for a
	// large-graph workflow: every entry holds a full redacted copy of
	// that node's input AND output JSON, for every node the run has
	// executed so far -- set it low (e.g. 10-20) via
	// MICROFLOW_NODE_RUN_CAP for a single always-on production workflow
	// that doesn't need a long in-memory step-by-step history.
	NodeRunCap int

	// Redactor scrubs secret-shaped values (API keys, tokens, passwords
	// -- see redact.go) out of anything stored in Execution.NodeRuns,
	// which is what gets persisted, returned from the execute API, and
	// rendered in the frontend's node inspector. It never touches the
	// live data node executors/expressions actually work with (see
	// recordNodeOutput below), so Config Center's real key values keep
	// flowing to the nodes that need them -- only the copy that gets
	// displayed/logged is redacted. Nil is a safe no-op (a Runner that
	// doesn't set one behaves exactly as before, just unredacted).
	Redactor *SecretRedactor

	// OnNodeRun, if set, is invoked synchronously with every
	// NodeRunResult immediately after it's appended to
	// Execution.NodeRuns -- the single hook point live-progress delivery
	// (SSE) is built on. It MUST return quickly and MUST NOT block on
	// I/O: a slow/blocked subscriber would otherwise stall the engine
	// itself. internal/runner's async Manager wires this to a bounded,
	// non-blocking per-execution broadcaster (drop-oldest under
	// backpressure), never a direct network write. Nil is a safe no-op.
	OnNodeRun func(model.NodeRunResult)

	// Checkpoint persists the exact engine state needed for restart recovery.
	Checkpoint func(model.ExecutionCheckpointState) error

	// BeforeWait persists the current Wait node and its wake-up deadline
	// immediately before the wait begins.
	BeforeWait func(time.Time) error

	// ResumeWaitUntil is populated from a recovered checkpoint so a restarted
	// Wait node sleeps only for its remaining duration.
	ResumeWaitUntil time.Time

	// CurrentOperationID is deterministic for the current node execution step.
	// Side-effecting executors may forward it to APIs that support idempotency.
	CurrentOperationID string
}

// appendNodeRun records one node's result, trimming the oldest entries
// once nodeRunCap is exceeded (default 500, matching the store's
// persisted-history cap) instead of growing rc.Execution.NodeRuns
// without bound for the lifetime of a long-running execution. Also
// fires OnNodeRun (if set) so live progress (SSE) reflects every node
// transition, not just the terminal execution state.
// Env resolves one environment variable name with MicroFlow's Global
// Environment precedence (rule 2): this Service's own Environment
// override first, then the deployment-wide Global Environment, then the
// process environment (unchanged pre-Service-isolation behavior) --
// never the other way around, and never mixing in another Service's
// override. Used by both the Code node's $env allowlist and
// nodes/google.go's GOOGLE_SHEETS_URL lookup, so every place MicroFlow
// reads "an env var configured by the operator" goes through one
// consistent precedence chain instead of two copies drifting apart.
func (rc *RunContext) Env(key string) string {
	if rc.ServiceEnv != nil {
		if v, ok := rc.ServiceEnv[key]; ok {
			return v
		}
	}
	if rc.GlobalEnv != nil {
		if v, ok := rc.GlobalEnv[key]; ok {
			return v
		}
	}
	return os.Getenv(key)
}

// LookupEnv is Env's (value, ok) counterpart, for callers (Code node's
// $env allowlist) that need to distinguish "unset" from "set to empty
// string" -- see nodes.CodeExecutor.envAllowlist's doc comment.
func (rc *RunContext) LookupEnv(key string) (string, bool) {
	if rc.ServiceEnv != nil {
		if v, ok := rc.ServiceEnv[key]; ok {
			return v, true
		}
	}
	if rc.GlobalEnv != nil {
		if v, ok := rc.GlobalEnv[key]; ok {
			return v, true
		}
	}
	return os.LookupEnv(key)
}

// ProcessEnv returns the complete merged environment for a child
// process started on behalf of this run, in os/exec "KEY=VALUE" form:
// the host/Render process environment, overlaid by the Global
// Environment, overlaid by this run's own Service Environment (same
// precedence as Env/LookupEnv: Service > Global > host). It only ever
// reads rc.ServiceEnv/rc.GlobalEnv, which the runner loaded for this
// run's own Service, so another Service's variables can never appear.
// extra ("KEY=VALUE" pairs such as MICROFLOW_OPERATION_ID) are applied
// last and win. Malformed names (empty, or containing '=' or NUL) are
// skipped instead of corrupting the child's environment block.
func (rc *RunContext) ProcessEnv(extra ...string) []string {
	host := os.Environ()
	merged := make(map[string]string, len(host)+len(rc.GlobalEnv)+len(rc.ServiceEnv)+len(extra))
	for _, kv := range host {
		if i := strings.IndexByte(kv, '='); i > 0 {
			merged[kv[:i]] = kv[i+1:]
		}
	}
	overlay := func(m map[string]string) {
		for k, v := range m {
			if k == "" || strings.ContainsAny(k, "=\x00") || strings.IndexByte(v, 0) >= 0 {
				continue
			}
			merged[k] = v
		}
	}
	overlay(rc.GlobalEnv)
	overlay(rc.ServiceEnv)
	for _, kv := range extra {
		if i := strings.IndexByte(kv, '='); i > 0 {
			merged[kv[:i]] = kv[i+1:]
		}
	}
	out := make([]string, 0, len(merged))
	for k, v := range merged {
		out = append(out, k+"="+v)
	}
	return out
}

func (rc *RunContext) appendNodeRun(result model.NodeRunResult) {
	limit := rc.NodeRunCap
	if limit <= 0 {
		limit = 500
	}
	if os.Getenv("MICROFLOW_DEBUG_NODE_RUN_SIZE") != "" {
		ib, _ := json.Marshal(result.Input)
		ob, _ := json.Marshal(result.Output)
		fmt.Fprintf(os.Stderr, "NODE_RUN_SIZE node=%q input=%dB output=%dB\n", result.NodeName, len(ib), len(ob))
	}
	rc.Execution.NodeRuns = append(rc.Execution.NodeRuns, result)
	if extra := len(rc.Execution.NodeRuns) - limit; extra > 0 {
		// Deliberately a fresh copy, NOT rc.Execution.NodeRuns[extra:].
		// Re-slicing from the front keeps pointing into the SAME backing
		// array, which means every "dropped" older entry's Input/Output
		// (full JSON maps, potentially holding large base64
		// image/video/file payloads read via $readFileBase64) stays
		// reachable -- and therefore un-collectible -- through that
		// array for as long as append() keeps reusing its remaining
		// capacity, which can be a long time. Copying into a new,
		// exactly-sized slice drops the last reference to the old array
		// immediately, so the trimmed entries' data becomes real garbage
		// on this very call instead of an invisible leak that no amount
		// of GOGC/GOMEMLIMIT tuning can free (this was the single
		// largest live-memory contributor measured for a ~140-node
		// workflow -- see LOWRAM.md).
		trimmed := make([]model.NodeRunResult, limit)
		copy(trimmed, rc.Execution.NodeRuns[extra:])
		rc.Execution.NodeRuns = trimmed
	}
	if rc.OnNodeRun != nil {
		rc.OnNodeRun(result)
	}
}

func (rc *RunContext) recordNodeOutput(name string, out model.NodeOutput) {
	rc.mu.Lock()
	defer rc.mu.Unlock()
	if len(out) == 0 || len(out[0]) == 0 {
		return
	}
	if rc.nodeOutputs == nil {
		rc.nodeOutputs = map[string]map[string]any{}
	}
	rc.nodeOutputs[name] = out[0][0].JSON
}

func (rc *RunContext) ExprContext(currentJSON map[string]any) expr.Context {
	rc.mu.Lock()
	defer rc.mu.Unlock()
	return expr.Context{
		JSON:        currentJSON,
		NodeOutputs: rc.nodeOutputs,
		Execution: map[string]any{
			"id":   rc.Execution.ID,
			"mode": rc.Execution.Mode,
		},
		// {{ $env.X }} resolves through the same Service > Global > host
		// chain as every other environment lookup in this run.
		Env: rc.Env,
	}
}

// Engine ties a node-type registry to workflow execution.
type Engine struct {
	Registry map[model.NodeType]NodeExecutor

	// MaxSteps hard-caps total node executions per run, independent of
	// any individual node's retry count -- a backstop against runaway
	// loops (security rule 22: "Infinite loops").
	MaxSteps int
	// MaxConcurrentHeavy bounds simultaneous executeCommand/httpRequest
	// work (FFmpeg, TTS, AI calls) for the 512MB RAM budget.
	MaxConcurrentHeavy int
	// LoopRepeatLimit aborts a run when one node receives the exact same
	// input more than this many times (a stuck cycle, see loopGuard).
	// 0 disables the check; MaxSteps stays as the backstop either way.
	LoopRepeatLimit int
	// DefaultNodeTries is how many times a node of a type listed in
	// DefaultRetryTypes is tried when the workflow itself did not turn "Retry On
	// Fail" on for it. Only transient errors are retried (errors marked
	// Permanent -- bad credentials, missing config -- never are). Without this a
	// single network blip / 429 / 5xx on a node with no retry setting ended the
	// whole run, however far it had got. <=1 keeps the old behaviour.
	DefaultNodeTries int
	// DefaultRetryTypes limits DefaultNodeTries to node types that are safe to
	// repeat. Publishing nodes (YouTube/social/Gmail/Sheets) are deliberately not
	// included: repeating them could post twice.
	DefaultRetryTypes map[model.NodeType]bool
}

// maxTries is how often node may be attempted: its own n8n-style retry setting
// if it has one, otherwise the engine's default for safe-to-repeat node types.
func (e *Engine) maxTries(node *model.Node) int {
	if n := maxNodeTries(node); n > 1 {
		return n
	}
	if node != nil && !node.RetryOnFail && e.DefaultNodeTries > 1 && e.DefaultRetryTypes[node.Type] {
		return e.DefaultNodeTries
	}
	return 1
}

func New(registry map[model.NodeType]NodeExecutor) *Engine {
	return &Engine{
		Registry:           registry,
		MaxSteps:           5000,
		MaxConcurrentHeavy: 2,
		LoopRepeatLimit:    0, // opt-in: see loopGuard for why it is off by default
	}
}

type queueItem = model.CheckpointQueueItem

// Run executes wf starting from the given trigger node with the given
// seed input, following connections as a work queue. It returns a
// fully populated model.Execution (for the Execution panel: status,
// per-node input/output/error/logs/duration) whether or not the run
// ultimately errors.
func (e *Engine) Run(ctx context.Context, rc *RunContext, startNode string, seed model.NodeOutput) (*model.Execution, error) {
	return e.RunWithCheckpoint(ctx, rc, startNode, seed, nil)
}

// RunWithCheckpoint executes a fresh workflow or restores the exact work
// queue, retry counters and expression context from a durable checkpoint.
// It deliberately does not serialize the entire RunContext.
func (e *Engine) RunWithCheckpoint(ctx context.Context, rc *RunContext, startNode string, seed model.NodeOutput, resume *model.ExecutionCheckpointState) (*model.Execution, error) {
	rc.Execution.Status = model.StatusRunning
	if rc.Execution.StartedAt.IsZero() {
		rc.Execution.StartedAt = time.Now()
	}
	rc.HeavyWorkGate = make(chan struct{}, e.MaxConcurrentHeavy)

	queue := []queueItem{{NodeName: startNode, Input: seed}}
	steps := 0
	perNodeAttempts := map[string]int{}
	began := time.Now()
	loops := newLoopGuard(e.LoopRepeatLimit)
	nodeRuns := map[string]int{} // how often each node ran in THIS pass (diagnostics for MaxSteps)
	resumeOperationID := ""
	if resume != nil {
		queue = append([]queueItem(nil), resume.Pending...)
		steps = resume.Steps
		for k, v := range resume.NodeAttempts {
			perNodeAttempts[k] = v
		}
		if len(resume.NodeOutputs) > 0 {
			rc.nodeOutputs = make(map[string]map[string]any, len(resume.NodeOutputs))
			for k, v := range resume.NodeOutputs {
				rc.nodeOutputs[k] = v
			}
		}
		if resume.Wait != nil {
			rc.ResumeWaitUntil = resume.Wait.Until
		}
		if len(resume.Pending) > 0 {
			resumeOperationID = resume.Pending[0].OperationID
		}
	}

	// lastClean is the newest checkpointed state whose pending work holds no
	// spooled-file references. While the live state does hold such references
	// it is stored next to it as Fallback (see model.ExecutionCheckpointState),
	// so a restart or a move to another host -- where those files no longer
	// exist -- re-enters here instead of throwing the whole run away.
	var lastClean *model.ExecutionCheckpointState
	if resume != nil {
		if resume.Fallback != nil {
			fb := *resume.Fallback
			fb.Fallback = nil
			lastClean = &fb
		} else if !resume.HasBinaryRefs() && len(resume.Pending) > 0 {
			c := *resume
			c.Fallback = nil
			lastClean = &c
		}
	}

	checkpoint := func(status model.ExecutionStatus, pending []queueItem, last string, wait *model.CheckpointWait) error {
		if rc.Checkpoint == nil {
			return nil
		}
		st := model.ExecutionCheckpointState{
			Version:       1,
			LastCompleted: last,
			Pending:       append([]queueItem(nil), pending...),
			NodeOutputs:   rc.snapshotNodeOutputs(),
			NodeAttempts:  cloneAttempts(perNodeAttempts),
			Steps:         steps,
			Status:        status,
			Wait:          wait,
		}
		if len(st.Pending) > 0 && (status == model.StatusQueued || status == model.StatusRunning || status == model.StatusWaiting) {
			if st.HasBinaryRefs() {
				st.Fallback = lastClean
			} else {
				c := st
				lastClean = &c
			}
		}
		return rc.Checkpoint(st)
	}

	// Durability is best-effort. A slow/unreachable database, or a state that
	// has grown past the size limit, must never end a run that is otherwise
	// healthy -- the run just becomes less recoverable until a later checkpoint
	// succeeds. After a failure the next few attempts are skipped so a database
	// outage does not add its full timeout to every single node.
	var ckFailures int
	var ckSkipUntil time.Time
	softCheckpoint := func(status model.ExecutionStatus, pending []queueItem, last string, wait *model.CheckpointWait) {
		if rc.Checkpoint == nil {
			return
		}
		if status != model.StatusWaiting && time.Now().Before(ckSkipUntil) {
			return
		}
		if err := checkpoint(status, pending, last, wait); err != nil {
			ckFailures++
			ckSkipUntil = time.Now().Add(20 * time.Second)
			if ckFailures <= 3 || ckFailures%25 == 0 {
				log.Printf("engine: execution %s: checkpoint failed (%d so far), run continues without it: %v", rc.Execution.ID, ckFailures, err)
			}
			return
		}
		ckFailures = 0
		ckSkipUntil = time.Time{}
	}

	// The starting queue is itself a valid checkpoint. This makes an accepted
	// async execution recoverable even when the process dies before node 1.
	if resume == nil {
		softCheckpoint(model.StatusQueued, queue, "", nil)
	}

	var runErr error

runLoop:
	for len(queue) > 0 {
		select {
		case <-ctx.Done():
			rc.Execution.Status = model.StatusCancelled
			runErr = ctx.Err()
			break runLoop
		default:
		}

		steps++
		if steps > e.MaxSteps {
			runErr = fmt.Errorf("engine: exceeded MaxSteps (%d) -- probable infinite loop, aborting%s", e.MaxSteps, busiestNodes(nodeRuns))
			rc.Execution.Status = model.StatusError
			break runLoop
		}

		item := queue[0]
		queue = queue[1:]
		nodeRuns[item.NodeName]++
		if n, stuck := loops.Observe(item.NodeName, item.Input); stuck {
			runErr = fmt.Errorf("engine: loop detected -- node %q received the identical input %d times with no change (limit %d); aborting this run so the next Service can start%s", item.NodeName, n, e.LoopRepeatLimit, busiestNodes(nodeRuns))
			rc.Execution.Status = model.StatusError
			break runLoop
		}

		node, ok := rc.Workflow.Nodes[item.NodeName]
		if !ok {
			log.Printf("engine: connection references unknown node %q, skipping", item.NodeName)
			continue
		}
		if node.Disabled || node.Type == model.TypeStickyNote {
			continue
		}
		exec, ok := e.Registry[node.Type]
		if !ok {
			runErr = fmt.Errorf("engine: no executor registered for node %q (type %q) -- unsupported node must not be silently skipped", node.Name, node.OriginalType)
			rc.Execution.Status = model.StatusError
			break runLoop
		}

		perNodeAttempts[node.Name]++
		attempt := perNodeAttempts[node.Name]
		if resumeOperationID != "" && item.OperationID != "" {
			rc.CurrentOperationID = item.OperationID
		} else {
			rc.CurrentOperationID = deterministicOperationID(rc.Execution.ID, steps, node.Name)
		}
		// The current node is now the durable recovery boundary. Persist it
		// with its incremented attempt and stable operation ID before any
		// external side effect can happen. A crash after the side effect but
		// before node success will therefore re-enter the same logical operation
		// instead of inventing a new operation ID. Exactly-once still depends on
		// the downstream API supporting idempotency/reconciliation.
		currentItem := item
		currentItem.OperationID = rc.CurrentOperationID
		startPending := make([]queueItem, 0, len(queue)+1)
		startPending = append(startPending, currentItem)
		startPending = append(startPending, queue...)
		softCheckpoint(model.StatusRunning, startPending, lastCompletedNode(rc.Execution), nil)
		resumeOperationID = ""
		if node.Type == model.TypeWait {
			rc.BeforeWait = func(until time.Time) error {
				pending := make([]queueItem, 0, len(queue)+1)
				pending = append(pending, currentItem)
				pending = append(pending, queue...)
				// Not being able to persist the wake-up time must not fail the
				// wait: the node still waits, it is just not resumable mid-wait.
				softCheckpoint(model.StatusWaiting, pending, "", &model.CheckpointWait{Until: until})
				return nil
			}
		} else {
			rc.BeforeWait = nil
		}

		started := time.Now()
		var out model.NodeOutput
		var nodeErr error
		tries := e.maxTries(node)
		for a := 1; a <= tries; a++ {
			out, nodeErr = safeExecute(ctx, exec, rc, node, item.Input)
			if nodeErr == nil {
				break
			}
			if IsPermanent(nodeErr) {
				break
			}
			if a < tries {
				// Context-aware: a Cancel()/timeout must not wait out the backoff.
				select {
				case <-ctx.Done():
				case <-time.After(retryBackoff(node.WaitBetweenTriesMs, a)):
				}
				if ctx.Err() != nil {
					break
				}
			}
		}
		duration := time.Since(started)

		result := model.NodeRunResult{
			NodeName:  node.Name,
			Input:     rc.Redactor.RedactOutput(item.Input),
			StartedAt: started,
			Duration:  duration,
			Attempt:   attempt,
		}

		if nodeErr != nil {
			if ctx.Err() != nil {
				result.Status = model.StatusCancelled
				result.Error = rc.Redactor.RedactString(nodeErr.Error())
				rc.appendNodeRun(result)
				rc.Execution.Status = model.StatusCancelled
				runErr = ctx.Err()
				break runLoop
			}
			result.Status = model.StatusError
			result.Error = rc.Redactor.RedactString(nodeErr.Error())
			if node.ContinueOnFail {
				errItem := model.Item{JSON: map[string]any{"error": nodeErr.Error()}}
				errOut := model.NodeOutput{{errItem}}
				branchIdx := 0
				if node.OnErrorMode == "continueErrorOutput" {
					branchIdx = 1
					errOut = model.NodeOutput{{}, {errItem}}
				}
				result.Output = rc.Redactor.RedactOutput(errOut)
				rc.appendNodeRun(result)
				enqueueFromBranch(&queue, rc.Workflow, node.Name, branchIdx, []model.Item{errItem})
				// The next iteration's pre-node checkpoint already persists this
				// exact state (queue + outputs + last completed), so a second
				// synchronous DB write here only doubles per-node latency.
				if len(queue) == 0 {
					softCheckpoint(model.StatusRunning, queue, node.Name, nil)
				}
				continue
			}
			rc.appendNodeRun(result)
			runErr = fmt.Errorf("node %q failed: %w", node.Name, nodeErr)
			rc.Execution.Status = model.StatusError
			break runLoop
		}

		result.Status = model.StatusSuccess
		result.Output = rc.Redactor.RedactOutput(out)
		rc.appendNodeRun(result)
		rc.recordNodeOutput(node.Name, out)

		for _, conn := range rc.Workflow.Connections[node.Name] {
			if conn.SourceIndex >= len(out) {
				continue
			}
			branchItems := out[conn.SourceIndex]
			if len(branchItems) == 0 {
				continue
			}
			queue = append(queue, queueItem{
				NodeName: conn.TargetName,
				Input:    model.NodeOutput{branchItems},
			})
		}
		// Skip when more work is queued: the next node's pre-start checkpoint
		// persists the same state immediately (halves DB round-trips/node).
		if len(queue) > 0 {
			continue
		}
		// The node already succeeded: whatever happens to this checkpoint, the
		// run goes on (see softCheckpoint).
		softCheckpoint(model.StatusRunning, queue, node.Name, nil)
	}

	if runErr == nil && rc.Execution.Status == model.StatusRunning {
		rc.Execution.Status = model.StatusSuccess
		if err := checkpoint(model.StatusSuccess, nil, lastCompletedNode(rc.Execution), nil); err != nil {
			// Terminal execution state is still persisted by Runner; startup
			// orphan cleanup will remove a stale checkpoint if needed.
			log.Printf("engine: terminal checkpoint failed: %v", err)
		}
	}
	// Every execution has its OWN step counter (it starts at 0 for each
	// Service run). This line shows how close each run came to the limit.
	errText := ""
	if runErr != nil {
		errText = runErr.Error()
	}
	log.Printf("engine: execution %s workflow=%s ended status=%s steps=%d/%d duration=%s error=%q",
		rc.Execution.ID, rc.Workflow.ID, rc.Execution.Status, steps, e.MaxSteps, time.Since(began).Round(time.Second), errText)
	now := time.Now()
	rc.Execution.FinishedAt = &now
	if runErr != nil {
		rc.Execution.Error = runErr.Error()
	}
	return rc.Execution, runErr
}

func maxNodeTries(node *model.Node) int {
	if node == nil || !node.RetryOnFail || node.MaxTries <= 1 {
		return 1
	}
	return node.MaxTries
}

func (rc *RunContext) snapshotNodeOutputs() map[string]map[string]any {
	rc.mu.Lock()
	defer rc.mu.Unlock()
	if len(rc.nodeOutputs) == 0 {
		return nil
	}
	out := make(map[string]map[string]any, len(rc.nodeOutputs))
	for k, v := range rc.nodeOutputs {
		out[k] = v
	}
	return out
}

func cloneAttempts(in map[string]int) map[string]int {
	if len(in) == 0 {
		return nil
	}
	out := make(map[string]int, len(in))
	for k, v := range in {
		out[k] = v
	}
	return out
}

func deterministicOperationID(executionID string, step int, nodeName string) string {
	h := sha256.New()
	_, _ = h.Write([]byte(executionID))
	_, _ = h.Write([]byte{0})
	_, _ = h.Write([]byte(fmt.Sprintf("%d", step)))
	_, _ = h.Write([]byte{0})
	_, _ = h.Write([]byte(nodeName))
	return hex.EncodeToString(h.Sum(nil))[:24]
}

func lastCompletedNode(ex *model.Execution) string {
	if ex == nil || len(ex.NodeRuns) == 0 {
		return ""
	}
	return ex.NodeRuns[len(ex.NodeRuns)-1].NodeName
}

// enqueueFromBranch appends one queue item per connection leaving
// node.Name on output index branchIdx, carrying items as that
// connection's input. Used both by the normal success path (inlined
// above) and by the ContinueOnFail error-item path, which needs the
// exact same branch-routing logic (continueErrorOutput routes to
// index 1, continueRegularOutput/legacy continueOnFail to index 0).
func enqueueFromBranch(queue *[]queueItem, wf *model.Workflow, nodeName string, branchIdx int, items []model.Item) int {
	if len(items) == 0 {
		return 0
	}
	n := 0
	for _, conn := range wf.Connections[nodeName] {
		if conn.SourceIndex != branchIdx {
			continue
		}
		*queue = append(*queue, queueItem{NodeName: conn.TargetName, Input: model.NodeOutput{items}})
		n++
	}
	return n
}

// maxRetryBackoff caps exponential backoff between a node's own retry
// attempts so a misconfigured/very large WaitBetweenTriesMs (or a
// high MaxTries) can never stall a run for an unreasonable time.
const maxRetryBackoff = 30 * time.Second

// retryBackoff computes the wait before retry attempt (a+1), given the
// node's configured base wait in milliseconds. It doubles per attempt
// (1x, 2x, 4x, ...) so a run of transient 429/5xx errors backs off
// instead of hammering the same failing endpoint on a fixed interval,
// capped at maxRetryBackoff. baseMs<=0 falls back to a 1s base (the
// parser already defaults WaitBetweenTriesMs to 1000 when unset, so
// this is just a defensive floor for callers that construct a Node
// directly, e.g. in tests).
func retryBackoff(baseMs int, attempt int) time.Duration {
	if baseMs <= 0 {
		baseMs = 1000
	}
	base := time.Duration(baseMs) * time.Millisecond
	if attempt < 1 {
		attempt = 1
	}
	shift := attempt - 1
	if shift > 10 { // guard against overflow from a runaway attempt count
		shift = 10
	}
	wait := base << shift
	if wait > maxRetryBackoff || wait <= 0 {
		wait = maxRetryBackoff
	}
	return wait
}

// busiestNodes names the (up to) five nodes that ran most often, so a
// MaxSteps abort tells the operator WHICH loop was spinning.
func busiestNodes(runs map[string]int) string {
	if len(runs) == 0 {
		return ""
	}
	type kv struct {
		name string
		n    int
	}
	list := make([]kv, 0, len(runs))
	for k, v := range runs {
		list = append(list, kv{k, v})
	}
	sort.Slice(list, func(i, j int) bool { return list[i].n > list[j].n })
	if len(list) > 5 {
		list = list[:5]
	}
	parts := make([]string, 0, len(list))
	for _, e := range list {
		parts = append(parts, fmt.Sprintf("%q x%d", e.name, e.n))
	}
	return " [most-run nodes: " + strings.Join(parts, ", ") + "]"
}
