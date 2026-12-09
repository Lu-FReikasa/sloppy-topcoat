package restartproxy

import (
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"runtime"
	"slices"
	"strings"
	"sync"
	"testing"
)

// fakeDocker records every write that reaches it, so the tests can prove what was NOT forwarded.
// It holds containers (name -> full ID) and finds one the way the daemon does: full ID, then exact
// name, then an unambiguous ID prefix. Look-ups are recorded apart from the writes.
type fakeDocker struct {
	mu         sync.Mutex
	seen       []string
	looked     []string
	containers map[string]string
}

const (
	web1ID  = "1111111111111111111111111111111111111111111111111111111111111111"
	cafeID  = "cafe000000000000000000000000000000000000000000000000000000000001"
	ownerID = "dbe0000000000000000000000000000000000000000000000000000000000002"
)

func newFakeDocker() *fakeDocker {
	return &fakeDocker{containers: map[string]string{"web-1": web1ID, "topcoat-node": cafeID, "postgres": ownerID}}
}

func (f *fakeDocker) find(ref string) (name, id string, ok bool) {
	for n, i := range f.containers {
		if ref == i {
			return n, i, true
		}
	}
	if i, ok := f.containers[ref]; ok {
		return ref, i, true
	}
	var hits []string
	for n, i := range f.containers {
		if strings.HasPrefix(i, ref) {
			hits = append(hits, n)
		}
	}
	if len(hits) == 1 {
		return hits[0], f.containers[hits[0]], true
	}
	return "", "", false
}

func (f *fakeDocker) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	parts := strings.Split(strings.TrimPrefix(r.URL.Path, "/"), "/")
	if r.Method == http.MethodGet && len(parts) == 3 && parts[0] == "containers" && parts[2] == "json" {
		f.looked = append(f.looked, parts[1])
		name, id, ok := f.find(parts[1])
		if !ok {
			http.Error(w, `{"message":"No such container"}`, http.StatusNotFound)
			return
		}
		_, _ = fmt.Fprintf(w, `{"Id":%q,"Name":%q,"State":{"Status":"running"}}`, id, "/"+name)
		return
	}
	f.seen = append(f.seen, r.Method+" "+r.URL.RequestURI())
	w.WriteHeader(http.StatusNoContent)
}

func setup(t *testing.T) (*httptest.Server, *fakeDocker) {
	t.Helper()
	fd := newFakeDocker()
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
	want := []string{"POST /containers/" + web1ID + "/restart?t=5", "POST /containers/" + web1ID + "/restart"}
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
	if len(fd.seen) != 1 || fd.seen[0] != "POST /containers/"+web1ID+"/restart?t=3" {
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
	fd := newFakeDocker()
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

// a restart reaches the container with exactly the requested name, by its full ID; a name that no
// container has is 404 and nothing is restarted, even where the daemon would match an ID to it
func TestARestartReachesOnlyTheContainerOfThatName(t *testing.T) {
	fd := newFakeDocker()
	up := httptest.NewServer(fd)
	t.Cleanup(up.Close)
	// hex-looking names on the list, by name and by pattern
	h, err := Handler("tcp://"+strings.TrimPrefix(up.URL, "http://"), []string{"cafe", "db*", "web-1", "old-app"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	px := httptest.NewServer(h)
	t.Cleanup(px.Close)
	for _, name := range []string{
		"cafe",    // listed by name, no container of that name; an ID prefix of topcoat-node
		"dbe",     // matches db*, no container of that name; an ID prefix of postgres
		"old-app", // listed, removed since
	} {
		if c := do(t, "POST", px.URL+"/containers/"+name+"/restart", ""); c != http.StatusNotFound {
			t.Errorf("%s: %d, want 404", name, c)
		}
	}
	if !slices.Contains(fd.looked, "cafe") || !slices.Contains(fd.looked, "dbe") {
		t.Fatalf("looked up %v: the listed names must have been looked up", fd.looked)
	}
	// a full ID is no name: off the list
	if c := do(t, "POST", px.URL+"/containers/"+cafeID+"/restart", ""); c != http.StatusForbidden {
		t.Errorf("full ID: %d, want 403", c)
	}
	// a container that was renamed: its old name no longer finds it
	fd.mu.Lock()
	delete(fd.containers, "web-1")
	fd.containers["web-2"] = web1ID
	fd.mu.Unlock()
	if c := do(t, "POST", px.URL+"/containers/web-1/restart", ""); c != http.StatusNotFound {
		t.Errorf("renamed web-1: %d, want 404", c)
	}
	if len(fd.seen) != 0 {
		t.Fatalf("restarted: %v", fd.seen)
	}
	fd.mu.Lock()
	fd.containers["web-1"] = web1ID
	delete(fd.containers, "web-2")
	fd.mu.Unlock()
	if c := do(t, "POST", px.URL+"/containers/web-1/restart", ""); c != http.StatusNoContent {
		t.Fatalf("web-1: %d", c)
	}
	if len(fd.seen) != 1 || fd.seen[0] != "POST /containers/"+web1ID+"/restart" {
		t.Fatalf("forwarded %v, want the restart of web-1 by its ID", fd.seen)
	}
}

// an answer that is not a plain inspect is never turned into a restart
func TestAnOddLookUpAnswerRestartsNothing(t *testing.T) {
	for _, body := range []string{`{"Id":"short","Name":"/web-1"}`, `not json`, `{"Name":"/web-1"}`} {
		var posts int
		up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Method == http.MethodPost {
				posts++
			}
			_, _ = io.WriteString(w, body)
		}))
		h, err := Handler("tcp://"+strings.TrimPrefix(up.URL, "http://"), []string{"web-1"}, nil)
		if err != nil {
			t.Fatal(err)
		}
		px := httptest.NewServer(h)
		if c := do(t, "POST", px.URL+"/containers/web-1/restart", ""); c != http.StatusBadGateway || posts != 0 {
			t.Errorf("%s: %d, %d restarts", body, c, posts)
		}
		px.Close()
		up.Close()
	}
}

// a hex-only name that a container really has still works, by pattern too, and reaches that
// container, not the one whose ID starts with the same digits
func TestAHexNameThatAContainerHasRestartsThatContainer(t *testing.T) {
	fd := newFakeDocker()
	const realCafeID = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	const realDbeID = "fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210"
	fd.containers["cafe"] = realCafeID
	fd.containers["dbe"] = realDbeID
	up := httptest.NewServer(fd)
	t.Cleanup(up.Close)
	h, err := Handler("tcp://"+strings.TrimPrefix(up.URL, "http://"), []string{"cafe", "db*"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	px := httptest.NewServer(h)
	t.Cleanup(px.Close)
	for _, name := range []string{"cafe", "dbe"} {
		if c := do(t, "POST", px.URL+"/containers/"+name+"/restart", ""); c != http.StatusNoContent {
			t.Fatalf("%s: %d", name, c)
		}
	}
	want := []string{"POST /containers/" + realCafeID + "/restart", "POST /containers/" + realDbeID + "/restart"}
	if !slices.Equal(fd.seen, want) {
		t.Fatalf("forwarded %v, want %v", fd.seen, want)
	}
}
