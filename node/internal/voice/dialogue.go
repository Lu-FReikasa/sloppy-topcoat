package voice

import (
	"bufio"
	"context"
	_ "embed"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"sync"
	"time"

	"topcoat/node/internal/llamacpp"
	"topcoat/node/internal/proc"
)

// A dialogue (D127, #250) is a live conversation with a full-duplex speech model (Haru-4B): the
// model hears frames of the person's audio and gives a frame of its own for each, with the text it
// began to say in it. It runs in speech.cpp's `speech worker`, a pinned official build that speaks
// JSON Lines on stdin and stdout (worker protocol 4): no server and no socket at all. One worker
// process holds one model; it runs one conversation at a time and stays loaded for WarmTTL after
// one (or after Warm), so the next conversation starts without loading the model (D127 speed plan).

//go:embed speech.json
var speechJSON []byte

var speechTag = regexp.MustCompile(`^v[0-9]+\.[0-9]+\.[0-9]+$`)

// SpeechPins is the speech.cpp manifest compiled into this binary.
func SpeechPins() llamacpp.Manifest { return mustParse(speechJSON, speechTag) }

// WorkerProtocol is the speech.cpp worker protocol this client speaks.
const WorkerProtocol = 4

// Limits of a conversation.
const (
	MaxDialogueSeconds = 1800    // one conversation lasts at most 30 min (the model holds its memory)
	MaxAudioChunkBytes = 65536   // one chunk of the person's audio (~1.4 s at 24 kHz)
	maxWorkerLine      = 1 << 20 // one line of the worker (a 133 ms frame is ~8.5 KiB of base64)
	readyTimeout       = 2 * time.Minute
)

// DialogueOptions steer the model for one conversation (speech.cpp's option names). Empty fields
// are left out, so the model's own defaults hold.
type DialogueOptions struct {
	Voice        string  `json:"voice,omitempty"`        // a voice of the node (voice-models/dialogue-voices)
	Language     string  `json:"language,omitempty"`     // de, en, ... or auto
	Name         string  `json:"name,omitempty"`         // the model's name in the conversation
	Gender       string  `json:"gender,omitempty"`       // female or male
	Persona      string  `json:"persona,omitempty"`      // who the model is
	Situation    string  `json:"situation,omitempty"`    // where and why the two talk
	Relationship string  `json:"relationship,omitempty"` // how they know each other
	OtherName    string  `json:"other_name,omitempty"`   // the person's name
	Backchannel  string  `json:"backchannel,omitempty"`  // low, mid or high
	SpeakFirst   bool    `json:"speak_first,omitempty"`
	MaxSeconds   float64 `json:"max_seconds,omitempty"`
}

var langRe = regexp.MustCompile(`^(auto|[a-z]{2,3}(-[A-Za-z0-9]{2,8})?)$`)

// ErrBusy is the answer while another conversation holds the node's model.
var ErrBusy = errors.New("a dialogue is already running on this node")

// ErrVoice is the answer for a voice the node does not have.
var ErrVoice = errors.New("unknown dialogue voice")

// Validate checks the options against what a conversation may carry.
func (o DialogueOptions) Validate(voices []string) error {
	for name, v := range map[string]string{"name": o.Name, "other_name": o.OtherName} {
		if len([]rune(v)) > 64 || strings.ContainsAny(v, "\r\n") {
			return fmt.Errorf("%s: at most 64 characters on one line", name)
		}
	}
	for name, v := range map[string]string{"persona": o.Persona, "situation": o.Situation, "relationship": o.Relationship} {
		if len([]rune(v)) > 2000 {
			return fmt.Errorf("%s: at most 2000 characters", name)
		}
	}
	switch {
	case o.Language != "" && !langRe.MatchString(o.Language):
		return fmt.Errorf("language %q is not a language tag", o.Language)
	case o.Gender != "" && o.Gender != "female" && o.Gender != "male":
		return fmt.Errorf("gender must be female or male")
	case o.Backchannel != "" && o.Backchannel != "low" && o.Backchannel != "mid" && o.Backchannel != "high":
		return fmt.Errorf("backchannel must be low, mid or high")
	case o.MaxSeconds < 0 || o.MaxSeconds > MaxDialogueSeconds:
		return fmt.Errorf("max_seconds must be 0..%d", MaxDialogueSeconds)
	}
	if o.Voice != "" {
		if _, err := pick(voices, o.Voice, "dialogue voice"); err != nil {
			return fmt.Errorf("%w: %q", ErrVoice, o.Voice)
		}
	}
	return nil
}

