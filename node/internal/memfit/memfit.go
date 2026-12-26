// Package memfit estimates what loading a model costs in system memory and decides whether
// the node has room for it (D27): it refuses a load that would push the machine into swap.
package memfit

import (
	"fmt"

	"topcoat/node/internal/gguf"
)

const mb = 1 << 20

// Model describes one load.
type Model struct {
	// FileBytes is the size of the GGUF file (the weights).
	FileBytes int64
	// Meta is the GGUF metadata; zero if it could not be read (the KV cache is then guessed).
	Meta gguf.Meta
	// Context is the context length (-c), summed over all slots.
	Context int
	// Slots is how many parallel sequences share it (0 = 1); sliding-window layers keep their
	// window once per sequence.
	Slots int
	// GPU is true when layers may be offloaded to a GPU device (not the cpu backend).
	GPU bool
	// Integrated is true when that GPU uses system memory (iGPU / APU): offloaded layers
	// are system memory too.
	Integrated bool
	// FreeVRAMMB is the free dedicated GPU memory of the device the model goes to.
	FreeVRAMMB int64
	// ExtraHostMB is what the weight buffers of the last CPU load of this model may hold beyond the
	// GGUF's size (#795): the AMX / KleidiAI buffers, whose layout can be larger than the tensors in
	// the file. CPU_REPACK allocates the tensors' file size and adds nothing; the file pages a repack
	// was read from are page cache the OS can drop. Measured from the llama-server log of an earlier
	// load; 0 = nothing beyond the file, or not known. Counted on the CPU backend only.
	ExtraHostMB int64
	// KVCacheType is the type of the KV cache (runner.model_backends.<model>.kv_cache_type);
	// "" = f16.
	KVCacheType string
}

// kvScale is the size of a KV cache of the given type against f16, as a fraction: q8_0 stores 32
// values in 34 bytes, q4_0 in 18, f16 in 64.
func kvScale(t string) (num, den int64) {
	switch t {
	case "q8_0":
		return 34, 64
	case "q4_0":
		return 18, 64
	}
	return 1, 1
}

// AutoReserveMB is the RAM that stays free after a load when the config names no reserve: the
// larger of 4 GB and 12 % of the machine's RAM. Measured on a 32 GB laptop: a 7B on the iGPU
// (5.2 GB shared) plus a 30B on the CPU (18.7 GB) left 1.6 GB free, and the desktop of the
// person using the machine needs more than that.
func AutoReserveMB(totalMB int64) int64 {
	return max(4096, totalMB*12/100)
}

// Need is the estimated memory of a load, in MB.
type Need struct {
	WeightsMB  int64
	KVMB       int64
	OverheadMB int64
	// ExtraHostMB is Model.ExtraHostMB where it counts (CPU backend), else 0.
	ExtraHostMB int64
	// SystemMB is the part that lands in system RAM (all of it on the CPU backend and on an
	// iGPU, only what does not fit into the free VRAM on a discrete GPU).
	SystemMB int64
}

// Estimate computes what the load needs. The overhead (compute buffers, tokenizer, the
// server itself) is a heuristic: 300 MB plus 2 % of the weights, checked against a
// llama.cpp log (compute buffer of 300 MiB for a 7B on CUDA). On the CPU backend what the weight
// buffers of an earlier load of the same model held beyond the file comes on top
// (Model.ExtraHostMB).
func Estimate(m Model) Need {
	n := Need{WeightsMB: (m.FileBytes + mb - 1) / mb}
	num, den := kvScale(m.KVCacheType)
	if kv := m.Meta.KVCacheBytesSlots(m.Context, m.Slots); kv > 0 {
		kv = kv * num / den
		n.KVMB = (kv + mb - 1) / mb
	} else {
		// no metadata: about 1 MB per 1000 tokens per GB of weights is a fair guess for
		// grouped-query models; better too high than swap
		n.KVMB = int64(m.Context) * max(n.WeightsMB/1024, 1) / 1000 * num / den
	}
	n.OverheadMB = 300 + n.WeightsMB/50
	if !m.GPU {
		n.ExtraHostMB = max(m.ExtraHostMB, 0)
	}
	total := n.WeightsMB + n.KVMB + n.OverheadMB + n.ExtraHostMB
	switch {
	case !m.GPU || m.Integrated:
		n.SystemMB = total
	default:
		// a discrete GPU takes what fits; host buffers and staging always need some RAM
		n.SystemMB = max(total-m.FreeVRAMMB, 0) + 512
		n.SystemMB = min(n.SystemMB, total)
	}
	return n
}

