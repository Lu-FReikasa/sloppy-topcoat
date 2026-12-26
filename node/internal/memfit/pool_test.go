package memfit

import "testing"

func TestPoolFreeMB(t *testing.T) {
	for _, c := range []struct {
		name string
		free []int64
		want int64
	}{
		{"no card", nil, 0},
		{"one card counts as it is", []int64{7000}, 7000},
		{"one nearly full card keeps its figure", []int64{500}, 500},
		{"a second card counts after margin and overhead", []int64{7000, 7800}, 7800 + 7000 - 1024 - 300},
		{"a full second card adds nothing", []int64{7000, 900}, 7000},
	} {
		if got := PoolFreeMB(c.free, 1024); got != c.want {
			t.Errorf("%s: got %d, want %d", c.name, got, c.want)
		}
	}
}