// Frame is one frame the model gave: 16-bit little-endian mono PCM at the model's rate, and the
// text it began to say in it (often empty, a space where it fell silent).
type Frame struct {
	Seq  int
	PCM  []byte
	Text string
}

// DialogueEnd is how a conversation ended.
type DialogueEnd struct {
	Frames int
	Err    error // nil: hung up; else the worker's error (out_of_range max_seconds, a crash, ...)
}

// Dialogue is one running conversation.
type Dialogue interface {
	// SampleRate is the rate of the model's frames (24000 for Haru).
	SampleRate() int
	// Audio adds the person's audio (16-bit LE mono PCM at the rate given to Open), in order.
	Audio(seq int, pcm []byte) error
	// Frames delivers the model's frames; it is closed when the conversation ended.
	Frames() <-chan Frame
	// HangUp ends the conversation once the model heard the audio sent.
	HangUp() error
	// Cancel ends it at once (the person went away, the node is needed elsewhere).
	Cancel()
	// Wait returns once the conversation ended, and how.
	Wait() DialogueEnd
}

// Dialoguer starts conversations (speech.cpp's worker; a fake in tests).
type Dialoguer interface {
	Models() []string
	Voices() []string
	Open(ctx context.Context, model string, sampleRate int, opts DialogueOptions) (Dialogue, error)
}

// --- the worker client (protocol 4 over any pipe) ------------------------------------------------

type workerLine struct {
	Type     string          `json:"type"`
	ID       string          `json:"id,omitempty"`
	Seq      int             `json:"seq"`
	PCM      string          `json:"pcm,omitempty"`
	Text     string          `json:"text,omitempty"`
	Protocol int             `json:"protocol,omitempty"`
	Frames   int             `json:"frames,omitempty"`
	Model    json.RawMessage `json:"model,omitempty"`
	Error    *struct {
		Code    string `json:"code"`
		Option  string `json:"option"`
		Message string `json:"message"`
	} `json:"error,omitempty"`
}

// worker is one speech.cpp worker: its stdin (w) and the lines of its stdout after the ready line.
// It runs one request at a time here: an add_voice or one conversation.
type worker struct {
	w      io.WriteCloser
	lines  chan workerLine // closed when stdout ends or carries something that is not JSON
	gone   chan struct{}   // closed with lines: the worker can take no more requests
	rate   int
	kill   func() // stops the process (nil for pipes in tests)
	model  string
	voices map[string]bool // voices added (--add-voice or add_voice)

	wmu    sync.Mutex
	closed bool
	n      int // requests sent, for their ids
}

// startWorker waits for the worker's ready line and reads its lines from then on.
func startWorker(ctx context.Context, w io.WriteCloser, r io.Reader, kill func()) (*worker, error) {
	sc := bufio.NewScanner(r)
	sc.Buffer(make([]byte, 64*1024), maxWorkerLine)
	ready := make(chan error, 1)
	rate := 24000
	go func() {
		if !sc.Scan() {
			ready <- fmt.Errorf("the worker ended before it was ready: %w", sc.Err())
			return
		}
		var l workerLine
		if err := json.Unmarshal(sc.Bytes(), &l); err != nil {
			ready <- fmt.Errorf("the worker's first line is not JSON: %w", err)
			return
		}
		switch {
		case l.Type == "fatal" && l.Error != nil:
			ready <- fmt.Errorf("the worker could not start: %s: %s", l.Error.Code, l.Error.Message)
		case l.Type != "ready":
			ready <- fmt.Errorf("the worker's first line is %q, not ready", l.Type)
		case l.Protocol != WorkerProtocol:
			ready <- fmt.Errorf("the worker speaks protocol %d, this node %d", l.Protocol, WorkerProtocol)
		default:
			var m struct {
				SampleRate int `json:"sample_rate"`
			}
			if json.Unmarshal(l.Model, &m) == nil && m.SampleRate > 0 {
				rate = m.SampleRate
			}
			ready <- nil
		}
	}()
	select {
	case err := <-ready:
		if err != nil {
			return nil, err
		}
	case <-ctx.Done():
		return nil, ctx.Err()
	case <-time.After(readyTimeout):
		return nil, errors.New("the worker was not ready in time")
	}
	k := &worker{w: w, lines: make(chan workerLine, 64), gone: make(chan struct{}), rate: rate, kill: kill,
		voices: map[string]bool{}}
	go func() {
		defer close(k.lines) // after gone: a conversation that sees its lines end finds the worker gone
		defer close(k.gone)
		for sc.Scan() {
			var l workerLine
			if json.Unmarshal(sc.Bytes(), &l) != nil {
				return // a worker that writes no JSON is broken: it takes no more requests
			}
			k.lines <- l
		}
	}()
	return k, nil
}

