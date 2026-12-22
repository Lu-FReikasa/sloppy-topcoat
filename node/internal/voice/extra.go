package voice

import (
	"context"
	"crypto/sha256"
	"embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"sync"
	"time"

	"topcoat/node/internal/hf"
	"topcoat/node/internal/llamacpp"
)

// Extra voices (D127): speech engines next to Piper that exist only as Python packages (Pokka,
// Kartoffel TinyVoca). Each one named in config.tools.voice.extra_voices gets a private Python
// environment below <data dir>/runtime-voice/extra, set up by a pinned uv from a lock file with
// hashes, and its model files at one Hugging Face commit, checked by SHA-256. It runs as a resident
// process on stdin and stdout (extra_worker.go): no port.

//go:embed uv.json
var uvJSON []byte

//go:embed extra
var extraFS embed.FS

var uvTag = regexp.MustCompile(`^[0-9]+\.[0-9]+\.[0-9]+$`)

// UvPins is the uv manifest compiled into this binary.
func UvPins() llamacpp.Manifest { return mustParse(uvJSON, uvTag) }

type extraFile struct {
	Path   string `json:"path"`
	Size   int64  `json:"size"`
	SHA256 string `json:"sha256"`
}

type extraVoice struct {
	Name     string  `json:"name"`
	Speaker  string  `json:"speaker"`
	Language string  `json:"language"`
	Speed    float64 `json:"speed"`
}

type extraEngine struct {
	Repo     string       `json:"repo"`
	Revision string       `json:"revision"`
	Voices   []extraVoice `json:"voices"`
	Files    []extraFile  `json:"files"`
}

type extraPins struct {
	Python  string                 `json:"python"`
	Engines map[string]extraEngine `json:"engines"`
}

func readExtraPins() extraPins {
	var p extraPins
	if err := json.Unmarshal(extraAsset("pins.json"), &p); err != nil {
		panic("voice: embedded extra voices: " + err.Error())
	}
	return p
}

func extraAsset(name string) []byte {
	b, err := extraFS.ReadFile("extra/" + name)
	if err != nil {
		panic("voice: embedded extra voices: " + err.Error())
	}
	return b
}

// ErrUnknownEngine is returned for an engine this node version does not have.
var ErrUnknownEngine = errors.New("unknown voice engine")

// Extra is one extra engine: a Speaker once it is installed.
type Extra struct {
	Engine  string
	DataDir string
	// Threads the engine computes with; IdleAfter stops its process after that long without a text.
	Threads   int
	IdleAfter time.Duration
	Exec      Exec
	Uv        *llamacpp.Installer
	// HTTP and BaseURL fetch the model files (tests).
	HTTP    *http.Client
	BaseURL string

	python string
	pins   extraEngine
	proc   extraProcess

	gone context.Context // done once Close was called: ends a running installation
	quit context.CancelFunc

	hook    sync.Mutex // guards changed
	changed func()
}

// extraIdle is how long an engine stays loaded: loading takes seconds, so a talk keeps it.
const extraIdle = 10 * time.Minute

// NewExtra returns the engine of that name.
func NewExtra(engine, dataDir string) (*Extra, error) {
	pins := readExtraPins()
	e, ok := pins.Engines[engine]
	if !ok {
		return nil, fmt.Errorf("%w: %q", ErrUnknownEngine, engine)
	}
	uv := llamacpp.NewInstaller(filepath.Join(dataDir, "runtime-voice", "uv"))
	uv.Manifest, uv.Executables = UvPins(), []string{"uv"}
	x := &Extra{Engine: engine, DataDir: dataDir, Threads: extraThreads(runtime.NumCPU()), IdleAfter: extraIdle,
		Exec: RealExec, Uv: uv, HTTP: http.DefaultClient, BaseURL: hf.DefaultBaseURL, python: pins.Python, pins: e}
	x.gone, x.quit = context.WithCancel(context.Background())
	x.proc.start = x.launch
	return x, nil
}

// extraThreads leaves room for whisper and the node: half of the logical CPUs, 2 to 6.
func extraThreads(cpus int) int { return min(max(cpus/2, 2), 6) }

func (x *Extra) root() string { return filepath.Join(x.DataDir, "runtime-voice", "extra") }

// envDir carries a hash of everything that defines the environment, so a node with new pins sets
// up a new one.
func (x *Extra) envDir() string {
	h := sha256.New()
	for _, b := range [][]byte{uvJSON, []byte(x.python), extraAsset(x.Engine + ".txt"), extraAsset("worker.py")} {
		_, _ = h.Write(b)
	}
	return filepath.Join(x.root(), x.Engine+"-"+hex.EncodeToString(h.Sum(nil))[:12])
}

