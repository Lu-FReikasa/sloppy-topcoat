package tools

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
	"time"
)

// winEventLog stands in for Get-WinEvent -FilterHashtable on a PC in loc. It models what PowerShell's
// GetEventCommand does with StartTime/EndTime: the value is turned into a string without a zone and
// parsed back as local time before ToUniversalTime. A local DateTime survives that; a UTC one is read
// as a local wall clock, which shifts the window by the PC's UTC offset (#777). Whether the script
// hands local times is read from the script: both bounds must go through ToLocalTime.
type winEventLog struct {
	loc    *time.Location
	events []time.Time
	env    map[string]string
}

func (f *winEventLog) Run(_ context.Context, script string, env map[string]string, _ int) ([]byte, error) {
	f.env = env
	local := strings.Contains(script, ".ToLocalTime()}") && strings.Contains(script, "StartTime=(L $env:TC_SINCE)") &&
		strings.Contains(script, "$b.EndTime=(L $env:TC_UNTIL)")
	bound := func(s string) time.Time {
		t, err := time.Parse(time.RFC3339, s)
		if err != nil {
			panic(err)
		}
		if !local {
			// the UTC wall clock, read as this PC's local time
			t = time.Date(t.Year(), t.Month(), t.Day(), t.Hour(), t.Minute(), t.Second(), 0, f.loc)
		}
		return t
	}
	start, end := bound(env["TC_SINCE"]), time.Time{}
	if env["TC_UNTIL"] != "" {
		end = bound(env["TC_UNTIL"])
	}
	type ev struct {
		Time         string `json:"time"`
		ID           int    `json:"Id"`
		ProviderName string
		Message      string `json:"message"`
	}
	out := struct {
		Window  int      `json:"window"`
		Missing []string `json:"missing"`
		Events  []ev     `json:"events"`
	}{Missing: []string{}, Events: []ev{}}
	for _, e := range f.events {
		if e.Before(start) || (!end.IsZero() && e.After(end)) {
			continue
		}
		out.Events = append(out.Events, ev{Time: e.In(f.loc).Format(time.RFC3339), ID: 6008, ProviderName: "EventLog", Message: "unexpected shutdown"})
	}
	out.Window = len(out.Events)
	return json.Marshal(out)
}

func zonedEventCall(t *testing.T, in string) (map[string]any, *winEventLog) {
	t.Helper()
	cet := time.FixedZone("UTC+1", 3600)
	prev := time.Local
	time.Local = cet // the node runs on the PC whose event log it reads
	t.Cleanup(func() { time.Local = prev })
	ps := &winEventLog{loc: cet, events: []time.Time{
		time.Date(2026, 12, 6, 13, 48, 22, 0, time.UTC), // the crash: 14:48:22 on the PC
		time.Date(2026, 12, 6, 14, 50, 0, 0, time.UTC),  // after the window
	}}
	o := Options{Windows: ps, Now: func() time.Time { return time.Date(2026, 12, 7, 9, 0, 0, 0, time.UTC) }}
	c, ok := NewRegistry(o).Get("windows.events")
	if !ok {
		t.Fatal("windows.events is not registered")
	}
	raw, err := c.Invoke(context.Background(), json.RawMessage(in))
	if err != nil {
		t.Fatal(err)
	}
	var out map[string]any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	return out, ps
}

func eventTimes(out map[string]any) []string {
	var got []string
	evs, _ := out["data"].([]any)
	for _, e := range evs {
		m, _ := e.(map[string]any)
		s, _ := m["time"].(string)
		got = append(got, s)
	}
	return got
}

// #777: the hub adds a zoned window (the person's offset); on a PC an hour off UTC the crash at
// 13:48Z must be found, and the event after until must stay out.
func TestWindowsEventsZonedWindowFindsTheEvent(t *testing.T) {
	for _, in := range []string{
		`{"preset":"system_crash","since":"2026-12-06T13:47:00+01:00","until":"2026-12-06T15:47:00+01:00"}`,
		`{"preset":"system_crash","since":"2026-12-06T12:47:00Z","until":"2026-12-06T14:47:00Z"}`,
		`{"preset":"system_crash","since":"2026-12-06T07:47:00-05:00","until":"2026-12-06T09:47:00-05:00"}`,
	} {
		out, ps := zonedEventCall(t, in)
		if ps.env["TC_SINCE"] != "2026-12-06T12:47:00Z" || ps.env["TC_UNTIL"] != "2026-12-06T14:47:00Z" {
			t.Errorf("%s: env %s .. %s", in, ps.env["TC_SINCE"], ps.env["TC_UNTIL"])
		}
		if got := eventTimes(out); len(got) != 1 || got[0] != "2026-12-06T14:48:22+01:00" {
			t.Errorf("%s: events %v, note %v", in, got, out["note"])
		}
		sc, _ := out["scope"].(map[string]any)
		if sc["since"] != "2026-12-06T12:47:00Z" || sc["until"] != "2026-12-06T14:47:00Z" {
			t.Errorf("%s: scope %v", in, sc)
		}
	}
}