func (k *worker) send(v any) error {
	b, err := json.Marshal(v)
	if err != nil {
		return err
	}
	k.wmu.Lock()
	defer k.wmu.Unlock()
	if k.closed {
		return errors.New("the worker has stopped")
	}
	_, err = k.w.Write(append(b, '\n'))
	return err
}

func (k *worker) nextID(prefix string) string {
	k.wmu.Lock()
	defer k.wmu.Unlock()
	k.n++
	if k.n == 1 {
		return prefix
	}
	return fmt.Sprintf("%s%d", prefix, k.n)
}

// alive reports whether the worker still takes requests.
func (k *worker) alive() bool {
	k.wmu.Lock()
	closed := k.closed
	k.wmu.Unlock()
	if closed { // stopped (a broken line, a cancel that did not take): not kept warm
		return false
	}
	select {
	case <-k.gone:
		return false
	default:
		return true
	}
}

// addVoice adds a reference recording at run time (add_voice) and waits for its end.
func (k *worker) addVoice(ctx context.Context, name, path string) error {
	if k.voices[name] {
		return nil
	}
	id := k.nextID("v")
	if err := k.send(map[string]any{"type": "add_voice", "id": id, "name": name, "path": path}); err != nil {
		return err
	}
	for {
		select {
		case l, ok := <-k.lines:
			if !ok {
				return errors.New("the worker ended while it added the voice")
			}
			if l.ID != id {
				continue
			}
			switch l.Type {
			case "end":
				k.voices[name] = true
				return nil
			case "error":
				if l.Error != nil {
					return fmt.Errorf("%w: %s: %s", ErrVoice, l.Error.Code, l.Error.Message)
				}
				return fmt.Errorf("%w: the worker could not add it", ErrVoice)
			case "cancelled":
				return context.Canceled
			}
		case <-ctx.Done():
			return ctx.Err() // add_voice cannot be stopped once it runs: the worker is dropped
		}
	}
}

// stop closes the worker's stdin (it exits once its requests are answered) and stops the
// process when it has not gone after grace.
func (k *worker) stop(grace time.Duration) {
	k.wmu.Lock()
	already := k.closed
	k.closed = true
	k.wmu.Unlock()
	if !already {
		_ = k.w.Close()
	}
	select {
	case <-k.gone:
	case <-time.After(grace):
	}
	if k.kill != nil {
		k.kill()
	}
}

// workerDialogue runs one conversation of a worker.
type workerDialogue struct {
	k      *worker
	id     string
	frames chan Frame
	done   chan struct{}
	onEnd  func() // runs when the conversation ended, before Wait returns (nil: nothing)

	mu     sync.Mutex
	closed bool
	end    DialogueEnd
}

// dialogue starts a conversation on the worker and reads its frames until it ends; the worker
// stays when it ends.
func (k *worker) dialogue(sampleRate int, opts DialogueOptions, onEnd func()) (*workerDialogue, error) {
	d := &workerDialogue{k: k, id: k.nextID("d"), frames: make(chan Frame, 64), done: make(chan struct{}), onEnd: onEnd}
	start := map[string]any{"type": "dialogue", "id": d.id, "sample_rate": sampleRate}
	b, _ := json.Marshal(opts)
	var o map[string]any
	_ = json.Unmarshal(b, &o)
	for key, v := range o {
		start[key] = v
	}
	if err := k.send(start); err != nil {
		return nil, err
	}
	go d.read()
	return d, nil
}

