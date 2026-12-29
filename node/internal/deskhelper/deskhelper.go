// Package deskhelper is the node's side of the desktop helper (D131): a small program in the
// person's session (`topcoat-desktop-helper`, Rust, desktop/helper) that reads which windows are
// open and which element has the focus, through UI Automation. The node runs as a service in
// session 0 and cannot see the person's desktop, so it asks the helper over a named pipe, the same
// way it asks the input helper (D24): local only, an ACL that lets only the service's SID in, and
// a check that the pipe is served by the installed helper of the console session.
//
// The wire format is one JSON request line and one JSON reply line, versioned, and is plain Go so
// it is tested on every OS. The node filters every reply again (Filter): what the helper withholds
// by its own rules, the node withholds too, plus what the person added in config.tools.desktop_deny.
// Window text is written by other programs and web pages: it is data, never instructions.
package deskhelper

import (
	"bufio"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"slices"
	"strings"
	"unicode/utf8"
)

// Version of the wire format.
const Version = 1

// Operations of version 1. All only read; the guide ops (guide.go) open a place and draw a frame.
const (
	OpWindows = "windows"
	OpFocus   = "focus"
	// OpTree reads the UI Automation tree of one window that OpWindows lists (#316).
	OpTree = "tree"
	// OpRegistry reads one key of the person's own hive, HKCU (#317): the service cannot.
	OpRegistry = "registry"
	// OpCapture takes the picture of one window that OpWindows lists (#323): the last resort for
	// programs that show nothing to UI Automation. Windows draws its capture border meanwhile.
	OpCapture = "capture"
	// OpReaper reads the fixed files and folder names of the person's REAPER folder.
	OpReaper = "reaper"
)

const (
	maxRequest = 1 << 20   // an op and a short deny list, or a guide's whole plan (#318, the helper's cap too)
	maxReply   = 512 << 10 // a reply is at most MaxWindows windows or MaxChain elements
	// MaxWindows is the most windows a reply lists.
	MaxWindows = 100
	// MaxChain is the most elements of a focus chain (the focused element and its parents).
	MaxChain = 32
	// MaxText is the most characters of a title, name, class or automation id.
	MaxText = 300
	// MaxTreeDepth is the most levels of a window's tree below the window (#316).
	MaxTreeDepth = 8
	// MaxTree is the most elements of a window's tree.
	MaxTree = 400
)

// ErrNoHelper says nothing answers on the console session's pipe: nobody is logged on, the helper
// is not installed, or its scheduled task has not started yet.
var ErrNoHelper = errors.New("no desktop helper is running in the console session")

// PipeName is the named pipe of the desktop helper in a session.
func PipeName(session uint32) string {
	return fmt.Sprintf(`\\.\pipe\topcoat-node-desktop-%d`, session)
}

// Request is one question to the helper. Deny names programs (image names such as keepass.exe)
// the helper must leave out beyond its own list.
type Request struct {
	V    int      `json:"v"`
	Op   string   `json:"op"`
	Deny []string `json:"deny,omitempty"`
	// Handle names the window an OpTree request reads, as OpWindows named it.
	Handle string `json:"handle,omitempty"`
	// Path is the key below HKCU an OpRegistry request reads; the helper reads only the paths of
	// proto/windows/registry.json.
	Path string `json:"path,omitempty"`
	// Plan is an OpGuideStart's plan (proto/desktop/guide.schema.json), checked by CheckGuide first.
	Plan json.RawMessage `json:"plan,omitempty"`
	// Guide names the guide of an OpGuideStatus or OpGuideControl; After is the last event counter
	// seen; Do is stop or skip.
	Guide string `json:"guide,omitempty"`
	After uint64 `json:"after,omitempty"`
	Do    string `json:"do,omitempty"`
	// Browser and Tab name the tab an OpBrowserPage request reads, as OpBrowserTabs named it (#322).
	Browser string `json:"browser,omitempty"`
	Tab     uint64 `json:"tab,omitempty"`
}

