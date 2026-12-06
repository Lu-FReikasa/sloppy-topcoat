package runner

import (
	"context"
	"errors"
	"path/filepath"
	"sync/atomic"
	"testing"

	"topcoat/node/internal/memfit"
	"topcoat/node/internal/providers/sysinfo"
)

// moveSys is a SysInfo whose used RAM a test changes between loads.
type moveSys struct{ total, used atomic.Int64 }

func (s *moveSys) Info(context.Context) (sysinfo.Info, error) {
	return sysinfo.Info{RAMTotalMB: s.total.Load(), RAMUsedMB: s.used.Load()}, nil
}

// An illustrative llama.cpp log of a CPU load of an MXFP4 MoE in the format llama.cpp prints. The
// sizes are made up to match #488 (weights about 11.5 GB, the load took about 5.4 GB more than the
// estimate); no buffer log of that load exists.
const repackLog = `load_tensors: loading model tensors, this can take a while... (mmap = true)
load_tensors:   CPU_Mapped model buffer size = 11536.18 MiB
load_tensors:   CPU_REPACK model buffer size =  5412.00 MiB
llama_kv_cache:        CPU KV buffer size =  1536.00 MiB
sched_reserve:        CPU compute buffer size =   398.38 MiB
`

func TestRepackBuffersAreReadFromTheLog(t *testing.T) {
	for _, c := range []struct {
		log    string
		want   int64
		wantOK bool
	}{
		{repackLog, 5412, true},
		{"load_tensors:   AMX model buffer size = 100.25 MiB\nload_tensors: CPU_KLEIDIAI model buffer size = 50.00 MiB\n", 150, true},
		// mapped weights and device buffers are no repack
		{"load_tensors:   CPU_Mapped model buffer size = 11536.18 MiB\nload_tensors: CUDA0 model buffer size = 4403.49 MiB\n", 0, true},
		// load_tensors cut off the 64 KiB tail: the log says nothing about repacking
		{"srv  log_server_r: request: GET /health 127.0.0.1 200\n", 0, false},
	} {
		if got, ok := repackBuffersMB(c.log); got != c.want || ok != c.wantOK {
			t.Errorf("repackBuffersMB(%.40q) = %d, %v; want %d, %v", c.log, got, ok, c.want, c.wantOK)
		}
	}
}

// A CPU load whose kept log no longer holds the load_tensors lines must not forget the figure.
func TestACutLogKeepsTheRememberedRepack(t *testing.T) {
	fs := &fakeStarter{log: "main: server is listening on http://127.0.0.1\n"}
	l, data := newTestServer(t, "cpu", fs)
	sparseModel(t, filepath.Join(data, "models"), "oss.gguf", 64<<20)
	l.setRepackMB("oss", 5412)
	if _, err := l.Load(context.Background(), "oss", LoadOptions{ContextLength: 4096}); err != nil {
		t.Fatal(err)
	}
	if got := l.repackMB("oss"); got != 5412 {
		t.Fatalf("remembered %d MB after a load with a cut log, want 5412", got)
	}
}

// #488: on the CPU backend llama.cpp holds repacked weights next to the mapped GGUF; the guard
// let a load through that took ~6 GB more than estimated. After one CPU load the runner knows the
// repacked size of that model, keeps it across a restart and counts it at the next check.
func TestTheGuardCountsTheRepackedWeightsOfTheLastCPULoad(t *testing.T) {
	const fileMB = 11549
	sys := &moveSys{}
	sys.total.Store(32768)
	sys.used.Store(7600)
	fs := &fakeStarter{log: repackLog}
	l, data := newTestServer(t, "cpu", fs, func(o *LlamaServerOptions) { o.SysInfo = sys })
	sparseModel(t, filepath.Join(data, "models"), "oss.gguf", fileMB<<20)
	if l.repackMB("oss") != 0 {
		t.Fatal("nothing measured yet")
	}
	if _, err := l.Load(context.Background(), "oss", LoadOptions{ContextLength: 4096}); err != nil {
		t.Fatal(err)
	}
	if got := l.repackMB("oss"); got != 5412 {
		t.Fatalf("remembered %d MB, want 5412", got)
	}
	if err := l.Unload(context.Background(), "oss"); err != nil {
		t.Fatal(err)
	}

	// free RAM that holds the old estimate plus the reserve, but not the repacked weights too
	base := memfit.Estimate(memfit.Model{FileBytes: fileMB << 20, Context: 4096, Slots: 1}).SystemMB
	reserve := memfit.AutoReserveMB(32768)
	sys.used.Store(32768 - (base + reserve + 1000))

	// a restarted runner on the same data dir
	l2 := NewLlamaServer(LlamaServerOptions{
		DataDir: data, Backend: "cpu", Release: "b1", Threads: 6,
		Installer: installed(t, data, "cpu"), Start: fs.start, SysInfo: sys,
		PollInterval: l.opts.PollInterval, ReadyTimeout: l.opts.ReadyTimeout,
	})
	t.Cleanup(func() { l2.Close(context.Background()) })
	waitHealthy(t, l2)
	_, err := l2.Load(context.Background(), "oss", LoadOptions{ContextLength: 4096})
	var short *MemoryShortfall
	if !errors.As(err, &short) || !errors.Is(err, ErrInsufficientMemory) {
		t.Fatalf("got %v, want a refusal that counts the repacked weights", err)
	}
	if short.NeedMB != base+5412 || short.ReserveMB != reserve || short.MissingMB() != 5412-1000 {
		t.Fatalf("shortfall %+v (base %d)", short, base)
	}
}