func (d *workerDialogue) send(v any) error {
	d.mu.Lock()
	closed := d.closed
	d.mu.Unlock()
	if closed {
		return errors.New("the conversation has ended")
	}
	return d.k.send(v)
}

func (d *workerDialogue) read() {
	end := DialogueEnd{Err: errors.New("the worker ended without ending the conversation")}
	defer func() {
		d.mu.Lock()
		d.end, d.closed = end, true
		d.mu.Unlock()
		close(d.frames)
		if d.onEnd != nil { // the engine is free again before anyone learns of the end
			d.onEnd()
		}
		close(d.done)
	}()
	for l := range d.k.lines {
		if l.ID != d.id {
			continue // the answer of an earlier request of the worker
		}
		switch l.Type {
		case "chunk":
			pcm, err := base64.StdEncoding.DecodeString(l.PCM)
			if err != nil {
				end.Err = fmt.Errorf("the worker wrote a frame that is not base64: %w", err)
				d.k.stop(0) // it can no longer be trusted with another conversation
				return
			}
			d.frames <- Frame{Seq: l.Seq, PCM: pcm, Text: l.Text}
			end.Frames++
		case "end":
			end.Err = nil
			if l.Frames > 0 {
				end.Frames = l.Frames
			}
			return
		case "cancelled":
			end.Err = context.Canceled
			return
		case "error":
			if l.Error != nil {
				end.Err = fmt.Errorf("%s: %s", l.Error.Code, l.Error.Message)
			} else {
				end.Err = errors.New("the worker reported an error")
			}
			return
		case "progress":
		default:
			end.Err = fmt.Errorf("the worker wrote an unknown line %q", l.Type)
			d.k.stop(0)
			return
		}
	}
}

func (d *workerDialogue) SampleRate() int      { return d.k.rate }
func (d *workerDialogue) Frames() <-chan Frame { return d.frames }

func (d *workerDialogue) Audio(seq int, pcm []byte) error {
	if len(pcm) == 0 || len(pcm)%2 != 0 || len(pcm) > MaxAudioChunkBytes {
		return fmt.Errorf("audio: 1..%d bytes of 16-bit samples", MaxAudioChunkBytes)
	}
	return d.send(map[string]any{"type": "chunk", "id": d.id, "seq": seq, "pcm": base64.StdEncoding.EncodeToString(pcm)})
}

func (d *workerDialogue) HangUp() error {
	return d.send(map[string]any{"type": "hang_up", "id": d.id})
}

func (d *workerDialogue) Cancel() {
	if d.send(map[string]any{"type": "cancel", "id": d.id}) != nil {
		return
	}
	select {
	case <-d.done:
	case <-time.After(2 * time.Second): // a cancel takes effect at the next frame
		d.k.stop(0) // a worker that does not stop is not kept warm either
	}
}

func (d *workerDialogue) Wait() DialogueEnd {
	<-d.done
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.end
}

// --- the real engine --------------------------------------------------------------------------

// DialogueState is what the dialogue engine does now (the inventory's voice.dialogue).
type DialogueState struct {
	State     string // off, loading, warm or talking
	Model     string
	Voice     string
	Since     time.Time
	WarmUntil time.Time
}

// Dialogue states.
const (
	StateOff     = "off"
	StateLoading = "loading"
	StateWarm    = "warm"
	StateTalking = "talking"
)

// Speech runs conversations with speech.cpp's worker: models in voice-models/dialogue/*.gguf,
// voices (reference recordings) in voice-models/dialogue-voices/*.wav.
type Speech struct {
	DataDir   string
	Installer *llamacpp.Installer
	Backend   string // vulkan or cpu
	Device    string // auto, gpu, cpu or a device name of `speech devices`
	// WarmTTL is how long a worker stays loaded after a conversation or Warm (0: it stops after
	// each conversation, as before the speed plan).
	WarmTTL time.Duration
	// TakeGPU is called before a worker starts on a GPU: the node unloads its GPU model loads,
	// so the model finds the card free (nil: nothing to do).
	TakeGPU func(ctx context.Context)
	// Changed is called when the state changes (the node sends its inventory); nil: nothing.
	Changed func()
	// Now is the clock (nil: time.Now).
	Now func() time.Time
	// launch starts a worker for model with the given voice added (nil: the speech.cpp process;
	// a scripted worker in tests).
	launch func(ctx context.Context, model, voice string) (*worker, error)

	mu      sync.Mutex
	talking bool          // a conversation runs
	loading chan struct{} // a worker is being started; closed when that ended
	warm    *worker       // the loaded worker between conversations
	state   DialogueState
	timer   *time.Timer
	closed  bool       // Close was called: no worker is kept warm any more
	making  sync.Mutex // one reference recording is made at a time (MakeVoice)
}

