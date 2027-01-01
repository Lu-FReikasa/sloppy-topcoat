package tools

import "io/fs"

// fileDevice: on Windows another volume is reached only through a junction or a drive letter, and
// the walk enters neither, so there is nothing to tell apart.
func fileDevice(fs.FileInfo) uint64 { return 0 }
