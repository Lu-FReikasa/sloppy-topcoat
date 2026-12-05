package deskhelper

import (
	"bufio"
	"encoding/json"
	"net"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

// fakeHelper answers one request on the other end of a pipe with what reply returns.
func fakeHelper(t *testing.T, reply func(Request) string) net.Conn {
	t.Helper()
	client, server := net.Pipe()
	go func() {
		defer server.Close()
		line, err := bufio.NewReader(server).ReadString('\n')
		if err != nil {
			return
		}
		var req Request
		if err := json.Unmarshal([]byte(line), &req); err != nil {
			t.Errorf("the request is not JSON: %q", line)
			return
		}
		_, _ = server.Write([]byte(reply(req) + "\n"))
	}()
	t.Cleanup(func() { client.Close() })
	return client
}

func TestAskSendsAVersionedRequestAndReadsTheReply(t *testing.T) {
	var got Request
	conn := fakeHelper(t, func(r Request) string {
		got = r
		return `{"v":1,"windows":[{"handle":"0x10","title":"Settings","process":"SystemSettings.exe","pid":4,"bounds":{"x":0,"y":0,"w":800,"h":600},"monitor":1,"focused":true}],"withheld":2}`
	})
	rep, err := Ask(conn, Request{Op: OpWindows, Deny: []string{"notes.exe"}})
	if err != nil {
		t.Fatal(err)
	}
	if got.V != Version || got.Op != OpWindows || !slices.Equal(got.Deny, []string{"notes.exe"}) {
		t.Fatalf("request %+v", got)
	}
	if len(rep.Windows) != 1 || rep.Windows[0].Title != "Settings" || !rep.Windows[0].Focused || rep.Withheld != 2 {
		t.Fatalf("reply %+v", rep)
	}
}

func TestAskRefusesAnotherVersionAnErrorAndAnEndlessLine(t *testing.T) {
	for name, tc := range map[string]struct{ reply, want string }{
		"version": {`{"v":2}`, "speaks version 2"},
		"error":   {`{"v":1,"error":"UI Automation is not available"}`, "desktop helper: UI Automation"},
		"garbage": {`not json`, "not understood"},
		"long":    {`{"v":1,"error":"` + strings.Repeat("x", maxReply) + `"}`, "too long"},
	} {
		t.Run(name, func(t *testing.T) {
			_, err := Ask(fakeHelper(t, func(Request) string { return tc.reply }), Request{Op: OpFocus})
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("got %v, want %q", err, tc.want)
			}
		})
	}
}

func TestFilterWindowsWithholdsDeniedOwnAndPrivateWindows(t *testing.T) {
	r := NewRules([]string{"Notes.EXE"})
	in := []Window{
		{Title: "Inbox - Mail", Process: "olk.exe"},
		{Title: "Database.kdbx - KeePass", Process: `C:\Program Files\KeePass\KeePass.exe`},
		{Title: "Topcoat", Process: "topcoat-desktop.exe"},
		{Title: "New InPrivate tab - Microsoft Edge", Process: "msedge.exe"},
		{Title: "Diary", Process: "notes.exe"},
		{Title: "no process"},
		{Title: strings.Repeat("ä", MaxText+5), Process: "editor.exe"},
	}
	out, withheld, unverified := r.FilterWindows(in)
	if withheld != 5 || unverified != 1 || len(out) != 2 || out[0].Process != "olk.exe" {
		t.Fatalf("%d withheld, kept %+v", withheld, out)
	}
	if n := len([]rune(out[1].Title)); n != MaxText+1 { // the cut and its ellipsis
		t.Fatalf("title of %d characters", n)
	}
}

func TestFilterWindowsCapsTheList(t *testing.T) {
	in := make([]Window, MaxWindows+10)
	for i := range in {
		in[i] = Window{Title: "w", Process: "app.exe"}
	}
	out, withheld, _ := NewRules(nil).FilterWindows(in)
	if len(out) != MaxWindows || withheld != 0 {
		t.Fatalf("%d kept, %d withheld", len(out), withheld)
	}
}

