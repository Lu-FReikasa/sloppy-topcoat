package restartproxy

import (
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"runtime"
	"strings"
	"sync"
	"testing"
)

// fakeDocker records every request that reaches it, so the tests can prove what was NOT forwarded.
type fakeDocker struct {
	mu   sync.Mutex
	seen []string
}

func (f *fakeDocker) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	f.seen = append(f.seen, r.Method+" "+r.URL.RequestURI())
	f.mu.Unlock()
	w.WriteHeader(http.StatusNoContent)
}

func setup(t *testing.T) (*httptest.Server, *fakeDocker) {
	t.Helper()
	fd := &fakeDocker{}
	up := httptest.NewServer(fd)
	t.Cleanup(up.Close)
	h, err := Handler("tcp://"+strings.TrimPrefix(up.URL, "http://"), []string{"web-*"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	px := httptest.NewServer(h)
	t.Cleanup(px.Close)
	return px, fd
}

func do(t *testing.T, method, url, body string) int {
	t.Helper()
	req, _ := http.NewRequest(method, url, strings.NewReader(body))
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close() //nolint:errcheck
	_, _ = io.Copy(io.Discard, resp.Body)
	return resp.StatusCode
}

func TestOnlyARestartOfOneContainerIsForwarded(t *testing.T) {
	px, fd := setup(t)
	if c := do(t, "POST", px.URL+"/containers/web-1/restart?t=5", ""); c != 204 {
		t.Fatalf("restart: %d", c)
	}
	if c := do(t, "POST", px.URL+"/v1.45/containers/web-1/restart", ""); c != 204 {
		t.Fatalf("versioned restart: %d", c)
	}
	want := []string{"POST /containers/web-1/restart?t=5", "POST /containers/web-1/restart"}
	if len(fd.seen) != 2 || fd.seen[0] != want[0] || fd.seen[1] != want[1] {
		t.Fatalf("forwarded %v, want %v", fd.seen, want)
	}
}

// the rows of the manual checks and more: everything else is 403 and never reaches Docker
func TestEverythingElseIsRefusedAndNeverReachesDocker(t *testing.T) {
	px, fd := setup(t)
	cases := []struct{ method, path, body string }{
		{"POST", "/containers/create", "{}"},
		{"POST", "/containers/web-1/exec", "{}"},
		{"POST", "/containers/web-1/stop", ""},
		{"POST", "/containers/web-1/kill", ""},
		{"POST", "/containers/web-1/start", ""},
		{"POST", "/containers/web-1/pause", ""},
		{"POST", "/containers/web-1/update", "{}"},
		{"POST", "/containers/web-1/restart/extra", ""},
		{"POST", "/containers/web-1/../create", ""},
		{"POST", "/containers/web%2D1/restart", ""},
		{"POST", "/containers//restart", ""},
		{"POST", "/containers/-rf/restart", ""},
		{"POST", "/images/create?fromImage=x", ""},
		{"POST", "/build", ""},
		{"POST", "/volumes/create", "{}"},
		{"POST", "/networks/create", "{}"},
		{"POST", "/containers/web-1/restart?t=-1", ""},
		{"POST", "/containers/web-1/restart?t=99999", ""},
		{"POST", "/containers/web-1/restart?t=1&signal=SIGKILL", ""},
		{"POST", "/containers/web-1/restart?signal=SIGKILL", ""},
		{"POST", "/containers/web-1/restart", `{"x":1}`},
		{"GET", "/containers/json", ""},
		{"GET", "/containers/web-1/restart", ""},
		{"DELETE", "/containers/web-1", ""},
		{"PUT", "/containers/web-1/restart", ""},
		{"POST", "/v1.45/containers/web-1/stop", ""},
		{"POST", "/", ""},
	}
	for _, c := range cases {
		if got := do(t, c.method, px.URL+c.path, c.body); got != http.StatusForbidden {
			t.Errorf("%s %s: %d, want 403", c.method, c.path, got)
		}
	}
	if len(fd.seen) != 0 {
		t.Fatalf("reached Docker: %v", fd.seen)
	}
}

func TestOnlyTheContainerAndTheTimeoutAreCopiedUpstream(t *testing.T) {
	px, fd := setup(t)
	req, _ := http.NewRequest("POST", px.URL+"/containers/web-1/restart?t=3", nil)
	req.Header.Set("X-Evil", "1")
	req.Header.Set("Authorization", "Bearer x")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close() //nolint:errcheck
	if len(fd.seen) != 1 || fd.seen[0] != "POST /containers/web-1/restart?t=3" {
		t.Fatalf("%v", fd.seen)
	}
}

func TestItListensOnAUnixSocketOnlyNeverOnTCP(t *testing.T) {
	for _, addr := range []string{"127.0.0.1:2376", "0.0.0.0:0", "tcp://127.0.0.1:2376", "unix://relative.sock", "systemd-ish"} {
		if err := Serve(t.Context(), addr, "unix:///nonexistent.sock", []string{"web"}, nil, -1); err == nil || !strings.Contains(err.Error(), "Unix socket only") {
			t.Errorf("%s: %v", addr, err)
		}
	}
}

func TestWithoutItsOwnRestartListItDoesNotStart(t *testing.T) {
	for _, allow := range [][]string{nil, {""}, {" ", ""}, {"[bad"}} {
		if _, err := Handler("unix:///nonexistent.sock", allow, nil); err == nil {
			t.Errorf("%q: started", allow)
		}
	}
}

// the proxy's own list is a second check: a container the node may not name never reaches Docker
func TestAContainerOffItsListIsRefused(t *testing.T) {
	px, fd := setup(t)
	for _, name := range []string{"db", "topcoat-hub-1", "web"} {
		if c := do(t, "POST", px.URL+"/containers/"+name+"/restart", ""); c != http.StatusForbidden {
			t.Errorf("%s: %d, want 403", name, c)
		}
	}
	if len(fd.seen) != 0 {
		t.Fatalf("reached Docker: %v", fd.seen)
	}
}

func TestItsSocketIsForItsOwnUserOnly(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("file modes are a Unix thing")
	}
	sock := t.TempDir() + "/r.sock"
	ln, err := ListenShared("unix://"+sock, -1)
	if err != nil {
		t.Skip("no unix sockets here:", err)
	}
	defer ln.Close() //nolint:errcheck
	st, err := os.Stat(sock)
	if err != nil {
		t.Fatal(err)
	}
	if mode := st.Mode().Perm(); mode != 0o600 {
		t.Fatalf("socket mode %o, want 600", mode)
	}
}

func TestASharedSocketIsForItsGroup(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("file modes are a Unix thing")
	}
	sock := t.TempDir() + "/r.sock"
	gid := os.Getgid() // a group the test may give the socket to
	ln, err := ListenShared("unix://"+sock, gid)
	if err != nil {
		t.Skip("no unix sockets here:", err)
	}
	defer ln.Close() //nolint:errcheck
	st, err := os.Stat(sock)
	if err != nil {
		t.Fatal(err)
	}
	if mode := st.Mode().Perm(); mode != 0o660 {
		t.Fatalf("socket mode %o, want 660", mode)
	}
	if _, err := ListenShared(SystemdListen, gid); err == nil {
		t.Error("a group was accepted for a systemd socket")
	}
}

