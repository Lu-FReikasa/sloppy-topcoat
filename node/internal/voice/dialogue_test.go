package voice

import (
	"bufio"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"strings"
	"testing"
	"time"

	"topcoat/node/internal/llamacpp"
)

// scriptedWorker plays speech.cpp's worker on pipes: it writes first (ready or fatal), then
// answers what the client sends with reply, which returns the lines to write.
func scriptedWorker(t *testing.T, first string, reply func(in map[string]any) []string) (stdin io.WriteCloser, stdout io.Reader, got chan map[string]any) {
	t.Helper()
	inR, inW := io.Pipe()
	outR, outW := io.Pipe()
	got = make(chan map[string]any, 64)
	go func() {
		defer outW.Close() //nolint:errcheck // test pipe
		if _, err := io.WriteString(outW, first+"\n"); err != nil {
			return
		}
		sc := bufio.NewScanner(inR)
		for sc.Scan() {
			var in map[string]any
			if err := json.Unmarshal(sc.Bytes(), &in); err != nil {
				t.Errorf("client wrote no JSON: %q", sc.Text())
				return
			}
			got <- in
			for _, l := range reply(in) {
				if _, err := io.WriteString(outW, l+"\n"); err != nil {
					return
				}
			}
		}
	}()
	return inW, outR, got
}

const readyLine = `{"type":"ready","protocol":4,"version":"0.11.2","defaults":{},"model":{"task":"dialogue","sample_rate":24000}}`

// openOn starts a worker on the pipes and its first conversation.
func openOn(t *testing.T, w io.WriteCloser, r io.Reader, rate int, opts DialogueOptions) (*workerDialogue, error) {
	t.Helper()
	k, err := startWorker(context.Background(), w, r, nil)
	if err != nil {
		return nil, err
	}
	return k.dialogue(rate, opts, nil)
}

func frameLine(seq int, pcm []byte, text string) string {
	b, _ := json.Marshal(map[string]any{"type": "chunk", "id": "d", "seq": seq, "pcm": base64.StdEncoding.EncodeToString(pcm), "text": text})
	return string(b)
}

func TestAWorkerConversationStartsWithTheOptionsAndEndsOnHangUp(t *testing.T) {
	w, r, got := scriptedWorker(t, readyLine, func(in map[string]any) []string {
		switch in["type"] {
		case "dialogue":
			return []string{frameLine(0, []byte{0, 0}, "")}
		case "chunk":
			pcm, _ := base64.StdEncoding.DecodeString(in["pcm"].(string))
			return []string{frameLine(int(in["seq"].(float64))+1, pcm, " Hallo")}
		case "hang_up":
			return []string{`{"type":"end","id":"d","frames":2,"samples":6400}`}
		}
		return nil
	})
	d, err := openOn(t, w, r, 48000, DialogueOptions{Language: "de", Name: "Mira", Gender: "female", Voice: "mira"})
	if err != nil {
		t.Fatal(err)
	}
	start := <-got
	if start["type"] != "dialogue" || start["id"] != "d" || start["sample_rate"] != float64(48000) ||
		start["language"] != "de" || start["name"] != "Mira" || start["voice"] != "mira" {
		t.Fatalf("start line %v", start)
	}
	if _, has := start["persona"]; has {
		t.Fatalf("an empty option was sent: %v", start)
	}
	if d.SampleRate() != 24000 {
		t.Fatalf("rate %d", d.SampleRate())
	}
	if f := <-d.Frames(); f.Seq != 0 {
		t.Fatalf("first frame %+v", f)
	}
	if err := d.Audio(0, []byte{1, 2}); err != nil {
		t.Fatal(err)
	}
	if f := <-d.Frames(); f.Seq != 1 || string(f.PCM) != "\x01\x02" || f.Text != " Hallo" {
		t.Fatalf("echo frame %+v", f)
	}
	if err := d.HangUp(); err != nil {
		t.Fatal(err)
	}
	if end := d.Wait(); end.Err != nil || end.Frames != 2 {
		t.Fatalf("end %+v", end)
	}
	if err := d.Audio(1, []byte{1, 2}); err == nil {
		t.Fatal("audio after the end was taken")
	}
}

