package jail

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"syscall"

	"golang.org/x/sys/unix"
)

// systemPaths is what any program needs; everything else of the host is absent.
var systemPaths = []string{
	"/usr", "/bin", "/sbin", "/lib", "/lib64", "/sys",
	"/etc/passwd", "/etc/group", "/etc/hosts", "/etc/resolv.conf", "/etc/nsswitch.conf", "/etc/localtime",
	"/etc/ssl", "/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/os-release", "/etc/unraid-version",
	// the sockets of the proxy parts, and the cleaned host snapshot (D132 section 3)
	"/run/topcoat", "/var/local/topcoat/snapshot",
}

var devices = []string{"/dev/null", "/dev/zero", "/dev/random", "/dev/urandom"}

type bind struct {
	path     string
	readOnly bool
}

// Enter replaces this process with argv inside the jail; it returns only on an error. The process
// keeps its pid. Needs root.
//
// UNVERIFIED on real hardware (Unraid).
func Enter(s Spec, argv, env []string) error {
	if len(argv) == 0 || !filepath.IsAbs(argv[0]) {
		return errors.New("jail: the program must be an absolute path")
	}
	// the namespace belongs to this thread; the exec at the end carries it over
	runtime.LockOSThread()
	if err := unix.Unshare(unix.CLONE_NEWNS); err != nil {
		return fmt.Errorf("jail: new mount namespace: %w", err)
	}
	// private: nothing mounted here reaches the host, and nothing mounted later on the host
	// appears here with write access
	if err := unix.Mount("", "/", "", unix.MS_REC|unix.MS_PRIVATE, ""); err != nil {
		return fmt.Errorf("jail: private mounts: %w", err)
	}
	if err := build(s); err != nil {
		return err
	}
	if err := unix.Setgroups(s.Groups); err != nil {
		return fmt.Errorf("jail: groups: %w", err)
	}
	if err := syscall.Setgid(s.GID); err != nil {
		return fmt.Errorf("jail: gid: %w", err)
	}
	if err := syscall.Setuid(s.UID); err != nil {
		return fmt.Errorf("jail: uid: %w", err)
	}
	if err := unix.Prctl(unix.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0); err != nil {
		return fmt.Errorf("jail: no_new_privs: %w", err)
	}
	// group-writable and world-writable as the other files of a media share are
	unix.Umask(0)
	return unix.Exec(argv[0], argv, env)
}

const stage = "/tmp"