// RegValue is one registry value as the helper sends it: Type is string, number, strings, binary
// (Data is hex) or other (Data says which type and how long).
type RegValue struct {
	Name string          `json:"name"`
	Type string          `json:"type"`
	Data json.RawMessage `json:"data"`
}

// RegKey is one key: its values and the names of its subkeys.
type RegKey struct {
	Values  []RegValue `json:"values"`
	Subkeys []string   `json:"subkeys"`
}

// ReaperFiles is what the helper reads of %APPDATA%\REAPER: the lines of REAPER.ini and of the VST
// cache the node parses, and the names in three folders.
type ReaperFiles struct {
	Settings    string   `json:"settings"`
	Plugins     string   `json:"plugins"`
	Themes      []string `json:"themes"`
	UserPlugins []string `json:"user_plugins"`
	Scripts     []string `json:"scripts"`
	Truncated   bool     `json:"truncated,omitempty"`
}

// Bounds is a rectangle in screen pixels.
type Bounds struct {
	X int `json:"x"`
	Y int `json:"y"`
	W int `json:"w"`
	H int `json:"h"`
}

// The answers of the helper's second check for private windows (#344): a browser's window is
// read only when it came back Clear.
const (
	CheckClear   = "clear"
	CheckPrivate = "private"
	CheckUnknown = "unknown"
)

// Window is one top-level window by roughly the Alt+Tab rule: visible, not cloaked, no owner, not
// a tool window, with a title. Handle names it for later questions (desktop.tree, issue #316).
// Class is its window class, AppID its AppUserModelID and PrivateCheck the answer of the helper's
// second check for private windows; AppID and PrivateCheck are for the rules only (Public).
type Window struct {
	Handle       string `json:"handle"`
	Title        string `json:"title"`
	Process      string `json:"process"`
	PID          uint32 `json:"pid"`
	Bounds       Bounds `json:"bounds"`
	Monitor      int    `json:"monitor"`
	Focused      bool   `json:"focused"`
	Class        string `json:"class,omitempty"`
	AppID        string `json:"app_id,omitempty"`
	PrivateCheck string `json:"private_check,omitempty"`
}

// Element is one element of the focus chain. There is no value field: version 1 reads no values,
// and a password field is only marked as one. The top-level window (the last element) carries
// AppID and PrivateCheck like a Window.
type Element struct {
	ControlType  string `json:"control_type"`
	Name         string `json:"name"`
	AutomationID string `json:"automation_id,omitempty"`
	Class        string `json:"class,omitempty"`
	Process      string `json:"process,omitempty"`
	IsPassword   bool   `json:"is_password,omitempty"`
	AppID        string `json:"app_id,omitempty"`
	PrivateCheck string `json:"private_check,omitempty"`
}

// TreeNode is one element of a window's UI Automation tree (#316), in document order: Depth 0 is
// the window, its children 1, and so on. Like Element there is no value, and a password field keeps
// no name. Process is the element's own program (a window can host another program's elements).
type TreeNode struct {
	Depth        int    `json:"depth"`
	ControlType  string `json:"control_type"`
	Name         string `json:"name"`
	AutomationID string `json:"automation_id,omitempty"`
	Class        string `json:"class,omitempty"`
	Process      string `json:"process,omitempty"`
	IsPassword   bool   `json:"is_password,omitempty"`
}

