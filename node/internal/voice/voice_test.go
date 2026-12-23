package voice

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"testing"
	"time"
	"unicode"

	"topcoat/node/internal/llamacpp"
	"topcoat/node/internal/providers/capability"
)

func TestThePinsHaveTheBuildsTheNodesUse(t *testing.T) {
	w, p := WhisperPins(), PiperPins()
	for _, b := range [][2]string{{"linux", "cpu"}, {"windows", "cpu"}, {"windows", "cuda"}} {
		if _, err := w.Build(w.Default, b[0], b[1]); err != nil {
			t.Errorf("whisper %v: %v", b, err)
		}
	}
	for _, b := range [][2]string{{"linux", "cpu"}, {"windows", "cpu"}} {
		if _, err := p.Build(p.Default, b[0], b[1]); err != nil {
			t.Errorf("piper %v: %v", b, err)
		}
	}
	if got := WhisperBackend("linux", "auto", []string{"nvidia"}); got != "cpu" {
		t.Errorf("there is no Linux GPU build of whisper.cpp: %s", got)
	}
	if got := WhisperBackend("windows", "auto", []string{"nvidia"}); got != "cuda" {
		t.Errorf("windows nvidia: %s", got)
	}
	if got := WhisperBackend("windows", "auto", []string{"amd"}); got != "cpu" {
		t.Errorf("windows amd (no Vulkan build): %s", got)
	}
}

// installedFake marks a build of in as installed, with its server program at exe.
func installedFake(t *testing.T, in *llamacpp.Installer, backend, exe string) {
	t.Helper()
	dir := filepath.Join(in.Root, in.Manifest.Default+"-"+backend)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		t.Fatal(err)
	}
	server := filepath.Join(dir, exe)
	_ = os.WriteFile(server, []byte("#!"), 0o755)
	marker := fmt.Sprintf(`{"release":%q,"backend":%q,"dir":%q,"server":%q}`, in.Manifest.Default, backend, dir, server)
	if err := os.WriteFile(filepath.Join(dir, "topcoat-install.json"), []byte(marker), 0o644); err != nil {
		t.Fatal(err)
	}
}

func setup(t *testing.T, exec Exec) (*Whisper, *Piper, string) {
	t.Helper()
	data := t.TempDir()
	w, p := NewInstallers(data)
	installedFake(t, w, "cpu", "whisper-cli")
	installedFake(t, p, "cpu", "piper")
	o := Options{DataDir: data, Whisper: w, Piper: p, Exec: exec}
	return NewWhisper(o), NewPiper(o), data
}

func write(t *testing.T, path string, b []byte) {
	t.Helper()
	_ = os.MkdirAll(filepath.Dir(path), 0o755)
	if err := os.WriteFile(path, b, 0o644); err != nil {
		t.Fatal(err)
	}
}

func argAfter(args []string, flag string) string {
	if i := slices.Index(args, flag); i >= 0 && i+1 < len(args) {
		return args[i+1]
	}
	return ""
}

// whisperArgs reads the response file, the one argument whisper-cli gets.
func whisperArgs(t *testing.T, args []string, dir string) []string {
	t.Helper()
	if len(args) != 1 || !strings.HasPrefix(args[0], "@") {
		t.Fatalf("whisper-cli reads a response file only when it is the one argument: %q", args)
	}
	b, err := os.ReadFile(filepath.Join(dir, args[0][1:]))
	if err != nil {
		t.Fatal(err)
	}
	return strings.Split(strings.TrimSuffix(string(b), "\n"), "\n")
}

