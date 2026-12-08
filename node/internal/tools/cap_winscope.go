package tools

import (
	"fmt"
	"strings"
	"time"
)

// eventScope is what one windows.events call searched (#753). Every answer carries it, so a model
// sees the window and the filters it got; an empty answer also says in one line why it may be
// empty (the default 24-hour window, contains matching the message and not the source name, a
// preset provider this machine does not have). Before, an empty answer was a bare data: [] and
// the next call had nothing to change.
type eventScope struct {
	log, level, preset string
	since              time.Time
	sinceDefault       bool
	until              time.Time
	hasUntil           bool
	groups             []eventGroup // a preset's providers and ids
	provider           string
	ids                []int
	contains           string
	limit              int

	// filled from the script's answer
	inWindow   int // events of the window before the contains filter (at most scanCap); -1 = unknown
	missing    []string
	events     int
	unfiltered int // the window's events handed back because contains matched none
}

// unfilteredCap bounds events_without_contains (the window's events handed back when contains
// matched none): limit events of up to 600 characters plus their EventData could push an answer
// that matched nothing past DefaultMaxOutputBytes, and an answer over it is cut to plain text with
// no data and no note at all. Twenty is evidence enough; a call without contains reads the rest.
const unfilteredCap = 20

// scanCap is how many events of the window a contains search reads (the script's $scan).
const scanCap = 1000

// take reads the script's answer {events, window, missing, unfiltered} and returns the events
// alone, so data stays the list it always was, plus the window's events the script handed back
// because contains matched none of them (U12). A bare list (an older script, a fake) is taken as
// it is.
func (s *eventScope) take(data any) (any, []any) {
	s.inWindow = -1
	obj, ok := data.(map[string]any)
	if !ok {
		if l, ok := data.([]any); ok {
			s.events = len(l)
		}
		return data, nil
	}
	if n, ok := obj["window"].(float64); ok && s.contains != "" {
		s.inWindow = int(n)
	}
	for _, m := range asList(obj["missing"]) {
		if p, ok := m.(string); ok && p != "" {
			s.missing = append(s.missing, p)
		}
	}
	ev := asList(obj["events"])
	s.events = len(ev)
	var un []any
	if s.contains != "" && s.events == 0 {
		un = asList(obj["unfiltered"])
		if len(un) > unfilteredCap {
			un = un[:unfilteredCap]
		}
	}
	s.unfiltered = len(un)
	return ev, un
}

// asList is ConvertTo-Json's array: a list, a single object for one element, or nothing.
func asList(v any) []any {
	switch x := v.(type) {
	case []any:
		return x
	case nil:
		return []any{}
	default:
		return []any{x}
	}
}

func (s *eventScope) echo() map[string]any {
	out := map[string]any{
		"log":   s.log,
		"level": s.level + " and worse",
		"since": s.since.UTC().Format(time.RFC3339),
		"until": s.untilText(),
		"limit": s.limit,
	}
	if s.sinceDefault {
		out["since_default"] = "24h"
	}
	if s.preset != "" {
		out["preset"] = s.preset
		src := make([]map[string]any, 0, len(s.groups))
		for _, g := range s.groups {
			m := map[string]any{"provider": g.provider}
			if len(g.ids) > 0 {
				m["ids"] = g.ids
			}
			src = append(src, m)
		}
		out["sources"] = src
	}
	if s.provider != "" {
		out["provider"] = s.provider
	}
	if len(s.ids) > 0 {
		out["ids"] = s.ids
	}
	if len(s.missing) > 0 {
		out["providers_not_on_this_machine"] = s.missing
	}
	if s.contains != "" {
		out["contains"] = s.contains
		out["contains_searches"] = "the message text and the source (provider) name"
		if s.inWindow >= 0 {
			out["events_in_window_before_contains"] = s.inWindow
		}
	}
	return out
}

// emptyNote says what an empty answer covered and what to change; "" when there were events.
func (s *eventScope) emptyNote() string {
	if s.events > 0 {
		return ""
	}
	var b strings.Builder
	fmt.Fprintf(&b, "No events in the %s log at level %s and worse from %s to %s", s.log, s.level, s.since.UTC().Format(time.RFC3339), s.untilText())
	switch {
	case s.preset != "":
		fmt.Fprintf(&b, " from the sources of preset %s", s.preset)
	case s.provider != "":
		fmt.Fprintf(&b, " from provider %s", s.provider)
	}
	if len(s.ids) > 0 {
		fmt.Fprintf(&b, " with ids %v", s.ids)
	}
	b.WriteString(".")
	if len(s.missing) > 0 {
		fmt.Fprintf(&b, " This machine has no event source %s.", strings.Join(s.missing, ", "))
	}
	if s.contains != "" {
		if s.inWindow >= 0 {
			more := ""
			if s.inWindow >= scanCap {
				more = fmt.Sprintf(" (only the newest %d were searched; a shorter window searches all)", scanCap)
			}
			fmt.Fprintf(&b, " 0 of %d events in the window contain %q%s;", s.inWindow, s.contains, more)
		}
		b.WriteString(" contains searches the message text and the source name.")
		if s.unfiltered > 0 {
			fmt.Fprintf(&b, " The window's newest %d events without that filter are under events_without_contains: read them before saying none happened.", s.unfiltered)
		}
	}
	if s.sinceDefault {
		if s.hasUntil {
			b.WriteString(" since was not given, so the window is the 24 hours before until: give since for the time asked about.")
		} else {
			b.WriteString(" since was not given, so the window is the last 24 hours: give since (and until) for the time asked about.")
		}
	}
	return b.String()
}

func (s *eventScope) untilText() string {
	if !s.hasUntil {
		return "now"
	}
	return s.until.UTC().Format(time.RFC3339)
}
