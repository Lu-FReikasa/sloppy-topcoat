package tools

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"sync"
	"time"

	"topcoat/node/internal/providers/capability"
)

// DockerAPI is the read-only view of the Docker daemon the capabilities use (see Docker).
type DockerAPI interface {
	Get(ctx context.Context, path string, q url.Values) ([]byte, bool, error)
}

// Options are what the capabilities need from the machine. The zero value of every field is a
// sensible default, so a test only sets what it fakes.
type Options struct {
	// Docker reads the Docker API; nil = docker.* and compose.* answer "not configured".
	Docker DockerAPI
	// DockerWrite restarts containers through a second socket proxy (E3-01b); nil = docker.restart
	// is not offered. RestartContainers and RestartUnits are glob lists of what may be restarted;
	// empty means nothing (default deny) and the capability is not offered.
	DockerWrite       DockerWriteAPI
	RestartContainers []string
	RestartUnits      []string
	// Commander runs journalctl, systemctl, apt, apt-mark and nvidia-smi; nil = ExecCommander.
	Commander Commander
	// ProcRoot and EtcRoot are where /proc and /etc are read (tests point them at a temp dir).
	ProcRoot, EtcRoot string
	// SysRoot is the file system system.updates reads (/var, /boot, /run): "/" on a Linux node, a
	// temp dir in tests. Empty = system.updates is not offered.
	SysRoot string
	// HostProc is the host's /proc mounted into a container node (TOPCOAT_HOST_PROC): system.memory
	// reads the processes there. Empty = ProcRoot.
	HostProc string
	// HostName is the host's name for a container node (TOPCOAT_HOST_NAME); empty = os.Hostname.
	HostName string
	// UnraidEmhttp is the Unraid host's /var/local/emhttp mounted read-only into a container node
	// (TOPCOAT_UNRAID_EMHTTP): unraid.array reads the array state there. Empty = not an Unraid host.
	UnraidEmhttp string
	// SpeedTest switches net.speed on (TOPCOAT_SPEEDTEST=cloudflare, D148); SpeedBase and SpeedClient
	// replace the public endpoint in tests.
	SpeedTest   string
	SpeedBase   string
	SpeedClient *http.Client
	// ComposeRoots are the only directories compose and .env files are read from or listed. Empty
	// means none: the default is deny.
	ComposeRoots []string
	// DocsRoots are the only directories the knowledge base reads Markdown and text files from
	// (docs.list, docs.read); empty means none: the capabilities are not offered at all.
	// DocsExclude adds globs to the exclude list that cannot be switched off (DefaultDocsExclude).
	DocsRoots, DocsExclude []string
	// ReadRoots are the only directories files.list and files.read look into (HOST-01); empty means
	// none: the capabilities are not offered at all.
	ReadRoots []string
	// ScanRoots are the folders, whole drives included, whose names and sizes storage.scan reads
	// (D161); empty means not offered. storageWait is how long one call waits for a walk (tests).
	ScanRoots   []string
	storageWait time.Duration
	// ReleasesOn lets files.* read under a one-off folder release (D137, config.tools.temp_read_roots)
	// named by capability.invoke; set on Windows nodes. ReleaseDeny lengthens the fixed deny list
	// (proto/files/release-deny.json), which every files.* read checks, below a read root too.
	ReleasesOn  bool
	ReleaseDeny []string
	// NodeDirs are the node's own folders and files (data folder, install folder, connectors file):
	// no release reads in or below them, whatever the card says (D137 build checklist).
	NodeDirs []string
	// FixedVolume, SystemRoot and ProfilesDir answer what Windows says (tests set them); nil/"" =
	// ask the system. evalRoot resolves a released folder in tests.
	FixedVolume func(string) bool
	SystemRoot  string
	ProfilesDir func() string
	evalRoot    func(string) string
	// release is the release a call reads under (set by forCall, never configured).
	release        *activeRelease
	releasePerOpen int64
	// NoSystemd marks a host without systemd (Unraid, a container): journal.logs and service.* are
	// not offered, and inventory, health.check and logs.search say so instead of failing.
	NoSystemd bool
	// NoDocker marks a host without Docker (no docker_host configured and no Docker socket at the
	// default place): docker.* and compose.projects/compose.logs are not offered there (D132 rule 3),
	// instead of answering every call with "cannot reach the Docker API".
	NoDocker bool
	// LogSources are the sources logs.digest reads (D133); empty = the containers (with Docker)
	// and the journal (with systemd), as logs.search reads them.
	LogSources []LogSource
	// Media reads the metadata of media files with ffprobe (media.probe); nil = not offered. It
	// works only inside ReadRoots, like files.read.
	Media MediaProber
	// MediaDatabases are the media servers' SQLite database files ("plex", "jellyfin" -> path) that
	// media.history reads with fixed queries through MediaSQL (sqlite3 in the tools image). They are
	// entries of their own, not read roots: files.* never see them (#755). Without either
	// media.history is not offered (#400).
	MediaDatabases map[string]string
	MediaSQL       SQLiteRunner
	// winRules applies the Windows path rules; set by NewRegistry on Windows and by tests.
	winRules bool
	// Shell runs shell.read through the readshell socket unit (an unprivileged OS user); nil =
	// shell.read is not offered (default off).
	Shell ShellAPI
	// Windows runs the fixed PowerShell scripts of the windows.* capabilities; nil = they are not
	// offered (set on Windows nodes; they run only where config.capabilities lists them).
	Windows PowerShellAPI
	// Desktop asks the desktop helper in the person's session (D131); nil = desktop.* is not
	// offered (set on Windows nodes; it runs only where config.capabilities lists it).
	// DesktopDeny are the programs a person added to the fixed list of what is never read.
	Desktop DesktopAPI
	// Registry reads HKLM for windows.registry (#317); HKCU goes through Desktop.
	Registry    RegistryAPI
	DesktopDeny []string
	// HubOrigin is the hub's address (https://hub.example.lan:8443): desktop.browser_* never read a
	// page of it, Topcoat's own web GUI in an ordinary tab (#322).
	HubOrigin string
	// Web switches the web capabilities on (web.search needs the SearXNG URL, web.fetch an explicit
	// opt-in): they are not offered otherwise.
	Web WebOptions
	// Checks are the node-configured targets of net.check and certs.expiry (E3-04).
	Checks CheckOptions
	// Connectors holds the credentials of the systems the connector capabilities ask (E2-04c);
	// nil = none are configured and their capabilities are not offered.
	Connectors *Connectors
	omada      *omadaClient // built by NewRegistry from Connectors
	keycloak   *keycloakClient
	// StatFS reads the usage of a mount point (tests; the default is statfs(2)).
	StatFS func(path string) (FSStat, error)
	// Now is the clock (tests).
	Now func() time.Time
	// SortAreas are the folders sort.* and tracks.* work in (config.tools.sort_areas, D162);
	// empty means none: the capabilities are not offered. Mkv runs MKVToolNix for tracks.*.
	SortAreas []SortArea
	Mkv       MkvTool
	// digestTime is the time budget of one logs.digest call (tests); 0 = 10 s.
	digestTime time.Duration
	// searchTime is the time budget of one files.search call (tests); 0 = FilesSearchTime, below 0
	// a budget that is over before the call starts.
	searchTime time.Duration
	// searchAfterFile runs after files.search read a file (tests); endBudget ends the call's time
	// budget at once, so a test cuts after a file without racing the clock.
	searchAfterFile func(endBudget func())
}