// NewSpeechInstaller returns the installer of the pinned build below <data dir>/runtime-voice.
func NewSpeechInstaller(dataDir string) *llamacpp.Installer {
	i := llamacpp.NewInstaller(filepath.Join(dataDir, "runtime-voice", "speech"))
	i.Manifest, i.Executables = SpeechPins(), []string{"speech"}
	return i
}

// SpeechBackend picks the build: Vulkan where the machine has a GPU (both Windows and Linux have a
// Vulkan build), else the CPU (Linux only: there is no Windows CPU build, the Vulkan build falls
// back to the CPU).
func SpeechBackend(goos, device string, hasGPU bool) string {
	if goos == "windows" || (hasGPU && device != "cpu") {
		return llamacpp.BackendVulkan
	}
	return llamacpp.BackendCPU
}

// InstallSpeech installs the pinned speech.cpp build (about 30 MB). Called when dialogue is on.
func (s *Speech) InstallSpeech(ctx context.Context) error {
	inst, err := s.Installer.Ensure(ctx, s.Installer.Manifest.Default, s.Backend, nil)
	if err != nil {
		return err
	}
	if runtime.GOOS != "windows" { // the release's zip may carry no execute bit
		return os.Chmod(inst.Server, 0o750) //nolint:gosec // a program: it must be executable by the node
	}
	return nil
}

// Installed reports whether the speech.cpp build is there.
func (s *Speech) Installed() bool {
	if s.Installer == nil {
		return false
	}
	_, ok := s.Installer.Installed(s.Installer.Manifest.Default, s.Backend)
	return ok
}

// OnGPU reports whether the worker runs on a GPU (the Vulkan build, not forced to the CPU).
func (s *Speech) OnGPU() bool { return s.Backend == llamacpp.BackendVulkan && s.Device != "cpu" }

func (s *Speech) modelDir() string { return filepath.Join(s.DataDir, "voice-models", KindDialogue) }
func (s *Speech) voiceDir() string {
	return filepath.Join(s.DataDir, "voice-models", "dialogue-voices")
}
func (s *Speech) voicePath(name string) string { return filepath.Join(s.voiceDir(), name+".wav") }

// Models lists the dialogue models of the node.
func (s *Speech) Models() []string { return listFiles(s.modelDir(), ".gguf", "") }

// Voices lists the reference recordings of the node.
func (s *Speech) Voices() []string { return listFiles(s.voiceDir(), ".wav", "") }

func (s *Speech) now() time.Time {
	if s.Now != nil {
		return s.Now()
	}
	return time.Now()
}

// State is what the engine does now.
func (s *Speech) State() DialogueState {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.state.State == "" {
		return DialogueState{State: StateOff}
	}
	return s.state
}

// HoldsGPU reports whether a worker is loaded on the GPU or loading (the node reloads none of its
// own GPU models meanwhile).
func (s *Speech) HoldsGPU() bool {
	st := s.State().State
	return s.OnGPU() && st != StateOff
}

// SetHooks sets TakeGPU and Changed (the node's agent, once it has the engine).
func (s *Speech) SetHooks(takeGPU func(ctx context.Context), changed func()) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.TakeGPU, s.Changed = takeGPU, changed
}

func (s *Speech) hooks() (func(ctx context.Context), func()) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.TakeGPU, s.Changed
}

func (s *Speech) changed() {
	if _, changed := s.hooks(); changed != nil {
		changed()
	}
}

func (s *Speech) setState(st DialogueState) {
	s.mu.Lock()
	s.state = st
	s.mu.Unlock()
	s.changed()
}