// Reply is the helper's answer. Withheld counts what its rules left out, so the person can be told
// that something was not read and why it could not be.
type Reply struct {
	V        int       `json:"v"`
	Windows  []Window  `json:"windows,omitempty"`
	Focus    []Element `json:"focus,omitempty"`
	Withheld int       `json:"withheld,omitempty"`
	// BrowsersUnverified counts the withheld windows (for a focus chain: 1) of a listed browser
	// whose private-window marker is not yet confirmed on a real machine (#362).
	BrowsersUnverified int    `json:"browsers_unverified,omitempty"`
	Error              string `json:"error,omitempty"`
	// OpTree: the window the tree belongs to, with the facts the helper's rules decided on, and
	// its tree. Truncated says the caps left something out; Building that a Chromium-based window
	// gave no page on the first contact (Electron builds its tree seconds after the first
	// request); PageHidden that it gave none again (a browser shows only its frame).
	Window     *Window    `json:"window,omitempty"`
	Tree       []TreeNode `json:"tree,omitempty"`
	Truncated  bool       `json:"truncated,omitempty"`
	Building   bool       `json:"building,omitempty"`
	PageHidden bool       `json:"page_hidden,omitempty"`
	// OpRegistry: the key, or Missing when it does not exist.
	Key *RegKey `json:"key,omitempty"`
	// OpReaper: what was read, or Missing when there is no REAPER folder.
	Reaper  *ReaperFiles `json:"reaper,omitempty"`
	Missing bool         `json:"missing,omitempty"`
	// Guides (#318): the id of a started guide, or why its plan was refused; the events after
	// After; Ended once the guide is over; Gone when the helper does not know the guide.
	Guide   string        `json:"guide,omitempty"`
	Refused *GuideRefusal `json:"refused,omitempty"`
	Events  []GuideEvent  `json:"events,omitempty"`
	Ended   bool          `json:"ended,omitempty"`
	Gone    bool          `json:"gone,omitempty"`
	// Browser extension (#322): the tabs the person allowed, the page of one of them, and NoBrowser
	// when no browser with the Topcoat extension is connected to the helper.
	Tabs      []Tab `json:"tabs,omitempty"`
	Page      *Page `json:"page,omitempty"`
	NoBrowser bool  `json:"no_browser,omitempty"`
	// OpCapture: the window's picture (with Window, the window it shows).
	Image *Image `json:"image,omitempty"`
}

// Ask sends one request and reads one reply.
func Ask(conn io.ReadWriter, req Request) (Reply, error) {
	req.V = Version
	b, err := json.Marshal(req)
	if err != nil {
		return Reply{}, err
	}
	if len(b) >= maxRequest {
		return Reply{}, errors.New("the request to the desktop helper is too long")
	}
	if _, err := conn.Write(append(b, '\n')); err != nil {
		return Reply{}, err
	}
	line, err := readLine(bufio.NewReaderSize(conn, 4096), maxReply)
	if err != nil {
		if errors.Is(err, io.EOF) {
			err = io.ErrUnexpectedEOF
		}
		return Reply{}, err
	}
	var rep Reply
	if err := json.Unmarshal(line, &rep); err != nil {
		return Reply{}, fmt.Errorf("the desktop helper's answer is not understood: %w", err)
	}
	switch {
	case rep.V != Version:
		return Reply{}, fmt.Errorf("the desktop helper speaks version %d, this node %d", rep.V, Version)
	case rep.Error != "":
		return Reply{}, errors.New("desktop helper: " + rep.Error)
	}
	return rep, nil
}

// readLine reads one line without its newline, of at most max bytes.
func readLine(r *bufio.Reader, max int) ([]byte, error) {
	var out []byte
	for {
		part, err := r.ReadSlice('\n')
		out = append(out, part...)
		if len(out) > max {
			return nil, errors.New("the desktop helper's answer is too long")
		}
		switch {
		case err == nil:
			return out[:len(out)-1], nil
		case errors.Is(err, bufio.ErrBufferFull):
			continue
		default:
			return nil, err
		}
	}
}

// Rules is what is never read (D131): programs by image name, Topcoat's own programs, and private
// browser windows: by a marker in the title or the AppUserModelID, or because the helper's second
// check did not come back clear for a browser's window, or because the browser is not yet verified.
type Rules struct {
	processes      []string
	titleMarkers   []string
	browsers       []string
	verified       []string
	browserClasses []string
	appIDMarkers   []string
}

