package tools

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestSystemCrashPresetAsksEachCrashProviderForItsOwnIDs(t *testing.T) {
	ps := &fakePS{out: `[]`}
	if _, err := winCall(t, ps, "windows.events", `{"preset":"system_crash","since":"3d"}`); err != nil {
		t.Fatal(err)
	}
	if ps.env["TC_LOG"] != "System" || ps.env["TC_LEVELS"] != "1,2,3,4" || ps.env["TC_IDS"] != "" || ps.env["TC_PROVIDER"] != "" {
		t.Errorf("system_crash: %v", ps.env)
	}
	groups := map[string]string{}
	for _, g := range strings.Split(ps.env["TC_GROUPS"], ";") {
		p, ids, _ := strings.Cut(g, "=")
		groups[p] = ids
	}
	for p, ids := range map[string]string{
		"Microsoft-Windows-Kernel-Power":             "41",
		"EventLog":                                   "6008",
		"Microsoft-Windows-WER-SystemErrorReporting": "1001",
		"BugCheck":                                   "1001",
		"Microsoft-Windows-WHEA-Logger":              "17,18,19,20,47",
		"Display":                                    "4101",
		"nvlddmkm":                                   "", // the GPU drivers: every event of theirs
		"amdkmdag":                                   "",
		"volmgr":                                     "161,162",
	} {
		got, ok := groups[p]
		if !ok || got != ids {
			t.Errorf("%s: ids %q (present %v), want %q", p, got, ok, ids)
		}
	}
	if strings.Contains(ps.script, "WHEA") || strings.Contains(ps.script, "nvlddmkm") {
		t.Error("a preset's names ended up inside the script text")
	}
	// the script skips providers the machine lacks, one query per provider
	if !strings.Contains(ps.script, "-ListProvider $p") || !strings.Contains(ps.script, "foreach($f in $q)") {
		t.Error("the per-provider queries are missing")
	}
	if _, err := winCall(t, ps, "windows.events", `{"preset":"system_crash","provider":"volmgr"}`); err == nil {
		t.Error("system_crash with a provider was accepted")
	}
}

func TestEventDataAllowListReachesTheScriptAsEnvironment(t *testing.T) {
	ps := &fakePS{out: `[]`}
	if _, err := winCall(t, ps, "windows.events", `{"limit":5}`); err != nil {
		t.Fatal(err)
	}
	d := ps.env["TC_DATA"]
	for _, want := range []string{"Microsoft-Windows-Kernel-Power/41:BugcheckCode,BugcheckParameter1,", "EventLog/6008:#0,#1", "Microsoft-Windows-WHEA-Logger/19:"} {
		if !strings.Contains(d, want) {
			t.Errorf("TC_DATA lacks %q: %s", want, d)
		}
	}
	if strings.Contains(d, "RawData") || strings.Contains(ps.script, "BugcheckCode") {
		t.Error("raw hardware records are asked for, or the allow list is in the script text")
	}
}

