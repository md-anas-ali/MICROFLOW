// MicroFlow server entrypoint.
//
// Verified in-sandbox (go build/vet/test/-race, gofmt, frontend smoketest --
// see STATUS.md). To run it:
//
//	go mod tidy   # only needed if go.sum is out of date for your toolchain
//	export DATABASE_URL="postgres://user:pass@host/db?sslmode=require"
//	export MICROFLOW_MASTER_KEY="$(go run ./cmd/server genkey)"
//	go run ./cmd/server
package main

import (
	"context"
	"crypto/rand"
	"embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"runtime/debug"
	"strings"
	"syscall"
	"time"
	_ "time/tzdata" // embed the IANA zoneinfo database in the binary so
	// time.LoadLocation (see schedulerLocation below) works even on a
	// minimal image with no OS-level tzdata package installed (e.g. this
	// repo's Alpine runtime stage, which only apk-adds ffmpeg/python3/etc,
	// not tzdata) -- a few hundred KB of extra binary size, no added
	// runtime heap, in exchange for never silently falling back to UTC
	// on a host that happens to lack /usr/share/zoneinfo.

	"microflow/internal/api"
	"microflow/internal/autoopt"
	"microflow/internal/engine"
	"microflow/internal/ghjobs"
	"microflow/internal/ha"
	"microflow/internal/httpx"
	"microflow/internal/localmodel"
	"microflow/internal/mcp"
	"microflow/internal/model"
	"microflow/internal/nodes"
	"microflow/internal/runall"
	"microflow/internal/runner"
	"microflow/internal/scheduler"
	"microflow/internal/standby"
	"microflow/internal/store"
	"microflow/internal/tenant"
	"microflow/internal/vault"
	"microflow/internal/webhook"
)

//go:embed all:static
var embeddedFrontend embed.FS // populated by `npm run build` output copied into backend/cmd/server/static -- see frontend/README