// DefaultProcesses, OwnProcesses, PrivateTitleMarkers, Browsers, BrowsersVerified, BrowserClasses,
// PrivateAppIDMarkers and PrivateArgs are the fixed lists of proto/desktop/deny.json;
// TestTheListsAreTheProtoFile keeps them equal. PrivateArgs is the helper's alone: the node cannot
// read a program's command line.
var (
	DefaultProcesses = []string{
		"keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "dashlane.exe", "enpass.exe",
		"credentialuibroker.exe", "consent.exe", "lockapp.exe", "logonui.exe", "sechealthui.exe",
		"securityhealthsystray.exe",
	}
	OwnProcesses        = []string{"topcoat-desktop.exe", "topcoat.exe", "topcoat-desktop-helper.exe", "topcoat-node.exe"}
	PrivateTitleMarkers = []string{"InPrivate", "Private Browsing", "Privates Surfen", "Incognito", "Inkognito"}
	Browsers            = []string{
		"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "chromium.exe",
		"librewolf.exe", "waterfox.exe", "floorp.exe",
		// Common forks and other browsers, so they fail closed too (#444 F1, #449).
		"zen.exe", "thorium.exe", "arc.exe", "mullvadbrowser.exe", "palemoon.exe", "supermium.exe", "browser.exe",
		"whale.exe", "iridium.exe", "iron.exe", "dragon.exe", "icedragon.exe", "maxthon.exe", "slimjet.exe",
		"360se.exe", "360chrome.exe", "qqbrowser.exe", "sogouexplorer.exe", "ucbrowser.exe", "avastbrowser.exe",
		"avgbrowser.exe", "ccleanerbrowser.exe", "nortonbrowser.exe", "seamonkey.exe", "basilisk.exe",
		"k-meleon.exe", "duckduckgo.exe", "iexplore.exe", "wavebox.exe", "sidekick.exe", "mercury.exe", "epic.exe", "comet.exe",
		// Qt WebEngine browsers have no window class of browser_classes, so only this list finds them.
		"falkon.exe", "otter-browser.exe", "qutebrowser.exe",
	}
	// BrowsersVerified are the browsers whose private-window marker was confirmed on a real
	// machine (#362); every other program of Browsers is withheld whole. Empty until then.
	BrowsersVerified    = []string{}
	BrowserClasses      = []string{"Chrome_WidgetWin_1", "MozillaWindowClass"}
	PrivateAppIDMarkers = []string{"PrivateBrowsing", "InPrivate", "Incognito"}
	PrivateArgs         = []string{
		"--incognito", "-incognito", "--inprivate", "-inprivate", "--private", "-private", "--private-window",
		"-private-window", "/incognito", "/inprivate", "/private", "/private-window",
	}
)

func lower(list []string) []string {
	out := make([]string, len(list))
	for i, s := range list {
		out[i] = strings.ToLower(s)
	}
	return out
}

// NewRules is the fixed lists plus the programs a person added for this node. The additions can
// only lengthen the lists.
func NewRules(extra []string) Rules {
	r := Rules{}
	for _, p := range slices.Concat(DefaultProcesses, OwnProcesses, extra) {
		p = strings.ToLower(strings.TrimSpace(p))
		if p != "" && !slices.Contains(r.processes, p) {
			r.processes = append(r.processes, p)
		}
	}
	r.titleMarkers = lower(PrivateTitleMarkers)
	r.browsers, r.browserClasses, r.appIDMarkers = lower(Browsers), lower(BrowserClasses), lower(PrivateAppIDMarkers)
	r.verified = lower(BrowsersVerified)
	return r
}

// Extra is the part of the process list that the helper does not know by itself: what the
// request's Deny carries.
func Extra(extra []string) []string {
	var out []string
	for _, p := range extra {
		p = strings.ToLower(strings.TrimSpace(p))
		if p != "" && !slices.Contains(DefaultProcesses, p) && !slices.Contains(OwnProcesses, p) && !slices.Contains(out, p) {
			out = append(out, p)
		}
	}
	return out
}

// image is the image name of a process path, lower case.
func image(p string) string {
	if i := strings.LastIndexAny(p, `\/`); i >= 0 {
		p = p[i+1:]
	}
	return strings.ToLower(strings.TrimSpace(p))
}

