package tools

// The tree behind storage.scan: sizes, counts and ages of everything below one scan root. It holds
// one entry per directory (never one per file, so a drive with millions of files stays small) and
// reads no file content (storage_dup.go does, to compare). Links and junctions are counted as entries and never followed, and the
// walk stays on the file system of its root.

import (
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"sync/atomic"
	"time"
)

// scanTopPerDir is how many of its largest files a directory remembers. The largest files below any
// folder are then found in the tree without a second walk. Files below scanTopMinSize are not
// remembered: they are not what fills a disk, and remembering them would cost memory.
const (
	scanTopPerDir  = 20
	scanTopMinSize = 10 << 20
)

type storageFile struct {
	name     string
	size     int64
	modified time.Time
}

type scanDir struct {
	size, files int64 // everything below, this directory included
	newest      time.Time
	top         []storageFile // its own largest files, largest first
	dirs        map[string]*scanDir
}

type scanCounts struct{ files, unreadable, otherFS atomic.Int64 }

// walkStorage builds the tree below path. dev is the file system of the scan root.
func walkStorage(path string, dev uint64, c *scanCounts) *scanDir {
	d := &scanDir{}
	entries, err := os.ReadDir(path)
	if err != nil {
		c.unreadable.Add(1) // what could be read before the error is still counted
	}
	for _, e := range entries {
		info, err := e.Info()
		if err != nil {
			continue // gone since the listing
		}
		if entryKind(info.Mode()) != "dir" {
			d.addFile(storageFile{name: e.Name(), size: fileSize(info), modified: info.ModTime()})
			c.files.Add(1)
			continue
		}
		if fileDevice(info) != dev {
			c.otherFS.Add(1)
			continue
		}
		sub := walkStorage(filepath.Join(path, e.Name()), dev, c)
		if d.dirs == nil {
			d.dirs = map[string]*scanDir{}
		}
		d.dirs[e.Name()] = sub
		d.size += sub.size
		d.files += sub.files
		d.seen(sub.newest)
	}
	return d
}

// entryKind is "dir", "file" or "link": anything that is not a plain directory or file (a symlink,
// a junction, a socket) is never entered and has no size.
func entryKind(m fs.FileMode) string {
	switch {
	case m.IsDir():
		return "dir"
	case m.IsRegular():
		return "file"
	}
	return "link"
}

func fileSize(info fs.FileInfo) int64 {
	if !info.Mode().IsRegular() {
		return 0
	}
	return info.Size()
}

func (d *scanDir) seen(t time.Time) {
	if t.After(d.newest) {
		d.newest = t
	}
}

func (d *scanDir) addFile(f storageFile) {
	d.size += f.size
	d.files++
	d.seen(f.modified)
	if f.size < scanTopMinSize {
		return
	}
	i, _ := slices.BinarySearchFunc(d.top, f.size, func(a storageFile, size int64) int {
		if a.size >= size {
			return -1
		}
		return 1
	})
	if i < scanTopPerDir {
		d.top = slices.Insert(d.top, i, f)
		if len(d.top) > scanTopPerDir {
			d.top = d.top[:scanTopPerDir]
		}
	}
}

// largest collects the n largest files at or below d; prefix is d's path below the asked folder.
func (d *scanDir) largest(prefix string, n int, into []storageFile) []storageFile {
	for _, f := range d.top {
		into = append(into, storageFile{name: filepath.Join(prefix, f.name), size: f.size, modified: f.modified})
	}
	for name, sub := range d.dirs {
		into = sub.largest(filepath.Join(prefix, name), n, into)
		if len(into) > 4*n {
			into = biggest(into, n)
		}
	}
	return biggest(into, n)
}

func biggest(files []storageFile, n int) []storageFile {
	slices.SortFunc(files, func(a, b storageFile) int {
		switch {
		case a.size != b.size:
			if a.size > b.size {
				return -1
			}
			return 1
		case a.name < b.name:
			return -1
		}
		return 1
	})
	return files[:min(n, len(files))]
}
