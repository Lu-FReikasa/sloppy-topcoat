package tools

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"topcoat/node/internal/readproxy"
)

// Every Docker read of every capability must pass the read proxy (#341) that sits in front of the
// Docker socket on a tool node: a query parameter or path the proxy does not know answers 403, and
// the capability then fails on real hosts while its own tests (straight to the fake) stay green.
func TestEveryDockerReadOfTheCapabilitiesPassesTheReadProxy(t *testing.T) {
	o, f := healthHost(t)
	f.stats["aaaaaaaaaaaaffff"] = statsJSON("web", 0, 100, 64, 0)
	f.stats["web"] = f.stats["aaaaaaaaaaaaffff"]
	f.inspect["web"] = strings.Replace(f.inspect["web"], `"Tty":false`, `"Tty":false,"Env":["DB_PASSWORD=pa55w0rd"]`, 1)
	h, err := readproxy.Handler(strings.Replace(f.srv.URL, "http://", "tcp://", 1), nil)
	if err != nil {
		t.Fatal(err)
	}
	var mu sync.Mutex
	var refused []string
	px := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, r)
		if rec.Code == http.StatusForbidden {
			mu.Lock()
			refused = append(refused, r.URL.RequestURI()+": "+strings.TrimSpace(rec.Body.String()))
			mu.Unlock()
		}
		for k, v := range rec.Header() {
			w.Header()[k] = v
		}
		w.WriteHeader(rec.Code)
		_, _ = w.Write(rec.Body.Bytes())
	}))
	t.Cleanup(px.Close)
	d, err := newDocker(strings.Replace(px.URL, "http://", "tcp://", 1))
	if err != nil {
		t.Fatal(err)
	}
	o.Docker = d
	for _, c := range []struct{ name, in string }{
		{"docker.ps", `{"all":true,"detail":true}`},
		{"docker.inspect", `{"container":"web"}`},
		{"docker.logs", `{"container":"web","lines":50,"since":"10m","until":"2026-09-30T07:59:30Z"}`},
		{"docker.logs", `{"container":"db"}`},
		{"docker.stats", `{}`},
		{"docker.stats", `{"container":"web"}`},
		{"health.check", `{}`},
		{"logs.search", `{"pattern":"out of memory","since":"2h"}`},
		{"logs.search", `{"pattern":"ERROR","where":"containers","container":"we","since":"2026-09-30T07:00:00Z","until":"2026-09-30T07:59:30Z"}`},
		{"compose.projects", `{}`},
		{"compose.logs", `{"project":"site","service":"web"}`},
		{"inventory.snapshot", `{}`},
	} {
		out, err := invoke(t, o, c.name, c.in)
		if err != nil {
			t.Errorf("%s %s: %v", c.name, c.in, err)
		}
		if c.name == "docker.inspect" && strings.Contains(mustJSON(out), "pa55w0rd") {
			t.Errorf("the environment reached the capability's answer: %v", out)
		}
	}
	if len(refused) > 0 {
		t.Fatalf("the read proxy refused reads the capabilities send:\n%s", strings.Join(refused, "\n"))
	}
	if len(f.paths) == 0 {
		t.Fatal("no read reached Docker")
	}
}