// take returns the warm worker for model (stopping its timer), or nil for a cold start (the caller
// launches one). Either way the caller holds the engine until it calls loaded, so no second
// worker starts meanwhile; a load in flight is waited for. ErrBusy while a conversation runs (or,
// with talk false, a load is in flight).
func (s *Speech) take(ctx context.Context, model string, talk bool) (k *worker, cold bool, err error) {
	for {
		s.mu.Lock()
		if s.talking {
			s.mu.Unlock()
			return nil, false, ErrBusy
		}
		if s.loading != nil {
			ch := s.loading
			s.mu.Unlock()
			if !talk {
				return nil, false, ErrBusy
			}
			select {
			case <-ch:
				continue
			case <-ctx.Done():
				return nil, false, ctx.Err()
			}
		}
		var old *worker
		if s.warm != nil && (s.warm.model != model || !s.warm.alive()) {
			old, s.warm = s.warm, nil
		}
		if s.timer != nil {
			s.timer.Stop()
			s.timer = nil
		}
		k = s.warm
		s.warm = nil
		s.loading = make(chan struct{})
		s.talking = talk
		s.mu.Unlock()
		if old != nil {
			old.stop(5 * time.Second)
		}
		return k, k == nil, nil
	}
}

// loaded ends what take reserved: the worker is ready (or failed).
func (s *Speech) loaded() {
	s.mu.Lock()
	if s.loading != nil {
		close(s.loading)
		s.loading = nil
	}
	s.mu.Unlock()
}

// start launches a worker for model on a cold start, telling the node to free its GPU first.
func (s *Speech) start(ctx context.Context, model, voice string) (*worker, error) {
	s.setState(DialogueState{State: StateLoading, Model: model, Voice: voice, Since: s.now()})
	if take, _ := s.hooks(); s.OnGPU() && take != nil {
		take(ctx)
	}
	launch := s.launch
	if launch == nil {
		launch = s.launchProcess
	}
	k, err := launch(ctx, model, voice)
	if err != nil {
		return nil, err
	}
	k.model = model
	if voice != "" {
		k.voices[voice] = true
	}
	return k, nil
}

// keep holds a worker for WarmTTL after a conversation or a Warm, or stops it at once; it also
// ends the conversation's hold on the engine, in the same step, so no second worker starts between.
func (s *Speech) keep(k *worker, voice string) {
	s.mu.Lock()
	closed := s.closed
	s.mu.Unlock()
	if closed || s.WarmTTL <= 0 || k == nil || !k.alive() {
		if k != nil {
			k.stop(5 * time.Second)
		}
		s.mu.Lock()
		s.talking = false
		s.mu.Unlock()
		s.setState(DialogueState{State: StateOff})
		return
	}
	now := s.now()
	s.mu.Lock()
	s.talking = false
	s.warm = k
	s.timer = time.AfterFunc(s.WarmTTL, func() { s.cool(k) })
	s.state = DialogueState{State: StateWarm, Model: k.model, Voice: voice, Since: now, WarmUntil: now.Add(s.WarmTTL)}
	s.mu.Unlock()
	go func() { // a warm worker that dies on its own is let go
		<-k.gone
		s.cool(k)
	}()
	s.changed()
}

// cool stops the warm worker k when it is still the warm one.
func (s *Speech) cool(k *worker) {
	s.mu.Lock()
	if s.warm != k {
		s.mu.Unlock()
		return
	}
	s.warm = nil
	if s.timer != nil {
		s.timer.Stop()
		s.timer = nil
	}
	s.state = DialogueState{State: StateOff}
	s.mu.Unlock()
	k.stop(5 * time.Second)
	s.changed()
}

// Close stops the warm worker and keeps none from now on (the node replaced this engine after a
// config change). A running conversation ends as it would; its worker stops after it.
func (s *Speech) Close() {
	s.mu.Lock()
	s.closed = true
	k := s.warm
	s.mu.Unlock()
	if k != nil {
		s.cool(k)
	}
}

