package runner

import (
	"context"
	"net"
	"net/http"
	"path/filepath"
	"runtime"
	"testing"
	"time"

	"topcoat/node/internal/modelrunner"
)

// TestALoadRunsInTheModelRunnerPart drives the runner in remote mode (#845) against a real part
// whose servers are the fake llama-servers: the options the runner builds pass the part's
// allow-list, the log arrives for the memory figures, and the gateway reaches the server through
// the part's socket.
func TestALoadRunsInTheModelRunnerPart(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("the model-runner part runs in a Linux container only; runner.part is a unix:///path socket")
	}
	fs := &fakeStarter{log: cudaLog}
	var client *modelrunner.Client
	var part *modelrunner.Server
	l, data := newTestServer(t, "cpu", fs, func(o *LlamaServerOptions) {
		sock := filepath.Join(t.TempDir(), "mr.sock")
		var err error
		part, err = modelrunner.New(modelrunner.Options{
			RuntimeRoot: filepath.Join(o.DataDir, "runtime"), ModelRoots: []string{filepath.Join(o.DataDir, "models")},
			KeyDir: t.TempDir(), Start: fs.start, Memory: func() (int64, int64) { return 8192, 1024 },
		})
		if err != nil {
			t.Fatal(err)
		}
		ln, err := net.Listen("unix", sock)
		if err != nil {
			t.Fatal(err)
		}
		hs := &http.Server{Handler: part.Handler(), ReadHeaderTimeout: time.Second}
		go func() { _ = hs.Serve(ln) }()
		t.Cleanup(func() { part.KillAll(); _ = hs.Close() })
		client, err = modelrunner.NewClient("unix://" + sock)
		if err != nil {
			t.Fatal(err)
		}
		client.PollInterval = 5 * time.Millisecond
		o.Start, o.FreePort, o.NoBench = client.Starter(), client.FreePort, true
		o.HTTPClient = client.HTTPClient(3*time.Second, 0)
		o.ProxyClient = client.HTTPClient(0, time.Minute)
	})
	writeModel(t, filepath.Join(data, "models"), "m.gguf", 10)
	ctx := context.Background()
	lm, err := l.Load(ctx, "m", LoadOptions{ContextLength: 4096})
	if err != nil {
		t.Fatal(err)
	}
	if lm.ContextLength != 4096 || lm.RAMUsedMB != 321 {
		t.Fatalf("the part's log and memory did not arrive: %+v", lm)
	}
	target, err := l.ProxyTarget(ctx, "m")
	if err != nil {
		t.Fatal(err)
	}
	resp, err := target.Client.Get(target.BaseURL + "/health")
	if err != nil {
		t.Fatal(err)
	}
	_ = resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("health through the part: %d", resp.StatusCode)
	}
	if _, err := l.BenchTarget(ctx); err == nil {
		t.Fatal("no benchmark in remote mode")
	}
	if err := l.Unload(ctx, "m"); err != nil {
		t.Fatal(err)
	}
	select {
	case <-fs.started[0].done:
	case <-time.After(5 * time.Second):
		t.Fatal("the server in the part was not stopped")
	}
}
