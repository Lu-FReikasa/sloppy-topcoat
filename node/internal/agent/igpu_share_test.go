package agent

import (
	"slices"
	"testing"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/gpu"
	"topcoat/node/internal/providers/runner"
)

// A model on an integrated GPU lives in shared memory, which counts as the node's own RAM.
func TestIntegratedShare(t *testing.T) {
	gpus := []gpu.GPU{{Integrated: true}}
	usage := []gpu.ProcessUsage{{OwnSharedMB: 12000, SharedKnown: true}}
	loaded := []runner.LoadedModel{
		{Name: "big", VRAMUsedMB: 9000, Backend: protocol.BackendVulkan},
		{Name: "embed", VRAMUsedMB: 1000, Backend: protocol.BackendVulkan},
		{Name: "cpu", VRAMUsedMB: 4000, Backend: protocol.BackendCPU},
	}
	if got, want := integratedShare(loaded, gpus, usage), []int64{10800, 1200, 0}; !slices.Equal(got, want) {
		t.Errorf("share %v, want %v", got, want)
	}
	// A discrete card's shared memory is not added, and unknown usage adds nothing.
	gpus = []gpu.GPU{{}, {Integrated: true}}
	usage = []gpu.ProcessUsage{{OwnSharedMB: 500, SharedKnown: true}, {OwnSharedMB: 700}}
	if got, want := integratedShare(loaded, gpus, usage), []int64{0, 0, 0}; !slices.Equal(got, want) {
		t.Errorf("share %v, want %v", got, want)
	}
}
