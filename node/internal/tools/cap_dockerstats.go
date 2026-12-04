package tools

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/url"
	"sort"
	"strings"
	"time"

	"topcoat/node/internal/providers/capability"
)

// docker.stats (#390, D132 section 5): one snapshot of CPU, memory, I/O and PIDs per container.
// Docker's stats?stream=false waits for a second CPU sample (about 1-2 s per container), so the
// calls run at most statsWidth at a time, each with its own time limit, inside one budget for the
// whole call; a container that does not answer in time is listed under no_answer, never dropped.
const (
	statsWidth      = 3
	statsPerCall    = 5 * time.Second
	statsBudget     = 20 * time.Second
	statsTopDefault = 10
	statsTopMax     = 50
)

type apiCPUStats struct {
	Usage struct {
		Total  uint64   `json:"total_usage"`
		PerCPU []uint64 `json:"percpu_usage"`
	} `json:"cpu_usage"`
	System uint64 `json:"system_cpu_usage"`
	Online uint32 `json:"online_cpus"`
}

// apiStats is the part of GET /containers/<ref>/stats?stream=false the capability reads (the
// read proxy passes on nothing else, readproxy.statsFields).
type apiStats struct {
	Name   string      `json:"name"`
	Read   string      `json:"read"`
	CPU    apiCPUStats `json:"cpu_stats"`
	PreCPU apiCPUStats `json:"precpu_stats"`
	Memory struct {
		Usage uint64            `json:"usage"`
		Limit uint64            `json:"limit"`
		Stats map[string]uint64 `json:"stats"`
	} `json:"memory_stats"`
	Networks map[string]struct {
		Rx uint64 `json:"rx_bytes"`
		Tx uint64 `json:"tx_bytes"`
	} `json:"networks"`
	Blkio struct {
		IO []struct {
			Op    string `json:"op"`
			Value uint64 `json:"value"`
		} `json:"io_service_bytes_recursive"`
	} `json:"blkio_stats"`
	Pids struct {
		Current uint64 `json:"current"`
	} `json:"pids_stats"`
}

type containerStats struct {
	Name          string   `json:"name"`
	CPUPercent    *float64 `json:"cpu_percent,omitempty"`
	MemoryMB      float64  `json:"memory_mb"`
	MemoryLimitMB float64  `json:"memory_limit_mb,omitempty"`
	NetRxMB       float64  `json:"net_rx_mb"`
	NetTxMB       float64  `json:"net_tx_mb"`
	BlockReadMB   float64  `json:"block_read_mb"`
	BlockWriteMB  float64  `json:"block_write_mb"`
	PIDs          uint64   `json:"pids"`
	cores         uint32
}

// cpuPercent is what `docker stats` shows: the container's share of the host's CPU time between
// the two samples, times the number of CPUs, so 100 is one full core and 400 is four. nil where
// Docker gave no earlier sample (a container that just started).
func cpuPercent(s apiStats) (*float64, uint32) {
	cores := s.CPU.Online
	if cores == 0 {
		cores = uint32(len(s.CPU.Usage.PerCPU)) //nolint:gosec // a CPU count fits
	}
	if s.PreCPU.System == 0 || s.CPU.System <= s.PreCPU.System || s.CPU.Usage.Total < s.PreCPU.Usage.Total {
		return nil, cores
	}
	cpu := float64(s.CPU.Usage.Total - s.PreCPU.Usage.Total)
	sys := float64(s.CPU.System - s.PreCPU.System)
	p := round1(cpu / sys * float64(cores) * 100)
	return &p, cores
}

// memoryWithoutCache is what `docker stats` shows: usage minus the inactive page cache, which the
// kernel gives back when it needs the memory (cgroup v1 total_inactive_file, v2 inactive_file).
func memoryWithoutCache(s apiStats) uint64 {
	u := s.Memory.Usage
	if v, ok := s.Memory.Stats["total_inactive_file"]; ok && v < u {
		return u - v
	}
	if v, ok := s.Memory.Stats["inactive_file"]; ok && v < u {
		return u - v
	}
	return u
}

