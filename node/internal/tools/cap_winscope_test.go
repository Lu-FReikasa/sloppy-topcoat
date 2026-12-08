package tools

import (
	"fmt"
	"strings"
	"testing"
)

// #753: an empty answer says what it searched and why it may be empty.
func TestWindowsEventsEmptyAnswerSaysItsScope(t *testing.T) {
	ps := &fakePS{out: `{"window":37,"missing":[],"events":[]}`}
	out, err := winCall(t, ps, "windows.events", `{"preset":"system_crash","contains":"Kernel-Power"}`)
	if err != nil {
		t.Fatal(err)
	}
	if evs, ok := out["data"].([]any); !ok || len(evs) != 0 {
		t.Fatalf("data must stay a list: %v", out["data"])
	}
	note, _ := out["note"].(string)
	for _, want := range []string{"System log", "level information", "2026-10-04T12:00:00Z", "preset system_crash",
		`0 of 37 events in the window contain "Kernel-Power"`, "message text and the source name", "last 24 hours"} {
		if !strings.Contains(note, want) {
			t.Errorf("note lacks %q: %s", want, note)
		}
	}
	sc, _ := out["scope"].(map[string]any)
	if sc["since"] != "2026-10-04T12:00:00Z" || sc["since_default"] != "24h" || sc["until"] != "now" || sc["level"] != "information and worse" ||
		sc["events_in_window_before_contains"] != float64(37) || sc["preset"] != "system_crash" {
		t.Errorf("scope: %v", sc)
	}
	src, _ := sc["sources"].([]any)
	if len(src) != len(systemCrashGroups) {
		t.Fatalf("sources: %v", sc["sources"])
	}
	if kp, _ := src[0].(map[string]any); kp["provider"] != "Microsoft-Windows-Kernel-Power" || len(kp["ids"].([]any)) != 1 {
		t.Errorf("first source: %v", kp)
	}
}

func TestWindowsEventsScopeWithEventsHasNoNote(t *testing.T) {
	ps := &fakePS{out: `{"window":2,"missing":["nvlddmkm","amdkmdag"],"events":{"time":"2026-10-03T14:48:00+02:00","Id":6008,"ProviderName":"EventLog","LevelDisplayName":"Error","message":"x","data":null}}`}
	out, err := winCall(t, ps, "windows.events", `{"preset":"system_crash","since":"3d"}`)
	if err != nil {
		t.Fatal(err)
	}
	if evs, _ := out["data"].([]any); len(evs) != 1 {
		t.Fatalf("one event (ConvertTo-Json writes a single one as an object): %v", out["data"])
	}
	if _, ok := out["note"]; ok {
		t.Errorf("a note although there were events: %v", out["note"])
	}
	sc, _ := out["scope"].(map[string]any)
	if sc["since"] != "2026-10-02T12:00:00Z" || sc["since_default"] != nil || sc["contains"] != nil || sc["events_in_window_before_contains"] != nil {
		t.Errorf("scope: %v", sc)
	}
	if m, _ := sc["providers_not_on_this_machine"].([]any); len(m) != 2 {
		t.Errorf("missing providers: %v", sc)
	}
}

func TestWindowsEventsEmptyNoteNamesProviderAndCap(t *testing.T) {
	ps := &fakePS{out: `{"window":1000,"missing":["audio"],"events":[]}`}
	out, err := winCall(t, ps, "windows.events", `{"provider":"audio","contains":"usb","since":"2h","level":"error"}`)
	if err != nil {
		t.Fatal(err)
	}
	note, _ := out["note"].(string)
	for _, want := range []string{"level error and worse", "from provider audio", "no event source audio", "only the newest 1000"} {
		if !strings.Contains(note, want) {
			t.Errorf("note lacks %q: %s", want, note)
		}
	}
	if strings.Contains(note, "24 hours") {
		t.Errorf("since was given: %s", note)
	}
}

