package tools

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

// The tools of issue 2.75 (2026-12-19): the Unraid array, the read speed of a released file and the
// internet speed test.

func TestUnraidArrayReadsTheStateAndNeverTheSecretsOfVarIni(t *testing.T) {
	dir := t.TempDir()
	put := func(name, text string) {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	put("var.ini", "version=\"7.2.3\"\nmdState=\"STARTED\"\nfsState=\"Started\"\nmdNumDisks=\"5\"\n"+
		"mdResync=\"1000\"\nmdResyncPos=\"250\"\nmdResyncSize=\"1000\"\nmdResyncAction=\"check P\"\n"+
		"mdResyncDt=\"10\"\nmdResyncDb=\"1310720\"\nsbSyncErrs=\"0\"\nshareMoverActive=\"no\"\n"+
		"csrf_token=\"ABCDEF0123\"\nregGUID=\"0781-5571\"\nregTo=\"owner@example.lan\"\n")
	put("disks.ini", "[\"parity\"]\nname=\"parity\"\ndevice=\"sdb\"\nstatus=\"DISK_OK\"\ntemp=\"34\"\nnumErrors=\"0\"\n"+
		"[\"disk1\"]\nname=\"disk1\"\ndevice=\"sdc\"\nstatus=\"DISK_OK\"\ntemp=\"41\"\nnumErrors=\"3\"\nfsFree=\"100\"\n"+
		"[\"disk2\"]\nname=\"disk2\"\ndevice=\"\"\nstatus=\"DISK_NP\"\n"+
		"[\"parity2\"]\nname=\"parity2\"\ndevice=\"\"\nstatus=\"DISK_NP_DSBL\"\nspundown=\"0\"\n")
	put("diskload.ini", "sdc=104857600 0 10 20\nsdb=0 0 1 2\n")
	put("mover.ini", "")

	if _, ok := NewRegistry(Options{}).Get("unraid.array"); ok {
		t.Fatal("unraid.array is offered on a host without the emhttp folder")
	}
	out, err := invoke(t, Options{UnraidEmhttp: dir}, "unraid.array", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	raw := mustJSON(out)
	for _, secret := range []string{"ABCDEF0123", "0781-5571", "owner@example.lan"} {
		if strings.Contains(raw, secret) {
			t.Fatalf("var.ini's %q left the node: %s", secret, raw)
		}
	}
	arr := out["array"].(map[string]any)
	if arr["array_state"] != "STARTED" || arr["disks"] != float64(5) {
		t.Fatalf("array: %v", arr)
	}
	rs := out["resync"].(map[string]any)
	if rs["percent"] != float64(25) || rs["action"] != "check P" || rs["speed_mb_s"] != float64(128) {
		t.Fatalf("resync: %v", rs)
	}
	disks := out["disks"].([]any)
	if len(disks) != 3 { // the empty data slot is left out, the unused parity slot is named
		t.Fatalf("disks: %v", disks)
	}
	if p2 := disks[2].(map[string]any); !strings.Contains(p2["note"].(string), "not a failed disk") {
		t.Fatalf("parity2: %v", p2)
	}
	d1 := disks[1].(map[string]any)
	if d1["numErrors"] != float64(3) || d1["read_mb_s"] != float64(100) {
		t.Fatalf("disk1: %v", d1)
	}
	one, err := invoke(t, Options{UnraidEmhttp: dir}, "unraid.array", `{"disk":"parity"}`)
	if err != nil || len(one["disks"].([]any)) != 1 {
		t.Fatalf("one disk: %v %v", one, err)
	}
}

func TestDiskThroughputReadsOnlyInsideAReleasedFolder(t *testing.T) {
	root := longTempDir(t)
	big := filepath.Join(root, "video.mkv")
	if err := os.WriteFile(big, make([]byte, 20<<20), 0o600); err != nil {
		t.Fatal(err)
	}
	o := Options{ReadRoots: []string{root}}
	out, err := invoke(t, o, "disk.throughput", `{"path":`+strconv.Quote(big)+`,"max_mb":16}`)
	if err != nil {
		t.Fatal(err)
	}
	if out["read_mb"] != float64(16) || out["mb_per_s"].(float64) <= 0 {
		t.Fatalf("throughput: %v", out)
	}
	if _, err := invoke(t, o, "disk.throughput", `{"path":"/etc/hostname"}`); err == nil {
		t.Fatal("a file outside the released folder was read")
	}
	if _, err := invoke(t, o, "disk.throughput", `{"path":`+strconv.Quote(big)+`,"max_mb":4096}`); err == nil {
		t.Fatal("max_mb above 1024 was taken")
	}
}

func TestNetSpeedMeasuresAgainstItsFixedEndpointOnly(t *testing.T) {
	var ups int
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/__down":
			n, _ := strconv.Atoi(r.URL.Query().Get("bytes"))
			_, _ = w.Write(make([]byte, n))
		case "/__up":
			ups++
			// an upload over loopback can take less than one tick of the Windows clock (about 0.5 ms):
			// it would count as 0 ms, and nothing measured is no speed
			time.Sleep(5 * time.Millisecond)
			w.WriteHeader(http.StatusOK)
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()
	if _, ok := NewRegistry(Options{}).Get("net.speed"); ok {
		t.Fatal("net.speed is offered without the switch")
	}
	o := Options{SpeedTest: "cloudflare", SpeedBase: srv.URL, SpeedClient: srv.Client()}
	if _, err := invoke(t, o, "net.speed", `{"host":"example.com"}`); err == nil {
		t.Fatal("the caller named a host")
	}
	out, err := invoke(t, o, "net.speed", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	if out["download_mbit_s"].(float64) <= 0 || out["upload_mbit_s"] == nil || ups != 2 { // a small upload, then one of the size the line can carry
		t.Fatalf("speed: %v (uploads %d)", out, ups)
	}
}

func TestNetSpeedReportsARefusedTransferAsAnErrorNotASpeed(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/__down" && r.URL.Query().Get("bytes") == "0" {
			return // the pings pass, the transfers do not
		}
		w.WriteHeader(http.StatusTooManyRequests)
	}))
	defer srv.Close()
	out, err := invoke(t, Options{SpeedTest: "cloudflare", SpeedBase: srv.URL, SpeedClient: srv.Client()}, "net.speed", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	if out["upload_mbit_s"] != nil || out["download_mbit_s"] != nil || out["upload_error"] == nil || out["download_error"] == nil {
		t.Fatalf("speed: %v", out)
	}
}