func main() {
	configureGoRuntimeForLowRAM()

	if len(os.Args) > 1 && os.Args[1] == "genkey" {
		k, err := vault.GenerateMasterKey()
		if err != nil {
			log.Fatal(err)
		}
		println(k)
		return
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	dbURL := requireEnv("DATABASE_URL")
	masterKey, err := vault.MasterKeyFromEnv()
	if err != nil {
		log.Fatal(err)
	}

	// Login page credentials come from MICROFLOW_LOGIN_USER /
	// MICROFLOW_LOGIN_PASSWORD (see auth.go). Both unset = login disabled;
	// exactly one set = refuse to start.
	gate, err := newAuthGateFromEnv()
	if err != nil {
		log.Fatal(err)
	}
	if !gate.enabled {
		log.Printf("warning: login is DISABLED (MICROFLOW_LOGIN_USER / MICROFLOW_LOGIN_PASSWORD not set) -- anyone who can reach this URL can use MicroFlow")
	}

	st, err := store.Open(ctx, dbURL)
	if err != nil {
		log.Fatalf("db connect: %v", err)
	}
	defer st.Close()

	// One server per database. Must come BEFORE the schema step and the
	// startup stale-execution sweep below: that sweep closes every
	// queued/running row it finds, which is only correct if no other server
	// is alive. A second copy started by mistake now stops here instead of
	// cancelling the first copy's live runs.
	var lock *store.InstanceLock
	var haMgr *ha.Manager
	var haLead *ha.Leadership
	if ha.EnabledFromEnv() {
		// Multi-host high availability (see HA.md). This process does NOT start
		// the workflow engine merely because it started: it registers itself in
		// the database, serves a tiny health responder, and waits (as a
		// standby, indefinitely) until it atomically wins the leadership lease.
		haMgr = ha.New(ha.ConfigFromEnv(), st, ha.Hooks{})
		sb := standby.StartWith(envOr("MICROFLOW_ADDR", ":8080"), haMgr.HTTPHandler)
		for {
			if err := st.ApplyHASchema(ctx); err == nil {
				break
			} else {
				log.Printf("ha: schema migration not possible yet (%v); retrying", err)
			}
			select {
			case <-ctx.Done():
				sb.Close()
				return
			case <-time.After(3 * time.Second):
			}
		}
		if err := haMgr.Start(ctx); err != nil {
			sb.Close()
			return
		}
		wait := time.Duration(envInt("MICROFLOW_INSTANCE_LOCK_WAIT_SECONDS", 60)) * time.Second
		for {
			lead, err := haMgr.WaitForLeadership(ctx)
			if err != nil { // shutdown while standing by
				sb.Close()
				return
			}
			lead.Run(ctx) // keep the lease alive while the old lock holder finishes
			if singleInstanceEnabled() {
				// Belt and braces: the previous leader may still be shutting
				// down and holding the legacy session lock. Wait for it (bounded);
				// if it does not let go, give the lease back and stay standby.
				l, lerr := st.AcquireInstanceLock(ctx, wait)
				if lerr != nil {
					lead.Release(context.Background())
					if ctx.Err() != nil {
						sb.Close()
						return
					}
					log.Printf("ha: won the lease but the legacy instance lock is still held (%v); returning to standby", lerr)
					select {
					case <-ctx.Done():
						sb.Close()
						return
					case <-time.After(15 * time.Second):
					}
					continue
				}
				lock = l
			}
			haLead = lead
			break
		}
		sb.Close() // free the port before the real server binds it
		if lock != nil {
			defer lock.Close()
			lock.Watch(ctx, 15*time.Second, func(err error) {
				log.Printf("another MicroFlow server took over this database (%v); shutting this one down", err)
				stop()
			})
		}
		go func() {
			select {
			case <-haLead.Lost():
				if ctx.Err() == nil {
					log.Printf("ha: leadership ended (%s); stopping the engine so another host can take over safely (the platform restarts this process as a standby)", haLead.Reason())
					stop()
				}
			case <-ctx.Done():
			}
		}()
		log.Printf("ha: this host (%s) is the ACTIVE leader, fencing token %d", haMgr.Config().HostID, haLead.Token)
	} else if singleInstanceEnabled() {
		// Legacy single-instance mode (MICROFLOW_HA=0): unchanged behaviour.
		// Bounded wait for a rolling deploy: the previous instance only
		// releases the lock once it has been stopped. Meanwhile a health-only
		// standby listener lets the platform see this instance as alive (so it
		// proceeds to stop the old one) without processing anything.
		wait := time.Duration(envInt("MICROFLOW_INSTANCE_LOCK_WAIT_SECONDS", 120)) * time.Second
		sb := standby.Start(envOr("MICROFLOW_ADDR", ":8080"))
		var lockErr error
		lock, lockErr = st.AcquireInstanceLock(ctx, wait)
		sb.Close() // free the port before the real server binds it
		if lockErr != nil {
			if ctx.Err() != nil {
				log.Printf("shutdown requested while waiting for the instance lock; exiting without touching the database")
				return
			}
			if errors.Is(lockErr, store.ErrAnotherInstance) {
				log.Fatalf("refusing to start: %v. Waited %s. Stop the other MicroFlow window/process first (it is NOT force-stopped); MICROFLOW_SINGLE_INSTANCE stays on.", lockErr, wait)
			}
			log.Fatalf("single-instance check failed: %v", lockErr)
		}
		defer lock.Close() // idempotent; also covers early returns
		lock.Watch(ctx, 15*time.Second, func(err error) {
			log.Printf("another MicroFlow server took over this database (%v); shutting this one down", err)
			stop()
		})
	}

	// This instance now owns the database. Any recovery lease still marked as
	// held belongs to a server that no longer exists (previous Render instance,
	// another host, a crash), so release them: interrupted runs are picked up
	// right away instead of after the lease would have expired.
	if lock != nil || haLead != nil {
		relCtx, relCancel := context.WithTimeout(context.Background(), 15*time.Second)
		if n, relErr := st.ReleaseAllExecutionCheckpointLeases(relCtx); relErr != nil {
			log.Printf("startup: could not release old recovery leases: %v", relErr)
		} else if n > 0 {
			log.Printf("startup: released %d recovery lease(s) held by a previous server; interrupted runs resume now", n)
		}
		relCancel()
	}

	schemaBytes, err := os.ReadFile("internal/store/schema.sql")
	if err == nil {
		if err := st.ApplySchema(ctx, string(schemaBytes)); err != nil {
			log.Fatalf("apply schema: %v", err)
		}
	} else {
		log.Printf("warning: could not read schema.sql locally (%v) -- apply internal/store/schema.sql manually if this is a fresh database", err)
	}

	// Execution history is intentionally short-lived: keep completed runs
	// for 12 hours, clean them once at startup, then repeat every 12 hours.
	// Running/queued executions are never deleted by this job. This keeps
	// Postgres history bounded without requiring a separate cron service.
	cleanupExecutionHistory := func() {
		cutoff := time.Now().Add(-12 * time.Hour)
		cleanupCtx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		defer cancel()
		deleted, cleanupErr := st.DeleteExecutionsBefore(cleanupCtx, cutoff)
		if cleanupErr != nil {
			log.Printf("execution history cleanup failed: %v", cleanupErr)
			return
		}
		if deleted > 0 {
			log.Printf("execution history cleanup: deleted %d execution(s) older than 12h", deleted)
		}
	}
	cleanupExecutionHistory()
	recoveryTTLHours := envInt("MICROFLOW_RECOVERY_TTL_HOURS", 168)
	if recoveryTTLHours < 24 {
		recoveryTTLHours = 24
	}
	if recoveryTTLHours > 24*30 {
		recoveryTTLHours = 24 * 30
	}
	cleanupRecoveryState := func() {
		cutoff := time.Now().Add(-time.Duration(recoveryTTLHours) * time.Hour)
		cleanupCtx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		defer cancel()
		deleted, cleanupErr := st.CleanupOrphanedExecutionCheckpoints(cleanupCtx, 20, cutoff)
		if cleanupErr != nil {
			log.Printf("recovery orphan cleanup failed: %v", cleanupErr)
			return
		}
		if deleted > 0 {
			log.Printf("recovery orphan cleanup: deleted %d checkpoint(s)", deleted)
		}
	}
	cleanupRecoveryState()
	// Rows still queued/running/waiting from a previous process can never be
	// continued by this one (the async Manager is in memory) unless they have a
	// recovery checkpoint -- those are left for the recovery loop. Close the rest
	// once, so the monitor shows no stale "running" runs and no dead Cancel buttons.
	{
		sweepCtx, sweepCancel := context.WithTimeout(context.Background(), 15*time.Second)
		if n, sweepErr := st.MarkInterruptedExecutions(sweepCtx); sweepErr != nil {
			log.Printf("startup stale-execution sweep failed: %v", sweepErr)
		} else if n > 0 {
			log.Printf("startup stale-execution sweep: closed %d interrupted execution(s)", n)
		}
		sweepCancel()
	}
	go func() {
		ticker := time.NewTicker(12 * time.Hour)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				cleanupExecutionHistory()
			}
		}
	}()
	go func() {
		ticker := time.NewTicker(30 * time.Minute)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				cleanupRecoveryState()
			}
		}
	}()

	baseVault, err := vault.New(st, masterKey)
	if err != nil {
		log.Fatal(err)
	}
	// accountVault stores the single central Google account credential
	// (shared AEAD/master key with baseVault, separate table -- see
	// internal/vault/central.go); st satisfies vault.AccountStore the
	// same way it already satisfies vault.Store.
	accountVault := baseVault.NewAccountVault(st)
	// envVault backs Global Environment / Service Environment: AEAD-encrypted
	// (same master key) app-level configuration that replaces setting every
	// common variable in the hosting dashboard, with precedence Service >
	// Global > process environment (see engine.RunContext.Env).
	envVault := baseVault.NewEnvVault(st)

	// creds is what every node executor actually calls: it tries a
	// per-node/per-workflow override first (OAuthResolver, unchanged
	// behavior/storage from before this feature), then falls back to
	// the central Google account (AccountResolver) so a single saved
	// account "just works" for every googleSheets/youTube/gmail node
	// across every workflow without per-node setup. Both legs
	// transparently refresh an expiring accessToken before handing it
	// to the node; plain API-key credentials (no refreshToken) pass
	// through unchanged.
	perNodeCreds := vault.NewOAuthResolver(baseVault)
	// Per-node overrides are keyed by workflow id, so they are already
	// isolated per Service. The legacy single central Google account is
	// deliberately NOT chained in here any more (it used to be, via
	// CentralFallbackResolver): that fallback had no notion of which
	// Service a workflow belongs to and would have handed one shared
	// account to every Service. Google nodes now get their account only
	// via googleAccounts below, which is Service-scoped and keeps the
	// legacy account as a fallback for the Default Service alone, so an
	// existing single-Service deployment behaves exactly as before.
	creds := perNodeCreds
	// googleAccounts backs the new n8n-style "Connect with Google" flow:
	// one connected account PER SERVICE (Gmail/YouTube/Sheets), each
	// independently connect/reconnect/disconnect-able, falling back to
	// the legacy single `creds` account above only for a service that
	// was never individually (re)connected -- see
	// vault.GoogleServiceAccounts's doc comment.
	googleAccounts := vault.NewGoogleServiceAccounts(accountVault)

	// fbAccount is the one global "Connect Facebook" login; socialPublish
	// nodes read Page tokens from it (only pageId is needed in the Environment).
	fbAccount := vault.NewFacebookAccount(accountVault)
	// fbAppFor builds the Meta app (FB_APP_ID/FB_APP_SECRET/HOST_URL) from the
	// merged Environment of a Service: Service > Global > host, per key.
	fbAppFor := func(rctx context.Context, serviceID, baseURL string) (*vault.FacebookApp, []string) {
		serviceEnv, globalEnv, err := envVault.ResolveAll(rctx, serviceID)
		if err != nil {
			serviceEnv, globalEnv = nil, nil
		}
		get := func(k string) string {
			if v := strings.TrimSpace(serviceEnv[k]); v != "" {
				return v
			}
			if v := strings.TrimSpace(globalEnv[k]); v != "" {
				return v
			}
			return os.Getenv(k)
		}
		return vault.FacebookOAuthAppFromEnv(get, baseURL)
	}
	// Automatic one-Page-per-Service assignment needs the Service list (oldest first).
	fbAccount.SetServiceLister(func(lctx context.Context) ([]string, error) {
		list, err := st.ListServices(lctx)
		if err != nil {
			return nil, err
		}
		ids := make([]string, 0, len(list))
		for _, sv := range list {
			ids = append(ids, sv.ID)
		}
		return ids, nil
	})
	// Once a day: renew the Facebook login's ~60 day clock and re-read the Page
	// list, so no one has to click Reconnect and new/deleted Pages are noticed.
	go func() {
		time.Sleep(2 * time.Minute)
		for {
			rctx, cancel := context.WithTimeout(context.Background(), time.Minute)
			if app, _ := fbAppFor(rctx, tenant.DefaultID, "https://unused.invalid"); app != nil {
				if err := fbAccount.Refresh(rctx, app); err != nil {
					log.Printf("facebook daily refresh: %v", err)
				}
			}
			cancel()
			time.Sleep(24 * time.Hour)
		}
	}()
	// Lets a run pick up a Page added after connecting (uses the default Service's Environment).
	fbAccount.SetRefresher(func(rctx context.Context) *vault.FacebookApp {
		app, _ := fbAppFor(rctx, tenant.DefaultID, "https://unused.invalid") // redirect is irrelevant for refreshes
		return app
	})

	scratchRoot := resolveScratchRoot(envOr("MICROFLOW_SCRATCH_DIR", "/tmp/microflow"))

	allowedBinaries := map[string]string{
		"ffmpeg":   envOr("MICROFLOW_FFMPEG_PATH", "/usr/bin/ffmpeg"),
		"edge-tts": envOr("MICROFLOW_EDGE_TTS_PATH", "/usr/local/bin/edge-tts"),
		"gh-render": envOr("MICROFLOW_GH_RENDER_PATH", "/usr/local/bin/gh-render"),
		"python3":  envOr("MICROFLOW_PYTHON_PATH", "/usr/bin/python3"),
		// Starts the Universal AI Video Engine on GitHub Actions (engine/remote/dispatch.py).
		"video-engine": envOr("MICROFLOW_VIDEO_ENGINE_PATH", "/usr/local/bin/video-engine"),
	}

	// Code nodes may read ALL environment variables via $env (no hardcoded
	// allow list): every variable name present in the process environment
	// at startup is allowed. Variables stored in the dashboard's Global /
	// Service Environment are already exposed automatically by
	// CodeExecutor.envAllowlist, so they need no entry here.
	codeEnvAllowlist := []string{}
	for _, kv := range os.Environ() {
		if i := strings.IndexByte(kv, '='); i > 0 {
			codeEnvAllowlist = append(codeEnvAllowlist, kv[:i])
		}
	}

	// MaxIdleConnsPerHost/MaxIdleConns kept small on purpose: this
	// process only ever runs one workflow with one heavy call in
	// flight at a time (MaxConcurrentHeavy below), so a large idle
	// keep-alive pool just holds buffers for connections that will
	// never be reused concurrently. IdleConnTimeout releases them
	// quickly instead of holding sockets/buffers open between the
	// workflow's ~85s of paced Wait/cooldown gaps.
	nodeHTTPClient := &http.Client{
		Timeout: 60 * time.Second,
		Transport: &http.Transport{
			MaxIdleConns:        4,
			MaxIdleConnsPerHost: 2,
			IdleConnTimeout:     20 * time.Second,
			// DialContext enforces the actual SSRF boundary
			// (resolve-once-then-dial-that-IP) for every
			// httpRequest node call -- see
			// nodes.SafeDialContext's doc comment for why this,
			// not a second hostname check in guardSSRF, is where
			// hostname-based private-address blocking has to
			// live to avoid a DNS-rebinding gap.
			DialContext: nodes.SafeDialContext,
		},
	}

	// Optional local Qwen3 1.7B (Settings -> Model). Lives on THIS machine only
	// (refused on Render); AI requests try it first when enabled+running and
	// otherwise use the existing free providers untouched.
	localModel := localmodel.New(os.Getenv("MICROFLOW_LOCAL_MODEL_DIR"), log.Printf)
	go localModel.Resume()

	registry := nodes.DefaultRegistry(nodes.Deps{
		LocalModel:      localModel,
		HTTPClient:      nodeHTTPClient,
		AllowedBinaries: allowedBinaries,
		EnvAllowlist:    codeEnvAllowlist,
		ScratchRoot:     scratchRoot,
		// CredentialResolver: per-node/per-workflow override only (an
		// explicit credential saved for one specific node) -- Google
		// executors fall back to GoogleAccounts, not this resolver's own
		// central fallback, so each service's connected account can be
		// chosen independently. See internal/nodes/google.go.
		CredentialResolver: perNodeCreds,
		GoogleAccounts:     googleAccounts,
		Facebook:           fbAccount,
	})
	eng := engine.New(registry)

	// MaxConcurrentHeavy bounds how many FFmpeg/TTS/HTTP calls this run
	// can have in flight at once (engine.go). Defaults to 1 (down from
	// the 512MB-target default of 2): on a ~170MB total budget there is
	// no headroom for two concurrent FFmpeg/python3 child processes
	// alongside the Go heap, so heavy work is fully serialized unless an
	// operator explicitly opts back into 2+ via
	// MICROFLOW_MAX_CONCURRENT_HEAVY.
	eng.MaxConcurrentHeavy = envInt("MICROFLOW_MAX_CONCURRENT_HEAVY", 1)
	// Step limit PER EXECUTION (each Service run counts from 0). Raised from
	// 5000: a long workflow that loops over many scenes with Wait nodes can
	// legitimately need more. MICROFLOW_MAX_STEPS overrides.
	eng.MaxSteps = envInt("MICROFLOW_MAX_STEPS", 15000)
	// Nodes that are safe to repeat get a few automatic attempts on transient
	// errors even when the workflow has no "Retry On Fail" set for them, so one
	// network blip / 429 / 5xx no longer ends a long run. 1 turns it off.
	eng.DefaultNodeTries = envInt("MICROFLOW_DEFAULT_NODE_TRIES", 3)
	eng.DefaultRetryTypes = map[model.NodeType]bool{model.TypeHTTPRequest: true, model.TypeExecuteCommand: true}
	// Optional loop detection, OFF by default (0): a node that receives the
	// identical input more than this many times aborts the run, naming the
	// node. Progress in this engine can live in workflow static data rather
	// than in a node's input (see SplitInBatches), so enable it only with a
	// value well above the longest legitimate loop -- see loopGuard.
	eng.LoopRepeatLimit = envInt("MICROFLOW_LOOP_REPEAT_LIMIT", 0)

	// RAM guard: soft ceiling well under the total container budget,
	// leaving room for the Go runtime/OS/FFmpeg+python3+edge-tts child
	// processes, which are separate OS processes and are NOT part of
	// this Go heap (rule 17/19). Default lowered again, 90MB -> 40MB:
	// LOWRAM.md's own measurement put this exact workflow's Go-side
	// live heap at ~17-18MB peak, so 40MB is already ~2x that measured
	// number, not a bare-bones cutoff picked without evidence. FFmpeg's
	// own measured peak (~81-97MB) is the actual dominant cost and it
	// lives outside this Go heap entirely, so shrinking this ceiling
	// further doesn't touch that number -- it only tightens the margin
	// on the piece that was already small. Tune via
	// MICROFLOW_HEAP_CEILING_MB once you've measured real usage on your
	// machine (rule 21: don't claim numbers without measurement) --
	// this is a starting point, not a guarantee, since FFmpeg/python3
	// RSS depends on the workflow's actual resolution/bitrate/scripts.
	memGuard := engine.NewMemGuard(uint64(envInt("MICROFLOW_HEAP_CEILING_MB", 40)) * 1024 * 1024)
	stopGuard := make(chan struct{})
	go memGuard.Start(stopGuard)
	defer close(stopGuard)

	// See engine.RunContext.NodeRunCap's doc comment / LOWRAM.md: this is
	// the single largest measured live-memory reduction available for a
	// large-graph workflow like this one, and it's a real memory freed
	// on every node run past the cap, not just a GC-pacing knob. Default
	// lowered hard from the engine's own 500 to 12 -- this deployment
	// only ever runs one always-on workflow with no need to keep a long
	// in-memory step-by-step history; the terminal status/error and the
	// last few steps (what actually matters for diagnosing a failure)
	// are still always kept.
	// MICROFLOW_EXECUTION_TIMEOUT_MINUTES bounds one full workflow run
	// (rule 22: nothing unbounded). Default raised from the package's
	// old 30-minute default to 180: a large real workflow (AI script
	// generation with retries, TTS, FFmpeg rendering across 100+
	// nodes) can legitimately run well past 30 minutes end to end, and
	// 30 minutes was observed cutting off healthy runs. Note this
	// clock only starts once a run actually acquires a worker slot
	// (see internal/runner.RunFromNode / Manager.runJob) -- time spent
	// queued behind another run under MICROFLOW_MAX_CONCURRENT_EXECUTIONS
	// no longer counts against it.
	// Auto Optimize (internal/autoopt): additive per-Service resource cleanup +
	// stabilisation layer. MICROFLOW_AUTO_OPTIMIZE=0 switches it off and restores
	// the previous behaviour exactly.
	aoCfg := autoopt.ConfigFromEnv()
	aoCfg.TempRoots = []string{scratchRoot, os.TempDir()}
	autoOpt := autoopt.New(aoCfg)

	run := runner.New(st, st, eng, st, creds, scratchRoot).
		WithAutoOptimize(autoOpt).
		WithRecovery(st).
		WithMemGuard(memGuard).
		WithNodeRunCap(envInt("MICROFLOW_NODE_RUN_CAP", 12)).
		WithEnv(envVault).
		WithTimeout(time.Duration(envInt("MICROFLOW_EXECUTION_TIMEOUT_MINUTES", 300)) * time.Minute)

	// Startup: drop scratch dirs orphaned by a previous process and remember
	// what already lives in the OS temp dir (never deleted later).
	run.InitTempBaseline()

	// Global Scheduler: the ONLY thing that starts scheduled executions, and
	// the one sequential queue (max concurrency 1) every run path goes
	// through -- due Schedule Triggers, manual Run, webhooks, Run Service /
	// Run All steps and crash recovery. A Schedule Trigger node never starts
	// a run on its own; it only tells this scheduler when its workflow is due.
	sch := scheduler.New(func(ctx context.Context, workflowID, nodeName string) {
		seed := model.NodeOutput{{{JSON: map[string]any{"triggeredAt": time.Now().Format(time.RFC3339)}}}}
		// Scheduler jobs are server-owned work, not HTTP-request work. Do not
		// cancel an already-running scheduled execution merely because the
		// scheduler loop's shutdown context was cancelled; its durable
		// checkpoint must survive a graceful process exit for automatic restart
		// recovery. The process itself is still allowed to exit normally.
		runCtx := context.WithoutCancel(ctx)
		ex, runErr := run.RunFromNode(runCtx, workflowID, nodeName, "schedule", seed)
		if runErr != nil {
			log.Printf("schedule run %s/%s failed: %v", workflowID, nodeName, runErr)
			return
		}
		log.Printf("schedule run %s/%s finished: %s (execution %s)", workflowID, nodeName, ex.Status, ex.ID)
	})
	sch.SetLocation(schedulerLocation())
	// HA fencing: a host that is not (or no longer) the verified leader must
	// not start any run, whatever triggered it (schedule, manual, webhook,
	// Run All, recovery). Fails closed.
	haGuard := func(gctx context.Context) error {
		if haLead == nil {
			return nil
		}
		return haLead.Verify(gctx)
	}
	// Settling gap after every finished workflow, before the next queued
	// Service starts. SERVICE_COOLDOWN_SECONDS=0 disables it.
	// Default is 10s as before; with Auto Optimize on it is the 60-second
	// stabilisation window. An explicit SERVICE_COOLDOWN_SECONDS always wins.
	defaultCooldown := 10
	if autoOpt.Enabled() {
		defaultCooldown = 60
	}
	serviceCooldown := time.Duration(envInt("SERVICE_COOLDOWN_SECONDS", defaultCooldown)) * time.Second
	sch.SetCooldown(serviceCooldown)
	// With Auto Optimize on and no explicit SERVICE_COOLDOWN_SECONDS, every
	// Service gap is a random 60-120 s (1-2 minutes), chosen separately for
	// each Service. SERVICE_COOLDOWN_MAX_SECONDS overrides the upper bound.
	cooldownMaxDefault := int(serviceCooldown.Seconds())
	if _, explicit := os.LookupEnv("SERVICE_COOLDOWN_SECONDS"); !explicit && autoOpt.Enabled() {
		cooldownMaxDefault = 120
	}
	sch.SetCooldownRange(serviceCooldown, time.Duration(envInt("SERVICE_COOLDOWN_MAX_SECONDS", cooldownMaxDefault))*time.Second)

	// The existing between-run cleanup actions, defined ONCE and reused by both
	// the legacy hook (Auto Optimize off) and the Auto Optimize steps below.
	cleanScratch := func(ctx context.Context) error {
		run.WaitScratchCleanup(ctx)
		run.CleanupLeftovers()
		return nil
	}
	closeIdleHTTP := func(ctx context.Context) error {
		nodeHTTPClient.CloseIdleConnections() // idle keep-alive only; active requests are untouched
		http.DefaultClient.CloseIdleConnections()
		return nil
	}
	// freshStart is the "start every Service from a clean slate" reset. It runs
	// BEFORE each Service starts and again AFTER it ends (see below). It drops
	// everything MacroFlow itself remembers between Services: cached API
	// responses, idle network connections, Go heap garbage (returned to the OS)
	// and MemGuard's throttle/back-off state. Nothing in the database
	// (Services, Workflows, Environment, Credentials, static data, schedules)
	// is touched, and it does nothing while any execution is live.
	// MICROFLOW_FRESH_START=0 turns it off (only the plain memory release stays).
	freshStart := func(when string) {
		if os.Getenv("MICROFLOW_FRESH_START") == "0" {
			debug.FreeOSMemory()
			return
		}
		if n := run.LiveExecutionCount(); n > 0 {
			log.Printf("[FreshStart] skipped (%s): %d execution(s) still live", when, n)
			return
		}
		began := time.Now()
		var before, after runtime.MemStats
		runtime.ReadMemStats(&before)
		if ex, ok := registry[model.TypeHTTPRequest].(*nodes.HTTPRequestExecutor); ok {
			ex.ResetCaches()
		}
		nodeHTTPClient.CloseIdleConnections()
		http.DefaultClient.CloseIdleConnections()
		debug.FreeOSMemory() // forces a full GC, then hands freed memory back to the OS
		memGuard.Reset()
		runtime.ReadMemStats(&after)
		log.Printf("[FreshStart] %s: caches cleared, connections reset, heap %d MB -> %d MB (%s)",
			when, before.HeapAlloc>>20, after.HeapAlloc>>20, time.Since(began).Round(time.Millisecond))
	}
	freeMemory := func(ctx context.Context) error {
		freshStart("after-service")
		return nil
	}

	if autoOpt.Enabled() {
		// Runs after EVERY workflow (success, error, cancelled or panic), before
		// the cooldown. Per-execution resources were already released by the
		// runner's deferred teardown; this runs the global steps in phase order,
		// then verifies. Each step is time-boxed and failures only log warnings.
		autoOpt.AddStepWithTimeout(autoopt.PhaseReleaseHTTP, "idle-http-connections", 0, closeIdleHTTP)
		autoOpt.AddStepWithTimeout(autoopt.PhaseTempResources, "scratch-and-leftovers", 25*time.Second, cleanScratch)
		autoOpt.AddStepWithTimeout(autoopt.PhaseRuntimeCleanup, "free-os-memory", 0, freeMemory)
		autoOpt.AddVerifier("scratch-dir-clean", func() error {
			entries, err := os.ReadDir(scratchRoot)
			if err != nil {
				if os.IsNotExist(err) {
					return nil
				}
				return err
			}
			if run.LiveExecutionCount() == 0 && len(entries) > 0 {
				return fmt.Errorf("%d leftover scratch entr(y/ies) remain", len(entries))
			}
			return nil
		})
		autoOpt.AddVerifier("no-live-executions", func() error {
			if n := run.LiveExecutionCount(); n > 0 {
				return fmt.Errorf("%d execution(s) still marked live after the Service ended", n)
			}
			return nil
		})
		autoOpt.AddHealthCheck("no-live-executions", func() error {
			if n := run.LiveExecutionCount(); n > 0 {
				return fmt.Errorf("%d execution(s) still marked live before the next Service", n)
			}
			return nil
		})
		sch.SetCleanup(autoOpt.PostService)
		sch.SetHooks(scheduler.Hooks{
			CooldownStart: func(remaining time.Duration) {
				autoOpt.Logf("Starting cooldown (%ds for this Service gap)", int(remaining.Round(time.Second).Seconds()))
			},
			CooldownEnd: func(interrupted bool) {
				if interrupted {
					autoOpt.Logf("Cooldown interrupted by shutdown")
					return
				}
				autoOpt.Logf("Cooldown completed")
			},
			PreStart: func(ctx context.Context) {
				freshStart("before-service")
				autoOpt.PreServiceCheck(ctx)
			},
			Guard: haGuard,
		})
		log.Printf("[AutoOptimize] enabled: per-Service resource cleanup + %s stabilisation window (best-effort; no RAM/CPU reset is guaranteed)", serviceCooldown)
	} else {
		// Previous behaviour, unchanged: runs after EVERY workflow (success,
		// error, cancelled or panic) and before the cooldown.
		sch.SetCleanup(func(ctx context.Context) {
			_ = cleanScratch(ctx)
			_ = closeIdleHTTP(ctx)
			_ = freeMemory(ctx)
		})
		sch.SetHooks(scheduler.Hooks{PreStart: func(ctx context.Context) { freshStart("before-service") }, Guard: haGuard})
	}
	log.Printf("global scheduler: sequential queue, max concurrency 1, service cooldown %s", serviceCooldown)

	// Async execution (spec sections M/N): bounded worker pool on top
	// of the same Runner -- MaxConcurrentExecutions caps simultaneous
	// full workflow runs (independent of, and in addition to,
	// Engine.MaxConcurrentHeavy's per-run FFmpeg/TTS/HTTP cap);
	// MaxQueuedExecutions bounds accepted-but-not-yet-finished runs
	// before POST .../execute starts replying 429 instead of queuing
	// unboundedly (rule 19). Defaults are deliberately conservative --
	// this workflow's heavy nodes (FFmpeg/TTS/image) are memory-hungry
	// per run, so "bounded worker pool" here means small numbers, not a
	// typical web-request worker count. Lowered 5 -> 2: this deployment
	// runs one always-on scheduled workflow, so there is little value
	// in holding more than a couple of extra trigger requests (each
	// holding its own seed-input JSON in memory) while a run that can
	// take up to MICROFLOW_EXECUTION_TIMEOUT_MINUTES is in flight --
	// past that, 429 and let the trigger's own retry/schedule handle it
	// rather than accumulating queued memory.
	// Service-level concurrency is always 1: a larger
	// MICROFLOW_MAX_CONCURRENT_EXECUTIONS is ignored (NewManager enforces it too).
	if n := envInt("MICROFLOW_MAX_CONCURRENT_EXECUTIONS", 1); n > 1 {
		log.Printf("MICROFLOW_MAX_CONCURRENT_EXECUTIONS=%d ignored: only one Service/workflow may run at a time", n)
	}
	execManager := runner.NewManager(run,
		1,
		envInt("MICROFLOW_MAX_QUEUED_EXECUTIONS", 2),
	).WithDispatcher(sch)
	execManager.StartRecoveryLoop(ctx)

	// Run Service / Run All Services: durable, strictly sequential sweeps
	// through the same Runner. Resume picks up a sweep interrupted by a
	// restart from its last persisted step (no duplicate re-runs).
	runAllManager := runall.NewManager(st, queuedRunner{sch: sch, run: run})
	runAllManager.Resume(ctx)

	// Periodic cleanup of "Running" rows that nothing is running any more
	// (the startup sweep only covers rows left by a previous process). Only
	// safe because of the single-instance lock above, so it is skipped when
	// that guard is turned off.
	if singleInstanceEnabled() {
		reapEvery := time.Duration(envInt("MICROFLOW_STALE_REAP_INTERVAL_SECONDS", 300)) * time.Second
		if reapEvery < 30*time.Second {
			reapEvery = 30 * time.Second
		}
		reapGrace := time.Duration(envInt("MICROFLOW_STALE_EXEC_GRACE_SECONDS", 180)) * time.Second
		if reapGrace < 60*time.Second {
			reapGrace = 60 * time.Second
		}
		runner.StartStaleReaper(ctx, st,
			func(id string) bool {
				if run.IsExecutionLive(id) {
					return true
				}
				_, queued := execManager.Get(id)
				return queued
			},
			func(rctx context.Context) {
				if runAllManager.IsActive() {
					return
				}
				n, err := st.FailStaleRunAllJobs(rctx, time.Now().Add(-10*time.Minute))
				if err != nil {
					log.Printf("reaper: stale Run-All check failed: %v", err)
				} else if n > 0 {
					log.Printf("reaper: closed %d stale Run-All sweep(s)", n)
				}
			},
			reapEvery, reapGrace)
	}

	// Run All Services Schedule: the ONE global scheduler above also
	// drives this -- when a due Run All Services schedule fires, it
	// calls runAllManager.StartAll directly (the exact same path the
	// "Run All Services" button uses), no separate runner/queue.
	sch.SetRunAllRunner(func(ctx context.Context, stopOnFailure bool) error {
		jobID, err := runAllManager.StartAll(ctx, stopOnFailure)
		if err != nil {
			if errors.Is(err, runall.ErrAlreadyActive) {
				// Not a real problem: a sweep (manual, or from another
				// schedule) is already in flight -- this tick simply has
				// nothing to do (and not counted toward Repeat).
				return scheduler.ErrRunAllSkipped
			}
			return err
		}
		log.Printf("run-all schedule: started sweep %s", jobID)
		return nil
	})

	// Persist each Run All schedule fire so "Repeat N times" survives a
	// restart (the store also disables the schedule once N is reached).
	sch.SetRunAllFiredHook(func(id string) {
		if err := st.RecordRunAllScheduleFire(context.Background(), id); err != nil {
			log.Printf("run-all schedule %s: could not record run: %v", id, err)
		}
	})

	// st also satisfies api.CredentialStore (ListCredentials); baseVault
	// (not the OAuthResolver) is passed so per-node credential writes go
	// through the same Put path cmd/setcred uses -- no token refresh
	// needed just to save a credential. accountVault is the central
	// Google account store backing /api/credentials/google. st also
	// satisfies api.ExecutionLoader (GetExecution) -- the durable
	// fallback for GET /api/executions/{id} once execManager evicts a
	// finished execution from memory.
	apiServer := api.New(st, run, st, baseVault, accountVault).WithLocalModel(localModel).WithAsync(execManager, st).WithTenancy(st, envVault, runAllManager).WithReauth(gate.verifyPassword).
		WithRunAllSchedules(st, func(rows []store.RunAllScheduleRow) {
			sch.ReplaceRunAll(runAllSchedulesToScheduler(rows))
			log.Printf("run-all schedule sync: %d schedule(s) registered", len(rows))
		}).
		WithScheduleNextRuns(sch.Location(), sch.NextRuns)

	// "Connect with Google" (n8n-style OAuth Authorization Code flow) is
	// always available and fully automatic: GOOGLE_OAUTH_CLIENT_ID /
	// GOOGLE_OAUTH_CLIENT_SECRET / GOOGLE_OAUTH_REDIRECT_URL are resolved
	// on every request, each key independently, from the merged
	// Environment of the Service involved -- Service Environment first,
	// then Global Environment, then the host/Render environment (the same
	// precedence every node uses). So the three values may be split across
	// those places in any combination, and adding or changing one takes
	// effect immediately with no restart. The legacy manual
	// clientId/clientSecret/refreshToken paste (cmd/setcred or the central
	// credentials endpoint) still works as before.
	oauthEnvKeys := []string{"GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REDIRECT_URL"}
	apiServer.EnableGoogleOAuthResolver(func(rctx context.Context, serviceID string) (*vault.GoogleOAuthApp, error) {
		serviceEnv, globalEnv, err := envVault.ResolveAll(rctx, serviceID)
		if err != nil {
			// Never fail the connect flow just because the dashboard
			// Environment could not be read: fall back to the host env.
			log.Printf("warning: could not read Environment for google oauth (service=%q): %v", serviceID, err)
			serviceEnv, globalEnv = nil, nil
		}
		// Per key: first non-empty of Service > Global > host.
		get := func(k string) string {
			if v := strings.TrimSpace(serviceEnv[k]); v != "" {
				return v
			}
			if v := strings.TrimSpace(globalEnv[k]); v != "" {
				return v
			}
			return os.Getenv(k)
		}
		if app, ok := vault.GoogleOAuthAppFromEnv(get); ok {
			return app, nil
		}
		var missing []string
		for _, k := range oauthEnvKeys {
			if strings.TrimSpace(get(k)) == "" {
				if k == "GOOGLE_OAUTH_REDIRECT_URL" {
					k += " (or " + vault.HostURLEnvKey + ")"
				}
				missing = append(missing, k)
			}
		}
		return nil, fmt.Errorf("google oauth is not configured -- missing %s (set in Service Environment, Global Environment, or host environment)", strings.Join(missing, ", "))
	}, googleAccounts)

	apiServer.EnableFacebookOAuthResolver(func(rctx context.Context, serviceID, baseURL string) (*vault.FacebookApp, error) {
		app, missing := fbAppFor(rctx, serviceID, baseURL)
		if app == nil {
			return nil, fmt.Errorf("Facebook login is not set up -- missing %s (set in Global Environment)", strings.Join(missing, ", "))
		}
		return app, nil
	}, fbAccount)

	whServer := webhook.NewServer()
	webhookToken := envOr("MICROFLOW_WEBHOOK_TOKEN", "")

	mux := http.NewServeMux()
	mux.Handle("/api/", apiServer.Handler())
	if sub, err := fs.Sub(embeddedFrontend, "static"); err == nil {
		mux.Handle("/", http.FileServer(http.FS(sub)))
	}

	// --- Startup registration pass: scan every saved workflow for
	// Schedule Trigger and Webhook Trigger nodes and wire them to the
	// shared runner. This closes the two integration points that were
	// previously left as logging-only TODOs.
	workflows, err := st.ListWorkflows(ctx)
	if err != nil {
		log.Printf("warning: could not list workflows at startup (%v) -- schedules/webhooks won't be registered until the next restart after this is fixed", err)
		workflows = nil
	}

	// registerTriggers (re)builds every trigger registration from persisted
	// state: each workflow's Schedule Trigger nodes + the Run All Services
	// schedules go into the ONE scheduler (sch.Load), and each Webhook
	// Trigger node gets its route. Used at startup and again after a
	// database Import, so both paths register triggers identically.
	registerTriggers := func(workflows []*model.Workflow, runAllRows []store.RunAllScheduleRow) {
		whServer.Reset()
		var schedules []scheduler.Schedule
		for _, wf := range workflows {
			for name, n := range wf.Nodes {
				switch n.Type {
				case model.TypeScheduleTrigger:
					schedules = append(schedules, schedulesFromNode(wf.ID, name, n, wf.Active)...)
				case model.TypeWebhookTrigger:
					registerWebhookRoute(whServer, webhookToken, run, sch, wf.ID, name, n)
				}
			}
		}
		log.Printf("startup: registered %d schedule(s) across %d workflow(s)", len(schedules), len(workflows))
		schedules = append(schedules, runAllSchedulesToScheduler(runAllRows)...)
		log.Printf("startup: registered %d Run All Services schedule(s)", len(runAllRows))
		sch.Load(schedules)
	}

	runAllScheduleRows, err := st.ListRunAllSchedules(ctx)
	if err != nil {
		log.Printf("warning: could not list run-all schedules at startup (%v) -- they won't be registered until the next restart after this is fixed", err)
		runAllScheduleRows = nil
	}
	registerTriggers(workflows, runAllScheduleRows)
	go sch.Start(ctx)

	// Database Import (POST /api/database/import): after the transaction
	// commits, re-read the restored workflows + Run All schedules and
	// re-register every trigger, exactly as startup does -- no restart.
	apiServer.WithDatabaseBackup(st, func(rctx context.Context) error {
		wfs, err := st.ListWorkflows(rctx)
		if err != nil {
			return err
		}
		rows, err := st.ListRunAllSchedules(rctx)
		if err != nil {
			return err
		}
		registerTriggers(wfs, rows)
		return nil
	})

	// After every save/import/delete, re-register that workflow's Schedule
	// Trigger nodes from the just-persisted definition (same
	// schedulesFromNode the startup pass uses, so Enabled == wf.Active &&
	// !node.Disabled either way). wf == nil means the workflow was deleted.
	apiServer.WithScheduleSync(func(workflowID string, wf *model.Workflow) {
		var updated []scheduler.Schedule
		if wf != nil {
			for name, n := range wf.Nodes {
				if n != nil && n.Type == model.TypeScheduleTrigger {
					updated = append(updated, schedulesFromNode(workflowID, name, n, wf.Active)...)
				}
			}
		}
		sch.ReplaceWorkflow(workflowID, updated)
		log.Printf("schedule sync: workflow %s now has %d schedule(s) registered", workflowID, len(updated))
	})

	mux.Handle("/webhook/", whServer.Handler())

	// High availability: probes, status, idle detection and the loopback API
	// the gh-render helper uses to consult the persistent GitHub job registry.
	if haMgr != nil {
		haMgr.SetIdle(func() bool { return run.LiveExecutionCount() == 0 })
		mux.Handle("/livez", haMgr.HTTPHandler(nil))
		mux.Handle("/readyz", haMgr.HTTPHandler(nil))
		mux.HandleFunc("/api/ha/status", func(w http.ResponseWriter, r *http.Request) {
			hosts, _ := haMgr.HostsSnapshot(r)
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]any{"status": haMgr.Status(), "hosts": hosts})
		})
	}
	{
		var tokBytes [24]byte
		_, _ = rand.Read(tokBytes[:])
		internalTok := hex.EncodeToString(tokBytes[:])
		// Inherited by child processes (gh-render); never written to disk or logs.
		_ = os.Setenv("MICROFLOW_INTERNAL_TOKEN", internalTok)
		_, port, _ := net.SplitHostPort(envOr("MICROFLOW_ADDR", ":8080"))
		_ = os.Setenv("MICROFLOW_INTERNAL_URL", "http://127.0.0.1:"+port)
		hostID := "local"
		var fence func() ghjobs.Fence
		if haMgr != nil {
			hostID = haMgr.Config().HostID
			_ = os.Setenv("MICROFLOW_HOST_ID", hostID)
			fence = func() ghjobs.Fence {
				if haLead == nil {
					return nil
				}
				return leaderFence{haLead}
			}
		}
		mux.Handle("/internal/gh/", ghjobs.New(st, hostID, internalTok, fence, envInt("MICROFLOW_GH_MAX_ATTEMPTS", 5)).Handler())
	}

	// MCP server (Model Context Protocol) for AI clients. Registered ONLY when
	// MICROFLOW_MCP_TOKEN is set; it calls the API handler above in-process and
	// authenticates with that bearer token (not the browser login cookie).
	mcpCfg, mcpErr := mcp.ConfigFromEnv()
	if mcpErr != nil {
		log.Fatal(mcpErr)
	}
	if mcpCfg.Enabled() {
		mcpHandler := mcp.NewHandler(apiServer.Handler(), mcpCfg)
		mux.Handle("/mcp", mcpHandler)
		mux.Handle("/mcp/", mcpHandler) // token-in-URL form: /mcp/<token>
		log.Printf("MCP endpoint enabled at /mcp (read-only=%v)", mcpCfg.ReadOnly)
	}

	addr := envOr("MICROFLOW_ADDR", ":8080")
	srv := &http.Server{Addr: addr, Handler: httpx.Gzip(gate.Wrap(mux)), ReadHeaderTimeout: 30 * time.Second, ReadTimeout: 15 * time.Minute, WriteTimeout: 35 * time.Minute}

	go func() {
		log.Printf("MicroFlow listening on %s", addr)
		if haMgr != nil {
			haMgr.SetEngineReady(true)
		}
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatal(err)
		}
	}()

	<-ctx.Done()
	localModel.Shutdown() // stop the local model process so no llama-server is left behind
	shutdownManagerCtx, cancelManager := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancelManager()
	if err := execManager.Shutdown(shutdownManagerCtx); err != nil {
		log.Printf("execution manager shutdown: %v", err)
	}
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	_ = srv.Shutdown(shutdownCtx)
	// Everything that processes executions has stopped: only now hand the
	// database over to the next instance (explicit unlock on the lock's own
	// session; the deferred Close is then a no-op).
	lock.Close()
	if haLead != nil {
		// Give the lease back so another host takes over immediately instead of
		// waiting for it to expire (rolling deploys, graceful stop).
		haLead.Release(context.Background())
	}
}

