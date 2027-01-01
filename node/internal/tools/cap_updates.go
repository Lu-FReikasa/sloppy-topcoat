package tools

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"

	"topcoat/node/internal/providers/capability"
)

// system.updates: what an apt machine would install next, and what runs now where that matters (the
// NVIDIA driver, the kernel). It only reads: `apt list` and `apt-mark showhold` on the package lists
// the machine already has (never `apt update`, which needs root and changes state), a few files and
// nvidia-smi. The age of those lists goes with the answer: "no updates" from a week-old list says
// little.

const maxUpdatePackages = 500

type updatePackage struct {
	Name    string `json:"name"`
	Version string `json:"version"`
	From    string `json:"from"`
	Suite   string `json:"suite,omitempty"`
}

type updateDriver struct {
	GPU     string `json:"gpu"`
	Version string `json:"version"`
}

// aptLine is one line of `apt list --upgradable`.
var aptLine = regexp.MustCompile(`^([a-z0-9][a-z0-9+.\-]*)/(\S+) (\S+) \S+ \[upgradable from: ([^\]]+)\]$`)

func (o Options) sys(path string) string {
	return filepath.Join(o.SysRoot, path)
}

// offersUpdates is true on a Linux machine with dpkg, for a node that runs on that machine itself.
// A container node would report the packages of its own image, so it does not offer the capability.
func (o Options) offersUpdates() bool {
	if o.SysRoot == "" || o.HostProc != "" {
		return false
	}
	for _, marker := range []string{".dockerenv", "run/.containerenv"} {
		if _, err := os.Stat(o.sys(marker)); err == nil {
			return false
		}
	}
	_, err := os.Stat(o.sys("var/lib/dpkg/status"))
	return err == nil
}

func systemUpdates(o Options) capability.Capability {
	return fn{
		name:   "system.updates",
		desc:   "Pending updates of this apt machine: every upgradable package with the installed and the new version, held packages, whether a reboot is due, the NVIDIA driver version, and when the package lists were last refreshed. Reads only the lists the machine already has; it refreshes and installs nothing.",
		schema: `{"type":"object","additionalProperties":false,"properties":{}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct{}
			if err := decodeInput(raw, &in); err != nil {
				return nil, err
			}
			out := map[string]any{
				"taken_at": o.now().UTC().Format("2006-01-02T15:04:05Z"),
				"packages": aptUpgradable(ctx, o),
				"held":     aptHeld(ctx, o),
				"reboot":   rebootDue(o),
				"drivers":  nvidiaDrivers(ctx, o),
			}
			if t, err := readText(o.etc() + "/os-release"); err == nil {
				out["distro"] = osRelease(t)
			}
			if t, err := readText(o.proc() + "/sys/kernel/osrelease"); err == nil {
				out["kernel"] = strings.TrimSpace(t)
			}
			if at, ok := listsRefreshed(o); ok {
				out["lists_updated_at"] = at.UTC().Format("2006-01-02T15:04:05Z")
			}
			return out, nil
		},
	}
}

// osRelease is the distribution's name and release ("Ubuntu 24.04"), without the point release.
func osRelease(text string) string {
	values := map[string]string{}
	for _, l := range strings.Split(text, "\n") {
		if k, v, ok := strings.Cut(l, "="); ok {
			values[k] = strings.Trim(strings.TrimSpace(v), `"`)
		}
	}
	name, _, _ := strings.Cut(values["NAME"], " ")
	return strings.TrimSpace(name + " " + values["VERSION_ID"])
}

// listsRefreshed is the newest sign of a successful `apt update`. The list files themselves carry
// the server's time stamps, so the folder and apt's own stamp are asked instead.
func listsRefreshed(o Options) (time.Time, bool) {
	var newest time.Time
	for _, p := range []string{"var/lib/apt/periodic/update-success-stamp", "var/lib/apt/lists"} {
		if st, err := os.Stat(o.sys(p)); err == nil && st.ModTime().After(newest) {
			newest = st.ModTime()
		}
	}
	return newest, !newest.IsZero()
}

