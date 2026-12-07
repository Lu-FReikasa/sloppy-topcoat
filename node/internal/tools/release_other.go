//go:build !windows

package tools

import (
	"os"
	"path/filepath"
	"syscall"
)

// On a non-Windows node there is no drive type, no Windows folder and no profile list; Linux
// releases use releaseNeverLinux instead (they come after the Windows build).
func platformFixedVolume(string) bool { return true }
func platformSystemRoot() string      { return "" }
func platformProfilesDir() string     { return "" }

func evalOr(p string) string {
	if r, err := filepath.EvalSymlinks(p); err == nil {
		return r
	}
	return p
}

// linkCount is the number of hard links of an open file (1 where it cannot be told).
func linkCount(f *os.File, st os.FileInfo) uint32 {
	if s, ok := st.Sys().(*syscall.Stat_t); ok {
		return uint32(s.Nlink) //nolint:gosec // a link count fits
	}
	return 1
}
