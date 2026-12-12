// Package api is MicroFlow's HTTP API, consumed by the React editor.
// Endpoints: import, save, get, list, execute, list executions -- the
// spec's "Simple n8n-style UI" needs (workflow name/save/execute up
// top; execution panel driven by GET /executions/:id).
package api

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"microflow/internal/model"
	"microflow/internal/parser"
	"microflow/internal/report"
	"microflow/internal/runall"
	"microflow/internal/runner"
	"microflow/internal/scheduler"
	"microflow/internal/store"
	"microflow/internal/tenant"
	"microflow/internal/vault"
)

type WorkflowStore interface {
	SaveWorkflow(ctx context.Context, wf *model.Workflow) error
	LoadWorkflow(ctx context.Context, id string) (*model.Workflow, error)
	ListWorkflows(ctx context.Context) ([]*model.Workflow, error)
	// DeleteWorkflow removes a workflow and everything scoped to it.
	// Implementations must be transactional/safe per rule 13 -- see
	// store.Store.DeleteWorkflow's doc comment, including
	// store.ErrWorkflowNotFound / store.ErrWorkflowHasActiveExecutions,
	// which handleDeleteWorkflow maps to 404/409 respectively.
	DeleteWorkflow(ctx context.Context, id string) error
}

// CredentialStore is the read side of vault.Store (internal/store's
// Postgres implementation satisfies it too): metadata only, never
// ciphertext or plaintext secrets (rule 11/12).
type CredentialStore interface {
	ListCredentials(ctx context.Context, workflowID string) ([]store.CredentialInfo, error)
}

// ExecutionLoader is the durable fallback GET /api/executions/{id}
// uses once an async execution's in-memory record (in *runner.Manager)
// has been evicted or was never async in the first place (scheduler/
// webhook runs still go through the synchronous Runner.RunFromNode
// path and are only ever visible here). *store.Store satisfies this.
type ExecutionLoader interface {
	GetExecution(ctx context.Context, id string) (*model.Execution, error)
}

// StaleExecutionFinalizer is an OPTIONAL extra on the ExecutionLoader
// (*store.Store implements it): it closes one execution row that the
// database still shows as queued/running/waiting although no process is
// running it. Checked with a type assertion so existing loaders/fakes keep
// compiling unchanged.
type StaleExecutionFinalizer interface {
	FinalizeStaleExecution(ctx context.Context, executionID string) (bool, error)
}

// ExecutionHistoryStore supplies durable execution history for the live
// monitor/history page. *store.Store implements it.
type ExecutionHistoryStore interface {
	ListExecutions(ctx context.Context, limit int) ([]*model.Execution, error)
}

type Server struct {
	mux         *http.ServeMux
	workflows   WorkflowStore
	credentials CredentialStore
	run         *runner.Runner
	vault       *vault.Vault
	// accounts is nil-safe by design: every handler that touches it
	// checks for nil first and returns a clear 500 rather than a panic,
	// so a server wired up without central-credential storage (e.g. an
	// older test helper) still serves every other endpoint normally.
	accounts *vault.AccountVault

	// googleOAuth/googleAccounts back the "Google Connections" page
	// (Connect/Reconnect/Disconnect per service). Both are nil unless
	// EnableGoogleOAuth is called (main.go does this only when
	// GOOGLE_OAUTH_CLIENT_ID/SECRET/REDIRECT_URL are configured), so a
	// server without a registered OAuth app simply doesn't expose the
	// /api/google/* routes rather than panicking -- existing manual
	// credential paste endpoints above are unaffected either way.
	googleOAuth    *vault.GoogleOAuthApp
	googleAccounts *vault.GoogleServiceAccounts
	// googleOAuthResolver, when set (EnableGoogleOAuthResolver), builds the
	// OAuth client per request from the merged Environment (Service >
	// Global > host, each key independently) of the Service involved, so
	// no variable has to live in one particular place and no restart is
	// needed after adding one. googleOAuth above is only the static
	// fallback used by EnableGoogleOAuth.
	googleOAuthResolver GoogleOAuthResolver

	// fbOAuthResolver/fbAccount back the global "Connect Facebook" login
	// (facebook_connect.go). Nil unless EnableFacebookOAuthResolver is called.
	fbOAuthResolver FacebookOAuthResolver
	fbAccount       *vault.FacebookAccount

	// manager and execLoader back the async execute/executions/events
	// endpoints (handleExecuteAsync, handleGetExecution,
	// handleCancelExecution, handleExecutionEvents). Both nil-safe by
	// design, same pattern as accounts above: a Server built with plain
	// New() (every existing test helper) keeps the old synchronous
	// /execute behavior and 501s the new endpoints, rather than
	// panicking. Call WithAsync to enable them.
	manager     *runner.Manager
	execLoader  ExecutionLoader
	execHistory ExecutionHistoryStore

	// onWorkflowChanged, if set (see WithScheduleSync), is called after a
	// workflow is durably saved/imported (wf != nil) or deleted (wf ==
	// nil) so the in-memory scheduler reloads from the persisted
	// definition. persistMu serializes "write to the store + notify" so
	// two concurrent saves can never notify in the opposite order to how
	// they were committed (which would leave the scheduler on the older
	// definition).
	persistMu         sync.Mutex
	onWorkflowChanged func(workflowID string, wf *model.Workflow)

	// services/envVault/runAll back Service (tenant) management, Global/
	// Service Environment, and Run All Services -- all nil-safe like
	// accounts/manager above: a Server built with plain New() (every
	// existing test helper) simply doesn't expose these routes/behaviors,
	// so nothing that predates this feature breaks. Wired via WithTenancy.
	services ServiceStore
	envVault EnvResolver
	runAll   RunAllController

	// runAllSchedules/onRunAllSchedulesChanged back the Run All Services
	// Schedule feature (Add/Edit/Delete/Enable/Disable a cron/interval
	// schedule that fires Run All Services). Nil-safe like services/
	// envVault/runAll above: without WithRunAllSchedules (every existing
	// test helper) the /api/run-all-schedules routes are not registered.
	runAllSchedules          RunAllScheduleStore
	onRunAllSchedulesChanged func(rows []store.RunAllScheduleRow)
	// schedLoc/nextRuns back GET /api/schedules/next-runs (see
	// WithScheduleNextRuns); nil until wired.
	schedLoc *time.Location
	nextRuns func(now time.Time) []scheduler.NextRunInfo

	// reauth re-verifies the logged-in person's password for sensitive
	// actions (deleting a Service's whole Environment set). Wired by
	// WithReauth from the existing login gate; nil => those actions are
	// refused (fail closed), never silently allowed.
	reauth ReauthFunc

	// localModel backs /api/local-model/* (see WithLocalModel); nil-safe.
	localModel LocalModelController

	// dbBackup/dbReload back GET /api/database/export and
	// POST /api/database/import (see WithDatabaseBackup); nil-safe.
	dbBackup DatabaseBackupStore
	dbReload func(ctx context.Context) error
}

