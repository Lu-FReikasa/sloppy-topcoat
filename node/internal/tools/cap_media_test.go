package tools

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
)

// two films that differ only in which subtitle track is the default, as a remux often leaves them
const probeOriginal = `{"streams":[
 {"index":0,"codec_type":"video","codec_name":"hevc","profile":"Main 10","level":153,"pix_fmt":"yuv420p10le","width":3840,"height":2160,"color_transfer":"smpte2084","r_frame_rate":"24000/1001","disposition":{"default":1},"tags":{"language":"ger"},"side_data_list":[{"side_data_type":"DOVI configuration record","dv_profile":7,"dv_bl_signal_compatibility_id":6,"el_present_flag":1}]},
 {"index":1,"codec_type":"audio","codec_name":"dts","profile":"DTS","channels":6,"channel_layout":"5.1(side)","sample_rate":"48000","disposition":{"default":1},"tags":{"language":"ger","title":"German DTS 5.1"}},
 {"index":2,"codec_type":"subtitle","codec_name":"hdmv_pgs_subtitle","disposition":{"default":1},"tags":{"language":"ger","title":"German Forced"}},
 {"index":3,"codec_type":"subtitle","codec_name":"subrip","disposition":{},"tags":{"language":"ger","title":"German Forced"}},
 {"index":4,"codec_type":"video","codec_name":"mjpeg","disposition":{"attached_pic":1},"tags":{"filename":"cover.jpg","mimetype":"image/jpeg"}}],
 "format":{"format_name":"matroska,webm","duration":"8108.8","size":"69050942359","bit_rate":"68124374","tags":{"title":"Some.Film.2160p","encoder":"libebml v1.4.4"}}}`

const probeRemux = `{"streams":[
 {"index":0,"codec_type":"video","codec_name":"hevc","profile":"Main 10","level":153,"pix_fmt":"yuv420p10le","width":3840,"height":2160,"color_transfer":"smpte2084","r_frame_rate":"24000/1001","disposition":{"default":1},"tags":{"language":"ger"},"side_data_list":[{"side_data_type":"DOVI configuration record","dv_profile":7,"dv_bl_signal_compatibility_id":6,"el_present_flag":1}]},
 {"index":1,"codec_type":"audio","codec_name":"dts","profile":"DTS","channels":6,"channel_layout":"5.1(side)","sample_rate":"48000","disposition":{"default":1},"tags":{"language":"ger","title":"German DTS 5.1"}},
 {"index":2,"codec_type":"subtitle","codec_name":"subrip","disposition":{"default":1},"tags":{"language":"ger","title":"German Forced ART"}},
 {"index":3,"codec_type":"subtitle","codec_name":"hdmv_pgs_subtitle","disposition":{},"tags":{"language":"ger","title":"German Forced HDMV"}}],
 "format":{"format_name":"matroska,webm","duration":"8108.8","size":"69024143474","tags":{"encoder":"libebml v1.4.7"}}}`

// fakeProber answers by file name; it also proves that it got the opened file, not a path
type fakeProber map[string]string

func (p fakeProber) Probe(_ context.Context, f *os.File) ([]byte, error) {
	return []byte(p[filepath.Base(f.Name())]), nil
}

func TestSummarizeProbeNamesWhatMattersForPlayback(t *testing.T) {
	sum, err := summarizeProbe([]byte(probeOriginal))
	if err != nil {
		t.Fatal(err)
	}
	tracks := sum["tracks"].([]map[string]any)
	if len(tracks) != 4 {
		t.Fatalf("the cover must be an attachment, not a track: %d tracks", len(tracks))
	}
	if hdr := tracks[0]["hdr"]; hdr != "Dolby Vision profile 7 (base layer compatibility 6), enhancement layer present + HDR10 (PQ)" {
		t.Errorf("hdr = %v", hdr)
	}
	if tracks[2]["subtitle_kind"] != "image" || tracks[3]["subtitle_kind"] != "text" {
		t.Errorf("subtitle kinds: %v %v", tracks[2]["subtitle_kind"], tracks[3]["subtitle_kind"])
	}
	hints := strings.Join(sum["hints"].([]string), "\n")
	if !strings.Contains(hints, "default subtitle track 2 is image-based") {
		t.Errorf("no hint about the image-based default subtitle: %s", hints)
	}
	if att := sum["attachments"].([]map[string]any); len(att) != 1 || att[0]["filename"] != "cover.jpg" {
		t.Errorf("attachments = %v", sum["attachments"])
	}
}

