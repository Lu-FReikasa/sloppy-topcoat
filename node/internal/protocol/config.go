package protocol

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net"
	"net/url"
	"path"
	"reflect"
	"regexp"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Runner types.
const (
	RunnerLlamaServer = "llamaserver"
	RunnerFake        = "fake"
	// RunnerNone is a node without models (role tools): nothing to download, nothing to load.
	RunnerNone = "none"
)

// DefaultHeartbeatIntervalSeconds is used when the config does not set one.
const DefaultHeartbeatIntervalSeconds = 10

// RunnerConfig selects and configures the model runner.
type RunnerConfig struct {
	Type      string   `json:"type"`
	ModelDirs []string `json:"model_dirs,omitempty"`
	// Backend is auto (default), cuda, vulkan or cpu.
	Backend string `json:"backend,omitempty"`
	// LlamaCppRelease pins the llama.cpp release (empty = the node's default pin).
	LlamaCppRelease string `json:"llamacpp_release,omitempty"`
	// Threads is the default CPU thread count (0 = runner default).
	Threads int `json:"threads,omitempty"`
	// Part is the socket of the model-runner part (unix:///path, D132 amendment, #845): llama-server
	// runs there, not in the node's own container. Empty = local processes.
	Part string `json:"part,omitempty"`
	// DefaultContextLength is -c for loads that do not ask for a context (0 = runner
	// default, 8192). ModelContextLengths overrides it per model name.
	DefaultContextLength int `json:"default_context_length,omitempty"`
	// MaxContextLength is the upper bound of a fill load's context per slot (models.load fill,
	// D135); 0 = the model's trained length. It no longer switches growth on: a load without
	// fill gets the context it asks for, the smallest the work needs.
	MaxContextLength    int            `json:"max_context_length,omitempty"`
	ModelContextLengths map[string]int `json:"model_context_lengths,omitempty"`
	// NParallel is the number of llama-server slots (-np) a model serves at the same time (0 =
	// runner default, 1); ModelNParallel overrides it per model name. The context length of a
	// load is the context of ONE slot: the server is started with -c = context x slots, so a
	// request never shares its window with another one. More slots cost KV memory (x slots) and
	// let long generations run side by side; 1-2 suit background and agent use.
	NParallel      int            `json:"n_parallel,omitempty"`
	ModelNParallel map[string]int `json:"model_n_parallel,omitempty"`
	// Jinja is whether llama-server uses the model's own chat template engine (--jinja, the
	// prerequisite of native tool calls: OpenAI-compatible tools / tool_calls); nil = yes.
	// ModelJinja overrides it per model name (false = --no-jinja, e.g. for a model whose template
	// the engine cannot read).
	Jinja      *bool           `json:"jinja,omitempty"`
	ModelJinja map[string]bool `json:"model_jinja,omitempty"`
	// Projectors names the vision projector (mmproj) of a model: a file name in the model's own
	// directory, or "none" for no projector. It wins over the runner's own matching (D125).
	Projectors map[string]string `json:"projectors,omitempty"`
	// ModelBackends sets backend and GPU offload per model (E2-05, D27): a 7B on Vulkan and a
	// 30B on the CPU side by side. Absent = the node's backend and llama.cpp's own fit.
	ModelBackends map[string]ModelBackend `json:"model_backends,omitempty"`
	// MemoryGuard checks free RAM before a load (E2-05, D27); nil = refuse with 1024 MB reserve.
	MemoryGuard *MemoryGuard `json:"memory_guard,omitempty"`
	// FitMarginMB is the device memory a load leaves free when llama.cpp fits the layers to the
	// card (--fit-target, #673): small on a node that runs only Topcoat, larger on a desktop PC.
	// 0 = automatic (llama.cpp's 1024 MB, a larger margin on an iGPU).
	FitMarginMB int64 `json:"fit_margin_mb,omitempty"`
}

// ModelBackend is the per-model backend override (config.runner.model_backends).
type ModelBackend struct {
	// Backend is cuda, vulkan or cpu; empty = the node's backend.
	Backend string `json:"backend,omitempty"`
	// GPULayers is the exact number of layers on the GPU (0 = none); nil = llama.cpp fits
	// as many as the device memory holds (--fit).
	GPULayers *int `json:"gpu_layers,omitempty"`
	// NoHost passes llama-server --no-host: no pinned host buffers of the GPU backend. An
	// experiment for a partial offload on an iGPU; UNVERIFIED on real hardware.
	NoHost bool `json:"no_host,omitempty"`
	// NCPUMoe keeps the expert weights of the first N layers of a Mixture-of-Experts model in
	// the system RAM (llama-server --n-cpu-moe) while the rest sits on the GPU. For a discrete
	// GPU with less VRAM than the model needs; nil = off. Without GPULayers every other layer
	// goes to the GPU (-ngl all, no fit). UNVERIFIED on real hardware.
	NCPUMoe *int `json:"n_cpu_moe,omitempty"`
	// KVCacheType is the type of the KV cache, keys and values alike (llama-server
	// --cache-type-k/--cache-type-v): f16, q8_0 or q4_0. q8_0 halves the cache against f16, which
	// buys a longer context next to the person's own programs. "" = llama.cpp's default (f16).
	// UNVERIFIED on real hardware.
	KVCacheType string `json:"kv_cache_type,omitempty"`
	// CPUTensors keeps the weight tensors whose names match these patterns in the system RAM
	// (llama-server and llama-bench --override-tensor <pattern>=CPU), e.g. the large token
	// embedding table of an Engram model (Qwen4: per_layer_token_embd) that would not fit the GPU.
	// Each pattern is a llama.cpp tensor name regex of letters, digits and . _ * | ( ) [ ] + ? \ -.
	CPUTensors []string `json:"cpu_tensors,omitempty"`
	// LazyMode passes llama-server --lazy-mode on: tensors kept in RAM are read from the file
	// on first use instead of at load (an Engram table is looked up sparsely). UNVERIFIED beyond
	// the Qwen4 hand test with llama.cpp b13132.
	LazyMode bool `json:"lazy_mode,omitempty"`
	// MoECacheMiB caches the most used MoE experts of a model whose experts sit in RAM on the
	// GPU (llama-server --moe-cache-mib N); 0 = off. Worked with CUDA in the Qwen4 hand test;
	// Vulkan refuses a cache buffer above its 2 GiB buffer limit.
	MoECacheMiB int `json:"moe_cache_mib,omitempty"`
}

// MaxCPUTensors is the most cpu_tensors patterns a model may have.
const MaxCPUTensors = 8

// cpuTensorRe is an allowed cpu_tensors pattern: a regex over tensor names, nothing that could
// end the argument (=, comma, space) or reach outside it.
var cpuTensorRe = regexp.MustCompile(`^[A-Za-z0-9._*|()\[\]+?\\-]{1,128}$`)

// KV cache types (config.runner.model_backends.<model>.kv_cache_type).
const (
	KVCacheF16 = "f16"
	KVCacheQ8  = "q8_0"
	KVCacheQ4  = "q4_0"
)

// Memory guard modes (config.runner.memory_guard.mode).
const (
	GuardRefuse = "refuse"
	GuardWarn   = "warn"
	GuardOff    = "off"
)

// AutoGuardReserve is what memory_guard.reserve_mb means when unset or 0: the node keeps
// max(4096 MB, 12 % of the RAM) free after a load (see memfit.AutoReserveMB); 1 GB was too little
// for a 32 GB laptop that also runs its owner's programs.
const AutoGuardReserve = 0

// MemoryGuard mirrors config.runner.memory_guard.
type MemoryGuard struct {
	// Mode is refuse (default), warn (load anyway, report the shortfall) or off.
	Mode      string `json:"mode,omitempty"`
	ReserveMB *int64 `json:"reserve_mb,omitempty"`
}

// EffectiveGuard returns the mode and the reserve with their defaults.
func (r RunnerConfig) EffectiveGuard() (mode string, reserveMB int64) {
	mode, reserveMB = GuardRefuse, AutoGuardReserve
	if g := r.MemoryGuard; g != nil {
		if g.Mode != "" {
			mode = g.Mode
		}
		if g.ReserveMB != nil {
			reserveMB = *g.ReserveMB
		}
	}
	return mode, reserveMB
}

// Context length limits for config.runner (a sanity range, not what a model supports).
const (
	MinContextLength = 256
	MaxContextLength = 1 << 20
)

// ContextFor returns the context length a load of model without an explicit one uses:
// the resident entry, else the per-model setting, else the node default; 0 means "runner
// default".
func (c *NodeConfig) ContextFor(model string) int {
	if r, ok := c.Resident(model); ok && r.ContextLength > 0 {
		return r.ContextLength
	}
	if n := c.Runner.ModelContextLengths[model]; n > 0 {
		return n
	}
	return c.Runner.DefaultContextLength
}

// absolutePath: /unix/path or C:\windows\path (the node validates configs of either OS).
func absolutePath(f string) bool {
	return strings.HasPrefix(f, "/") || (len(f) > 2 && f[1] == ':' && (f[2] == '\\' || f[2] == '/'))
}

// desktopDenyRe is one program file name of tools.desktop_deny: no path, ends in .exe.
var desktopDenyRe = regexp.MustCompile(`^(?i)[A-Za-z0-9 ._()+\-]{1,96}\.exe$`)