// leaderFence adapts ha.Leadership to ghjobs.Fence.
type leaderFence struct{ l *ha.Leadership }

func (f leaderFence) Token() int64                     { return f.l.Token }
func (f leaderFence) Verify(ctx context.Context) error { return f.l.Verify(ctx) }

// schedulerLocation reads MICROFLOW_SCHEDULER_TIMEZONE (an IANA zone name,
// e.g. "Asia/Dhaka") and resolves it via time/tzdata's embedded database, so
// a Schedule Trigger's cron expression is read as that zone's wall-clock
// time (matching what a person typing "0 19 * * *" actually means) rather
// than the server host's zone, which is UTC on most container platforms
// (this repo's own Alpine runtime image included) regardless of where the
// workflow's audience or owner is. Unset or invalid falls back to UTC --
// the scheduler's behavior before this existed -- with a log line so a typo
// doesn't silently mis-schedule every run.
func schedulerLocation() *time.Location {
	name := strings.TrimSpace(os.Getenv("MICROFLOW_SCHEDULER_TIMEZONE"))
	if name == "" {
		return time.UTC
	}
	loc, err := time.LoadLocation(name)
	if err != nil {
		log.Printf("warning: MICROFLOW_SCHEDULER_TIMEZONE=%q is not a valid IANA zone name (%v) -- Schedule Trigger cron expressions will be evaluated in UTC instead", name, err)
		return time.UTC
	}
	log.Printf("startup: Schedule Trigger cron expressions will be evaluated in %s", name)
	return loc
}