// ServiceStore is the persistence interface Service (tenant) management
// needs; internal/store's Postgres implementation satisfies it.
type ServiceStore interface {
	CreateService(ctx context.Context, svc *tenant.Service) error
	GetService(ctx context.Context, id string) (*tenant.Service, error)
	ListServices(ctx context.Context) ([]*tenant.Service, error)
	RenameService(ctx context.Context, id, name string) error
	SetServiceActive(ctx context.Context, id string, active bool) error
	DeleteService(ctx context.Context, id string) error
	CountWorkflowsInService(ctx context.Context, id string) (int, error)
	ListWorkflowsByService(ctx context.Context, serviceID string) ([]*model.Workflow, error)
	ListExecutionsByService(ctx context.Context, serviceID string, limit int) ([]*model.Execution, error)

	ListGlobalEnv(ctx context.Context) ([]store.EnvInfo, error)
	ListServiceEnv(ctx context.Context, serviceID string) ([]store.EnvInfo, error)
}

// EnvResolver is the write side of Global/Service Environment (the read
// side, for execution, lives entirely in runner/engine -- this package
// only ever writes/deletes, never decrypts a value back out over HTTP,
// rule 13). Implemented by *vault.EnvVault.
type EnvResolver interface {
	PutGlobal(ctx context.Context, key, value string, isSecret bool) error
	DeleteGlobal(ctx context.Context, key string) error
	PutService(ctx context.Context, serviceID, key, value string, isSecret bool) error
	DeleteService(ctx context.Context, serviceID, key string) error
	// GetService decrypts ONE value of serviceID (explicit reveal only).
	GetService(ctx context.Context, serviceID, key string) (value string, found bool, err error)
	// DeleteAllService removes every Environment variable of serviceID only.
	DeleteAllService(ctx context.Context, serviceID string) (int, error)
}

// RunAllController is what the Run Service / Run All Services endpoints
// call; implemented by *runall.Manager. A separate small interface (not
// a direct *runall.Manager field) so this package never imports
// runall's persistence/runner internals, matching the Manager/execLoader
// pattern above.
type RunAllController interface {
	StartAll(ctx context.Context, stopOnFailure bool) (jobID string, err error)
	StartOne(ctx context.Context, serviceID string, stopOnFailure bool) (jobID string, err error)
	Status(ctx context.Context) (*runall.Status, error)
	Cancel(ctx context.Context) error
}

// WithTenancy enables Service (tenant) management, Global/Service
// Environment, and Run All Services. Nil-safe like WithAsync: without
// it (every existing test helper) the handlers behave exactly as
// before -- no /api/services/* routes are registered at all.
func (s *Server) WithTenancy(services ServiceStore, env EnvResolver, runAll RunAllController) *Server {
	s.services = services
	s.envVault = env
	s.runAll = runAll
	s.routesTenancy()
	return s
}

// RunAllScheduleStore is the persistence interface the Run All
// Services Schedule feature needs; internal/store's Postgres
// implementation satisfies it.
type RunAllScheduleStore interface {
	ListRunAllSchedules(ctx context.Context) ([]store.RunAllScheduleRow, error)
	CreateRunAllSchedule(ctx context.Context, row store.RunAllScheduleRow) error
	UpdateRunAllSchedule(ctx context.Context, row store.RunAllScheduleRow) error
	DeleteRunAllSchedule(ctx context.Context, id string) error
	GetRunAllSchedule(ctx context.Context, id string) (*store.RunAllScheduleRow, error)
}

// WithRunAllSchedules enables Add/Edit/Delete/Enable/Disable of Run All
// Services schedules at /api/run-all-schedules. sync is called with the
// full, just-persisted list after every mutation (and should push it
// into the running scheduler via scheduler.Scheduler.ReplaceRunAll --
// see cmd/server/main.go) so a change takes effect immediately, no
// restart needed. Nil-safe like WithTenancy: without it, no
// /api/run-all-schedules routes are registered at all.
func (s *Server) WithRunAllSchedules(st RunAllScheduleStore, sync func(rows []store.RunAllScheduleRow)) *Server {
	s.runAllSchedules = st
	s.onRunAllSchedulesChanged = sync
	s.routesRunAllSchedules()
	return s
}

// WithScheduleNextRuns exposes GET /api/schedules/next-runs: the next run
// of every registered schedule, read from the one running scheduler.
// loc is the scheduler's timezone (used for display and for parsing the
// Run All schedule Start/End times). Nil-safe like the other With* hooks.
func (s *Server) WithScheduleNextRuns(loc *time.Location, fn func(now time.Time) []scheduler.NextRunInfo) *Server {
	s.schedLoc = loc
	s.nextRuns = fn
	s.mux.HandleFunc("GET /api/schedules/next-runs", s.handleScheduleNextRuns)
	return s
}

// WithReauth wires the existing login gate's password re-check (see
// cmd/server/auth.go) so destructive Environment actions can require a
// second verification step enforced in the backend. Nil-safe.
func (s *Server) WithReauth(fn ReauthFunc) *Server {
	s.reauth = fn
	return s
}

// authorizeWorkflowService enforces isolation rule 13 ("URL/API
// parameter পরিবর্তন করে অন্য Service-এর workflow ... access করতে না
// পারে") for the pre-existing, non-nested /api/workflows/{id}/* routes:
// the frontend sends the selected Service's id in the
// X-Microflow-Service header on every request, and this checks it
// against the workflow actually loaded from the database. A request
// with NO header (an older client, a script, curl) is let through
// unchanged -- this keeps every pre-existing integration working
// (rule 14) while the dashboard, which always sends the header, gets
// real backend-enforced isolation. Mismatches return 404, not 403, so a
// probing request can't even learn that a workflow with that id exists
// under a different Service.
func (s *Server) authorizeWorkflowService(w http.ResponseWriter, r *http.Request, wf *model.Workflow) bool {
	want := r.Header.Get("X-Microflow-Service")
	if want == "" || want == wf.ServiceID {
		return true
	}
	writeErr(w, http.StatusNotFound, errors.New("workflow not found"))
	return false
}

