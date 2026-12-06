package runner

import (
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
)

// Repacked weights on the CPU backend (#488). llama.cpp copies the weights it can repack for the
// CPU (CPU_REPACK, AMX, KleidiAI buffer types) into buffers of their own while the GGUF stays
// mapped, so on a CPU load part of the weights is held twice. memfit's estimate does not know
// that in advance; the runner reads those buffer sizes from the llama-server log after a CPU load
// and remembers them per model, and the memory guard counts them for the next CPU load of that
// model. The figures live in <data dir>/memfit-repack.json, so they outlast a restart.
//
// UNVERIFIED on real hardware: the buffer names and the "model buffer size" line follow the
// llama.cpp log format; one live load (an MoE on a 32 GB laptop, CPU backend) took about 5.4 GB
// more than the estimate, which fits repacked weights, but no buffer log of that load exists.

// repackBufRe matches the host buffers that hold repacked copies of weights, e.g.
//
//	load_tensors:   CPU_REPACK model buffer size =  5412.00 MiB
var repackBufRe = regexp.MustCompile(`\b(?:CPU_REPACK|CPU_AARCH64|CPU_KLEIDIAI|AMX)\s+model buffer size\s*=\s*([0-9.]+)\s*MiB`)

// modelBufRe matches any weight buffer line of load_tensors: the log still holds that part.
var modelBufRe = regexp.MustCompile(`model buffer size\s*=`)

// repackBuffersMB sums the repacked weight buffers of a llama-server log. ok is false when the
// log holds no weight buffer line at all (the runner keeps only the log's last 64 KiB, so a
// verbose start can push load_tensors out): then the log says nothing about repacking, and a
// figure measured earlier must stay.
func repackBuffersMB(log string) (mb int64, ok bool) {
	if !modelBufRe.MatchString(log) {
		return 0, false
	}
	var sum float64
	for _, m := range repackBufRe.FindAllStringSubmatch(log, -1) {
		if v, err := strconv.ParseFloat(m[1], 64); err == nil {
			sum += v
		}
	}
	return int64(sum + 0.5), true
}

const repackFile = "memfit-repack.json"

// repackMB is what the last CPU load of model repacked (0 = never measured).
func (l *LlamaServer) repackMB(model string) int64 {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.loadRepackLocked()
	return l.repack[model]
}

// setRepackMB remembers the repacked buffers of a CPU load of model (0 forgets a figure: the
// llama.cpp build no longer repacks it).
func (l *LlamaServer) setRepackMB(model string, mb int64) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.loadRepackLocked()
	if l.repack[model] == mb {
		return
	}
	if mb > 0 {
		l.repack[model] = mb
	} else {
		delete(l.repack, model)
	}
	if l.opts.DataDir == "" {
		return
	}
	data, err := json.Marshal(l.repack)
	if err != nil {
		return
	}
	path := filepath.Join(l.opts.DataDir, repackFile)
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, data, 0o600); err != nil {
		l.log.Warn("save repacked buffer sizes", "err", err)
		return
	}
	if err := os.Rename(tmp, path); err != nil {
		l.log.Warn("save repacked buffer sizes", "err", err)
	}
}

func (l *LlamaServer) loadRepackLocked() {
	if l.repack != nil {
		return
	}
	l.repack = map[string]int64{}
	if l.opts.DataDir == "" {
		return
	}
	data, err := os.ReadFile(filepath.Join(l.opts.DataDir, repackFile))
	if err != nil {
		return
	}
	var m map[string]int64
	if json.Unmarshal(data, &m) != nil {
		return // a broken file: measured again at the next load
	}
	for k, v := range m {
		if v > 0 {
			l.repack[k] = v
		}
	}
}
