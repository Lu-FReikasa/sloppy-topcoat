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
// process per conversation; it ends with the conversation.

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

// workerDialogue runs one conversation through a worker's stdin (w) and stdout (r). kill stops the
// worker process (nil for pipes in tests).
type workerDialogue struct {
	w      io.WriteCloser
	frames chan Frame
	done   chan struct{}
	rate   int
	kill   func()

	mu     sync.Mutex
	closed bool
	end    DialogueEnd
}

const dialogueID = "d"

// startWorkerDialogue waits for the worker's ready line, starts the conversation and reads its
// frames until it ends.
func startWorkerDialogue(ctx context.Context, w io.WriteCloser, r io.Reader, sampleRate int, opts DialogueOptions, kill func()) (*workerDialogue, error) {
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
				Task       string `json:"task"`
				SampleRate int    `json:"sample_rate"`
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
	d := &workerDialogue{w: w, frames: make(chan Frame, 64), done: make(chan struct{}), rate: rate, kill: kill}
	start := map[string]any{"type": "dialogue", "id": dialogueID, "sample_rate": sampleRate}
	b, _ := json.Marshal(opts)
	var o map[string]any
	_ = json.Unmarshal(b, &o)
	for k, v := range o {
		start[k] = v
	}
	if err := d.send(start); err != nil {
		return nil, err
	}
	go d.read(sc)
	return d, nil
}

func (d *workerDialogue) send(v any) error {
	b, err := json.Marshal(v)
	if err != nil {
		return err
	}
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.closed {
		return errors.New("the conversation has ended")
	}
	_, err = d.w.Write(append(b, '\n'))
	return err
}

func (d *workerDialogue) read(sc *bufio.Scanner) {
	end := DialogueEnd{Err: errors.New("the worker ended without ending the conversation")}
	defer func() {
		d.mu.Lock()
		d.end, d.closed = end, true
		d.mu.Unlock()
		_ = d.w.Close() // the worker exits once its stdin closes
		close(d.frames)
		close(d.done)
	}()
	for sc.Scan() {
		var l workerLine
		if err := json.Unmarshal(sc.Bytes(), &l); err != nil {
			end.Err = fmt.Errorf("the worker wrote a line that is not JSON: %w", err)
			return
		}
		switch l.Type {
		case "chunk":
			pcm, err := base64.StdEncoding.DecodeString(l.PCM)
			if err != nil {
				end.Err = fmt.Errorf("the worker wrote a frame that is not base64: %w", err)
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
			if l.ID == dialogueID {
				return
			}
		case "progress":
		default:
			end.Err = fmt.Errorf("the worker wrote an unknown line %q", l.Type)
			return
		}
	}
	if err := sc.Err(); err != nil {
		end.Err = fmt.Errorf("reading the worker: %w", err)
	}
}

func (d *workerDialogue) SampleRate() int      { return d.rate }
func (d *workerDialogue) Frames() <-chan Frame { return d.frames }

func (d *workerDialogue) Audio(seq int, pcm []byte) error {
	if len(pcm) == 0 || len(pcm)%2 != 0 || len(pcm) > MaxAudioChunkBytes {
		return fmt.Errorf("audio: 1..%d bytes of 16-bit samples", MaxAudioChunkBytes)
	}
	return d.send(map[string]any{"type": "chunk", "id": dialogueID, "seq": seq, "pcm": base64.StdEncoding.EncodeToString(pcm)})
}

func (d *workerDialogue) HangUp() error {
	return d.send(map[string]any{"type": "hang_up", "id": dialogueID})
}

func (d *workerDialogue) Cancel() {
	if d.send(map[string]any{"type": "cancel", "id": dialogueID}) != nil {
		return
	}
	select {
	case <-d.done:
	case <-time.After(2 * time.Second): // a cancel takes effect at the next frame
		if d.kill != nil {
			d.kill()
		}
	}
}

func (d *workerDialogue) Wait() DialogueEnd {
	<-d.done
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.end
}

// --- the real engine --------------------------------------------------------------------------

// Speech runs conversations with speech.cpp's worker: models in voice-models/dialogue/*.gguf,
// voices (reference recordings) in voice-models/dialogue-voices/*.wav.
type Speech struct {
	DataDir   string
	Installer *llamacpp.Installer
	Backend   string // vulkan or cpu
	Device    string // auto, gpu, cpu or a device name of `speech devices`

	mu      sync.Mutex
	running bool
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

func (s *Speech) modelDir() string { return filepath.Join(s.DataDir, "voice-models", KindDialogue) }
func (s *Speech) voiceDir() string {
	return filepath.Join(s.DataDir, "voice-models", "dialogue-voices")
}

// Models lists the dialogue models of the node.
func (s *Speech) Models() []string { return listFiles(s.modelDir(), ".gguf", "") }

// Voices lists the reference recordings of the node.
func (s *Speech) Voices() []string { return listFiles(s.voiceDir(), ".wav", "") }

// Open starts a worker for one conversation. One conversation runs at a time: the model holds
// about 7 GB of a GPU.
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
	voices := s.Voices()
	if err := opts.Validate(voices); err != nil {
		return nil, err
	}
	inst, ok := s.Installer.Installed(s.Installer.Manifest.Default, s.Backend)
	if !ok {
		return nil, fmt.Errorf("%w: speech.cpp", ErrNotInstalled)
	}
	s.mu.Lock()
	if s.running {
		s.mu.Unlock()
		return nil, ErrBusy
	}
	s.running = true
	s.mu.Unlock()
	release := func() { s.mu.Lock(); s.running = false; s.mu.Unlock() }

	if opts.MaxSeconds == 0 {
		opts.MaxSeconds = MaxDialogueSeconds
	}
	args := []string{"worker", filepath.Join(s.modelDir(), model+".gguf")}
	if s.Device != "" {
		args = append(args, "--device", s.Device)
	}
	if opts.Voice != "" { // only the voice asked for is read
		args = append(args, "--add-voice", opts.Voice+"="+filepath.Join(s.voiceDir(), opts.Voice+".wav"))
	}
	wctx, cancel := context.WithCancel(context.Background()) // the conversation outlives the request that opened it
	cmd := proc.CommandContext(wctx, inst.Server, args...)
	cmd.Dir = inst.Dir
	cmd.Env = append(os.Environ(), append(libEnv(inst.Dir), "SPEECH_HOME="+filepath.Join(s.DataDir, "runtime-voice", "speech-home"))...)
	cmd.Stderr = io.Discard
	stdin, err := cmd.StdinPipe()
	if err != nil {
		cancel()
		release()
		return nil, err
	}
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		cancel()
		release()
		return nil, err
	}
	if err := cmd.Start(); err != nil {
		cancel()
		release()
		return nil, fmt.Errorf("speech worker: %w", err)
	}
	d, err := startWorkerDialogue(ctx, stdin, stdout, sampleRate, opts, cancel)
	if err != nil {
		cancel()
		_ = cmd.Wait()
		release()
		return nil, err
	}
	go func() {
		d.Wait()
		// the worker exits once its stdin closed; give it a moment, then stop it
		t := time.AfterFunc(5*time.Second, cancel)
		_ = cmd.Wait()
		t.Stop()
		cancel()
		release()
	}()
	return d, nil
}
