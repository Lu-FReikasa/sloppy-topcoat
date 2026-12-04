package tools

import (
	"errors"
	"strings"
	"testing"
)

// unitHost is a host with a few units, one only remembered as not-found and one whose name no
// capability would take as input.
func unitHost(show string) *fakeCommander {
	return &fakeCommander{out: map[string]string{
		"systemctl show": show,
		"systemctl list-units": "docker.service loaded active running Docker Application Container Engine\n" +
			"plexmediaserver.service loaded active running Plex Media Server\n" +
			"ghost.service not-found inactive dead ghost.service\n" +
			"docker.socket loaded active running Docker Socket for the API\n" +
			"ssh.service loaded active running OpenBSD Secure Shell server\n",
		"systemctl list-unit-files": "docker.service enabled enabled\n" +
			"docker-compose@.service static -\n" +
			"jellyfin.service enabled enabled\n" +
			"-evil.service enabled enabled\n" +
			"nginx.service disabled enabled\n",
	}}
}

const notFound = "Id=x\nLoadState=not-found\nActiveState=inactive\n"

func TestServiceStatusNamesTheClosestUnits(t *testing.T) {
	for asked, want := range map[string][]string{
		"plex":                   {"plexmediaserver.service"},
		"Docker":                 {"docker.service", "docker.socket", "docker-compose@.service"},
		"jellyfn.service":        {"jellyfin.service"},
		"docker-compose@x":       {"docker-compose@.service"},
		"nginx":                  {"nginx.service"},
		"ghost":                  nil, // only remembered as not-found: not a suggestion
		"zzzzzz-unknown.service": nil,
	} {
		_, err := invoke(t, Options{Commander: unitHost(notFound)}, "service.status", `{"unit":"`+asked+`"}`)
		var ie *InputError
		if !errors.As(err, &ie) || !strings.Contains(err.Error(), "not found") || !strings.Contains(err.Error(), "inventory.snapshot") {
			t.Fatalf("%s: %v", asked, err)
		}
		msg := err.Error()
		if want == nil {
			if !strings.Contains(msg, "none with a similar name") {
				t.Errorf("%s: %v", asked, err)
			}
			continue
		}
		_, list, _ := strings.Cut(msg, "the closest names here: ")
		for i, w := range want {
			if !strings.Contains(list, w) {
				t.Errorf("%s: %s missing in %q", asked, w, list)
			}
			if i == 0 && !strings.HasPrefix(list, w) {
				t.Errorf("%s: %s should come first in %q", asked, w, list)
			}
		}
		for _, never := range []string{"ghost.service", "-evil.service"} {
			if strings.Contains(list, never) {
				t.Errorf("%s: suggested %s: %q", asked, never, list)
			}
		}
	}
}

func TestUnitSuggestionsAreBounded(t *testing.T) {
	var units strings.Builder
	for _, n := range []string{"a", "b", "c", "d", "e", "f", "g", "h", "i", "j"} {
		units.WriteString("app-" + n + ".service loaded active running x\n")
	}
	c := &fakeCommander{out: map[string]string{"systemctl show": notFound, "systemctl list-units": units.String()}}
	got := unitSuggestions(t.Context(), Options{Commander: c}, "app")
	if len(got) != maxUnitSuggestions {
		t.Fatalf("%v", got)
	}
}

func TestJournalLogsOfAMissingUnitNamesTheClosestUnits(t *testing.T) {
	c := unitHost(notFound)
	_, err := invoke(t, Options{Commander: c}, "journal.logs", `{"unit":"plex"}`)
	if err == nil || !strings.Contains(err.Error(), "plexmediaserver.service") {
		t.Fatalf("%v", err)
	}
	// a unit that exists but logged nothing is an empty answer, not an error
	c = unitHost("Id=docker.service\nLoadState=loaded\n")
	out, err := invoke(t, Options{Commander: c}, "journal.logs", `{"unit":"docker.service"}`)
	if err != nil || out["lines"] != float64(0) {
		t.Fatalf("%v %v", out, err)
	}
	// lines in the journal: systemd is not asked again
	c = unitHost(notFound)
	c.out["journalctl"] = "2026-09-30T07:00:00+0000 host app[1]: started\n"
	if _, err := invoke(t, Options{Commander: c}, "journal.logs", `{"unit":"app.service"}`); err != nil || c.called() != 1 {
		t.Fatalf("%v, %d calls", err, c.called())
	}
}

func TestUnitStem(t *testing.T) {
	for in, want := range map[string]string{
		"Docker-Compose@web.service": "dockercomposeweb",
		"plex":                       "plex",
		"backup.timer":               "backup",
		"my.app":                     "myapp",
	} {
		if got := unitStem(in); got != want {
			t.Errorf("%s: %s", in, got)
		}
	}
}

// The Commander cuts long output without an error: a name cut in the middle is not a suggestion.
func TestUnitSuggestionsSkipACutLastLine(t *testing.T) {
	c := &fakeCommander{out: map[string]string{
		"systemctl list-units":      "plexmediaserver.service loaded active running Plex Media Server\nplexupd",
		"systemctl list-unit-files": "plex-backup.service enabled enabled\nplexmed",
	}}
	got := unitSuggestions(t.Context(), Options{Commander: c}, "plex")
	if strings.Join(got, ",") != "plex-backup.service,plexmediaserver.service" {
		t.Fatalf("%v", got)
	}
}