// authorizeExecutionService is authorizeWorkflowService's counterpart
// for execution-scoped endpoints, checked against the execution's own
// denormalized ServiceID (model.Execution.ServiceID) rather than
// re-loading the owning workflow.
func (s *Server) authorizeExecutionService(w http.ResponseWriter, r *http.Request, ex *model.Execution) bool {
	want := r.Header.Get("X-Microflow-Service")
	if want == "" || ex.ServiceID == "" || want == ex.ServiceID {
		return true
	}
	writeErr(w, http.StatusNotFound, errors.New("execution not found"))
	return false
}

// WithScheduleSync registers the callback that re-registers a workflow's
// Schedule Trigger nodes with the running scheduler after every save,
// import, or delete. Nil-safe like WithAsync: without it (every existing
// test helper) the handlers behave exactly as before.
func (s *Server) WithScheduleSync(fn func(workflowID string, wf *model.Workflow)) *Server {
	s.onWorkflowChanged = fn
	return s
}

// persistWorkflow saves wf and, only if the save succeeded, notifies the
// scheduler -- under one lock so the notification order matches the
// commit order.
func (s *Server) persistWorkflow(ctx context.Context, wf *model.Workflow) error {
	s.persistMu.Lock()
	defer s.persistMu.Unlock()
	if err := s.workflows.SaveWorkflow(ctx, wf); err != nil {
		return err
	}
	if s.onWorkflowChanged != nil {
		s.onWorkflowChanged(wf.ID, wf)
	}
	return nil
}

// WithAsync enables the async execute/executions/events endpoints:
// mgr is the bounded worker-pool Manager handleExecuteAsync starts
// runs on; execs is the durable fallback handleGetExecution reads from
// once Manager evicts a finished execution's in-memory record. Returns
// s for chaining, mirroring runner.Runner.WithMemGuard's pattern.
// Both must be non-nil for the async endpoints to actually activate --
// passing a nil mgr is a no-op (existing sync behavior keeps working).
func (s *Server) WithAsync(mgr *runner.Manager, execs ExecutionLoader) *Server {
	s.manager = mgr
	s.execLoader = execs
	if history, ok := execs.(ExecutionHistoryStore); ok {
		s.execHistory = history
	}
	return s
}

// New wires the API to the shared runner/store/vault -- the exact same
// *vault.Vault instance cmd/server hands the OAuthResolver, so this
// package writes credentials through the identical encryption/storage
// path as cmd/setcred, never a parallel one. accounts is the central
// (account-scoped, not per-workflow) Google credential store backing
// the /api/credentials/google endpoints -- see internal/vault/central.go.
func New(workflows WorkflowStore, run *runner.Runner, credentials CredentialStore, v *vault.Vault, accounts *vault.AccountVault) *Server {
	s := &Server{mux: http.NewServeMux(), workflows: workflows, run: run, credentials: credentials, vault: v, accounts: accounts}
	s.routes()
	return s
}

func (s *Server) Handler() http.Handler { return s.mux }

func (s *Server) routes() {
	s.mux.HandleFunc("GET /api/workflows", s.handleList)
	s.mux.HandleFunc("POST /api/workflows/import", s.handleImport)
	s.mux.HandleFunc("POST /api/workflows/{id}/save", s.handleSave)
	s.mux.HandleFunc("GET /api/workflows/{id}", s.handleGet)
	s.mux.HandleFunc("GET /api/workflows/{id}/export", s.handleExport)
	s.mux.HandleFunc("POST /api/workflows/{id}/execute", s.handleExecute)
	s.mux.HandleFunc("DELETE /api/workflows/{id}", s.handleDeleteWorkflow)

	// Async execution follow-up endpoints (spec sections M/N). Always
	// registered; each handler 501s cleanly if WithAsync was never
	// called, rather than the route simply not existing (see manager's
	// doc comment above).
	s.mux.HandleFunc("GET /api/executions", s.handleListExecutions)
	s.mux.HandleFunc("GET /api/executions/events", s.handleAllExecutionEvents)
	s.mux.HandleFunc("GET /api/executions/{id}", s.handleGetExecution)
	s.mux.HandleFunc("POST /api/executions/{id}/cancel", s.handleCancelExecution)
	s.mux.HandleFunc("GET /api/executions/{id}/events", s.handleExecutionEvents)

	// 1-Click Full Execution Copy / Debug Report (spec: "Copy Full
	// Execution" / "Copy Error Report" / "Download Execution JSON").
	// One endpoint, ?format=json|text&scope=full|error selects the
	// three response shapes the frontend needs -- see handleDebugReport.
	s.mux.HandleFunc("GET /api/executions/{id}/debug-report", s.handleDebugReport)

	s.mux.HandleFunc("GET /api/workflows/{id}/credentials", s.handleListCredentials)
	s.mux.HandleFunc("POST /api/workflows/{id}/credentials", s.handleSaveCredential)

	// Central Google credential: one saved account, shared automatically
	// by every googleSheets/youTube/gmail node in every workflow (see
	// internal/vault/central.go's CentralFallbackResolver). Deliberately
	// not scoped under /api/workflows/{id} -- it isn't a per-workflow
	// resource.
	s.mux.HandleFunc("GET /api/credentials/google", s.handleGetCentralCredential)
	s.mux.HandleFunc("POST /api/credentials/google", s.handleSaveCentralCredential)
	s.mux.HandleFunc("DELETE /api/credentials/google", s.handleDeleteCentralCredential)
}

// handleList returns every workflow, or (when the caller passes
// ?serviceId=... -- what the Service Dashboard's fetch calls always
// do) only the workflows belonging to that Service. Omitting the param
// preserves the exact pre-Service behavior (every workflow, no
// filtering) for any older client/script/test that never learned about
// Services (rule 14).
func (s *Server) handleList(w http.ResponseWriter, r *http.Request) {
	if id := r.URL.Query().Get("serviceId"); id != "" && s.services != nil {
		wfs, err := s.services.ListWorkflowsByService(r.Context(), id)
		if err != nil {
			writeErr(w, http.StatusInternalServerError, err)
			return
		}
		writeJSON(w, http.StatusOK, wfs)
		return
	}
	wfs, err := s.workflows.ListWorkflows(r.Context())
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	writeJSON(w, http.StatusOK, wfs)
}

