package agent

import (
	"context"
	"encoding/json"
	"errors"
	"sync"
	"testing"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/capability"
	"topcoat/node/internal/providers/fake"
	"topcoat/node/internal/voice"
)

const dialogueStream = "7b1e9f00-0000-4000-8000-00000000d1a1"

// fakeDialoguer holds conversations that echo: one frame first (the model speaks before any
// audio), then one frame per piece of audio with the bytes it heard.
type fakeDialoguer struct {
	mu     sync.Mutex
	opened []voice.DialogueOptions
	model  string
	err    error
}

func (f *fakeDialoguer) Models() []string { return []string{"Haru-4B-Q8_0"} }
func (f *fakeDialoguer) Voices() []string { return []string{"mira"} }
func (f *fakeDialoguer) Open(_ context.Context, model string, _ int, o voice.DialogueOptions) (voice.Dialogue, error) {
	if f.err != nil {
		return nil, f.err
	}
	if err := o.Validate(f.Voices()); err != nil {
		return nil, err
	}
	f.mu.Lock()
	f.opened, f.model = append(f.opened, o), model
	f.mu.Unlock()
	d := &echoDialogue{frames: make(chan voice.Frame, 16), done: make(chan struct{})}
	d.frames <- voice.Frame{Seq: 0, PCM: []byte{0, 0}, Text: " Hallo"}
	return d, nil
}

type echoDialogue struct {
	mu     sync.Mutex
	frames chan voice.Frame
	done   chan struct{}
	n      int
	ended  bool
	err    error
}

func (d *echoDialogue) SampleRate() int            { return 24000 }
func (d *echoDialogue) Frames() <-chan voice.Frame { return d.frames }
func (d *echoDialogue) Audio(_ int, pcm []byte) error {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.ended {
		return errors.New("ended")
	}
	d.n++
	d.frames <- voice.Frame{Seq: d.n, PCM: pcm}
	return nil
}
func (d *echoDialogue) finish(err error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	if !d.ended {
		d.ended, d.err = true, err
		close(d.frames)
		close(d.done)
	}
}
func (d *echoDialogue) HangUp() error { d.finish(nil); return nil }
func (d *echoDialogue) Cancel()       { d.finish(context.Canceled) }
func (d *echoDialogue) Wait() voice.DialogueEnd {
	<-d.done
	d.mu.Lock()
	defer d.mu.Unlock()
	return voice.DialogueEnd{Frames: d.n + 1, Err: d.err}
}

func dialogueSetup(t *testing.T, caps string, f *fakeDialoguer) *hubConn {
	t.Helper()
	_, hc, _ := toolsSetup(t, toolsConfig(caps, `"capability.invoke"`), func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry {
			reg := fake.NewToolsRegistry()
			if err := voice.RegisterDialogue(reg, f); err != nil {
				t.Fatal(err)
			}
			return reg
		}
	})
	return hc
}

// dialogueMessages reads the frames of one conversation until its dialogue_end.
func dialogueMessages(t *testing.T, hc *hubConn, id string) ([]protocol.DialogueFrame, protocol.DialogueEnd) {
	t.Helper()
	var frames []protocol.DialogueFrame
	for {
		env := hc.waitFor(t, "dialogue messages", func(e protocol.Envelope) bool {
			return e.Type == protocol.TypeDialogueFrame || e.Type == protocol.TypeDialogueEnd
		})
		if env.Type == protocol.TypeDialogueEnd {
			var end protocol.DialogueEnd
			if err := env.DecodeBody(&end); err != nil {
				t.Fatal(err)
			}
			if end.StreamID == id {
				return frames, end
			}
			continue
		}
		var f protocol.DialogueFrame
		if err := env.DecodeBody(&f); err != nil {
			t.Fatal(err)
		}
		if f.StreamID == id {
			frames = append(frames, f)
		}
	}
}

func openDialogue(t *testing.T, hc *hubConn, options string) {
	t.Helper()
	openDialogueAs(t, hc, dialogueStream, options)
}

// openDialogueAs opens a dialogue on its own stream id. A second dialogue in one test needs a
// new id, as the hub gives one (a UUID) to every dialogue: the node sends dialogue_end before it
// frees the ended stream's id, so reusing it at once can meet the old one (ledger #586).
func openDialogueAs(t *testing.T, hc *hubConn, id, options string) {
	t.Helper()
	hc.send(t, protocol.TypeDialogueOpen, protocol.DialogueOpen{StreamID: id, Model: "Haru-4B-Q8_0",
		SampleRate: 48000, Options: json.RawMessage(options)})
}

