package modelrunner

import (
	"os"
	"strconv"
	"strings"
)

// memory reads the part's memory limit and use: the container's cgroup (v2) where it has a limit,
// else the machine's /proc/meminfo. The node fits models into this, not into the host's RAM: with
// the host's /proc it would plan for memory the container may not use. Without a limit ("max")
// the machine's figures are all there is. UNVERIFIED on real hardware.
func memory() (limitMB, usedMB int64) {
	return memoryFrom("/sys/fs/cgroup", "/proc/meminfo")
}

func memoryFrom(cgroup, meminfo string) (limitMB, usedMB int64) {
	maxRaw, err1 := os.ReadFile(cgroup + "/memory.max")
	curRaw, err2 := os.ReadFile(cgroup + "/memory.current")
	if err1 == nil && err2 == nil {
		lim, lerr := strconv.ParseInt(strings.TrimSpace(string(maxRaw)), 10, 64)
		cur, cerr := strconv.ParseInt(strings.TrimSpace(string(curRaw)), 10, 64)
		if lerr == nil && cerr == nil && lim > 0 {
			// page cache the kernel can drop at once does not count (as `docker stats` does it)
			if st, err := os.ReadFile(cgroup + "/memory.stat"); err == nil {
				for _, line := range strings.Split(string(st), "\n") {
					if f := strings.Fields(line); len(f) == 2 && f[0] == "inactive_file" {
						if v, err := strconv.ParseInt(f[1], 10, 64); err == nil && v <= cur {
							cur -= v
						}
					}
				}
			}
			return lim >> 20, cur >> 20
		}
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