func (o Options) now() time.Time {
	if o.Now != nil {
		return o.Now()
	}
	return time.Now()
}

// fn is a capability made of a function.
type fn struct {
	name, desc, schema string
	// release: the capability reads under a one-off folder release (D137) when the call names one
	release bool
	// maxOutput: the largest output this capability sends (capability.Info.MaxOutputBytes); 0 =
	// the node's default for every capability
	maxOutput int
	run       func(ctx context.Context, in json.RawMessage) (any, error)
}

func (f fn) Name() string                 { return f.name }
func (f fn) InputSchema() json.RawMessage { return json.RawMessage(f.schema) }
func (f fn) Info() capability.Info {
	return capability.Info{Description: f.desc, ReadOnly: true, Release: f.release, MaxOutputBytes: f.maxOutput}
}

func (f fn) Invoke(ctx context.Context, in json.RawMessage) (json.RawMessage, error) {
	v, err := f.run(ctx, in)
	if err != nil {
		return nil, err
	}
	return marshalOutput(v)
}

// marshalOutput is json.Marshal without HTML escaping: the reader is the hub's JSON decoder, never
// a browser, and escaping every <, > and & as a unicode escape made a page read as markup a third larger
// (an Ultimate Guitar page of 211 kB came to 288 kB and passed the output limit).
func marshalOutput(v any) (json.RawMessage, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	// Encode ends with a newline; the output is the value alone
	return json.RawMessage(bytes.TrimSuffix(buf.Bytes(), []byte{'\n'})), nil
}