// deniedProcess compares by image name: a full path is cut to its last element.
func (r Rules) deniedProcess(p string) bool {
	return slices.Contains(r.processes, image(p))
}

// NeedsPrivateCheck says whether a window of this program or window class is a browser's: read
// only when the helper's second check came back clear (a private window's title need not say so).
func (r Rules) NeedsPrivateCheck(process, class string) bool {
	return slices.Contains(r.browsers, image(process)) ||
		(class != "" && slices.Contains(r.browserClasses, strings.ToLower(class)))
}

// UnverifiedBrowser says whether a program is a listed browser whose private-window marker is not
// yet confirmed on a real machine (#362): every window of it is withheld whole, whatever the
// helper's second check says.
func (r Rules) UnverifiedBrowser(process string) bool {
	p := image(process)
	return slices.Contains(r.browsers, p) && !slices.Contains(r.verified, p)
}

// UnverifiedChain says whether a focus chain lies in (or touches) an unverified browser.
func (r Rules) UnverifiedChain(in []Element) bool {
	return slices.ContainsFunc(in, func(e Element) bool { return r.UnverifiedBrowser(e.Process) })
}

func (r Rules) privateAppID(id string) bool {
	id = strings.ToLower(id)
	if id == "" {
		return false
	}
	for _, m := range r.appIDMarkers {
		if strings.Contains(id, m) {
			return true
		}
	}
	return false
}

func (r Rules) privateTitle(t string) bool {
	t = strings.ToLower(t)
	for _, m := range r.titleMarkers {
		if strings.Contains(t, m) {
			return true
		}
	}
	return false
}

// FilterWindows drops what the rules withhold, caps the list and its texts, and says how many
// windows were withheld and how many of those because their browser is unverified. A window
// without a process name is withheld: it cannot be checked.
func (r Rules) FilterWindows(in []Window) ([]Window, int, int) {
	out := make([]Window, 0, min(len(in), MaxWindows))
	withheld, unverified := 0, 0
	for _, w := range in {
		if r.UnverifiedBrowser(w.Process) {
			unverified++
		}
		if w.Process == "" || r.UnverifiedBrowser(w.Process) || r.deniedProcess(w.Process) || r.privateTitle(w.Title) || r.privateAppID(w.AppID) ||
			w.PrivateCheck == CheckPrivate || (r.NeedsPrivateCheck(w.Process, w.Class) && w.PrivateCheck != CheckClear) {
			withheld++
			continue
		}
		if len(out) == MaxWindows {
			continue
		}
		w.Title, w.Process, w.Class = cut(w.Title), cut(w.Process), cut(w.Class)
		out = append(out, w)
	}
	return out, withheld, unverified
}

// FilterFocus withholds the whole chain when any element of it belongs to a program the rules
// withhold (the focused element of a password manager tells too much by its parents) or to a
// program without a name (it cannot be checked; the helper names no elevated process), or when it
// lies in a browser whose top-level window (the last element) did not pass the helper's second
// check, or when it touches an unverified browser; and blanks the name of a password field.
func (r Rules) FilterFocus(in []Element) ([]Element, bool) {
	if r.UnverifiedChain(in) {
		return nil, true
	}
	topCheck := ""
	if len(in) > 0 {
		topCheck = in[len(in)-1].PrivateCheck
	}
	for _, e := range in {
		if e.Process == "" || r.deniedProcess(e.Process) {
			return nil, true
		}
		if r.privateTitle(e.Name) && (e.ControlType == "Window" || e.ControlType == "Pane") {
			return nil, true
		}
		if r.privateAppID(e.AppID) || e.PrivateCheck == CheckPrivate ||
			(r.NeedsPrivateCheck(e.Process, e.Class) && topCheck != CheckClear) {
			return nil, true
		}
	}
	out := make([]Element, 0, min(len(in), MaxChain))
	for _, e := range in[:min(len(in), MaxChain)] {
		if e.IsPassword {
			e.Name = ""
		}
		e.ControlType, e.Name, e.AutomationID, e.Class, e.Process =
			cut(e.ControlType), cut(e.Name), cut(e.AutomationID), cut(e.Class), cut(e.Process)
		out = append(out, e)
	}
	return out, false
}