func TestCrashEventsGetNamedFieldsAndTheBugcheckCode(t *testing.T) {
	// the real case: a blue screen while gaming, Kernel-Power 41 with 0x1000007E and P1 0xC0000005
	ps := &fakePS{out: `[
	 {"time":"2026-12-01T21:14:03+01:00","Id":41,"ProviderName":"Microsoft-Windows-Kernel-Power","LevelDisplayName":"Critical","message":"The system has rebooted without cleanly shutting down first.",
	  "data":{"BugcheckCode":"268435582","BugcheckParameter1":"3221225477","BugcheckParameter2":"18446735291452365116","BugcheckParameter3":"0","BugcheckParameter4":"-1",
	          "SleepInProgress":"0","LongPowerButtonPressDetected":"false","RawData":"DEADBEEF"}},
	 {"time":"2026-12-01T21:14:20+01:00","Id":1001,"ProviderName":"Microsoft-Windows-WER-SystemErrorReporting","LevelDisplayName":"Error","message":"The computer has rebooted from a bugcheck.",
	  "data":{"param1":"0x0000007e (0xffffffffc0000005, 0xfffff8012a3b4c5d, 0xffff8a0b1c2d3e40, 0xffff8a0b1c2d3680)","param2":"C:\\Windows\\MEMORY.DMP","param3":"abc-1"}},
	 {"time":"2026-12-01T21:14:00+01:00","Id":6008,"ProviderName":"EventLog","LevelDisplayName":"Error","message":"The previous system shutdown at 21:12:51 on 01.12.2026 was unexpected.",
	  "data":{"#0":"21:12:51","#1":"01.12.2026"}},
	 {"time":"2026-11-30T10:00:00+01:00","Id":41,"ProviderName":"Microsoft-Windows-Kernel-Power","LevelDisplayName":"Critical","message":"x","data":{"BugcheckCode":"0","SleepInProgress":"1"}},
	 {"time":"2026-11-30T09:00:00+01:00","Id":7036,"ProviderName":"Service Control Manager","LevelDisplayName":"Information","message":"y","data":{"param1":"leak"}},
	 {"time":"2026-11-30T08:00:00+01:00","Id":4101,"ProviderName":"Display","LevelDisplayName":"Warning","message":"z","data":null}
	]`}
	out, err := winCall(t, ps, "windows.events", `{"preset":"system_crash"}`)
	if err != nil {
		t.Fatal(err)
	}
	evs, _ := out["data"].([]any)
	if len(evs) != 6 {
		t.Fatalf("want 6 events, got %v", out)
	}
	ev := func(i int) map[string]any { return evs[i].(map[string]any) }
	data := func(i int) map[string]any { d, _ := ev(i)["data"].(map[string]any); return d }

	kp := data(0)
	if kp["BugcheckCode"] != float64(268435582) || kp["bugcheck_hex"] != "0x1000007E" || kp["bugcheck_name"] != "SYSTEM_THREAD_EXCEPTION_NOT_HANDLED" {
		t.Errorf("Kernel-Power bugcheck: %v", kp)
	}
	if kp["BugcheckParameter1"] != "0xC0000005" || kp["BugcheckParameter2"] != "0xFFFFF80338AE193C" || kp["BugcheckParameter4"] != "0xFFFFFFFFFFFFFFFF" {
		t.Errorf("parameters as hex: %v", kp)
	}
	if kp["LongPowerButtonPressDetected"] != false || kp["SleepInProgress"] != false {
		t.Errorf("flags: %v", kp)
	}
	if _, ok := kp["RawData"]; ok {
		t.Error("a field outside the allow list was passed on")
	}
	if ev(0)["message"] != "The system has rebooted without cleanly shutting down first." || ev(0)["LevelDisplayName"] != "Critical" {
		t.Errorf("the existing fields changed: %v", ev(0))
	}

	bc := data(1)
	if bc["bugcheck_hex"] != "0x7E" || bc["bugcheck_name"] != "SYSTEM_THREAD_EXCEPTION_NOT_HANDLED" || bc["dump_file"] != `C:\Windows\MEMORY.DMP` || bc["report_id"] != "abc-1" {
		t.Errorf("BugCheck 1001: %v", bc)
	}
	if el := data(2); el["last_alive_time"] != "21:12:51" || el["last_alive_date"] != "01.12.2026" {
		t.Errorf("EventLog 6008 fields by place: %v", el)
	}
	// code 0: no blue screen recorded, so no hex or name that would suggest one
	if hang := data(3); hang["BugcheckCode"] != float64(0) || hang["bugcheck_hex"] != nil || hang["SleepInProgress"] != true {
		t.Errorf("a hang: %v", hang)
	}
	for _, i := range []int{4, 5} {
		if _, ok := ev(i)["data"]; ok {
			t.Errorf("event %d: data of an event outside the allow list (or none) was kept: %v", i, ev(i))
		}
	}
}