func TestSystemdMustHavePassedASocket(t *testing.T) {
	t.Setenv("LISTEN_PID", "1")
	t.Setenv("LISTEN_FDS", "1")
	if _, err := ListenShared(SystemdListen, -1); err == nil || !strings.Contains(err.Error(), "no socket was passed") {
		t.Fatalf("%v", err)
	}
}

func TestADockerThatIsNotThereIsAGatewayError(t *testing.T) {
	h, err := Handler("unix:///nonexistent.sock", []string{"web-1"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	px := httptest.NewServer(h)
	defer px.Close()
	if c := do(t, "POST", px.URL+"/containers/web-1/restart", ""); c != http.StatusBadGateway {
		t.Fatalf("%d", c)
	}
}

func TestItReachesDockerOverAUnixSocket(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the Docker socket is a Linux thing")
	}
	sock := t.TempDir() + "/d.sock"
	ln, err := net.Listen("unix", sock)
	if err != nil {
		t.Skip("no unix sockets here:", err)
	}
	fd := &fakeDocker{}
	srv := &http.Server{Handler: fd}
	go srv.Serve(ln) //nolint:errcheck
	t.Cleanup(func() { _ = srv.Close() })
	h, err := Handler("unix://"+sock, []string{"web-1"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	px := httptest.NewServer(h)
	defer px.Close()
	if c := do(t, "POST", px.URL+"/containers/web-1/restart", ""); c != 204 || len(fd.seen) != 1 {
		t.Fatalf("%d %v", c, fd.seen)
	}
}

func TestTheStackPartTakesOnlyExplicitNamesOutsideTopcoat(t *testing.T) {
	if err := CheckNames([]string{"web", "uptime-kuma"}); err != nil {
		t.Fatalf("explicit names: %v", err)
	}
	for _, bad := range [][]string{{"web", "app-*"}, {"*"}, {"db[12]"}, {"topcoat-node"}, {"Topcoat-Model-Runner"}, {}, {`topcoat\-node`}, {`t\opcoat-docker-restart`}, {"sonarr x"}, {"sonärr"}} {
		if err := CheckNames(bad); err == nil {
			t.Errorf("%v passed", bad)
		}
	}
}
