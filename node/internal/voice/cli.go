package voice

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"time"
	"unicode"

	"topcoat/node/internal/llamacpp"
	"topcoat/node/internal/proc"
)

// Exec runs bin with args in dir, with extra environment and stdin; it returns stderr for error
// messages. Injectable for tests.
type Exec func(ctx context.Context, bin string, args []string, dir string, env []string, stdin []byte) (stderr []byte, err error)

// RealExec runs the program at low priority (proc.CommandContext), as llama-server runs.
func RealExec(ctx context.Context, bin string, args []string, dir string, env []string, stdin []byte) ([]byte, error) {
	cmd := proc.CommandContext(ctx, bin, args...)
	cmd.Dir = dir
	cmd.Env = append(os.Environ(), env...)
	cmd.Stdin = bytes.NewReader(stdin)
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	err := cmd.Run()
	return stderr.Bytes(), err
}

// Options configure the real engines.
type Options struct {
	// DataDir is the node data dir: voice-models/stt (whisper ggml-*.bin), voice-models/tts
	// (Piper *.onnx with *.onnx.json) and runtime-voice/ live below it.
	DataDir string
	// WhisperBackend is cpu or cuda (Windows only); Threads the -t of whisper-cli (0 = 4).
	WhisperBackend string
	Threads        int
	Whisper        *llamacpp.Installer
	Piper          *llamacpp.Installer
	Exec           Exec
	Timeout        time.Duration // per request, default 2 min
}

func (o *Options) defaults() {
	if o.Exec == nil {
		o.Exec = RealExec
	}
	if o.Timeout <= 0 {
		o.Timeout = 2 * time.Minute
	}
	if o.Threads <= 0 {
		o.Threads = 4
	}
	if o.WhisperBackend == "" {
		o.WhisperBackend = llamacpp.BackendCPU
	}
}

// ErrNotInstalled is the answer of a voice capability whose build is not installed yet: the
// builds are installed when voice is switched on (Install), never by a read-only call.
var ErrNotInstalled = errors.New("not installed yet (it installs when voice is switched on in the node's config)")

// Install installs the pinned whisper.cpp and Piper builds (up to about 685 MB). The node calls
// it when config.tools.voice is switched on, so the read-only capabilities only run what is there.
func Install(ctx context.Context, o Options) error {
	o.defaults()
	if _, err := o.Whisper.Ensure(ctx, o.Whisper.Manifest.Default, o.WhisperBackend, nil); err != nil {
		return fmt.Errorf("install whisper.cpp: %w", err)
	}
	if _, err := o.Piper.Ensure(ctx, o.Piper.Manifest.Default, llamacpp.BackendCPU, nil); err != nil {
		return fmt.Errorf("install piper: %w", err)
	}
	return nil
}

// NewInstallers returns the installers of the pinned builds below <data dir>/runtime-voice.
func NewInstallers(dataDir string) (whisper, piper *llamacpp.Installer) {
	root := filepath.Join(dataDir, "runtime-voice")
	whisper = llamacpp.NewInstaller(filepath.Join(root, "whisper"))
	whisper.Manifest, whisper.Executables = WhisperPins(), []string{"whisper-cli"}
	piper = llamacpp.NewInstaller(filepath.Join(root, "piper"))
	piper.Manifest, piper.Executables = PiperPins(), []string{"piper"}
	return whisper, piper
}

// WhisperThreads is the -t of whisper-cli for a machine with cpus logical CPUs: all but two (the
// dialogue worker, Piper and the node keep some), at least 4 and at most 8. Measured on a 12-thread
// Ryzen with ggml-small (3.5 s of speech): 3.0 s at 4 threads, 2.2 s at 8, 2.0 s at 12; the encoder
// is what costs, so a few more threads beyond 8 buy little and take the CPU from the rest.
func WhisperThreads(cpus int) int {
	return min(max(cpus-2, 4), 8)
}

// WhisperBackend picks the whisper.cpp build: CUDA only on Windows with an NVIDIA GPU (there is
// neither a Linux GPU build nor a Vulkan one), otherwise the CPU.
func WhisperBackend(goos, configured string, vendors []string) string {
	if configured == llamacpp.BackendCPU {
		return configured
	}
	if goos == "windows" {
		for _, v := range vendors {
			if v == "nvidia" {
				return llamacpp.BackendCUDA
			}
		}
	}
	return llamacpp.BackendCPU
}

// libEnv lets the program find the libraries next to it (Linux; Windows looks there anyway).
func libEnv(dir string) []string {
	if runtime.GOOS == "windows" {
		return nil
	}
	return []string{"LD_LIBRARY_PATH=" + dir}
}

// --- whisper.cpp -------------------------------------------------------------------------

// Whisper is the speech-to-text engine: whisper-cli per request.
type Whisper struct{ o Options }