func TestBugcheckNames(t *testing.T) {
	for code, want := range map[uint64]string{
		0x116: "VIDEO_TDR_FAILURE", 0x117: "VIDEO_TDR_TIMEOUT_DETECTED", 0x124: "WHEA_UNCORRECTABLE_ERROR", 0x3B: "SYSTEM_SERVICE_EXCEPTION",
		0x1A: "MEMORY_MANAGEMENT", 0xD1: "DRIVER_IRQL_NOT_LESS_OR_EQUAL", 0x133: "DPC_WATCHDOG_VIOLATION", 0x1000007E: "SYSTEM_THREAD_EXCEPTION_NOT_HANDLED",
		0x1000008E: "", 0x12345: "",
	} {
		if got := bugcheckName(code); got != want {
			t.Errorf("%#x: %q, want %q", code, got, want)
		}
	}
	data := map[string]any{"BugcheckCode": "4660"} // 0x1234, a code without a name
	addBugcheck(data)
	if data["bugcheck_hex"] != "0x1234" || data["bugcheck_name"] != nil {
		t.Errorf("unnamed code: %v", data)
	}
}

func TestAnUnreadableDumpFolderIsNotNoDumps(t *testing.T) {
	ps := &fakePS{out: `{"os":"Windows 11","crash_dumps":{"settings":{"CrashDumpEnabled":7,"AutoReboot":1},
	  "minidump":{"path":"C:\\Windows\\Minidump","status":"not_readable"},
	  "memory_dmp":{"path":"C:\\Windows\\MEMORY.DMP","status":"ok","time":"2026-12-01T21:13:50+01:00","size_mb":1890}}}`}
	out, err := winCall(t, ps, "windows.system", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	cd := out["data"].(map[string]any)["crash_dumps"].(map[string]any)
	if cd["settings"].(map[string]any)["dump_type"] != "automatic" {
		t.Errorf("dump type: %v", cd["settings"])
	}
	md := cd["minidump"].(map[string]any)
	note, _ := md["note"].(string)
	if !strings.Contains(note, `not "no dumps"`) || !strings.Contains(note, `C:\Windows\Minidump`) || md["status"] != "not_readable" {
		t.Errorf("an unreadable folder must say so: %v", md)
	}
	if full := cd["memory_dmp"].(map[string]any); full["note"] != nil || full["size_mb"] != float64(1890) {
		t.Errorf("a readable dump: %v", full)
	}

	ps.out = `{"crash_dumps":{"settings":{"CrashDumpEnabled":0},"minidump":{"path":"C:\\Windows\\Minidump","status":"missing"},
	  "memory_dmp":{"path":"C:\\Windows\\MEMORY.DMP","status":"missing"}}}`
	out, _ = winCall(t, ps, "windows.system", `{}`)
	b, _ := json.Marshal(out)
	for _, want := range []string{"write no crash dump", "minidump folder does not exist", "no full or kernel memory dump"} {
		if !strings.Contains(string(b), want) {
			t.Errorf("missing %q in %s", want, b)
		}
	}
	// a section the account may not read at all stays {error}, as in every windows.* answer
	ps.out = `{"os":"Windows 11","crash_dumps":{"error":"Access denied"}}`
	if out, _ = winCall(t, ps, "windows.system", `{}`); out["data"].(map[string]any)["crash_dumps"].(map[string]any)["error"] != "Access denied" {
		t.Errorf("section error lost: %v", out)
	}
}

func TestDumpListReadsOnlyMetadata(t *testing.T) {
	for _, w := range winCaps {
		if w.name != "windows.system" {
			continue
		}
		for _, bad := range []string{"Get-Content", "ReadAllBytes", "Open(", "Copy-Item"} {
			if strings.Contains(w.script, bad) {
				t.Errorf("windows.system reads file contents: %s", bad)
			}
		}
		if !strings.Contains(w.script, "-Filter '*.dmp'") {
			t.Error("the minidump list must be limited to *.dmp")
		}
	}
}