// build makes a new root on a tmpfs and moves the process into it.
func build(s Spec) error {
	binds := []bind{{s.Data, false}}
	for _, p := range s.Read {
		binds = append(binds, bind{p, true})
	}
	for _, p := range s.Write {
		binds = append(binds, bind{p, false})
	}
	// parents first, so a writable folder lands on top of the read-only one around it
	slices.SortStableFunc(binds, func(a, b bind) int { return strings.Count(a.path, "/") - strings.Count(b.path, "/") })

	// open every source before the staging tmpfs covers /tmp
	type source struct {
		bind
		fd  int
		dir bool
	}
	var sources []source
	add := func(b bind, optional bool) error {
		real, err := filepath.EvalSymlinks(b.path)
		if optional && errors.Is(err, fs.ErrNotExist) {
			return nil
		}
		if err != nil {
			return fmt.Errorf("jail: %s: %w", b.path, err)
		}
		if !optional && real != b.path {
			return fmt.Errorf("jail: %s leads through a link to %s", b.path, real)
		}
		fd, err := unix.Open(real, unix.O_PATH|unix.O_CLOEXEC, 0)
		if err != nil {
			return fmt.Errorf("jail: %s: %w", b.path, err)
		}
		var st unix.Stat_t
		if err := unix.Fstat(fd, &st); err != nil {
			return err
		}
		sources = append(sources, source{b, fd, st.Mode&unix.S_IFMT == unix.S_IFDIR})
		return nil
	}
	links := map[string]string{}
	for _, p := range systemPaths {
		// /bin -> usr/bin on merged systems: keep the link
		if to, err := os.Readlink(p); err == nil && !strings.HasPrefix(p, "/etc/") {
			links[p] = to
			continue
		}
		if err := add(bind{p, true}, true); err != nil {
			return err
		}
	}
	for _, p := range devices {
		if err := add(bind{p, false}, false); err != nil {
			return err
		}
	}
	if err := add(bind{"/proc", false}, false); err != nil {
		return err
	}
	for _, b := range binds {
		if err := add(b, false); err != nil {
			return err
		}
	}

	if err := unix.Mount("tmpfs", stage, "tmpfs", unix.MS_NOSUID|unix.MS_NODEV, "mode=0755,size=1m"); err != nil {
		return fmt.Errorf("jail: new root: %w", err)
	}
	for p, to := range links {
		if err := os.Symlink(to, stage+p); err != nil {
			return err
		}
	}
	// /tmp of the jail comes before the binds, which may lie below it
	if err := os.Mkdir(stage+"/tmp", 0o755); err != nil { //nolint:gosec // a mount point the jailed user has to pass through
		return err
	}
	if err := unix.Mount("tmpfs", stage+"/tmp", "tmpfs", unix.MS_NOSUID|unix.MS_NODEV, "mode=1777,size=256m"); err != nil {
		return fmt.Errorf("jail: /tmp: %w", err)
	}
	for _, src := range sources {
		target := stage + src.path
		if err := mountPoint(target, src.dir); err != nil {
			return fmt.Errorf("jail: %s: %w", src.path, err)
		}
		from := fmt.Sprintf("/proc/self/fd/%d", src.fd)
		if err := unix.Mount(from, target, "", unix.MS_BIND|unix.MS_REC, ""); err != nil {
			return fmt.Errorf("jail: %s: %w", src.path, err)
		}
		attr := unix.MountAttr{Attr_set: unix.MOUNT_ATTR_NOSUID}
		if !strings.HasPrefix(src.path, "/dev/") {
			attr.Attr_set |= unix.MOUNT_ATTR_NODEV
		}
		if src.readOnly {
			attr.Attr_set |= unix.MOUNT_ATTR_RDONLY
		}
		// recursive, so a disk or dataset below the folder is read-only too
		if err := unix.MountSetattr(-1, target, unix.AT_RECURSIVE, &attr); err != nil {
			return fmt.Errorf("jail: %s: %w", src.path, err)
		}
	}
	root := unix.MountAttr{Attr_set: unix.MOUNT_ATTR_RDONLY}
	if err := unix.MountSetattr(-1, stage, 0, &root); err != nil {
		return fmt.Errorf("jail: new root: %w", err)
	}
	// move and chroot, not pivot_root: Unraid's root is the initramfs, which cannot be pivoted
	if err := unix.Chdir(stage); err != nil {
		return err
	}
	if err := unix.Mount(".", "/", "", unix.MS_MOVE, ""); err != nil {
		return fmt.Errorf("jail: move root: %w", err)
	}
	if err := unix.Chroot("."); err != nil {
		return fmt.Errorf("jail: chroot: %w", err)
	}
	return unix.Chdir("/")
}

// mountPoint creates the folder or empty file a bind lands on. Below a folder that is already
// bound read-only it must exist.
func mountPoint(p string, dir bool) error {
	if _, err := os.Lstat(p); err == nil {
		return nil
	}
	if dir {
		return os.MkdirAll(p, 0o755) //nolint:gosec // a mount point the jailed user has to pass through
	}
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil { //nolint:gosec // a mount point the jailed user has to pass through
		return err
	}
	f, err := os.OpenFile(p, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o644) //nolint:gosec // a mount point the jailed user has to pass through
	if err != nil {
		return err
	}
	return f.Close()
}
