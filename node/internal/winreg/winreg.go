// Package winreg reads the few registry keys that windows.registry may read (#317, D131). The
// list is fixed (Keys, the same as proto/windows/registry.json): a caller names a key by its id and
// at most one checked parameter, never a path. HKLM is read by the node service itself (Local);
// HKCU, the person's own hive, only by the desktop helper in their session, because the service
// account has no read right on it (D131 spike d). Both are a Source: one key at a time, its values
// and its subkeys' names; the walk, the caps and the value filters are here, for every source.
package winreg

import (
	"context"
	"encoding/hex"
	"errors"
	"fmt"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"
)

// Key is one entry of the fixed list.
type Key struct {
	ID    string
	Hives []string
	Paths []string // below the hive; {param} is filled with the checked parameter
	Depth int      // 0: the key's values; 1: its subkeys' values too; ...
	// Values, when given, are the only value names returned.
	Values []string
	// Param names the parameter the paths need ("" = none).
	Param string
}

// The hives.
const (
	HKLM = "HKLM"
	HKCU = "HKCU"
)

// Keys is the fixed list of proto/windows/registry.json; TestTheListIsTheProtoFile keeps them equal.
var Keys = []Key{
	{ID: "startup.run", Hives: []string{HKLM, HKCU}, Paths: []string{`Software\Microsoft\Windows\CurrentVersion\Run`, `Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run`}},
	{ID: "startup.run_once", Hives: []string{HKLM, HKCU}, Paths: []string{`Software\Microsoft\Windows\CurrentVersion\RunOnce`, `Software\WOW6432Node\Microsoft\Windows\CurrentVersion\RunOnce`}},
	{ID: "startup.approved", Hives: []string{HKLM, HKCU}, Paths: []string{`Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved`}, Depth: 1},
	{ID: "apps.installed", Hives: []string{HKLM, HKCU}, Paths: []string{`Software\Microsoft\Windows\CurrentVersion\Uninstall`, `Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall`}, Depth: 1,
		Values: []string{"DisplayName", "DisplayVersion", "Publisher", "InstallDate", "InstallLocation", "EstimatedSize", "SystemComponent"}},
	{ID: "policies", Hives: []string{HKLM, HKCU}, Paths: []string{`Software\Policies`, `Software\Microsoft\Windows\CurrentVersion\Policies`}, Depth: 4},
	{ID: "explorer.options", Hives: []string{HKCU}, Paths: []string{`Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced`}},
	{ID: "file_association", Hives: []string{HKCU}, Paths: []string{`Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\{param}\UserChoice`, `Software\Microsoft\Windows\Shell\Associations\UrlAssociations\{param}\UserChoice`},
		Values: []string{"ProgId"}, Param: "extension"},
	{ID: "service", Hives: []string{HKLM}, Paths: []string{`SYSTEM\CurrentControlSet\Services\{param}`},
		Values: []string{"DisplayName", "Description", "Start", "DelayedAutostart", "Type", "ErrorControl", "ImagePath", "ObjectName", "Group", "DependOnService"}, Param: "service"},
	{ID: "network.profiles", Hives: []string{HKLM}, Paths: []string{`SOFTWARE\Microsoft\Windows NT\CurrentVersion\NetworkList\Profiles`}, Depth: 1,
		Values: []string{"ProfileName", "Description", "Category", "Managed", "NameType"}},
	{ID: "update.policies", Hives: []string{HKLM}, Paths: []string{`SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate`}, Depth: 1},
	{ID: "scaling", Hives: []string{HKCU}, Paths: []string{`Control Panel\Desktop`, `Control Panel\Desktop\WindowMetrics`},
		Values: []string{"LogPixels", "Win8DpiScaling", "DpiScalingVer", "AppliedDPI"}},
}

// Never are path parts no key may contain, also below a listed key (a policy key named after
// credentials is skipped): the account database, secrets, protected storage, browser profiles.
var Never = []string{"SAM", "SECURITY", "Protected Storage", "Credentials", `Microsoft\Protect`, "Cryptography", "Vault",
	`Google\Chrome\User Data`, "Mozilla", `Edge\User Data`}

// Caps of one answer.
const (
	MaxEntries   = 300 // keys with values, over all paths of one hive
	MaxValues    = 60  // values of one key
	MaxSubkeys   = 500 // subkeys looked at below one key
	MaxText      = 300 // characters of a value, a name or a path
	maxHexBinary = 32  // a binary value up to this many bytes is shown as hex
)

// Value is one registry value as a source reads it. Data is a string (REG_SZ, REG_EXPAND_SZ), a
// uint64 (REG_DWORD, REG_QWORD), a []string (REG_MULTI_SZ) or []byte (REG_BINARY and the rest).
type Value struct {
	Name string `json:"name"`
	Type string `json:"type"`
	Data any    `json:"data"`
}

// KeyData is one key: its values and the names of its subkeys.
type KeyData struct {
	Values  []Value  `json:"values"`
	Subkeys []string `json:"subkeys"`
}

// ErrNotFound says a key does not exist.
var ErrNotFound = errors.New("the key does not exist")

// Source reads one key of one hive, by its path below the hive.
type Source interface {
	Key(ctx context.Context, path string) (KeyData, error)
}

// Entry is one key that has values to show: its path below the hive, and the values by name.
type Entry struct {
	Path   string         `json:"path"`
	Values map[string]any `json:"values"`
}