func mb(b uint64) float64 { return round1(float64(b) / (1 << 20)) }

func round1(f float64) float64 { return math.Round(f*10) / 10 }

func statsOf(name string, s apiStats) containerStats {
	c := containerStats{Name: name, MemoryMB: mb(memoryWithoutCache(s)), PIDs: s.Pids.Current}
	c.CPUPercent, c.cores = cpuPercent(s)
	if s.Memory.Limit > 0 {
		c.MemoryLimitMB = mb(s.Memory.Limit)
	}
	var rx, tx, rd, wr uint64
	for _, n := range s.Networks {
		rx += n.Rx
		tx += n.Tx
	}
	for _, e := range s.Blkio.IO {
		switch strings.ToLower(e.Op) {
		case "read":
			rd += e.Value
		case "write":
			wr += e.Value
		}
	}
	c.NetRxMB, c.NetTxMB, c.BlockReadMB, c.BlockWriteMB = mb(rx), mb(tx), mb(rd), mb(wr)
	return c
}

// notRunning says whether Docker answered for a container that is not running: it then sends one
// answer with all counters zero and no sample time ("0001-01-01T00:00:00Z").
func notRunning(s apiStats) bool {
	return strings.HasPrefix(s.Read, "0001-")
}

func readStats(parent context.Context, d DockerAPI, ref string) (apiStats, error) {
	var s apiStats
	ctx, cancel := context.WithTimeout(parent, statsPerCall)
	defer cancel()
	body, _, err := d.Get(ctx, "/containers/"+ref+"/stats", url.Values{"stream": {"false"}})
	if err != nil {
		if parent.Err() != nil {
			return s, errors.New("not finished: the call's time was used up")
		}
		if ctx.Err() != nil {
			return s, fmt.Errorf("no answer within %s", statsPerCall)
		}
		return s, err
	}
	if err := json.Unmarshal(body, &s); err != nil {
		return s, fmt.Errorf("the Docker API answered something unexpected: %w", err)
	}
	return s, nil
}

