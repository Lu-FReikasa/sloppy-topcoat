package readproxy

import (
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"
)

// fakeDocker records every request that reaches it, so the tests can prove what was NOT forwarded.
type fakeDocker struct {
	mu      sync.Mutex
	seen    []string
	inspect string
	list    string
}

const inspectWithEnv = `{"Id":"abc","Name":"/web-1","Path":"/run.sh","Args":["--password=hunter2"],"Config":{"Image":"nginx","Env":["DB_PASSWORD=hunter2","TOKEN=s3cr3t"],"Cmd":["--token=s3cr3t"],"Entrypoint":["/run.sh"],"Healthcheck":{"Test":["CMD","curl","-u","admin:hunter2","http://localhost"]},"Labels":{"com.docker.compose.project":"shop"},"Tty":false},"State":{"Status":"running"},"RestartCount":2,"HostConfig":{"RestartPolicy":{"Name":"always"},"Binds":["/srv:/srv"]}}`

func (f *fakeDocker) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	f.seen = append(f.seen, r.Method+" "+r.URL.RequestURI())
	f.mu.Unlock()
	switch {
	case strings.HasSuffix(r.URL.Path, "/containers/json"):
		body := f.list
		if body == "" {
			body = `[{"Id":"abc","Names":["/web-1"]}]`
		}
		_, _ = io.WriteString(w, body)
	case strings.HasSuffix(r.URL.Path, "/json"):
		body := f.inspect
		if body == "" {
			body = inspectWithEnv
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, body)
	case strings.HasSuffix(r.URL.Path, "/logs"):
		_, _ = io.WriteString(w, "line one\nline two\n")
	case strings.HasSuffix(r.URL.Path, "/stats"):
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, statsAnswer)
	default:
		w.WriteHeader(http.StatusNoContent)
	}
}

// statsAnswer is a stats?stream=false answer with fields docker.stats does not read.
const statsAnswer = `{"name":"/web-1","id":"abc","read":"2026-12-04T10:00:01Z","preread":"2026-12-04T10:00:00Z",` +
	`"cpu_stats":{"cpu_usage":{"total_usage":2000,"percpu_usage":[1000,1000],"usage_in_kernelmode":5},"system_cpu_usage":20000,"online_cpus":2,"throttling_data":{"periods":1}},` +
	`"precpu_stats":{"cpu_usage":{"total_usage":1000},"system_cpu_usage":10000,"online_cpus":2},` +
	`"memory_stats":{"usage":104857600,"limit":1073741824,"stats":{"inactive_file":20971520,"anon":1,"pgfault":9}},` +
	`"networks":{"eth0":{"rx_bytes":10,"tx_bytes":20,"rx_errors":0}},` +
	`"blkio_stats":{"io_service_bytes_recursive":[{"major":8,"minor":0,"op":"read","value":30}]},` +
	`"pids_stats":{"current":7,"limit":100},"storage_stats":{"x":1}}`

func setup(t *testing.T) (*httptest.Server, *fakeDocker) {
	t.Helper()
	fd := &fakeDocker{}
	up := httptest.NewServer(fd)
	t.Cleanup(up.Close)
	h, err := Handler("tcp://"+strings.TrimPrefix(up.URL, "http://"), nil)
	if err != nil {
		t.Fatal(err)
	}
	px := httptest.NewServer(h)
	t.Cleanup(px.Close)
	return px, fd
}