// handleImport implements rule 1/26: parse, return the compatibility
// checklist, and DO NOT silently drop anything the parser didn't map.
//
// serviceId (query param, falling back to the X-Microflow-Service
// header) says which Service the imported workflow belongs to from now
// on -- immutable after this point (see SaveWorkflow's ON CONFLICT
// clause). Omitted entirely -- an older client that doesn't know about
// Services -- defaults to tenant.DefaultID, so a pre-existing
// single-Service deployment's import flow is completely unchanged.
func (s *Server) handleImport(w http.ResponseWriter, r *http.Request) {
	raw, err := readBody(r, 10*1024*1024)
	if err != nil {
		writeErr(w, http.StatusBadRequest, err)
		return
	}
	result, err := parser.Parse(raw)
	if err != nil {
		writeErr(w, http.StatusBadRequest, err)
		return
	}
	result.Workflow.ServiceID = requestServiceID(r)
	if err := s.persistWorkflow(r.Context(), result.Workflow); err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"workflow":    result.Workflow,
		"checklist":   result.Checklist,
		"unsupported": result.Unsupported(),
	})
}

// requestServiceID reads the target Service id from ?serviceId= first,
// then the X-Microflow-Service header, defaulting to tenant.DefaultID
// so every pre-existing call site (no knowledge of Services at all)
// keeps landing every workflow in the one Service that already owns
// everything from before this feature existed.
func requestServiceID(r *http.Request) string {
	if v := r.URL.Query().Get("serviceId"); v != "" {
		return v
	}
	if v := r.Header.Get("X-Microflow-Service"); v != "" {
		return v
	}
	return tenant.DefaultID
}

// maxWorkflowSaveBytes mirrors handleImport's 10MB cap. handleSave
// previously decoded straight from r.Body with no limit at all -- a
// workflow-editor bug or a malicious client could stream an unbounded
// body into json.Decoder and grow heap without any ceiling.
const maxWorkflowSaveBytes = 10 * 1024 * 1024

// handleSave edits an existing workflow, or creates a new one under
// the requesting Service if the id has never been saved before (the
// editor's "New Workflow" path, distinct from Import). Once a workflow
// exists, its ServiceID is immutable through this endpoint -- an
// ordinary re-save can never move it to a different Service (isolation
// rule 4/13); only DeleteWorkflow + a fresh Import elsewhere can.
func (s *Server) handleSave(w http.ResponseWriter, r *http.Request) {
	var wf model.Workflow
	limited := io.LimitReader(r.Body, maxWorkflowSaveBytes+1)
	if err := json.NewDecoder(limited).Decode(&wf); err != nil {
		writeErr(w, http.StatusBadRequest, err)
		return
	}
	wf.ID = r.PathValue("id")
	if existing, err := s.workflows.LoadWorkflow(r.Context(), wf.ID); err == nil {
		if !s.authorizeWorkflowService(w, r, existing) {
			return
		}
		wf.ServiceID = existing.ServiceID
	} else {
		wf.ServiceID = requestServiceID(r)
	}
	if err := s.persistWorkflow(r.Context(), &wf); err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	writeJSON(w, http.StatusOK, wf)
}

func (s *Server) handleGet(w http.ResponseWriter, r *http.Request) {
	wf, err := s.workflows.LoadWorkflow(r.Context(), r.PathValue("id"))
	if err != nil {
		writeErr(w, http.StatusNotFound, err)
		return
	}
	if !s.authorizeWorkflowService(w, r, wf) {
		return
	}
	writeJSON(w, http.StatusOK, wf)
}

// errWorkflowActive is the 409 body for both the fast in-memory check
// below and store.ErrWorkflowHasActiveExecutions, so a client sees the
// identical message regardless of which layer caught it.
var errWorkflowActive = errors.New("workflow has a running or queued execution and cannot be deleted")

// handleDeleteWorkflow implements DELETE /api/workflows/{id}: removes
// the workflow and everything scoped to it (static data, executions,
// credentials, schedules -- all ON DELETE CASCADE, see schema.sql).
//
// Safety is two-layered (rule 13: never delete out from under a live
// execution):
//  1. runner.Runner.IsWorkflowActive -- a fast, always-available
//     in-memory check that also catches scheduler/webhook-triggered
//     synchronous runs, which write no Postgres row until they finish
//     (see runner.RunFromNode/runOnce). Checked first so the common
//     case (an active workflow) fails fast without a DB round trip.
//  2. store.Store.DeleteWorkflow's own transactional check (row lock +
//     executions count inside the same transaction as the delete) --
//     the actual correctness guarantee against a run that starts in
//     the gap between step 1 and the DELETE statement.
//
// A single DELETE is naturally idempotent-safe against a double-click/
// duplicate request: the first call's transaction removes the row: a
// concurrent or repeated call either blocks on the row lock and then
// sees no row (404), or -- if it arrives after the first has already
// committed -- goes straight to 404. No separate dedup/lock needed.
func (s *Server) handleDeleteWorkflow(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if id == "" {
		writeErr(w, http.StatusBadRequest, errors.New("workflow id is required"))
		return
	}
	if existing, err := s.workflows.LoadWorkflow(r.Context(), id); err == nil {
		if !s.authorizeWorkflowService(w, r, existing) {
			return
		}
	}

	if s.run != nil && s.run.IsWorkflowActive(id) {
		writeErr(w, http.StatusConflict, errWorkflowActive)
		return
	}

	s.persistMu.Lock()
	err := s.workflows.DeleteWorkflow(r.Context(), id)
	if err == nil && s.onWorkflowChanged != nil {
		s.onWorkflowChanged(id, nil)
	}
	s.persistMu.Unlock()
	switch {
	case err == nil:
		writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "id": id})
	case errors.Is(err, store.ErrWorkflowNotFound):
		writeErr(w, http.StatusNotFound, errors.New("workflow not found"))
	case errors.Is(err, store.ErrWorkflowHasActiveExecutions):
		writeErr(w, http.StatusConflict, errWorkflowActive)
	default:
		// Generic on purpose -- never echo raw DB internals to a client.
		writeErr(w, http.StatusInternalServerError, errors.New("failed to delete workflow"))
	}
}