func dockerStats(o Options) capability.Capability {
	return fn{
		name: "docker.stats",
		desc: "CPU and memory per running container right now (one snapshot, like `docker stats --no-stream`), sorted by memory, the top N. " +
			"cpu_percent: share of the host's CPU over about one second, where 100 means one full core (it can exceed 100; cores says how many there are). " +
			"memory_mb: memory in use without the page cache the kernel can take back (as docker stats shows it); memory_limit_mb is the container's limit, or the host's RAM when it has none. " +
			"net_rx_mb/net_tx_mb and block_read_mb/block_write_mb are totals since the container started; pids is its process count. " +
			"sort_by cpu for the question which container uses the most CPU. Each container takes 1-2 s, so ask for one container when you know which one; a container that does not answer in time is listed under no_answer, one that is not running under not_running. Memory of virtual machines and of programs outside containers: system.memory.",
		schema: `{"type":"object","additionalProperties":false,"properties":{` +
			`"container":{"type":"string","maxLength":128,"pattern":"^[A-Za-z0-9][A-Za-z0-9_.-]*$","description":"only this container (name or ID): the fast way"},` +
			`"top":{"type":"integer","minimum":1,"maximum":50,"description":"how many containers to show, largest first (default 10)"},` +
			`"sort_by":{"type":"string","enum":["memory","cpu"],"description":"memory_mb (default) or cpu_percent, largest first"}}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct {
				Container string `json:"container"`
				Top       int    `json:"top"`
				SortBy    string `json:"sort_by"`
			}
			if err := decodeInput(raw, &in); err != nil {
				return nil, err
			}
			top := in.Top
			if top == 0 {
				top = statsTopDefault
			}
			if top < 1 || top > statsTopMax {
				return nil, inputErr("top must be 1 to %d", statsTopMax)
			}
			if in.SortBy != "" && in.SortBy != "memory" && in.SortBy != "cpu" {
				return nil, inputErr("sort_by must be memory or cpu")
			}
			d, err := o.docker()
			if err != nil {
				return nil, err
			}
			if in.Container != "" {
				if err := checkContainer(in.Container); err != nil {
					return nil, err
				}
				s, err := readStats(ctx, d, in.Container)
				if err != nil {
					return nil, err
				}
				c := statsOf(strings.TrimPrefix(s.Name, "/"), s)
				if c.Name == "" {
					c.Name = in.Container
				}
				if notRunning(s) {
					// Docker answers with zeros for a stopped container: no figures, not "0 MB"
					return map[string]any{"containers": []containerStats{}, "not_running": []string{c.Name}}, nil
				}
				return map[string]any{"containers": []containerStats{c}, "cores": c.cores}, nil
			}
			return allStats(ctx, d, top, in.SortBy == "cpu")
		},
	}
}

// statsTime is the time the stats calls may take: statsBudget, but never past the call's own deadline
// (the node's tool timeout, 20 s by default) less a second to send the answer, so the containers that
// did answer are returned instead of a timeout error.
func statsTime(ctx context.Context) time.Duration {
	t := statsBudget
	if dl, ok := ctx.Deadline(); ok {
		if left := time.Until(dl) - time.Second; left < t {
			t = left
		}
	}
	return t
}

// allStats reads every running container (at most maxContainers), statsWidth at a time, within
// statsTime, and returns the top by memory (or by CPU).
func allStats(ctx context.Context, d DockerAPI, top int, byCPU bool) (map[string]any, error) {
	list, err := listContainers(ctx, d, false)
	if err != nil {
		return nil, err
	}
	sort.Slice(list, func(i, j int) bool { return trimName(list[i].Names) < trimName(list[j].Names) })
	if len(list) > maxContainers {
		list = list[:maxContainers]
	}
	budget, cancel := context.WithTimeout(ctx, statsTime(ctx))
	defer cancel()
	got := make([]*containerStats, len(list))
	why := make([]string, len(list))
	stopped := make([]bool, len(list))
	parallel(len(list), statsWidth, func(i int) {
		if budget.Err() != nil {
			why[i] = "not asked: the call's time was used up"
			return
		}
		s, err := readStats(budget, d, list[i].ID)
		if err != nil {
			why[i] = err.Error()
			return
		}
		if notRunning(s) {
			stopped[i] = true // stopped between the list and the stats call
			return
		}
		c := statsOf(trimName(list[i].Names), s)
		got[i] = &c
	})
	var shown []containerStats
	var noAnswer []map[string]string
	var gone []string
	var cores uint32
	for i, c := range got {
		if stopped[i] {
			gone = append(gone, trimName(list[i].Names))
			continue
		}
		if c == nil {
			noAnswer = append(noAnswer, map[string]string{"name": trimName(list[i].Names), "error": why[i]})
			continue
		}
		shown = append(shown, *c)
		if c.cores > cores {
			cores = c.cores
		}
	}
	sortBy := "memory_mb"
	if byCPU {
		sortBy = "cpu_percent"
		// a container without a CPU figure (no earlier sample) comes last
		cpu := func(c containerStats) float64 {
			if c.CPUPercent == nil {
				return -1
			}
			return *c.CPUPercent
		}
		sort.SliceStable(shown, func(i, j int) bool { return cpu(shown[i]) > cpu(shown[j]) })
	} else {
		sort.SliceStable(shown, func(i, j int) bool { return shown[i].MemoryMB > shown[j].MemoryMB })
	}
	total := len(shown)
	if len(shown) > top {
		shown = shown[:top]
	}
	if shown == nil {
		shown = []containerStats{}
	}
	out := map[string]any{"containers": shown, "running": len(list), "answered": total, "sorted_by": sortBy, "cores": cores}
	if total > len(shown) {
		out["more"] = total - len(shown) // smaller ones; ask with a larger top
	}
	if len(noAnswer) > 0 {
		out["no_answer"] = noAnswer
	}
	if len(gone) > 0 {
		out["not_running"] = gone
	}
	return out, nil
}
