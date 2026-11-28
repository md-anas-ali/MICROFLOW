// Handlers backing the "Google Connections" page: one Connect button
// per service (Gmail/YouTube/Sheets) PER MicroFlow Service (tenant),
// each independently connect/reconnect/disconnect-able to its own
// Google account. This is the n8n-style replacement for pasting a
// clientId/clientSecret/refreshToken by hand -- the legacy manual-paste
// endpoints in server.go (GET/POST/DELETE /api/credentials/google and
// the per-node override endpoints) are untouched and still work
// (scoped to the "default" Service, matching pre-existing behavior),
// so nothing that previously depended on them breaks.
package api

import (
	"context"
	"errors"
	"log"
	"net/http"
	"net/url"
	"time"

	"microflow/internal/tenant"
	"microflow/internal/vault"
)

// EnableGoogleOAuth registers the /api/services/{msvc}/google/* routes
// and wires the Google OAuth app used to build consent-screen URLs and
// exchange codes. Deliberately a post-construction step (not a New()
// parameter) so existing callers of New(...) -- including internal/api's
// own tests -- are unaffected; a server this is never called on simply
// doesn't expose these routes, while the legacy manual-paste credential
// endpoints keep working regardless.
func (s *Server) EnableGoogleOAuth(app *vault.GoogleOAuthApp, accounts *vault.GoogleServiceAccounts) {
	s.googleOAuth = app
	s.googleAccounts = accounts
	s.registerGoogleRoutes()
}

// GoogleOAuthResolver builds the Google OAuth client for one MicroFlow
// Service from that Service's merged Environment. It is called per
// request (never cached at boot), so a variable added or changed in the
// dashboard or the hosting provider is picked up immediately.
type GoogleOAuthResolver func(ctx context.Context, serviceID string) (*vault.GoogleOAuthApp, error)

// EnableGoogleOAuthResolver is EnableGoogleOAuth for the fully automatic
// case: the routes are always registered and the OAuth client is
// resolved on every request through resolve, so the operator never has
// to decide where GOOGLE_OAUTH_* live or restart after adding them.
func (s *Server) EnableGoogleOAuthResolver(resolve GoogleOAuthResolver, accounts *vault.GoogleServiceAccounts) {
	s.googleOAuthResolver = resolve
	s.googleAccounts = accounts
	s.registerGoogleRoutes()
}

func (s *Server) registerGoogleRoutes() {
	s.mux.HandleFunc("GET /api/services/{msvc}/google/connections", s.handleGoogleConnections)
	s.mux.HandleFunc("GET /api/services/{msvc}/google/connect/{service}", s.handleGoogleConnectStart)
	s.mux.HandleFunc("GET /api/oauth/google/callback", s.handleGoogleOAuthCallback)
	s.mux.HandleFunc("POST /api/services/{msvc}/google/disconnect/{service}", s.handleGoogleDisconnect)
	s.mux.HandleFunc("GET /api/services/{msvc}/google/youtube/channels", s.handleYouTubeChannels)
	s.mux.HandleFunc("POST /api/services/{msvc}/google/youtube/channel", s.handleYouTubeChannelSelect)
	s.registerGoogleGlobalRoutes()
}

// oauthAppFor returns the Google OAuth client to use for msvc: the
// per-request merged-Environment resolver when one is wired, otherwise
// the static app from EnableGoogleOAuth.
func (s *Server) oauthAppFor(ctx context.Context, msvc string) (*vault.GoogleOAuthApp, error) {
	if s.googleOAuthResolver != nil {
		return s.googleOAuthResolver(ctx, msvc)
	}
	if s.googleOAuth != nil {
		return s.googleOAuth, nil
	}
	return nil, errGoogleOAuthNotConfigured
}

// googleConnectionView is one row of the "Google Connections" page --
// never secret material (rule 11/12), matching the shape of every other
// credential-status response in this package.
type googleConnectionView struct {
	Service        string `json:"service"`
	Connected      bool   `json:"connected"`
	Email          string `json:"email,omitempty"`
	UpdatedAt      string `json:"updatedAt,omitempty"`
	NeedsReconnect bool   `json:"needsReconnect,omitempty"`
	// YouTube only: this Service's selected channel (never secret).
	ChannelID    string `json:"channelId,omitempty"`
	ChannelTitle string `json:"channelTitle,omitempty"`
}