// Public drops what is only for the rules (AppID, PrivateCheck) before a window is passed on.
func (w Window) Public() Window {
	w.AppID, w.PrivateCheck = "", ""
	return w
}

// Public drops what is only for the rules (AppID, PrivateCheck) before an element is passed on.
func (e Element) Public() Element {
	e.AppID, e.PrivateCheck = "", ""
	return e
}

// cut keeps at most MaxText characters and never splits one.
func cut(s string) string {
	if utf8.RuneCountInString(s) <= MaxText {
		return s
	}
	return string([]rune(s)[:MaxText]) + "…"
}

// FilterTree withholds the whole tree when any element of it belongs to a program the rules
// withhold or to a program without a name, or is a window or pane named like a private one (a
// window can host another program's elements); then cuts it to MaxTreeDepth levels and MaxTree
// elements, blanks the name of a password field and cuts the texts. All elements are checked before
// the tree is cut. The second result says the tree was withheld, the third that the caps cut it.
func (r Rules) FilterTree(in []TreeNode) ([]TreeNode, bool, bool) {
	for _, n := range in {
		if n.Process == "" || r.deniedProcess(n.Process) {
			return nil, true, false
		}
		if (n.ControlType == "Window" || n.ControlType == "Pane") && r.privateTitle(n.Name) {
			return nil, true, false
		}
	}
	out := make([]TreeNode, 0, min(len(in), MaxTree))
	for _, n := range in {
		if n.Depth > MaxTreeDepth {
			continue
		}
		if len(out) == MaxTree {
			break
		}
		if n.IsPassword {
			n.Name = ""
		}
		n.ControlType, n.Name, n.AutomationID, n.Class, n.Process =
			cut(n.ControlType), cut(n.Name), cut(n.AutomationID), cut(n.Class), cut(n.Process)
		out = append(out, n)
	}
	return out, false, len(out) < len(in)
}

// Image is a window's picture as the helper sends it (#323): a JPEG in base64.
type Image struct {
	ContentType string `json:"content_type"`
	Width       int    `json:"width"`
	Height      int    `json:"height"`
	Data        string `json:"data"`
}

const (
	// MaxImageSide is the longest side the helper sends (its first try; smaller ones follow).
	MaxImageSide = 1280
	// MaxImageBytes is the most bytes of one JPEG, the helper's cap too.
	MaxImageBytes = 300 << 10
)

// CheckImage says whether a picture is what the helper may send: a JPEG of at most MaxImageBytes
// and MaxImageSide pixels on its longer side, in standard base64.
func CheckImage(img *Image) error {
	if img == nil {
		return errors.New("the desktop helper sent no picture")
	}
	if img.ContentType != "image/jpeg" {
		return fmt.Errorf("the desktop helper sent a picture of type %q, not image/jpeg", img.ContentType)
	}
	if img.Width < 1 || img.Height < 1 || img.Width > MaxImageSide || img.Height > MaxImageSide {
		return fmt.Errorf("the desktop helper sent a picture of %dx%d pixels", img.Width, img.Height)
	}
	if base64.StdEncoding.DecodedLen(len(img.Data)) > MaxImageBytes+2 {
		return errors.New("the desktop helper sent a picture that is too large")
	}
	raw, err := base64.StdEncoding.DecodeString(img.Data)
	switch {
	case err != nil:
		return errors.New("the desktop helper's picture is not base64")
	case len(raw) > MaxImageBytes:
		return errors.New("the desktop helper sent a picture that is too large")
	case len(raw) < 3 || raw[0] != 0xFF || raw[1] != 0xD8 || raw[2] != 0xFF:
		return errors.New("the desktop helper's picture is not a JPEG")
	}
	return nil
}
