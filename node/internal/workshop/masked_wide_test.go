package workshop

import (
	"strings"
	"testing"
)

func TestADiffThatWasNotReadWholeHidesTheRest(t *testing.T) {
	file := func(name string) string {
		return "diff --git a/" + name + " b/" + name + "\n--- a/" + name + "\n+++ b/" + name + "\n@@ -1 +1,2 @@\n one\n+two " + name + "\n"
	}
	diff := file("a.txt") + file("b.txt")
	if got, n := maskDiffLines(diff, diff+wideEnd); got != diff || n != 0 {
		t.Errorf("%d: %s", n, got)
	}
	got, n := maskDiffLines(diff, file("a.txt"))
	if n != 2 || !strings.Contains(got, "+two a.txt\n") || strings.Contains(got, "two b.txt") || !strings.Contains(got, "+"+unread) {
		t.Errorf("%d: %s", n, got)
	}
}
