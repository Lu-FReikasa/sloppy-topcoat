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

// Operations of version 1. Both only read.
const (
	OpWindows = "windows"
	OpFocus   = "focus"
)

const (
	maxRequest = 4 << 10   // a request is an op and a short deny list
	maxReply   = 512 << 10 // a reply is at most MaxWindows windows or MaxChain elements
	// MaxWindows is the most windows a reply lists.
	MaxWindows = 100
	// MaxChain is the most elements of a focus chain (the focused element and its parents).
	MaxChain = 32
	// MaxText is the most characters of a title, name, class or automation id.
	MaxText = 300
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
}

// Bounds is a rectangle in screen pixels.
type Bounds struct {
	X int `json:"x"`
	Y int `json:"y"`
	W int `json:"w"`
	H int `json:"h"`
}

// Window is one top-level window by roughly the Alt+Tab rule: visible, not cloaked, no owner, not
// a tool window, with a title. Handle names it for later questions (desktop.tree, issue #316).
type Window struct {
	Handle  string `json:"handle"`
	Title   string `json:"title"`
	Process string `json:"process"`
	PID     uint32 `json:"pid"`
	Bounds  Bounds `json:"bounds"`
	Monitor int    `json:"monitor"`
	Focused bool   `json:"focused"`
}

// Element is one element of the focus chain. There is no value field: version 1 reads no values,
// and a password field is only marked as one.
type Element struct {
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
	Error    string    `json:"error,omitempty"`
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

// Rules is what is never read (D131): programs by image name, Topcoat's own programs, and windows
// whose title marks a private browser window.
type Rules struct {
	processes    []string
	titleMarkers []string
}

// DefaultProcesses, OwnProcesses and PrivateTitleMarkers are the fixed lists of
// proto/desktop/deny.json; TestTheListsAreTheProtoFile keeps them equal.
var (
	DefaultProcesses = []string{
		"keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "dashlane.exe", "enpass.exe",
		"credentialuibroker.exe", "consent.exe", "lockapp.exe", "logonui.exe", "sechealthui.exe",
		"securityhealthsystray.exe",
	}
	OwnProcesses        = []string{"topcoat-desktop.exe", "topcoat.exe", "topcoat-desktop-helper.exe", "topcoat-node.exe"}
	PrivateTitleMarkers = []string{"InPrivate", "Private Browsing", "Privates Surfen", "Incognito", "Inkognito"}
)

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
	for _, m := range PrivateTitleMarkers {
		r.titleMarkers = append(r.titleMarkers, strings.ToLower(m))
	}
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

// deniedProcess compares by image name: a full path is cut to its last element.
func (r Rules) deniedProcess(p string) bool {
	if i := strings.LastIndexAny(p, `\/`); i >= 0 {
		p = p[i+1:]
	}
	return slices.Contains(r.processes, strings.ToLower(strings.TrimSpace(p)))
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
// windows were withheld. A window without a process name is withheld: it cannot be checked.
func (r Rules) FilterWindows(in []Window) ([]Window, int) {
	out := make([]Window, 0, min(len(in), MaxWindows))
	withheld := 0
	for _, w := range in {
		if w.Process == "" || r.deniedProcess(w.Process) || r.privateTitle(w.Title) {
			withheld++
			continue
		}
		if len(out) == MaxWindows {
			continue
		}
		w.Title, w.Process = cut(w.Title), cut(w.Process)
		out = append(out, w)
	}
	return out, withheld
}

// FilterFocus withholds the whole chain when any element of it belongs to a program the rules
// withhold (the focused element of a password manager tells too much by its parents) or to a
// program without a name (it cannot be checked; the helper names no elevated process), and blanks
// the name of a password field.
func (r Rules) FilterFocus(in []Element) ([]Element, bool) {
	for _, e := range in {
		if e.Process == "" || r.deniedProcess(e.Process) {
			return nil, true
		}
		if r.privateTitle(e.Name) && (e.ControlType == "Window" || e.ControlType == "Pane") {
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

// cut keeps at most MaxText characters and never splits one.
func cut(s string) string {
	if utf8.RuneCountInString(s) <= MaxText {
		return s
	}
	return string([]rune(s)[:MaxText]) + "…"
}