// schedulesFromNode reads a Schedule Trigger node's n8n-shaped parameters
// (rule interval config under parameters.rule.interval[], each item
// either {field:"cronExpression", expression:"..."} or
// {field:"seconds"/"minutes"/"hours", secondsInterval/...}) and produces
// one scheduler.Schedule per recognised rule -- a node with several
// rules (e.g. a weekday cron plus a separate Friday cron) fires for all
// of them, not just the first. Falls back to a direct "cronExpression"/
// "intervalSeconds" param for simplicity if the workflow used a flatter
// shape. The first schedule keeps the plain "workflow/node" ID; further
// rules get a "#N" suffix so each has its own last-run bookkeeping.
// wfActive mirrors n8n's own semantics: a Schedule Trigger only actually
// fires when its *workflow* is switched Active, regardless of the node's
// own Enabled flag -- both must be true, matching the "Active" toggle in
// the editor toolbar (see cmd/server/static/app.js's #wfActive checkbox).
func schedulesFromNode(workflowID, nodeName string, n *model.Node, wfActive bool) []scheduler.Schedule {
	baseID := workflowID + "/" + nodeName
	var out []scheduler.Schedule
	add := func(sc scheduler.Schedule) {
		sc.WorkflowID = workflowID
		sc.NodeName = nodeName
		// Workflow-level auto trigger is disabled: only Global (Run All) schedules
		// and Manual Run start executions. Node config is kept untouched.
		_ = wfActive
		sc.Enabled = false
		sc.ID = baseID
		if len(out) > 0 {
			sc.ID = fmt.Sprintf("%s#%d", baseID, len(out)+1)
		}
		if sc.CronExpr == "" && sc.IntervalSeconds > 0 && sc.IntervalSeconds < 60 {
			log.Printf("warning: Schedule Trigger node %q in workflow %q has an interval under 60s -- the scheduler has one-minute resolution, so it will run at most once a minute", nodeName, workflowID)
		}
		out = append(out, sc)
	}
	addCron := func(expr string) {
		if !scheduler.CronValid(expr) {
			log.Printf("warning: Schedule Trigger node %q in workflow %q has an invalid cron expression %q (need 5 fields: minute hour day month weekday) -- that rule will never fire", nodeName, workflowID, expr)
			return
		}
		add(scheduler.Schedule{CronExpr: strings.TrimSpace(expr)})
	}

	if cronExpr, ok := n.Parameters["cronExpression"].(string); ok && cronExpr != "" {
		addCron(cronExpr)
		return out
	}
	if secs, ok := n.Parameters["intervalSeconds"].(float64); ok && secs > 0 {
		add(scheduler.Schedule{IntervalSeconds: int(secs)})
		return out
	}
	// n8n's actual Schedule Trigger shape: parameters.rule.interval is an
	// array of interval objects; every one MicroFlow understands is
	// registered.
	if rule, ok := n.Parameters["rule"].(map[string]any); ok {
		if intervals, ok := rule["interval"].([]any); ok {
			for _, raw := range intervals {
				item, ok := raw.(map[string]any)
				if !ok {
					continue
				}
				field, _ := item["field"].(string)
				switch field {
				case "cronExpression":
					if expr, ok := item["expression"].(string); ok {
						addCron(expr)
					}
				case "seconds":
					if v := intOr(item["secondsInterval"], 1); v > 0 {
						add(scheduler.Schedule{IntervalSeconds: v})
					}
				case "minutes":
					if v := intOr(item["minutesInterval"], 1); v > 0 {
						add(scheduler.Schedule{IntervalSeconds: v * 60})
					}
				case "hours":
					if v := intOr(item["hoursInterval"], 1); v > 0 {
						add(scheduler.Schedule{IntervalSeconds: v * 3600})
					}
				}
			}
		}
	}
	if len(out) == 0 {
		log.Printf("warning: Schedule Trigger node %q in workflow %q has no recognized interval config -- it will never fire; check its parameters", nodeName, workflowID)
	}
	return out
}

