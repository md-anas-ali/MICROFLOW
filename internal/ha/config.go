// Package ha implements multi-host high availability for MicroFlow:
// a database-driven host registry, automatic discovery, health monitoring,
// atomic leader election with fencing tokens, automatic failover and
// failback, and the local self-fencing that keeps exactly ONE host running
// the workflow engine at any time.
//
// Design rules (see HA.md):
//   - The database is the only source of truth. No host name, URL, id or
//     priority is hard-coded; every host registers itself.
//   - All lease arithmetic uses the DATABASE clock. A host only uses its own
//     monotonic clock to decide when to STOP (self-fencing), never to start.
//   - Failover needs repeated, consistent evidence. A database problem is
//     never treated as a host failure: a host that cannot reach the database
//     can neither take nor keep leadership, and does not declare anyone else
//     dead.
//   - Standby hosts run only this lightweight agent (a few goroutines and one
//     tiny HTTP responder); the heavy workflow engine starts only after
//     leadership is won.
package ha

import (
	"crypto/rand"
	"encoding/hex"
	"os"
	"strconv"
	"strings"
	"time"
)

// Config is the complete HA configuration. Everything has a safe default;
// nothing here names a host.
type Config struct {
	Enabled bool

	// Identity of THIS host. HostID is stable across restarts of the same
	// service; Incarnation is unique per process and is what the lease records,
	// so a restarted or overlapping (rolling deploy) process can never be
	// mistaken for its predecessor.
	HostID          string
	HostName        string
	HostURL         string
	RenderServiceID string
	Incarnation     string
	DefaultPriority int // seed value for a NEW registry row only; the DB value wins afterwards

	LeaseTTL       time.Duration // validity of one lease renewal (DB clock)
	RenewEvery     time.Duration
	SafetyMargin   time.Duration // a leader stops itself this long before its lease can expire
	HeartbeatEvery time.Duration
	ObserveEvery   time.Duration // standby polling period
	RenewTimeout   time.Duration

	FailoverConfirmations int           // consecutive "lease expired, unchanged" observations required
	RankDelay             time.Duration // per-rank delay before a lower-priority standby contends
	HostStaleAfter        time.Duration // heartbeat older than this = host not eligible
	OfflineAfter          time.Duration
	RemovedAfter          time.Duration

	StabilityWindow   time.Duration // preferred host must be healthy this long before failback
	MinSwitchInterval time.Duration // no voluntary switch within this time of the last leadership change
	HandoverMaxDefer  time.Duration // how long a leader may wait for an idle moment before handing over
	HandoverGrace     time.Duration // how long other hosts wait for a named hand-over target

	PeerProbeEvery time.Duration
	DiscoveryEvery time.Duration
	CriticalChecks int // consecutive critical self-checks before a healthy peer may be asked to take over
	MemCriticalMB  int
	MaxGoroutines  int

	RenderAPIKey    string
	RenderAPIURL    string
	DiscoveryFilter string // optional name substring that selects fleet members
}

func envStr(k, def string) string {
	if v := strings.TrimSpace(os.Getenv(k)); v != "" {
		return v
	}
	return def
}

func envInt(k string, def int) int {
	if v := strings.TrimSpace(os.Getenv(k)); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			return n
		}
	}
	return def
}

func envDur(k string, def time.Duration) time.Duration {
	if v := strings.TrimSpace(os.Getenv(k)); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n >= 0 {
			return time.Duration(n) * time.Second
		}
		if d, err := time.ParseDuration(v); err == nil && d >= 0 {
			return d
		}
	}
	return def
}

// Enabled reports whether multi-host HA is on. Default ON; set
// MICROFLOW_HA=0/false/off/no to get the previous single-instance behaviour
// (advisory lock only) exactly as before.
func EnabledFromEnv() bool {
	switch strings.ToLower(strings.TrimSpace(os.Getenv("MICROFLOW_HA"))) {
	case "0", "false", "off", "no":
		return false
	}
	return true
}

func randHex(n int) string {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		return strconv.FormatInt(time.Now().UnixNano(), 16)
	}
	return hex.EncodeToString(b)
}