// Warm loads model (with voice, when the node has it) ahead of a conversation and keeps it for
// WarmTTL; a warm worker of that model only gets its time renewed. Nothing happens when WarmTTL is
// 0; ErrBusy while a conversation runs or a load is in flight.
// UNVERIFIED on real hardware: the warm worker (add_voice at run time) was not tried on a GPU.
func (s *Speech) Warm(ctx context.Context, model, voice string) error {
	s.mu.Lock()
	closed := s.closed
	s.mu.Unlock()
	if closed || s.WarmTTL <= 0 {
		return nil
	}
	model, err := pick(s.Models(), model, "dialogue model")
	if err != nil {
		return err
	}
	if voice != "" && !slices.Contains(s.Voices(), voice) {
		voice = "" // a voice the node lacks is the conversation's problem, not the warm-up's
	}
	k, cold, err := s.take(ctx, model, false) // a cold start without the build is ErrNotInstalled
	if err != nil {
		return err
	}
	defer s.loaded()
	if cold {
		k, err = s.start(ctx, model, voice)
		if err != nil {
			s.setState(DialogueState{State: StateOff})
			return err
		}
	} else if voice != "" {
		if err := k.addVoice(ctx, voice, s.voicePath(voice)); err != nil {
			k.stop(0)
			s.setState(DialogueState{State: StateOff})
			return err
		}
	}
	s.keep(k, voice)
	return nil
}

// Open starts a conversation: on the warm worker of model when there is one, else on a new worker.
// One conversation runs at a time: the model holds about 7 GB of a GPU.
// UNVERIFIED on real hardware: through a node (the worker protocol was checked by hand with the
// Windows Vulkan build of v0.11.2 on an AMD GPU).
func (s *Speech) Open(ctx context.Context, model string, sampleRate int, opts DialogueOptions) (Dialogue, error) {
	model, err := pick(s.Models(), model, "dialogue model")
	if err != nil {
		return nil, err
	}
	if sampleRate < 8000 || sampleRate > 48000 {
		return nil, fmt.Errorf("sample_rate must be 8000..48000")
	}
	if err := opts.Validate(s.Voices()); err != nil {
		return nil, err
	}
	if opts.MaxSeconds == 0 {
		opts.MaxSeconds = MaxDialogueSeconds
	}
	k, cold, err := s.take(ctx, model, true)
	if err != nil {
		return nil, err
	}
	release := func(k *worker) {
		if k != nil {
			k.stop(5 * time.Second)
		}
		s.mu.Lock()
		s.talking = false
		s.mu.Unlock()
		s.setState(DialogueState{State: StateOff})
	}
	defer s.loaded() // talking holds the engine from here on
	if cold {
		k, err = s.start(ctx, model, opts.Voice)
		if err != nil {
			release(nil)
			return nil, err
		}
	} else if opts.Voice != "" {
		if err := k.addVoice(ctx, opts.Voice, s.voicePath(opts.Voice)); err != nil {
			release(k)
			return nil, err
		}
	}
	s.setState(DialogueState{State: StateTalking, Model: model, Voice: opts.Voice, Since: s.now()})
	d, err := k.dialogue(sampleRate, opts, func() { s.keep(k, opts.Voice) })
	if err != nil {
		release(k)
		return nil, err
	}
	return d, nil
}

// launchProcess starts speech.cpp's worker process for model (the voice read at start).
func (s *Speech) launchProcess(ctx context.Context, model, voice string) (*worker, error) {
	inst, ok := s.Installer.Installed(s.Installer.Manifest.Default, s.Backend)
	if !ok {
		return nil, fmt.Errorf("%w: speech.cpp", ErrNotInstalled)
	}
	args := []string{"worker", filepath.Join(s.modelDir(), model+".gguf")}
	if s.Device != "" {
		args = append(args, "--device", s.Device)
	}
	if voice != "" { // only the voice asked for is read
		args = append(args, "--add-voice", voice+"="+s.voicePath(voice))
	}
	wctx, cancel := context.WithCancel(context.Background()) // the worker outlives the request that started it
	cmd := proc.CommandContext(wctx, inst.Server, args...)
	cmd.Dir = inst.Dir
	cmd.Env = append(os.Environ(), append(libEnv(inst.Dir), "SPEECH_HOME="+filepath.Join(s.DataDir, "runtime-voice", "speech-home"))...)
	cmd.Stderr = io.Discard
	stdin, err := cmd.StdinPipe()
	if err != nil {
		cancel()
		return nil, err
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		cancel()
		return nil, err
	}
	if err := cmd.Start(); err != nil {
		cancel()
		return nil, fmt.Errorf("speech worker: %w", err)
	}
	k, err := startWorker(ctx, stdin, stdout, cancel)
	if err != nil {
		cancel()
		_ = cmd.Wait()
		return nil, err
	}
	go func() {
		_ = cmd.Wait()
		cancel()
	}()
	return k, nil
}
