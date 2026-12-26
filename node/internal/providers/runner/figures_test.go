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

// A settings change builds a new runner on the same data dir. What the model needed with the old
// settings says nothing about the new ones; back on the old ones it counts again.
func TestAFigureCountsOnlyForTheSettingsItWasMeasuredWith(t *testing.T) {
	few, all := 10, 99
	card := gpuList{{Index: 0, Vendor: "nvidia", VRAMTotalMB: 8000}}
	data := ""
	load := func(mb ModelBackend, deviceMB string) string {
		t.Helper()
		fs := &fakeStarter{log: "load_tensors:        CUDA0 model buffer size =  " + deviceMB + " MiB\n"}
		l, dir := newTestServer(t, "vulkan", fs, func(o *LlamaServerOptions) {
			o.GPU = card
			o.ModelBackends = map[string]ModelBackend{"m": mb}
			if data != "" {
				o.DataDir = data
			}
		})
		if data == "" {
			data = dir
			sparseModel(t, filepath.Join(data, "models"), "m.gguf", 1<<20)
		}
		if _, err := l.Load(context.Background(), "m", LoadOptions{ContextLength: 4096}); err != nil {
			t.Fatal(err)
		}
		if err := l.Unload(context.Background(), "m"); err != nil {
			t.Fatal(err)
		}
		got, _ := argOf(fs.started[0].args, "--moe-cache-mib")
		return got
	}
	load(ModelBackend{}, "7000.00") // fills the card
	for _, c := range []struct {
		name     string
		settings ModelBackend
		deviceMB string
		want     string
	}{
		{"experts moved to RAM", ModelBackend{NCPUMoe: &few, MoECacheMiB: 4000}, "5000.00", "4000"},
		{"more experts moved", ModelBackend{NCPUMoe: &all, MoECacheMiB: 4000}, "2800.00", "4000"},
		{"a smaller KV cache", ModelBackend{NCPUMoe: &all, KVCacheType: "q8_0", MoECacheMiB: 4000}, "2600.00", "4000"},
		{"only the cache size changed", ModelBackend{NCPUMoe: &all, MoECacheMiB: 6000}, "2800.00", "4688"},
		{"back to few experts", ModelBackend{NCPUMoe: &few, MoECacheMiB: 4000}, "5000.00", "2488"},
	} {
		if got := load(c.settings, c.deviceMB); got != c.want {
			t.Errorf("%s: asks for a cache of %q, want %q", c.name, got, c.want)
		}
	}
}

// The node's own backend and the margin --fit leaves free are settings too, though they are not in
// the model's entry.
func TestAFigureCountsOnlyForTheNodeSettingsItWasMeasuredWith(t *testing.T) {
	data := ""
	load := func(backend string, marginMB int64, mb ModelBackend, deviceMB string) string {
		t.Helper()
		fs := &fakeStarter{log: "load_tensors:        CUDA0 model buffer size =  " + deviceMB + " MiB\n"}
		l, dir := newTestServer(t, backend, fs, func(o *LlamaServerOptions) {
			o.GPU = gpuList{{Index: 0, Vendor: "nvidia", VRAMTotalMB: 8000}}
			o.ModelBackends = map[string]ModelBackend{"m": mb}
			o.FitMarginMB = marginMB
			if data != "" {
				o.DataDir = data
			}
		})
		if data == "" {
			data = dir
			sparseModel(t, filepath.Join(data, "models"), "m.gguf", 1<<20)
		}
		if _, err := l.Load(context.Background(), "m", LoadOptions{ContextLength: 4096}); err != nil {
			t.Fatal(err)
		}
		if err := l.Unload(context.Background(), "m"); err != nil {
			t.Fatal(err)
		}
		got, _ := argOf(fs.started[0].args, "--moe-cache-mib")
		return got
	}
	moe := 99
	fit, offload := ModelBackend{MoECacheMiB: 4000}, ModelBackend{NCPUMoe: &moe, MoECacheMiB: 4000}
	named := offload
	named.Backend = "cuda"
	for _, c := range []struct {
		name     string
		backend  string
		marginMB int64
		settings ModelBackend
		deviceMB string
		want     string
	}{
		{"fit fills the card", "vulkan", 0, fit, "6900.00", "4000"},
		{"fit leaves room for the cache", "vulkan", 5000, fit, "3000.00", "4000"},
		{"the larger margin again", "vulkan", 5000, fit, "3000.00", "4000"},
		{"the first margin again", "vulkan", 0, fit, "6900.00", "588"},
		{"an expert offload", "vulkan", 0, offload, "5000.00", "4000"},
		{"the margin means nothing without fit", "vulkan", 5000, offload, "5000.00", "2488"},
		{"another node backend", "cuda", 0, offload, "4500.00", "4000"},
		{"the same backend named for the model", "cuda", 0, named, "4500.00", "2988"},
	} {
		if got := load(c.backend, c.marginMB, c.settings, c.deviceMB); got != c.want {
			t.Errorf("%s: asks for a cache of %q, want %q", c.name, got, c.want)
		}
	}
}
