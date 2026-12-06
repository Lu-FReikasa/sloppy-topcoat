package tools

import (
	"fmt"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

// Diagnosing a whole-PC crash on Windows (#541): the system_crash preset of windows.events, the
// structured fields (EventData) of the crash, hang and hardware events, and the shaping of the crash
// dump list that windows.system reads. UNVERIFIED on real hardware: provider names, event ids and
// EventData names are Microsoft's documented ones; written and tested against a fake PowerShell.

// systemCrashGroups: one group per provider, each with the ids that matter for a crash. The GPU
// drivers' own providers have no id list: every event of theirs is about the driver.
var systemCrashGroups = []eventGroup{
	{"Microsoft-Windows-Kernel-Power", []int{41}},                // rebooted without a clean shutdown
	{"EventLog", []int{6008}},                                    // the previous shutdown was unexpected
	{"Microsoft-Windows-WER-SystemErrorReporting", []int{1001}},  // "rebooted from a bugcheck"; shown as BugCheck
	{"BugCheck", []int{1001}},                                    // the same record on older systems
	{"Microsoft-Windows-WHEA-Logger", []int{17, 18, 19, 20, 47}}, // hardware errors: PCIe, CPU, memory
	{"Display", []int{4101}},                                     // display driver stopped responding (TDR)
	{"nvlddmkm", nil},                                            // NVIDIA's driver
	{"amdkmdag", nil},                                            // AMD's driver
	{"volmgr", []int{161, 162}},                                  // crash dump failed / written
}

// eventField is one EventData field that is passed on: src is its name in the event (#0, #1 ... for
// a field without a name), out the name in the answer.
type eventField struct{ src, out string }

func same(names ...string) []eventField {
	f := make([]eventField, 0, len(names))
	for _, n := range names {
		f = append(f, eventField{n, n})
	}
	return f
}

var (
	kernelPowerFields = same("BugcheckCode", "BugcheckParameter1", "BugcheckParameter2", "BugcheckParameter3", "BugcheckParameter4",
		"SleepInProgress", "PowerButtonTimestamp", "LongPowerButtonPressDetected", "ConnectedStandbyInProgress", "Checkpoint")
	bugcheckFields = []eventField{{"param1", "bugcheck"}, {"#0", "bugcheck"}, {"param2", "dump_file"}, {"#1", "dump_file"}, {"param3", "report_id"}, {"#2", "report_id"}}
	wheaFields     = same("ErrorSource", "ErrorType", "ApicId", "MCABank", "MciStat", "MciAddr", "TransactionType", "MemHierarchyLvl",
		"RequestType", "OperationType", "Segment", "Bus", "Device", "Function", "VendorID", "DeviceID", "PhysicalAddress", "Node", "Card", "Module", "Bank", "Row", "Column", "Rank")
)

// eventDataFields is the allow list "provider/id" -> fields. Nothing else of an event's EventData
// is read: no raw hardware records, no fields of other events.
var eventDataFields = func() map[string][]eventField {
	m := map[string][]eventField{
		"Microsoft-Windows-Kernel-Power/41":               kernelPowerFields,
		"EventLog/6008":                                   {{"#0", "last_alive_time"}, {"#1", "last_alive_date"}},
		"Microsoft-Windows-WER-SystemErrorReporting/1001": bugcheckFields,
		"BugCheck/1001":                                   bugcheckFields,
		"Display/4101":                                    {{"#0", "driver"}},
	}
	for _, id := range []int{17, 18, 19, 20, 47} {
		m[fmt.Sprintf("Microsoft-Windows-WHEA-Logger/%d", id)] = wheaFields
	}
	return m
}()

// eventDataEnv is TC_DATA: "provider/id:name,name;..." in a fixed order.
func eventDataEnv() string {
	keys := make([]string, 0, len(eventDataFields))
	for k := range eventDataFields {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	parts := make([]string, 0, len(keys))
	for _, k := range keys {
		names := make([]string, 0, len(eventDataFields[k]))
		for _, f := range eventDataFields[k] {
			names = append(names, f.src)
		}
		parts = append(parts, k+":"+strings.Join(names, ","))
	}
	return strings.Join(parts, ";")
}

// bugcheckNames: the stop codes a crashing desktop PC shows most. The 0x10000000 bit of a code
// (0x1000007E) marks the same check in its extended form.
var bugcheckNames = map[uint64]string{
	0x0A: "IRQL_NOT_LESS_OR_EQUAL", 0x19: "BAD_POOL_HEADER", 0x1A: "MEMORY_MANAGEMENT", 0x1E: "KMODE_EXCEPTION_NOT_HANDLED",
	0x3B: "SYSTEM_SERVICE_EXCEPTION", 0x50: "PAGE_FAULT_IN_NONPAGED_AREA", 0x7E: "SYSTEM_THREAD_EXCEPTION_NOT_HANDLED",
	0x7F: "UNEXPECTED_KERNEL_MODE_TRAP", 0x9F: "DRIVER_POWER_STATE_FAILURE", 0xC2: "BAD_POOL_CALLER",
	0xD1: "DRIVER_IRQL_NOT_LESS_OR_EQUAL", 0xEF: "CRITICAL_PROCESS_DIED", 0x101: "CLOCK_WATCHDOG_TIMEOUT",
	0x116: "VIDEO_TDR_FAILURE", 0x117: "VIDEO_TDR_TIMEOUT_DETECTED", 0x119: "VIDEO_SCHEDULER_INTERNAL_ERROR",
	0x124: "WHEA_UNCORRECTABLE_ERROR", 0x133: "DPC_WATCHDOG_VIOLATION", 0x139: "KERNEL_SECURITY_CHECK_FAILURE",
	0x154: "UNEXPECTED_STORE_EXCEPTION",
}

func bugcheckName(code uint64) string {
	if n, ok := bugcheckNames[code]; ok {
		return n
	}
	if code&0x10000000 != 0 {
		return bugcheckNames[code&^0x10000000]
	}
	return ""
}

// parseCode reads a decimal (Kernel-Power) or 0x-hex (BugCheck) number.
func parseCode(s string) (uint64, bool) {
	s = strings.TrimSpace(s)
	if h, ok := strings.CutPrefix(strings.ToLower(s), "0x"); ok {
		v, err := strconv.ParseUint(h, 16, 64)
		return v, err == nil
	}
	if v, err := strconv.ParseUint(s, 10, 64); err == nil {
		return v, true
	}
	// a parameter written as a signed 64-bit number
	v, err := strconv.ParseInt(s, 10, 64)
	return uint64(v), err == nil //nolint:gosec // the bits of a 64-bit parameter, not a size
}

func hexCode(v uint64) string { return fmt.Sprintf("0x%X", v) }

var firstHex = regexp.MustCompile(`^\s*(0x[0-9A-Fa-f]{1,16})`)

// shapeEvents turns each event's raw data (as the script read it) into the allowed, named fields
// and adds the bugcheck code as hex and by name; an event without such fields has no data key.
func shapeEvents(v any) any {
	list, ok := v.([]any)
	if !ok {
		return v
	}
	for _, it := range list {
		ev, ok := it.(map[string]any)
		if !ok {
			continue
		}
		raw, _ := ev["data"].(map[string]any)
		delete(ev, "data")
		if len(raw) == 0 {
			continue
		}
		provider, _ := ev["ProviderName"].(string)
		id, _ := ev["Id"].(float64)
		fields := eventDataFields[fmt.Sprintf("%s/%d", provider, int(id))]
		data := map[string]any{}
		for _, f := range fields {
			if s, ok := raw[f.src].(string); ok {
				if _, done := data[f.out]; !done {
					data[f.out] = s
				}
			}
		}
		addBugcheck(data)
		if len(data) > 0 {
			ev["data"] = data
		}
	}
	return v
}

func addBugcheck(data map[string]any) {
	var code uint64
	var ok bool
	if s, has := data["BugcheckCode"].(string); has {
		if code, ok = parseCode(s); ok {
			data["BugcheckCode"] = code
		}
		for i := 1; i <= 4; i++ {
			k := fmt.Sprintf("BugcheckParameter%d", i)
			if p, has := data[k].(string); has {
				if n, ok := parseCode(p); ok {
					data[k] = hexCode(n)
				}
			}
		}
	} else if s, has := data["bugcheck"].(string); has { // "0x0000007e (0xffffffffc0000005, ...)"
		if m := firstHex.FindStringSubmatch(s); m != nil {
			code, ok = parseCode(m[1])
		}
	}
	for _, k := range []string{"SleepInProgress", "LongPowerButtonPressDetected", "ConnectedStandbyInProgress"} {
		if s, has := data[k].(string); has {
			if b, err := strconv.ParseBool(s); err == nil {
				data[k] = b
			}
		}
	}
	if !ok || code == 0 { // 0: no blue screen was recorded
		return
	}
	data["bugcheck_hex"] = hexCode(code)
	if n := bugcheckName(code); n != "" {
		data["bugcheck_name"] = n
	}
}

// dumpTypes are the values of CrashControl\CrashDumpEnabled.
var dumpTypes = map[float64]string{0: "none", 1: "complete", 2: "kernel", 3: "small (minidump)", 7: "automatic"}

// shapeSystem names the dump type and says in words what a dump status means, so that a folder the
// node may not read is never taken for "no dumps".
func shapeSystem(v any) any {
	sys, ok := v.(map[string]any)
	if !ok {
		return v
	}
	cd, ok := sys["crash_dumps"].(map[string]any)
	if !ok {
		return v
	}
	if set, ok := cd["settings"].(map[string]any); ok {
		if n, ok := set["CrashDumpEnabled"].(float64); ok {
			if t, ok := dumpTypes[n]; ok {
				set["dump_type"] = t
			}
			if n == 0 {
				cd["note"] = "Windows is set to write no crash dump (CrashDumpEnabled 0)."
			}
		}
	}
	for key, what := range map[string]string{"minidump": "folder", "memory_dmp": "file"} {
		d, ok := cd[key].(map[string]any)
		if !ok {
			continue
		}
		path, _ := d["path"].(string)
		switch d["status"] {
		case "not_readable":
			d["note"] = fmt.Sprintf("The node's service account may not read the %s %s, so whether crash dumps exist is unknown: this is not \"no dumps\". "+
				"Check it as an administrator on the PC.", what, path)
		case "missing":
			if key == "minidump" {
				d["note"] = "The minidump folder does not exist: Windows has written no minidump since it was set up or the folder was cleaned."
			} else {
				d["note"] = "There is no full or kernel memory dump file."
			}
		}
	}
	return v
}