// handleExport converts the saved workflow back to n8n's JSON export
// shape (internal/parser.Export) and returns it as a downloadable file,
// per the spec's "Export" requirement in the UI's Save/Import/Export list.
func (s *Server) handleExport(w http.ResponseWriter, r *http.Request) {
	wf, err := s.workflows.LoadWorkflow(r.Context(), r.PathValue("id"))
	if err != nil {
		writeErr(w, http.StatusNotFound, err)
		return
	}
	if !s.authorizeWorkflowService(w, r, wf) {
		return
	}
	raw, err := parser.Export(wf)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Content-Disposition", `attachment; filename="`+sanitizeExportFilename(wf.Name)+`.json"`)
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(raw)
}

// handleExecute starts a workflow run and returns immediately (spec
// section M: "The HTTP request MUST NEVER wait for workflow
// completion"). If the server was wired with WithAsync, it enqueues
// the run on the bounded Manager and replies 202 with
// {executionId, status:"queued"}; progress is then followed via
// GET /api/executions/{id} or the SSE stream at
// GET /api/executions/{id}/events. A server not wired with WithAsync
// (e.g. an older test helper -- see execute_test.go) falls back to the
// previous synchronous behavior unchanged, so existing callers/tests
// are unaffected.
func (s *Server) handleExecute(w http.ResponseWriter, r *http.Request) {
	if s.manager != nil {
		s.handleExecuteAsync(w, r)
		return
	}
	s.handleExecuteSync(w, r)
}

type executeAcceptedResponse struct {
	ExecutionID string `json:"executionId"`
	Status      string `json:"status"`
}

func (s *Server) handleExecuteAsync(w http.ResponseWriter, r *http.Request) {
	wfID := r.PathValue("id")
	if existing, err := s.workflows.LoadWorkflow(r.Context(), wfID); err == nil {
		if !s.authorizeWorkflowService(w, r, existing) {
			return
		}
	}
	startNode := r.URL.Query().Get("startNode")
	seed := model.NodeOutput{{{JSON: map[string]any{}}}}

	execID, err := s.manager.Start(r.Context(), wfID, startNode, "manual", seed)
	if err != nil {
		if errors.Is(err, runner.ErrQueueFull) {
			// 429: bounded backpressure, not an unbounded queue (rule 19).
			writeErr(w, http.StatusTooManyRequests, err)
			return
		}
		if errors.Is(err, runner.ErrAlreadyQueued) {
			// 409: the global scheduler never queues/runs the same
			// workflow twice; the earlier run is left untouched.
			writeErr(w, http.StatusConflict, err)
			return
		}
		// Everything else Manager.Start can return (workflow not found,
		// no trigger/startNode, unknown startNode) is a client error
		// about this specific request, not a server failure.
		writeErr(w, http.StatusBadRequest, err)
		return
	}
	writeJSON(w, http.StatusAccepted, executeAcceptedResponse{ExecutionID: execID, Status: string(model.StatusQueued)})
}

// handleExecuteSync is the original (pre-async) behavior: runs the
// workflow via the shared runner and blocks until it finishes. Kept as
// the fallback for a Server not wired with WithAsync.
func (s *Server) handleExecuteSync(w http.ResponseWriter, r *http.Request) {
	wf, err := s.workflows.LoadWorkflow(r.Context(), r.PathValue("id"))
	if err != nil {
		writeErr(w, http.StatusNotFound, err)
		return
	}
	if !s.authorizeWorkflowService(w, r, wf) {
		return
	}
	startNode := r.URL.Query().Get("startNode")
	if startNode == "" {
		startNode = runner.FirstTriggerNode(wf)
	}
	if startNode == "" {
		writeErr(w, http.StatusBadRequest, errNoTrigger)
		return
	}

	seed := model.NodeOutput{{{JSON: map[string]any{}}}}
	ex, err := s.run.RunFromNode(r.Context(), wf.ID, startNode, "manual", seed)
	// RunFromNode returns (non-nil execution, workflow-run-error) once a
	// run actually starts -- engine.Run always populates the execution
	// even on failure, so that case correctly replies 200 with the
	// status/error visible in the body for the exec panel.
	//
	// But RunFromNode can also fail *before* a run ever starts (its own
	// LoadWorkflow race, missing start node, or the per-execution scratch
	// dir failing to create -- e.g. a full/read-only disk). Those return
	// (nil, err) and were previously falling through to `writeJSON(200,
	// nil)`: an HTTP success with a JSON `null` body. The frontend then
	// dereferenced fields on that null (ex.nodeRuns, ex.status), which is
	// the silent-failure bug this fixes -- give it a real error status
	// instead of a fake success.
	if ex == nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	writeJSON(w, http.StatusOK, ex)
}

// handleListExecutions returns the newest executions, merging live Manager
// snapshots over durable history so queued/running records are immediately
// visible and completed records remain available after the in-memory cache
// expires.
func (s *Server) handleListExecutions(w http.ResponseWriter, r *http.Request) {
	limit := 100
	if raw := r.URL.Query().Get("limit"); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limit = n
		}
	}
	if limit > 500 {
		limit = 500
	}

	byID := make(map[string]*model.Execution, limit)
	if s.execHistory != nil {
		history, err := s.execHistory.ListExecutions(r.Context(), limit)
		if err != nil {
			writeErr(w, http.StatusInternalServerError, err)
			return
		}
		for _, ex := range history {
			if ex != nil {
				byID[ex.ID] = ex
			}
		}
	}
	if s.manager != nil {
		for _, ex := range s.manager.List(limit) {
			if ex != nil {
				byID[ex.ID] = ex
			}
		}
	}

	out := make([]*model.Execution, 0, len(byID))
	for _, ex := range byID {
		out = append(out, ex)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].StartedAt.After(out[j].StartedAt) })
	if len(out) > limit {
		out = out[:limit]
	}
	queue := map[string]int{}
	if s.manager != nil {
		queue = s.manager.Stats()
	}
	writeJSON(w, http.StatusOK, map[string]any{"executions": out, "queue": queue})
}

