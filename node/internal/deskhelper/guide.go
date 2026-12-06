package deskhelper

// Guides (D131, #318): a fixed plan of steps the person does themselves. The node checks a plan
// with the same rules as the hub and the helper (proto/desktop/guide-cases.json keeps the three
// alike), by hand: the JSON Schema library is test-only in the node, and the hub validates the
// input against GuideInputSchema anyway.

import (
	"bytes"
	_ "embed"
	"encoding/json"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"
)

// The guide ops (#318); a guide opens a place and draws a frame but changes nothing in any app.
const (
	OpGuideStart   = "guide_start"
	OpGuideStatus  = "guide_status"
	OpGuideControl = "guide_control"
)

// MaxGuideSteps is the most steps of a guide.
const MaxGuideSteps = 12

// guideSchema is proto/desktop/guide.schema.json; TestTheGuideFilesAreTheProtoFiles keeps it equal.
//
//go:embed guide.schema.json
var guideSchema []byte

// SettingsPages are the pages of proto/desktop/settings-pages.json (the same test keeps them equal).
var SettingsPages = []string{
	"about", "activation", "appsfeatures", "autoplay", "backup", "batterysaver", "bluetooth", "clipboard",
	"colors", "connecteddevices", "dateandtime", "defaultapps", "deliveryoptimization", "developers",
	"display", "easeofaccess-audio", "easeofaccess-closedcaptioning", "easeofaccess-cursor",
	"easeofaccess-display", "easeofaccess-highcontrast", "easeofaccess-keyboard", "easeofaccess-magnifier",
	"easeofaccess-mousepointer", "easeofaccess-narrator", "emailandaccounts", "fonts", "gaming-gamebar",
	"gaming-gamemode", "lockscreen", "mousetouchpad", "multitasking", "network-advancedsettings",
	"network-airplanemode", "network-ethernet", "network-mobilehotspot", "network-proxy", "network-status",
	"network-vpn", "network-wifi", "nightlight", "notifications", "optionalfeatures", "otherusers", "pen",
	"personalization", "personalization-background", "personalization-start", "powersleep", "printers",
	"privacy", "privacy-location", "privacy-microphone", "privacy-webcam", "recovery", "regionlanguage",
	"remotedesktop", "signinoptions", "sound", "sound-devices", "speech", "startupapps", "storagesense",
	"taskbar", "themes", "troubleshoot", "typing", "usb", "videoplayback", "windowsupdate",
	"windowsupdate-history", "windowsupdate-options", "workplace", "yourinfo",
}

// GuideInputSchema is the input schema of desktop.guide: {"plan": <the guide schema>}, with the
// schema's $defs moved to the root so its references still resolve.
var GuideInputSchema = func() string {
	var s map[string]any
	if err := json.Unmarshal(guideSchema, &s); err != nil {
		panic("guide.schema.json: " + err.Error())
	}
	defs := s["$defs"]
	for _, k := range []string{"$schema", "$id", "$defs", "title"} {
		delete(s, k)
	}
	b, err := json.Marshal(map[string]any{
		"type": "object", "additionalProperties": false, "required": []string{"plan"},
		"properties": map[string]any{"plan": s}, "$defs": defs,
	})
	if err != nil {
		panic(err)
	}
	return string(b)
}()

// GuideRefusal is why a plan is refused: a code of proto/desktop/guide-cases.json and the index of
// the first step that breaks a rule (nil for the schema).
type GuideRefusal struct {
	Code string `json:"code"`
	Step *int   `json:"step,omitempty"`
}

type guideWindow struct {
	Process *string `json:"process"`
	Class   *string `json:"class"`
}

type guidePart struct {
	ControlType *string `json:"control_type"`
	Name        *string `json:"name"`
}

type guideTarget struct {
	Window       *guideWindow `json:"window"`
	Path         []guidePart  `json:"path"`
	AutomationID *string      `json:"automation_id"`
}

type guideOpen struct {
	Kind *string `json:"kind"`
	Page *string `json:"page"`
	Path *string `json:"path"`
}

type guideExpect struct {
	Kind   *string      `json:"kind"`
	Target *guideTarget `json:"target"`
	State  *string      `json:"state"`
	Window *guideWindow `json:"window"`
}

type guideStep struct {
	Open     *guideOpen   `json:"open"`
	Target   *guideTarget `json:"target"`
	Say      *string      `json:"say"`
	Expect   *guideExpect `json:"expect"`
	TimeoutS *int         `json:"timeout_s"`
}

type guidePlan struct {
	V     *int        `json:"v"`
	Steps []guideStep `json:"steps"`
}

func runes(s string, lo, hi int) bool {
	n := utf8.RuneCountInString(s)
	return n >= lo && n <= hi
}