// runAllSchedulesToScheduler converts persisted Run All Services
// schedules (store.RunAllScheduleRow) into scheduler.Schedule entries
// (Schedule.RunAll = true), used both at startup (combined with every
// workflow's own Schedule Trigger entries into one sch.Load call) and
// after any create/edit/delete/enable/disable (via sch.ReplaceRunAll).
func runAllSchedulesToScheduler(rows []store.RunAllScheduleRow) []scheduler.Schedule {
	out := make([]scheduler.Schedule, 0, len(rows))
	for _, row := range rows {
		sc := scheduler.Schedule{
			ID:              row.ID,
			CronExpr:        row.CronExpr,
			IntervalSeconds: row.IntervalSeconds,
			Enabled:         row.Enabled,
			RunAll:          true,
			StopOnFailure:   row.StopOnFailure,
			MaxRuns:         row.MaxRuns,
			RunCount:        row.RunCount,
		}
		if row.StartAt != nil {
			sc.StartAt = *row.StartAt
		}
		if row.EndAt != nil {
			sc.EndAt = *row.EndAt
		}
		out = append(out, sc)
	}
	return out
}

func intOr(v any, def int) int {
	if f, ok := v.(float64); ok {
		return int(f)
	}
	return def
}

// queuedRunner adapts *runner.Runner to runall.WorkflowRunner so every Run
// Service / Run All step is submitted to the global scheduler's queue and runs
// only when it reaches the front (max concurrency 1, cleanup + cooldown between
// steps). runall itself is unchanged: it still calls RunFromNode per workflow.
type queuedRunner struct {
	sch *scheduler.Scheduler
	run *runner.Runner
}