func TestWhisperRunsOncePerRequestAndReadsItsJSON(t *testing.T) {
	var seen []string
	var tmpDir string
	w, _, data := setup(t, func(_ context.Context, bin string, args []string, dir string, _ []string, _ []byte) ([]byte, error) {
		info, err := os.Stat(filepath.Join(dir, argsFile))
		if err != nil {
			t.Fatal(err)
		}
		if runtime.GOOS != "windows" && info.Mode().Perm() != 0o600 {
			t.Errorf("only the node's account may read the arguments: %v", info.Mode())
		}
		args = whisperArgs(t, args, dir)
		seen = append([]string{bin}, args...)
		tmpDir = dir
		out := filepath.Join(dir, argAfter(args, "-of"))
		in, _ := os.ReadFile(filepath.Join(dir, argAfter(args, "-f")))
		if !isWAV(in) {
			return []byte("not a wav"), errors.New("exit status 1")
		}
		return nil, os.WriteFile(out+".json", []byte(`{"result":{"language":"de"},"transcription":[{"text":" Guten Abend."},{"text":" Wie geht es?"}]}`), 0o600)
	})
	write(t, filepath.Join(data, "voice-models", "stt", "ggml-base.bin"), []byte("x"))
	write(t, filepath.Join(data, "voice-models", "stt", "notes.txt"), []byte("x"))
	if got := w.Models(); !slices.Equal(got, []string{"ggml-base"}) {
		t.Fatalf("models %v", got)
	}
	tr, err := w.Transcribe(context.Background(), SilentWAV(100), "", "", "Topcoat, node-b, Küche")
	if err != nil {
		t.Fatal(err)
	}
	if tr.Text != "Guten Abend. Wie geht es?" || tr.Language != "de" {
		t.Fatalf("%+v", tr)
	}
	if !strings.HasSuffix(seen[0], "whisper-cli") || argAfter(seen, "-l") != "auto" || !slices.Contains(seen, "-oj") ||
		argAfter(seen, "-m") != filepath.Join(data, "voice-models", "stt", "ggml-base.bin") {
		t.Fatalf("args %v", seen)
	}
	if argAfter(seen, "--prompt") != "Topcoat, node-b, Küche" {
		t.Fatalf("the word list must reach whisper: %v", seen)
	}
	if _, err := os.Stat(tmpDir); !os.IsNotExist(err) {
		t.Fatal("the audio and the arguments must not stay on disk (D127)")
	}
	if _, err := w.Transcribe(context.Background(), SilentWAV(100), "ggml-large", "", ""); !errors.Is(err, ErrUnknownModel) {
		t.Fatalf("%v", err)
	}
}

