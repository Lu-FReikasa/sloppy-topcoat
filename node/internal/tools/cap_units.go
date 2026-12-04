package tools

import (
	"context"
	"sort"
	"strings"
)

// Unit name suggestions (#395): a model that asks for a unit that does not exist guesses the next
// name (plex, docker-compose@x, ...) and loops. The "not found" answer names the closest units of
// this host instead, so the next call can be right.

const maxUnitSuggestions = 8

// unitNotFoundHint is the end of every "not found" answer: where unit names come from.
const unitNotFoundHint = "inventory.snapshot lists the services of this host, service.failed the failed units"

// unitExists asks systemd for the load state of one unit. Only a unit systemd calls not-found is
// missing: an error of systemctl itself is not taken as an answer.
func unitExists(ctx context.Context, o Options, unit string) bool {
	out, err := o.Commander.Run(ctx, "systemctl", "show", "--no-pager", "--property=LoadState", unit)
	if err != nil {
		return true
	}
	for _, l := range strings.Split(string(out), "\n") {
		if v, ok := strings.CutPrefix(strings.TrimSpace(l), "LoadState="); ok {
			return v != "not-found"
		}
	}
	return true
}

// unitNotFound is the answer for a unit that does not exist: an input error with the closest
// names of this host.
func unitNotFound(ctx context.Context, o Options, unit string) error {
	near := unitSuggestions(ctx, o, unit)
	if len(near) == 0 {
		return inputErr("unit %s not found (LoadState=not-found): no such systemd unit on this host and none with a similar name; %s", unit, unitNotFoundHint)
	}
	return inputErr("unit %s not found (LoadState=not-found): no such systemd unit on this host; the closest names here: %s (%s)", unit, strings.Join(near, ", "), unitNotFoundHint)
}

// knownUnitTypes are the unit types listed for suggestions. Devices and scopes are left out: on a
// host with many disks or containers they are the bulk of `list-units --all` and would fill the
// capped output before the services (the list is sorted by name), and nobody asks for them by name.
const knownUnitTypes = "--type=service,socket,timer,target,path,mount,automount,swap,slice"

// knownUnits are the unit names of this host: the loaded ones (also those without a unit file)
// and the installed unit files. A unit systemd only remembers as not-found is left out, and so is
// every name a capability would refuse as input (checkUnit): a suggestion must be callable.
func knownUnits(ctx context.Context, o Options) []string {
	seen := map[string]bool{}
	var names []string
	add := func(n string) {
		if n == "" || seen[n] || checkUnit(n) != nil {
			return
		}
		seen[n] = true
		names = append(names, n)
	}
	if out, err := o.Commander.Run(ctx, "systemctl", "list-units", "--all", knownUnitTypes, "--no-legend", "--plain", "--no-pager"); err == nil {
		for _, l := range completeLines(out) {
			if f := strings.Fields(l); len(f) >= 2 && f[1] != "not-found" {
				add(f[0])
			}
		}
	}
	if out, err := o.Commander.Run(ctx, "systemctl", "list-unit-files", knownUnitTypes, "--no-legend", "--plain", "--no-pager"); err == nil {
		for _, l := range completeLines(out) {
			if f := strings.Fields(l); len(f) >= 1 {
				add(f[0])
			}
		}
	}
	return names
}

// completeLines splits command output into lines and drops a last line without its newline: the
// Commander cuts long output silently, and a cut name ("plexmediaserver.service" -> "plexmed")
// must not become a suggestion.
func completeLines(out []byte) []string {
	lines := strings.Split(string(out), "\n")
	return lines[:len(lines)-1]
}

// unitStem is a unit name reduced to what a person or a model means by it: lower case, without
// the type suffix and the separators ("Docker-Compose@web.service" -> "dockercomposeweb").
func unitStem(name string) string {
	s := strings.ToLower(name)
	if i := strings.LastIndexByte(s, '.'); i > 0 {
		switch s[i+1:] {
		case "service", "socket", "timer", "target", "mount", "automount", "path", "slice", "scope", "device", "swap":
			s = s[:i]
		}
	}
	return strings.Map(func(r rune) rune {
		if r == '-' || r == '_' || r == '@' || r == '.' || r == '\\' || r == ':' {
			return -1
		}
		return r
	}, s)
}

// unitSuggestions returns the units of this host closest to asked, best first, at most
// maxUnitSuggestions: the same stem, then names that contain it (or that it contains), then names
// within a small edit distance. A service comes before another type at the same distance.
func unitSuggestions(ctx context.Context, o Options, asked string) []string {
	want := unitStem(asked)
	if want == "" {
		return nil
	}
	type cand struct {
		name        string
		rank, dist  int
		notAService bool
	}
	var cs []cand
	for _, n := range knownUnits(ctx, o) {
		if n == asked {
			continue
		}
		stem := unitStem(n)
		if stem == "" {
			continue
		}
		c := cand{name: n, notAService: !strings.HasSuffix(n, ".service")}
		switch d := editDistance(want, stem); {
		case stem == want:
			c.rank = 0
		case len(want) >= 3 && (strings.Contains(stem, want) || strings.Contains(want, stem) && len(stem) >= 3):
			c.rank, c.dist = 1, len(stem)-len(want)
			if c.dist < 0 {
				c.dist = -c.dist
			}
		case d <= max(1, len(want)/3):
			c.rank, c.dist = 2, d
		default:
			continue
		}
		cs = append(cs, c)
	}
	sort.Slice(cs, func(i, j int) bool {
		a, b := cs[i], cs[j]
		if a.rank != b.rank {
			return a.rank < b.rank
		}
		if a.dist != b.dist {
			return a.dist < b.dist
		}
		if a.notAService != b.notAService {
			return !a.notAService
		}
		return a.name < b.name
	})
	out := make([]string, 0, min(len(cs), maxUnitSuggestions))
	for i := 0; i < len(cs) && i < maxUnitSuggestions; i++ {
		out = append(out, cs[i].name)
	}
	return out
}

// editDistance is the Levenshtein distance of two short names (bytes; unit names are ASCII).
func editDistance(a, b string) int {
	prev := make([]int, len(b)+1)
	cur := make([]int, len(b)+1)
	for j := range prev {
		prev[j] = j
	}
	for i := 1; i <= len(a); i++ {
		cur[0] = i
		for j := 1; j <= len(b); j++ {
			cost := 1
			if a[i-1] == b[j-1] {
				cost = 0
			}
			cur[j] = min(prev[j]+1, cur[j-1]+1, prev[j-1]+cost)
		}
		prev, cur = cur, prev
	}
	return prev[len(b)]
}