// handleGoogleConnections lists the connect status of every service,
// for one MicroFlow Service -- what that Service's dashboard renders as
// three cards (Gmail, YouTube, Sheets), each either "Connect Google" or
// "Connected as: user@example.com" + Reconnect/Disconnect.
func (s *Server) handleGoogleConnections(w http.ResponseWriter, r *http.Request) {
	if s.googleAccounts == nil {
		writeErr(w, http.StatusInternalServerError, errGoogleOAuthNotConfigured)
		return
	}
	msvc := r.PathValue("msvc")
	if !s.requireService(w, r, msvc) {
		return
	}
	out := make([]googleConnectionView, 0, len(vault.GoogleServices))
	for _, svc := range vault.GoogleServices {
		email, updatedAt, connected, needsReconnect, err := s.googleAccounts.Status(r.Context(), msvc, svc)
		if err != nil {
			writeErr(w, http.StatusInternalServerError, errors.New("failed to check connection status"))
			return
		}
		view := googleConnectionView{Service: svc, Connected: connected, NeedsReconnect: needsReconnect}
		if connected {
			view.Email = email
			view.UpdatedAt = updatedAt.Format(time.RFC3339)
			if svc == "youtube" {
				view.ChannelID, view.ChannelTitle = s.googleAccounts.SelectedYouTubeChannel(r.Context(), msvc)
			}
		}
		out = append(out, view)
	}
	writeJSON(w, http.StatusOK, out)
}

// handleGoogleConnectStart is what the UI's "Connect Google" /
// "Reconnect" button links to: redirects straight to Google's own
// consent screen (account picker -> permissions -> Allow). There is
// nothing for the frontend to POST or parse here -- the whole point of
// the Authorization Code flow is that the browser navigates to Google
// and back, never touching a token directly.
func (s *Server) handleGoogleConnectStart(w http.ResponseWriter, r *http.Request) {
	msvc := r.PathValue("msvc")
	if !s.requireService(w, r, msvc) {
		return
	}
	service := r.PathValue("service")
	if !vault.IsGoogleService(service) {
		writeErr(w, http.StatusBadRequest, errors.New("unknown google service -- must be gmail, youtube, or sheets"))
		return
	}
	app, err := s.oauthAppFor(r.Context(), msvc)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err)
		return
	}
	authURL, err := app.AuthURL(msvc, service)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to build google connect link"))
		return
	}
	http.Redirect(w, r, authURL, http.StatusFound)
}

// handleGoogleOAuthCallback is the redirect_uri registered in Google
// Cloud Console -- necessarily one single fixed URL shared by every
// MicroFlow Service (Google does not support a per-Service redirect
// path), so which Service a connection belongs to travels inside the
// HMAC-signed `state` parameter instead (see GoogleOAuthApp.signState)
// rather than the URL. Google lands the browser here with either
// `code`+`state` (person clicked Allow) or `error` (person clicked
// Cancel, or something else went wrong on Google's side). Either way
// this always finishes by redirecting the browser back into the SPA's
// Google Connections page for the right Service -- never a raw JSON
// error page -- with a query param the frontend uses to show a toast.
func (s *Server) handleGoogleOAuthCallback(w http.ResponseWriter, r *http.Request) {
	backTo := func(msvc string) string {
		if msvc == "" {
			return "/#/credentials"
		}
		back, _ := globalCallbackBack(msvc)
		return back
	}

	if s.googleAccounts == nil || (s.googleOAuthResolver == nil && s.googleOAuth == nil) {
		http.Redirect(w, r, backTo("")+"?googleError="+urlMsg("Google OAuth is not configured on this server"), http.StatusFound)
		return
	}

	if googleErr := r.URL.Query().Get("error"); googleErr != "" {
		// Person clicked Cancel on Google's consent screen, or Google
		// rejected the request -- never our own bug, so no server log.
		http.Redirect(w, r, backTo("")+"?googleError="+urlMsg("Google sign-in was cancelled"), http.StatusFound)
		return
	}

	code := r.URL.Query().Get("code")
	state := r.URL.Query().Get("state")
	if code == "" || state == "" {
		http.Redirect(w, r, backTo("")+"?googleError="+urlMsg("Invalid Google callback"), http.StatusFound)
		return
	}

	// The state names the Service the connect started from; that Service's
	// merged Environment supplies the OAuth client. The id is only used for
	// that lookup -- Exchange fully verifies the state (HMAC + TTL) against
	// the resolved client before anything is trusted or saved.
	stateMsvc, _ := vault.PeekStateServiceID(state)
	appMsvc := stateMsvc
	if _, isGlobal := globalCallbackBack(stateMsvc); isGlobal {
		appMsvc = tenant.DefaultID // Global pages use the default Service's merged Environment
	}
	app, err := s.oauthAppFor(r.Context(), appMsvc)
	if err != nil {
		log.Printf("google oauth callback: %v", err)
		http.Redirect(w, r, backTo(stateMsvc)+"?googleError="+urlMsg(err.Error()), http.StatusFound)
		return
	}
	msvc, service, secrets, err := app.Exchange(r.Context(), code, state)
	if err != nil {
		log.Printf("google oauth exchange failed: %v", err)
		http.Redirect(w, r, backTo("")+"?googleError="+urlMsg("Could not connect to Google. Please try again."), http.StatusFound)
		return
	}

	if msvc == vault.GooglePoolID {
		// Global YouTube channel pool: store every channel this login reaches,
		// then give each Service without YouTube one free channel.
		chans, cerr := vault.ListYouTubeChannels(r.Context(), secrets["accessToken"])
		if cerr == nil {
			cerr = s.googleAccounts.PoolAdd(r.Context(), secrets, chans)
		}
		if cerr != nil {
			log.Printf("google pool add failed: %v", cerr)
			http.Redirect(w, r, backTo(msvc)+"?googleError="+urlMsg("Could not add the YouTube channel: "+cerr.Error()), http.StatusFound)
			return
		}
		if ids, lerr := s.allServiceIDs(r); lerr == nil {
			if _, aerr := s.googleAccounts.PoolAutoAssign(r.Context(), ids); aerr != nil {
				log.Printf("google pool auto-assign failed: %v", aerr)
			}
		}
		http.Redirect(w, r, backTo(msvc)+"?googleConnected=youtube", http.StatusFound)
		return
	}

	if err := s.googleAccounts.Put(r.Context(), msvc, service, secrets); err != nil {
		log.Printf("google oauth: failed to save connected account for service=%q google=%q: %v", msvc, service, err)
		http.Redirect(w, r, backTo(msvc)+"?googleError="+urlMsg("Connected to Google but failed to save the connection. Please try again."), http.StatusFound)
		return
	}

	if service == "youtube" {
		// A (re)connect replaced this Service's row, so any old selection is
		// gone. Best effort: if Google reports exactly one channel for the
		// new token, select it; otherwise the UI asks the person to choose.
		if _, _, err := s.youtubeChannelsFor(r, msvc); err != nil {
			log.Printf("youtube channel auto-select after connect failed for service=%q: %v", msvc, err)
		}
	}

	http.Redirect(w, r, backTo(msvc)+"?googleConnected="+service, http.StatusFound)
}