func TestWhisperRemovesWhatAKilledNodeLeft(t *testing.T) {
	tmp := t.TempDir()
	t.Setenv("TMPDIR", tmp) // Linux
	t.Setenv("TMP", tmp)    // Windows
	w, _, data := setup(t, func(_ context.Context, _ string, _ []string, dir string, _ []string, _ []byte) ([]byte, error) {
		return nil, os.WriteFile(filepath.Join(dir, "out.json"), []byte(`{"transcription":[]}`), 0o600)
	})
	write(t, filepath.Join(data, "voice-models", "stt", "ggml-base.bin"), []byte("x"))
	old := time.Now().Add(-time.Hour)
	for name, age := range map[string]time.Time{"topcoat-stt-1": old, "topcoat-stt-2": time.Now(), "someone-else": old} {
		write(t, filepath.Join(tmp, name, argsFile), []byte("--prompt\nattic\n"))
		if err := os.Chtimes(filepath.Join(tmp, name), age, age); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := w.Transcribe(context.Background(), SilentWAV(100), "", "", ""); err != nil {
		t.Fatal(err)
	}
	entries, _ := os.ReadDir(tmp)
	var left []string
	for _, e := range entries {
		left = append(left, e.Name())
	}
	if !slices.Equal(left, []string{"someone-else", "topcoat-stt-2"}) { // -2 may be a request going on
		t.Errorf("left %v", left)
	}
}

func TestWordsWithControlCharactersAreRefused(t *testing.T) {
	c := transcribeCap{FakeTranscriber{Text: "ok"}}
	var schema struct {
		Properties struct {
			Words struct {
				Not struct {
					Pattern string `json:"pattern"`
				} `json:"not"`
			} `json:"words"`
		} `json:"properties"`
	}
	if err := json.Unmarshal(c.InputSchema(), &schema); err != nil {
		t.Fatal(err)
	}
	refused := regexp.MustCompile(schema.Properties.Words.Not.Pattern) // what the hub checks
	for r := rune(0); r <= 0xff; r++ {
		words := "Plex" + string(r)
		in, _ := json.Marshal(map[string]string{"audio_base64": base64.StdEncoding.EncodeToString(SilentWAV(1)), "words": words})
		_, err := c.Invoke(context.Background(), in)
		if want := unicode.IsControl(r); (err != nil) != want || refused.MatchString(words) != want {
			t.Errorf("%U: node %v, schema %v, want refused %v", r, err, refused.MatchString(words), want)
		}
	}
	// a line break would end the argument and start another one
	if err := writeArgs(filepath.Join(t.TempDir(), argsFile), []string{"--prompt", "Plex\n-m"}); err == nil {
		t.Error("an argument with a line break was written")
	}
}

func TestPiperGetsTheTextAsOneLineAndNeedsTheVoiceConfig(t *testing.T) {
	var stdinSeen string
	_, p, data := setup(t, func(_ context.Context, _ string, args []string, _ string, env []string, stdin []byte) ([]byte, error) {
		stdinSeen = string(stdin)
		if !strings.HasSuffix(argAfter(args, "--espeak_data"), "espeak-ng-data") {
			return []byte("no espeak data"), errors.New("exit status 1")
		}
		return nil, os.WriteFile(argAfter(args, "--output_file"), SilentWAV(10), 0o600)
	})
	dir := filepath.Join(data, "voice-models", "tts")
	write(t, filepath.Join(dir, "de_DE-thorsten-medium.onnx"), []byte("x"))
	write(t, filepath.Join(dir, "de_DE-thorsten-medium.onnx.json"), []byte("{}"))
	write(t, filepath.Join(dir, "no-config.onnx"), []byte("x")) // unusable without its .onnx.json
	if got := p.Voices(); !slices.Equal(got, []string{"de_DE-thorsten-medium"}) {
		t.Fatalf("voices %v", got)
	}
	wav, err := p.Speak(context.Background(), "Guten Abend.\nWie geht es?", "")
	if err != nil {
		t.Fatal(err)
	}
	if !isWAV(wav) || stdinSeen != "Guten Abend. Wie geht es?\n" {
		t.Fatalf("stdin %q", stdinSeen)
	}
}

func invoke(t *testing.T, reg *capability.Registry, name string, in any) (map[string]any, error) {
	t.Helper()
	c, ok := reg.Get(name)
	if !ok {
		t.Fatalf("%s not registered", name)
	}
	raw, _ := json.Marshal(in)
	out, err := c.Invoke(context.Background(), raw)
	if err != nil {
		return nil, err
	}
	var m map[string]any
	_ = json.Unmarshal(out, &m)
	return m, nil
}

func TestTheCapabilitiesCheckTheirInput(t *testing.T) {
	reg := capability.NewRegistry()
	if err := Register(reg, FakeTranscriber{Text: "hallo", Language: "de"}, FakeSpeaker{}); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"voice.transcribe", "voice.speak"} {
		c, _ := reg.Get(name)
		if !capability.InfoOf(c).ReadOnly || !json.Valid(c.InputSchema()) {
			t.Errorf("%s: read-only with a valid schema", name)
		}
	}
	wav := base64.StdEncoding.EncodeToString(SilentWAV(1000))
	got, err := invoke(t, reg, "voice.transcribe", map[string]any{"audio_base64": wav, "language": "de"})
	if err != nil || got["text"] != "hallo" || got["language"] != "de" {
		t.Fatalf("%v %v", got, err)
	}
	if _, err := invoke(t, reg, "voice.transcribe", map[string]any{"audio_base64": base64.StdEncoding.EncodeToString([]byte("ID3 an mp3"))}); !errors.Is(err, ErrBadAudio) {
		t.Fatalf("only WAV: %v", err)
	}
	big := base64.StdEncoding.EncodeToString(SilentWAV(MaxAudioBytes))
	if _, err := invoke(t, reg, "voice.transcribe", map[string]any{"audio_base64": big}); !errors.Is(err, ErrTooLong) {
		t.Fatalf("too long: %v", err)
	}
	if _, err := invoke(t, reg, "voice.transcribe", map[string]any{"audio_base64": wav, "model": "../etc/passwd"}); !errors.Is(err, ErrUnknownModel) {
		t.Fatalf("a path is no model name: %v", err)
	}
	if _, err := invoke(t, reg, "voice.transcribe", map[string]any{"audio_base64": wav, "shell": "x"}); err == nil {
		t.Fatal("unknown input field accepted")
	}

	got, err = invoke(t, reg, "voice.speak", map[string]any{"text": "Guten Abend"})
	if err != nil || got["format"] != "wav" {
		t.Fatalf("%v %v", got, err)
	}
	audio, _ := base64.StdEncoding.DecodeString(got["audio_base64"].(string))
	if !isWAV(audio) {
		t.Fatal("speak returns a WAV")
	}
	if _, err := invoke(t, reg, "voice.speak", map[string]any{"text": strings.Repeat("ä", MaxTextRunes+1)}); !errors.Is(err, ErrTooLong) {
		t.Fatalf("too long: %v", err)
	}
	if _, err := invoke(t, reg, "voice.speak", map[string]any{"text": "x", "voice": "other"}); !errors.Is(err, ErrUnknownModel) {
		t.Fatalf("unknown voice: %v", err)
	}
}