func TestMediaProbeComparesTwoFiles(t *testing.T) {
	root, outside := filesTree(t)
	for _, n := range []string{"a.mkv", "b.mkv"} {
		if err := os.WriteFile(filepath.Join(root, n), []byte("x"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	o := Options{ReadRoots: []string{root}, Media: fakeProber{"a.mkv": probeOriginal, "b.mkv": probeRemux}}
	out, err := invoke(t, o, "media.probe", mustJSON(map[string]any{"paths": []string{filepath.Join(root, "a.mkv"), filepath.Join(root, "b.mkv")}}))
	if err != nil {
		t.Fatal(err)
	}
	diffs := strings.Join(toStrings(out["differences"]), "\n")
	for _, want := range []string{"track 2 codec hdmv_pgs_subtitle vs subrip", "track 2 subtitle_kind image vs text", "1 vs 0 attachments", `container tag title "Some.Film.2160p" vs ""`} {
		if !strings.Contains(diffs, want) {
			t.Errorf("differences miss %q:\n%s", want, diffs)
		}
	}
	if strings.Contains(diffs, "track 0") || strings.Contains(diffs, "track 1 ") {
		t.Errorf("equal tracks reported as different:\n%s", diffs)
	}
	// outside the released folder: refused like files.read
	if _, err := invoke(t, o, "media.probe", pathArg(filepath.Join(outside, "diary.txt"))); err == nil {
		t.Error("a file outside the released folder was probed")
	}
	if _, err := invoke(t, o, "media.probe", `{}`); err == nil {
		t.Error("no path was accepted")
	}
}

func TestMediaProbeIsOfferedOnlyWithRootsAndProber(t *testing.T) {
	if _, ok := NewRegistry(Options{ReadRoots: []string{t.TempDir()}}).Get("media.probe"); ok {
		t.Error("media.probe offered without ffprobe")
	}
	if _, ok := NewRegistry(Options{Media: fakeProber{}}).Get("media.probe"); ok {
		t.Error("media.probe offered without released folders")
	}
	if _, ok := NewRegistry(Options{ReadRoots: []string{t.TempDir()}, Media: fakeProber{}}).Get("media.probe"); !ok {
		t.Error("media.probe not offered with folders and ffprobe")
	}
}

func toStrings(v any) []string {
	var out []string
	switch x := v.(type) {
	case []any:
		for _, e := range x {
			out = append(out, e.(string))
		}
	case []string:
		out = x
	}
	return out
}

func TestAHostWithoutSystemdOffersNoJournalAndSaysWhy(t *testing.T) {
	r := NewRegistry(Options{NoSystemd: true})
	for _, n := range []string{"journal.logs", "service.status", "service.failed"} {
		if _, ok := r.Get(n); ok {
			t.Errorf("%s offered on a host without systemd", n)
		}
	}
	sec := inventoryServices(context.Background(), Options{NoSystemd: true})
	if sec.OK || sec.Code != "not_offered" || !strings.Contains(sec.Error, "no systemd") {
		t.Errorf("services section = %+v", sec)
	}
	if _, err := failedUnits(context.Background(), Options{NoSystemd: true}); err == nil {
		t.Error("failed units on a host without systemd")
	}
}

func TestSystemInfoNamesTheUnraidHostFromAContainer(t *testing.T) {
	etc := t.TempDir()
	if err := os.WriteFile(filepath.Join(etc, "unraid-version"), []byte("version=\"7.2.3\"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	proc := t.TempDir()
	for name, content := range map[string]string{"sys/kernel/osrelease": "6.12-Unraid\n", "uptime": "10 5\n", "loadavg": "0.1 0.2 0.3 1/2 3\n", "meminfo": "MemTotal: 1024 kB\nMemAvailable: 512 kB\n"} {
		p := filepath.Join(proc, filepath.FromSlash(name))
		_ = os.MkdirAll(filepath.Dir(p), 0o750)
		if err := os.WriteFile(p, []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	out, err := invoke(t, Options{ProcRoot: proc, EtcRoot: etc, HostProc: proc, HostName: "unraid-host"}, "system.info", `{}`)
	if err != nil {
		t.Fatal(err)
	}
	if out["hostname"] != "unraid-host" || out["os"] != "Unraid 7.2.3" || out["node_in_container"] != true {
		t.Errorf("system.info = %v", out)
	}
}

// a real ffprobe reads films, but a playlist or script dressed as a film is refused without any
// request leaving the node
func TestFFprobeReadsOnlyTheLocalFile(t *testing.T) {
	ffprobe, err := exec.LookPath("ffprobe")
	if err != nil {
		t.Skip("no ffprobe")
	}
	ffmpeg, err := exec.LookPath("ffmpeg")
	if err != nil {
		t.Skip("no ffmpeg")
	}
	var hits atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		hits.Add(1)
		_, _ = w.Write([]byte("secret"))
	}))
	defer srv.Close()

	dir := t.TempDir()
	film := filepath.Join(dir, "film.mkv")
	gen := exec.Command(ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=1:duration=1",
		"-f", "lavfi", "-i", "sine=duration=1", "-c:v", "mpeg4", "-c:a", "mp2", film)
	if out, err := gen.CombinedOutput(); err != nil {
		t.Fatalf("ffmpeg: %v %s", err, out)
	}
	files := map[string]string{
		"hls.mkv":     "#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\n" + srv.URL + "/a.ts\n#EXT-X-ENDLIST\n",
		"concat.mkv":  "ffconcat version 1.0\nfile '" + srv.URL + "/a.mkv'\n",
		"concat2.mkv": "ffconcat version 1.0\nfile 'film.mkv'\n",
	}
	for name, body := range files {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	probe := func(name string) ([]byte, error) {
		f, err := os.Open(filepath.Join(dir, name))
		if err != nil {
			t.Fatal(err)
		}
		defer f.Close()
		return FFprobe{Path: ffprobe}.Probe(context.Background(), f)
	}

	raw, err := probe("film.mkv")
	if err != nil {
		t.Fatalf("a film must be read: %v", err)
	}
	if !strings.Contains(string(raw), `"matroska,webm"`) || !strings.Contains(string(raw), `"codec_type": "audio"`) {
		t.Fatalf("unexpected probe: %s", raw)
	}
	for name := range files {
		raw, err := probe(name)
		if err == nil {
			t.Errorf("%s must be refused, got %s", name, raw)
			continue
		}
		// FFmpeg 6.1+ already refuses HLS without a .m3u8 name; concat must fail on our list,
		// so the test still guards it where FFmpeg's own defaults are looser
		if strings.HasPrefix(name, "concat") && !strings.Contains(err.Error(), "whitelist") {
			t.Errorf("%s refused for another reason than the demuxer list: %v", name, err)
		}
	}
	if n := hits.Load(); n != 0 {
		t.Fatalf("ffprobe made %d requests", n)
	}
}

// the arguments keep every open on local files and leave out the demuxers that open further
// files or URLs; runs without ffprobe, so it guards the list on every platform
func TestFFprobeArgsOpenNothingElse(t *testing.T) {
	args := ffprobeArgs()
	val := func(flag string) string {
		for i, a := range args {
			if a == flag && i+1 < len(args) {
				return args[i+1]
			}
		}
		t.Fatalf("%s missing in %v", flag, args)
		return ""
	}
	if got := val("-protocol_whitelist"); got != "file" {
		t.Errorf("-protocol_whitelist = %q, want file", got)
	}
	if last := args[len(args)-1]; last != "file:/proc/self/fd/3" {
		t.Errorf("input = %q", last)
	}
	nested := map[string]bool{"hls": true, "applehttp": true, "dash": true, "concat": true, "concatf": true,
		"image2": true, "image2pipe": true, "vobsub": true, "imf": true, "webm_dash_manifest": true,
		"sdp": true, "rtsp": true, "rtp": true, "mpjpeg": true, "ffmetadata": true, "lavfi": true}
	for _, d := range strings.Split(val("-format_whitelist"), ",") {
		if nested[d] || d == "" {
			t.Errorf("demuxer %q must not be on the list", d)
		}
	}
}
