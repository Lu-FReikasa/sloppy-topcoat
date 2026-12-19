package tools

import (
	"bufio"
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

// unraid.array (2026-12-19, issue 2.75): the state of an Unraid array as the web UI shows it, read from
// the files emhttp keeps under /var/local/emhttp, which a container node gets mounted read-only
// (TOPCOAT_UNRAID_EMHTTP). A slow share was a guess before: whether a parity check, a rebuild or the
// mover runs, and which disk is hot, slow or has errors, could not be read at all.
//
// var.ini also holds a CSRF token, the licence GUID and the owner of the licence: only the fields
// named below are read, nothing else of the file leaves the node.
// UNVERIFIED on real hardware: the meaning of the diskload.ini columns (taken as read and write
// bytes per second, then cumulative reads and writes) and the unit of mdResyncDb (KiB).

var unraidVarFields = map[string]string{
	"mdState": "array_state", "fsState": "filesystem_state", "mdNumDisks": "disks",
	"mdNumDisabled": "disabled", "mdNumInvalid": "invalid", "mdNumMissing": "missing",
	"mdResync": "resync_running", "mdResyncAction": "resync_action", "mdResyncPos": "resync_pos",
	"mdResyncSize": "resync_size", "mdResyncCorr": "resync_corrects", "mdResyncDt": "resync_dt",
	"mdResyncDb": "resync_db", "sbSynced": "last_check_start", "sbSynced2": "last_check_end",
	"sbSyncErrs": "last_check_errors", "sbSyncExit": "last_check_exit",
	"shareMoverActive": "mover_active", "shareMoverSchedule": "mover_schedule",
	"md_write_method": "write_method", "version": "unraid_version", "spindownDelay": "spindown_delay",
}

// what a disk's status means, for the slots a model reads wrong (live 2026-12-19: an empty second
// parity slot counts as "disabled" in var.ini and looked like a failed disk)
var unraidStatusNotes = map[string]string{
	"DISK_NP":      "no disk in this slot",
	"DISK_NP_DSBL": "no disk in this slot (an unused slot, e.g. no second parity): not a failed disk",
	"DISK_DSBL":    "disabled: the disk failed or was removed; its data is emulated from parity (slow reads)",
	"DISK_INVALID": "contents invalid: being rebuilt or emulated",
}

var unraidDiskFields = []string{
	"name", "device", "type", "status", "color", "temp", "numReads", "numWrites", "numErrors",
	"rotational", "spundown", "fsType", "fsStatus", "fsSize", "fsFree", "fsUsed", "transport",
}

// iniSections reads an emhttp ini file: key="value" lines, optional ["section"] headers.
func iniSections(path string) (map[string]map[string]string, []string, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, nil, err
	}
	defer f.Close()
	out := map[string]map[string]string{"": {}}
	order := []string{}
	cur := ""
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 64*1024), 1024*1024)
	for sc.Scan() {
		l := strings.TrimSpace(sc.Text())
		if strings.HasPrefix(l, "[") && strings.HasSuffix(l, "]") {
			cur = strings.Trim(l, `[]"`)
			out[cur] = map[string]string{}
			order = append(order, cur)
			continue
		}
		k, v, ok := strings.Cut(l, "=")
		if !ok {
			continue
		}
		out[cur][strings.TrimSpace(k)] = strings.Trim(strings.TrimSpace(v), `"`)
	}
	return out, order, sc.Err()
}

func unraidNumber(v string) any {
	if n, err := strconv.ParseInt(v, 10, 64); err == nil {
		return n
	}
	return v
}

// unraidResync is the progress of a running parity check or rebuild, or nil.
func unraidResync(arr map[string]any) map[string]any {
	pos, _ := arr["resync_pos"].(int64)
	size, _ := arr["resync_size"].(int64)
	running, _ := arr["resync_running"].(int64)
	if running == 0 && pos == 0 {
		return nil
	}
	out := map[string]any{"action": arr["resync_action"]}
	if size > 0 {
		out["percent"] = float64(int(float64(pos)/float64(size)*1000)) / 10
	}
	dt, _ := arr["resync_dt"].(int64)
	db, _ := arr["resync_db"].(int64)
	if dt > 0 {
		// emhttp's own speed: db KiB in dt seconds (as the web UI computes it)
		out["speed_mb_s"] = float64(int(float64(db)/float64(dt)/1024*10)) / 10
	}
	return out
}

func unraidArray(o Options) fn {
	return fn{
		name: "unraid.array",
		desc: "The Unraid array of this host as its web UI shows it: array state, a running parity check or rebuild with progress and speed, the last check (time, errors), whether the mover runs, and per disk its state, colour, temperature, read/write/error counts, spun down, fill level and current read/write rate. Start here when shares are slow.",
		schema: `{"type":"object","additionalProperties":false,"properties":{` +
			`"disk":{"type":"string","maxLength":32,"description":"only this disk (e.g. disk1, parity, cache)"}}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct {
				Disk string `json:"disk"`
			}
			if err := decodeInput(raw, &in); err != nil {
				return nil, err
			}
			dir := o.UnraidEmhttp
			vars, _, err := iniSections(filepath.Join(dir, "var.ini"))
			if err != nil {
				return nil, inputErr("the Unraid state cannot be read here: %v", err)
			}
			arr := map[string]any{}
			for k, name := range unraidVarFields {
				if v, ok := vars[""][k]; ok {
					arr[name] = unraidNumber(v)
				}
			}
			out := map[string]any{"array": arr}
			if r := unraidResync(arr); r != nil {
				out["resync"] = r
			}
			if mv, _, err := iniSections(filepath.Join(dir, "mover.ini")); err == nil && len(mv[""]) > 0 {
				m := map[string]any{}
				for _, k := range []string{"TotalToSecondary", "RemainToSecondary", "TotalFromSecondary", "RemainFromSecondary", "File", "Action"} {
					if v, ok := mv[""][k]; ok && v != "" {
						m[k] = unraidNumber(v)
					}
				}
				out["mover"] = m
			}
			load := map[string][2]int64{}
			if dl, _, err := iniSections(filepath.Join(dir, "diskload.ini")); err == nil {
				for dev, v := range dl[""] {
					f := strings.Fields(v)
					if len(f) >= 2 {
						r, _ := strconv.ParseInt(f[0], 10, 64)
						w, _ := strconv.ParseInt(f[1], 10, 64)
						load[dev] = [2]int64{r, w}
					}
				}
			}
			disks, order, err := iniSections(filepath.Join(dir, "disks.ini"))
			if err == nil {
				list := []any{}
				for _, sec := range order {
					d := disks[sec]
					if in.Disk != "" && !strings.EqualFold(sec, in.Disk) {
						continue
					}
					if d["device"] == "" && d["status"] == "DISK_NP" {
						continue // an empty slot
					}
					e := map[string]any{}
					for _, k := range unraidDiskFields {
						if v, ok := d[k]; ok && v != "" {
							e[k] = unraidNumber(v)
						}
					}
					if note, ok := unraidStatusNotes[d["status"]]; ok {
						e["note"] = note
					}
					if d["spundown"] == "1" {
						e["spun_down_note"] = "spun down: the first access waits a few seconds for it to spin up"
					}
					if l, ok := load[d["device"]]; ok {
						e["read_mb_s"] = float64(l[0]*10/1048576) / 10
						e["write_mb_s"] = float64(l[1]*10/1048576) / 10
					}
					list = append(list, e)
				}
				out["disks"] = list
			}
			return out, nil
		},
	}
}