// Verdict is the outcome of a memory check.
type Verdict struct {
	OK        bool
	Need      Need
	FreeMB    int64
	ReserveMB int64
}

// Message describes a shortfall for humans and the model runner error.
func (v Verdict) Message() string {
	repack := ""
	if v.Need.ExtraHostMB > 0 {
		repack = fmt.Sprintf(", weight buffers beyond the file %d", v.Need.ExtraHostMB)
	}
	return fmt.Sprintf("not enough free RAM: the model needs about %d MB (weights %d, KV cache %d, overhead %d%s) "+
		"and %d MB must stay free, but only %d MB are free",
		v.Need.SystemMB, v.Need.WeightsMB, v.Need.KVMB, v.Need.OverheadMB, repack, v.ReserveMB, v.FreeMB)
}

// Check compares the estimate with the free RAM.
func Check(m Model, freeMB, reserveMB int64) Verdict {
	n := Estimate(m)
	return Verdict{OK: n.SystemMB+reserveMB <= freeMB, Need: n, FreeMB: freeMB, ReserveMB: reserveMB}
}

// contextLadder is the context lengths per slot the node chooses from when a load asks for "at
// least" some context. Steps of 1.5x and 2x keep the number of candidates small and the values
// round.
var contextLadder = []int{2048, 3072, 4096, 6144, 8192, 12288, 16384, 24576, 32768, 49152, 65536, 98304, 131072, 196608, 262144}

// DefaultMaxAutoContext is the largest context per slot AutoContext picks when the config names no
// cap: past it the prompt processing time, not the memory, is what the person waits for.
const DefaultMaxAutoContext = 32768

// AutoInput describes a load for AutoContext.
type AutoInput struct {
	// Model: FileBytes, Meta, Slots, GPU, Integrated and FreeVRAMMB are used; Context is ignored.
	Model Model
	// Min is the floor per slot: what the caller needs and what the node would have used anyway.
	Min int
	// Max is the cap per slot (0 = DefaultMaxAutoContext). The model's trained length caps it too.
	Max int
	// FreeRAMMB and ReserveMB are the free system memory and what must stay free after the load.
	FreeRAMMB, ReserveMB int64
	// VRAMMarginMB is the device memory that stays free on a discrete GPU (llama.cpp's fit margin).
	VRAMMarginMB int64
	// KeepOnDevice (a fill load, D135): on a discrete GPU that holds the model with the floor
	// context, grow only as far as the whole model stays on the device.
	KeepOnDevice bool
	// DeviceReserveMB (with KeepOnDevice): the device memory a context grown beyond the floor
	// leaves free when that is more than VRAMMarginMB (the pressure guard's threshold plus its
	// margin). Whether the model fits the device at the floor is judged by VRAMMarginMB alone,
	// since that is what the runner's fit leaves free: a larger reserve keeps the floor, it never
	// lets the context spill into RAM.
	DeviceReserveMB int64
}

// AutoResult is the choice: the context per slot and why.
type AutoResult struct {
	Context int
	// OnDevice is true when the whole model with this context stays on the discrete GPU.
	OnDevice bool
	Reason   string
}

