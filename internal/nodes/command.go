package nodes

import (
	"context"
	"fmt"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"microflow/internal/engine"
	"microflow/internal/expr"
	"microflow/internal/model"
)

// maxCaptureBytes bounds how much of a child process's stdout/stderr
// boundedWriter will actually buffer. FFmpeg in particular can emit
// megabytes of progress/frame lines on stderr for a long render; the
// old code captured all of it into a bytes.Buffer and only truncated
// the string afterward, so peak RSS during a render tracked the full
// (unbounded) output size, not the ~8KB actually kept. boundedWriter
// keeps writing past the cap cheap (just counts bytes) instead of
// allocating for them.
const maxCaptureBytes = 16 * 1024

// boundedWriter is an io.Writer that keeps at most maxCaptureBytes and
// silently drops (without allocating for) anything past that, while
// still reporting the total bytes seen via Truncated().
type boundedWriter struct {
	buf   []byte
	limit int
	total int
}

func newBoundedWriter(limit int) *boundedWriter {
	return &boundedWriter{limit: limit}
}

func (w *boundedWriter) Write(p []byte) (int, error) {
	w.total += len(p)
	if room := w.limit - len(w.buf); room > 0 {
		if room > len(p) {
			room = len(p)
		}
		w.buf = append(w.buf, p[:room]...)
	}
	return len(p), nil
}

func (w *boundedWriter) String() string {
	s := string(w.buf)
	if w.total > len(w.buf) {
		s += "...[truncated]"
	}
	return s
}

// ExecuteCommandExecutor runs the workflow's shell steps: cleanup,
// TTS (Edge-TTS with silent-audio fallback), FFmpeg clip/concat/
// subtitle/thumbnail rendering, image/voice validation, QC frame
// extraction.
//
// Security posture (rule 8/22): this is deliberately NOT arbitrary
// command execution. `command` in node parameters must name a *logical*
// binary present in AllowedBinaries (populated from server config, e.g.
// {"ffmpeg": "/usr/bin/ffmpeg", "edge-tts": "/usr/local/bin/edge-tts",
// "python3": "/usr/bin/python3"}); MicroFlow resolves it to the real
// path itself rather than trusting a path from the workflow JSON. Args
// come from the workflow but are passed as an argv array (no shell
// interpolation), so there is no command-injection surface even though
// individual arguments may themselves be built from workflow
// expressions.
type ExecuteCommandExecutor struct {
	AllowedBinaries map[string]string
	ScratchRoot     string
	// Timeout bounds a single command's wall-clock run (FFmpeg renders
	// can legitimately take a while; default is generous but finite).
	Timeout time.Duration
}