// Hive is what one hive gave for one listed key.
type Hive struct {
	Hive      string   `json:"hive"`
	Entries   []Entry  `json:"entries"`
	Missing   []string `json:"missing,omitempty"` // listed paths that do not exist here
	Truncated bool     `json:"truncated,omitempty"`
	Error     string   `json:"error,omitempty"`
}

var (
	paramRes = map[string]*regexp.Regexp{
		// a file extension (.pdf) or a URL scheme (https, mailto)
		"extension": regexp.MustCompile(`^(\.[A-Za-z0-9_-]{1,16}|[a-z][a-z0-9+.-]{0,15})$`),
		"service":   regexp.MustCompile(`^[A-Za-z0-9_.-]{1,80}$`),
	}
)

// Find returns the listed key with this id.
func Find(id string) (Key, bool) {
	i := slices.IndexFunc(Keys, func(k Key) bool { return k.ID == id })
	if i < 0 {
		return Key{}, false
	}
	return Keys[i], true
}

// Resolve checks the parameter and returns the key's paths with it filled in.
func (k Key) Resolve(param string) ([]string, error) {
	switch {
	case k.Param == "" && param != "":
		return nil, fmt.Errorf("%s takes no param", k.ID)
	case k.Param != "" && !paramRes[k.Param].MatchString(param):
		return nil, fmt.Errorf("%s needs param: a %s name", k.ID, k.Param)
	case k.Param != "" && (param == "." || param == ".."):
		return nil, fmt.Errorf("%s needs param: a %s name", k.ID, k.Param)
	}
	out := make([]string, 0, len(k.Paths))
	for _, p := range k.Paths {
		p = strings.ReplaceAll(p, "{param}", param)
		if Forbidden(p) {
			return nil, fmt.Errorf("%s is never read", p)
		}
		out = append(out, p)
	}
	return out, nil
}

// Forbidden says whether a path contains a part of Never (case-insensitive, by whole path segments).
func Forbidden(path string) bool {
	p := `\` + strings.ToLower(strings.Trim(path, `\`)) + `\`
	for _, n := range Never {
		if strings.Contains(p, `\`+strings.ToLower(n)+`\`) {
			return true
		}
	}
	return false
}

// Read walks the key's paths in one hive: the values of each path and, down to the key's depth,
// of its subkeys, filtered by the key's value names and capped. A path that does not exist is
// listed under Missing; a subkey that cannot be read is skipped.
func Read(ctx context.Context, src Source, hive string, k Key, paths []string) Hive {
	h := Hive{Hive: hive, Entries: []Entry{}}
	type item struct {
		path  string
		depth int
	}
	for _, root := range paths {
		stack := []item{{root, 0}}
		for len(stack) > 0 {
			if ctx.Err() != nil {
				h.Error = ctx.Err().Error()
				return h
			}
			it := stack[len(stack)-1]
			stack = stack[:len(stack)-1]
			data, err := src.Key(ctx, it.path)
			switch {
			case errors.Is(err, ErrNotFound) && it.depth == 0:
				h.Missing = append(h.Missing, root)
				continue
			case err != nil && it.depth == 0:
				h.Error = err.Error()
				return h
			case err != nil:
				continue
			}
			if values := k.filter(data.Values, &h.Truncated); len(values) > 0 {
				if len(h.Entries) == MaxEntries {
					h.Truncated = true
					break
				}
				h.Entries = append(h.Entries, Entry{Path: cut(it.path), Values: values})
			}
			if it.depth >= k.Depth {
				continue
			}
			subs := data.Subkeys
			if len(subs) > MaxSubkeys {
				subs, h.Truncated = subs[:MaxSubkeys], true
			}
			for i := len(subs) - 1; i >= 0; i-- {
				s := subs[i]
				if s == "" || strings.Contains(s, `\`) {
					continue
				}
				p := it.path + `\` + s
				if Forbidden(p) {
					continue
				}
				stack = append(stack, item{p, it.depth + 1})
			}
		}
	}
	return h
}

func (k Key) filter(in []Value, truncated *bool) map[string]any {
	out := map[string]any{}
	for _, v := range in {
		if len(k.Values) > 0 && !slices.ContainsFunc(k.Values, func(n string) bool { return strings.EqualFold(n, v.Name) }) {
			continue
		}
		if len(out) == MaxValues {
			*truncated = true
			break
		}
		name := v.Name
		if name == "" {
			name = "(default)"
		}
		out[cut(name)] = show(v.Data)
	}
	return out
}

// show is a value as the answer carries it: texts cut, a short binary as hex, a long one by size.
func show(d any) any {
	switch v := d.(type) {
	case string:
		return cut(v)
	case []string:
		out := make([]string, 0, min(len(v), 20))
		for _, s := range v[:min(len(v), 20)] {
			out = append(out, cut(s))
		}
		return out
	case []byte:
		if len(v) <= maxHexBinary {
			return "hex:" + hex.EncodeToString(v)
		}
		return fmt.Sprintf("<binary, %d bytes>", len(v))
	case uint64, uint32, int, int64, float64:
		return v
	default:
		return nil
	}
}

func cut(s string) string {
	if utf8.RuneCountInString(s) <= MaxText {
		return s
	}
	return string([]rune(s)[:MaxText]) + "…"
}
