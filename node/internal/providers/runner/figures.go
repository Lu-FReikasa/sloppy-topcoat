package runner

import (
	"encoding/json"
	"os"
	"path/filepath"
)

// Figures measured at a load and wanted again at the next one, as one small file per kind in the
// data dir ({"model": MB}), so they outlast a restart of the node.

// vramFile holds the device memory of the last load per model, without its expert cache.
const vramFile = "memfit-device.json"

// deviceMB is the device memory the last load of model took without its expert cache (0 = never
// measured).
func (l *LlamaServer) deviceMB(model string) int64 {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.loadDeviceLocked()
	return l.vramMB[model]
}

// setDeviceMB remembers the device memory of a load of model.
func (l *LlamaServer) setDeviceMB(model string, mb int64) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.loadDeviceLocked()
	if l.vramMB[model] == mb {
		return
	}
	l.vramMB[model] = mb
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
