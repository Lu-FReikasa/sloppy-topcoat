package power

import (
	"context"
	"errors"
	"testing"
)

func TestSleepBlockerReadsBusctl(t *testing.T) {
	out := `a(ssssuu) 3 "handle-power-key:handle-suspend-key" "systemd-logind" "Logind handles keys" "block" 0 1 ` +
		`"sleep" "NetworkManager" "NM needs to turn off networks" "delay" 0 990 ` +
		`"shutdown:sleep" "topcoat-node" "workshop run \"hub\"" "block" 1001 4242` + "\n"
	if got := sleepBlocker(out); got != `topcoat-node: workshop run "hub"` {
		t.Fatalf("got %q", got)
	}
	if got := sleepBlocker(`a(ssssuu) 1 "sleep" "NetworkManager" "x" "delay" 0 9`); got != "" {
		t.Fatalf("a delay lock does not block sleep: %q", got)
	}
	if got := sleepBlocker("a(ssssuu) 0\n"); got != "" {
		t.Fatalf("no locks: %q", got)
	}
}

func TestBlockedIgnoresErrors(t *testing.T) {
	s := system{run: func(context.Context, string, ...string) ([]byte, error) { return nil, errors.New("no bus") }}
	if got := s.Blocked(context.Background()); got != "" {
		t.Fatalf("an error must not keep the machine awake: %q", got)
	}
}