func do(t *testing.T, method, url, body string) (int, string) {
	t.Helper()
	req, _ := http.NewRequest(method, url, strings.NewReader(body))
	if body == "" {
		req.Body = nil
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close() //nolint:errcheck
	b, _ := io.ReadAll(resp.Body)
	return resp.StatusCode, string(b)
}

func TestTheNodesReadsAreForwarded(t *testing.T) {
	px, fd := setup(t)
	for _, u := range []string{
		"/containers/json?all=1",
		"/v1.45/containers/json",
		"/containers/web-1/json",
		"/containers/web-1/logs?stdout=1&stderr=1&timestamps=1&tail=100&since=1700000000&until=1700003600",
		"/containers/abc123/logs?tail=all",
	} {
		if c, _ := do(t, "GET", px.URL+u, ""); c != 200 {
			t.Errorf("%s: %d", u, c)
		}
	}
	if len(fd.seen) != 5 {
		t.Fatalf("%v", fd.seen)
	}
	if fd.seen[1] != "GET /containers/json" {
		t.Errorf("the version prefix should be dropped: %v", fd.seen[1])
	}
}

func TestInspectIsPassedOnWithoutTheEnvironment(t *testing.T) {
	px, _ := setup(t)
	c, body := do(t, "GET", px.URL+"/containers/web-1/json", "")
	if c != 200 {
		t.Fatalf("%d %s", c, body)
	}
	if strings.Contains(body, "hunter2") || strings.Contains(body, "s3cr3t") || strings.Contains(body, "Env") {
		t.Fatalf("the environment leaked: %s", body)
	}
	var got struct {
		ID     string `json:"Id"`
		Config struct {
			Image  string
			Labels map[string]string
		}
		RestartCount int
	}
	if err := json.Unmarshal([]byte(body), &got); err != nil {
		t.Fatal(err)
	}
	if got.ID != "abc" || got.Config.Image != "nginx" || got.Config.Labels["com.docker.compose.project"] != "shop" || got.RestartCount != 2 {
		t.Fatalf("the rest of the answer should stay: %+v", got)
	}
}

func TestInspectKeepsOnlyListedFieldsInEveryShape(t *testing.T) {
	for _, in := range []string{
		`{"Config":{"env":["A=secret"]}}`,
		`{"Config":{"Env":["A=secret"],"ENV":["B=secret"]}}`,
		`{"Config":{"Env":["A=secret"]},"Config":{"Env":["B=secret"]}}`,
		`{"Config":{"Cmd":["--key=secret"],"Entrypoint":["secret"]},"Args":["secret"],"Path":"secret"}`,
		`{"Config":{"Healthcheck":{"Test":["CMD","curl","-u","a:secret"]}}}`,
		`{"HostConfig":{"Binds":["secret:/x"],"RestartPolicy":{"Name":"no"}}}`,
		`{"NetworkSettings":{"Networks":{"lan":{"IPAddress":"10.0.0.2","Aliases":["secret"]}}}}`,
	} {
		out, err := keepOnly([]byte(in), inspectFields)
		if err != nil {
			t.Fatalf("%s: %v", in, err)
		}
		if strings.Contains(string(out), "secret") {
			t.Errorf("%s -> %s", in, out)
		}
	}
	out, err := keepOnly([]byte(`[{"Id":"a","Names":["/x"],"Command":"/run --token=secret","Labels":{"k":"v"},"Mounts":[{"Source":"secret"}]}]`), listFields)
	if err != nil || strings.Contains(string(out), "secret") || !strings.Contains(string(out), `"Labels":{"k":"v"}`) {
		t.Errorf("list: %s %v", out, err)
	}
	if _, err := keepOnly([]byte(`{"Id":"a"}`), listFields); err == nil {
		t.Error("an object was accepted as a list answer")
	}
}

func TestAnInspectAnswerItCannotCleanIsNotPassedOn(t *testing.T) {
	for _, in := range []string{
		`not json {"Env":["A=secret"]}`,
		`["A=secret"]`,
		`{"Config":["Env","A=secret"]}`,
		`{"config":{"Env":["A=secret"]}}`,
		`null`,
	} {
		fd := &fakeDocker{inspect: in}
		up := httptest.NewServer(fd)
		h, err := Handler("tcp://"+strings.TrimPrefix(up.URL, "http://"), nil)
		if err != nil {
			t.Fatal(err)
		}
		px := httptest.NewServer(h)
		c, body := do(t, "GET", px.URL+"/containers/web-1/json", "")
		px.Close()
		up.Close()
		if c != http.StatusBadGateway || strings.Contains(body, "secret") {
			t.Errorf("%s: %d %s", in, c, body)
		}
	}
}

func TestEverythingElseIsRefusedAndNeverReachesDocker(t *testing.T) {
	px, fd := setup(t)
	cases := []struct{ method, path, body string }{
		{"POST", "/containers/web-1/restart", ""},
		{"POST", "/containers/create", "{}"},
		{"POST", "/containers/web-1/exec", "{}"},
		{"DELETE", "/containers/web-1", ""},
		{"PUT", "/containers/web-1/archive", "x"},
		{"HEAD", "/containers/json", ""},
		{"GET", "/images/json", ""},
		{"GET", "/info", ""},
		{"GET", "/version", ""},
		{"GET", "/volumes", ""},
		{"GET", "/secrets", ""},
		{"GET", "/containers/web-1/archive?path=/etc/shadow", ""},
		{"GET", "/containers/web-1/export", ""},
		{"GET", "/containers/web-1/top", ""},
		{"GET", "/containers/web-1/attach/ws", ""},
		{"GET", "/containers/web-1/logs?follow=1", ""},
		{"GET", "/containers/web-1/logs?tail=-1", ""},
		{"GET", "/containers/web-1/logs?since=yesterday", ""},
		{"GET", "/containers/web-1/logs?tail=1&tail=2", ""},
		{"GET", "/containers/json?filters=%7B%7D", ""},
		{"GET", "/containers/json?all=yes", ""},
		{"GET", "/containers/web-1/json?size=1", ""},
		{"GET", "/containers/web-1/json", "body"},
		{"GET", "/containers/..%2F..%2Fimages/json", ""},
		{"GET", "/containers/web-1%2Fjson/logs", ""},
		{"GET", "/containers/../images/json", ""},
		{"GET", "//containers/json", ""},
		{"GET", "/containers/-x/json", ""},
		{"GET", "/v1.45/../containers/json", ""},
		{"GET", "/containers/web-1/stats", ""},
		{"GET", "/containers/web-1/stats?stream=true", ""},
		{"GET", "/containers/web-1/stats?stream=1", ""},
		{"GET", "/containers/web-1/stats?one-shot=1", ""},
		{"GET", "/containers/web-1/stats?stream=false&stream=false", ""},
		{"GET", "/containers/web-1/stats?stream=false&size=1", ""},
		{"POST", "/containers/web-1/stats?stream=false", ""},
		{"GET", "/containers/web-1/stats/?stream=false", ""},
		{"GET", "/containers/web-1/stats?Stream=false", ""},
		{"GET", "/containers/web-1/stats?stream=no", ""},
		{"GET", "/containers/web-1/stats?stream=", ""},
		{"GET", "/containers/web-1/stats?stream=false&one-shot=yes", ""},
		{"GET", "/containers/web-1/stats?stream=false;one-shot=1", ""},
		{"GET", "/containers/web-1/stats%3Fstream=false", ""},
		{"GET", "/containers/../stats?stream=false", ""},
	}
	for _, c := range cases {
		if code, _ := do(t, c.method, px.URL+c.path, c.body); code != http.StatusForbidden {
			t.Errorf("%s %s: %d", c.method, c.path, code)
		}
	}
	if len(fd.seen) != 0 {
		t.Fatalf("reached Docker: %v", fd.seen)
	}
}

func TestOnlyTheCheckedPathAndQueryAreCopiedUpstream(t *testing.T) {
	px, fd := setup(t)
	req, _ := http.NewRequest("GET", px.URL+"/v1.41/containers/web-1/logs?tail=5", nil)
	req.Header.Set("X-Registry-Auth", "x")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	_ = resp.Body.Close()
	if len(fd.seen) != 1 || fd.seen[0] != "GET /containers/web-1/logs?tail=5" {
		t.Fatalf("%v", fd.seen)
	}
}

func TestItListensOnAUnixSocketOnlyNeverOnTCP(t *testing.T) {
	for _, addr := range []string{"127.0.0.1:2375", "0.0.0.0:0", "tcp://127.0.0.1:2375", "unix://relative.sock"} {
		if err := Serve(t.Context(), addr, "unix:///nonexistent.sock", nil, -1); err == nil || !strings.Contains(err.Error(), "Unix socket only") {
			t.Errorf("%s: %v", addr, err)
		}
	}
}

func TestItsSocketIsForItsOwnUserOnlyAndServes(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("file modes and the Docker socket are a Unix thing")
	}
	dir := t.TempDir()
	dsock := dir + "/d.sock"
	dl, err := net.Listen("unix", dsock)
	if err != nil {
		t.Skip("no unix sockets here:", err)
	}
	fd := &fakeDocker{}
	srv := &http.Server{Handler: fd}
	go srv.Serve(dl) //nolint:errcheck
	t.Cleanup(func() { _ = srv.Close() })

	psock := dir + "/r.sock"
	done := make(chan error, 1)
	go func() { done <- Serve(t.Context(), "unix://"+psock, "unix://"+dsock, nil, -1) }()
	client := &http.Client{Transport: &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		var d net.Dialer
		return d.DialContext(ctx, "unix", psock)
	}}}
	var resp *http.Response
	for range 200 {
		if resp, err = client.Get("http://x/containers/web-1/json"); err == nil {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	if err != nil {
		t.Fatal(err)
	}
	b, _ := io.ReadAll(resp.Body)
	_ = resp.Body.Close()
	if resp.StatusCode != 200 || strings.Contains(string(b), "hunter2") {
		t.Fatalf("%d %s", resp.StatusCode, b)
	}
	st, err := os.Stat(psock)
	if err != nil {
		t.Fatal(err)
	}
	if mode := st.Mode().Perm(); mode != 0o600 {
		t.Fatalf("socket mode %o, want 600", mode)
	}
}

func TestADockerThatIsNotThereIsAGatewayError(t *testing.T) {
	h, err := Handler("unix:///nonexistent.sock", nil)
	if err != nil {
		t.Fatal(err)
	}
	px := httptest.NewServer(h)
	defer px.Close()
	if c, _ := do(t, "GET", px.URL+"/containers/json", ""); c != http.StatusBadGateway {
		t.Fatalf("%d", c)
	}
}

func TestSecretNamedLabelsAreMasked(t *testing.T) {
	px, fd := setup(t)
	labels := `{"com.docker.compose.project":"shop","com.example.api-token":"s3cr3t","traefik.http.middlewares.a.basicauth.users":"admin:$apr1$hash"}`
	fd.inspect = `{"Id":"abc","Name":"/web-1","Config":{"Image":"nginx","Labels":` + labels + `}}`
	fd.list = `[{"Id":"abc","Names":["/web-1"],"Labels":` + labels + `}]`
	for _, u := range []string{"/containers/web-1/json", "/containers/json"} {
		code, body := do(t, http.MethodGet, px.URL+u, "")
		if code != http.StatusOK {
			t.Fatalf("%s: %d %s", u, code, body)
		}
		if strings.Contains(body, "s3cr3t") || strings.Contains(body, "apr1") {
			t.Errorf("%s: a secret label value passed: %s", u, body)
		}
		if !strings.Contains(body, `"com.docker.compose.project":"shop"`) || !strings.Contains(body, "com.example.api-token") {
			t.Errorf("%s: the labels themselves must stay: %s", u, body)
		}
	}
}

func TestATooLongListIsRefusedNotCut(t *testing.T) {
	px, fd := setup(t)
	fd.list = `[{"Id":"abc","Names":["/web-1"],"Status":"` + strings.Repeat("x", maxBody) + `"}]`
	code, body := do(t, http.MethodGet, px.URL+"/containers/json", "")
	if code != http.StatusBadGateway || !strings.Contains(body, "too long") {
		t.Fatalf("want 502 too long, got %d %.200s", code, body)
	}
}

func TestOneStatsSnapshotIsForwardedWithOnlyItsListedFields(t *testing.T) {
	px, fd := setup(t)
	for _, u := range []string{"/containers/web-1/stats?stream=false", "/v1.45/containers/abc/stats?stream=0&one-shot=true"} {
		code, body := do(t, "GET", px.URL+u, "")
		if code != http.StatusOK {
			t.Fatalf("%s: %d %s", u, code, body)
		}
		for _, gone := range []string{"usage_in_kernelmode", "throttling_data", "anon", "pgfault", "rx_errors", "major", "storage_stats", `"limit":100`} {
			if strings.Contains(body, gone) {
				t.Errorf("%s: %q was passed on: %s", u, gone, body)
			}
		}
		for _, kept := range []string{`"total_usage":2000`, `"percpu_usage"`, `"online_cpus":2`, `"inactive_file":20971520`, `"rx_bytes":10`, `"op":"read"`, `"current":7`, `"limit":1073741824`} {
			if !strings.Contains(body, kept) {
				t.Errorf("%s: %s is missing: %s", u, kept, body)
			}
		}
	}
	if len(fd.seen) != 2 || fd.seen[0] != "GET /containers/web-1/stats?stream=false" || fd.seen[1] != "GET /containers/abc/stats?one-shot=true&stream=0" {
		t.Fatalf("%v", fd.seen)
	}
}
