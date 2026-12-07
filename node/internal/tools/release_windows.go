//go:build windows

package tools

import (
	"os"
	"path/filepath"
	"strings"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

// platformFixedVolume reports whether the drive of p is a local fixed disk: not a mapped network
// drive, not removable, not a RAM disk or CD. A subst drive is refused by the caller's resolved
// path (it resolves to its target). UNVERIFIED on real hardware.
func platformFixedVolume(p string) bool {
	if len(p) < 2 || p[1] != ':' {
		return false
	}
	root, err := windows.UTF16PtrFromString(strings.ToUpper(p[:1]) + `:\`)
	if err != nil {
		return false
	}
	return windows.GetDriveType(root) == windows.DRIVE_FIXED
}

// platformSystemRoot is the Windows folder (%SystemRoot%, from the system, not the environment of
// the call). "" when it cannot be told: releases are then refused.
func platformSystemRoot() string {
	if d, err := windows.GetWindowsDirectory(); err == nil {
		return d
	}
	return ""
}

// platformProfilesDir is the folder that holds the user profiles, as Windows names it in its
// profile list (not a fixed C:\Users). "" when it cannot be read: releases are then refused.
// UNVERIFIED on real hardware.
func platformProfilesDir() string {
	k, err := registry.OpenKey(registry.LOCAL_MACHINE, `SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList`, registry.QUERY_VALUE|registry.WOW64_64KEY)
	if err != nil {
		return ""
	}
	defer k.Close() //nolint:errcheck // read-only
	v, _, err := k.GetStringValue("ProfilesDirectory")
	if err != nil || v == "" {
		return ""
	}
	x, err := registry.ExpandString(v)
	if err != nil || len(x) < 3 || x[1] != ':' {
		return ""
	}
	return x
}

func evalOr(p string) string {
	if r, err := filepath.EvalSymlinks(p); err == nil {
		return r
	}
	return p
}

// linkCount is the number of hard links of an open file (GetFileInformationByHandle). A file
// whose count cannot be read counts as linked: it is refused under a release.
func linkCount(f *os.File, _ os.FileInfo) uint32 {
	var info windows.ByHandleFileInformation
	if err := windows.GetFileInformationByHandle(windows.Handle(f.Fd()), &info); err != nil {
		return 2
	}
	return info.NumberOfLinks
}
