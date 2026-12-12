package api

// Global Google page: one Gmail/Sheets account for every Service, and a
// Global YouTube channel pool that is auto-assigned one channel per Service
// (see vault/youtubepool.go for the model and the YouTube API limits).

import (
	"errors"
	"log"
	"net/http"
	"net/url"

	"microflow/internal/tenant"
	"microflow/internal/vault"
)

func (s *Server) registerGoogleGlobalRoutes() {
	s.mux.HandleFunc("GET /api/google-global", s.handleGlobalGoogle)
	s.mux.HandleFunc("GET /api/google-global/connect/{service}", s.handleGlobalGoogleConnect)
	s.mux.HandleFunc("POST /api/google-global/disconnect/{service}", s.handleGlobalGoogleDisconnect)
	s.mux.HandleFunc("GET /api/google-global/pool/connect", s.handleGooglePoolConnect)
	s.mux.HandleFunc("DELETE /api/google-global/pool/{channelId}", s.handleGooglePoolRemove)
	s.mux.HandleFunc("POST /api/google-global/pool/auto-assign", s.handleGooglePoolAutoAssign)
}

type globalServiceRow struct {
	ID           string `json:"id"`
	Name         string `json:"name"`
	ChannelID    string `json:"channelId,omitempty"`
	ChannelTitle string `json:"channelTitle,omitempty"`
}

type globalGoogleView struct {
	Gmail    googleConnectionView `json:"gmail"`
	Sheets   googleConnectionView `json:"sheets"`
	Pool     []vault.PoolEntry    `json:"pool"`
	Services []globalServiceRow   `json:"services"`
}

func (s *Server) globalReady(w http.ResponseWriter) bool {
	if s.googleAccounts == nil {
		writeErr(w, http.StatusInternalServerError, errGoogleOAuthNotConfigured)
		return false
	}
	if s.services == nil {
		writeErr(w, http.StatusInternalServerError, errors.New("service management is not configured on this server"))
		return false
	}
	return true
}

func (s *Server) allServiceIDs(r *http.Request) ([]string, error) {
	list, err := s.services.ListServices(r.Context())
	if err != nil {
		return nil, err
	}
	ids := make([]string, 0, len(list))
	for _, svc := range list {
		ids = append(ids, svc.ID)
	}
	return ids, nil
}

func (s *Server) handleGlobalGoogle(w http.ResponseWriter, r *http.Request) {
	if !s.globalReady(w) {
		return
	}
	view := globalGoogleView{Pool: s.googleAccounts.PoolList(r.Context()), Services: []globalServiceRow{}}
	for name, dst := range map[string]*googleConnectionView{"gmail": &view.Gmail, "sheets": &view.Sheets} {
		email, updatedAt, connected, needs, err := s.googleAccounts.Status(r.Context(), vault.GlobalGoogleID, name)
		if err != nil {
			writeErr(w, http.StatusInternalServerError, errors.New("failed to check connection status"))
			return
		}
		*dst = googleConnectionView{Service: name, Connected: connected, NeedsReconnect: needs}
		if connected {
			dst.Email = email
			dst.UpdatedAt = updatedAt.Format("2006-01-02T15:04:05Z07:00")
		}
	}
	list, err := s.services.ListServices(r.Context())
	if err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to list services"))
		return
	}
	for _, svc := range list {
		row := globalServiceRow{ID: svc.ID, Name: svc.Name}
		row.ChannelID, row.ChannelTitle = s.googleAccounts.SelectedYouTubeChannel(r.Context(), svc.ID)
		view.Services = append(view.Services, row)
	}
	writeJSON(w, http.StatusOK, view)
}

// GET /api/google-global/connect/{service}: Gmail or Sheets only.
func (s *Server) handleGlobalGoogleConnect(w http.ResponseWriter, r *http.Request) {
	service := r.PathValue("service")
	if service != "gmail" && service != "sheets" {
		writeErr(w, http.StatusBadRequest, errors.New("global account supports gmail or sheets (YouTube uses the channel pool)"))
		return
	}
	s.redirectToGoogle(w, r, vault.GlobalGoogleID, service)
}

// GET /api/google-global/pool/connect: add one YouTube channel to the pool.
func (s *Server) handleGooglePoolConnect(w http.ResponseWriter, r *http.Request) {
	s.redirectToGoogle(w, r, vault.GooglePoolID, "youtube")
}

func (s *Server) redirectToGoogle(w http.ResponseWriter, r *http.Request, state, service string) {
	if s.googleAccounts == nil {
		writeErr(w, http.StatusInternalServerError, errGoogleOAuthNotConfigured)
		return
	}
	app, err := s.oauthAppFor(r.Context(), tenant.DefaultID)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	u, err := app.AuthURL(state, service)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to build google connect link"))
		return
	}
	http.Redirect(w, r, u, http.StatusFound)
}

func (s *Server) handleGlobalGoogleDisconnect(w http.ResponseWriter, r *http.Request) {
	if s.googleAccounts == nil {
		writeErr(w, http.StatusInternalServerError, errGoogleOAuthNotConfigured)
		return
	}
	service := r.PathValue("service")
	if service != "gmail" && service != "sheets" {
		writeErr(w, http.StatusBadRequest, errors.New("service must be gmail or sheets"))
		return
	}
	if err := s.googleAccounts.Disconnect(r.Context(), vault.GlobalGoogleID, service); err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to disconnect"))
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "service": service})
}

func (s *Server) handleGooglePoolRemove(w http.ResponseWriter, r *http.Request) {
	if s.googleAccounts == nil {
		writeErr(w, http.StatusInternalServerError, errGoogleOAuthNotConfigured)
		return
	}
	if err := s.googleAccounts.PoolRemove(r.Context(), r.PathValue("channelId")); err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to remove channel"))
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

func (s *Server) handleGooglePoolAutoAssign(w http.ResponseWriter, r *http.Request) {
	if !s.globalReady(w) {
		return
	}
	ids, err := s.allServiceIDs(r)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to list services"))
		return
	}
	done, err := s.googleAccounts.PoolAutoAssign(r.Context(), ids)
	if err != nil {
		log.Printf("youtube pool auto-assign: %v", err)
		writeErr(w, http.StatusInternalServerError, errors.New("auto-assign failed part-way; see server log"))
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"assigned": done})
}

// globalCallbackBack maps the special state IDs to their landing page.
func globalCallbackBack(msvc string) (string, bool) {
	if msvc == vault.GlobalGoogleID || msvc == vault.GooglePoolID {
		return "/#/global-google", true
	}
	return "/#/services/" + url.PathEscape(msvc) + "/credentials", false
}
