package winreg

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestTheListIsTheProtoFile(t *testing.T) {
	b, err := os.ReadFile(filepath.Join("..", "..", "..", "proto", "windows", "registry.json"))
	if err != nil {
		t.Fatal(err)
	}
	var f struct {
		Keys []struct {
			ID     string   `json:"id"`
			Hives  []string `json:"hives"`
			Paths  []string `json:"paths"`
			Depth  int      `json:"depth"`
			Values []string `json:"values"`
			Param  string   `json:"param"`
		} `json:"keys"`
		Never []string `json:"never"`
	}
	if err := json.Unmarshal(b, &f); err != nil {
		t.Fatal(err)
	}
	if len(f.Keys) != len(Keys) || !slices.Equal(f.Never, Never) {
		t.Fatal("node/internal/winreg and proto/windows/registry.json differ")
	}
	for i, k := range f.Keys {
		g := Keys[i]
		if k.ID != g.ID || !slices.Equal(k.Hives, g.Hives) || !slices.Equal(k.Paths, g.Paths) || k.Depth != g.Depth ||
			!slices.Equal(k.Values, g.Values) || k.Param != g.Param {
			t.Errorf("%s differs from the proto file", k.ID)
		}
	}
}

func TestNoListedKeyTouchesSecrets(t *testing.T) {
	for _, k := range Keys {
		for _, p := range k.Paths {
			if Forbidden(strings.ReplaceAll(p, "{param}", "x")) {
				t.Errorf("%s lists %s", k.ID, p)
			}
			for _, h := range k.Hives {
				if h != HKLM && h != HKCU {
					t.Errorf("%s: hive %s", k.ID, h)
				}
			}
			if (k.Param != "") != strings.Contains(p, "{param}") {
				t.Errorf("%s: param and path disagree", k.ID)
			}
		}
	}
	for _, p := range []string{`SAM\SAM`, `SECURITY`, `Software\Microsoft\Protect\x`, `software\policies\microsoft\credentials`, `x\Mozilla\Firefox`} {
		if !Forbidden(p) {
			t.Errorf("%s is not forbidden", p)
		}
	}
	if Forbidden(`Software\Samsung`) || Forbidden(`Software\Policies\Microsoft\Windows\CredentialsDelegation`) {
		t.Error("a part matches only as a whole path segment")
	}
}

func TestParamsAreCheckedBeforeTheyBecomePaths(t *testing.T) {
	svc, _ := Find("service")
	if p, err := svc.Resolve("Spooler"); err != nil || p[0] != `SYSTEM\CurrentControlSet\Services\Spooler` {
		t.Fatal(p, err)
	}
	for _, bad := range []string{"", `Spooler\..\..\SAM`, "Spool er", "..", ".", strings.Repeat("a", 81)} {
		if _, err := svc.Resolve(bad); err == nil {
			t.Errorf("service %q accepted", bad)
		}
	}
	fa, _ := Find("file_association")
	for _, ok := range []string{".pdf", "https", "mailto"} {
		if _, err := fa.Resolve(ok); err != nil {
			t.Errorf("%s: %v", ok, err)
		}
	}
	for _, bad := range []string{"pdf\\x", ".p/df", "HTTP", ""} {
		if _, err := fa.Resolve(bad); err == nil {
			t.Errorf("extension %q accepted", bad)
		}
	}
	run, _ := Find("startup.run")
	if _, err := run.Resolve("x"); err == nil {
		t.Error("a key without a param took one")
	}
	if _, ok := Find("SAM"); ok {
		t.Error("an unlisted id was found")
	}
}

type fakeSource map[string]any // path -> KeyData or error

func (f fakeSource) Key(_ context.Context, path string) (KeyData, error) {
	switch v := f[path].(type) {
	case KeyData:
		return v, nil
	case error:
		return KeyData{}, v
	}
	return KeyData{}, ErrNotFound
}

func TestReadWalksToTheKeysDepthAndFiltersValues(t *testing.T) {
	k, _ := Find("apps.installed")
	paths, _ := k.Resolve("")
	root := paths[0]
	src := fakeSource{
		root: KeyData{Values: []Value{{Name: "x", Type: "string", Data: "not listed"}}, Subkeys: []string{"App", "Broken", "Credentials"}},
		root + `\App`: KeyData{
			Values: []Value{
				{Name: "DisplayName", Type: "string", Data: "App"},
				{Name: "EstimatedSize", Type: "number", Data: uint64(1234)},
				{Name: "UninstallString", Type: "string", Data: "not listed"},
			},
			Subkeys: []string{"Deeper"},
		},
		root + `\App\Deeper`:  KeyData{Values: []Value{{Name: "DisplayName", Type: "string", Data: "too deep"}}},
		root + `\Broken`:      errors.New("access denied"),
		root + `\Credentials`: KeyData{Values: []Value{{Name: "DisplayName", Type: "string", Data: "never"}}},
	}
	h := Read(context.Background(), src, HKLM, k, paths)
	if h.Error != "" || len(h.Entries) != 1 || !slices.Equal(h.Missing, paths[1:]) {
		t.Fatalf("%+v", h)
	}
	e := h.Entries[0]
	if e.Path != root+`\App` || len(e.Values) != 2 || e.Values["DisplayName"] != "App" || e.Values["EstimatedSize"] != uint64(1234) {
		t.Fatalf("%+v", e)
	}
}

func TestReadShowsValuesCutAndCapped(t *testing.T) {
	k, _ := Find("startup.approved")
	paths, _ := k.Resolve("")
	var many []Value
	for i := range MaxValues + 5 {
		many = append(many, Value{Name: strings.Repeat("v", i+1), Type: "string", Data: "x"})
	}
	src := fakeSource{
		paths[0]: KeyData{Subkeys: []string{"Run", "Run32"}},
		paths[0] + `\Run`: KeyData{Values: []Value{
			{Name: "On", Type: "binary", Data: []byte{2, 0, 0, 0}},
			{Name: "Big", Type: "binary", Data: make([]byte, 100)},
			{Name: "", Type: "string", Data: strings.Repeat("ä", MaxText+4)},
			{Name: "List", Type: "strings", Data: []string{"a", "b"}},
		}},
		paths[0] + `\Run32`: KeyData{Values: many},
	}
	h := Read(context.Background(), src, HKCU, k, paths)
	if len(h.Entries) != 2 || !h.Truncated {
		t.Fatalf("%+v", h)
	}
	v := h.Entries[0].Values
	if v["On"] != "hex:02000000" || v["Big"] != "<binary, 100 bytes>" || len([]rune(v["(default)"].(string))) != MaxText+1 ||
		!slices.Equal(v["List"].([]string), []string{"a", "b"}) {
		t.Fatalf("%v", v)
	}
	if len(h.Entries[1].Values) != MaxValues {
		t.Fatalf("%d values", len(h.Entries[1].Values))
	}
}

func TestReadSaysWhenTheKeyCannotBeRead(t *testing.T) {
	k, _ := Find("scaling")
	paths, _ := k.Resolve("")
	h := Read(context.Background(), fakeSource{paths[0]: errors.New("no helper")}, HKCU, k, paths)
	if h.Error != "no helper" {
		t.Fatalf("%+v", h)
	}
}
