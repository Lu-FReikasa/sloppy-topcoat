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
// can repack (CPU_REPACK, AMX, KleidiAI buffer types) into buffers of their own. The file pages a
// repack was read from are clean page cache the OS can drop, so the weights need about the file's
// size, plus only what a repacked layout is larger than the same tensors in the file. #488 counted
// the whole repacked buffer on top of the file, twice for an MXFP4 MoE whose weights are mostly
// repacked (a 32 GB laptop could no longer load a 20B MoE it ran before).
//
// The log cannot say that growth by subtracting the file from the sum of all buffers: the
// CPU_Mapped buffer spans the file from its first to its last default-type tensor
// (llama_model_loader::get_mapping_range), and in a GGUF whose layers each hold both kinds that is
// nearly the whole file, repacked tensors included. So the rule goes by buffer type, from the
// buffer types' get_alloc_size in the pinned llama.cpp (b11223):
//   - CPU_REPACK (CPU_AARCH64 in older builds) allocates exactly ggml_nbytes of each tensor, the
//     size it has in the file: nothing beyond the file.
//   - AMX and KleidiAI lay some types out with extra data (row sums, kernel slots); the log does
//     not say how much, so their whole buffer counts, as #488 did (conservative).
//
// The runner reads those buffers from the llama-server log after a CPU load and remembers them per
// model; the memory guard counts them at the next CPU load of the model. The figures live in
// <data dir>/memfit-host-extra.json, so they outlast a restart.
//
// UNVERIFIED on real hardware: the buffer names and the "model buffer size" line follow the
// llama.cpp log format and load_tensors; no buffer log of a real CPU load has been compared with
// the process's private memory yet.

// growBufRe matches the host weight buffers whose layout can be larger than the file, e.g.
//
//	load_tensors:   AMX model buffer size =  412.00 MiB
var growBufRe = regexp.MustCompile(`\b(?:AMX|CPU_KLEIDIAI)\s+model buffer size\s*=\s*([0-9.]+)\s*MiB`)

// modelBufRe matches any weight buffer line of load_tensors: the log still holds that part.
var modelBufRe = regexp.MustCompile(`model buffer size\s*=`)

// extraHostMB is what the host weight buffers of a CPU load may hold beyond the file. ok is false
// when the log holds no weight buffer line at all (the runner keeps only the log's last 64 KiB, so
// a verbose start can push load_tensors out): then the log says nothing about them, and a figure
// measured earlier must stay.
func extraHostMB(log string) (mb int64, ok bool) {
	if !modelBufRe.MatchString(log) {
		return 0, false
	}
	var sum float64
	for _, m := range growBufRe.FindAllStringSubmatch(log, -1) {
		if v, err := strconv.ParseFloat(m[1], 64); err == nil {
			sum += v
		}
	}
	return int64(sum + 0.5), true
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
