package tools

import (
	"context"
	"encoding/json"
	"errors"
	"reflect"
	"strings"
	"testing"

	"topcoat/node/internal/deskhelper"
)

func TestDesktopReaperReadsWhatTheHelperSent(t *testing.T) {
	f := &fakeDesktop{reply: deskhelper.Reply{V: 1, Reaper: &deskhelper.ReaperFiles{
		Settings: "[reaper]\nlastthemefn5=X:\\Themes\\dark.ReaperThemeZip\ndefsavepath=X:\\Songs\nvstpath64=X:\\VST\n" +
			"[recent]\nrecent01=X:\\Songs\\a.rpp\n",
		Plugins: "[vstcache]\ns.dll=01,2,Example Synth (Vendor)!!!VSTi\nbroken.dll=01\n",
		Themes:  []string{"dark.ReaperThemeZip"}, UserPlugins: []string{"reaper_reapack-x64.dll"}, Scripts: []string{"Cockos"},
	}}}
	out, err := desktopCall(t, Options{Desktop: f}, "desktop.reaper")
	if err != nil {
		t.Fatal(err)
	}
	if f.got.Op != deskhelper.OpReaper {
		t.Fatalf("asked %q", f.got.Op)
	}
	want := map[string]any{
		"installed": true, "active_theme": "dark.ReaperThemeZip", "project_folder": `X:\Songs`,
		"vst_folders": []any{`X:\VST`}, "recent_projects": []any{`X:\Songs\a.rpp`},
		"themes": []any{"dark.ReaperThemeZip"}, "user_plugins": []any{"reaper_reapack-x64.dll"}, "scripts": []any{"Cockos"},
		"reapack": true, "sws": false, "truncated": false, "masked": float64(0), "untrusted": reaperUntrusted,
		"plugins":   []any{map[string]any{"file": "s.dll", "name": "Example Synth", "vendor": "Vendor", "instrument": true}},
		"unscanned": []any{"broken.dll"},
	}
	if !reflect.DeepEqual(out, want) {
		t.Fatalf("got %#v", out)
	}
}

func TestDesktopReaperMasksASecretInAPath(t *testing.T) {
	f := &fakeDesktop{reply: deskhelper.Reply{V: 1, Reaper: &deskhelper.ReaperFiles{
		Settings: "[recent]\nrecent01=X:\\password=hunter2secret\\a.rpp\n",
	}}}
	out, err := desktopCall(t, Options{Desktop: f}, "desktop.reaper")
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(out)
	if strings.Contains(string(raw), "hunter2secret") || out["masked"].(float64) < 1 {
		t.Fatalf("%s", raw)
	}
}

func TestDesktopReaperSaysWhyThereIsNothing(t *testing.T) {
	out, err := desktopCall(t, Options{Desktop: &fakeDesktop{reply: deskhelper.Reply{V: 1, Missing: true}}}, "desktop.reaper")
	if err != nil || out["installed"] != false {
		t.Fatalf("%v %v", out, err)
	}
	for _, tc := range []struct {
		err  error
		says string
	}{
		{deskhelper.ErrNoHelper, "no desktop helper runs"},
		{errors.New("desktop helper: unknown request"), "older than the node"},
	} {
		c, _ := NewRegistry(Options{Desktop: &fakeDesktop{err: tc.err}}).Get("desktop.reaper")
		if _, err := c.Invoke(context.Background(), json.RawMessage(`{}`)); err == nil || !strings.Contains(err.Error(), tc.says) {
			t.Errorf("%v: got %v", tc.err, err)
		}
	}
}
