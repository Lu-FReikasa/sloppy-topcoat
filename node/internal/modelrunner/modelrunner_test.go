package modelrunner

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"topcoat/node/internal/parts"
	"topcoat/node/internal/proc"
	"topcoat/node/internal/protocol"
)

// fakeServer is a "llama-server" the fake starter runs: an HTTP server on the --port of its
// arguments that checks the key of --api-key-file.
type fakeServer struct {
	srv       *http.Server
	done      chan struct{}
	once      sync.Once
	mu        sync.Mutex
	suspended bool
}

func (f *fakeServer) PID() int              { return 4242 }
func (f *fakeServer) Done() <-chan struct{} { return f.done }
func (f *fakeServer) Err() error {
	select {
	case <-f.done:
		return errors.New("signal: terminated")
	default:
		return nil
	}
}
func (f *fakeServer) end() {
	f.once.Do(func() { _ = f.srv.Close(); close(f.done) })
}
func (f *fakeServer) Stop(time.Duration) error { f.end(); return nil }
func (f *fakeServer) Kill() error              { f.end(); return nil }
func (f *fakeServer) RSSMB() int64             { return 512 }
func (f *fakeServer) Suspend() error           { f.mu.Lock(); f.suspended = true; f.mu.Unlock(); return nil }
func (f *fakeServer) Resume() error            { f.mu.Lock(); f.suspended = false; f.mu.Unlock(); return nil }

func fakeStarter(t *testing.T, started *[]*fakeServer) proc.Starter {
	return func(_ context.Context, _ string, args []string, _ string, out io.Writer) (proc.Process, error) {
		port, key := "", ""
		for i := 0; i+1 < len(args); i++ {
			switch args[i] {
			case "--port":
				port = args[i+1]
			case "--api-key-file":
				raw, err := os.ReadFile(args[i+1])
				if err != nil {
					return nil, err
				}
				key = string(raw)
			}
		}
		ln, err := net.Listen("tcp", "127.0.0.1:"+port)
		if err != nil {
			return nil, err
		}
		mux := http.NewServeMux()
		mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
			if r.Header.Get("Authorization") != "Bearer "+key {
				http.Error(w, "no key", http.StatusUnauthorized)
				return
			}
			_, _ = fmt.Fprintf(w, `{"path":%q}`, r.URL.Path)
		})
		f := &fakeServer{srv: &http.Server{Handler: mux}, done: make(chan struct{})}
		go func() { _ = f.srv.Serve(ln) }()
		_, _ = io.WriteString(out, "llama_context: n_ctx_seq = 4096\nserver is listening\n")
		*started = append(*started, f)
		t.Cleanup(f.end)
		return f, nil
	}
}

type fixture struct {
	srv     *Server
	client  *Client
	runtime string
	models  string
	bin     string
	model   string
	started []*fakeServer
}

