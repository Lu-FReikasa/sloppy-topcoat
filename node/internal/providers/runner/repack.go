package runner

import (
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
)

// Weight buffers of a CPU load beyond the file (#488, #795). On the CPU backend llama.cpp keeps
// the tensors of the default buffer type in the mapped GGUF (CPU_Mapped) and copies the ones it
// can repack (CPU_REPACK, AMX, KleidiAI buffer types) into buffers of their own. load_tensors
// wraps only the file regions of the default buffer type (get_mapping_ranges skips the regions
// other contexts own), so the repacked tensors are not mapped a second time: the mapped and the
// repacked buffers together are about the file, and the file pages a repack was read from are
// clean page cache the OS can drop. #488 counted the repacked buffers on top of the whole file,
// twice for an MXFP4 MoE whose weights are mostly repacked (a 32 GB laptop could no longer load
// a 20B MoE it ran before). The runner now reads all host weight buffers from the llama-server log
// after a CPU load and remembers what they held beyond the file, per model; the memory guard
// counts that at the next CPU load of the model. The figures live in
// <data dir>/memfit-host-extra.json, so they outlast a restart.
//
// UNVERIFIED on real hardware: the buffer names and the "model buffer size" line follow the
// llama.cpp log format and load_tensors; no buffer log of a real CPU load has been compared with
// the process's private memory yet.

// hostBufRe matches the host buffers that hold weights on the CPU backend, e.g.
//
//	load_tensors:   CPU_Mapped model buffer size =  1867.21 MiB
//	load_tensors:   CPU_REPACK model buffer size =  9682.00 MiB
var hostBufRe = regexp.MustCompile(`\b(?:CPU_Mapped|CPU_REPACK|CPU_AARCH64|CPU_KLEIDIAI|AMX|CPU)\s+model buffer size\s*=\s*([0-9.]+)\s*MiB`)

// modelBufRe matches any weight buffer line of load_tensors: the log still holds that part.
var modelBufRe = regexp.MustCompile(`model buffer size\s*=`)

// hostBuffersMB sums the host weight buffers of a llama-server log. ok is false when the log
// holds no weight buffer line at all (the runner keeps only the log's last 64 KiB, so a verbose
// start can push load_tensors out): then the log says nothing about them, and a figure measured
// earlier must stay.
func hostBuffersMB(log string) (mb int64, ok bool) {
	if !modelBufRe.MatchString(log) {
		return 0, false
	}
	var sum float64
	for _, m := range hostBufRe.FindAllStringSubmatch(log, -1) {
		if v, err := strconv.ParseFloat(m[1], 64); err == nil {
			sum += v
		}
	}
	return int64(sum + 0.5), true
}

// extraHostMB is what the host weight buffers of a CPU load held beyond the file (fileBytes), or
// ok false when the log does not say.
func extraHostMB(log string, fileBytes int64) (mb int64, ok bool) {
	held, ok := hostBuffersMB(log)
	if !ok {
		return 0, false
	}
	return max(held-(fileBytes+(1<<20)-1)>>20, 0), true
}

// repackFile holds the figures per model. Before #795 memfit-repack.json held the whole repacked
// buffers, which counted those weights twice; that file is left alone and no longer read.
const repackFile = "memfit-host-extra.json"

// repackMB is what the weight buffers of the last CPU load of model held beyond the file (0 =
// nothing, or never measured).
func (l *LlamaServer) repackMB(model string) int64 {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.loadRepackLocked()
	return l.repack[model]
}

// setRepackMB remembers what the weight buffers of a CPU load of model held beyond the file (0
// forgets a figure: the buffers fit into the file's size).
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
		l.log.Warn("save weight buffer sizes", "err", err)
		return
	}
	if err := os.Rename(tmp, path); err != nil {
		l.log.Warn("save weight buffer sizes", "err", err)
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
