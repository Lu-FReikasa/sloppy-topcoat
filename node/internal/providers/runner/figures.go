package runner

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// Figures measured at a load and wanted again at the next one, as one small file per kind in the
// data dir ({"key": MB}), so they outlast a restart of the node and a change of the runner's
// config, which builds a new runner.

// vramFile holds the device memory of the last load per model and placement (deviceKey), without
// its expert cache.
const vramFile = "memfit-device.json"

// deviceKey names a model together with the settings that decide how much of it sits on the device.
// A figure counts only for the settings it was measured with: a model that filled the card before
// its experts moved to RAM would otherwise lose its expert cache at the first load after that.
func (l *LlamaServer) deviceKey(model string) string {
	mb := l.opts.ModelBackends[model]
	var b strings.Builder
	backend, gpuLayers := l.backendFor(model) // the node's own backend counts too
	b.WriteString(model + "|backend=" + backend)
	if gpuLayers != nil {
		fmt.Fprintf(&b, "|gpu_layers=%d", *gpuLayers)
	}
	if mb.NCPUMoe != nil {
		fmt.Fprintf(&b, "|n_cpu_moe=%d", *mb.NCPUMoe)
	}
	if gpuLayers == nil && mb.NCPUMoe == nil && l.opts.FitMarginMB > 0 {
		// only --fit, which picks the layers itself, looks at the margin
		fmt.Fprintf(&b, "|fit_margin_mb=%d", l.opts.FitMarginMB)
	}
	if mb.KVCacheType != "" {
		b.WriteString("|kv_cache_type=" + mb.KVCacheType)
	}
	if len(mb.CPUTensors) > 0 {
		fmt.Fprintf(&b, "|cpu_tensors=%q", mb.CPUTensors)
	}
	return b.String()
}

// deviceMB is the device memory the last load of model with its present settings took without its
// expert cache (0 = never measured).
func (l *LlamaServer) deviceMB(model string) int64 {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.loadDeviceLocked()
	return l.vramMB[l.deviceKey(model)]
}

// setDeviceMB remembers the device memory of a load of model with its present settings.
func (l *LlamaServer) setDeviceMB(model string, mb int64) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.loadDeviceLocked()
	key := l.deviceKey(model)
	if l.vramMB[key] == mb {
		return
	}
	l.vramMB[key] = mb
	l.saveFigures(vramFile, l.vramMB)
}

func (l *LlamaServer) loadDeviceLocked() {
	if l.vramMB == nil {
		l.vramMB = l.readFigures(vramFile)
	}
}

// readFigures reads a file of figures. A missing or broken one is empty: measured again at the
// next load.
func (l *LlamaServer) readFigures(file string) map[string]int64 {
	out := map[string]int64{}
	if l.opts.DataDir == "" {
		return out
	}
	data, err := os.ReadFile(filepath.Join(l.opts.DataDir, file))
	if err != nil {
		return out
	}
	var m map[string]int64
	if json.Unmarshal(data, &m) != nil {
		return out
	}
	for k, v := range m {
		if v > 0 {
			out[k] = v
		}
	}
	return out
}

// saveFigures writes a file of figures. A failure costs only the memory of them, never the load.
func (l *LlamaServer) saveFigures(file string, figures map[string]int64) {
	if l.opts.DataDir == "" {
		return
	}
	data, err := json.Marshal(figures)
	if err != nil {
		return
	}
	path := filepath.Join(l.opts.DataDir, file)
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, data, 0o600); err != nil {
		l.log.Warn("save measured model memory", "file", file, "err", err)
		return
	}
	if err := os.Rename(tmp, path); err != nil {
		l.log.Warn("save measured model memory", "file", file, "err", err)
	}
}