// handleGoogleDisconnect removes one service's connected account only
// -- Gmail/YouTube/Sheets are disconnected completely independently, so
// disconnecting one never touches the others or any other MicroFlow
// Service (see vault.GoogleServiceAccounts.Disconnect).
func (s *Server) handleGoogleDisconnect(w http.ResponseWriter, r *http.Request) {
	if s.googleAccounts == nil {
		writeErr(w, http.StatusInternalServerError, errGoogleOAuthNotConfigured)
		return
	}
	msvc := r.PathValue("msvc")
	if !s.requireService(w, r, msvc) {
		return
	}
	service := r.PathValue("service")
	if !vault.IsGoogleService(service) {
		writeErr(w, http.StatusBadRequest, errors.New("unknown google service -- must be gmail, youtube, or sheets"))
		return
	}
	if err := s.googleAccounts.Disconnect(r.Context(), msvc, service); err != nil {
		writeErr(w, http.StatusInternalServerError, errors.New("failed to disconnect"))
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "service": service})
}

var errGoogleOAuthNotConfigured = errors.New("google oauth is not configured on this server -- set GOOGLE_OAUTH_CLIENT_ID/GOOGLE_OAUTH_CLIENT_SECRET/GOOGLE_OAUTH_REDIRECT_URL in the Service Environment, Global Environment, or host environment (any combination)")

// requireService writes a 404 and returns false if id doesn't name an
// existing Service, or if tenancy support isn't wired on this Server
// (s.services == nil -- an older test helper). Every Service-scoped
// handler calls this first so a request for a nonexistent/deleted
// Service fails the same clear way a nonexistent workflow does.
func (s *Server) requireService(w http.ResponseWriter, r *http.Request, id string) bool {
	if s.services == nil {
		writeErr(w, http.StatusInternalServerError, errors.New("service management is not configured on this server"))
		return false
	}
	if id == "" {
		writeErr(w, http.StatusBadRequest, errors.New("service id is required"))
		return false
	}
	if _, err := s.services.GetService(r.Context(), id); err != nil {
		writeErr(w, http.StatusNotFound, errors.New("service not found"))
		return false
	}
	return true
}

// urlMsg URL-query-escapes a human-readable message for use as a query
// param value.
func urlMsg(s string) string {
	return url.QueryEscape(s)
}