func noControl(s string) bool {
	return !strings.ContainsFunc(s, func(r rune) bool { return r < 0x20 || r == 0x7f })
}

// plainLine is one line without zero-width or bidirectional control characters: a step's line
// must read on the screen as it reads on the card.
// hiddenRunes are what a step's line may not hold: control characters (C0, C1), the line and
// paragraph separators and the format characters (Unicode 15.1 category Cf: zero-width,
// bidirectional, soft hyphen, invisible operators, tags). The same set as the schema's say pattern
// and the helper's check; written out, not unicode.Cf, so a Go release with newer tables does not
// make the node disagree with them.
var hiddenRunes = [][2]rune{
	{0x0000, 0x001f}, {0x007f, 0x009f}, {0x00ad, 0x00ad}, {0x0600, 0x0605}, {0x061c, 0x061c},
	{0x06dd, 0x06dd}, {0x070f, 0x070f}, {0x0890, 0x0891}, {0x08e2, 0x08e2}, {0x180e, 0x180e},
	{0x200b, 0x200f}, {0x2028, 0x202e}, {0x2060, 0x206f}, {0xfeff, 0xfeff}, {0xfff9, 0xfffb},
	{0x110bd, 0x110bd}, {0x110cd, 0x110cd}, {0x13430, 0x1343f}, {0x1bca0, 0x1bca3},
	{0x1d173, 0x1d17a}, {0xe0001, 0xe0001}, {0xe0020, 0xe007f},
}

func plainLine(s string) bool {
	return !strings.ContainsFunc(s, func(r rune) bool {
		for _, h := range hiddenRunes {
			if h[0] <= r && r <= h[1] {
				return true
			}
		}
		return false
	})
}

func processOK(p *string) bool {
	if p == nil || !runes(*p, 5, 64) || !strings.HasSuffix(strings.ToLower(*p), ".exe") {
		return false
	}
	return noControl(*p) && !strings.ContainsAny(strings.TrimSuffix(*p, (*p)[len(*p)-4:]), `\/:*?"<>|`)
}

func windowOK(w *guideWindow) bool {
	return w != nil && processOK(w.Process) && w.Class != nil && runes(*w.Class, 1, 128)
}

func targetOK(t *guideTarget) bool {
	if t == nil || !windowOK(t.Window) || len(t.Path) < 1 || len(t.Path) > 16 {
		return false
	}
	for _, p := range t.Path {
		if p.ControlType == nil || p.Name == nil || !runes(*p.ControlType, 1, 32) || utf8.RuneCountInString(*p.Name) > 200 {
			return false
		}
		if strings.ContainsFunc(*p.ControlType, func(r rune) bool { return r > unicode.MaxASCII || !unicode.IsLetter(r) }) {
			return false
		}
	}
	return t.AutomationID == nil || runes(*t.AutomationID, 1, 128)
}

func openOK(o *guideOpen) bool {
	if o == nil {
		return true
	}
	switch {
	case o.Kind == nil:
		return false
	case *o.Kind == "settings" && o.Page != nil && o.Path == nil:
		return runes(*o.Page, 1, 64) && !strings.ContainsFunc(*o.Page, func(r rune) bool {
			return !pageRune(r)
		})
	case *o.Kind == "explorer_select" && o.Path != nil && o.Page == nil:
		return runes(*o.Path, 3, 260)
	}
	return false
}

func expectOK(e *guideExpect) bool {
	if e == nil || e.Kind == nil {
		return false
	}
	switch *e.Kind {
	case "appears": // what appears is named: the step's own target is there already
		return e.State == nil && e.Window == nil && targetOK(e.Target)
	case "gone", "selected", "expanded", "focused":
		return e.State == nil && e.Window == nil && (e.Target == nil || targetOK(e.Target))
	case "toggled":
		return e.State != nil && (*e.State == "on" || *e.State == "off") && e.Window == nil &&
			(e.Target == nil || targetOK(e.Target))
	case "window":
		return e.Target == nil && e.State == nil && windowOK(e.Window)
	}
	return false
}

func stepOK(s guideStep) bool {
	return openOK(s.Open) && targetOK(s.Target) && s.Say != nil && runes(*s.Say, 1, 120) && plainLine(*s.Say) &&
		expectOK(s.Expect) && (s.TimeoutS == nil || (*s.TimeoutS >= 5 && *s.TimeoutS <= 600))
}

func pageRune(r rune) bool { return r >= 'a' && r <= 'z' || r >= '0' && r <= '9' || r == '-' }

func isLetter(b byte) bool { return b >= 'a' && b <= 'z' || b >= 'A' && b <= 'Z' }