func TestFilterFocusWithholdsTheChainOfADeniedProgramAndBlanksPasswordNames(t *testing.T) {
	r := NewRules(nil)
	if out, withheld := r.FilterFocus([]Element{
		{ControlType: "Edit", Name: "Master password", IsPassword: true},
		{ControlType: "Window", Name: "Open database", Process: "KeePassXC.exe"},
	}); !withheld || out != nil {
		t.Fatalf("a password manager's chain was read: %+v", out)
	}
	out, withheld := r.FilterFocus([]Element{
		{ControlType: "Edit", Name: "Password", IsPassword: true, Process: "app.exe"},
		{ControlType: "Window", Name: "Sign in", Process: "app.exe"},
	})
	if withheld || len(out) != 2 || out[0].Name != "" || !out[0].IsPassword || out[1].Name != "Sign in" {
		t.Fatalf("%v %+v", withheld, out)
	}
}

func TestFilterFocusWithholdsAChainWithAnUnnamedProgram(t *testing.T) {
	// the helper names no elevated process: such an element cannot be checked
	if out, withheld := NewRules(nil).FilterFocus([]Element{
		{ControlType: "Edit", Name: "Search"},
		{ControlType: "Window", Name: "Registry Editor", Process: "app.exe"},
	}); !withheld || out != nil {
		t.Fatalf("an unnamed program's chain was read: %+v", out)
	}
}

func TestExtraIsOnlyWhatTheHelperDoesNotKnow(t *testing.T) {
	got := Extra([]string{" Notes.exe ", "keepass.exe", "notes.exe", "", "topcoat-node.exe"})
	if !slices.Equal(got, []string{"notes.exe"}) {
		t.Fatal(got)
	}
}

func TestTheListsAreTheProtoFile(t *testing.T) {
	b, err := os.ReadFile(filepath.Join("..", "..", "..", "proto", "desktop", "deny.json"))
	if err != nil {
		t.Fatal(err)
	}
	var f struct {
		Processes           []string `json:"processes"`
		Own                 []string `json:"own"`
		PrivateTitleMarkers []string `json:"private_title_markers"`
		Browsers            []string `json:"browsers"`
		BrowsersVerified    []string `json:"browsers_verified"`
		BrowserClasses      []string `json:"browser_classes"`
		PrivateAppIDMarkers []string `json:"private_app_id_markers"`
		PrivateArgs         []string `json:"private_args"`
	}
	if err := json.Unmarshal(b, &f); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(f.Processes, DefaultProcesses) || !slices.Equal(f.Own, OwnProcesses) ||
		!slices.Equal(f.PrivateTitleMarkers, PrivateTitleMarkers) || !slices.Equal(f.Browsers, Browsers) ||
		f.BrowsersVerified == nil || !slices.Equal(f.BrowsersVerified, BrowsersVerified) ||
		!slices.Equal(f.BrowserClasses, BrowserClasses) || !slices.Equal(f.PrivateAppIDMarkers, PrivateAppIDMarkers) ||
		!slices.Equal(f.PrivateArgs, PrivateArgs) {
		t.Fatal("node/internal/deskhelper and proto/desktop/deny.json differ")
	}
	for _, v := range BrowsersVerified {
		if !slices.Contains(Browsers, v) {
			t.Errorf("%s is verified but no listed browser", v)
		}
	}
}

// The cases the helper's tests run too (desktop/helper/src/rules.rs): both sides decide alike.
func TestTheSharedPrivateWindowCases(t *testing.T) {
	b, err := os.ReadFile(filepath.Join("..", "..", "..", "proto", "desktop", "private-cases.json"))
	if err != nil {
		t.Fatal(err)
	}
	var cases struct {
		Windows []struct {
			Why        string   `json:"why"`
			Verified   []string `json:"verified"`
			Window     Window   `json:"window"`
			Withheld   bool     `json:"withheld"`
			Unverified bool     `json:"unverified"`
		} `json:"windows"`
		Focus []struct {
			Why        string    `json:"why"`
			Verified   []string  `json:"verified"`
			Chain      []Element `json:"chain"`
			Withheld   bool      `json:"withheld"`
			Unverified bool      `json:"unverified"`
		} `json:"focus"`
	}
	if err := json.Unmarshal(b, &cases); err != nil {
		t.Fatal(err)
	}
	if len(cases.Windows) == 0 || len(cases.Focus) == 0 {
		t.Fatal("no cases")
	}
	r := NewRules(nil)
	for _, c := range cases.Windows {
		r.verified = lower(c.Verified)
		_, withheld, unverified := r.FilterWindows([]Window{c.Window})
		if (withheld == 1) != c.Withheld || (unverified == 1) != c.Unverified {
			t.Errorf("%s: withheld %v unverified %v, want %v %v", c.Why, withheld == 1, unverified == 1, c.Withheld, c.Unverified)
		}
	}
	for _, c := range cases.Focus {
		r.verified = lower(c.Verified)
		if r.UnverifiedChain(c.Chain) != c.Unverified {
			t.Errorf("%s: unverified %v, want %v", c.Why, !c.Unverified, c.Unverified)
		}
		if _, withheld := r.FilterFocus(c.Chain); withheld != c.Withheld {
			t.Errorf("%s: withheld %v, want %v", c.Why, withheld, c.Withheld)
		}
	}
}