// handleAllExecutionEvents is the global SSE stream used by the Executions
// page. Events are metadata only; clients refresh the bounded list when an
// execution changes instead of receiving workflow payloads over this stream.
func (s *Server) handleAllExecutionEvents(w http.ResponseWriter, r *http.Request) {
	if s.manager == nil {
		writeErr(w, http.StatusNotImplemented, errors.New("async execution is not enabled on this server"))
		return
	}
	events, replay, unsubscribe := s.manager.SubscribeAll()
	defer unsubscribe()
	flusher, ok := w.(http.Flusher)
	if !ok {
		writeErr(w, http.StatusInternalServerError, errors.New("streaming is not supported by this server"))
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache, no-store")
	w.Header().Set("Connection", "keep-alive")
	w.WriteHeader(http.StatusOK)
	seq := 0
	for _, ev := range replay {
		seq++
		if err := writeSSEEvent(w, flusher, seq, ev); err != nil {
			return
		}
	}
	ticker := time.NewTicker(15 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-r.Context().Done():
			return
		case ev, ok := <-events:
			if !ok {
				return
			}
			seq++
			if err := writeSSEEvent(w, flusher, seq, ev); err != nil {
				return
			}
		case <-ticker.C:
			if _, err := fmt.Fprint(w, ": keep-alive\n\n"); err != nil {
				return
			}
			flusher.Flush()
		}
	}
}

// handleGetExecution returns the current state of one execution: the
// live in-memory record from Manager while it's queued/running/newly
// finished, falling back to the durable store once Manager has evicted
// it (see runner.finishedRetention) or for executions that were never
// started through this Manager at all (scheduler/webhook runs).
func (s *Server) handleGetExecution(w http.ResponseWriter, r *http.Request) {
	ex, ok := s.resolveExecution(r.Context(), r.PathValue("id"))
	if !ok {
		writeErr(w, http.StatusNotFound, errors.New("execution not found"))
		return
	}
	if !s.authorizeExecutionService(w, r, ex) {
		return
	}
	writeJSON(w, http.StatusOK, ex)
}

// resolveExecution looks up one execution the same way handleGetExecution
// always has: the live in-memory record from Manager first (queued/
// running/just-finished), falling back to the durable store. Factored
// out so handleGetExecution and handleDebugReport share the exact same
// lookup/fallback behavior instead of two copies drifting apart.
func (s *Server) resolveExecution(ctx context.Context, execID string) (*model.Execution, bool) {
	if s.manager != nil {
		if ex, ok := s.manager.Get(execID); ok {
			return ex, true
		}
	}
	if s.execLoader == nil {
		return nil, false
	}
	ex, err := s.execLoader.GetExecution(ctx, execID)
	if err != nil || ex == nil {
		return nil, false
	}
	return ex, true
}

// handleCancelExecution requests cancellation of a queued or running
// execution. Only meaningful for async executions (a synchronous
// RunFromNode call has no separate cancel handle); returns 404 if the
// Manager has no live record (already finished, or never async).
func (s *Server) handleCancelExecution(w http.ResponseWriter, r *http.Request) {
	if s.manager == nil {
		writeErr(w, http.StatusNotImplemented, errors.New("async execution is not enabled on this server"))
		return
	}
	execID := r.PathValue("id")
	if ex, ok := s.manager.Get(execID); ok {
		if !s.authorizeExecutionService(w, r, ex) {
			return
		}
	}
	if err := s.manager.Cancel(execID); err != nil {
		// The in-memory manager only owns live executions. If the record
		// disappeared between the UI refresh and this click, consult the
		// durable execution row so a race with normal completion is not
		// shown as a misleading "execution not found" failure.
		if errors.Is(err, runner.ErrExecutionNotFound) && s.execLoader != nil {
			if ex, loadErr := s.execLoader.GetExecution(r.Context(), execID); loadErr == nil && ex != nil {
				// Another Service's execution must stay invisible and untouched.
				if !s.authorizeExecutionService(w, r, ex) {
					return
				}
				switch ex.Status {
				case model.StatusSuccess, model.StatusError, model.StatusCancelled:
					writeJSON(w, http.StatusOK, map[string]string{"status": string(ex.Status)})
					return
				default:
					// Not in the Manager. If the Runner still has it live (a scheduler/webhook
					// run), it really is running: leave it alone.
					if s.run != nil && s.run.CancelLiveExecution(execID) {
						// Scheduler/webhook run: not tracked by the Manager, but this
						// process IS running it, so cancel its context directly.
						writeJSON(w, http.StatusOK, map[string]string{"status": "cancelling"})
						return
					}
					// Nothing in this process runs it (e.g. it survived a restart): sync the
					// durable row to its final state with one conditional update.
					if fin, ok := s.execLoader.(StaleExecutionFinalizer); ok {
						if _, finErr := fin.FinalizeStaleExecution(r.Context(), execID); finErr == nil {
							if now, reErr := s.execLoader.GetExecution(r.Context(), execID); reErr == nil && now != nil {
								switch now.Status {
								case model.StatusSuccess, model.StatusError, model.StatusCancelled:
									writeJSON(w, http.StatusOK, map[string]string{"status": string(now.Status)})
									return
								}
							}
						}
					}
					writeErr(w, http.StatusConflict, errors.New("execution is no longer live on this server and cannot be cancelled"))
					return
				}
			}
		}
		writeErr(w, http.StatusNotFound, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"status": "cancelling"})
}

// handleDebugReport backs the "1-Click Full Execution Copy / Debug
// Report" feature: one read-only endpoint over data the engine/store
// already persist (no new execution behavior, no schema change, no
// extra copy of node data kept anywhere -- report.Build reads straight
// off the same *model.Execution handleGetExecution serves).
//
// Query params:
//
//	format=json (default) -- the full structured DebugReport, for
//	  "Download Execution JSON". Content-Disposition: attachment so a
//	  plain link/fetch triggers a real file download.
//	format=text -- a human-readable report, for the "Copy" buttons.
//	  scope=full (default) -- every node ("Copy Full Execution").
//	  scope=error -- only failed/cancelled nodes ("Copy Error Report").
//
// Secrets: every string this handler can reach has already passed
// through internal/engine.SecretRedactor once (at persistence time)
// and through report's own independent masking pass a second time
// (see internal/report's package doc) -- never raw credential
// material, regardless of format.
func (s *Server) handleDebugReport(w http.ResponseWriter, r *http.Request) {
	execID := r.PathValue("id")
	ex, ok := s.resolveExecution(r.Context(), execID)
	if !ok {
		writeErr(w, http.StatusNotFound, errors.New("execution not found"))
		return
	}
	if !s.authorizeExecutionService(w, r, ex) {
		return
	}

	// The workflow backs node id/type/graph-position lookups only --
	// it's genuinely optional (spec: never fail the whole report over
	// missing enrichment data). A deleted/renamed workflow just means
	// those specific fields render as "None" (see report.Build).
	var wf *model.Workflow
	if s.workflows != nil {
		if loaded, err := s.workflows.LoadWorkflow(r.Context(), ex.WorkflowID); err == nil {
			wf = loaded
		}
	}

	rpt := report.Build(wf, ex)

	format := r.URL.Query().Get("format")
	if format == "text" {
		scope := r.URL.Query().Get("scope")
		var body string
		if scope == "error" {
			body = rpt.FormatErrorText()
		} else {
			body = rpt.FormatFullText()
		}
		w.Header().Set("Content-Type", "text/plain; charset=utf-8")
		w.WriteHeader(http.StatusOK)
		_, _ = io.WriteString(w, body)
		return
	}

	raw, err := rpt.ToJSON()
	if err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to build debug report"))
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Content-Disposition", `attachment; filename="microflow-execution-`+sanitizeExportFilename(execID)+`.json"`)
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(raw)
}