func (q queuedRunner) RunFromNode(ctx context.Context, workflowID, startNode, mode string, seed model.NodeOutput) (*model.Execution, error) {
	var ex *model.Execution
	var runErr error
	if err := q.sch.RunSync(ctx, workflowID, mode, func(jobCtx context.Context) {
		ex, runErr = q.run.RunFromNode(jobCtx, workflowID, startNode, mode, seed)
	}); err != nil {
		return nil, fmt.Errorf("workflow %q was not run: %w", workflowID, err)
	}
	if ex == nil && runErr == nil {
		runErr = fmt.Errorf("workflow %q run ended without a result", workflowID)
	}
	return ex, runErr
}

// registerWebhookRoute wires a Webhook Trigger node's configured path to
// the runner. Path defaults to /webhook/<workflowId>/<nodeName> if the
// node didn't set an explicit "path" parameter.
func registerWebhookRoute(whServer *webhook.Server, token string, run *runner.Runner, sch *scheduler.Scheduler, workflowID, nodeName string, n *model.Node) {
	path := n.ParamString("path", "")
	if path == "" {
		path = fmt.Sprintf("/webhook/%s/%s", workflowID, nodeName)
	} else if !strings.HasPrefix(path, "/webhook/") {
		path = "/webhook/" + strings.TrimPrefix(path, "/")
	}

	whServer.Register(path, token, func(headers, query map[string]string, body map[string]any) (int, any) {
		seedJSON := map[string]any{
			"headers": headers,
			"query":   query,
			"body":    body,
		}
		seed := model.NodeOutput{{{JSON: seedJSON}}}
		// Webhook runs go through the same global queue as everything else
		// (max concurrency 1, cleanup + cooldown between runs); the request
		// waits for its turn and for the run to finish, as it did before.
		var ex *model.Execution
		var runErr error
		if qErr := sch.RunSync(context.Background(), workflowID, "webhook", func(jobCtx context.Context) {
			ex, runErr = run.RunFromNode(jobCtx, workflowID, nodeName, "webhook", seed)
		}); qErr != nil {
			if errors.Is(qErr, scheduler.ErrDuplicate) {
				return http.StatusConflict, map[string]string{"error": qErr.Error()}
			}
			return http.StatusInternalServerError, map[string]string{"error": qErr.Error()}
		}
		execID := ""
		if ex != nil {
			execID = ex.ID
		}
		if runErr != nil {
			return http.StatusInternalServerError, map[string]string{"error": runErr.Error(), "executionId": execID}
		}
		if ex == nil {
			return http.StatusInternalServerError, map[string]string{"error": "workflow run ended without a result"}
		}
		return http.StatusOK, map[string]string{"status": string(ex.Status), "executionId": execID}
	})
	log.Printf("registered webhook route %s -> %s/%s", path, workflowID, nodeName)
}