func (x *Extra) modelDir() string {
	return filepath.Join(x.DataDir, "voice-models", "extra", x.Engine+"-"+x.pins.Revision[:12])
}

func (x *Extra) pythonBin() string {
	if runtime.GOOS == "windows" {
		return filepath.Join(x.envDir(), "venv", "Scripts", "python.exe")
	}
	return filepath.Join(x.envDir(), "venv", "bin", "python")
}

func marked(dir string) bool {
	_, err := os.Stat(filepath.Join(dir, extraMarker))
	return err == nil
}

// extraMarker is written last: a folder without it is unfinished.
const extraMarker = "topcoat-complete"

// Installed reports whether the environment and the model are complete.
func (x *Extra) Installed() bool { return marked(x.envDir()) && marked(x.modelDir()) }

// Voices implements Speaker: none until the engine is installed.
func (x *Extra) Voices() []string {
	if !x.Installed() {
		return nil
	}
	out := make([]string, 0, len(x.pins.Voices))
	for _, v := range x.pins.Voices {
		out = append(out, v.Name)
	}
	return out
}

// installing lets one installation run at a time: a new tools config makes a new Extra for the same
// folders while the old one may still be filling them.
var installing sync.Mutex

// Install sets up the environment and fetches the model. The node calls it when the engine is
// switched on in config.tools.voice.extra_voices, never a read-only capability.
func (x *Extra) Install(ctx context.Context) error {
	if !x.Installed() {
		defer x.installed() // new voices, or none: either way the hub learns what is there now
	}
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	defer context.AfterFunc(x.gone, cancel)()
	installing.Lock()
	defer installing.Unlock()
	if err := ctx.Err(); err != nil {
		return err
	}
	if !marked(x.modelDir()) {
		if err := x.fetchModel(ctx); err != nil {
			return fmt.Errorf("model of %s: %w", x.Engine, err)
		}
	}
	if !marked(x.envDir()) {
		if err := x.setUp(ctx); err != nil {
			return fmt.Errorf("python packages of %s: %w", x.Engine, err)
		}
	}
	x.dropOld()
	return nil
}

// SetChanged names what to call when the engine's voices changed (the agent sends its inventory).
func (x *Extra) SetChanged(changed func()) {
	x.hook.Lock()
	defer x.hook.Unlock()
	x.changed = changed
}

func (x *Extra) installed() {
	x.hook.Lock()
	changed := x.changed
	x.hook.Unlock()
	if changed != nil {
		changed()
	}
}

// setUp makes the Python environment with uv: its own Python, only wheels, only the locked hashes.
func (x *Extra) setUp(ctx context.Context) error {
	uv, err := x.Uv.Ensure(ctx, x.Uv.Manifest.Default, llamacpp.BackendCPU, nil)
	if err != nil {
		return err
	}
	dir := x.envDir()
	if err := os.RemoveAll(dir); err != nil {
		return err
	}
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return err
	}
	lock := filepath.Join(dir, "requirements.txt")
	if err := os.WriteFile(lock, extraAsset(x.Engine+".txt"), 0o600); err != nil {
		return err
	}
	if err := os.WriteFile(filepath.Join(dir, "worker.py"), extraAsset("worker.py"), 0o600); err != nil {
		return err
	}
	cache := filepath.Join(dir, "cache")
	defer os.RemoveAll(cache) //nolint:errcheck // best effort cleanup
	env := []string{"UV_CACHE_DIR=" + cache, "UV_PYTHON_INSTALL_DIR=" + filepath.Join(x.root(), "python"),
		"UV_PYTHON_BIN_DIR=" + filepath.Join(dir, "bin"), "UV_NO_CONFIG=1", "UV_LINK_MODE=copy", "UV_NO_PROGRESS=1"}
	for _, args := range [][]string{
		{"venv", "--managed-python", "--python", x.python, filepath.Join(dir, "venv")},
		// torch comes from PyTorch's own CPU index; the other packages from PyPI
		{"pip", "install", "--python", x.pythonBin(), "--require-hashes", "--only-binary", ":all:",
			"--torch-backend", "cpu", "-r", lock},
	} {
		if stderr, err := x.Exec(ctx, uv.Server, args, dir, env, nil); err != nil {
			return fmt.Errorf("uv %s: %w: %s", args[0], err, lastLine(stderr))
		}
	}
	return os.WriteFile(filepath.Join(dir, extraMarker), nil, 0o600)
}