// writeSSEEvent writes one event as a plain default-"message" SSE
// frame (id + data only, deliberately no `event:` line): the frontend
// listens with a single EventSource.onmessage handler and reads
// ev.type from the decoded JSON payload itself, rather than needing a
// named addEventListener per runner.EventType. `data` is the
// JSON-encoded runner.Event -- metadata/NodeRunResult only, never raw
// media (see runner.Event's doc comment).
func writeSSEEvent(w http.ResponseWriter, flusher http.Flusher, seq int, ev runner.Event) error {
	payload, err := json.Marshal(ev)
	if err != nil {
		return err
	}
	if _, err := fmt.Fprintf(w, "id: %d\ndata: %s\n\n", seq, payload); err != nil {
		return err
	}
	flusher.Flush()
	return nil
}

// handleExecutionEvents streams live progress for one execution over
// SSE (spec section N). Replays a small bounded backlog first (so a
// client connecting a moment late still sees execution.created/early
// node events), then forwards new events as Manager's broadcaster
// publishes them, until the execution reaches a terminal state (the
// broadcaster closes the channel) or the client disconnects (request
// context cancelled). Payloads are metadata-only NodeRunResult
// snapshots -- never raw media (rule: "NEVER send video/audio/image/
// binary data through SSE"); the per-client channel is bounded
// (runner.subscriberBufSize) so a slow client cannot grow server
// memory (rule 10).
func (s *Server) handleExecutionEvents(w http.ResponseWriter, r *http.Request) {
	if s.manager == nil {
		writeErr(w, http.StatusNotImplemented, errors.New("async execution is not enabled on this server"))
		return
	}
	execID := r.PathValue("id")
	events, replay, unsubscribe, ok := s.manager.Subscribe(execID)
	if !ok {
		writeErr(w, http.StatusNotFound, errors.New("execution not found or already finished"))
		return
	}
	defer unsubscribe()

	flusher, ok := w.(http.Flusher)
	if !ok {
		writeErr(w, http.StatusInternalServerError, errors.New("streaming not supported"))
		return
	}

	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("Connection", "keep-alive")
	w.WriteHeader(http.StatusOK)
	flusher.Flush()

	seq := 0
	for _, ev := range replay {
		if err := writeSSEEvent(w, flusher, seq, ev); err != nil {
			return
		}
		seq++
	}

	ctx := r.Context()
	// keepAlive prevents idle proxies/load balancers from closing a
	// long Wait node's connection; it's a comment, not a payload, so it
	// never counts as an "event" a client needs to parse.
	keepAlive := time.NewTicker(25 * time.Second)
	defer keepAlive.Stop()

	for {
		select {
		case <-ctx.Done():
			return
		case <-keepAlive.C:
			if _, err := fmt.Fprint(w, ": keep-alive\n\n"); err != nil {
				return
			}
			flusher.Flush()
		case ev, chOK := <-events:
			if !chOK {
				return // broadcaster closed: execution reached a terminal state
			}
			if err := writeSSEEvent(w, flusher, seq, ev); err != nil {
				return
			}
			seq++
		}
	}
}

// credentialNodeTypes are exactly the node types
// internal/nodes/google.go calls Creds.Resolve(workflowID, node.Name)
// for at runtime -- the same set cmd/setcred's googleNodeNames()
// filters on. Anything else is rejected before it ever reaches the vault.
func isGoogleCredentialNodeType(t model.NodeType) bool {
	switch t {
	case model.TypeGoogleSheets, model.TypeYouTube, model.TypeGmail:
		return true
	default:
		return false
	}
}

// credentialView is CredentialStore's result reshaped for the response:
// adds the node's type for display, still never touches secret bytes.
type credentialView struct {
	NodeName  string `json:"nodeName"`
	NodeType  string `json:"nodeType,omitempty"`
	UpdatedAt string `json:"updatedAt"`
}

// handleListCredentials lists which nodes in a workflow already have a
// Google credential saved, for a "saved accounts" list -- node name and
// last-updated time only, never client secret/refresh token (rule 11/12).
func (s *Server) handleListCredentials(w http.ResponseWriter, r *http.Request) {
	wfID := r.PathValue("id")
	wf, err := s.workflows.LoadWorkflow(r.Context(), wfID)
	if err != nil {
		writeErr(w, http.StatusNotFound, errors.New("workflow not found"))
		return
	}
	if !s.authorizeWorkflowService(w, r, wf) {
		return
	}
	creds, err := s.credentials.ListCredentials(r.Context(), wfID)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to list credentials"))
		return
	}
	out := make([]credentialView, 0, len(creds))
	for _, c := range creds {
		view := credentialView{NodeName: c.NodeName, UpdatedAt: c.UpdatedAt.Format(time.RFC3339)}
		if n, ok := wf.Nodes[c.NodeName]; ok {
			view.NodeType = string(n.Type)
		}
		out = append(out, view)
	}
	writeJSON(w, http.StatusOK, out)
}

// maxCredentialSaveBytes caps the request body for handleSaveCredential.
// OAuth client secrets/refresh tokens are short strings, so this is
// generous headroom, not an attempt to fit real-world data exactly.
const maxCredentialSaveBytes = 8 * 1024

type saveCredentialRequest struct {
	NodeName     string `json:"nodeName"`
	ClientID     string `json:"clientId"`
	ClientSecret string `json:"clientSecret"`
	RefreshToken string `json:"refreshToken"`
}

