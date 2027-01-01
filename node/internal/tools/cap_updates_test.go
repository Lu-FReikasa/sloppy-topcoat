package tools

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func updatesRoot(t *testing.T, files map[string]string) string {
	t.Helper()
	root := t.TempDir()
	for name, body := range files {
		p := filepath.Join(root, name)
		if err := os.MkdirAll(filepath.Dir(p), 0o750); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return root
}

func TestSystemUpdates(t *testing.T) {
	root := updatesRoot(t, map[string]string{
		"var/lib/dpkg/status":           "",
		"var/lib/apt/lists/x":           "",
		"etc/os-release":                "NAME=\"Debian GNU/Linux\"\nVERSION_ID=\"13\"\n",
		"proc/sys/kernel/osrelease":     "6.8.0-9-generic\n",
		"proc/driver/nvidia/version":    "x",
		"boot/vmlinuz-6.8.0-10-generic": "",
	})
	cmd := &fakeCommander{out: map[string]string{
		"apt":        "Listing...\nfoo-driver/noble-updates,noble-security 1.2-0ubuntu2 amd64 [upgradable from: 1.1-0ubuntu1]\n",
		"apt-mark":   "bar\n",
		"nvidia-smi": "NVIDIA GeForce Test, 580.10.01\n",
	}}
	o := Options{SysRoot: root, EtcRoot: filepath.Join(root, "etc"), ProcRoot: filepath.Join(root, "proc"), Commander: cmd}
	raw, err := systemUpdates(o).Invoke(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	got := string(raw)
	for _, want := range []string{
		`"name":"foo-driver","version":"1.2-0ubuntu2","from":"1.1-0ubuntu1"`,
		`"data":["bar"]`, `"reason":"newer_kernel"`, `"version":"580.10.01"`,
		`"distro":"Debian 13"`, `"lists_updated_at"`,
	} {
		if !strings.Contains(got, want) {
			t.Errorf("missing %s in %s", want, got)
		}
	}
	var out map[string]any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
}

func TestSystemUpdatesOnlyOnTheAptHost(t *testing.T) {
	host := updatesRoot(t, map[string]string{"var/lib/dpkg/status": ""})
	container := updatesRoot(t, map[string]string{"var/lib/dpkg/status": "", ".dockerenv": ""})
	if !(Options{SysRoot: host}).offersUpdates() {
		t.Error("an apt host should offer system.updates")
	}
	for name, o := range map[string]Options{
		"container":   {SysRoot: container},
		"host mounts": {SysRoot: host, HostProc: "/host/proc"},
		"no dpkg":     {SysRoot: t.TempDir()},
	} {
		if o.offersUpdates() {
			t.Errorf("%s: should not offer system.updates", name)
		}
	}
}

func TestRebootDueFollowsAPinnedKernel(t *testing.T) {
	base := map[string]string{
		"proc/sys/kernel/osrelease":   "6.1.0-2-pve\n",
		"boot/vmlinuz-6.2.0-1-pve":    "",
		"etc/kernel/proxmox-boot-pin": "6.1.0-2-pve\n",
	}
	due := func(files map[string]string) map[string]any {
		root := updatesRoot(t, files)
		return rebootDue(Options{SysRoot: root, EtcRoot: filepath.Join(root, "etc"), ProcRoot: filepath.Join(root, "proc")})
	}
	if got := due(base); got["required"] != false {
		t.Errorf("pinned to the running kernel: %v", got)
	}
	base["etc/kernel/next-boot-pin"] = "6.2.0-1-pve\n"
	if got := due(base); got["reason"] != "pinned_kernel" {
		t.Errorf("another kernel pinned for the next boot: %v", got)
	}
}
