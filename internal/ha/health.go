package ha

import (
	"bufio"
	"context"
	"fmt"
	"os"
	"runtime"
	"strconv"
	"strings"
	"time"
)

// Health values reported in the registry.
const (
	HealthHealthy   = "healthy"
	HealthDegraded  = "degraded"
	HealthUnhealthy = "unhealthy"
)

// SelfHealth is one self-assessment. DBOK=false is reported separately from
// the host's own health: a database outage is NOT a host failure.
type SelfHealth struct {
	Status     string    `json:"status"`
	DBOK       bool      `json:"db_ok"`
	Critical   bool      `json:"critical"` // internal problem serious enough to hand leadership over (if a healthy peer exists)
	Reasons    []string  `json:"reasons,omitempty"`
	RSSMB      int       `json:"rss_mb"`
	Goroutines int       `json:"goroutines"`
	CheckedAt  time.Time `json:"checked_at"`
}

// Check is an extra internal health probe supplied by the application
// (scheduler loop alive, engine alive, ...). External services (a slow API, a
// timed-out provider) must NOT be registered here: only conditions that make
// THIS host unable to do its job.
type Check struct {
	Name       string
	Fn         func(ctx context.Context) error
	Critical   bool // failure counts towards a hand-over request
	LeaderOnly bool
}

// rssMB returns resident memory in MB: /proc/self/status when available
// (what the container limit actually counts), else the Go runtime's total.
func rssMB() int {
	if f, err := os.Open("/proc/self/status"); err == nil {
		defer f.Close()
		sc := bufio.NewScanner(f)
		for sc.Scan() {
			line := sc.Text()
			if strings.HasPrefix(line, "VmRSS:") {
				fs := strings.Fields(line)
				if len(fs) >= 2 {
					if kb, err := strconv.Atoi(fs[1]); err == nil {
						return kb / 1024
					}
				}
			}
		}
	}
	var ms runtime.MemStats
	runtime.ReadMemStats(&ms)
	return int(ms.Sys / (1 << 20))
}

// selfCheck evaluates this host. Liveness (the process answers at all) is
// implied by getting here; readiness is derived by the caller.
func (m *Manager) selfCheck(ctx context.Context, leader bool) SelfHealth {
	h := SelfHealth{Status: HealthHealthy, DBOK: true, CheckedAt: time.Now()}
	h.RSSMB = rssMB()
	h.Goroutines = runtime.NumGoroutine()

	pctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	err := m.be.HAPing(pctx)
	cancel()
	if err != nil {
		h.DBOK = false
		h.Reasons = append(h.Reasons, "database unreachable: "+short(err))
	}
	if m.cfg.MemCriticalMB > 0 && h.RSSMB >= m.cfg.MemCriticalMB {
		h.Status = HealthDegraded
		h.Critical = true
		h.Reasons = append(h.Reasons, fmt.Sprintf("memory pressure: %d MB >= %d MB", h.RSSMB, m.cfg.MemCriticalMB))
	}
	if m.cfg.MaxGoroutines > 0 && h.Goroutines >= m.cfg.MaxGoroutines {
		h.Status = HealthDegraded
		h.Critical = true
		h.Reasons = append(h.Reasons, fmt.Sprintf("goroutine leak suspected: %d", h.Goroutines))
	}
	m.mu.Lock()
	checks := append([]Check(nil), m.checks...)
	m.mu.Unlock()
	for _, c := range checks {
		if c.LeaderOnly && !leader {
			continue
		}
		cctx, cancel := context.WithTimeout(ctx, 3*time.Second)
		err := c.Fn(cctx)
		cancel()
		if err != nil {
			h.Reasons = append(h.Reasons, c.Name+": "+short(err))
			if c.Critical {
				h.Critical = true
				h.Status = HealthUnhealthy
			} else if h.Status == HealthHealthy {
				h.Status = HealthDegraded
			}
		}
	}
	return h
}

func short(err error) string {
	s := err.Error()
	if len(s) > 160 {
		s = s[:160]
	}
	return s
}
