package power

import (
	"context"
	"os/exec"
	"strings"
	"time"
)

// Blocked lists logind's inhibitor locks and names the first that blocks sleep ("who: why").
// An error reading them counts as "nothing": a broken D-Bus must not keep the machine awake for
// good. UNVERIFIED on real hardware.
func (s system) Blocked(ctx context.Context) string {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	out, err := s.run(ctx, "busctl", "--system", "call", "org.freedesktop.login1", "/org/freedesktop/login1",
		"org.freedesktop.login1.Manager", "ListInhibitors")
	if err != nil {
		return ""
	}
	return sleepBlocker(string(out))
}

// sleepBlocker reads busctl's answer to ListInhibitors: `a(ssssuu) N "what" "who" "why" "mode" uid
// pid ...` and returns "who: why" of the first lock whose what includes sleep and whose mode is block.
func sleepBlocker(out string) string {
	tok := busctlTokens(out)
	if len(tok) < 2 || !strings.HasPrefix(tok[0], "a(ssssuu)") {
		return ""
	}
	for i := 2; i+3 < len(tok); i += 6 {
		what, who, why, mode := tok[i], tok[i+1], tok[i+2], tok[i+3]
		if mode != "block" {
			continue
		}
		for _, w := range strings.Split(what, ":") {
			if w == "sleep" {
				return who + ": " + why
			}
		}
	}
	return ""
}

// busctlTokens splits busctl output into words; a quoted string is one word without its quotes.
func busctlTokens(s string) []string {
	var tok []string
	var b strings.Builder
	inQuote, esc, have := false, false, false
	flush := func() {
		if have {
			tok = append(tok, b.String())
		}
		b.Reset()
		have = false
	}
	for _, r := range s {
		switch {
		case esc:
			b.WriteRune(r)
			esc = false
		case inQuote && r == '\\':
			esc = true
		case r == '"':
			if inQuote {
				have = true
				flush()
			}
			inQuote = !inQuote
		case inQuote:
			b.WriteRune(r)
		case r == ' ' || r == '\n' || r == '\t':
			flush()
		default:
			b.WriteRune(r)
			have = true
		}
	}
	flush()
	return tok
}

// Hold keeps the machine awake until the returned func is called: a logind block lock on sleep,
// held by a child `systemd-inhibit ... sleep infinity`. Without systemd-inhibit it holds nothing.
// UNVERIFIED on real hardware (the service account may need polkit's inhibit-block-sleep, which
// systemd allows by default).
func Hold(why string) func() {
	if _, err := exec.LookPath("systemd-inhibit"); err != nil {
		return func() {}
	}
	ctx, cancel := context.WithCancel(context.Background())
	cmd := exec.CommandContext(ctx, "systemd-inhibit", "--what=sleep", "--mode=block", //nolint:gosec // fixed tool; why is one argument, no shell
		"--who=topcoat-node", "--why="+why, "sleep", "infinity")
	if err := cmd.Start(); err != nil {
		cancel()
		return func() {}
	}
	go func() { _ = cmd.Wait() }()
	return cancel
}
