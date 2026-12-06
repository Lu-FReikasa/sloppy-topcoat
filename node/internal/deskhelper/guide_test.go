package deskhelper

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"testing"
)

func TestTheGuideFilesAreTheProtoFiles(t *testing.T) {
	proto, err := os.ReadFile(filepath.Join("..", "..", "..", "proto", "desktop", "guide.schema.json"))
	if err != nil {
		t.Fatal(err)
	}
	norm := func(b []byte) []byte { return bytes.ReplaceAll(b, []byte("\r\n"), []byte("\n")) }
	if !bytes.Equal(norm(proto), norm(guideSchema)) {
		t.Fatal("node/internal/deskhelper/guide.schema.json and proto/desktop/guide.schema.json differ: copy it")
	}
	b, err := os.ReadFile(filepath.Join("..", "..", "..", "proto", "desktop", "settings-pages.json"))
	if err != nil {
		t.Fatal(err)
	}
	var f struct {
		Pages []struct {
			Page string `json:"page"`
		} `json:"pages"`
	}
	if err := json.Unmarshal(b, &f); err != nil {
		t.Fatal(err)
	}
	var pages []string
	for _, p := range f.Pages {
		pages = append(pages, p.Page)
	}
	if !slices.Equal(pages, SettingsPages) {
		t.Fatalf("SettingsPages and proto/desktop/settings-pages.json differ:\n%v\n%v", SettingsPages, pages)
	}
	var in map[string]any
	if err := json.Unmarshal([]byte(GuideInputSchema), &in); err != nil || in["$defs"] == nil {
		t.Fatalf("GuideInputSchema: %v", err)
	}
}

func TestTheSharedGuideCases(t *testing.T) {
	b, err := os.ReadFile(filepath.Join("..", "..", "..", "proto", "desktop", "guide-cases.json"))
	if err != nil {
		t.Fatal(err)
	}
	var cases struct {
		Plans []struct {
			Why   string          `json:"why"`
			Plan  json.RawMessage `json:"plan"`
			Error *string         `json:"error"`
			Step  *int            `json:"step"`
			Deny  []string        `json:"deny"`
		} `json:"plans"`
		Paths []struct {
			Why  string `json:"why"`
			Path string `json:"path"`
			OK   bool   `json:"ok"`
		} `json:"paths"`
	}
	if err := json.Unmarshal(b, &cases); err != nil {
		t.Fatal(err)
	}
	for _, c := range cases.Plans {
		got := NewRules(c.Deny).CheckGuide(c.Plan)
		switch {
		case c.Error == nil && got != nil:
			t.Errorf("%s: refused as %s", c.Why, got.Code)
		case c.Error != nil && got == nil:
			t.Errorf("%s: want %s, passed", c.Why, *c.Error)
		case c.Error != nil && (got.Code != *c.Error || !samePtr(got.Step, c.Step)):
			t.Errorf("%s: want %s at %v, got %s at %v", c.Why, *c.Error, deref(c.Step), got.Code, deref(got.Step))
		}
	}
	for _, c := range cases.Paths {
		if LocalPathOK(c.Path) != c.OK {
			t.Errorf("%s: %q", c.Why, c.Path)
		}
	}
}

func samePtr(a, b *int) bool { return (a == nil) == (b == nil) && (a == nil || *a == *b) }

func deref(p *int) any {
	if p == nil {
		return nil
	}
	return *p
}

func TestTheNodeDecidesAgainOnAGuidesWindow(t *testing.T) {
	r := NewRules([]string{"banking.exe"})
	for _, c := range []struct {
		w        GuideWindow
		withheld bool
	}{
		{GuideWindow{Process: "SystemSettings.exe", Class: "ApplicationFrameWindow", Title: "Settings"}, false},
		{GuideWindow{Process: "SystemSettings.exe", Class: "ApplicationFrameWindow", Title: "Settings - InPrivate"}, true},
		{GuideWindow{Process: "banking.exe", Class: "Main", Title: "Bank"}, true},
		{GuideWindow{Process: "Topcoat.exe", Class: "Chrome_WidgetWin_1", Title: "Topcoat", PrivateCheck: "clear"}, true},
		{GuideWindow{Process: "Code.exe", Class: "Chrome_WidgetWin_1", Title: "main.go"}, true}, // no clear check
		{GuideWindow{Process: "Code.exe", Class: "Chrome_WidgetWin_1", Title: "main.go", PrivateCheck: "clear"}, false},
	} {
		if got := r.GuideWindowWithheld(c.w); got != c.withheld {
			t.Errorf("%+v: withheld %v, want %v", c.w, got, c.withheld)
		}
	}
}