// A bare list (the script before #753) still reads; the scope then has no window count.
func TestWindowsEventsBareListStillReads(t *testing.T) {
	ps := &fakePS{out: `[]`}
	out, err := winCall(t, ps, "windows.events", `{"contains":"disk"}`)
	if err != nil {
		t.Fatal(err)
	}
	note, _ := out["note"].(string)
	if strings.Contains(note, "0 of") || !strings.Contains(note, "message text and the source name") {
		t.Errorf("note: %s", note)
	}
}

// #754: windows.events takes until like the other time-filtered reads.
func TestWindowsEventsTakesUntil(t *testing.T) {
	ps := &fakePS{out: `{"window":0,"missing":[],"events":[]}`}
	out, err := winCall(t, ps, "windows.events", `{"log":"System","level":"error","since":"2026-10-03T00:00:00Z","until":"2026-10-04T00:00:00Z"}`)
	if err != nil {
		t.Fatal(err)
	}
	if ps.env["TC_SINCE"] != "2026-10-03T00:00:00Z" || ps.env["TC_UNTIL"] != "2026-10-04T00:00:00Z" {
		t.Errorf("env: %v", ps.env)
	}
	if !strings.Contains(ps.script, "$b.EndTime=") {
		t.Error("the script does not bound the end time")
	}
	sc, _ := out["scope"].(map[string]any)
	if sc["until"] != "2026-10-04T00:00:00Z" {
		t.Errorf("scope: %v", sc)
	}
	if note, _ := out["note"].(string); !strings.Contains(note, "from 2026-10-03T00:00:00Z to 2026-10-04T00:00:00Z") {
		t.Errorf("note: %s", note)
	}
	if _, err := winCall(t, ps, "windows.events", `{}`); err != nil || ps.env["TC_UNTIL"] != "" {
		t.Errorf("without until the range ends now: %v %v", ps.env, err)
	}
	// until alone: the default window is the 24 hours before it, not a refusal for a since nobody gave
	out, err = winCall(t, ps, "windows.events", `{"until":"2026-10-04T00:00:00Z"}`)
	if err != nil || ps.env["TC_SINCE"] != "2026-10-03T00:00:00Z" || ps.env["TC_UNTIL"] != "2026-10-04T00:00:00Z" {
		t.Errorf("until alone: %v %v", ps.env, err)
	}
	if note, _ := out["note"].(string); !strings.Contains(note, "24 hours before until") {
		t.Errorf("note: %s", note)
	}
	for _, in := range []string{`{"since":"2026-10-04","until":"2026-10-03"}`, `{"until":"when i say"}`, `{"since":"1h","until":"2h"}`} {
		if _, err := winCall(t, ps, "windows.events", in); err == nil {
			t.Errorf("%s: want an input error", in)
		}
	}
}

// An answer that is not JSON (cut, or a script error text) was never counted: the scope must not
// claim a window of 0 events.
func TestWindowsEventsTextAnswerClaimsNoWindowCount(t *testing.T) {
	ps := &fakePS{out: `not json`}
	out, err := winCall(t, ps, "windows.events", `{"contains":"disk"}`)
	if err != nil {
		t.Fatal(err)
	}
	sc, _ := out["scope"].(map[string]any)
	if _, ok := sc["events_in_window_before_contains"]; ok || sc["contains"] != "disk" {
		t.Errorf("scope: %v", sc)
	}
	if _, ok := out["note"]; ok {
		t.Errorf("a note on an answer that was not read: %v", out["note"])
	}
}

// U12 (2026-12-08): a model put a source name into contains on every call, got 0 of 4 events and
// answered "no crash". contains now also matches the source name, and when it matches none the
// window's newest events come back under events_without_contains, with a note to read them.
func TestWindowsEventsContainsMatchesTheSourceName(t *testing.T) {
	ps := &fakePS{out: `{"window":4,"missing":[],"events":[]}`}
	if _, err := winCall(t, ps, "windows.events", `{"preset":"system_crash","contains":"Kernel-Power"}`); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(ps.script, "([string]$_.ProviderName) -like $c") || !strings.Contains(ps.script, "([string]$_.Message) -like $c") {
		t.Errorf("the contains filter must test the message and the source name: %s", ps.script)
	}
}