func aptUpgradable(ctx context.Context, o Options) section {
	text, err := o.Commander.Run(ctx, "apt", "list", "--upgradable")
	if err != nil {
		return failed(err)
	}
	list, total := []updatePackage{}, 0
	sc := bufio.NewScanner(bytes.NewReader(text))
	for sc.Scan() {
		m := aptLine.FindStringSubmatch(strings.TrimSpace(sc.Text()))
		if m == nil {
			continue
		}
		total++
		if len(list) < maxUpdatePackages {
			list = append(list, updatePackage{Name: m[1], Suite: m[2], Version: m[3], From: m[4]})
		}
	}
	return section{OK: true, Data: list, Total: total, Truncated: total > len(list)}
}

func aptHeld(ctx context.Context, o Options) section {
	text, err := o.Commander.Run(ctx, "apt-mark", "showhold")
	if err != nil {
		return failed(err)
	}
	held := strings.Fields(string(text))
	total := len(held)
	if total > maxUpdatePackages {
		held = held[:maxUpdatePackages]
	}
	return section{OK: true, Data: held, Total: total, Truncated: total > len(held)}
}

// nvidiaDrivers asks nvidia-smi where the NVIDIA kernel module is loaded; elsewhere the list is
// empty.
func nvidiaDrivers(ctx context.Context, o Options) section {
	if _, err := os.Stat(o.proc() + "/driver/nvidia/version"); err != nil {
		return section{OK: true, Data: []updateDriver{}}
	}
	text, err := o.Commander.Run(ctx, "nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader")
	if err != nil {
		return failed(err)
	}
	list := []updateDriver{}
	for _, l := range strings.Split(string(text), "\n") {
		if name, version, ok := strings.Cut(l, ","); ok {
			list = append(list, updateDriver{GPU: strings.TrimSpace(name), Version: strings.TrimSpace(version)})
		}
	}
	return section{OK: true, Data: list, Total: len(list)}
}

// rebootDue reads Ubuntu's flag file. Debian and Proxmox write none, so a kernel in /boot that is
// newer than the running one of the same flavor counts too.
func rebootDue(o Options) map[string]any {
	if _, err := os.Stat(o.sys("run/reboot-required")); err == nil {
		return map[string]any{"required": true, "reason": "flag"}
	}
	running, err := readText(o.proc() + "/sys/kernel/osrelease")
	if err == nil {
		running = strings.TrimSpace(running)
		// a pinned kernel is what Proxmox boots, however many newer ones /boot holds
		if pinned := pinnedKernel(o); pinned != "" {
			if pinned != running {
				return map[string]any{"required": true, "reason": "pinned_kernel"}
			}
			return map[string]any{"required": false}
		}
		images, _ := filepath.Glob(o.sys("boot/vmlinuz-*"))
		for _, image := range images {
			v := strings.TrimPrefix(filepath.Base(image), "vmlinuz-")
			if kernelFlavor(v) == kernelFlavor(running) && newerVersion(v, running) {
				return map[string]any{"required": true, "reason": "newer_kernel"}
			}
		}
	}
	return map[string]any{"required": false}
}

// pinnedKernel is the release Proxmox was told to boot next (once, then for good), or "".
func pinnedKernel(o Options) string {
	for _, name := range []string{"next-boot-pin", "proxmox-boot-pin"} {
		if t, err := readText(o.etc() + "/kernel/" + name); err == nil && strings.TrimSpace(t) != "" {
			return strings.TrimSpace(t)
		}
	}
	return ""
}

var versionPart = regexp.MustCompile(`\d+|[a-z]+`)

// kernelFlavor is the word a kernel release ends with ("generic", "pve", "amd64").
func kernelFlavor(v string) string {
	return v[strings.LastIndex(v, "-")+1:]
}

// newerVersion compares the numbers of two kernel releases from left to right.
func newerVersion(a, b string) bool {
	x, y := versionPart.FindAllString(a, -1), versionPart.FindAllString(b, -1)
	for i := 0; i < len(x) && i < len(y); i++ {
		n, errA := strconv.Atoi(x[i])
		m, errB := strconv.Atoi(y[i])
		if errA != nil || errB != nil {
			continue
		}
		if n != m {
			return n > m
		}
	}
	return len(x) > len(y)
}