func TestADialogueRelaysTheModelsFramesAndThePersonsAudio(t *testing.T) {
	f := &fakeDialoguer{}
	hc := dialogueSetup(t, `"voice.dialogue"`, f)
	openDialogue(t, hc, `{"voice":"mira","language":"de","name":"Mira","gender":"female"}`)
	first := hc.waitFor(t, "first frame", func(e protocol.Envelope) bool { return e.Type == protocol.TypeDialogueFrame })
	var fr protocol.DialogueFrame
	if err := first.DecodeBody(&fr); err != nil || fr.SampleRate != 24000 || fr.Text != " Hallo" {
		t.Fatalf("first frame %+v %v", fr, err)
	}
	hc.send(t, protocol.TypeDialogueAudio, protocol.DialogueAudio{StreamID: dialogueStream, Seq: 0, PCM: []byte{1, 2, 3, 4}})
	hc.send(t, protocol.TypeDialogueHangUp, protocol.DialogueHangUp{StreamID: dialogueStream})
	frames, end := dialogueMessages(t, hc, dialogueStream)
	if end.Error != nil || end.Frames != 2 || len(frames) != 1 || string(frames[0].PCM) != "\x01\x02\x03\x04" || frames[0].SampleRate != 0 {
		t.Fatalf("frames %+v end %+v", frames, end)
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if len(f.opened) != 1 || f.opened[0].Name != "Mira" || f.model != "Haru-4B-Q8_0" {
		t.Fatalf("opened %+v model %q", f.opened, f.model)
	}
}

// Options the schema refuses (an unknown key, a gender out of its enum) never reach the node: the
// hub validates what it sends; the node checks them again (voice.DialogueOptions.Validate).
func TestADialogueNeedsTheAssignedCapabilityAndValidOptions(t *testing.T) {
	cases := []struct {
		name, caps, options, code string
		err                       error
	}{
		{"not assigned", `"fake.echo"`, `{}`, protocol.ErrNotAllowed, nil},
		{"unknown voice", `"voice.dialogue"`, `{"voice":"nobody"}`, protocol.ErrInvalidArgs, nil},
		{"one at a time", `"voice.dialogue"`, `{}`, protocol.ErrBusy, voice.ErrBusy},
		{"not installed", `"voice.dialogue"`, `{}`, protocol.ErrNotImplemented, voice.ErrNotInstalled},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			hc := dialogueSetup(t, c.caps, &fakeDialoguer{err: c.err})
			openDialogue(t, hc, c.options)
			frames, end := dialogueMessages(t, hc, dialogueStream)
			if len(frames) != 0 || end.Error == nil || end.Error.Code != c.code {
				t.Fatalf("frames %d end %+v, want %s", len(frames), end, c.code)
			}
		})
	}
}

func TestACancelledStreamEndsTheConversation(t *testing.T) {
	hc := dialogueSetup(t, `"voice.dialogue"`, &fakeDialoguer{})
	openDialogue(t, hc, `{}`)
	hc.waitFor(t, "first frame", func(e protocol.Envelope) bool { return e.Type == protocol.TypeDialogueFrame })
	hc.send(t, protocol.TypeProxyCancel, protocol.ProxyCancel{StreamID: dialogueStream})
	_, end := dialogueMessages(t, hc, dialogueStream)
	if end.Error == nil || end.Error.Code != protocol.ErrCanceled {
		t.Fatalf("end %+v", end)
	}
}

// --- one voice per conversation (D127 "One conversation" V1, #438) ---------------------------------

// makingDialoguer is a fakeDialoguer that can make a dialogue voice from a Piper voice.
type makingDialoguer struct {
	fakeDialoguer
	voices []string
	made   []string // name/language of each reference made
}

func (m *makingDialoguer) Voices() []string {
	m.mu.Lock()
	defer m.mu.Unlock()
	return append([]string(nil), m.voices...)
}

func (m *makingDialoguer) Open(ctx context.Context, model string, rate int, o voice.DialogueOptions) (voice.Dialogue, error) {
	if err := o.Validate(m.Voices()); err != nil {
		return nil, err
	}
	m.mu.Lock()
	m.opened = append(m.opened, o)
	m.mu.Unlock()
	d := &echoDialogue{frames: make(chan voice.Frame, 16), done: make(chan struct{})}
	d.frames <- voice.Frame{Seq: 0, PCM: []byte{0, 0}, Text: " Hallo"}
	return d, nil
}

