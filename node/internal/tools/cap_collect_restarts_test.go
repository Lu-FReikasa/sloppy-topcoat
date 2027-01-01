package tools

import (
	"testing"
	"time"
)

func TestOldRestartsAreNoProblem(t *testing.T) {
	since := time.Date(2026, 12, 31, 12, 0, 0, 0, time.UTC)
	if startedSince("2026-12-02T08:00:00.5Z", since) {
		t.Error("a start before the window counts as recent")
	}
	if !startedSince("2026-12-31T13:00:00Z", since) || !startedSince("", since) {
		t.Error("a start in the window, or an unreadable one, must count")
	}
}
