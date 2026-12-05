package ghjobs

import (
	"net/http"
	"net/http/httptest"
	"strings"
)

func newRec() *httptest.ResponseRecorder { return httptest.NewRecorder() }
func newReq(path, body string) *http.Request {
	return httptest.NewRequest("POST", path, strings.NewReader(body))
}
