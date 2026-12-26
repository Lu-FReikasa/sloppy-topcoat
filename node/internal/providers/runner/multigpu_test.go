package runner

import (
	"context"
	"testing"

	"topcoat/node/internal/llamacpp"
	"topcoat/node/internal/memfit"
	"topcoat/node/internal/providers/gpu"
)

type cards []gpu.GPU

func (c cards) GPUs(context.Context) ([]gpu.GPU, error) { return c, nil }

func TestDeviceMemoryPoolsTheCardsOfTheBackend(t *testing.T) {
	nvidia := gpu.GPU{Vendor: gpu.VendorNVIDIA, VRAMTotalMB: 8192}
	amd := gpu.GPU{Vendor: gpu.VendorAMD, VRAMTotalMB: 8192}
	igpu := gpu.GPU{Vendor: gpu.VendorAMD, VRAMTotalMB: 512, Integrated: true, SharedTotalMB: 16384}
	const further = 8192 - 1024 - 300
	for _, c := range []struct {
		name       string
		gpus       cards
		backend    string
		want       int64
		integrated bool
	}{
		{"one card", cards{nvidia}, llamacpp.BackendCUDA, 8192, false},
		{"two cards", cards{nvidia, nvidia}, llamacpp.BackendCUDA, 8192 + further, false},
		{"mixed on CUDA", cards{nvidia, amd}, llamacpp.BackendCUDA, 8192, false},
		{"mixed on Vulkan", cards{nvidia, amd}, llamacpp.BackendVulkan, 8192 + further, false},
		{"an iGPU beside a card", cards{igpu, nvidia}, llamacpp.BackendVulkan, 8192, false},
		{"only an iGPU", cards{igpu}, llamacpp.BackendVulkan, 0, true},
	} {
		l := &LlamaServer{opts: LlamaServerOptions{GPU: c.gpus}}
		var m memfit.Model
		l.deviceMemory(context.Background(), &m, c.backend, 1024)
		if m.FreeVRAMMB != c.want || m.Integrated != c.integrated {
			t.Errorf("%s: %d MB, integrated %v; want %d, %v", c.name, m.FreeVRAMMB, m.Integrated, c.want, c.integrated)
		}
	}
}

// The pressure guard watches every card, so a fill load keeps its reserve on each of them, not once
// for all: otherwise a small program on one card makes the guard unload the model.
func TestAFillLoadKeepsTheReserveOnEveryCard(t *testing.T) {
	const reserve, slots = int64(2048), 1
	for _, sizes := range [][]int64{{4096}, {4096, 4096}, {4096, 4096, 4096}, {12288, 4096}, {4096, 12288}} {
		var gpus cards
		var total int64
		for _, mb := range sizes {
			gpus = append(gpus, gpu.GPU{Vendor: gpu.VendorNVIDIA, VRAMTotalMB: mb})
			total += mb
		}
		l, data := newTestServer(t, "cuda", &fakeStarter{}, func(o *LlamaServerOptions) {
			o.GPU = gpus
			o.SysInfo = fixedSys{total: 65536, used: 1024}
			o.MaxContext = 1 << 20
		})
		ggufModel(t, data+"/models", "m.gguf")
		m, err := l.find("m")
		if err != nil {
			t.Fatal(err)
		}
		got, why := l.fillContext(context.Background(), m, "m", 8192, reserve, slots, "cuda", nil)
		in, _ := l.fitInput(context.Background(), m, 8192, slots, "cuda", nil)
		in.Model.Context = got * slots
		need := memfit.Estimate(in.Model)
		used := need.WeightsMB + need.KVMB + need.OverheadMB
		t.Logf("cards %v: context %d, %d MB used (%s)", sizes, got, used, why)
		for _, mb := range sizes { // llama.cpp splits the layers by free memory
			if left := mb - used*mb/total; left < reserve {
				t.Errorf("cards %v: context %d leaves %d MB on the %d MB card, want %d", sizes, got, left, mb, reserve)
			}
		}
	}
}
