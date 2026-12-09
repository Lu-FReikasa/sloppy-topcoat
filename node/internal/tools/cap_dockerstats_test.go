package tools

import (
	"context"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

// statsJSON is a stats?stream=false answer: CPU went from pre to now over a system delta of 10000
// on 4 CPUs, memory usage with inactive page cache (cgroup v2).
func statsJSON(name string, cpuPre, cpuNow uint64, usageMB, inactiveMB int) string {
	return fmt.Sprintf(`{"name":"/%s","cpu_stats":{"cpu_usage":{"total_usage":%d},"system_cpu_usage":20000,"online_cpus":4},`+
		`"precpu_stats":{"cpu_usage":{"total_usage":%d},"system_cpu_usage":10000,"online_cpus":4},`+
		`"memory_stats":{"usage":%d,"limit":%d,"stats":{"inactive_file":%d}},`+
		`"networks":{"eth0":{"rx_bytes":1048576,"tx_bytes":2097152},"eth1":{"rx_bytes":1048576,"tx_bytes":0}},`+
		`"blkio_stats":{"io_service_bytes_recursive":[{"op":"read","value":3145728},{"op":"Write","value":1048576},{"op":"total","value":4194304}]},`+
		`"pids_stats":{"current":12}}`, name, cpuNow, cpuPre, usageMB<<20, 2048<<20, inactiveMB<<20)
}

func statsHost(t *testing.T) (Options, *fakeDocker) {
	t.Helper()
	f := newFakeDocker(t)
	f.list = `[{"Id":"aaaa","Names":["/web"],"State":"running"},{"Id":"bbbb","Names":["/db"],"State":"running"},{"Id":"cccc","Names":["/cache"],"State":"running"}]`
	f.stats["aaaa"] = statsJSON("web", 1000, 3500, 300, 100) // 25% of 4 cores = 100, 200 MB
	f.stats["bbbb"] = statsJSON("db", 0, 500, 900, 50)       // 20, 850 MB
	f.stats["cccc"] = statsJSON("cache", 0, 0, 64, 0)        // 0, 64 MB
	f.stats["web"] = f.stats["aaaa"]
	return Options{Docker: f.client()}, f
}

func TestDockerStatsShowsCPUAndMemoryLikeDockerStats(t *testing.T) {
	o, f := statsHost(t)
	out, err := invoke(t, o, "docker.stats", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	cs := out["containers"].([]any)
	row := func(i int) map[string]any { return cs[i].(map[string]any) }
	if len(cs) != 3 || row(0)["name"] != "db" || row(1)["name"] != "web" || row(2)["name"] != "cache" {
		t.Fatalf("not sorted by memory: %s", mustJSON(cs))
	}
	web := map[string]float64{"cpu_percent": 100, "memory_mb": 200, "memory_limit_mb": 2048, "net_rx_mb": 2, "net_tx_mb": 2, "block_read_mb": 3, "block_write_mb": 1, "pids": 12}
	for k, v := range web {
		if row(1)[k] != v {
			t.Errorf("web %s = %v, want %v", k, row(1)[k], v)
		}
	}
	if row(0)["cpu_percent"] != float64(20) || row(0)["memory_mb"] != float64(850) || row(2)["cpu_percent"] != float64(0) || row(2)["memory_mb"] != float64(64) {
		t.Errorf("%s", mustJSON(cs))
	}
	if out["cores"] != float64(4) || out["running"] != float64(3) || out["answered"] != float64(3) {
		t.Errorf("%v", out)
	}
	for _, q := range f.queries {
		if strings.Contains(q, "stream") && q != "stream=false" {
			t.Errorf("stats asked with %q", q)
		}
	}
}

func TestDockerStatsForOneContainerAsksOnlyForIt(t *testing.T) {
	o, f := statsHost(t)
	out, err := invoke(t, o, "docker.stats", `{"container":"web"}`)
	if err != nil {
		t.Fatal(err)
	}
	if c := out["containers"].([]any)[0].(map[string]any); c["name"] != "web" || c["cpu_percent"] != float64(100) || c["memory_mb"] != float64(200) {
		t.Fatal(c)
	}
	if len(f.paths) != 1 || f.paths[0] != "/containers/web/stats" {
		t.Fatalf("%v", f.paths)
	}
	if _, err := invoke(t, o, "docker.stats", `{"container":"nope"}`); err == nil || !strings.Contains(err.Error(), "no such container") {
		t.Fatalf("%v", err)
	}
}

func TestDockerStatsCutsToTopAndSaysHowManyMore(t *testing.T) {
	o, _ := statsHost(t)
	out, err := invoke(t, o, "docker.stats", `{"top":1}`)
	if err != nil {
		t.Fatal(err)
	}
	if got := mustJSON(out["containers"]); strings.Count(got, `"name"`) != 1 || !strings.Contains(got, `"db"`) || out["more"] != float64(2) {
		t.Fatalf("%v", out)
	}
	if _, err := invoke(t, o, "docker.stats", `{"top":51}`); err == nil {
		t.Fatal("top 51 was accepted")
	}
}

func TestDockerStatsListsAContainerThatDoesNotAnswer(t *testing.T) {
	// the test's call has 5 s (like the node's tool timeout, 20 s by default): the stats calls stop a
	// second before it, so the containers that answered come back instead of a timeout error
	o, f := statsHost(t)
	f.slow["bbbb"] = statsPerCall + 2*time.Second
	delete(f.stats, "cccc")
	start := time.Now()
	out, err := invoke(t, o, "docker.stats", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	if took := time.Since(start); took > 4500*time.Millisecond {
		t.Errorf("answered after %s, too close to the call's deadline", took)
	}
	if got := mustJSON(out["containers"]); !strings.Contains(got, `"web"`) || strings.Contains(got, `"db"`) {
		t.Fatalf("%s", got)
	}
	na := mustJSON(out["no_answer"])
	if !strings.Contains(na, `{"error":"not finished: the call's time was used up","name":"db"}`) || !strings.Contains(na, `{"error":"no such container","name":"cache"}`) {
		t.Fatalf("%s", na)
	}
	if out["answered"] != float64(1) || out["running"] != float64(3) {
		t.Fatalf("%v", out)
	}
}

func TestCPUPercentNeedsAnEarlierSample(t *testing.T) {
	var s apiStats
	s.CPU.Usage.Total, s.CPU.System, s.CPU.Online = 500, 1000, 2
	if p, cores := cpuPercent(s); p != nil || cores != 2 {
		t.Fatalf("%v %d", p, cores)
	}
	s.PreCPU.System, s.PreCPU.Usage.Total = 500, 250 // 250 of 500 on 2 cores = 100%
	if p, _ := cpuPercent(s); p == nil || *p != 100 {
		t.Fatalf("%v", p)
	}
	s.CPU.Online, s.CPU.Usage.PerCPU = 0, []uint64{1, 1, 1, 1}
	if p, cores := cpuPercent(s); cores != 4 || *p != 200 {
		t.Fatalf("%v %d", *p, cores)
	}
}

func TestMemoryWithoutCacheFollowsTheDockerCLI(t *testing.T) {
	var s apiStats
	s.Memory.Usage = 1000
	if memoryWithoutCache(s) != 1000 {
		t.Fatal("no stats")
	}
	s.Memory.Stats = map[string]uint64{"inactive_file": 300}
	if memoryWithoutCache(s) != 700 {
		t.Fatal("cgroup v2")
	}
	s.Memory.Stats = map[string]uint64{"total_inactive_file": 400, "inactive_file": 300}
	if memoryWithoutCache(s) != 600 {
		t.Fatal("cgroup v1")
	}
	s.Memory.Stats = map[string]uint64{"inactive_file": 5000}
	if memoryWithoutCache(s) != 1000 {
		t.Fatal("cache larger than usage")
	}
}

func TestDockerStatsSortsByCPUWhenAsked(t *testing.T) {
	o, _ := statsHost(t)
	out, err := invoke(t, o, "docker.stats", `{"sort_by":"cpu","top":2}`)
	if err != nil {
		t.Fatal(err)
	}
	cs := out["containers"].([]any)
	if len(cs) != 2 || cs[0].(map[string]any)["name"] != "web" || cs[1].(map[string]any)["name"] != "db" || out["sorted_by"] != "cpu_percent" || out["more"] != float64(1) {
		t.Fatalf("%s", mustJSON(out))
	}
	if _, err := invoke(t, o, "docker.stats", `{"sort_by":"pids"}`); err == nil {
		t.Fatal("sort_by pids was accepted")
	}
}

// stoppedStats is Docker's answer for a container that is not running: zeros and no sample time.
const stoppedStats = `{"name":"/old","read":"0001-01-01T00:00:00Z","preread":"0001-01-01T00:00:00Z","cpu_stats":{"cpu_usage":{"total_usage":0},"system_cpu_usage":0},"precpu_stats":{"cpu_usage":{"total_usage":0}},"memory_stats":{},"pids_stats":{}}`

func TestDockerStatsNamesAStoppedContainerInsteadOfShowingZero(t *testing.T) {
	o, f := statsHost(t)
	f.stats["old"] = stoppedStats
	out, err := invoke(t, o, "docker.stats", `{"container":"old"}`)
	if err != nil {
		t.Fatal(err)
	}
	if got := mustJSON(out); got != `{"containers":[],"not_running":["old"]}` {
		t.Fatalf("%s", got)
	}
	// stopped between the list and its stats call
	f.stats["cccc"] = stoppedStats
	out, err = invoke(t, o, "docker.stats", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	if got := mustJSON(out["containers"]); strings.Contains(got, `"cache"`) || mustJSON(out["not_running"]) != `["cache"]` || out["answered"] != float64(2) {
		t.Fatalf("%s", mustJSON(out))
	}
}

// D132 rule 3: a host without Docker does not offer the Docker reads (they could only fail); a
// configured docker_host whose socket is missing still offers them, and a call says what is missing.
func TestDockerReadsAreNotOfferedOnAHostWithoutDocker(t *testing.T) {
	names := []string{"docker.ps", "docker.inspect", "docker.logs", "docker.stats", "compose.projects", "compose.logs"}
	none := NewRegistry(Options{NoDocker: true, NoSystemd: true})
	for _, n := range names {
		if _, ok := none.Get(n); ok {
			t.Errorf("%s offered on a host without Docker", n)
		}
	}
	for _, n := range []string{"system.info", "health.check", "logs.search", "inventory.snapshot"} {
		if _, ok := none.Get(n); !ok {
			t.Errorf("%s not offered on a host without Docker", n)
		}
	}
	with := NewRegistry(Options{})
	for _, n := range names {
		if _, ok := with.Get(n); !ok {
			t.Errorf("%s not offered where Docker may be", n)
		}
	}

	missing := func(string) (os.FileInfo, error) { return nil, fs.ErrNotExist }
	present := func(string) (os.FileInfo, error) { return nil, nil }
	if !DockerMissing("", missing) {
		t.Error("no docker_host and no default socket: Docker should count as missing")
	}
	if DockerMissing("", present) {
		t.Error("the default socket is there: Docker is not missing")
	}
	if DockerMissing("unix:///run/dr/docker.sock", missing) {
		t.Error("a configured docker_host (the read proxy, maybe not started yet) must stay offered")
	}

	if runtime.GOOS == "windows" {
		return // the socket error below is the Linux one (ENOENT); Windows nodes have no Docker reads
	}
	d, err := NewDocker("unix://" + filepath.Join(t.TempDir(), "none.sock"))
	if err != nil {
		t.Fatal(err)
	}
	_, _, err = d.Get(context.Background(), "/containers/json", nil)
	if err == nil || !strings.Contains(err.Error(), "Docker is not installed on this host, or its read proxy is not running") {
		t.Errorf("a missing socket should say so plainly, got %v", err)
	}
}
