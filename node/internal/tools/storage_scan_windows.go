package tools

import (
	"io/fs"
	"syscall"
)

// fileDevice: on Windows another volume is reached only through a junction or a drive letter, and
// the walk enters neither, so there is nothing to tell apart.
func fileDevice(fs.FileInfo) uint64 { return 0 }

// remoteOnly: a cloud or offline placeholder (OneDrive and the like). Its attributes are offline,
// recall on open or recall on data access; opening it would fetch the content.
func remoteOnly(info fs.FileInfo) bool {
	a, ok := info.Sys().(*syscall.Win32FileAttributeData)
	return ok && a.FileAttributes&(0x1000|0x40000|0x400000) != 0
}