// configureGoRuntimeForLowRAM is the fix for the biggest gap in the
// previous draft: engine.MemGuard polled runtime.MemStats every 5s and
// computed ShouldThrottle() correctly, but nothing actually told the Go
// *garbage collector* about the 512MB budget -- Go's default GC policy
// (GOGC=100, no memory limit) lets the heap roughly double between
// collections, which is fine on a normal server and a bad idea in a
// 512MB container running FFmpeg/TTS child processes alongside it.
//
// debug.SetMemoryLimit (Go 1.19+) is the runtime's own answer to this:
// it makes the GC work harder as heap usage approaches the limit,
// instead of only reacting after the fact via ShouldThrottle()'s 5s
// poll. The two mechanisms are complementary: SetMemoryLimit keeps the
// Go heap itself smaller; MemGuard/WaitIfThrottled additionally delays
// *new* FFmpeg/TTS processes and JS VMs (which SetMemoryLimit alone
// cannot do, since child-process RSS and goja VMs aren't Go heap).
//
// Respects an operator-set GOMEMLIMIT/GOGC env var if present (Go's
// runtime already applies those before main() runs) rather than
// silently overriding an explicit choice.
func configureGoRuntimeForLowRAM() {
	if os.Getenv("GOMEMLIMIT") == "" {
		ceilingMB := envInt("MICROFLOW_HEAP_CEILING_MB", 40)
		// Smaller headroom than the previous pass (was +30MB): LOWRAM.md's
		// own measurement put this workflow's actual Go-side live heap at
		// ~17-18MB peak, so +15MB above the soft ceiling is already ~3x
		// that measured peak. Still enough that SetMemoryLimit (closer to
		// a hard cap for GC pacing) doesn't fight MemGuard's own throttle
		// point, without reserving RAM this process has never been shown
		// to need. Re-measure if a bigger/different workflow is imported.
		debug.SetMemoryLimit(int64(ceilingMB+15) * 1024 * 1024)
	}
	if os.Getenv("GOGC") == "" {
		// Lower than the previous pass's 30: trades more CPU for GC for a
		// smaller average heap. Worth it here because the tradeoff is
		// against a single always-on workflow's total RAM budget, not
		// against latency-sensitive request throughput -- this process
		// has no concurrent traffic to slow down. SetMemoryLimit above is
		// the real backstop; this just makes the GC work harder before
		// ever getting close to it.
		debug.SetGCPercent(15)
	}
	if os.Getenv("GOMAXPROCS") == "" {
		// This deployment runs one workflow at a time
		// (MaxConcurrentExecutions=1, MaxConcurrentHeavy=1): there is no
		// real parallel work for extra Ps to do, and each additional P
		// costs its own mcache/mspan bookkeeping. Pin to 1 by default so
		// Go doesn't size its scheduler for however many (possibly
		// fractional, cgroup-limited) CPUs the host reports. Set
		// GOMAXPROCS explicitly in the environment to override.
		runtime.GOMAXPROCS(1)
	}
	// Disable memory-profiling sample bookkeeping -- this process is not
	// profiled in production, and MemProfileRate>0 (the 512KB-interval
	// default) keeps a background sampling table alive for no benefit
	// here.
	runtime.MemProfileRate = 0
}