// LocalPathOK is a plain absolute path on a drive letter: no UNC or device path (Windows would
// send the person's NTLM hash to a server), no stream, no wildcard, no quote or comma, no "." or
// ".." and no segment Windows would rename (a trailing dot or space).
func LocalPathOK(p string) bool {
	if utf8.RuneCountInString(p) > 260 || len(p) < 3 || !isLetter(p[0]) ||
		p[1] != ':' || p[2] != '\\' {
		return false
	}
	rest := p[3:]
	if strings.ContainsFunc(rest, func(r rune) bool { return r < 0x20 || strings.ContainsRune(`"*?<>|,/:`, r) }) {
		return false
	}
	if rest == "" {
		return true
	}
	for _, seg := range strings.Split(rest, `\`) {
		if seg == "" || seg == "." || seg == ".." || strings.HasSuffix(seg, ".") || strings.HasSuffix(seg, " ") ||
			deviceName(seg) {
			return false
		}
	}
	return true
}

// deviceName reports a name Windows keeps for a device in every folder (NUL, COM1), also with an
// extension (NUL.txt) and spaces before it (aux .txt): Explorer would open the device, not a file.
func deviceName(seg string) bool {
	stem, _, _ := strings.Cut(seg, ".")
	stem = strings.ToUpper(strings.TrimRight(stem, " "))
	switch stem {
	case "CON", "PRN", "AUX", "NUL":
		return true
	}
	rs := []rune(stem)
	if len(rs) != 4 || (string(rs[:3]) != "COM" && string(rs[:3]) != "LPT") {
		return false
	}
	d := rs[3]
	return ('1' <= d && d <= '9') || d == '\u00b9' || d == '\u00b2' || d == '\u00b3'
}

// GuideRefusal names why a program may never be a guide's target or awaited window: denied_target
// (the deny list, Topcoat's own programs, config.tools.desktop_deny) or browser_target (a listed
// browser: its page is not readable, and Topcoat's web GUI may be in it). "" when it may.
func (r Rules) GuideRefusal(process string) string {
	switch {
	case r.deniedProcess(process):
		return "denied_target"
	case slices.Contains(r.browsers, image(process)):
		return "browser_target"
	}
	return ""
}

// CheckGuide checks a plan; nil when it may be started.
func (r Rules) CheckGuide(raw json.RawMessage) *GuideRefusal {
	invalid := &GuideRefusal{Code: "invalid_plan"}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	var plan guidePlan
	if err := dec.Decode(&plan); err != nil || dec.More() {
		return invalid
	}
	if plan.V == nil || *plan.V != 1 || len(plan.Steps) < 1 || len(plan.Steps) > MaxGuideSteps {
		return invalid
	}
	for _, s := range plan.Steps {
		if !stepOK(s) {
			return invalid
		}
	}
	for i, s := range plan.Steps {
		at := func(code string) *GuideRefusal { return &GuideRefusal{Code: code, Step: &i} }
		if o := s.Open; o != nil {
			if *o.Kind == "settings" && !slices.Contains(SettingsPages, *o.Page) {
				return at("unknown_page")
			}
			if *o.Kind == "explorer_select" && !LocalPathOK(*o.Path) {
				return at("bad_path")
			}
		}
		windows := []*guideWindow{s.Target.Window}
		switch {
		case s.Expect.Window != nil:
			windows = append(windows, s.Expect.Window)
		case s.Expect.Target != nil:
			windows = append(windows, s.Expect.Target.Window)
		}
		for _, w := range windows {
			if code := r.GuideRefusal(*w.Process); code != "" {
				return at(code)
			}
		}
	}
	return nil
}

// GuideWindow is the target window's facts in a guide event, for the node's second decision.
type GuideWindow struct {
	Process      string `json:"process"`
	Class        string `json:"class"`
	Title        string `json:"title"`
	AppID        string `json:"app_id,omitempty"`
	PrivateCheck string `json:"private_check,omitempty"`
}

// GuideEvent is one step event of a guide: State is active, done, timeout, lost, skipped or
// stopped; Reason says why a guide ended early; Offscreen that an active target needs scrolling.
type GuideEvent struct {
	N         uint64       `json:"n"`
	Step      int          `json:"step"`
	State     string       `json:"state"`
	Reason    string       `json:"reason,omitempty"`
	Offscreen bool         `json:"offscreen,omitempty"`
	Window    *GuideWindow `json:"window,omitempty"`
}

// GuideWindowWithheld decides again, on the facts the helper reported, whether the guide may go on
// in that window: the reading rules, and never a program a guide may not target.
func (r Rules) GuideWindowWithheld(w GuideWindow) bool {
	_, withheld, _ := r.FilterWindows([]Window{{Process: w.Process, Class: w.Class, Title: w.Title, AppID: w.AppID, PrivateCheck: w.PrivateCheck}})
	return withheld > 0 || r.GuideRefusal(w.Process) != ""
}