func (e *ExecuteCommandExecutor) Execute(ctx context.Context, rc *engine.RunContext, node *model.Node, input model.NodeOutput) (model.NodeOutput, error) {
	timeout := e.Timeout
	if timeout == 0 {
		timeout = 5 * time.Minute
	}
	// Optional per-node override: parameters.timeoutSeconds (1..maxNodeTimeoutSeconds).
	// Without it nothing changes (5 min default). A step that legitimately waits on
	// slow free services (e.g. the image generator polling a public queue) can ask
	// for more time without raising the limit for every other command in the flow.
	if d, ok := nodeTimeoutOverride(node); ok {
		timeout = d
	}

	var out []model.Item
	for _, it := range flatten(input) {
		exprCtx := rc.ExprContext(it.JSON)

		// legacyArgs holds the args re-synthesized from the legacy
		// "command" string's remaining tokens (see below). It's a
		// plain local variable -- deliberately NOT written back onto
		// node.Parameters, which is shared engine.RunContext-wide
		// state on the *model.Node loaded for this workflow. Two
		// concurrent executions of the same workflow (e.g. two
		// webhook calls, or a webhook racing a schedule -- see the
		// Runner.WithConcurrencyLimit fix that now also bounds those)
		// hitting this same executeCommand node used to read and
		// write that shared map with no synchronization: an
		// unsynchronized concurrent map write in Go is not just "may
		// pick up the wrong args", it can crash the whole process
		// with "fatal error: concurrent map writes". Keeping this
		// per-call and per-item local removes that shared-state
		// surface entirely.
		var legacyArgs []string

		logical := node.ParamString("binary", "")
		if logical == "" {
			// fall back to first token of the legacy n8n "command" string
			cmdTmpl := node.ParamString("command", "")
			resolved, err := expr.Eval(cmdTmpl, exprCtx)
			if err != nil {
				return nil, err
			}
			fields := strings.Fields(resolved)
			if len(fields) == 0 {
				return nil, fmt.Errorf("executeCommand %q: empty command", node.Name)
			}
			logical = filepath.Base(fields[0])
			// re-synthesize args from the remainder for the legacy path
			legacyArgs = fields[1:]
		}

		path, ok := e.AllowedBinaries[logical]
		if !ok {
			return nil, fmt.Errorf("executeCommand %q: binary %q is not in the allowlist (security rule: no unrestricted command execution)", node.Name, logical)
		}

		var args []string
		if rawArgs, ok := node.Parameters["args"].([]any); ok {
			for _, a := range rawArgs {
				s, _ := a.(string)
				resolved, err := expr.Eval(s, exprCtx)
				if err != nil {
					return nil, err
				}
				args = append(args, resolved)
			}
		} else if legacyArgs != nil {
			args = legacyArgs
		}

		// Back off first if we're already over the RAM ceiling (rule 19):
		// existing runs finish, but a new FFmpeg/TTS process is delayed a
		// few hundred ms at a time (bounded, never dropped) to give GC a
		// chance before adding another process's RSS on top.
		rc.MemGuard.WaitIfThrottled(ctx)
		rc.HeavyWorkGate <- struct{}{} // bound concurrent FFmpeg/TTS processes (rule 20)
		cctx, cancel := context.WithTimeout(ctx, timeout)
		cmd := exec.CommandContext(cctx, path, args...)
		cmd.Dir = rc.ScratchDir
		// Child processes (Edge-TTS/FFmpeg/python3/...) get this run's merged
		// environment: host/Render < Global < this Service's own Environment.
		// Without this they only ever saw the host environment, so a key saved
		// in the dashboard never reached $VARIABLE / os.Getenv in a helper.
		var extraEnv []string
		if rc.CurrentOperationID != "" {
			// Also expose the same deterministic operation identity to helper
			// binaries without changing their argv. A helper can use it to make
			// its own output/idempotency decision.
			extraEnv = append(extraEnv, "MICROFLOW_OPERATION_ID="+rc.CurrentOperationID)
		}
		if rc.Execution != nil && rc.Execution.ID != "" {
			// Stable across a recovered run on another host: lets gh-render key its
			// checkpoint release and GitHub job registry to THIS execution.
			extraEnv = append(extraEnv, "MICROFLOW_EXECUTION_ID="+rc.Execution.ID)
		}
		cmd.Env = rc.ProcessEnv(extraEnv...)

		stdout := newBoundedWriter(maxCaptureBytes)
		stderr := newBoundedWriter(maxCaptureBytes)
		cmd.Stdout = stdout
		cmd.Stderr = stderr

		// Same as cmd.Run(), but the child is registered with this execution's
		// Auto Optimize context (nil-safe), so leftovers can be cleaned up.
		runErr := rc.Owned.Run(cmd)
		cancel()
		<-rc.HeavyWorkGate

		exitCode := 0
		if cmd.ProcessState != nil {
			exitCode = cmd.ProcessState.ExitCode()
		}

		result := map[string]any{
			"stdout":   truncate(stdout.String(), 8000), // bounded logs (rule 18: limited logs)
			"stderr":   truncate(stderr.String(), 8000),
			"exitCode": exitCode,
		}
		// Bug fix: the previous check was `cctx.Err() != nil`, but cancel()
		// is called unconditionally right after cmd.Run() returns above --
		// that call itself makes cctx.Err() non-nil (context.Canceled) even
		// on a completely ordinary failure (bad binary args, a missing
		// working directory, etc.), so EVERY command failure was being
		// misreported as "timed out after 5m0s" regardless of the real
		// cause. context.DeadlineExceeded is the one value that latches in
		// permanently once the timeout actually fires and is never
		// overwritten by our own subsequent cancel() call, so it's the
		// only reliable signal that this was a real timeout.
		if runErr != nil && cctx.Err() == context.DeadlineExceeded {
			return nil, fmt.Errorf("executeCommand %q: timed out after %s", node.Name, timeout)
		}
		// The execution itself was cancelled (Cancel / Run-All cancel /
		// shutdown) and that is what killed the child: exec's kill leaves
		// exitCode -1 with a non-nil runErr, which previously fell through
		// to the success path below. If this was the last node, the engine
		// never saw an error or a pending-queue check, so a cancelled run
		// was recorded as "success". Report it as an error so the engine's
		// existing ctx.Err() check marks the run cancelled.
		if runErr != nil && ctx.Err() != nil {
			return nil, fmt.Errorf("executeCommand %q: cancelled: %w", node.Name, ctx.Err())
		}
		if runErr != nil && exitCode == 0 {
			return nil, fmt.Errorf("executeCommand %q: %w", node.Name, runErr)
		}
		// n8n semantics: a command that exits with a non-zero status FAILS the
		// node. Until now it was reported as a success (only the exitCode
		// field of the result was set), so every `exit 1` guard in a workflow
		// (silent-voice / silent-video checks, "not all clips yet", missing
		// image ...) was a silent no-op: the run carried on and e.g. uploaded
		// a video with no voice. The failure goes through the normal path:
		// the node's retryOnFail/maxTries, then continueOnFail's error output
		// or a failed run. stdout is included because the workflow scripts
		// print their diagnostic markers there (VOICE_..., FINAL_AUDIO_...).
		if exitCode != 0 {
			msg := strings.TrimSpace(tailString(stdout.String(), 1500))
			if es := strings.TrimSpace(tailString(stderr.String(), 600)); es != "" {
				if msg != "" {
					msg += "\n--- stderr ---\n"
				}
				msg += es
			}
			return nil, fmt.Errorf("executeCommand %q: exited with code %d: %s", node.Name, exitCode, msg)
		}
		out = append(out, model.Item{JSON: result})
	}
	return model.NodeOutput{out}, nil
}