func requireEnv(k string) string {
	v := os.Getenv(k)
	if v == "" {
		log.Fatalf("%s is required", k)
	}
	return v
}

func envOr(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

func envInt(k string, def int) int {
	v := os.Getenv(k)
	if v == "" {
		return def
	}
	var n int
	if _, err := fmt.Sscanf(v, "%d", &n); err != nil {
		return def
	}
	return n
}

// resolveScratchRoot picks the directory used for temporary files (media
// spool, staged HTTP bodies, per-execution scratch). It is "Storage if
// available": the configured dir is used when it can really be created and
// written; otherwise the OS temp dir is tried; if neither works the
// configured path is kept unchanged and the server still starts -- runs that
// need no temp files keep working and the temp-file steps report their own
// clear error (nothing here can crash the process).
func resolveScratchRoot(preferred string) string {
	usable := func(dir string) bool {
		if err := os.MkdirAll(dir, 0o700); err != nil {
			return false
		}
		f, err := os.CreateTemp(dir, ".probe-*")
		if err != nil {
			return false
		}
		name := f.Name()
		_, werr := f.Write([]byte("ok"))
		f.Close()
		_ = os.Remove(name)
		return werr == nil
	}
	if usable(preferred) {
		return preferred
	}
	alt := filepath.Join(os.TempDir(), "microflow")
	if alt != preferred && usable(alt) {
		log.Printf("storage: scratch dir %q is not writable, using %q instead", preferred, alt)
		return alt
	}
	log.Printf("storage: WARNING no writable scratch dir (%q); continuing without Storage -- steps that need temp files will report an error, everything else runs as before", preferred)
	return preferred
}