// NewWhisper returns the engine; it runs the installed build only (see Install).
func NewWhisper(o Options) *Whisper { o.defaults(); return &Whisper{o: o} }

func (w *Whisper) dir() string { return filepath.Join(w.o.DataDir, "voice-models", "stt") }

// Models implements Transcriber: ggml-*.bin files, named without the extension.
func (w *Whisper) Models() []string { return listFiles(w.dir(), ".bin", "") }

// Installed reports whether the whisper.cpp build is there (the inventory's voice section).
func (w *Whisper) Installed() bool {
	if w.o.Whisper == nil {
		return false
	}
	_, ok := w.o.Whisper.Installed(w.o.Whisper.Manifest.Default, w.o.WhisperBackend)
	return ok
}

// Backend is the whisper.cpp build's backend (cpu or cuda).
func (w *Whisper) Backend() string { return w.o.WhisperBackend }

// Transcribe implements Transcriber.
// UNVERIFIED on real hardware: through a node (verified by hand with the pinned Linux build).
func (w *Whisper) Transcribe(ctx context.Context, wav []byte, model, language, words string) (Transcript, error) {
	model, err := pick(w.Models(), model, "speech-to-text model")
	if err != nil {
		return Transcript{}, err
	}
	inst, ok := w.o.Whisper.Installed(w.o.Whisper.Manifest.Default, w.o.WhisperBackend)
	if !ok {
		return Transcript{}, fmt.Errorf("%w: whisper.cpp", ErrNotInstalled)
	}
	removeLeftovers(2 * w.o.Timeout)
	tmp, err := os.MkdirTemp("", requestDir)
	if err != nil {
		return Transcript{}, err
	}
	defer os.RemoveAll(tmp) //nolint:errcheck // best effort: audio is not kept (D127)
	in := filepath.Join(tmp, "in.wav")
	if err := os.WriteFile(in, wav, 0o600); err != nil {
		return Transcript{}, err
	}
	if language == "" {
		language = "auto"
	}
	// the program runs in tmp, so its own files need no path (see writeArgs)
	args := []string{"-m", filepath.Join(w.dir(), model+".bin"), "-f", filepath.Base(in), "-l", language,
		"-oj", "-of", "out", "-nt", "-np", "-t", fmt.Sprint(w.o.Threads),
		"-bs", "1", "-bo", "1"} // greedy: same words as the beam on short turns, ~10 % faster
	if n := audioContext(wav); n > 0 {
		args = append(args, "-ac", fmt.Sprint(n))
	}
	// whisper reads the prompt as what was said before: its words become likely, not certain.
	// Measured on 32 German sentences (ggml-small, 8 threads): "Nodes", "Jellyfin" and host names
	// come out right far more often, everyday sentences stay the same, about 0.1 s more
	if words != "" {
		args = append(args, "--prompt", words)
	}
	if err := writeArgs(filepath.Join(tmp, argsFile), args); err != nil {
		return Transcript{}, err
	}
	ctx, cancel := context.WithTimeout(ctx, w.o.Timeout)
	defer cancel()
	if stderr, err := w.o.Exec(ctx, inst.Server, []string{"@" + argsFile}, tmp, libEnv(inst.Dir), nil); err != nil {
		return Transcript{}, fmt.Errorf("whisper-cli: %w: %s", err, lastLine(stderr))
	}
	raw, err := os.ReadFile(filepath.Join(tmp, "out.json"))
	if err != nil {
		return Transcript{}, fmt.Errorf("whisper-cli wrote no result: %w", err)
	}
	return parseWhisperJSON(raw)
}

const (
	requestDir = "topcoat-stt-" // + a random part: one directory per request
	argsFile   = "args.txt"
)

// removeLeftovers removes the directories of requests that never ended because the node was killed
// or lost power. No request runs as long as age, so one that is going on (here or in a second node
// on this machine) is left alone.
func removeLeftovers(age time.Duration) {
	entries, _ := os.ReadDir(os.TempDir()) // best effort, like the removal after a request
	for _, e := range entries {
		if !e.IsDir() || !strings.HasPrefix(e.Name(), requestDir) {
			continue
		}
		if info, err := e.Info(); err == nil && time.Since(info.ModTime()) > age {
			_ = os.RemoveAll(filepath.Join(os.TempDir(), e.Name()))
		}
	}
}

// writeArgs writes a whisper-cli response file: "@file" as the only argument makes it read its
// arguments from there, one per line. Only the node's account can read the file, like the audio
// next to it. On Windows whisper-cli takes the prompt as UTF-8, which the file is and
// a command line is not, but opens the file, the audio and its result by the system's code page:
// they are named without a path, in the working directory.
func writeArgs(path string, args []string) error {
	for _, a := range args {
		if strings.ContainsFunc(a, unicode.IsControl) {
			return errors.New("an argument of whisper-cli has a control character")
		}
	}
	return os.WriteFile(path, []byte(strings.Join(args, "\n")+"\n"), 0o600)
}