// AutoContext picks the largest context per slot from the ladder that the machine holds.
//
//   - Discrete GPU: the largest context whose spill-over (the part of the model and its KV cache
//     the device does not take) plus the reserve fits into the free RAM. With KeepOnDevice (a
//     fill load, D135) and a model that fits the device at the floor: the largest context that
//     still keeps the whole model on the device with the margin (a context that pushes layers
//     into system memory makes every token slower, which is worse than less context).
//   - CPU or integrated GPU: the largest context whose system memory need plus the reserve fits
//     into the free memory.
//
// When not even the floor fits, the floor is returned and the memory guard says so.
func AutoContext(in AutoInput) AutoResult {
	slots := max(in.Model.Slots, 1)
	limit := in.Max
	if limit <= 0 {
		limit = DefaultMaxAutoContext
	}
	if trained := in.Model.Meta.ContextLength; trained > 0 && trained < limit {
		limit = trained
	}
	floor := max(in.Min, 1)
	if limit < floor {
		limit = floor
	}
	steps := []int{floor}
	for _, v := range contextLadder {
		if v > floor && v < limit {
			steps = append(steps, v)
		}
	}
	if limit > floor {
		steps = append(steps, limit)
	}

	evalWith := func(ctx int, margin int64) (ramOK, onDevice bool) {
		m := in.Model
		m.Context = ctx * slots
		need := Estimate(m)
		ramOK = need.SystemMB+in.ReserveMB <= in.FreeRAMMB
		onDevice = m.GPU && !m.Integrated && m.FreeVRAMMB > 0 &&
			need.WeightsMB+need.KVMB+need.OverheadMB+margin <= m.FreeVRAMMB
		return ramOK, onDevice
	}
	eval := func(ctx int) (bool, bool) { return evalWith(ctx, in.VRAMMarginMB) }

	// A discrete GPU holds what fits and the rest of the model runs from RAM (the runner fits the
	// layers to the device, see Estimate). So the context grows as far as the free RAM holds
	// the spill-over, and a model that does not fit the card at all is not a reason to stay small.
	discrete := in.Model.GPU && !in.Model.Integrated && in.Model.FreeVRAMMB > 0
	deviceOnly := false
	if discrete && in.KeepOnDevice {
		_, deviceOnly = eval(floor) // a model that spills over at the floor already may grow into RAM
	}
	growMargin := max(in.VRAMMarginMB, in.DeviceReserveMB)
	for i := len(steps) - 1; i >= 0; i-- {
		ramOK, onDevice := eval(steps[i])
		if deviceOnly && i > 0 {
			ramOK, onDevice = evalWith(steps[i], growMargin)
		}
		if !ramOK || (deviceOnly && !onDevice && i > 0) {
			continue
		}
		if deviceOnly && i == 0 && len(steps) > 1 {
			return AutoResult{Context: floor, OnDevice: onDevice, Reason: "the floor: the reserve on the device leaves no room to grow"}
		}
		reason := "the largest context the free memory holds"
		if discrete && onDevice {
			reason = "the largest context that keeps the whole model on the device"
		}
		if discrete && !onDevice {
			reason = "the largest context the free RAM holds for the part of the model the device does not take"
		}
		if steps[i] == limit {
			reason = "the cap (config or the model's trained length)"
		}
		return AutoResult{Context: steps[i], OnDevice: onDevice, Reason: reason}
	}
	return AutoResult{Context: floor, Reason: "not even the floor fits the free memory"}
}

// extraCardOverheadMB is what each further card holds for itself (compute buffers).
const extraCardOverheadMB = 300

// PoolFreeMB is the device memory a model split over several cards may take (llama.cpp's layer
// split). freeMB holds the free memory of each card the backend can use. The card with the most
// free memory counts in full, as a single card does; the caller keeps marginMB of it free. Every
// further card counts with what is left after the margin and its own overhead, so a full or
// small second card never adds memory that is not there.
func PoolFreeMB(freeMB []int64, marginMB int64) int64 {
	var best, sum int64
	for _, f := range freeMB {
		best = max(best, f)
		sum += max(f-marginMB-extraCardOverheadMB, 0)
	}
	return max(best+sum-max(best-marginMB-extraCardOverheadMB, 0), 0)
}

// SplitRoomMB is what a model that lies whole on the cards may take so that reserveMB stays free on
// each of them. llama.cpp gives every card a share of the layers in proportion to its free memory
// (its default split), so the smallest card runs short first. A card that has less than the reserve
// already cannot keep it and does not bound the others. For one card it is the free memory minus
// the reserve.
func SplitRoomMB(freeMB []int64, reserveMB int64) int64 {
	var sum, smallest, further int64
	for _, f := range freeMB {
		if f <= 0 {
			continue
		}
		sum += f
		further += extraCardOverheadMB
		if f > reserveMB && (smallest == 0 || f < smallest) {
			smallest = f
		}
	}
	if smallest == 0 {
		return 0
	}
	room := sum - (sum*reserveMB+smallest-1)/smallest - (further - extraCardOverheadMB)
	return max(min(room, PoolFreeMB(freeMB, reserveMB)-reserveMB), 0)
}
