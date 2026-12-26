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

// Every card gets a share of the model in proportion to its free memory; what is left on each must
// be the reserve, also where the cards differ in size.
func TestSplitRoomLeavesTheReserveOnEveryCard(t *testing.T) {
	const reserve = 2048
	for _, free := range [][]int64{{8192}, {8192, 8192}, {24576, 8192}, {8192, 24576, 12288}, {24576, 2100}} {
		room := SplitRoomMB(free, reserve)
		var sum int64
		for _, f := range free {
			sum += f
		}
		for _, f := range free {
			if left := f - room*f/sum; left < reserve {
				t.Errorf("%v: %d MB of %d stay free on a card, want %d", free, left, f, reserve)
			}
		}
	}
	if got := SplitRoomMB([]int64{8192}, reserve); got != 8192-reserve {
		t.Errorf("one card: %d MB, want %d", got, 8192-reserve)
	}
	if got := SplitRoomMB([]int64{8192, 1000}, reserve); got <= 0 || got > 8192-reserve {
		t.Errorf("a card already below the reserve: %d MB, want what the other card may take", got)
	}
	if got := SplitRoomMB([]int64{1500, 900}, reserve); got != 0 {
		t.Errorf("no card has the reserve: %d MB, want 0", got)
	}
}
