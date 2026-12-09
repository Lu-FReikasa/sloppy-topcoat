package modelrunner

import (
	"os"
	"strconv"
	"strings"
)

// memory reads the part's memory limit and use: the container's cgroup (v2, else v1) where it has a limit,
// else the machine's /proc/meminfo. The node fits models into this, not into the host's RAM: with
// the host's /proc it would plan for memory the container may not use. Without a limit ("max")
// the machine's figures are all there is. UNVERIFIED on real hardware.
func memory() (limitMB, usedMB int64) {
	return memoryFrom("/sys/fs/cgroup", "/proc/meminfo")
}

func memoryFrom(cgroup, meminfo string) (limitMB, usedMB int64) {
	// cgroup v2, then v1 (its "no limit" is a number near 2^63)
	for _, f := range [][3]string{
		{"/memory.max", "/memory.current", "inactive_file"},
		{"/memory/memory.limit_in_bytes", "/memory/memory.usage_in_bytes", "total_inactive_file"},
	} {
		lim, cur, ok := readPair(cgroup+f[0], cgroup+f[1])
		if !ok || lim <= 0 || lim >= 1<<60 {
			continue
		}
		// page cache the kernel can drop at once does not count (as `docker stats` does it)
		stat := cgroup + "/memory.stat"
		if strings.HasPrefix(f[0], "/memory/") {
			stat = cgroup + "/memory/memory.stat"
		}
		if st, err := os.ReadFile(stat); err == nil {
			for _, line := range strings.Split(string(st), "\n") {
				if fl := strings.Fields(line); len(fl) == 2 && fl[0] == f[2] {
					if v, err := strconv.ParseInt(fl[1], 10, 64); err == nil && v <= cur {
						cur -= v
					}
				}
			}
		}
		return lim >> 20, cur >> 20
	}
	raw, err := os.ReadFile(meminfo)
	if err != nil {
		return 0, 0
	}
	var total, avail int64
	for _, line := range strings.Split(string(raw), "\n") {
		f := strings.Fields(line)
		if len(f) < 2 {
			continue
		}
		v, err := strconv.ParseInt(f[1], 10, 64)
		if err != nil {
			continue
		}
		switch f[0] {
		case "MemTotal:":
			total = v >> 10
		case "MemAvailable:":
			avail = v >> 10
		}
	}
	return total, max(total-avail, 0)
}

func readPair(a, b string) (int64, int64, bool) {
	ra, err1 := os.ReadFile(a)
	rb, err2 := os.ReadFile(b)
	if err1 != nil || err2 != nil {
		return 0, 0, false
	}
	x, e1 := strconv.ParseInt(strings.TrimSpace(string(ra)), 10, 64)
	y, e2 := strconv.ParseInt(strings.TrimSpace(string(rb)), 10, 64)
	return x, y, e1 == nil && e2 == nil
}