// ValidScanRoot says whether r may be a tools.scan_roots entry: like a read root, but a whole
// drive or the file system root is allowed, because only names and sizes are read there (D161).
func ValidScanRoot(r string) error {
	if r == "/" || len(r) == 3 && r[1] == ':' && (r[2] == '\\' || r[2] == '/') && isDriveLetter(r[0]) {
		return nil
	}
	return ValidReadRoot(r)
}

func isDriveLetter(c byte) bool { return c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' }

// ValidReadRoot says whether r may be a tools.read_roots entry: an absolute path of either OS that
// is not a filesystem root, not a UNC path and not a device path (\\?\, \\.\), without NUL or
// ".." segments. The node checks it again, on the resolved path, at every call.
func ValidReadRoot(r string) error {
	if !absolutePath(r) {
		return fmt.Errorf("%q is not an absolute path", r)
	}
	if len(r) > 512 || strings.ContainsRune(r, 0) {
		return fmt.Errorf("a root is too long or holds a NUL")
	}
	if strings.HasPrefix(r, "//") || strings.HasPrefix(r, `\\`) || strings.HasPrefix(r, `/\`) || strings.HasPrefix(r, `\/`) {
		return fmt.Errorf("%q is a UNC or device path", r)
	}
	body := r
	if len(r) > 2 && r[1] == ':' {
		body = r[2:]
	}
	segments := 0
	for _, seg := range strings.FieldsFunc(body, func(c rune) bool { return c == '/' || c == '\\' }) {
		if seg == ".." || seg == "." {
			return fmt.Errorf("%q must not hold . or .. segments", r)
		}
		segments++
	}
	if segments == 0 {
		return fmt.Errorf("%q is a filesystem root; name a folder", r)
	}
	if len(r) > 2 && r[1] == ':' && strings.ContainsAny(body, ":") {
		return fmt.Errorf("%q holds a stream or drive marker", r)
	}
	return nil
}

// Limits of a one-off folder release (D137).
const (
	MaxReleaseSeconds = 2 * 60 * 60
	MaxReleaseReads   = 200
	MaxReleaseBytes   = 20 << 20
	MaxTempReadRoots  = 20
)

// TempReadRoot is one folder release of D137, created only by the person's click on the hub.
type TempReadRoot struct {
	// ID names the release; capability.invoke carries it with the task it was made for.
	ID string `json:"id"`
	// Path is the released folder, resolved on the hub's card (no variable, no short name).
	Path string `json:"path"`
	// Account is the Windows account (SID) of a folder inside a user profile; those are read by
	// the desktop helper (D137 step 4). Empty for a folder outside the profiles.
	Account string `json:"account,omitempty"`
	// Task is the agent task the release was made for; another task cannot read under it.
	Task string `json:"task"`
	// ExpiresAt is the hub's expiry; the node also ends it MaxReleaseSeconds after it saw it.
	ExpiresAt time.Time `json:"expires_at"`
	// MaxReads and MaxBytes are the caps the card showed, counted on the node.
	MaxReads int   `json:"max_reads"`
	MaxBytes int64 `json:"max_bytes"`
}

var (
	releaseDenyRe = regexp.MustCompile(`^[^/\\:\x00-\x1f]{1,96}$`)
	sidRe         = regexp.MustCompile(`^S-1-[0-9]+(-[0-9]+){1,14}$`)
)

func validTempReadRoot(r TempReadRoot) error {
	if !IsUUID(r.ID) || !IsUUID(r.Task) {
		return fmt.Errorf("id and task must be UUIDs")
	}
	if err := ValidReadRoot(r.Path); err != nil {
		return err
	}
	if r.Account != "" && !sidRe.MatchString(r.Account) {
		return fmt.Errorf("account must be a Windows SID")
	}
	if r.ExpiresAt.IsZero() {
		return fmt.Errorf("expires_at is required")
	}
	if r.MaxReads < 1 || r.MaxReads > MaxReleaseReads || r.MaxBytes < 1 || r.MaxBytes > MaxReleaseBytes {
		return fmt.Errorf("max_reads must be 1..%d and max_bytes 1..%d", MaxReleaseReads, MaxReleaseBytes)
	}
	return nil
}

// JinjaFor reports whether a load of model runs llama-server with --jinja: the per-model setting,
// else the node default, else yes.
func (c *NodeConfig) JinjaFor(model string) bool {
	if v, ok := c.Runner.ModelJinja[model]; ok {
		return v
	}
	if c.Runner.Jinja != nil {
		return *c.Runner.Jinja
	}
	return true
}

// MaxParallel is the highest number of slots (config.runner.n_parallel) the node accepts.
const MaxParallel = 16

// ParallelFor returns the number of slots a load of model uses: the per-model setting, else the
// node default; 0 means "runner default" (1).
func (c *NodeConfig) ParallelFor(model string) int {
	if n := c.Runner.ModelNParallel[model]; n > 0 {
		return n
	}
	return c.Runner.NParallel
}

// Backends (config.runner.backend).
const (
	BackendAuto   = "auto"
	BackendCUDA   = "cuda"
	BackendVulkan = "vulkan"
	BackendCPU    = "cpu"
)

// Equal reports whether two runner configs are the same.
func (r RunnerConfig) Equal(o RunnerConfig) bool {
	if r.Type != o.Type || r.Backend != o.Backend || r.LlamaCppRelease != o.LlamaCppRelease || r.Part != o.Part ||
		r.Threads != o.Threads || r.FitMarginMB != o.FitMarginMB || r.MaxContextLength != o.MaxContextLength || len(r.ModelDirs) != len(o.ModelDirs) {
		return false
	}
	for i := range r.ModelDirs {
		if r.ModelDirs[i] != o.ModelDirs[i] {
			return false
		}
	}
	return r.guardKey() == o.guardKey() && backendsKey(r.ModelBackends) == backendsKey(o.ModelBackends)
}

func (r RunnerConfig) guardKey() string {
	m, res := r.EffectiveGuard()
	return fmt.Sprintf("%s/%d", m, res)
}

func backendsKey(m map[string]ModelBackend) string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	var b strings.Builder
	for _, k := range keys {
		layers := "auto"
		if l := m[k].GPULayers; l != nil {
			layers = strconv.Itoa(*l)
		}
		moe := "off"
		if n := m[k].NCPUMoe; n != nil {
			moe = strconv.Itoa(*n)
		}
		fmt.Fprintf(&b, "%s=%s/%s/%t/%s/%s/%s/%t/%d;", k, m[k].Backend, layers, m[k].NoHost, moe, m[k].KVCacheType,
			strings.Join(m[k].CPUTensors, ","), m[k].LazyMode, m[k].MoECacheMiB)
	}
	return b.String()
}

// WatcherRule matches a process by executable name or by a folder prefix of
// the executable path (both case-insensitive).
type WatcherRule struct {
	Process    string `json:"process,omitempty"`
	PathPrefix string `json:"path_prefix,omitempty"`
}

// DefaultCooldownSeconds is how long the node stays busy_gaming after the last
// watched process ended when the config does not say otherwise.
const DefaultCooldownSeconds = 60

// WatcherConfig configures the game / GPU-heavy process watcher.
type WatcherConfig struct {
	GraceSeconds int `json:"grace_seconds,omitempty"`
	// CooldownSeconds nil means DefaultCooldownSeconds.
	CooldownSeconds *int          `json:"cooldown_seconds,omitempty"`
	Rules           []WatcherRule `json:"rules"`
}

// Cooldown returns the effective cooldown.
func (w WatcherConfig) Cooldown() int {
	if w.CooldownSeconds == nil {
		return DefaultCooldownSeconds
	}
	return *w.CooldownSeconds
}

// NodeConfig is the desired node configuration sent by the hub (node_config.schema.json).
type NodeConfig struct {
	Roles                    []string     `json:"roles"`
	Runner                   RunnerConfig `json:"runner"`
	AllowedActions           []string     `json:"allowed_actions"`
	HeartbeatIntervalSeconds int          `json:"heartbeat_interval_seconds"`
	IdleTTLSeconds           int          `json:"idle_ttl_seconds"`
	// FillIdleTTLSeconds is the shorter idle TTL of fill loads (D135); nil = the default, 0 = no
	// shorter TTL (fill loads use idle_ttl_seconds like every load).
	FillIdleTTLSeconds *int          `json:"fill_idle_ttl_seconds,omitempty"`
	Watcher            WatcherConfig `json:"watcher"`
	Capabilities       []string      `json:"capabilities"`
	// Residents are kept loaded whenever possible (E1-06).
	Residents []Resident `json:"residents,omitempty"`
	// Pressure configures yielding memory to other programs (E1-06); nil = off.
	Pressure *PressureConfig `json:"pressure,omitempty"`
	// Yield configures stepping back for the person using the machine (E2-05 B, D24).
	Yield *YieldConfig `json:"yield,omitempty"`
	// Power is the node's energy profile (E2-05 E).
	Power *PowerConfig `json:"power,omitempty"`
	// Tools configures the read-only capabilities of a tool node (E2-04); nil = defaults.
	Tools *ToolsConfig `json:"tools,omitempty"`
	// Update selects the update channel (E2-06, D50); nil = stable.
	Update *UpdateConfig `json:"update,omitempty"`
	// Transfer configures the direct model transfer between nodes (E2-07, D51); nil = defaults.
	Transfer *TransferConfig `json:"transfer,omitempty"`
	// Images switches the image runner on (stable-diffusion.cpp, D126); nil = off.
	Images *ImagesConfig `json:"images,omitempty"`
	// Parts: this node runs as one service with parts (D132 amendment, #845); the sockets of its
	// proxies belong to containers of its stack and are reported as inventory.parts.
	Parts bool `json:"parts,omitempty"`
}

// Direct model transfer defaults (E2-07).
const (
	DefaultTransferPortMin = 47000
	DefaultTransferPortMax = 47099
	DefaultTransferTTL     = 600
)

// TransferConfig mirrors config.transfer; zero fields take the defaults.
type TransferConfig struct {
	PortMin    int `json:"port_min,omitempty"`
	PortMax    int `json:"port_max,omitempty"`
	TTLSeconds int `json:"ttl_seconds,omitempty"`
}

// TransferSettings is the effective transfer configuration.
type TransferSettings struct {
	PortMin, PortMax int
	TTL              time.Duration
}

// EffectiveTransfer applies the defaults.
func (c *NodeConfig) EffectiveTransfer() TransferSettings {
	t := TransferSettings{PortMin: DefaultTransferPortMin, PortMax: DefaultTransferPortMax, TTL: DefaultTransferTTL * time.Second}
	if c.Transfer != nil {
		if c.Transfer.PortMin != 0 {
			t.PortMin = c.Transfer.PortMin
		}
		if c.Transfer.PortMax != 0 {
			t.PortMax = c.Transfer.PortMax
		}
		if c.Transfer.TTLSeconds != 0 {
			t.TTL = time.Duration(c.Transfer.TTLSeconds) * time.Second
		}
	}
	return t
}

func (c *NodeConfig) validateTransfer() error {
	if c.Transfer == nil {
		return nil
	}
	t := c.EffectiveTransfer()
	for name, p := range map[string]int{"port_min": t.PortMin, "port_max": t.PortMax} {
		if p < 1024 || p > 65535 {
			return fmt.Errorf("config: transfer.%s must be 1024..65535", name)
		}
	}
	if t.PortMin > t.PortMax {
		return fmt.Errorf("config: transfer.port_min must be <= port_max")
	}
	if c.Transfer.TTLSeconds != 0 && (c.Transfer.TTLSeconds < 30 || c.Transfer.TTLSeconds > 86400) {
		return fmt.Errorf("config: transfer.ttl_seconds must be 30..86400")
	}
	return nil
}

// DefaultUpdateChannel is the channel of a node whose config does not name one.
const DefaultUpdateChannel = "stable"

var updateChannelRe = regexp.MustCompile(`^[a-z][a-z0-9-]{0,31}$`)

// UpdateConfig mirrors config.update.
type UpdateConfig struct {
	Channel string `json:"channel,omitempty"`
}

// UpdateChannel is the channel this node follows.
func (c *NodeConfig) UpdateChannel() string {
	if c.Update != nil && c.Update.Channel != "" {
		return c.Update.Channel
	}
	return DefaultUpdateChannel
}

// ToolsConfig mirrors config.tools: where the capabilities find Docker and which directories
// compose files may be read from.
type ToolsConfig struct {
	// DockerHost is unix:///path/to.sock, the read proxy's socket (tcp:// is refused since #388);
	// empty = unix:///var/run/docker.sock, the daemon's own socket (the node warns).
	DockerHost string `json:"docker_host,omitempty"`
	// DockerWriteHost is a second socket proxy that allows exactly "restart a container" (E3-01b);
	// empty = docker.restart is not offered. RestartContainers and RestartUnits are glob lists of
	// what a confirmed proposal may restart; empty = nothing (default deny).
	DockerWriteHost   string   `json:"docker_write_host,omitempty"`
	RestartContainers []string `json:"restart_containers,omitempty"`
	RestartUnits      []string `json:"restart_units,omitempty"`
	// ShellSocket is the unix socket of the readshell unit (deploy/readshell): the node offers
	// shell.read only where it is set. The command runs as an OS user that can only read.
	ShellSocket string `json:"shell_socket,omitempty"`
	// ComposeRoots are the only directories compose and .env files are read from or listed; empty or
	// missing releases none (default deny).
	ComposeRoots []string `json:"compose_roots,omitempty"`
	// DocsRoots are the only directories the knowledge base reads Markdown/text files from (E2-03);
	// empty or missing releases none and docs.list / docs.read are not offered. DocsExclude adds
	// globs to the fixed exclude list (credentials, keys, *SENSIBEL* …); it never shortens it.
	DocsRoots   []string `json:"docs_roots,omitempty"`
	DocsExclude []string `json:"docs_exclude,omitempty"`
	// ReadRoots are the only directories files.list and files.read look into (HOST-01, D89): a
	// person names them per node on the hub. Empty or missing releases none and the two
	// capabilities are not offered. A root is never a filesystem root, a UNC or a device path.
	ReadRoots []string `json:"read_roots,omitempty"`
	// ScanRoots are the folders storage.scan reads names, sizes and times of; content is read only to compare duplicates (D161).
	// Unlike a read root one may be a whole drive. They release nothing to files.*.
	ScanRoots []string `json:"scan_roots,omitempty"`
	// TempReadRoots are the one-off folder releases of D137: a folder the person released by a click
	// for one task, read-only, until it expires. The node keeps the expiry by its own clock (never
	// later than MaxReleaseSeconds after it first saw the release), counts the caps itself and
	// checks proto/files/release-deny.json on every read. They do not count as a change of the
	// tools config (Equal leaves them out), so pushing one does not rebuild the capabilities.
	TempReadRoots []TempReadRoot `json:"temp_read_roots,omitempty"`
	// ReleaseDeny lengthens the fixed deny list (proto/files/release-deny.json, D137) with more
	// folder or file names; it never shortens it. The list holds for releases and saved read roots.
	ReleaseDeny []string `json:"release_deny,omitempty"`
	// MediaDatabases are the SQLite databases of media servers that media.history reads with fixed
	// queries (#400): "plex" and/or "jellyfin" to the database file. Each is an entry of its own,
	// NOT a read root (#755): files.* never see it or its folder. The path is checked like a read
	// root (absolute, no filesystem root, no UNC/device path, no . or ..) and holds no ?, # or %;
	// the node refuses a link in it and opens the file read-only. The caller never names a path;
	// without an entry media.history is not offered.
	MediaDatabases map[string]string `json:"media_databases,omitempty"`
	// LogSources are the sources logs.digest reads (D133 stage 1): a name, a kind from a fixed
	// list and, for the file kinds, globs inside a read root. Missing = docker and the journal, as
	// logs.search reads them. The caller never names a path, a unit or a format.
	LogSources []LogSource `json:"log_sources,omitempty"`
	// SortAreas are the folders sort.* and tracks.* may work in (D162): downloads folders and
	// libraries, each under a name. The caller names an area and a path below it, never an
	// absolute path. Empty = the capabilities are not offered. Each path is checked like a read root.
	SortAreas []SortArea `json:"sort_areas,omitempty"`
	// DesktopDeny names programs (image names such as notes.exe) whose windows desktop.* never
	// reads, beyond the fixed list of proto/desktop/deny.json (D131). It only lengthens that list.
	DesktopDeny []string `json:"desktop_deny,omitempty"`
	// ConnectorsFile is the file with the credentials of the systems the connector capabilities
	// ask (Uptime Kuma, Omada; E2-04c). Only its PATH is configured here: the credentials are in
	// the file, created on the tool node by the maintainer, and never pass the hub. Empty = the
	// default place (/etc/topcoat-node/connectors.json, %ProgramData%\topcoat-node\connectors.json).
	ConnectorsFile string `json:"connectors_file,omitempty"`
	// SearxngURL is the SearXNG instance web.search asks (http or https); empty = web.search is not
	// offered. The URL is configured here and never taken from an input.
	SearxngURL string `json:"searxng_url,omitempty"`
	// WebFetch offers web.fetch: the node then reads public web pages a model names (never a
	// private address). Off by default.
	WebFetch bool `json:"web_fetch,omitempty"`
	// NetTargets, DNSNames and CertTargets are what net.check and certs.expiry look at (E3-04).
	// They are configured here and never named by a caller, so a model cannot turn the node into a
	// port scanner. Without targets the capability is not offered.
	NetTargets  []NetTarget `json:"net_targets,omitempty"`
	DNSNames    []string    `json:"dns_names,omitempty"`
	CertTargets []string    `json:"cert_targets,omitempty"`

	// PrivateNames are names (hosts, users, domains) that web.search and web.fetch refuse to send:
	// the node already refuses its own host name, its domain, its resolver's search domains, IP and
	// MAC addresses, e-mail addresses, internal-looking domains and secrets (E3-04).
	PrivateNames []string `json:"private_names,omitempty"`
	// TimeoutSeconds bounds one capability call (default 20).
	TimeoutSeconds *int `json:"timeout_seconds,omitempty"`

	// Workshop configures the repo.* capabilities of a dev node (E6-01 S1, D52); nil = they are
	// not offered.
	Workshop *WorkshopConfig `json:"workshop,omitempty"`
	// Voice offers voice.transcribe (whisper.cpp) and voice.speak (Piper), D127; nil = off.
	Voice *VoiceConfig `json:"voice,omitempty"`
}

// WorkshopConfig is config.tools.workshop: where the clones live, which hosts may be cloned from
// and how tests run. The repositories themselves (URL, branch, token) are never configured here:
// the hub hands them over with each call.
type WorkshopConfig struct {
	// Dir is the absolute directory of the clones; empty = <data dir>/workshop.
	Dir string `json:"dir,omitempty"`
	// AllowedHosts are the only hosts a repository URL may name; empty = github.com.
	AllowedHosts []string `json:"allowed_hosts,omitempty"`
	// MaxRepoMB bounds the size of one clone; 0 = DefaultWorkshopRepoMB.
	MaxRepoMB int `json:"max_repo_mb,omitempty"`
	// Runner says how repo.test runs a test template; nil or type none = repo.test is not offered.
	Runner *WorkshopRunner `json:"runner,omitempty"`
}

// Workshop runner types.
const (
	WorkshopRunnerNone   = "none"
	WorkshopRunnerDocker = "docker"
)

// DefaultWorkshopRepoMB is the size limit of one clone.
const DefaultWorkshopRepoMB = 500

// WorkshopRunner runs a test template in a throw-away container (D52).
type WorkshopRunner struct {
	Type string `json:"type"`
	// DockerHost is unix:///path or tcp://127.0.0.1:port of the Docker API; empty = the default socket.
	DockerHost string `json:"docker_host,omitempty"`
	// HostDir is the workshop directory as the Docker daemon sees it, when the node itself runs in
	// a container; empty = the same path as Dir.
	HostDir string `json:"host_dir,omitempty"`
	// Images maps a test template (make-check, npm-test, go-test, pytest) to the image it runs in;
	// a template without an image is refused.
	Images map[string]string `json:"images,omitempty"`
	// Network is a Docker network for templates that must download packages; empty = no network.
	Network string `json:"network,omitempty"`
	// NetworkTemplates are the templates that may use Network.
	NetworkTemplates []string `json:"network_templates,omitempty"`
	// MemoryMB, CPUMilli (1000 = one CPU) and TimeoutSeconds bound one run; 0 = the defaults.
	MemoryMB int `json:"memory_mb,omitempty"`
	CPUMilli int `json:"cpu_milli,omitempty"`
	// TmpMB is the size of the run's /tmp (a tmpfs in RAM, counted against MemoryMB); 0 = 1024.
	// The hub's test suite keeps its database and the throw-away databases of every pytest
	// worker there: more workers need more room.
	TmpMB int `json:"tmp_mb,omitempty"`
	// TimeoutSeconds is the hard upper limit of one run (repo.test: 600 by default; the
	// background run of repo.test_start: 1800).
	TimeoutSeconds int `json:"timeout_seconds,omitempty"`
	// IdleSeconds ends a background run (repo.test_start) that printed nothing new for that long;
	// 0 = the default (180).
	IdleSeconds int `json:"idle_seconds,omitempty"`
}

// WorkshopTemplates are the template names a repository's test command comes from (never free text).
var WorkshopTemplates = []string{"make-check", "npm-test", "go-test", "pytest"}

// WorkshopBuildNode is the image/network key of repo.build_node (E6-01 S3). It is not a test
// template: a repository cannot pick it, only the node's configuration names its image.
const WorkshopBuildNode = "build-node"

// WorkshopBrowser is the image key of the browser.* capabilities (E6-02): the container image with the
// headless browser and its helper. Like the build image it is named only by the node's configuration.
const WorkshopBrowser = "browser"

func workshopKey(k string) bool {
	return k == WorkshopBuildNode || k == WorkshopBrowser || slices.Contains(WorkshopTemplates, k)
}

// LogSource is one entry of tools.log_sources (D133). The schema checks its form; the node checks
// at every call that the files lie inside a read root, and lists a source that does not as not
// offered instead of refusing the whole config.
type LogSource struct {
	Name  string   `json:"name"`
	Kind  string   `json:"kind"`
	Files []string `json:"files,omitempty"`
	Units []string `json:"units,omitempty"`
}

// NetTarget is a host net.check pings and connects to.
type NetTarget struct {
	Name  string `json:"name"`
	Host  string `json:"host"`
	Ports []int  `json:"ports,omitempty"`
	Ping  bool   `json:"ping,omitempty"`
}

func sameNetTargets(a, b []NetTarget) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i].Name != b[i].Name || a[i].Host != b[i].Host || a[i].Ping != b[i].Ping || len(a[i].Ports) != len(b[i].Ports) {
			return false
		}
		for j := range a[i].Ports {
			if a[i].Ports[j] != b[i].Ports[j] {
				return false
			}
		}
	}
	return true
}

// VoiceConfig is config.tools.voice (D127): the speech capabilities of a node.
type VoiceConfig struct {
	Enabled bool `json:"enabled"`
	// Backend of whisper.cpp: auto (default: CUDA on Windows with an NVIDIA GPU, else the CPU) or cpu.
	Backend string `json:"backend,omitempty"`
	// Dialogue offers voice.dialogue (#250): live conversations with a full-duplex speech model
	// through speech.cpp's worker; nil = off. Needs Enabled as well.
	Dialogue *DialogueConfig `json:"dialogue,omitempty"`
	// ExtraVoices are the speech engines installed next to Piper (pokka, tinyvoca); empty = Piper only.
	ExtraVoices []string `json:"extra_voices,omitempty"`
}

// DialogueConfig is config.tools.voice.dialogue (#250).
type DialogueConfig struct {
	Enabled bool `json:"enabled"`
	// Device of speech.cpp: auto (default: the first GPU, else the CPU), gpu, cpu, or a device name
	// that `speech devices` lists (Vulkan0, ...).
	Device string `json:"device,omitempty"`
	// WarmTTLSeconds: how long the worker stays loaded after a conversation or a dialogue_warm
	// (D127 speed plan); nil = DefaultWarmTTLSeconds, 0 = it stops after each conversation.
	WarmTTLSeconds *int `json:"warm_ttl_seconds,omitempty"`
}

// DefaultWarmTTLSeconds is the warm time of the dialogue worker when the config names none.
const DefaultWarmTTLSeconds = 300

// WarmTTL is how long the dialogue worker stays loaded.
func (c *DialogueConfig) WarmTTL() time.Duration {
	if c == nil || c.WarmTTLSeconds == nil {
		return DefaultWarmTTLSeconds * time.Second
	}
	return time.Duration(max(0, min(*c.WarmTTLSeconds, 3600))) * time.Second
}

// DialogueOn reports whether voice.dialogue is switched on.
func (c *VoiceConfig) DialogueOn() bool { return c.On() && c.Dialogue != nil && c.Dialogue.Enabled }

var dialogueDeviceRe = regexp.MustCompile(`^(auto|gpu|cpu|[A-Za-z][A-Za-z0-9]{0,31})$`)

// On reports whether the voice capabilities are switched on.
func (c *VoiceConfig) On() bool { return c != nil && c.Enabled }

// ImagesConfig is config.images (D126): the image runner of a node.
type ImagesConfig struct {
	// Enabled starts the image runner (nothing is downloaded or started before a model loads).
	Enabled bool `json:"enabled"`
	// Backend of the sd.cpp build: auto (default), vulkan, cuda (Windows only) or cpu.
	Backend string `json:"backend,omitempty"`
	// ModelDirs are extra read-only directories scanned for image models.
	ModelDirs []string `json:"model_dirs,omitempty"`
}

// On reports whether the image runner is switched on.
func (c *ImagesConfig) On() bool { return c != nil && c.Enabled }

// Equal reports whether two image configs are the same (nil = off).
func (c *ImagesConfig) Equal(o *ImagesConfig) bool {
	var a, b ImagesConfig
	if c != nil {
		a = *c
	}
	if o != nil {
		b = *o
	}
	return a.Enabled == b.Enabled && a.Backend == b.Backend && sameStrings(a.ModelDirs, b.ModelDirs)
}

// Equal reports whether two tools configs are the same (nil = empty).
func (t *ToolsConfig) Equal(o *ToolsConfig) bool {
	var a, b ToolsConfig
	if t != nil {
		a = *t
	}
	if o != nil {
		b = *o
	}
	if a.DockerHost != b.DockerHost || a.ShellSocket != b.ShellSocket || a.DockerWriteHost != b.DockerWriteHost ||
		!sameStrings(a.RestartContainers, b.RestartContainers) || !sameStrings(a.RestartUnits, b.RestartUnits) || a.ConnectorsFile != b.ConnectorsFile ||
		a.SearxngURL != b.SearxngURL || a.WebFetch != b.WebFetch || !sameStrings(a.PrivateNames, b.PrivateNames) ||
		!sameStrings(a.ComposeRoots, b.ComposeRoots) || !sameStrings(a.DocsRoots, b.DocsRoots) ||
		!sameStrings(a.DocsExclude, b.DocsExclude) || !sameStrings(a.ReadRoots, b.ReadRoots) || !sameStrings(a.ScanRoots, b.ScanRoots) || !sameStrings(a.DNSNames, b.DNSNames) ||
		!sameStrings(a.DesktopDeny, b.DesktopDeny) || !sameStrings(a.ReleaseDeny, b.ReleaseDeny) || !reflect.DeepEqual(a.MediaDatabases, b.MediaDatabases) || !reflect.DeepEqual(a.LogSources, b.LogSources) ||
		!sameStrings(a.CertTargets, b.CertTargets) || !sameNetTargets(a.NetTargets, b.NetTargets) ||
		!reflect.DeepEqual(a.Workshop, b.Workshop) || !reflect.DeepEqual(a.Voice, b.Voice) {
		return false
	}
	at, bt := DefaultToolTimeoutSeconds, DefaultToolTimeoutSeconds
	if a.TimeoutSeconds != nil {
		at = *a.TimeoutSeconds
	}
	if b.TimeoutSeconds != nil {
		bt = *b.TimeoutSeconds
	}
	return at == bt
}

func sameStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// DefaultFillIdleTTLSeconds is the idle TTL of a fill load when the config names none (D135):
// long enough for the pauses inside a heavy run and between the runs of a batch (tool calls,
// sub-tasks on other nodes, the gateway's own fill wait of 120 s), short enough that a desktop
// card gets its memory back a few minutes after the work, not after the everyday 30 minutes.
const DefaultFillIdleTTLSeconds = 300

// FillIdleTTL is the idle TTL of a fill load: 0 = none of its own (the everyday TTL applies).
func (c *NodeConfig) FillIdleTTL() time.Duration {
	if c.FillIdleTTLSeconds == nil {
		return DefaultFillIdleTTLSeconds * time.Second
	}
	return time.Duration(*c.FillIdleTTLSeconds) * time.Second
}

// DefaultToolTimeoutSeconds bounds one capability call.
const DefaultToolTimeoutSeconds = 20

// ToolTimeout is the effective time limit of one capability call.
func (c *NodeConfig) ToolTimeout() time.Duration {
	if c.Tools != nil && c.Tools.TimeoutSeconds != nil {
		return time.Duration(*c.Tools.TimeoutSeconds) * time.Second
	}
	return DefaultToolTimeoutSeconds * time.Second
}

// DefaultResidentPriority is used when a resident has no priority.
const DefaultResidentPriority = 50

// Resident is a model the node keeps loaded whenever possible.
type Resident struct {
	Model         string `json:"model"`
	ContextLength int    `json:"context_length,omitempty"`
	// Priority 0..100, higher = yielded last, reloaded first (nil = 50).
	Priority *int `json:"priority,omitempty"`
	// AutoReload nil = true.
	AutoReload *bool `json:"auto_reload,omitempty"`
}

// EffectivePriority returns the priority with its default.
func (r Resident) EffectivePriority() int {
	if r.Priority == nil {
		return DefaultResidentPriority
	}
	return *r.Priority
}

// Reloads reports whether the node may load the model on its own.
func (r Resident) Reloads() bool { return r.AutoReload == nil || *r.AutoReload }

// Resident returns the resident entry for model, if any.
func (c *NodeConfig) Resident(model string) (Resident, bool) {
	for _, r := range c.Residents {
		if r.Model == model {
			return r, true
		}
	}
	return Resident{}, false
}

// PressureConfig mirrors config.pressure; nil fields take the defaults
// (docs/PROTOCOL.md "VRAM pressure and resident models").
type PressureConfig struct {
	Enabled            *bool  `json:"enabled,omitempty"`
	PollSeconds        *int   `json:"poll_seconds,omitempty"`
	SustainSeconds     *int   `json:"sustain_seconds,omitempty"`
	UnloadBelowFreeMB  *int64 `json:"unload_below_free_mb,omitempty"`
	MarginMB           *int64 `json:"margin_mb,omitempty"`
	ReloadAfterSeconds *int   `json:"reload_after_seconds,omitempty"`
	// ReloadBy is who decides a reload (D129): "node" (absent) or "hub".
	ReloadBy                *string            `json:"reload_by,omitempty"`
	ReloadHeadroomMB        *int64             `json:"reload_headroom_mb,omitempty"`
	ReloadMaxForeignGPUUtil *float64           `json:"reload_max_foreign_gpu_util,omitempty"`
	MinOffSeconds           *int               `json:"min_off_seconds,omitempty"`
	ReloadWhileRuleMatches  *bool              `json:"reload_while_rule_matches,omitempty"`
	ForeignSharedTriggerMB  *int64             `json:"foreign_shared_trigger_mb,omitempty"`
	RAM                     *RAMPressureConfig `json:"ram,omitempty"`
}

// RAMPressureConfig mirrors config.pressure.ram.
type RAMPressureConfig struct {
	Enabled           *bool  `json:"enabled,omitempty"`
	UnloadBelowFreeMB *int64 `json:"unload_below_free_mb,omitempty"`
	MarginMB          *int64 `json:"margin_mb,omitempty"`
	ReloadHeadroomMB  *int64 `json:"reload_headroom_mb,omitempty"`
}

// Pressure is the effective pressure configuration (defaults applied).
type Pressure struct {
	// Enabled is GPU VRAM pressure handling.
	Enabled           bool
	Poll              time.Duration
	Sustain           time.Duration
	UnloadBelowFreeMB int64
	MarginMB          int64
	ReloadAfter       time.Duration
	// ReloadByHub: the node asks with event reload_ready instead of loading a resident (D129).
	ReloadByHub            bool
	ReloadHeadroomMB       int64
	ReloadMaxForeignUtil   float64
	MinOff                 time.Duration
	ReloadWhileRuleMatches bool
	// ForeignSharedTriggerMB: a single other process with at least this much
	// shared GPU memory is demand the GPU could not meet (0 = signal off).
	ForeignSharedTriggerMB int64
	RAMEnabled             bool
	RAMUnloadBelowFreeMB   int64
	RAMMarginMB            int64
	RAMReloadHeadroomMB    int64
}

// ReloadByHub is the config.pressure.reload_by value of hub mode (D129).
const ReloadByHub = "hub"

// Pressure defaults (docs/PROTOCOL.md).
const (
	DefaultPressurePollSeconds        = 2
	DefaultPressureSustainSeconds     = 3
	DefaultPressureUnloadBelowFreeMB  = 1024
	DefaultPressureMarginMB           = 1024
	DefaultPressureReloadAfterSeconds = 60
	DefaultPressureReloadHeadroomMB   = 2048
	DefaultPressureReloadMaxUtil      = 30
	DefaultPressureMinOffSeconds      = 120
	DefaultPressureForeignSharedMB    = 1024
	DefaultRAMUnloadBelowFreeMB       = 2048
	DefaultRAMMarginMB                = 1024
	DefaultRAMReloadHeadroomMB        = 1024
)

func orInt(p *int, d int) int {
	if p == nil {
		return d
	}
	return *p
}

func orInt64(p *int64, d int64) int64 {
	if p == nil {
		return d
	}
	return *p
}

func orBool(p *bool, d bool) bool {
	if p == nil {
		return d
	}
	return *p
}

// EffectivePressure applies the defaults for a node with a dedicated GPU (RAM handling is
// off unless the config turns it on).
func (c *NodeConfig) EffectivePressure() Pressure { return c.EffectivePressureFor(true) }

// EffectivePressureFor applies the defaults. Without a pressure object GPU and RAM
// handling are off; residents are still kept loaded. RAM handling that the config leaves
// open (ram.enabled absent) is on for a node without a dedicated GPU — there the models
// live in system memory (CPU backend, iGPU), and the user's own programs need it (E2-05, D27).
func (c *NodeConfig) EffectivePressureFor(dedicatedGPU bool) Pressure {
	p := c.Pressure
	present := p != nil
	if p == nil {
		p = &PressureConfig{}
	}
	util := float64(DefaultPressureReloadMaxUtil)
	if p.ReloadMaxForeignGPUUtil != nil {
		util = *p.ReloadMaxForeignGPUUtil
	}
	ram := p.RAM
	if ram == nil {
		ram = &RAMPressureConfig{}
	}
	return Pressure{
		Enabled:                present && orBool(p.Enabled, true),
		Poll:                   time.Duration(orInt(p.PollSeconds, DefaultPressurePollSeconds)) * time.Second,
		Sustain:                time.Duration(orInt(p.SustainSeconds, DefaultPressureSustainSeconds)) * time.Second,
		UnloadBelowFreeMB:      orInt64(p.UnloadBelowFreeMB, DefaultPressureUnloadBelowFreeMB),
		MarginMB:               orInt64(p.MarginMB, DefaultPressureMarginMB),
		ReloadAfter:            time.Duration(orInt(p.ReloadAfterSeconds, DefaultPressureReloadAfterSeconds)) * time.Second,
		ReloadByHub:            p.ReloadBy != nil && *p.ReloadBy == ReloadByHub,
		ReloadHeadroomMB:       orInt64(p.ReloadHeadroomMB, DefaultPressureReloadHeadroomMB),
		ReloadMaxForeignUtil:   util,
		MinOff:                 time.Duration(orInt(p.MinOffSeconds, DefaultPressureMinOffSeconds)) * time.Second,
		ReloadWhileRuleMatches: orBool(p.ReloadWhileRuleMatches, false),
		ForeignSharedTriggerMB: orInt64(p.ForeignSharedTriggerMB, DefaultPressureForeignSharedMB),
		RAMEnabled:             present && orBool(ram.Enabled, !dedicatedGPU),
		RAMUnloadBelowFreeMB:   orInt64(ram.UnloadBelowFreeMB, DefaultRAMUnloadBelowFreeMB),
		RAMMarginMB:            orInt64(ram.MarginMB, DefaultRAMMarginMB),
		RAMReloadHeadroomMB:    orInt64(ram.ReloadHeadroomMB, DefaultRAMReloadHeadroomMB),
	}
}

// YieldConfig mirrors config.yield (docs/PROTOCOL.md "Yielding to local use"); nil fields take
// the defaults below.
type YieldConfig struct {
	// Enabled turns freezing on activity, CPU load and battery on or off. Absent: on for a node
	// without a dedicated GPU (the laptop that must stay usable), off with one.
	Enabled *bool `json:"enabled,omitempty"`
	// LowPriority runs llama-server and llama-bench at the lowest process priority (default on,
	// independent of Enabled).
	LowPriority *bool `json:"low_priority,omitempty"`
	PollSeconds *int  `json:"poll_seconds,omitempty"`
	// IdleSeconds: keyboard/mouse input younger than this counts as "the user is here".
	IdleSeconds *int `json:"idle_seconds,omitempty"`
	// CPUPercent: other programs using more than this share of the CPU for SustainSeconds
	// count as load; 0 switches the signal off.
	CPUPercent     *float64 `json:"cpu_percent,omitempty"`
	SustainSeconds *int     `json:"sustain_seconds,omitempty"`
	// ResumeSeconds: a CPU-load pause ends after the load stayed below the threshold this long.
	ResumeSeconds  *int  `json:"resume_seconds,omitempty"`
	PauseOnBattery *bool `json:"pause_on_battery,omitempty"`
	// UnloadAfterPauseSeconds: a pause that lasts this long unloads the models (0 = never).
	UnloadAfterPauseSeconds *int `json:"unload_after_pause_seconds,omitempty"`
}

// Yield is the effective yield configuration (defaults applied).
type Yield struct {
	Enabled          bool
	LowPriority      bool
	Poll             time.Duration
	Idle             time.Duration
	CPUPercent       float64
	Sustain          time.Duration
	Resume           time.Duration
	PauseOnBattery   bool
	UnloadAfterPause time.Duration
}

// Yield defaults (docs/PROTOCOL.md).
const (
	DefaultYieldPollSeconds             = 5
	DefaultYieldIdleSeconds             = 60
	DefaultYieldCPUPercent              = 60
	DefaultYieldSustainSeconds          = 5
	DefaultYieldResumeSeconds           = 30
	DefaultYieldUnloadAfterPauseSeconds = 900
)

// EffectiveYieldFor applies the defaults; dedicatedGPU decides the default of Enabled.
func (c *NodeConfig) EffectiveYieldFor(dedicatedGPU bool) Yield {
	y := c.Yield
	if y == nil {
		y = &YieldConfig{}
	}
	cpu := float64(DefaultYieldCPUPercent)
	if y.CPUPercent != nil {
		cpu = *y.CPUPercent
	}
	return Yield{
		Enabled:          orBool(y.Enabled, !dedicatedGPU),
		LowPriority:      orBool(y.LowPriority, true),
		Poll:             time.Duration(orInt(y.PollSeconds, DefaultYieldPollSeconds)) * time.Second,
		Idle:             time.Duration(orInt(y.IdleSeconds, DefaultYieldIdleSeconds)) * time.Second,
		CPUPercent:       cpu,
		Sustain:          time.Duration(orInt(y.SustainSeconds, DefaultYieldSustainSeconds)) * time.Second,
		Resume:           time.Duration(orInt(y.ResumeSeconds, DefaultYieldResumeSeconds)) * time.Second,
		PauseOnBattery:   orBool(y.PauseOnBattery, true),
		UnloadAfterPause: time.Duration(orInt(y.UnloadAfterPauseSeconds, DefaultYieldUnloadAfterPauseSeconds)) * time.Second,
	}
}

// Energy profiles (config.power.profile).
const (
	PowerPerformance = "performance"
	PowerBalanced    = "balanced"
	PowerSaver       = "saver"
)

// PowerConfig mirrors config.power: what the node itself costs while it has nothing to do.
type PowerConfig struct {
	// Profile: performance (nothing is slowed down), balanced (default) or saver.
	Profile string `json:"profile,omitempty"`
	// SleepAfterIdleSeconds: the node puts its machine to sleep after this long without any work
	// and without a user (0 = never, the default). Needs Wake-on-LAN to come back.
	SleepAfterIdleSeconds *int `json:"sleep_after_idle_seconds,omitempty"`
}

// Power is the effective energy configuration.
type Power struct {
	Profile string
	// IdleBackoff multiplies the polling intervals (pressure, yield) while the node has no
	// model loaded and no reason to look at the hardware.
	IdleBackoff int
	// HeartbeatFactor multiplies the heartbeat interval while the node is idle.
	HeartbeatFactor int
	SleepAfterIdle  time.Duration
}

// EffectivePower applies the profile.
func (c *NodeConfig) EffectivePower() Power {
	p := Power{Profile: PowerBalanced, IdleBackoff: 3, HeartbeatFactor: 1}
	if c.Power == nil {
		return p
	}
	switch c.Power.Profile {
	case PowerPerformance:
		p.Profile, p.IdleBackoff = PowerPerformance, 1
	case PowerSaver:
		p.Profile, p.IdleBackoff, p.HeartbeatFactor = PowerSaver, 6, 3
	}
	if c.Power.SleepAfterIdleSeconds != nil {
		p.SleepAfterIdle = time.Duration(*c.Power.SleepAfterIdleSeconds) * time.Second
	}
	return p
}

// ParseNodeConfig decodes and minimally validates a config object. Unknown
// fields are ignored (forward compatibility); the essentials are checked.
func ParseNodeConfig(raw []byte) (NodeConfig, error) {
	var c NodeConfig
	dec := json.NewDecoder(bytes.NewReader(raw))
	if err := dec.Decode(&c); err != nil {
		return NodeConfig{}, fmt.Errorf("decode config: %w", err)
	}
	if err := c.Validate(); err != nil {
		return NodeConfig{}, err
	}
	return c, nil
}

// stackRestartName is a Docker container name as the restart part takes it: the name's own
// characters only, so no glob meta character, no escape (path.Match reads `\` as one: `topcoat\-node`
// would match topcoat-node), no space and nothing outside ASCII.
var stackRestartName = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$`)

// CheckStackRestartName checks one container name a node with parts may restart (#392, D132 §6 as
// amended by #845): an explicit name, never a pattern, and never a container of Topcoat's own stack
// (the node, a part: restarting one cuts the action that asked for it, or the only way back).
func CheckStackRestartName(name string) error {
	if strings.ContainsAny(name, "*?[]\\") {
		return fmt.Errorf("%q is a pattern: on a node with parts, name each container that may be restarted", name)
	}
	if !stackRestartName.MatchString(name) {
		return fmt.Errorf("%q is not a container name (letters, digits, _ . -)", name)
	}
	if strings.HasPrefix(strings.ToLower(name), "topcoat-") {
		return fmt.Errorf("%q is a container of Topcoat's own stack and is never restarted by Topcoat", name)
	}
	return nil
}

// Validate checks the fields the node relies on.
func (c *NodeConfig) Validate() error {
	if c.Parts && c.Tools != nil {
		for _, n := range c.Tools.RestartContainers {
			if err := CheckStackRestartName(n); err != nil {
				return fmt.Errorf("config: tools.restart_containers: %w", err)
			}
		}
	}
	if c.Tools != nil && c.Tools.Voice != nil {
		switch c.Tools.Voice.Backend {
		case "", BackendAuto, BackendCPU:
		default:
			return fmt.Errorf("config: tools.voice.backend must be auto or cpu")
		}
		if d := c.Tools.Voice.Dialogue; d != nil && d.Device != "" && !dialogueDeviceRe.MatchString(d.Device) {
			return fmt.Errorf("config: tools.voice.dialogue.device must be auto, gpu, cpu or a device name")
		}
		if d := c.Tools.Voice.Dialogue; d != nil && d.WarmTTLSeconds != nil && (*d.WarmTTLSeconds < 0 || *d.WarmTTLSeconds > 3600) {
			return fmt.Errorf("config: tools.voice.dialogue.warm_ttl_seconds must be 0..3600")
		}
	}
	if c.Images != nil {
		switch c.Images.Backend {
		case "", BackendAuto, BackendCUDA, BackendVulkan, BackendCPU:
		default:
			return fmt.Errorf("config: unknown images.backend %q", c.Images.Backend)
		}
	}
	switch c.Runner.Type {
	case RunnerLlamaServer, RunnerFake, RunnerNone:
	default:
		return fmt.Errorf("config: unknown runner.type %q", c.Runner.Type)
	}
	switch c.Runner.Backend {
	case "":
		c.Runner.Backend = BackendAuto
	case BackendAuto, BackendCUDA, BackendVulkan, BackendCPU:
	default:
		return fmt.Errorf("config: unknown runner.backend %q", c.Runner.Backend)
	}
	if c.Update != nil && c.Update.Channel != "" && !updateChannelRe.MatchString(c.Update.Channel) {
		return fmt.Errorf("config: update.channel %q must be lower-case letters, digits and '-'", c.Update.Channel)
	}
	if c.Tools != nil {
		if c.Tools.TimeoutSeconds != nil && (*c.Tools.TimeoutSeconds < 1 || *c.Tools.TimeoutSeconds > 300) {
			return fmt.Errorf("config: tools.timeout_seconds must be 1..300")
		}
		if f := c.Tools.ConnectorsFile; f != "" && !absolutePath(f) {
			return fmt.Errorf("config: tools.connectors_file must be an absolute path")
		}
		if u := c.Tools.SearxngURL; u != "" {
			pu, err := url.Parse(u)
			if err != nil || (pu.Scheme != "http" && pu.Scheme != "https") || pu.Host == "" || pu.User != nil {
				return fmt.Errorf("config: tools.searxng_url must be an http(s) URL without a user name or password")
			}
		}
		if err := c.Tools.validateTargets(); err != nil {
			return err
		}
		if err := c.Tools.Workshop.validate(); err != nil {
			return err
		}
		if len(c.Tools.PrivateNames) > 100 {
			return fmt.Errorf("config: tools.private_names has at most 100 entries")
		}
		for _, n := range c.Tools.PrivateNames {
			if strings.TrimSpace(n) == "" || len(n) > 100 {
				return fmt.Errorf("config: tools.private_names entries must hold 1 to 100 characters")
			}
		}
		for _, r := range c.Tools.ComposeRoots {
			if !strings.HasPrefix(r, "/") {
				return fmt.Errorf("config: tools.compose_roots must be absolute paths")
			}
		}
		for _, r := range c.Tools.DocsRoots {
			if !absolutePath(r) {
				return fmt.Errorf("config: tools.docs_roots must be absolute paths")
			}
		}
		if len(c.Tools.ReadRoots) > 50 {
			return fmt.Errorf("config: tools.read_roots has at most 50 entries")
		}
		for _, r := range c.Tools.ReadRoots {
			if err := ValidReadRoot(r); err != nil {
				return fmt.Errorf("config: tools.read_roots: %w", err)
			}
		}
		if len(c.Tools.ScanRoots) > 20 {
			return fmt.Errorf("config: tools.scan_roots has at most 20 entries")
		}
		for _, r := range c.Tools.ScanRoots {
			if err := ValidScanRoot(r); err != nil {
				return fmt.Errorf("config: tools.scan_roots: %w", err)
			}
		}
		for k, p := range c.Tools.MediaDatabases {
			if k != "plex" && k != "jellyfin" {
				return fmt.Errorf("config: tools.media_databases: %q is not plex or jellyfin", k)
			}
			if err := ValidReadRoot(p); err != nil {
				return fmt.Errorf("config: tools.media_databases.%s: %w", k, err)
			}
			if !strings.HasPrefix(p, "/") {
				return fmt.Errorf("config: tools.media_databases.%s: a POSIX path (media.history runs on Linux)", k)
			}
			if strings.ContainsAny(p, "?#%") {
				return fmt.Errorf("config: tools.media_databases.%s: the path must not hold ?, # or %%", k)
			}
		}
		if len(c.Tools.TempReadRoots) > MaxTempReadRoots {
			return fmt.Errorf("config: tools.temp_read_roots has at most %d entries", MaxTempReadRoots)
		}
		seenRelease := map[string]bool{}
		for i, r := range c.Tools.TempReadRoots {
			if err := validTempReadRoot(r); err != nil {
				return fmt.Errorf("config: tools.temp_read_roots[%d]: %w", i, err)
			}
			if seenRelease[r.ID] {
				return fmt.Errorf("config: tools.temp_read_roots: id %s twice", r.ID)
			}
			seenRelease[r.ID] = true
		}
		if len(c.Tools.ReleaseDeny) > 100 {
			return fmt.Errorf("config: tools.release_deny has at most 100 entries")
		}
		for _, n := range c.Tools.ReleaseDeny {
			if !releaseDenyRe.MatchString(n) {
				return fmt.Errorf("config: tools.release_deny: %q is not a file or folder name", n)
			}
		}
		if len(c.Tools.DesktopDeny) > 50 {
			return fmt.Errorf("config: tools.desktop_deny has at most 50 entries")
		}
		for _, p := range c.Tools.DesktopDeny {
			if !desktopDenyRe.MatchString(p) {
				return fmt.Errorf("config: tools.desktop_deny holds program file names such as notes.exe, not %q", p)
			}
		}
		for _, g := range c.Tools.DocsExclude {
			if strings.TrimSpace(g) == "" {
				return fmt.Errorf("config: tools.docs_exclude must not hold an empty glob")
			}
			if _, err := path.Match(g, "x"); err != nil {
				return fmt.Errorf("config: tools.docs_exclude glob %q is invalid: %w", g, err)
			}
		}
	}
	if c.Runner.Threads < 0 {
		return fmt.Errorf("config: runner.threads must be >= 1")
	}
	if n := c.Runner.MaxContextLength; n != 0 && (n < MinContextLength || n > MaxContextLength) {
		return fmt.Errorf("config: runner.max_context_length must be %d..%d", MinContextLength, MaxContextLength)
	}
	if n := c.Runner.DefaultContextLength; n != 0 && (n < MinContextLength || n > MaxContextLength) {
		return fmt.Errorf("config: runner.default_context_length must be %d..%d", MinContextLength, MaxContextLength)
	}
	for m, n := range c.Runner.ModelContextLengths {
		if strings.TrimSpace(m) == "" || n < MinContextLength || n > MaxContextLength {
			return fmt.Errorf("config: runner.model_context_lengths[%q] must be %d..%d", m, MinContextLength, MaxContextLength)
		}
	}
	for m := range c.Runner.ModelJinja {
		if strings.TrimSpace(m) == "" {
			return fmt.Errorf("config: runner.model_jinja needs model names")
		}
	}
	for m, f := range c.Runner.Projectors {
		if strings.TrimSpace(m) == "" || !ValidProjector(f) {
			return fmt.Errorf("config: runner.projectors[%q] must be a .gguf file name or \"none\"", m)
		}
	}
	if n := c.Runner.NParallel; n < 0 || n > MaxParallel {
		return fmt.Errorf("config: runner.n_parallel must be 1..%d", MaxParallel)
	}
	for m, n := range c.Runner.ModelNParallel {
		if strings.TrimSpace(m) == "" || n < 1 || n > MaxParallel {
			return fmt.Errorf("config: runner.model_n_parallel[%q] must be 1..%d", m, MaxParallel)
		}
	}
	for m, mb := range c.Runner.ModelBackends {
		if strings.TrimSpace(m) == "" {
			return fmt.Errorf("config: runner.model_backends has an empty model name")
		}
		switch mb.Backend {
		case "", BackendCUDA, BackendVulkan, BackendCPU:
		default:
			return fmt.Errorf("config: runner.model_backends[%q].backend %q must be cuda, vulkan or cpu", m, mb.Backend)
		}
		if mb.GPULayers != nil && (*mb.GPULayers < 0 || *mb.GPULayers > 1000) {
			return fmt.Errorf("config: runner.model_backends[%q].gpu_layers must be 0..1000", m)
		}
		switch mb.KVCacheType {
		case "", KVCacheF16, KVCacheQ8, KVCacheQ4:
		default:
			// the value becomes a llama-server argument: only the listed types pass
			return fmt.Errorf("config: runner.model_backends[%q].kv_cache_type %q must be f16, q8_0 or q4_0", m, mb.KVCacheType)
		}
		if len(mb.CPUTensors) > MaxCPUTensors {
			return fmt.Errorf("config: runner.model_backends[%q].cpu_tensors may hold at most %d patterns", m, MaxCPUTensors)
		}
		for _, p := range mb.CPUTensors {
			// the pattern becomes part of a llama-server argument: only a plain tensor-name regex passes
			if !cpuTensorRe.MatchString(p) {
				return fmt.Errorf("config: runner.model_backends[%q].cpu_tensors: %q is not a tensor name pattern", m, p)
			}
			if _, err := regexp.Compile(p); err != nil {
				return fmt.Errorf("config: runner.model_backends[%q].cpu_tensors: %q: %w", m, p, err)
			}
		}
		if mb.MoECacheMiB < 0 || mb.MoECacheMiB > 65536 {
			return fmt.Errorf("config: runner.model_backends[%q].moe_cache_mib must be 0..65536", m)
		}
	}
	if g := c.Runner.MemoryGuard; g != nil {
		switch g.Mode {
		case "", GuardRefuse, GuardWarn, GuardOff:
		default:
			return fmt.Errorf("config: runner.memory_guard.mode %q must be refuse, warn or off", g.Mode)
		}
		if g.ReserveMB != nil && (*g.ReserveMB < 0 || *g.ReserveMB > 1<<20) {
			return fmt.Errorf("config: runner.memory_guard.reserve_mb must be 0..1048576")
		}
	}
	if c.Watcher.CooldownSeconds != nil && *c.Watcher.CooldownSeconds < 0 {
		return fmt.Errorf("config: watcher.cooldown_seconds must be >= 0")
	}
	if c.HeartbeatIntervalSeconds == 0 {
		c.HeartbeatIntervalSeconds = DefaultHeartbeatIntervalSeconds
	}
	if c.HeartbeatIntervalSeconds < 1 || c.HeartbeatIntervalSeconds > 300 {
		return fmt.Errorf("config: heartbeat_interval_seconds %d out of range 1..300", c.HeartbeatIntervalSeconds)
	}
	if c.IdleTTLSeconds < 0 {
		return fmt.Errorf("config: idle_ttl_seconds must be >= 0")
	}
	if c.FillIdleTTLSeconds != nil && *c.FillIdleTTLSeconds < 0 {
		return fmt.Errorf("config: fill_idle_ttl_seconds must be >= 0")
	}
	if c.Watcher.GraceSeconds < 0 {
		return fmt.Errorf("config: watcher.grace_seconds must be >= 0")
	}
	for i, r := range c.Watcher.Rules {
		if strings.TrimSpace(r.Process) == "" && strings.TrimSpace(r.PathPrefix) == "" {
			return fmt.Errorf("config: watcher.rules[%d] needs process or path_prefix", i)
		}
	}
	if err := c.validateYieldAndPower(); err != nil {
		return err
	}
	if err := c.validateTransfer(); err != nil {
		return err
	}
	return c.validatePressure()
}

func (c *NodeConfig) validateYieldAndPower() error {
	if y := c.Yield; y != nil {
		ints := []struct {
			name   string
			v      *int
			lo, hi int
		}{
			{"poll_seconds", y.PollSeconds, 1, 300},
			{"idle_seconds", y.IdleSeconds, 1, 86400},
			{"sustain_seconds", y.SustainSeconds, 0, 3600},
			{"resume_seconds", y.ResumeSeconds, 0, 3600},
			{"unload_after_pause_seconds", y.UnloadAfterPauseSeconds, 0, 7 * 86400},
		}
		for _, f := range ints {
			if f.v != nil && (*f.v < f.lo || *f.v > f.hi) {
				return fmt.Errorf("config: yield.%s must be %d..%d", f.name, f.lo, f.hi)
			}
		}
		if y.CPUPercent != nil && (*y.CPUPercent < 0 || *y.CPUPercent > 100) {
			return fmt.Errorf("config: yield.cpu_percent must be 0..100")
		}
	}
	if p := c.Power; p != nil {
		switch p.Profile {
		case "", PowerPerformance, PowerBalanced, PowerSaver:
		default:
			return fmt.Errorf("config: power.profile %q must be performance, balanced or saver", p.Profile)
		}
		if p.SleepAfterIdleSeconds != nil && (*p.SleepAfterIdleSeconds < 0 || *p.SleepAfterIdleSeconds > 30*86400) {
			return fmt.Errorf("config: power.sleep_after_idle_seconds must be 0..2592000")
		}
	}
	return nil
}

func (c *NodeConfig) validatePressure() error {
	seen := map[string]bool{}
	for i, r := range c.Residents {
		if strings.TrimSpace(r.Model) == "" {
			return fmt.Errorf("config: residents[%d].model is empty", i)
		}
		if seen[r.Model] {
			return fmt.Errorf("config: residents[%d]: model %q listed twice", i, r.Model)
		}
		seen[r.Model] = true
		if r.Priority != nil && (*r.Priority < 0 || *r.Priority > 100) {
			return fmt.Errorf("config: residents[%d].priority must be 0..100", i)
		}
		if r.ContextLength < 0 {
			return fmt.Errorf("config: residents[%d].context_length must be >= 1", i)
		}
	}
	p := c.Pressure
	if p == nil {
		return nil
	}
	ints := []struct {
		name   string
		v      *int
		lo, hi int
	}{
		{"poll_seconds", p.PollSeconds, 1, 60},
		{"sustain_seconds", p.SustainSeconds, 0, 600},
		{"reload_after_seconds", p.ReloadAfterSeconds, 0, 86400},
		{"min_off_seconds", p.MinOffSeconds, 0, 86400},
	}
	for _, f := range ints {
		if f.v != nil && (*f.v < f.lo || *f.v > f.hi) {
			return fmt.Errorf("config: pressure.%s must be %d..%d", f.name, f.lo, f.hi)
		}
	}
	mbs := map[string]*int64{
		"unload_below_free_mb": p.UnloadBelowFreeMB, "margin_mb": p.MarginMB, "reload_headroom_mb": p.ReloadHeadroomMB,
		"foreign_shared_trigger_mb": p.ForeignSharedTriggerMB,
	}
	if p.RAM != nil {
		mbs["ram.unload_below_free_mb"] = p.RAM.UnloadBelowFreeMB
		mbs["ram.margin_mb"] = p.RAM.MarginMB
		mbs["ram.reload_headroom_mb"] = p.RAM.ReloadHeadroomMB
	}
	for name, v := range mbs {
		if v != nil && (*v < 0 || *v > 1<<20) {
			return fmt.Errorf("config: pressure.%s must be 0..1048576", name)
		}
	}
	if u := p.ReloadMaxForeignGPUUtil; u != nil && (*u < 0 || *u > 100) {
		return fmt.Errorf("config: pressure.reload_max_foreign_gpu_util must be 0..100")
	}
	return nil
}

// ActionAllowed reports whether name is in allowed_actions.
func (c *NodeConfig) ActionAllowed(name string) bool {
	for _, a := range c.AllowedActions {
		if a == name {
			return true
		}
	}
	return false
}

var (
	targetNameRe = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9 ._\-]{0,63}$`)
	targetHostRe = regexp.MustCompile(`^(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)*$`)
)

// maxTargets bounds each list of targets.
const maxTargets = 50

func okHost(h string) bool {
	return net.ParseIP(h) != nil || (len(h) <= 253 && targetHostRe.MatchString(h))
}

func (t *ToolsConfig) validateTargets() error {
	if len(t.NetTargets) > maxTargets || len(t.DNSNames) > maxTargets || len(t.CertTargets) > maxTargets {
		return fmt.Errorf("config: tools: at most %d net_targets, dns_names and cert_targets each", maxTargets)
	}
	names := map[string]bool{}
	for _, n := range t.NetTargets {
		if !targetNameRe.MatchString(n.Name) || names[n.Name] {
			return fmt.Errorf("config: tools.net_targets: names must be unique and use letters, digits, space, . _ -")
		}
		names[n.Name] = true
		if !okHost(n.Host) {
			return fmt.Errorf("config: tools.net_targets[%s].host must be a host name or IP address", n.Name)
		}
		if len(n.Ports) > 20 {
			return fmt.Errorf("config: tools.net_targets[%s]: at most 20 ports", n.Name)
		}
		for _, p := range n.Ports {
			if p < 1 || p > 65535 {
				return fmt.Errorf("config: tools.net_targets[%s].ports must be 1..65535", n.Name)
			}
		}
	}
	for _, d := range t.DNSNames {
		if !okHost(d) {
			return fmt.Errorf("config: tools.dns_names must be host names")
		}
	}
	for _, c := range t.CertTargets {
		h, p := c, "443"
		if hh, pp, err := net.SplitHostPort(c); err == nil {
			h, p = hh, pp
		}
		if n, err := strconv.Atoi(p); err != nil || n < 1 || n > 65535 || !okHost(h) {
			return fmt.Errorf("config: tools.cert_targets must be host or host:port")
		}
	}
	return nil
}

func (w *WorkshopConfig) validate() error {
	if w == nil {
		return nil
	}
	if w.Dir != "" && !absolutePath(w.Dir) {
		return fmt.Errorf("config: tools.workshop.dir must be an absolute path")
	}
	if len(w.AllowedHosts) > 20 {
		return fmt.Errorf("config: tools.workshop.allowed_hosts has at most 20 entries")
	}
	for _, h := range w.AllowedHosts {
		if !workshopHostRe.MatchString(h) {
			return fmt.Errorf("config: tools.workshop.allowed_hosts entry %q is not a host name", h)
		}
	}
	if w.MaxRepoMB < 0 || w.MaxRepoMB > 20000 {
		return fmt.Errorf("config: tools.workshop.max_repo_mb must be 0..20000")
	}
	r := w.Runner
	if r == nil {
		return nil
	}
	switch r.Type {
	case WorkshopRunnerNone, WorkshopRunnerDocker:
	default:
		return fmt.Errorf("config: tools.workshop.runner.type must be none or docker")
	}
	if r.HostDir != "" && !absolutePath(r.HostDir) {
		return fmt.Errorf("config: tools.workshop.runner.host_dir must be an absolute path")
	}
	for tpl, img := range r.Images {
		if !workshopKey(tpl) {
			return fmt.Errorf("config: tools.workshop.runner.images: %q is not a test template", tpl)
		}
		if !workshopImageRe.MatchString(img) {
			return fmt.Errorf("config: tools.workshop.runner.images[%s] is not an image reference", tpl)
		}
	}
	for _, tpl := range r.NetworkTemplates {
		if !workshopKey(tpl) {
			return fmt.Errorf("config: tools.workshop.runner.network_templates: %q is not a test template", tpl)
		}
	}
	if r.Network != "" && !workshopNetworkRe.MatchString(r.Network) {
		return fmt.Errorf("config: tools.workshop.runner.network is not a Docker network name")
	}
	if r.MemoryMB < 0 || r.MemoryMB > 65536 || r.CPUMilli < 0 || r.CPUMilli > 64000 ||
		r.TimeoutSeconds < 0 || r.TimeoutSeconds > 3600 || r.TmpMB < 0 || r.TmpMB > 65536 {
		return fmt.Errorf("config: tools.workshop.runner limits are out of range")
	}
	return nil
}

var (
	workshopHostRe    = regexp.MustCompile(`^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$`)
	workshopImageRe   = regexp.MustCompile(`^[a-z0-9][a-z0-9._/:@-]{0,255}$`)
	workshopNetworkRe = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`)
)

// ValidProjector reports whether f may name a projector in runner.projectors: "none" or a plain
// .gguf file name (no directory, so it can only point into the model's own directory).
func ValidProjector(f string) bool {
	if f == "none" {
		return true
	}
	return f != "" && !strings.ContainsAny(f, "/\\") && f != ".gguf" && strings.EqualFold(path.Ext(f), ".gguf")
}

// SortArea is one folder of tools.sort_areas.
type SortArea struct {
	Name string `json:"name"`
	Path string `json:"path"`
	// Kind is "downloads" (finished downloads wait here) or "library".
	Kind string `json:"kind"`
	// AdminsOnly is enforced by the hub (D162): only an administrator may name this area.
	AdminsOnly bool `json:"admins_only,omitempty"`
}
