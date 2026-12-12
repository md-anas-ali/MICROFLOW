package ha

import (
	"encoding/json"
	"net/http"
	"time"

	"microflow/internal/store"
)

// Status is the JSON served on /readyz and /api/ha/status.
type Status struct {
	Role         string          `json:"role"`
	Ready        bool            `json:"ready"`
	HostID       string          `json:"host_id"`
	Incarnation  string          `json:"incarnation"`
	FencingToken int64           `json:"fencing_token,omitempty"`
	LeaseHolder  string          `json:"lease_holder,omitempty"`
	LeaseValid   bool            `json:"lease_valid"`
	DBOK         bool            `json:"db_ok"`
	DBError      string          `json:"db_error,omitempty"`
	Health       SelfHealth      `json:"health"`
	Discovery    DiscoveryResult `json:"discovery"`
	UptimeSec    int64           `json:"uptime_sec"`
	Transitions  int             `json:"leadership_gains"`
}

// Status snapshots the agent (no database access).
func (m *Manager) Status() Status {
	m.mu.Lock()
	defer m.mu.Unlock()
	s := Status{Role: m.role, HostID: m.cfg.HostID, Incarnation: m.cfg.Incarnation, DBOK: m.dbOK, DBError: m.dbErr,
		Health: m.lastSelf, Discovery: m.discovery, UptimeSec: int64(time.Since(m.startedAt).Seconds()), Transitions: m.transitions}
	s.LeaseHolder = m.lease.HolderHost
	switch m.role {
	case RoleLeader:
		if m.lead != nil {
			s.FencingToken = m.lead.Token
			s.LeaseValid = m.lead.Valid()
		}
		s.Ready = s.LeaseValid && m.engineReady
	case RoleStandby:
		// A standby is "ready" = a healthy, registered, database-connected spare.
		s.Ready = m.registered && m.dbOK && m.lastSelf.Status != HealthUnhealthy
	}
	return s
}

// HTTPHandler serves /livez (process alive), /healthz (alias of /livez: the
// platform health check must not restart a standby just because the database
// is down) and /readyz (role-aware readiness, JSON).
func (m *Manager) HTTPHandler(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet || r.Method == http.MethodHead {
			switch r.URL.Path {
			case "/livez":
				w.Header().Set("Content-Type", "text/plain; charset=utf-8")
				_, _ = w.Write([]byte("alive\n"))
				return
			case "/readyz":
				st := m.Status()
				w.Header().Set("Content-Type", "application/json")
				w.Header().Set("Cache-Control", "no-store")
				if !st.Ready {
					w.WriteHeader(http.StatusServiceUnavailable)
				}
				// Only non-sensitive fields are public.
				_ = json.NewEncoder(w).Encode(map[string]any{
					"role": st.Role, "ready": st.Ready, "host_id": st.HostID, "db_ok": st.DBOK,
					"health": st.Health.Status, "lease_valid": st.LeaseValid,
				})
				return
			}
		}
		if next != nil {
			next.ServeHTTP(w, r)
			return
		}
		http.NotFound(w, r)
	})
}

// HostsSnapshot is the registry as shown by /api/ha/status.
func (m *Manager) HostsSnapshot(r *http.Request) ([]store.HAHost, error) {
	return m.be.HAListHosts(r.Context())
}