// handleSaveCredential is the HTTP equivalent of cmd/setcred, scoped to
// one already-existing Google node in one workflow (chosen from a
// dropdown by the frontend, per the "target one specific node" design):
// it validates the node, builds the same secret shape setcred does via
// vault.GoogleOAuthSecrets, and calls the identical *vault.Vault.Put the
// CLI and the server's OAuthResolver both use -- no parallel storage,
// no new encryption, no CLI spawned.
func (s *Server) handleSaveCredential(w http.ResponseWriter, r *http.Request) {
	wfID := r.PathValue("id")

	var req saveCredentialRequest
	limited := io.LimitReader(r.Body, maxCredentialSaveBytes+1)
	if err := json.NewDecoder(limited).Decode(&req); err != nil {
		writeErr(w, http.StatusBadRequest, errors.New("invalid request body"))
		return
	}
	req.NodeName = strings.TrimSpace(req.NodeName)
	req.ClientID = strings.TrimSpace(req.ClientID)
	req.ClientSecret = strings.TrimSpace(req.ClientSecret)
	req.RefreshToken = strings.TrimSpace(req.RefreshToken)

	if req.NodeName == "" {
		writeErr(w, http.StatusBadRequest, errors.New("nodeName is required"))
		return
	}
	if req.ClientID == "" || req.ClientSecret == "" || req.RefreshToken == "" {
		// Deliberately doesn't echo back which field's value was given --
		// nothing from req is ever reflected into a response (rule 11/12).
		writeErr(w, http.StatusBadRequest, errors.New("clientId, clientSecret, and refreshToken are all required"))
		return
	}

	wf, err := s.workflows.LoadWorkflow(r.Context(), wfID)
	if err != nil {
		writeErr(w, http.StatusNotFound, errors.New("workflow not found"))
		return
	}
	if !s.authorizeWorkflowService(w, r, wf) {
		return
	}
	node, ok := wf.Nodes[req.NodeName]
	if !ok {
		writeErr(w, http.StatusBadRequest, fmt.Errorf("no node named %q in this workflow", req.NodeName))
		return
	}
	if !isGoogleCredentialNodeType(node.Type) {
		writeErr(w, http.StatusBadRequest, fmt.Errorf("node %q is a %q node -- credentials can only be attached to googleSheets/youTube/gmail nodes", req.NodeName, node.Type))
		return
	}

	secrets := vault.GoogleOAuthSecrets(req.ClientID, req.ClientSecret, req.RefreshToken)
	if err := s.vault.Put(r.Context(), wfID, req.NodeName, secrets); err != nil {
		// Generic on purpose: never echo vault/cipher internals (rule 11/12).
		writeErr(w, http.StatusInternalServerError, errors.New("failed to save credential"))
		return
	}

	writeJSON(w, http.StatusOK, map[string]string{
		"status":   "ok",
		"nodeName": req.NodeName,
	})
}

// centralCredentialStatus is what GET /api/credentials/google returns --
// whether an account is configured and when it was last saved, never
// secret material (rule 11/12), matching credentialView's shape above.
type centralCredentialStatus struct {
	Configured bool   `json:"configured"`
	UpdatedAt  string `json:"updatedAt,omitempty"`
}

func (s *Server) handleGetCentralCredential(w http.ResponseWriter, r *http.Request) {
	if s.accounts == nil {
		writeErr(w, http.StatusInternalServerError, errors.New("central credential storage is not configured on this server"))
		return
	}
	updatedAt, ok, err := s.accounts.Status(r.Context(), vault.CentralGoogleAccount)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to check central credential status"))
		return
	}
	out := centralCredentialStatus{Configured: ok}
	if ok {
		out.UpdatedAt = updatedAt.Format(time.RFC3339)
	}
	writeJSON(w, http.StatusOK, out)
}

// handleSaveCentralCredential is the "log in once" endpoint: saves the
// single Google account credential every googleSheets/youTube/gmail
// node across every workflow will automatically use from now on (see
// CentralFallbackResolver). Same request shape, same field validation,
// and the same vault.GoogleOAuthSecrets encoding as the per-node
// handleSaveCredential above -- only the storage scope differs.
func (s *Server) handleSaveCentralCredential(w http.ResponseWriter, r *http.Request) {
	if s.accounts == nil {
		writeErr(w, http.StatusInternalServerError, errors.New("central credential storage is not configured on this server"))
		return
	}

	var req saveCredentialRequest
	limited := io.LimitReader(r.Body, maxCredentialSaveBytes+1)
	if err := json.NewDecoder(limited).Decode(&req); err != nil {
		writeErr(w, http.StatusBadRequest, errors.New("invalid request body"))
		return
	}
	req.ClientID = strings.TrimSpace(req.ClientID)
	req.ClientSecret = strings.TrimSpace(req.ClientSecret)
	req.RefreshToken = strings.TrimSpace(req.RefreshToken)

	if req.ClientID == "" || req.ClientSecret == "" || req.RefreshToken == "" {
		// Deliberately doesn't echo back which field's value was given --
		// nothing from req is ever reflected into a response (rule 11/12).
		writeErr(w, http.StatusBadRequest, errors.New("clientId, clientSecret, and refreshToken are all required"))
		return
	}

	secrets := vault.GoogleOAuthSecrets(req.ClientID, req.ClientSecret, req.RefreshToken)
	if err := s.accounts.Put(r.Context(), vault.CentralGoogleAccount, secrets); err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to save credential"))
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

func (s *Server) handleDeleteCentralCredential(w http.ResponseWriter, r *http.Request) {
	if s.accounts == nil {
		writeErr(w, http.StatusInternalServerError, errors.New("central credential storage is not configured on this server"))
		return
	}
	if err := s.accounts.Delete(r.Context(), vault.CentralGoogleAccount); err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to delete credential"))
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

// Google Connections (Connect/Reconnect/Disconnect per service) handlers
// live in google_connect.go, registered via EnableGoogleOAuth.

func readBody(r *http.Request, max int64) ([]byte, error) {
	return io.ReadAll(io.LimitReader(r.Body, max))
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func writeErr(w http.ResponseWriter, status int, err error) {
	writeJSON(w, status, map[string]string{"error": err.Error()})
}

var errNoTrigger = jsonErr("no trigger node found and no ?startNode given")

type jsonErr string

func (e jsonErr) Error() string { return string(e) }

func sanitizeExportFilename(name string) string {
	if name == "" {
		return "workflow"
	}
	out := make([]rune, 0, len(name))
	for _, r := range name {
		switch {
		case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z', r >= '0' && r <= '9', r == '-', r == '_', r == ' ':
			out = append(out, r)
		default:
			out = append(out, '_')
		}
	}
	return string(out)
}