func treeNode(depth int, name, process string) TreeNode {
	return TreeNode{Depth: depth, ControlType: "Group", Name: name, Process: process}
}

func TestFilterTreeChecksEveryElementBeforeItCuts(t *testing.T) {
	r := NewRules([]string{"notes.exe"})
	var in []TreeNode
	for i := range MaxTree + 50 {
		in = append(in, treeNode(min(i, MaxTreeDepth+3), "n", "app.exe"))
	}
	for name, last := range map[string]TreeNode{
		"denied deep down":   treeNode(MaxTreeDepth+3, "vault", `C:\Apps\KeePassXC.exe`),
		"a person's denial":  treeNode(2, "Diary", "Notes.exe"),
		"an unnamed program": treeNode(1, "Admin", ""),
		"a private pane":     {Depth: 1, ControlType: "Pane", Name: "New InPrivate tab", Process: "app.exe"},
	} {
		if out, withheld, _ := r.FilterTree(append(slices.Clone(in), last)); !withheld || out != nil {
			t.Errorf("%s: not withheld", name)
		}
	}
	out, withheld, truncated := r.FilterTree(in)
	if withheld || !truncated || len(out) != MaxTreeDepth+1 {
		t.Fatalf("withheld=%v truncated=%v len=%d", withheld, truncated, len(out))
	}
	for _, n := range out {
		if n.Depth > MaxTreeDepth {
			t.Fatalf("depth %d kept", n.Depth)
		}
	}
}

func TestFilterTreeCapsElementsAndTextsAndBlanksPasswords(t *testing.T) {
	r := NewRules(nil)
	var in []TreeNode
	for range MaxTree + 1 {
		in = append(in, treeNode(1, "n", "app.exe"))
	}
	in[0].Name = strings.Repeat("ä", MaxText+5)
	in[1].IsPassword, in[1].Name = true, "PIN 1234"
	out, withheld, truncated := r.FilterTree(in)
	if withheld || !truncated || len(out) != MaxTree {
		t.Fatalf("withheld=%v truncated=%v len=%d", withheld, truncated, len(out))
	}
	if len([]rune(out[0].Name)) != MaxText+1 || out[1].Name != "" {
		t.Fatalf("%q %q", out[0].Name, out[1].Name)
	}
	if _, _, truncated := r.FilterTree(in[:MaxTree]); truncated {
		t.Fatal("a tree within the caps counts as cut")
	}
}

func TestAskSendsTheHandleOfATreeRequest(t *testing.T) {
	var got Request
	conn := fakeHelper(t, func(r Request) string {
		got = r
		return `{"v":1,"window":{"handle":"0x10","title":"Settings","process":"SystemSettings.exe"},"tree":[{"depth":0,"control_type":"Window","name":"Settings","process":"SystemSettings.exe"}],"building":true}`
	})
	rep, err := Ask(conn, Request{Op: OpTree, Handle: "0x10"})
	if err != nil {
		t.Fatal(err)
	}
	if got.Op != OpTree || got.Handle != "0x10" {
		t.Fatalf("request %+v", got)
	}
	if rep.Window == nil || rep.Window.Handle != "0x10" || len(rep.Tree) != 1 || !rep.Building {
		t.Fatalf("reply %+v", rep)
	}
}