func TestTheCapabilitiesRunOnlyWhatIsInstalledAndNeverDownload(t *testing.T) {
	data := t.TempDir()
	w, p := NewInstallers(data) // nothing installed, and no download would work here
	ran := false
	o := Options{DataDir: data, Whisper: w, Piper: p, Exec: func(context.Context, string, []string, string, []string, []byte) ([]byte, error) {
		ran = true
		return nil, nil
	}}
	write(t, filepath.Join(data, "voice-models", "stt", "ggml-base.bin"), []byte("x"))
	write(t, filepath.Join(data, "voice-models", "tts", "de.onnx"), []byte("x"))
	write(t, filepath.Join(data, "voice-models", "tts", "de.onnx.json"), []byte("{}"))
	if _, err := NewWhisper(o).Transcribe(context.Background(), SilentWAV(100), "", "", ""); !errors.Is(err, ErrNotInstalled) {
		t.Fatalf("transcribe: %v", err)
	}
	if _, err := NewPiper(o).Speak(context.Background(), "Hallo", ""); !errors.Is(err, ErrNotInstalled) {
		t.Fatalf("speak: %v", err)
	}
	if ran {
		t.Fatal("nothing runs without an installed build")
	}
	entries, _ := os.ReadDir(filepath.Join(data, "runtime-voice", "whisper"))
	for _, e := range entries {
		if e.IsDir() {
			t.Fatalf("a read-only call installed something: %s", e.Name())
		}
	}
}

// sizedSpeaker answers every text with a WAV of exactly n bytes.
type sizedSpeaker struct{ n int }

func (sizedSpeaker) Voices() []string { return []string{"sized"} }
func (s sizedSpeaker) Speak(context.Context, string, string) ([]byte, error) {
	return SilentWAV((s.n - 44) / 2), nil
}

// The longest speech voice.speak accepts fits into its own output limit, and that limit stays
// under the node's ceiling for any capability (#214).
func TestTheLongestSpeechFitsTheOutputLimitOfVoiceSpeak(t *testing.T) {
	reg := capability.NewRegistry()
	if err := Register(reg, nil, sizedSpeaker{n: MaxSpeechBytes}); err != nil {
		t.Fatal(err)
	}
	c, _ := reg.Get("voice.speak")
	limit := capability.InfoOf(c).MaxOutputBytes
	if limit <= 0 || limit > capability.MaxOutputCeiling {
		t.Fatalf("limit %d, ceiling %d", limit, capability.MaxOutputCeiling)
	}
	out, err := c.Invoke(context.Background(), json.RawMessage(`{"text":"Guten Abend"}`))
	if err != nil {
		t.Fatal(err)
	}
	if len(out) < 3_700_000 || len(out) > limit {
		t.Fatalf("answer of %d bytes, limit %d", len(out), limit)
	}
}

func TestWhisperUsesMoreThreadsOnBiggerMachinesButLeavesSome(t *testing.T) {
	for cpus, want := range map[int]int{1: 4, 4: 4, 6: 4, 8: 6, 10: 8, 12: 8, 32: 8} {
		if got := WhisperThreads(cpus); got != want {
			t.Errorf("WhisperThreads(%d) = %d, want %d", cpus, got, want)
		}
	}
}

func TestWhisperFitsItsWindowToShortRecordingsAndDecodesGreedily(t *testing.T) {
	// SilentWAV is 16 kHz: 32000 bytes per second, 50 encoder positions per second
	for samples, want := range map[int]int{
		16000 * 2:  384, // 2 s: 100 positions + 256 = 356, rounded up to 384
		16000 * 5:  512, // 5 s: 250 + 256 = 506 -> 512
		16000 * 25: 0,   // 25 s: 1250 + 256 is no smaller than the full window
		0:          0,   // a header without samples: the full window
	} {
		if got := audioContext(SilentWAV(samples)); got != want {
			t.Errorf("%d samples: -ac %d, want %d", samples, got, want)
		}
	}
	if audioContext([]byte("not a wav")) != 0 {
		t.Error("a file that is no WAV keeps the full window")
	}
	var seen []string
	w, _, data := setup(t, func(_ context.Context, _ string, args []string, dir string, _ []string, _ []byte) ([]byte, error) {
		seen = whisperArgs(t, args, dir)
		return nil, os.WriteFile(filepath.Join(dir, argAfter(seen, "-of")+".json"), []byte(`{"transcription":[]}`), 0o600)
	})
	write(t, filepath.Join(data, "voice-models", "stt", "ggml-base.bin"), []byte("x"))
	if _, err := w.Transcribe(context.Background(), SilentWAV(16000*2), "", "de", ""); err != nil {
		t.Fatal(err)
	}
	if slices.Contains(seen, "--prompt") {
		t.Fatalf("no word list, no prompt: %v", seen)
	}
	if argAfter(seen, "-ac") != "384" || argAfter(seen, "-bs") != "1" || argAfter(seen, "-t") != "4" {
		t.Fatalf("args %v", seen)
	}
}