// ConfigFromEnv builds the configuration. Host identity comes from the
// platform (Render sets RENDER_SERVICE_ID / RENDER_EXTERNAL_URL /
// RENDER_INSTANCE_ID) with MICROFLOW_HOST_* overrides; nothing is listed.
func ConfigFromEnv() Config {
	hostname, _ := os.Hostname()
	c := Config{Enabled: EnabledFromEnv()}
	c.RenderServiceID = envStr("RENDER_SERVICE_ID", "")
	c.HostID = envStr("MICROFLOW_HOST_ID", firstNonEmpty(c.RenderServiceID, hostname, "host-"+randHex(4)))
	c.HostName = envStr("MICROFLOW_HOST_NAME", firstNonEmpty(os.Getenv("RENDER_SERVICE_NAME"), hostname, c.HostID))
	c.HostURL = strings.TrimRight(envStr("MICROFLOW_HOST_URL", os.Getenv("RENDER_EXTERNAL_URL")), "/")
	inst := firstNonEmpty(os.Getenv("RENDER_INSTANCE_ID"), randHex(4))
	c.Incarnation = c.HostID + "~" + inst + "-" + randHex(3)
	c.DefaultPriority = envInt("MICROFLOW_HOST_PRIORITY", 0)

	c.LeaseTTL = envDur("MICROFLOW_HA_LEASE_TTL", 45*time.Second)
	c.RenewEvery = envDur("MICROFLOW_HA_RENEW_EVERY", 10*time.Second)
	c.SafetyMargin = envDur("MICROFLOW_HA_SAFETY_MARGIN", 10*time.Second)
	c.HeartbeatEvery = envDur("MICROFLOW_HA_HEARTBEAT_EVERY", 10*time.Second)
	c.ObserveEvery = envDur("MICROFLOW_HA_OBSERVE_EVERY", 5*time.Second)
	c.RenewTimeout = envDur("MICROFLOW_HA_RENEW_TIMEOUT", 8*time.Second)
	c.FailoverConfirmations = envInt("MICROFLOW_HA_FAILOVER_CONFIRMATIONS", 3)
	c.RankDelay = envDur("MICROFLOW_HA_RANK_DELAY", 4*time.Second)
	c.HostStaleAfter = envDur("MICROFLOW_HA_HOST_STALE_AFTER", 45*time.Second)
	c.OfflineAfter = envDur("MICROFLOW_HA_OFFLINE_AFTER", 10*time.Minute)
	c.RemovedAfter = envDur("MICROFLOW_HA_REMOVED_AFTER", 7*24*time.Hour)
	c.StabilityWindow = envDur("MICROFLOW_HA_STABILITY_WINDOW", 10*time.Minute)
	c.MinSwitchInterval = envDur("MICROFLOW_HA_MIN_SWITCH_INTERVAL", 30*time.Minute)
	c.HandoverMaxDefer = envDur("MICROFLOW_HA_HANDOVER_MAX_DEFER", 6*time.Hour)
	c.HandoverGrace = envDur("MICROFLOW_HA_HANDOVER_GRACE", 15*time.Second)
	c.PeerProbeEvery = envDur("MICROFLOW_HA_PEER_PROBE_EVERY", 5*time.Minute)
	c.DiscoveryEvery = envDur("MICROFLOW_HA_DISCOVERY_EVERY", 10*time.Minute)
	c.CriticalChecks = envInt("MICROFLOW_HA_CRITICAL_CHECKS", 3)
	c.MemCriticalMB = envInt("MICROFLOW_HA_MEM_CRITICAL_MB", 470)
	c.MaxGoroutines = envInt("MICROFLOW_HA_MAX_GOROUTINES", 3000)
	c.RenderAPIKey = envStr("MICROFLOW_RENDER_API_KEY", os.Getenv("RENDER_API_KEY"))
	c.RenderAPIURL = strings.TrimRight(envStr("MICROFLOW_RENDER_API_URL", "https://api.render.com/v1"), "/")
	c.DiscoveryFilter = envStr("MICROFLOW_HA_DISCOVERY_NAME_FILTER", "")
	c.normalize()
	return c
}

func firstNonEmpty(v ...string) string {
	for _, s := range v {
		if strings.TrimSpace(s) != "" {
			return strings.TrimSpace(s)
		}
	}
	return ""
}

// normalize enforces the timing invariants that make leadership safe. A
// misconfiguration is corrected, never trusted:
//
//	RenewEvery <= LeaseTTL/3, SafetyMargin < LeaseTTL/2, RenewTimeout < SafetyMargin+RenewEvery.
func (c *Config) normalize() {
	if c.LeaseTTL < 3*time.Second {
		c.LeaseTTL = 3 * time.Second
	}
	if c.SafetyMargin <= 0 || c.SafetyMargin > c.LeaseTTL/2 {
		c.SafetyMargin = c.LeaseTTL / 4
	}
	if c.RenewEvery <= 0 || c.RenewEvery > c.LeaseTTL/3 {
		c.RenewEvery = c.LeaseTTL / 4
	}
	if c.RenewTimeout <= 0 || c.RenewTimeout >= c.LeaseTTL-c.SafetyMargin {
		c.RenewTimeout = (c.LeaseTTL - c.SafetyMargin) / 2
	}
	if c.HeartbeatEvery <= 0 {
		c.HeartbeatEvery = 10 * time.Second
	}
	if c.ObserveEvery <= 0 {
		c.ObserveEvery = 5 * time.Second
	}
	if c.FailoverConfirmations < 2 {
		c.FailoverConfirmations = 2 // never fail over on a single observation
	}
	if c.CriticalChecks < 2 {
		c.CriticalChecks = 2
	}
	if c.HostStaleAfter < 3*c.HeartbeatEvery {
		c.HostStaleAfter = 3 * c.HeartbeatEvery
	}
	if c.Incarnation == "" {
		c.Incarnation = c.HostID + "~" + randHex(4)
	}
}
