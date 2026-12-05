package ha

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"

	"microflow/internal/store"
)

// RenderService is the subset of a Render service the discovery needs.
type RenderService struct {
	ID        string
	Name      string
	Type      string
	Repo      string
	URL       string
	Suspended bool
}

// RenderClient talks to the Render public API (https://api.render.com/v1)
// with the operator's own API key. Without a key discovery is simply
// disabled: hosts still find each other because every host registers itself
// in the database. It never creates, deploys or deletes services.
type RenderClient struct {
	Key  string
	Base string
	HTTP *http.Client
}

func (c *RenderClient) client() *http.Client {
	if c.HTTP != nil {
		return c.HTTP
	}
	return &http.Client{Timeout: 20 * time.Second}
}

// ErrNoRenderKey: discovery requested but no API key is configured.
var ErrNoRenderKey = errors.New("render api: no API key configured (RENDER_API_KEY / MICROFLOW_RENDER_API_KEY)")

// ErrRenderForbidden: the key lacks permission (401/403) - never retried.
var ErrRenderForbidden = errors.New("render api: key rejected or lacks permission")

func (c *RenderClient) get(ctx context.Context, path string, q url.Values, out any) error {
	if strings.TrimSpace(c.Key) == "" {
		return ErrNoRenderKey
	}
	u := strings.TrimRight(c.Base, "/") + path
	if len(q) > 0 {
		u += "?" + q.Encode()
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer "+c.Key)
	req.Header.Set("Accept", "application/json")
	resp, err := c.client().Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	switch {
	case resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden:
		return ErrRenderForbidden
	case resp.StatusCode == http.StatusNotFound:
		return fmt.Errorf("render api: %s not found", path)
	case resp.StatusCode >= 300:
		return fmt.Errorf("render api: %s returned HTTP %d", path, resp.StatusCode)
	}
	return json.Unmarshal(body, out)
}

type rawService struct {
	ID             string `json:"id"`
	Name           string `json:"name"`
	Type           string `json:"type"`
	Repo           string `json:"repo"`
	Suspended      string `json:"suspended"`
	ServiceDetails struct {
		URL string `json:"url"`
	} `json:"serviceDetails"`
}

func (r rawService) conv() RenderService {
	return RenderService{ID: r.ID, Name: r.Name, Type: r.Type, Repo: normRepo(r.Repo), URL: strings.TrimRight(r.ServiceDetails.URL, "/"),
		Suspended: r.Suspended != "" && r.Suspended != "not_suspended"}
}

func normRepo(s string) string {
	s = strings.ToLower(strings.TrimSpace(s))
	s = strings.TrimSuffix(s, ".git")
	return strings.TrimRight(s, "/")
}

// GetService fetches one service by id.
func (c *RenderClient) GetService(ctx context.Context, id string) (RenderService, error) {
	var raw rawService
	if err := c.get(ctx, "/services/"+url.PathEscape(id), nil, &raw); err != nil {
		return RenderService{}, err
	}
	return raw.conv(), nil
}

// ListServices pages through /services (bounded to 10 pages x 100).
func (c *RenderClient) ListServices(ctx context.Context) ([]RenderService, error) {
	var all []RenderService
	cursor := ""
	for page := 0; page < 10; page++ {
		q := url.Values{"limit": {"100"}}
		if cursor != "" {
			q.Set("cursor", cursor)
		}
		var wrapped []struct {
			Cursor  string     `json:"cursor"`
			Service rawService `json:"service"`
		}
		if err := c.get(ctx, "/services", q, &wrapped); err != nil {
			return nil, err
		}
		for _, w := range wrapped {
			if w.Service.ID != "" {
				all = append(all, w.Service.conv())
			}
			cursor = w.Cursor
		}
		if len(wrapped) < 100 || cursor == "" {
			break
		}
	}
	return all, nil
}

// DiscoveryResult is what one discovery pass actually achieved.
type DiscoveryResult struct {
	Enabled bool      `json:"enabled"`
	OK      bool      `json:"ok"`
	Found   int       `json:"found"`
	Message string    `json:"message"`
	At      time.Time `json:"at"`
}

// Discover finds the other MicroFlow services of the same Render
// repository/fleet and registers them as UNVERIFIED rows. It never claims
// success it did not achieve: with no key, no permission or no way to tell
// which services belong to the fleet it reports exactly that.
func (m *Manager) Discover(ctx context.Context) DiscoveryResult {
	res := DiscoveryResult{At: time.Now()}
	c := &RenderClient{Key: m.cfg.RenderAPIKey, Base: m.cfg.RenderAPIURL}
	if strings.TrimSpace(c.Key) == "" {
		res.Message = "Render API discovery disabled: no RENDER_API_KEY. Hosts still register themselves in the database; only automatic detection of NOT-YET-STARTED services is unavailable."
		return res
	}
	res.Enabled = true
	services, err := c.ListServices(ctx)
	if err != nil {
		res.Message = "Render API discovery failed: " + err.Error()
		return res
	}
	fleetRepo := ""
	if m.cfg.RenderServiceID != "" {
		for _, s := range services {
			if s.ID == m.cfg.RenderServiceID {
				fleetRepo = s.Repo
			}
		}
		if fleetRepo == "" {
			if own, gerr := c.GetService(ctx, m.cfg.RenderServiceID); gerr == nil {
				fleetRepo = own.Repo
			}
		}
	}
	filter := strings.ToLower(m.cfg.DiscoveryFilter)
	if fleetRepo == "" && filter == "" {
		res.Message = "cannot tell which Render services belong to this MicroFlow fleet (own repository unknown); set MICROFLOW_HA_DISCOVERY_NAME_FILTER. Nothing was registered."
		return res
	}
	seen := map[string]bool{}
	for _, s := range services {
		if s.ID == m.cfg.RenderServiceID || s.Type != "web_service" {
			continue
		}
		match := (fleetRepo != "" && s.Repo == fleetRepo) || (filter != "" && strings.Contains(strings.ToLower(s.Name), filter))
		if !match {
			continue
		}
		if _, err := m.be.HAUpsertDiscovered(ctx, store.HADiscovered{RenderServiceID: s.ID, Name: s.Name, URL: s.URL, Suspended: s.Suspended}); err != nil {
			res.Message = "registering discovered service failed: " + err.Error()
			return res
		}
		seen[s.ID] = true
		res.Found++
	}
	// Reconcile: a registered host whose Render service no longer exists is
	// marked removed (only if its heartbeat is also stale, so a listing glitch
	// can never remove a live host).
	hosts, err := m.be.HAListHosts(ctx)
	if err == nil {
		all := map[string]bool{}
		for _, s := range services {
			all[s.ID] = true
		}
		for _, h := range hosts {
			if h.RenderServiceID == "" || h.HostID == m.cfg.HostID || all[h.RenderServiceID] || h.HostStatus == "removed" {
				continue
			}
			if h.HeartbeatAge < 0 || h.HeartbeatAge > m.cfg.OfflineAfter {
				_ = m.be.HAMarkHostStatus(ctx, h.HostID, "removed", HealthUnhealthy, "render service no longer exists")
				m.be.HALogEvent(ctx, m.cfg.HostID, "host_removed", h.HostID)
			}
		}
	}
	res.OK = true
	res.Message = fmt.Sprintf("Render API discovery ok: %d other fleet service(s) registered/refreshed (unverified until they start and register themselves)", res.Found)
	return res
}