func (m *makingDialoguer) MakeVoice(_ context.Context, name, language string, sp voice.Speaker) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.made = append(m.made, name+"/"+language)
	m.voices = append(m.voices, name)
	return nil
}

type piperVoices struct{}

func (piperVoices) Voices() []string { return []string{"eva", "thorsten"} }
func (piperVoices) Speak(context.Context, string, string) ([]byte, error) {
	return nil, errors.New("not in this test")
}

func makingSetup(t *testing.T, caps string, m *makingDialoguer) *hubConn {
	t.Helper()
	_, hc, _ := toolsSetup(t, toolsConfig(caps, `"capability.invoke"`), func(o *Options) {
		o.NewCapabilities = func(*protocol.ToolsConfig) *capability.Registry {
			reg := fake.NewToolsRegistry()
			if err := voice.RegisterDialogue(reg, m); err != nil {
				t.Fatal(err)
			}
			if err := voice.Register(reg, voice.FakeTranscriber{}, piperVoices{}); err != nil {
				t.Fatal(err)
			}
			return reg
		}
	})
	return hc
}

func openedVoices(m *makingDialoguer) []string {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []string
	for _, o := range m.opened {
		out = append(out, o.Voice)
	}
	return out
}

func TestTheDialogueSpeaksInThePiperVoiceOfTheAgentsAnswers(t *testing.T) {
	m := &makingDialoguer{voices: []string{"mira"}}
	hc := makingSetup(t, `"voice.dialogue","voice.speak"`, m)
	openDialogue(t, hc, `{"voice":"thorsten","language":"de"}`)
	hc.waitFor(t, "first frame", func(e protocol.Envelope) bool { return e.Type == protocol.TypeDialogueFrame })
	hc.send(t, protocol.TypeDialogueHangUp, protocol.DialogueHangUp{StreamID: dialogueStream})
	if _, end := dialogueMessages(t, hc, dialogueStream); end.Error != nil {
		t.Fatalf("end %+v", end)
	}
	if got := openedVoices(m); len(got) != 1 || got[0] != "thorsten" || len(m.made) != 1 || m.made[0] != "thorsten/de" {
		t.Fatalf("opened %v made %v", got, m.made)
	}
}

func TestWithoutAVoiceTheDialogueTakesTheDefaultVoiceOfVoiceSpeak(t *testing.T) {
	m := &makingDialoguer{}
	hc := makingSetup(t, `"voice.dialogue","voice.speak"`, m)
	openDialogue(t, hc, `{"language":"en"}`)
	hc.waitFor(t, "first frame", func(e protocol.Envelope) bool { return e.Type == protocol.TypeDialogueFrame })
	hc.send(t, protocol.TypeDialogueHangUp, protocol.DialogueHangUp{StreamID: dialogueStream})
	dialogueMessages(t, hc, dialogueStream)
	if got := openedVoices(m); len(got) != 1 || got[0] != "eva" || len(m.made) != 1 || m.made[0] != "eva/en" {
		t.Fatalf("opened %v made %v", got, m.made)
	}
}

// A node whose voice.speak is not assigned makes no reference: the voice the hub asked for is
// refused as before (the hub then opens the dialogue without it).
func TestNoReferenceIsMadeWithoutVoiceSpeakAssigned(t *testing.T) {
	m := &makingDialoguer{}
	hc := makingSetup(t, `"voice.dialogue"`, m)
	openDialogue(t, hc, `{"voice":"thorsten"}`)
	_, end := dialogueMessages(t, hc, dialogueStream)
	if end.Error == nil || end.Error.Code != protocol.ErrInvalidArgs || len(m.made) != 0 {
		t.Fatalf("end %+v made %v", end, m.made)
	}
	openDialogueAs(t, hc, "7b1e9f00-0000-4000-8000-00000000d1a2", `{}`)
	hc.waitFor(t, "first frame", func(e protocol.Envelope) bool { return e.Type == protocol.TypeDialogueFrame })
	if got := openedVoices(m); len(got) != 1 || got[0] != "" || len(m.made) != 0 {
		t.Fatalf("opened %v made %v", got, m.made)
	}
}