func TestWindowsEventsContainsThatMatchesNoneShowsTheWindow(t *testing.T) {
	ps := &fakePS{out: `{"window":2,"missing":[],"events":[],"unfiltered":[` +
		`{"time":"2026-12-06T14:48:22+01:00","Id":6008,"ProviderName":"EventLog","LevelDisplayName":"Error","message":"The previous system shutdown was unexpected.","data":null},` +
		`{"time":"2026-12-06T14:48:12+01:00","Id":41,"ProviderName":"Microsoft-Windows-Kernel-Power","LevelDisplayName":"Critical","message":"The system has rebooted","data":null}]}`}
	out, err := winCall(t, ps, "windows.events", `{"preset":"system_crash","contains":"unexpected shutdown"}`)
	if err != nil {
		t.Fatal(err)
	}
	if evs, ok := out["data"].([]any); !ok || len(evs) != 0 {
		t.Fatalf("data holds only what matched: %v", out["data"])
	}
	shown, _ := out["events_without_contains"].([]any)
	if len(shown) != 2 {
		t.Fatalf("events_without_contains: %v", out["events_without_contains"])
	}
	note, _ := out["note"].(string)
	for _, want := range []string{`0 of 2 events in the window contain "unexpected shutdown"`, "newest 2 events without that filter are under events_without_contains"} {
		if !strings.Contains(note, want) {
			t.Errorf("note lacks %q: %s", want, note)
		}
	}
	// events that matched: nothing extra
	ps.out = `{"window":2,"missing":[],"events":[{"time":"2026-12-06T14:48:22+01:00","Id":6008,"ProviderName":"EventLog","message":"x"}],"unfiltered":[]}`
	out, err = winCall(t, ps, "windows.events", `{"contains":"EventLog"}`)
	if err != nil {
		t.Fatal(err)
	}
	if _, has := out["events_without_contains"]; has {
		t.Errorf("a match needs no unfiltered list: %v", out)
	}
}

// The window's events handed back when contains matched none are bounded, so an answer that
// matched nothing stays under DefaultMaxOutputBytes (an answer over it loses data and note).
func TestWindowsEventsUnfilteredListIsBounded(t *testing.T) {
	ps := &fakePS{out: `[]`}
	for limit, want := range map[int]string{100: "20", 7: "7"} {
		if _, err := winCall(t, ps, "windows.events", fmt.Sprintf(`{"contains":"Kernel-Power","limit":%d}`, limit)); err != nil {
			t.Fatal(err)
		}
		if ps.env["TC_UNFILTERED"] != want {
			t.Errorf("limit %d: TC_UNFILTERED = %q, want %q", limit, ps.env["TC_UNFILTERED"], want)
		}
	}
	if !strings.Contains(ps.script, "-First ([int]$env:TC_UNFILTERED)") {
		t.Error("the script must take the bounded count for the unfiltered list")
	}
	ev := `{"time":"2026-12-06T14:48:22+01:00","Id":41,"ProviderName":"Microsoft-Windows-Kernel-Power","message":"m"}`
	ps.out = `{"window":30,"missing":[],"events":[],"unfiltered":[` + strings.TrimSuffix(strings.Repeat(ev+",", 30), ",") + `]}`
	out, err := winCall(t, ps, "windows.events", `{"contains":"nothing like it","limit":30}`)
	if err != nil {
		t.Fatal(err)
	}
	if shown, _ := out["events_without_contains"].([]any); len(shown) != unfilteredCap {
		t.Errorf("events_without_contains holds %d events, want %d", len(shown), unfilteredCap)
	}
}
