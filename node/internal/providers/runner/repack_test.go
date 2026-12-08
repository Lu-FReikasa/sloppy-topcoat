package runner

import (
	"context"
	"errors"
	"os"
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

// An illustrative llama.cpp log of a CPU load of an MXFP4 MoE in the format llama.cpp prints (#795:
// the repacked buffer as the laptop node measured it). CPU_Mapped spans the file from its first to
// its last default-type tensor, so in a file whose layers hold both kinds it is nearly the whole
// file, the repacked tensors included. No full buffer log of a real load exists yet.
const repackLog = `load_tensors: loading model tensors, this can take a while... (mmap = true)
load_tensors:   CPU_Mapped model buffer size = 11536.18 MiB
load_tensors:   CPU_REPACK model buffer size =  9682.00 MiB
llama_kv_cache:        CPU KV buffer size =  1536.00 MiB
sched_reserve:        CPU compute buffer size =   398.38 MiB
`

// The same load on a CPU with AMX: its buffer may be larger than the tensors in the file.
const amxLog = `load_tensors:   CPU_Mapped model buffer size = 11536.18 MiB
load_tensors:          AMX model buffer size =   412.00 MiB
`

const repackFileMB = 11549

func TestWeightBuffersBeyondTheFileAreReadFromTheLog(t *testing.T) {
	for _, c := range []struct {
		log    string
		want   int64
		wantOK bool
	}{
		// #795: CPU_REPACK allocates ggml_nbytes, the tensors' size in the file: nothing on top
		{repackLog, 0, true},
		{"load_tensors:  CPU_AARCH64 model buffer size = 5412.00 MiB\n", 0, true},
		// AMX and KleidiAI layouts can be larger; the log does not say how much, so all of it counts
		{amxLog, 412, true},
		{"load_tensors:   AMX model buffer size = 100.25 MiB\nload_tensors: CPU_KLEIDIAI model buffer size = 50.00 MiB\n", 150, true},
		// a load without mmap, device buffers, the KV cache and compute buffers add nothing
		{"load_tensors:          CPU model buffer size = 4096.00 MiB\nload_tensors: CUDA0 model buffer size = 4403.49 MiB\nllama_kv_cache: CPU KV buffer size = 1536.00 MiB\n", 0, true},
		// load_tensors cut off the 64 KiB tail: the log says nothing about them
		{"srv  log_server_r: request: GET /health 127.0.0.1 200\n", 0, false},
	} {
		if got, ok := extraHostMB(c.log); got != c.want || ok != c.wantOK {
			t.Errorf("extraHostMB(%.40q) = %d, %v; want %d, %v", c.log, got, ok, c.want, c.wantOK)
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

// #488/#795: after one CPU load the runner knows what the model's weight buffers held beyond the
// file, keeps it across a restart and counts it at the next check.
func TestTheGuardCountsTheWeightBuffersBeyondTheFileOfTheLastCPULoad(t *testing.T) {
	const fileMB = repackFileMB
	sys := &moveSys{}
	sys.total.Store(32768)
	sys.used.Store(7600)
	fs := &fakeStarter{log: amxLog}
	l, data := newTestServer(t, "cpu", fs, func(o *LlamaServerOptions) { o.SysInfo = sys })
	sparseModel(t, filepath.Join(data, "models"), "oss.gguf", fileMB<<20)
	if l.repackMB("oss") != 0 {
		t.Fatal("nothing measured yet")
	}
	if _, err := l.Load(context.Background(), "oss", LoadOptions{ContextLength: 4096}); err != nil {
		t.Fatal(err)
	}
	if got := l.repackMB("oss"); got != 412 {
		t.Fatalf("remembered %d MB, want 412", got)
	}
	if err := l.Unload(context.Background(), "oss"); err != nil {
		t.Fatal(err)
	}

	// free RAM that holds the estimate of the file plus the reserve, but not the 412 MB on top
	base := memfit.Estimate(memfit.Model{FileBytes: fileMB << 20, Context: 4096, Slots: 1}).SystemMB
	reserve := memfit.AutoReserveMB(32768)
	sys.used.Store(32768 - (base + reserve + 300))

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
		t.Fatalf("got %v, want a refusal that counts the buffers beyond the file", err)
	}
	if short.NeedMB != base+412 || short.ReserveMB != reserve || short.MissingMB() != 412-300 {
		t.Fatalf("shortfall %+v (base %d)", short, base)
	}
}

// #795: a figure #488 kept counted the whole repacked buffer on top of the file (9682 MB for an
// 11549 MB MXFP4 MoE) and refused every load of the model on a 32 GB laptop that ran it before.
// That file is no longer read, and the same log no longer yields such a figure.
func TestAFigureOfTheOldRepackRuleNoLongerRefusesALoad(t *testing.T) {
	const fileMB = repackFileMB
	sys := &moveSys{}
	sys.total.Store(31888)
	sys.used.Store(31888 - 24363) // the laptop's free RAM when it refused the load
	fs := &fakeStarter{log: repackLog}
	l, data := newTestServer(t, "cpu", fs, func(o *LlamaServerOptions) { o.SysInfo = sys })
	sparseModel(t, filepath.Join(data, "models"), "oss.gguf", fileMB<<20)
	if err := os.WriteFile(filepath.Join(data, "memfit-repack.json"), []byte(`{"oss":9682}`), 0o600); err != nil {
		t.Fatal(err)
	}
	if got := l.repackMB("oss"); got != 0 {
		t.Fatalf("read %d MB from the old file, want 0", got)
	}
	if _, err := l.Load(context.Background(), "oss", LoadOptions{ContextLength: 4096}); err != nil {
		t.Fatalf("refused: %v", err)
	}
	// and the load's own log (CPU_REPACK) puts nothing on top for the next one
	if got := l.repackMB("oss"); got != 0 {
		t.Fatalf("remembered %d MB, want 0", got)
	}
}