// fetchModel gets every pinned file; complete ones of an interrupted run are kept.
func (x *Extra) fetchModel(ctx context.Context) error {
	dir := x.modelDir()
	for _, f := range x.pins.Files {
		dest := filepath.Join(dir, filepath.FromSlash(f.Path))
		if st, err := os.Stat(dest); err == nil && st.Size() == f.Size {
			continue // only renamed into place after its hash was checked
		}
		if err := os.MkdirAll(filepath.Dir(dest), 0o750); err != nil {
			return err
		}
		if err := x.fetchFile(ctx, f, dest); err != nil {
			return fmt.Errorf("%s: %w", f.Path, err)
		}
	}
	return os.WriteFile(filepath.Join(dir, extraMarker), nil, 0o600)
}

func (x *Extra) fetchFile(ctx context.Context, f extraFile, dest string) error {
	url := fmt.Sprintf("%s/%s/resolve/%s/%s", x.BaseURL, x.pins.Repo, x.pins.Revision, f.Path)
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return err
	}
	req.Header.Set("User-Agent", "topcoat-node")
	resp, err := x.HTTP.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close() //nolint:errcheck // read only
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	part := dest + ".part"
	out, err := os.OpenFile(part, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	defer os.Remove(part) //nolint:errcheck // gone after the rename; best effort otherwise
	h := sha256.New()
	_, err = io.Copy(io.MultiWriter(out, h), io.LimitReader(resp.Body, f.Size+1))
	if cerr := out.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		return err
	}
	if got := hex.EncodeToString(h.Sum(nil)); got != f.SHA256 {
		return fmt.Errorf("%w: got %s, expected %s", hf.ErrChecksum, got, f.SHA256)
	}
	return os.Rename(part, dest)
}

// dropOld removes the environments and models of earlier pins of this engine.
func (x *Extra) dropOld() {
	for _, keep := range []string{x.envDir(), x.modelDir()} {
		entries, err := os.ReadDir(filepath.Dir(keep))
		if err != nil {
			continue
		}
		for _, e := range entries {
			if strings.HasPrefix(e.Name(), x.Engine+"-") && e.Name() != filepath.Base(keep) {
				_ = os.RemoveAll(filepath.Join(filepath.Dir(keep), e.Name()))
			}
		}
	}
}

// Speak implements Speaker.
func (x *Extra) Speak(ctx context.Context, text, voice string) ([]byte, error) {
	at := slices.IndexFunc(x.pins.Voices, func(v extraVoice) bool { return v.Name == voice })
	if at < 0 {
		return nil, fmt.Errorf("%w: voice %q", ErrUnknownModel, voice)
	}
	if !x.Installed() {
		return nil, fmt.Errorf("%w: %s", ErrNotInstalled, x.Engine)
	}
	v := x.pins.Voices[at]
	return x.proc.speak(ctx, x.IdleAfter, extraAsk{Text: strings.Join(strings.Fields(text), " "),
		Speaker: v.Speaker, Language: v.Language, Speed: v.Speed})
}

// Close stops the engine's process and an installation that still runs.
func (x *Extra) Close() {
	x.quit()
	x.proc.close()
}

// Speakers offers the voices of several engines as one Speaker. The first engine's first voice is
// the node's default, so Piper stays it; Installed is the first engine's too.
type Speakers []Speaker

// Voices implements Speaker; a name two engines have counts for the first.
func (s Speakers) Voices() []string {
	var out []string
	for _, sp := range s {
		for _, v := range sp.Voices() {
			if !slices.Contains(out, v) {
				out = append(out, v)
			}
		}
	}
	return out
}

// Speak implements Speaker.
func (s Speakers) Speak(ctx context.Context, text, voice string) ([]byte, error) {
	name, err := pick(s.Voices(), voice, "voice")
	if err != nil {
		return nil, err
	}
	for _, sp := range s {
		if slices.Contains(sp.Voices(), name) {
			return sp.Speak(ctx, text, name)
		}
	}
	return nil, fmt.Errorf("%w: voice %q", ErrUnknownModel, name)
}

// Installed reports whether the first engine's build is there (the inventory's voice section).
func (s Speakers) Installed() bool {
	if len(s) == 0 {
		return false
	}
	r, ok := s[0].(interface{ Installed() bool })
	return ok && r.Installed()
}

// SetChanged passes the hook on to the engines whose voices can change while the node runs.
func (s Speakers) SetChanged(changed func()) {
	for _, sp := range s {
		if c, ok := sp.(interface{ SetChanged(func()) }); ok {
			c.SetChanged(changed)
		}
	}
}

// Close stops the engines that keep a process.
func (s Speakers) Close() {
	for _, sp := range s {
		if c, ok := sp.(interface{ Close() }); ok {
			c.Close()
		}
	}
}
