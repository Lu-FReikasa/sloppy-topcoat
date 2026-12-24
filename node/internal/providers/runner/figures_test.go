package runner

import (
	"context"
	"os"
	"path/filepath"
	"testing"
)

// After a restart of the node the first load of a model already knows what the model needs, so its
// expert cache gives way to what runs beside it.
func TestTheFirstLoadAfterARestartFitsItsExpertCache(t *testing.T) {
	const loadLog = "load_tensors:        CUDA0 model buffer size =  2800.00 MiB\n"
	for _, c := range []struct {
		name  string
		spoil string // written over the kept figures before the restart
		want  string
	}{
		{"the kept figure counts", "", "2688"},
		{"a broken file is like none", "{", "4000"},
	} {
		t.Run(c.name, func(t *testing.T) {
			moe, data := 99, ""
			card := gpuList{{Index: 0, Vendor: "nvidia", VRAMTotalMB: 8000}}
			start := func() (*LlamaServer, *fakeStarter) {
				fs := &fakeStarter{log: loadLog}
				l, dir := newTestServer(t, "vulkan", fs, func(o *LlamaServerOptions) {
					o.GPU = card
					o.ModelBackends = map[string]ModelBackend{"m": {NCPUMoe: &moe, MoECacheMiB: 4000}}
					if data != "" {
						o.DataDir = data
					}
				})
				if data == "" {
					data = dir
				}
				return l, fs
			}
			ctx := context.Background()
			l, _ := start()
			sparseModel(t, filepath.Join(data, "models"), "m.gguf", 1<<20)
			if _, err := l.Load(ctx, "m", LoadOptions{ContextLength: 4096}); err != nil {
				t.Fatal(err)
			}
			if err := l.Unload(ctx, "m"); err != nil {
				t.Fatal(err)
			}
			if c.spoil != "" {
				if err := os.WriteFile(filepath.Join(data, vramFile), []byte(c.spoil), 0o600); err != nil {
					t.Fatal(err)
				}
			}

			card[0].VRAMUsedMB = 2000
			l, fs := start()
			if _, err := l.Load(ctx, "m", LoadOptions{ContextLength: 4096}); err != nil {
				t.Fatal(err)
			}
			if got, _ := argOf(fs.started[0].args, "--moe-cache-mib"); got != c.want {
				t.Errorf("the first load after the restart asks for a cache of %q, want %q", got, c.want)
			}
		})
	}
}