func TestAWorkerThatCannotStartOrSpeaksAnotherProtocolIsRefused(t *testing.T) {
	for name, first := range map[string]string{
		"fatal":    `{"type":"fatal","error":{"code":"model_file","option":null,"message":"no such file"}}`,
		"protocol": `{"type":"ready","protocol":5,"version":"0.12.0","model":{}}`,
		"not json": `loading model ...`,
	} {
		t.Run(name, func(t *testing.T) {
			w, r, _ := scriptedWorker(t, first, func(map[string]any) []string { return nil })
			if _, err := startWorker(context.Background(), w, r, nil); err == nil {
				t.Fatal("started")
			}
		})
	}
}

func TestAnErrorOfTheConversationEndsIt(t *testing.T) {
	w, r, _ := scriptedWorker(t, readyLine, func(in map[string]any) []string {
		if in["type"] == "dialogue" {
			return []string{frameLine(0, []byte{0, 0}, ""),
				`{"type":"error","id":"d","error":{"code":"out_of_range","option":"max_seconds","message":"the conversation has given the frames of its max_seconds"}}`}
		}
		return nil
	})
	d, err := openOn(t, w, r, 24000, DialogueOptions{})
	if err != nil {
		t.Fatal(err)
	}
	for range d.Frames() {
	}
	end := d.Wait()
	if end.Err == nil || !strings.Contains(end.Err.Error(), "out_of_range") || end.Frames != 1 {
		t.Fatalf("end %+v", end)
	}
}

func TestACancelledConversationEndsAsCancelled(t *testing.T) {
	w, r, _ := scriptedWorker(t, readyLine, func(in map[string]any) []string {
		switch in["type"] {
		case "dialogue":
			return []string{frameLine(0, []byte{0, 0}, "")}
		case "cancel":
			return []string{`{"type":"cancelled","id":"d"}`}
		}
		return nil
	})
	d, err := openOn(t, w, r, 24000, DialogueOptions{})
	if err != nil {
		t.Fatal(err)
	}
	<-d.Frames()
	done := make(chan struct{})
	go func() { d.Cancel(); close(done) }()
	select {
	case <-done:
	case <-time.After(5 * time.Second):
		t.Fatal("cancel hung")
	}
	if end := d.Wait(); !errors.Is(end.Err, context.Canceled) {
		t.Fatalf("end %+v", end)
	}
}

func TestDialogueOptionsAreChecked(t *testing.T) {
	voices := []string{"mira"}
	for _, o := range []DialogueOptions{
		{Gender: "robot"}, {Backchannel: "always"}, {Language: "Deutsch"}, {Voice: "nobody"},
		{Name: "a\nb"}, {Persona: strings.Repeat("x", 2001)}, {MaxSeconds: MaxDialogueSeconds + 1},
	} {
		if o.Validate(voices) == nil {
			t.Fatalf("%+v passed", o)
		}
	}
	ok := DialogueOptions{Voice: "mira", Language: "de", Gender: "male", Backchannel: "low", Name: "Mira", MaxSeconds: 60}
	if err := ok.Validate(voices); err != nil {
		t.Fatal(err)
	}
}

func TestTheSpeechBuildsArePinnedPerSystem(t *testing.T) {
	m := SpeechPins()
	if m.Default != "v0.11.2" {
		t.Fatalf("default %q", m.Default)
	}
	for _, c := range []struct {
		goos, device string
		gpu          bool
		want         string
	}{
		{"windows", "auto", false, llamacpp.BackendVulkan}, // no Windows CPU build
		{"linux", "auto", true, llamacpp.BackendVulkan},
		{"linux", "cpu", true, llamacpp.BackendCPU},
		{"linux", "auto", false, llamacpp.BackendCPU},
	} {
		if got := SpeechBackend(c.goos, c.device, c.gpu); got != c.want {
			t.Fatalf("%+v: %s", c, got)
		}
	}
}

func TestADialogueModelDownloadGoesToItsOwnFolder(t *testing.T) {
	d := &Downloader{DataDir: t.TempDir()}
	req := DownloadRequest{Kind: KindDialogue, Repo: "sakasegawa/Haru-4B-GGUF", File: "Haru-4B-Q8_0.gguf"}
	name, err := d.Name(&req)
	if err != nil || name != "Haru-4B-Q8_0" {
		t.Fatalf("%q %v", name, err)
	}
	if got := d.dest(req, name); !strings.HasSuffix(strings.ReplaceAll(got, "\\", "/"), "voice-models/dialogue/Haru-4B-Q8_0.gguf") {
		t.Fatalf("dest %s", got)
	}
	bad := DownloadRequest{Kind: KindDialogue, Repo: "a/b", File: "x.bin"}
	if _, err := d.Name(&bad); err == nil {
		t.Fatal("a .bin was taken as a dialogue model")
	}
}