// Whisper's encoder always works on a 30-second window (1500 positions, 50 per second), however
// short the recording: that is most of the time a short turn costs. audioContext fits the window
// to the recording, with a margin, so a 2-second question is encoded in ~0.4 s instead of ~1.5 s.
// Measured on 8 German turns of 1.6–5.2 s (ggml-small, 8 threads): 0.63–0.97 s instead of
// 2.0–2.3 s with the same words as the full window; without the margin (or with a fixed small
// window) words go wrong.
const (
	whisperFullContext = 1500
	whisperPerSecond   = 50
	whisperMargin      = 256
)

// audioContext is the -ac for a WAV: its length in encoder positions plus whisperMargin, rounded
// up to 64; 0 (the full window) when it would not be smaller or the header cannot be read.
func audioContext(wav []byte) int {
	if !isWAV(wav) {
		return 0
	}
	byteRate := int(binary.LittleEndian.Uint32(wav[28:32]))
	if byteRate <= 0 {
		return 0
	}
	positions := ((len(wav)-44)*whisperPerSecond + byteRate - 1) / byteRate
	n := (positions + whisperMargin + 63) / 64 * 64
	if n >= whisperFullContext {
		return 0
	}
	return n
}

// parseWhisperJSON reads whisper-cli's -oj output.
func parseWhisperJSON(raw []byte) (Transcript, error) {
	var out struct {
		Result struct {
			Language string `json:"language"`
		} `json:"result"`
		Transcription []struct {
			Text string `json:"text"`
		} `json:"transcription"`
	}
	if err := json.Unmarshal(raw, &out); err != nil {
		return Transcript{}, fmt.Errorf("whisper-cli result: %w", err)
	}
	parts := make([]string, 0, len(out.Transcription))
	for _, s := range out.Transcription {
		if t := strings.TrimSpace(s.Text); t != "" {
			parts = append(parts, t)
		}
	}
	return Transcript{Text: strings.Join(parts, " "), Language: out.Result.Language}, nil
}

// --- Piper -------------------------------------------------------------------------------

// Piper is the text-to-speech engine: piper per request, the text on stdin.
type Piper struct{ o Options }

// NewPiper returns the engine; it runs the installed build only (see Install).
func NewPiper(o Options) *Piper { o.defaults(); return &Piper{o: o} }

func (p *Piper) dir() string { return filepath.Join(p.o.DataDir, "voice-models", "tts") }

// Voices implements Speaker: *.onnx files that have their *.onnx.json next to them.
func (p *Piper) Voices() []string { return listFiles(p.dir(), ".onnx", ".json") }

// Installed reports whether the Piper build is there (the inventory's voice section).
func (p *Piper) Installed() bool {
	if p.o.Piper == nil {
		return false
	}
	_, ok := p.o.Piper.Installed(p.o.Piper.Manifest.Default, llamacpp.BackendCPU)
	return ok
}

// Speak implements Speaker and returns a WAV file.
// UNVERIFIED on real hardware: through a node (verified by hand with the pinned Linux build).
func (p *Piper) Speak(ctx context.Context, text, voice string) ([]byte, error) {
	voice, err := pick(p.Voices(), voice, "voice")
	if err != nil {
		return nil, err
	}
	inst, ok := p.o.Piper.Installed(p.o.Piper.Manifest.Default, llamacpp.BackendCPU)
	if !ok {
		return nil, fmt.Errorf("%w: piper", ErrNotInstalled)
	}
	tmp, err := os.MkdirTemp("", "topcoat-tts-")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(tmp) //nolint:errcheck // best effort
	out := filepath.Join(tmp, "out.wav")
	args := []string{"--model", filepath.Join(p.dir(), voice+".onnx"),
		"--espeak_data", filepath.Join(inst.Dir, "espeak-ng-data"), "--output_file", out}
	ctx, cancel := context.WithTimeout(ctx, p.o.Timeout)
	defer cancel()
	// one line per sentence would be read as separate utterances; the text is one
	line := strings.Join(strings.Fields(text), " ") + "\n"
	if stderr, err := p.o.Exec(ctx, inst.Server, args, inst.Dir, libEnv(inst.Dir), []byte(line)); err != nil {
		return nil, fmt.Errorf("piper: %w: %s", err, lastLine(stderr))
	}
	b, err := os.ReadFile(out)
	if err != nil {
		return nil, fmt.Errorf("piper wrote no audio: %w", err)
	}
	return b, nil
}

func lastLine(b []byte) string {
	lines := strings.Split(strings.TrimSpace(string(b)), "\n")
	return strings.TrimSpace(lines[len(lines)-1])
}