// A time without a zone is the PC's local time, like the event times it answers with: 14:00 to
// 16:00 on a PC at UTC+1 holds the crash at 14:48 local, and the scope says so in UTC.
func TestWindowsEventsZonelessWindowIsLocal(t *testing.T) {
	out, ps := zonedEventCall(t, `{"preset":"system_crash","since":"2026-12-06 14:00","until":"2026-12-06 15:30"}`)
	if ps.env["TC_SINCE"] != "2026-12-06T13:00:00Z" || ps.env["TC_UNTIL"] != "2026-12-06T14:30:00Z" {
		t.Errorf("env %s .. %s", ps.env["TC_SINCE"], ps.env["TC_UNTIL"])
	}
	if got := eventTimes(out); len(got) != 1 {
		t.Errorf("events %v", got)
	}
	sc, _ := out["scope"].(map[string]any)
	if sc["since"] != "2026-12-06T13:00:00Z" || sc["until"] != "2026-12-06T14:30:00Z" {
		t.Errorf("scope %v", sc)
	}
	// today and yesterday start at the PC's midnight
	if _, ps := zonedEventCall(t, `{"since":"today"}`); ps.env["TC_SINCE"] != "2026-12-06T23:00:00Z" {
		t.Errorf("today: %s", ps.env["TC_SINCE"])
	}
}

// #777: files.search compares the lines' own time stamps (zone-less, read in the node's zone) with a
// zoned window as instants: on a node at UTC+1 the line at 14:48:22 local (13:48:22Z) is in a window
// the hub wrote with the person's offset or in UTC, the line after until is not.
func TestFilesSearchZonedWindowAroundALocalLine(t *testing.T) {
	loc := time.Local
	time.Local = time.FixedZone("UTC+1", 3600)
	t.Cleanup(func() { time.Local = loc })
	dir, o := logDir(t, map[string]string{"server.log": "2026-12-06 13:40:00 needle before\n2026-12-06 14:48:22 needle crash\n2026-12-06 15:50:00 needle after\n"})
	o.Now = func() time.Time { return time.Date(2026, 12, 7, 9, 0, 0, 0, time.UTC) }
	for _, w := range [][2]string{
		{"2026-12-06T13:47:00+01:00", "2026-12-06T15:47:00+01:00"},
		{"2026-12-06T12:47:00Z", "2026-12-06T14:47:00Z"},
		{"2026-12-06T07:47:00-05:00", "2026-12-06T09:47:00-05:00"},
		{"2026-12-06 13:47", "2026-12-06 15:47"}, // zone-less: the node's zone, like the lines
	} {
		out, err := invoke(t, o, "files.search", mustJSON(map[string]any{"path": dir, "pattern": "needle", "since": w[0], "until": w[1]}))
		if err != nil {
			t.Fatal(err)
		}
		all := mustJSON(out)
		if out["matches"].(float64) != 1 || !strings.Contains(all, "needle crash") {
			t.Errorf("%v: %s", w, all)
		}
	}
}

// #777: media.history bounds the databases' UTC times with the zoned window as an instant (Plex
// stores unix seconds, Jellyfin UTC text).
func TestMediaHistoryZonedWindow(t *testing.T) {
	o, _ := mediaHost(t)
	for _, c := range []struct{ in, want string }{
		// the Plex view at 2025-12-04 08:00Z, a window an hour off UTC around it
		{`{"source":"plex","kind":"views","since":"2025-12-04T08:30:00+01:00","until":"2025-12-04T09:30:00+01:00"}`, "An Episode"},
		{`{"source":"plex","kind":"views","since":"2025-12-04T02:30:00-05:00","until":"2025-12-04T03:30:00-05:00"}`, "An Episode"},
		// the Jellyfin activity at 2026-12-04 09:00Z
		{`{"source":"jellyfin","kind":"activity","since":"2026-12-04T09:30:00+01:00","until":"2026-12-04T10:30:00+01:00"}`, "alice is playing An Episode"},
	} {
		out, err := invoke(t, o, "media.history", c.in)
		if err != nil {
			t.Fatalf("%s: %v", c.in, err)
		}
		rows := rowsOf(t, out)
		if len(rows) != 1 || !strings.Contains(mustJSON(rows[0]), c.want) {
			t.Errorf("%s: %v", c.in, out)
		}
	}
	// the same wall clock read as UTC is an hour later and misses both
	for _, in := range []string{
		`{"source":"plex","kind":"views","since":"2025-12-04T08:30:00Z","until":"2025-12-04T09:30:00Z"}`,
		`{"source":"jellyfin","kind":"activity","since":"2026-12-04T09:30:00Z","until":"2026-12-04T10:30:00Z"}`,
	} {
		out, err := invoke(t, o, "media.history", in)
		if err != nil || len(rowsOf(t, out)) != 0 {
			t.Errorf("%s: %v %v", in, out, err)
		}
	}
}
