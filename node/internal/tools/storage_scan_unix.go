//go:build !windows

package tools

import (
	"io/fs"
	"syscall"
)

// fileDevice names the file system an entry lies on, so a walk does not wander into /proc or into
// another disk mounted below its root.
func fileDevice(info fs.FileInfo) uint64 {
	if st, ok := info.Sys().(*syscall.Stat_t); ok {
		return uint64(st.Dev) //nolint:unconvert // Dev is not uint64 on every unix
	}
	return 0
}

// remoteOnly: whether a file's content is not on this machine. Unix has no such mark.
func remoteOnly(fs.FileInfo) bool { return false }