func setup(t *testing.T) *fixture {
	t.Helper()
	skipOffLinux(t)
	dir := t.TempDir()
	f := &fixture{runtime: filepath.Join(dir, "runtime"), models: filepath.Join(dir, "models")}
	for _, d := range []string{filepath.Join(f.runtime, "b1-cpu"), f.models, filepath.Join(dir, "keys")} {
		if err := os.MkdirAll(d, 0o700); err != nil {
			t.Fatal(err)
		}
	}
	f.bin = filepath.Join(f.runtime, "b1-cpu", "llama-server")
	f.model = filepath.Join(f.models, "bge-m3.gguf")
	for _, p := range []string{f.bin, f.model} {
		if err := os.WriteFile(p, []byte("x"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	s, err := New(Options{RuntimeRoot: f.runtime, ModelRoots: []string{f.models}, KeyDir: filepath.Join(dir, "keys"),
		Start: fakeStarter(t, &f.started), Memory: func() (int64, int64) { return 4096, 1024 }})
	if err != nil {
		t.Fatal(err)
	}
	f.srv = s
	sock := filepath.Join(dir, "mr.sock")
	ln, err := net.Listen("unix", sock)
	if err != nil {
		t.Fatal(err)
	}
	hs := &http.Server{Handler: s.Handler()}
	go func() { _ = hs.Serve(ln) }()
	t.Cleanup(func() { s.KillAll(); _ = hs.Close() })
	c, err := NewClient("unix://" + sock)
	if err != nil {
		t.Fatal(err)
	}
	c.PollInterval = 20 * time.Millisecond
	f.client = c
	return f
}

// args is what the node's runner builds for an embedding model (runner.serverArgs).
func (f *fixture) args(port int, keyFile string) []string {
	return []string{"-m", f.model, "--host", "127.0.0.1", "--port", strconv.Itoa(port), "--alias", "bge-m3",
		"--no-webui", "--api-key-file", keyFile, "--cors-origins", "localhost", "--no-cors-credentials",
		"-np", "1", "-c", "8192", "-lv", "4", "--embeddings", "-b", "8192", "-ub", "8192", "-t", "4",
		"--device", "none"}
}

func nodeKey(t *testing.T) string {
	t.Helper()
	p := filepath.Join(t.TempDir(), "node.key")
	if err := os.WriteFile(p, []byte(strings.Repeat("ab", 32)+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	return p
}

func TestAServerStartsInThePartAndIsReachedThroughItsSocket(t *testing.T) {
	f := setup(t)
	port, err := f.client.FreePort()
	if err != nil {
		t.Fatal(err)
	}
	var log strings.Builder
	var mu sync.Mutex
	out := writerFunc(func(b []byte) (int, error) { mu.Lock(); defer mu.Unlock(); return log.Write(b) })
	p, err := f.client.Starter()(context.Background(), f.bin, f.args(port, nodeKey(t)), "", out)
	if err != nil {
		t.Fatal(err)
	}
	p.(interface{ Sync() }).Sync()
	mu.Lock()
	got := log.String()
	mu.Unlock()
	if !strings.Contains(got, "n_ctx_seq = 4096") {
		t.Fatalf("the log did not arrive: %q", got)
	}
	// the gateway's client: http://127.0.0.1:<port>/v1/embeddings through the relay, with the key
	req, _ := http.NewRequest(http.MethodPost, "http://127.0.0.1:"+strconv.Itoa(port)+"/v1/embeddings", strings.NewReader("{}"))
	req.Header.Set("Authorization", "Bearer "+strings.Repeat("ab", 32))
	resp, err := f.client.HTTPClient(5*time.Second, 0).Do(req)
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(resp.Body)
	_ = resp.Body.Close()
	if resp.StatusCode != http.StatusOK || !strings.Contains(string(body), "/v1/embeddings") {
		t.Fatalf("relay: %d %s", resp.StatusCode, body)
	}
	if err := p.Suspend(); err != nil || !f.started[0].suspended {
		t.Fatalf("suspend: %v", err)
	}
	if err := p.Stop(time.Second); err != nil {
		t.Fatal(err)
	}
	select {
	case <-p.Done():
	case <-time.After(2 * time.Second):
		t.Fatal("the process did not end")
	}
	if p.Err() == nil {
		t.Fatal("an ended process carries its exit")
	}
	st, err := f.client.Status(context.Background())
	if err != nil || st.MemoryLimitMB != 4096 || st.MemoryUsedMB != 1024 {
		t.Fatalf("status %+v %v", st, err)
	}
}

type writerFunc func([]byte) (int, error)

func (w writerFunc) Write(b []byte) (int, error) { return w(b) }

func TestTheRelayPassesOnlyTheGatewayPathsToItsOwnServers(t *testing.T) {
	f := setup(t)
	port, _ := f.client.FreePort()
	if _, err := f.client.Starter()(context.Background(), f.bin, f.args(port, nodeKey(t)), "", io.Discard); err != nil {
		t.Fatal(err)
	}
	c := f.client.HTTPClient(5*time.Second, 0)
	for _, tc := range []struct {
		method, path string
		want         int
	}{
		{http.MethodGet, "/health", http.StatusUnauthorized}, // reached the server (no key sent)
		{http.MethodGet, "/slots", http.StatusForbidden},
		{http.MethodPost, "/v1/models", http.StatusForbidden},
		{http.MethodGet, "/props", http.StatusForbidden},
		{http.MethodGet, "/v1/../health", http.StatusForbidden},
	} {
		req, _ := http.NewRequest(tc.method, "http://127.0.0.1:"+strconv.Itoa(port)+tc.path, nil)
		req.URL.Path = tc.path // keep the dots
		resp, err := c.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		_ = resp.Body.Close()
		if resp.StatusCode != tc.want {
			t.Errorf("%s %s: %d, want %d", tc.method, tc.path, resp.StatusCode, tc.want)
		}
	}
	// a port the part did not start a server on is not reached, even if something listens there
	other, _ := net.Listen("tcp", "127.0.0.1:0")
	defer other.Close()
	resp, err := c.Get("http://127.0.0.1:" + strconv.Itoa(other.Addr().(*net.TCPAddr).Port) + "/health")
	if err != nil {
		t.Fatal(err)
	}
	_ = resp.Body.Close()
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("foreign port: %d", resp.StatusCode)
	}
}

func TestOnlyLlamaServerWithTheNodesOptionsStarts(t *testing.T) {
	f := setup(t)
	outside := filepath.Join(t.TempDir(), "secret.gguf")
	_ = os.WriteFile(outside, []byte("x"), 0o600)
	link := filepath.Join(f.models, "link.gguf")
	if err := os.Symlink(outside, link); err != nil {
		t.Fatal(err)
	}
	other := filepath.Join(f.runtime, "b1-cpu", "llama-cli")
	_ = os.WriteFile(other, []byte("x"), 0o600)
	key := nodeKey(t)
	cases := map[string]func(port int) (string, []string){
		"another program": func(p int) (string, []string) { return other, f.args(p, key) },
		"a server outside the runtime": func(p int) (string, []string) {
			b := filepath.Join(t.TempDir(), "llama-server")
			_ = os.WriteFile(b, []byte("x"), 0o600)
			return b, f.args(p, key)
		},
		"an unknown option": func(p int) (string, []string) { return f.bin, append(f.args(p, key), "--tools", "all") },
		"the agent tools":   func(p int) (string, []string) { return f.bin, append(f.args(p, key), "--agent") },
		"another host": func(p int) (string, []string) {
			a := f.args(p, key)
			a[3] = "0.0.0.0"
			return f.bin, a
		},
		"a model outside the volumes": func(p int) (string, []string) {
			a := f.args(p, key)
			a[1] = outside
			return f.bin, a
		},
		"a link out of the volumes": func(p int) (string, []string) {
			a := f.args(p, key)
			a[1] = link
			return f.bin, a
		},
		"an option twice": func(p int) (string, []string) { return f.bin, append(f.args(p, key), "-t", "8") },
		"a port the part did not hand out": func(int) (string, []string) {
			return f.bin, f.args(21999, key) // below the ports Linux picks from by default (32768 to 60999)
		},
	}
	for name, build := range cases {
		port, err := f.client.FreePort()
		if err != nil {
			t.Fatal(err)
		}
		bin, args := build(port)
		if _, err := f.client.Starter()(context.Background(), bin, args, "", io.Discard); err == nil || !strings.Contains(err.Error(), "forbidden") {
			t.Errorf("%s: started (%v)", name, err)
		}
	}
	if len(f.started) != 0 {
		t.Fatalf("%d servers started", len(f.started))
	}
}

func TestThePartWritesItsOwnKeyFile(t *testing.T) {
	f := setup(t)
	port, _ := f.client.FreePort()
	nodeFile := nodeKey(t)
	var seen []string
	f.srv.opts.Start = func(_ context.Context, _ string, args []string, _ string, _ io.Writer) (proc.Process, error) {
		seen = args
		return &fakeServer{srv: &http.Server{}, done: make(chan struct{})}, nil
	}
	if _, err := f.client.Starter()(context.Background(), f.bin, f.args(port, nodeFile), "", io.Discard); err != nil {
		t.Fatal(err)
	}
	for i, a := range seen {
		if a == "--api-key-file" {
			if seen[i+1] == nodeFile || !strings.HasPrefix(seen[i+1], f.srv.opts.KeyDir) {
				t.Fatalf("key file %q", seen[i+1])
			}
			raw, _ := os.ReadFile(seen[i+1])
			if string(raw) != strings.Repeat("ab", 32) {
				t.Fatalf("key %q", raw)
			}
			return
		}
	}
	t.Fatal("no key file")
}

func TestThePartIsAPartOfItsKind(t *testing.T) {
	f := setup(t)
	info := parts.Probe(context.Background(), parts.Spec{Name: "model-runner", Kind: protocol.PartModelRunner, Socket: "unix://" + f.client.path})
	if info.State != protocol.PartOK {
		t.Fatalf("got %+v", info)
	}
}

func TestMemoryComesFromTheCgroupWithoutPageCache(t *testing.T) {
	dir := t.TempDir()
	_ = os.WriteFile(filepath.Join(dir, "memory.max"), []byte("8589934592\n"), 0o600)
	_ = os.WriteFile(filepath.Join(dir, "memory.current"), []byte("3221225472\n"), 0o600)
	_ = os.WriteFile(filepath.Join(dir, "memory.stat"), []byte("anon 1\ninactive_file 1073741824\n"), 0o600)
	if lim, used := memoryFrom(dir, "/nonexistent"); lim != 8192 || used != 2048 {
		t.Fatalf("got %d %d", lim, used)
	}
	_ = os.WriteFile(filepath.Join(dir, "memory.max"), []byte("max\n"), 0o600)
	mi := filepath.Join(dir, "meminfo")
	_ = os.WriteFile(mi, []byte("MemTotal: 16777216 kB\nMemAvailable: 4194304 kB\n"), 0o600)
	if lim, used := memoryFrom(dir, mi); lim != 16384 || used != 12288 {
		t.Fatalf("without a limit: %d %d", lim, used)
	}
}

func TestMemoryComesFromACgroupV1Too(t *testing.T) {
	dir := t.TempDir()
	v1 := filepath.Join(dir, "memory")
	_ = os.MkdirAll(v1, 0o700)
	_ = os.WriteFile(filepath.Join(v1, "memory.limit_in_bytes"), []byte("1073741824\n"), 0o600)
	_ = os.WriteFile(filepath.Join(v1, "memory.usage_in_bytes"), []byte("629145600\n"), 0o600)
	_ = os.WriteFile(filepath.Join(v1, "memory.stat"), []byte("cache 1\ntotal_inactive_file 104857600\n"), 0o600)
	if lim, used := memoryFrom(dir, "/nonexistent"); lim != 1024 || used != 500 {
		t.Fatalf("got %d %d", lim, used)
	}
	_ = os.WriteFile(filepath.Join(v1, "memory.limit_in_bytes"), []byte("9223372036854771712\n"), 0o600)
	if lim, _ := memoryFrom(dir, "/nonexistent"); lim != 0 {
		t.Fatalf("no limit in v1 is no limit: %d", lim)
	}
}

// Starts that run at the same time count against MaxProcesses before their process exists
// (review of PR #906): the check and the insert are apart, with the start in between.
func TestConcurrentStartsStayWithinMaxProcesses(t *testing.T) {
	f := setup(t)
	gate := make(chan struct{})
	var entered sync.WaitGroup
	inner := f.srv.opts.Start
	var innerMu sync.Mutex // the fixture's starter appends to a slice
	f.srv.opts.Start = func(ctx context.Context, bin string, args []string, dir string, out io.Writer) (proc.Process, error) {
		entered.Done()
		<-gate
		innerMu.Lock()
		defer innerMu.Unlock()
		return inner(ctx, bin, args, dir, out)
	}
	n := MaxProcesses + 1
	ports := make([]int, n)
	for i := range ports {
		p, err := f.client.FreePort()
		if err != nil {
			t.Fatal(err)
		}
		ports[i] = p
	}
	key := nodeKey(t)
	entered.Add(MaxProcesses)
	errs := make(chan error, n)
	for _, port := range ports {
		go func() {
			_, err := f.client.Starter()(context.Background(), f.bin, f.args(port, key), "", io.Discard)
			errs <- err
		}()
	}
	refused := 0
	// MaxProcesses starts wait in the starter; the one more is refused while they wait
	select {
	case err := <-errs:
		if err == nil || !strings.Contains(err.Error(), "servers already") {
			t.Fatalf("the start past the cap: %v", err)
		}
		refused++
	case <-time.After(5 * time.Second):
		t.Fatal("no start was refused while the cap was taken by starts in flight")
	}
	entered.Wait()
	close(gate)
	for range MaxProcesses {
		if err := <-errs; err != nil {
			t.Fatalf("a start within the cap: %v", err)
		}
	}
	if refused != 1 {
		t.Fatalf("refused %d", refused)
	}
}

// fakeListener is a listener on a port the test names; nothing is bound.
type fakeListener struct {
	net.Listener
	port int
}

func (l fakeListener) Addr() net.Addr { return &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1), Port: l.port} }
func (l fakeListener) Close() error   { return nil }

// The system names a port again as soon as nothing listens on it: the part must not hand out one
// that another start still has, from the hand-out until its server is gone (#586).
func TestAPortIsHandedOutToOneStartOnly(t *testing.T) {
	f := setup(t)
	var named []int // what the system names next
	f.srv.listen = func() (net.Listener, error) {
		if len(named) == 0 {
			return nil, errors.New("no port left")
		}
		p := named[0]
		named = named[1:]
		return fakeListener{port: p}, nil
	}
	want := func(when string, port int, names ...int) {
		t.Helper()
		named = names
		if got, err := f.client.FreePort(); err != nil || got != port {
			t.Fatalf("%s: got port %d (%v), want %d", when, got, err, port)
		}
	}
	entered, gate := make(chan struct{}), make(chan struct{})
	f.srv.opts.Start = func(context.Context, string, []string, string, io.Writer) (proc.Process, error) {
		close(entered)
		<-gate
		return &fakeServer{srv: &http.Server{}, done: make(chan struct{})}, nil // has not bound its port
	}

	want("the first", 40001, 40001)
	want("handed out, not started", 40002, 40001, 40001, 40002)

	type result struct {
		p   proc.Process
		err error
	}
	started := make(chan result, 1)
	key := nodeKey(t)
	go func() {
		p, err := f.client.Starter()(context.Background(), f.bin, f.args(40001, key), "", io.Discard)
		started <- result{p, err}
	}()
	select {
	case <-entered:
	case r := <-started:
		t.Fatalf("the start ended early: %v", r.err)
	}
	want("start in flight", 40003, 40001, 40003)
	close(gate)
	r := <-started
	if r.err != nil {
		t.Fatal(r.err)
	}
	want("server running, port not bound yet", 40004, 40001, 40004)

	if err := r.p.Stop(time.Second); err != nil {
		t.Fatal(err)
	}
	<-r.p.Done() // the node has seen the end
	want("server gone", 40001, 40001)
}

// A start that fails gives its port back, and a search that finds no port ends with an error, keeps
// nothing open and does not block the next one.
func TestAPortComesBackAfterAFailedStartOrSearch(t *testing.T) {
	f := setup(t)
	open, left := 0, 0 // listeners not closed yet; how many more the system gives
	f.srv.listen = func() (net.Listener, error) {
		if left == 0 {
			return nil, errors.New("no port left")
		}
		left--
		open++
		return countedListener{fakeListener{port: 40001}, &open}, nil
	}
	f.srv.opts.Start = func(context.Context, string, []string, string, io.Writer) (proc.Process, error) {
		return nil, errors.New("does not run")
	}
	key := nodeKey(t)
	for _, when := range []string{"the first", "after a failed start"} {
		left = 1
		if got, err := f.client.FreePort(); err != nil || got != 40001 {
			t.Fatalf("%s: got port %d (%v)", when, got, err)
		}
		left = 3 // the system has only the port that is handed out
		if got, err := f.client.FreePort(); err == nil || !strings.Contains(err.Error(), "no port left") {
			t.Fatalf("%s: got port %d (%v) with none left", when, got, err)
		}
		if open != 0 {
			t.Fatalf("%s: %d listeners stay open", when, open)
		}
		if _, err := f.client.Starter()(context.Background(), f.bin, f.args(40001, key), "", io.Discard); err == nil ||
			!strings.Contains(err.Error(), "does not run") {
			t.Fatalf("%s: the start: %v", when, err)
		}
	}
}

// countedListener counts down when it is closed.
type countedListener struct {
	fakeListener
	open *int
}

func (l countedListener) Close() error { *l.open--; return nil }

// skipOffLinux: the part runs only in a Linux container and runner.part is a unix:///path socket;
// a Windows node never drives one (its temp paths are no such URL, and bind fails on long ones).
func skipOffLinux(t *testing.T) {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("the model-runner part runs in a Linux container only")
	}
}
