package llamacpp

import "testing"

func TestSelectBackendForMixedCards(t *testing.T) {
	for _, c := range []struct {
		configured    string
		all, discrete []string
		want          string
	}{
		{"auto", []string{"amd", "nvidia"}, []string{"amd", "nvidia"}, BackendVulkan},
		{"auto", []string{"amd", "nvidia"}, []string{"nvidia"}, BackendCUDA}, // AMD iGPU beside an NVIDIA card
		{"auto", []string{"nvidia", "nvidia"}, []string{"nvidia", "nvidia"}, BackendCUDA},
		{"cuda", []string{"amd", "nvidia"}, []string{"amd", "nvidia"}, BackendCUDA},
	} {
		if got := SelectBackendFor(c.configured, c.all, c.discrete); got != c.want {
			t.Errorf("%s %v/%v: got %s, want %s", c.configured, c.all, c.discrete, got, c.want)
		}
	}
	if UsesCard(BackendCUDA, "amd") || !UsesCard(BackendCUDA, "nvidia") || !UsesCard(BackendVulkan, "nvidia") || UsesCard(BackendCPU, "nvidia") {
		t.Error("the CUDA build uses NVIDIA cards only, the Vulkan build every card, the CPU build none")
	}
}
