package agent

import (
	"encoding/json"
	"testing"
	"time"

	"topcoat/node/internal/gguf"
	"topcoat/node/internal/protocol"
	"topcoat/node/internal/schematest"
)

// The inventory carries the layer shapes the hub sizes the KV cache from (D134 S4, #672), and a
// corrupt negative value never reaches the hub (the schema allows none).
func TestInventoryCarriesTheShapesForTheHubsFitEstimate(t *testing.T) {
	meta := gguf.Meta{
		Architecture: "gemma4", BlockCount: 4, EmbeddingLength: 3840, HeadCount: 16,
		KeyLength: 512, ValueLength: 512, ContextLength: 262144, ChatTemplate: true,
		SlidingWindow: 1024, SWALayers: []bool{true, true, true, false},
		KeyLengthSWA: 256, ValueLengthSWA: 256, HeadCountKVLayers: []int{8, 8, -1, 1},
		SWAPattern: -3, ExpertCount: 0,
	}
	g := protoGGUF(&meta)
	if g.BlockCount != 4 || g.HeadCount != 16 || g.KeyLength != 512 || g.SlidingWindow != 1024 ||
		g.KeyLengthSWA != 256 || len(g.SlidingWindowLayers) != 4 || g.SlidingWindowLayers[3] ||
		g.SlidingWindowPat != 0 || g.HeadCountKVLayers[2] != 0 || g.HeadCountKVLayers[3] != 1 {
		t.Fatalf("%+v", g)
	}
	own := true
	inv := protocol.Inventory{
		Hardware: protocol.Hardware{CPU: protocol.CPU{Model: "Fake CPU", Cores: 8}, RAMTotalMB: 32768, GPUs: []protocol.GPU{}},
		Runner:   protocol.RunnerInfo{Type: "llamaserver", Available: true},
		Models:   []protocol.Model{{Name: "m", SizeBytes: 7 << 30, Format: "gguf", Own: &own, GGUF: g}},
		Loaded:   []protocol.LoadedModel{},
	}
	env, err := protocol.New("inventory", inv, time.Now())
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(env)
	if err := schematest.Validate("inventory", raw); err != nil {
		t.Fatal(err)
	}
	if protoGGUF(nil) != nil {
		t.Fatal("no header must stay absent")
	}
}
