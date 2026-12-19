package tools

import (
	"context"
	"encoding/json"
	"io"
	"time"
)

// disk.throughput (2026-12-19, issue 2.75): how fast this host reads one file of a released folder,
// as a share client would. "The shares are slow" could not be measured before; this reads one
// file from the start, bounded in bytes and in time, and reports MB/s. It reads only (the same
// checked open as files.read) and writes nothing. A file read a moment ago comes from the page
// cache and is far faster than the disk: the answer says so when the speed suggests it.

const (
	throughputDefaultMB, throughputMaxMB = 256, 1024
	throughputMaxSeconds                 = 20
	// faster than any spinning disk or SATA link of a home server: most likely the page cache
	throughputCacheMBs = 1500
)

func diskThroughput(o Options) fn {
	return fn{
		name: "disk.throughput",
		desc: "Measure how fast this host reads one file of a released folder (MB/s), bounded to max_mb (default 256, at most 1024) and 20 seconds. Pick a large file nobody read just now (a video): a cached file is far faster than the disk. Reads only.",
		schema: `{"type":"object","additionalProperties":false,"required":["path"],"properties":{` +
			`"path":{"type":"string","maxLength":1024,"description":"a large file inside a released folder"},` +
			`"max_mb":{"type":"integer","minimum":16,"maximum":1024,"description":"read at most this many MB (default 256)"}}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct {
				Path  string `json:"path"`
				MaxMB int    `json:"max_mb"`
			}
			if err := decodeInput(raw, &in); err != nil {
				return nil, err
			}
			if in.MaxMB == 0 {
				in.MaxMB = throughputDefaultMB
			}
			if in.MaxMB < 16 || in.MaxMB > throughputMaxMB {
				return nil, inputErr("max_mb must be 16..1024")
			}
			r, err := o.resolveRead(in.Path)
			if err != nil {
				return nil, err
			}
			f, st, err := o.openChecked(r, false)
			if err != nil {
				return nil, err
			}
			defer f.Close() //nolint:errcheck // read-only
			limit := int64(in.MaxMB) << 20
			deadline := time.Now().Add(throughputMaxSeconds * time.Second)
			buf := make([]byte, 4<<20)
			var n int64
			start := time.Now()
			for n < limit && time.Now().Before(deadline) {
				if ctx.Err() != nil {
					return nil, ctx.Err()
				}
				k, err := f.Read(buf[:min(int64(len(buf)), limit-n)])
				n += int64(k)
				if err == io.EOF {
					break
				}
				if err != nil {
					return nil, inputErr("reading stopped: %s", fsReason(err))
				}
			}
			secs := time.Since(start).Seconds()
			if secs <= 0 {
				secs = 0.001
			}
			mbs := float64(n) / 1048576 / secs
			out := map[string]any{
				"path": in.Path, "file_mb": st.Size() >> 20, "read_mb": n >> 20,
				"seconds": float64(int(secs*100)) / 100, "mb_per_s": float64(int(mbs*10)) / 10,
			}
			if n < limit && n < st.Size() {
				out["note"] = "stopped at the time limit"
			}
			if n < 64<<20 {
				out["warning"] = "less than 64 MB read: the number says little; pick a larger file"
			}
			if mbs > throughputCacheMBs {
				out["warning"] = "faster than a disk can read: the file was most likely in the page cache; pick another file"
			}
			return out, nil
		},
	}
}
