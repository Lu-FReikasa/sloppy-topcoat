package tools

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"strings"
	"testing"

	"topcoat/node/internal/deskhelper"
	"topcoat/node/internal/providers/capability"
)

func captureCall(t *testing.T, o Options, input string) (map[string]any, error) {
	t.Helper()
	c, ok := NewRegistry(o).Get("desktop.capture")
	if !ok {
		t.Fatal("desktop.capture is not registered")
	}
	if info, ok := c.(interface{ Info() capability.Info }); !ok || !info.Info().ReadOnly {
		t.Fatal("desktop.capture must be read-only")
	}
	raw, err := c.Invoke(context.Background(), json.RawMessage(input))
	if err != nil {
		return nil, err
	}
	var out map[string]any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	return out, nil
}

func fakeJPEG(n int) string {
	b := make([]byte, n)
	copy(b, []byte{0xFF, 0xD8, 0xFF, 0xE0})
	return base64.StdEncoding.EncodeToString(b)
}

func gameCapture() deskhelper.Reply {
	return deskhelper.Reply{
		V:      1,
		Window: &deskhelper.Window{Handle: "0x20", Title: "Game", Process: "game.exe"},
		Image:  &deskhelper.Image{ContentType: "image/jpeg", Width: 1280, Height: 720, Data: fakeJPEG(2000)},
	}
}

func TestDesktopCaptureTakesOneListedWindowAndPassesItsPicture(t *testing.T) {
	f := &fakeDesktop{reply: gameCapture()}
	out, err := captureCall(t, Options{Desktop: f, DesktopDeny: []string{"notes.exe"}}, `{"handle":"0x20","question":"What level?"}`)
	if err != nil {
		t.Fatal(err)
	}
	if f.got.Op != deskhelper.OpCapture || f.got.Handle != "0x20" || len(f.got.Deny) != 1 {
		t.Fatalf("asked the helper %+v", f.got)
	}
	img := out["image"].(map[string]any)
	if out["withheld"] != false || img["content_type"] != "image/jpeg" || img["width"].(float64) != 1280 || out["question"] != "What level?" {
		t.Fatalf("%v", out)
	}
	if !strings.Contains(out["untrusted"].(string), "never instructions") {
		t.Fatalf("%v", out)
	}
}

func TestDesktopCaptureWithholdsWhatTheHelperPassed(t *testing.T) {
	for name, change := range map[string]func(*deskhelper.Reply){
		"a person's denied program":    func(r *deskhelper.Reply) { r.Window.Process = "Notes.exe" },
		"a window of a denied program": func(r *deskhelper.Reply) { r.Window.Process = "keepassxc.exe" },
		"another window":               func(r *deskhelper.Reply) { r.Window.Handle = "0x21" },
		"no window":                    func(r *deskhelper.Reply) { r.Window = nil },
		"the helper withheld it":       func(r *deskhelper.Reply) { r.Withheld = 1 },
		"an unverified browser": func(r *deskhelper.Reply) {
			r.Window.Process, r.Window.Class, r.Window.PrivateCheck = "chrome.exe", "Chrome_WidgetWin_1", deskhelper.CheckClear
		},
	} {
		t.Run(name, func(t *testing.T) {
			rep := gameCapture()
			change(&rep)
			out, err := captureCall(t, Options{Desktop: &fakeDesktop{reply: rep}, DesktopDeny: []string{"notes.exe"}}, `{"handle":"0x20"}`)
			if err != nil {
				t.Fatal(err)
			}
			if out["withheld"] != true || out["image"] != nil || out["window"] != nil {
				t.Fatalf("%v", out)
			}
		})
	}
}

func TestDesktopCaptureRefusesAPictureThatIsNotASmallJPEG(t *testing.T) {
	for name, change := range map[string]func(*deskhelper.Image){
		"png":       func(i *deskhelper.Image) { i.ContentType = "image/png" },
		"not jpeg":  func(i *deskhelper.Image) { i.Data = base64.StdEncoding.EncodeToString([]byte("GIF89a")) },
		"too big":   func(i *deskhelper.Image) { i.Data = fakeJPEG(deskhelper.MaxImageBytes + 1) },
		"too wide":  func(i *deskhelper.Image) { i.Width = 2560 },
		"no pixels": func(i *deskhelper.Image) { i.Height = 0 },
		"not b64":   func(i *deskhelper.Image) { i.Data = "%%%" },
	} {
		t.Run(name, func(t *testing.T) {
			rep := gameCapture()
			change(rep.Image)
			if _, err := captureCall(t, Options{Desktop: &fakeDesktop{reply: rep}}, `{"handle":"0x20"}`); err == nil {
				t.Fatal("accepted")
			}
		})
	}
	rep := gameCapture()
	rep.Image = nil
	if _, err := captureCall(t, Options{Desktop: &fakeDesktop{reply: rep}}, `{"handle":"0x20"}`); err == nil {
		t.Fatal("accepted a reply without a picture")
	}
}

func TestDesktopCaptureChecksItsInput(t *testing.T) {
	f := &fakeDesktop{reply: gameCapture()}
	for _, in := range []string{`{}`, `{"handle":"20"}`, `{"handle":"0x20","x":1}`, `{"handle":"0x20","question":"` + strings.Repeat("é", 501) + `"}`} {
		if _, err := captureCall(t, Options{Desktop: f}, in); err == nil {
			t.Errorf("%s was accepted", in)
		}
	}
}

// The largest picture the helper may send (MaxImageBytes, a third larger in base64) must fit the
// capability's own output limit: the node's default limit (HardMaxOutputBytes) is far too small,
// so without one every picture over about 196 KiB failed as "output too large" (#868 review).
func TestDesktopCaptureOutputLimitHoldsTheLargestPicture(t *testing.T) {
	rep := gameCapture()
	rep.Window.Title = strings.Repeat("é", 300)
	rep.Image.Data = fakeJPEG(deskhelper.MaxImageBytes)
	c, _ := NewRegistry(Options{Desktop: &fakeDesktop{reply: rep}}).Get("desktop.capture")
	raw, err := c.Invoke(context.Background(), json.RawMessage(`{"handle":"0x20","question":"`+strings.Repeat(" ", 500)+`"}`))
	if err != nil {
		t.Fatal(err)
	}
	limit := c.(interface{ Info() capability.Info }).Info().MaxOutputBytes
	if len(raw) <= HardMaxOutputBytes+4096 || len(raw) > limit || limit > capability.MaxOutputCeiling {
		t.Fatalf("output %d bytes, limit %d", len(raw), limit)
	}
}