func truncate(s string, n int) string {
	if len(s) <= n {
		return s
	}
	return s[:n] + "...[truncated]"
}

// tailString returns the last n bytes of s (the end of a log is where the
// failure reason is), cut on a rune boundary.
func tailString(s string, n int) string {
	if len(s) <= n {
		return s
	}
	t := s[len(s)-n:]
	for len(t) > 0 && !utf8.RuneStart(t[0]) {
		t = t[1:]
	}
	return "..." + t
}

// maxNodeTimeoutSeconds caps parameters.timeoutSeconds so a typo can never leave
// a child process running for hours.
const maxNodeTimeoutSeconds = 21600 // a video-engine node waits for a whole GitHub run

// nodeTimeoutOverride reads parameters.timeoutSeconds (number or numeric string).
// Invalid, zero or negative values are ignored (the default timeout stays).
func nodeTimeoutOverride(node *model.Node) (time.Duration, bool) {
	v, ok := node.Parameters["timeoutSeconds"]
	if !ok {
		return 0, false
	}
	var sec float64
	switch x := v.(type) {
	case float64:
		sec = x
	case int:
		sec = float64(x)
	case int64:
		sec = float64(x)
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(x), 64)
		if err != nil {
			return 0, false
		}
		sec = f
	default:
		return 0, false
	}
	if sec < 1 {
		return 0, false
	}
	if sec > maxNodeTimeoutSeconds {
		sec = maxNodeTimeoutSeconds
	}
	return time.Duration(sec * float64(time.Second)), true
}