var errNoDocker = errors.New("no Docker API is configured on this node (config.tools.docker_host)")

// NewRegistry returns the registry with every capability of E2-04. All of them are read-only.
func NewRegistry(o Options) *capability.Registry {
	r := capability.NewRegistry()
	c := o.Commander
	if c == nil {
		c = ExecCommander{}
	}
	o.Commander = c
	if o.Web.Seen == nil { // one memory for all web capabilities of this node
		o.Web.Seen = NewURLMemory()
	}
	if o.Connectors != nil && o.Connectors.Omada != nil {
		o.omada = newOmadaClient(o.Connectors.Omada)
	}
	if o.Connectors != nil && o.Connectors.Keycloak != nil {
		o.keycloak = newKeycloakClient(o.Connectors.Keycloak)
	}
	for _, cp := range []capability.Capability{
		systemInfo(o), systemMemory(o), diskUsage(o),
		// collecting capabilities: one call instead of six
		healthCheck(o), logsSearch(o),
		// what runs here, for the hub's inventory
		inventorySnapshot(o),
	} {
		if err := r.Register(cp); err != nil {
			panic(err) // a duplicate name is a programming error caught by the tests
		}
	}
	// pending updates are read only where the node runs on the apt host itself
	if o.offersUpdates() {
		mustRegister(r, systemUpdates(o))
	}
	// a host without Docker offers no Docker reads: they could only fail (D132 rule 3). A Docker
	// host that is configured but wrong still offers them, so each call names the reason.
	if !o.NoDocker {
		for _, cp := range []capability.Capability{
			dockerPS(o), dockerInspect(o), dockerLogs(o), dockerStats(o),
			composeProjectsCap(o), composeLogs(o),
		} {
			mustRegister(r, cp)
		}
	}
	if !o.NoSystemd {
		mustRegister(r, journalLogs(o))
		mustRegister(r, serviceStatus(o))
		mustRegister(r, serviceFailed(o))
	}
	// compose and .env files are read only inside released directories (default deny): without
	// them compose.file could only fail, and a model that is offered it guesses paths (#394)
	if len(o.ComposeRoots) > 0 {
		mustRegister(r, composeFileCap(o))
	}
	// The knowledge base's file access exists only where directories are released (default deny)
	if len(o.DocsRoots) > 0 {
		mustRegister(r, docsListCap(o))
		mustRegister(r, docsReadCap(o))
	}
	// logs.digest exists where it has a source: Docker, the journal or a configured one (D133)
	if len(o.digestSources()) > 0 {
		mustRegister(r, logsDigest(o))
	}
	// the person's disk usage view: only where folders were chosen for it (default deny)
	if len(o.ScanRoots) > 0 {
		mustRegister(r, storageScanCap(o))
	}
	// Reading files of the host exists only where a person released folders (default deny)
	// (or, on a node that takes folder releases, D137, for reads under a release only)
	if len(o.ReadRoots) > 0 || o.ReleasesOn {
		mustRegister(r, filesListCap(o))
		mustRegister(r, filesReadCap(o))
		mustRegister(r, filesSearchCap(o))
	}
	if len(o.ReadRoots) > 0 {
		mustRegister(r, diskThroughput(o)) // reads one released file to measure MB/s (2.75)
		if o.Media != nil {
			mustRegister(r, mediaProbeCap(o))
		}
	}
	// media.history reads its own configured database files, not the read roots (#755)
	if o.MediaSQL != nil && len(o.MediaDatabases) > 0 {
		mustRegister(r, mediaHistoryCap(o))
	}
	if o.Web.SearxngURL != "" {
		mustRegister(r, webSearch(o))
		mustRegister(r, webImages(o))
	}
	if o.Web.Fetch {
		mustRegister(r, webFetch(o))
		mustRegister(r, webImage(o))
	}
	// the state-changing capabilities (E3-01b): only where the config names what may be restarted
	if o.DockerWrite != nil && len(o.RestartContainers) > 0 {
		mustRegister(r, dockerRestart(o))
		mustRegister(r, composeRestart(o))
	}
	if len(o.RestartUnits) > 0 {
		mustRegister(r, serviceRestart(o))
	}
	// sorting downloads exists only where a person named the folders (default deny, D162)
	if len(o.SortAreas) > 0 {
		for _, cp := range sortCaps(o) {
			mustRegister(r, cp)
		}
		if o.Mkv != nil {
			for _, cp := range tracksCaps(o) {
				mustRegister(r, cp)
			}
		}
	}
	// the read-only shell exists only where the maintainer released it (default off)
	if o.Shell != nil {
		mustRegister(r, shellRead(o))
	}
	// the Windows read capabilities exist only on Windows nodes
	if o.Windows != nil {
		for _, cp := range windowsCaps(o) {
			mustRegister(r, cp)
		}
		if o.Registry != nil {
			mustRegister(r, windowsRegistry(o))
		}
	}
	// the desktop read capabilities exist only where a desktop helper can be asked (Windows)
	if o.Desktop != nil {
		for _, cp := range desktopCaps(o) {
			mustRegister(r, cp)
		}
	}
	// the collecting capabilities that look at configured targets exist only with targets: the
	// caller never names a host
	if len(o.Checks.CertTargets) > 0 {
		mustRegister(r, certsExpiry(o))
	}
	if len(o.Checks.NetTargets) > 0 || len(o.Checks.DNSNames) > 0 {
		mustRegister(r, netCheck(o))
	}
	// an Unraid host's array state, where its emhttp folder is mounted (2.75)
	if o.UnraidEmhttp != "" {
		mustRegister(r, unraidArray(o))
	}
	// the internet speed test, only where the node's environment switches it on (D148)
	if o.SpeedTest == "cloudflare" {
		mustRegister(r, netSpeed(o))
	}
	// Connector capabilities exist only where the connectors file has the section: a node that
	// cannot reach Uptime Kuma must not offer the agent a tool that can only fail.
	if o.Connectors != nil && o.Connectors.Kuma != nil {
		mustRegister(r, kumaMonitors(o))
	}
	if o.Connectors != nil && o.Connectors.Omada != nil {
		for _, cp := range omadaCaps(o) {
			mustRegister(r, cp)
		}
	}
	if o.Connectors != nil && o.Connectors.Keycloak != nil {
		for _, cp := range keycloakCaps(o) {
			mustRegister(r, cp)
		}
	}
	// the GitHub reader (D105 step 4): a tool plug-in is a node with this one section
	if o.Connectors != nil && o.Connectors.GitHub != nil {
		mustRegister(r, githubRead(o))
	}
	return r
}

func mustRegister(r *capability.Registry, cp capability.Capability) {
	if err := r.Register(cp); err != nil {
		panic(err)
	}
}

// parallel runs fn for 0..n-1 with at most width in flight.
func parallel(n, width int, fn func(i int)) {
	sem := make(chan struct{}, width)
	var wg sync.WaitGroup
	for i := 0; i < n; i++ {
		sem <- struct{}{}
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			defer func() { <-sem }()
			fn(i)
		}(i)
	}
	wg.Wait()
}
