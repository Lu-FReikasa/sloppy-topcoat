package tools

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"sort"
	"strconv"
	"strings"
	"time"

	"topcoat/node/internal/providers/capability"
)

// MediaProber reads the container and stream metadata of an open media file (ffprobe's JSON).
// It gets the file that the path checks opened, never a path, so a file swapped after the checks
// cannot be read in its place.
type MediaProber interface {
	Probe(ctx context.Context, f *os.File) ([]byte, error)
}

const (
	mediaProbeTimeout   = 60 * time.Second
	mediaProbeMaxOutput = 4 << 20
	mediaMaxPaths       = 4
)

// FFprobe runs ffprobe on the open file through /proc/self/fd/3 (Linux). Only metadata is read:
// the container header, the stream headers and the tags; no frame is decoded or counted, so a
// 70 GB film costs a few megabytes of reading. UNVERIFIED on real hardware beyond one Unraid host.
type FFprobe struct {
	// Path is the ffprobe binary (from exec.LookPath at start).
	Path string
}

// Probe implements MediaProber.
func (p FFprobe) Probe(ctx context.Context, f *os.File) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, mediaProbeTimeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, p.Path, ffprobeArgs()...) //nolint:gosec // a fixed binary with a fixed argument list
	cmd.ExtraFiles = []*os.File{f}
	cmd.Env = []string{"LC_ALL=C", "PATH=/usr/sbin:/usr/bin:/sbin:/bin"}
	out := &cappedBuffer{max: mediaProbeMaxOutput}
	errb := &cappedBuffer{max: 4 << 10}
	cmd.Stdout, cmd.Stderr = out, errb
	if err := cmd.Run(); err != nil {
		if errors.Is(ctx.Err(), context.DeadlineExceeded) {
			return nil, fmt.Errorf("ffprobe did not finish in %s", mediaProbeTimeout)
		}
		msg := strings.TrimSpace(errb.buf.String())
		if msg == "" {
			msg = err.Error()
		}
		return nil, inputErr("ffprobe cannot read this file: %s", probeErrLine(msg))
	}
	if out.truncated {
		return nil, fmt.Errorf("ffprobe's answer is larger than %d bytes", mediaProbeMaxOutput)
	}
	return out.buf.Bytes(), nil
}

// mediaDemuxers are the containers media.probe reads: films, music and subtitle files. Playlists
// and scripts (hls, dash, concat, image2, vobsub, ...) are not in it, because they make ffprobe
// open further files or URLs named inside the file.
var mediaDemuxers = []string{
	"matroska", "webm", "mov", "mp4", "m4a", "3gp", "3g2", "mj2", "avi", "mpegts", "mpeg",
	"mpegvideo", "flv", "asf", "ogg", "rm", "dv", "wav", "w64", "aiff", "caf", "flac", "mp3", "aac",
	"ac3", "eac3", "dts", "dtshd", "truehd", "mlp", "ape", "wv", "m4v", "h264", "hevc", "vc1",
	"srt", "ass", "webvtt", "sup",
}

// ffprobeArgs reads the file on fd 3 and nothing else: "file:" keeps the name from being read as
// a URL, the protocol whitelist keeps every nested open on local files, and the demuxer whitelist
// leaves out the formats that open other files at all.
func ffprobeArgs() []string {
	return []string{
		"-hide_banner", "-v", "error",
		"-protocol_whitelist", "file",
		"-format_whitelist", strings.Join(mediaDemuxers, ","),
		"-show_format", "-show_streams", "-of", "json", "file:/proc/self/fd/3",
	}
}

func probeErrLine(s string) string {
	if i := strings.IndexByte(s, '\n'); i >= 0 {
		s = s[:i]
	}
	if len(s) > 300 {
		s = s[:300]
	}
	return s
}

// the codecs of subtitles that are pictures, not text: a player that cannot draw them makes the
// server burn them into the video, which means transcoding the video
var imageSubtitleCodecs = map[string]bool{"hdmv_pgs_subtitle": true, "dvd_subtitle": true, "dvb_subtitle": true, "xsub": true, "dvb_teletext": true}

type ffStream struct {
	Index          int               `json:"index"`
	CodecType      string            `json:"codec_type"`
	CodecName      string            `json:"codec_name"`
	Profile        string            `json:"profile"`
	Level          *int              `json:"level"`
	PixFmt         string            `json:"pix_fmt"`
	Width          int               `json:"width"`
	Height         int               `json:"height"`
	ColorTransfer  string            `json:"color_transfer"`
	ColorPrimaries string            `json:"color_primaries"`
	ColorSpace     string            `json:"color_space"`
	FieldOrder     string            `json:"field_order"`
	RFrameRate     string            `json:"r_frame_rate"`
	Channels       int               `json:"channels"`
	ChannelLayout  string            `json:"channel_layout"`
	SampleRate     string            `json:"sample_rate"`
	BitRate        string            `json:"bit_rate"`
	Disposition    map[string]int    `json:"disposition"`
	Tags           map[string]string `json:"tags"`
	SideData       []map[string]any  `json:"side_data_list"`
}

type ffFormat struct {
	FormatName string            `json:"format_name"`
	Duration   string            `json:"duration"`
	Size       string            `json:"size"`
	BitRate    string            `json:"bit_rate"`
	Tags       map[string]string `json:"tags"`
}

// summarizeProbe turns ffprobe's JSON into what a model needs to reason about playback: per
// track codec, profile, HDR, language, title and the default/forced flags, plus plain hints.
func summarizeProbe(raw []byte) (map[string]any, error) {
	var d struct {
		Streams []ffStream `json:"streams"`
		Format  ffFormat   `json:"format"`
	}
	if err := json.Unmarshal(raw, &d); err != nil {
		return nil, fmt.Errorf("ffprobe's answer cannot be read: %w", err)
	}
	format := map[string]any{"container": d.Format.FormatName}
	if v, err := strconv.ParseFloat(d.Format.Duration, 64); err == nil {
		format["duration_seconds"] = int64(v)
	}
	if v, err := strconv.ParseInt(d.Format.Size, 10, 64); err == nil {
		format["size_bytes"] = v
	}
	if v, err := strconv.ParseInt(d.Format.BitRate, 10, 64); err == nil {
		format["bit_rate"] = v
	}
	tags := map[string]string{}
	for k, v := range d.Format.Tags {
		switch strings.ToLower(k) {
		case "title", "encoder", "creation_time", "writing_application", "muxing_application":
			tags[strings.ToLower(k)] = maskOnly(v)
		}
	}
	if len(tags) > 0 {
		format["tags"] = tags
	}
	var tracks, attachments []map[string]any
	var hints []string
	defaults := map[string][]int{}
	for _, s := range d.Streams {
		flags := []string{}
		for _, k := range []string{"default", "forced", "hearing_impaired", "visual_impaired", "comment", "original", "dub", "commentary", "captions", "descriptions"} {
			if s.Disposition[k] == 1 {
				flags = append(flags, k)
			}
		}
		if s.Disposition["attached_pic"] == 1 || s.CodecType == "attachment" {
			a := map[string]any{"index": s.Index, "codec": s.CodecName}
			if n := tagValue(s.Tags, "filename"); n != "" {
				a["filename"] = maskOnly(n)
			}
			if m := tagValue(s.Tags, "mimetype"); m != "" {
				a["mimetype"] = m
			}
			if s.Disposition["attached_pic"] == 1 {
				a["kind"] = "cover picture (shown by ffprobe as a video stream)"
			}
			attachments = append(attachments, a)
			continue
		}
		t := map[string]any{"index": s.Index, "type": s.CodecType, "codec": s.CodecName, "flags": flags}
		if s.Profile != "" {
			t["profile"] = s.Profile
		}
		if l := tagValue(s.Tags, "language"); l != "" {
			t["language"] = l
		}
		if ti := tagValue(s.Tags, "title"); ti != "" {
			t["title"] = maskOnly(ti)
		}
		switch s.CodecType {
		case "video":
			t["width"], t["height"] = s.Width, s.Height
			if s.Level != nil {
				t["level"] = *s.Level
			}
			if s.PixFmt != "" {
				t["pix_fmt"] = s.PixFmt
			}
			if s.RFrameRate != "" && s.RFrameRate != "0/0" {
				t["frame_rate"] = s.RFrameRate
			}
			if s.FieldOrder != "" && s.FieldOrder != "progressive" && s.FieldOrder != "unknown" {
				t["interlaced"] = s.FieldOrder
			}
			if hdr := hdrKind(s); hdr != "" {
				t["hdr"] = hdr
			}
		case "audio":
			t["channels"] = s.Channels
			if s.ChannelLayout != "" {
				t["channel_layout"] = s.ChannelLayout
			}
			if s.SampleRate != "" {
				t["sample_rate"] = s.SampleRate
			}
		case "subtitle":
			if imageSubtitleCodecs[s.CodecName] {
				t["subtitle_kind"] = "image"
			} else {
				t["subtitle_kind"] = "text"
			}
		}
		if s.BitRate != "" {
			if v, err := strconv.ParseInt(s.BitRate, 10, 64); err == nil {
				t["bit_rate"] = v
			}
		}
		if s.Disposition["default"] == 1 {
			defaults[s.CodecType] = append(defaults[s.CodecType], s.Index)
		}
		tracks = append(tracks, t)
	}
	for _, typ := range []string{"video", "audio", "subtitle"} {
		if len(defaults[typ]) > 1 {
			hints = append(hints, fmt.Sprintf("%d %s tracks carry the default flag (%v); players pick one of them, usually the first", len(defaults[typ]), typ, defaults[typ]))
		}
	}
	for _, t := range tracks {
		if t["type"] == "subtitle" && t["subtitle_kind"] == "image" && hasFlag(t, "default") {
			hints = append(hints, fmt.Sprintf("the default subtitle track %v is image-based (%v): a player that cannot draw it makes the server burn it into the video, which transcodes the video", t["index"], t["codec"]))
		}
		if t["type"] == "subtitle" && hasFlag(t, "forced") {
			hints = append(hints, fmt.Sprintf("subtitle track %v is marked forced: players show it even when subtitles are off", t["index"]))
		}
	}
	out := map[string]any{"format": format, "tracks": tracks}
	if len(attachments) > 0 {
		out["attachments"] = attachments
	}
	if len(hints) > 0 {
		out["hints"] = hints
	}
	return out, nil
}

// maskOnly masks secret-shaped values in a tag (a title is free text written by whoever muxed
// the file).
func maskOnly(s string) string {
	m, _ := Mask(s)
	return m
}

func hasFlag(t map[string]any, f string) bool {
	flags, _ := t["flags"].([]string)
	for _, x := range flags {
		if x == f {
			return true
		}
	}
	return false
}

func tagValue(tags map[string]string, key string) string {
	for k, v := range tags {
		if strings.EqualFold(k, key) {
			return v
		}
	}
	return ""
}

// hdrKind names the HDR form of a video stream: Dolby Vision (with its profile) from the side
// data, else HDR10/PQ or HLG from the transfer function.
func hdrKind(s ffStream) string {
	var parts []string
	for _, sd := range s.SideData {
		if typ, _ := sd["side_data_type"].(string); strings.Contains(typ, "DOVI") {
			dv := "Dolby Vision"
			if p, ok := sd["dv_profile"].(float64); ok {
				dv += fmt.Sprintf(" profile %d", int(p))
			}
			if c, ok := sd["dv_bl_signal_compatibility_id"].(float64); ok {
				dv += fmt.Sprintf(" (base layer compatibility %d)", int(c))
			}
			if el, ok := sd["el_present_flag"].(float64); ok && el == 1 {
				dv += ", enhancement layer present"
			}
			parts = append(parts, dv)
		}
	}
	switch s.ColorTransfer {
	case "smpte2084":
		parts = append(parts, "HDR10 (PQ)")
	case "arib-std-b67":
		parts = append(parts, "HLG")
	}
	return strings.Join(parts, " + ")
}

// compareProbes says how two or more summaries differ, track by track and in the attachments, so
// a model does not have to diff two long answers itself.
func compareProbes(names []string, sums []map[string]any) []string {
	var diffs []string
	base := sums[0]
	bt, _ := base["tracks"].([]map[string]any)
	for i := 1; i < len(sums); i++ {
		ot, _ := sums[i]["tracks"].([]map[string]any)
		label := fmt.Sprintf("%s vs %s", names[0], names[i])
		if len(bt) != len(ot) {
			diffs = append(diffs, fmt.Sprintf("%s: %d vs %d tracks", label, len(bt), len(ot)))
		}
		for j := 0; j < max(len(bt), len(ot)); j++ {
			var a, b map[string]any
			if j < len(bt) {
				a = bt[j]
			}
			if j < len(ot) {
				b = ot[j]
			}
			if a == nil || b == nil {
				present := a
				which := names[0]
				if a == nil {
					present, which = b, names[i]
				}
				diffs = append(diffs, fmt.Sprintf("%s: track %v (%v %v) only in %s", label, present["index"], present["type"], present["codec"], which))
				continue
			}
			for _, k := range []string{"type", "codec", "profile", "subtitle_kind", "language", "title", "flags", "width", "height", "hdr", "channels"} {
				av, bv := fmt.Sprint(a[k]), fmt.Sprint(b[k])
				if av != bv {
					diffs = append(diffs, fmt.Sprintf("%s: track %v %s %s vs %s", label, a["index"], k, av, bv))
				}
			}
		}
		aa, _ := base["attachments"].([]map[string]any)
		oa, _ := sums[i]["attachments"].([]map[string]any)
		if len(aa) != len(oa) {
			diffs = append(diffs, fmt.Sprintf("%s: %d vs %d attachments (cover pictures, fonts)", label, len(aa), len(oa)))
		}
		af, _ := base["format"].(map[string]any)
		of, _ := sums[i]["format"].(map[string]any)
		at, _ := af["tags"].(map[string]string)
		ot2, _ := of["tags"].(map[string]string)
		keys := map[string]bool{}
		for k := range at {
			keys[k] = true
		}
		for k := range ot2 {
			keys[k] = true
		}
		sorted := make([]string, 0, len(keys))
		for k := range keys {
			sorted = append(sorted, k)
		}
		sort.Strings(sorted)
		for _, k := range sorted {
			if at[k] != ot2[k] {
				diffs = append(diffs, fmt.Sprintf("%s: container tag %s %q vs %q", label, k, at[k], ot2[k]))
			}
		}
	}
	if len(diffs) == 0 {
		diffs = []string{"no difference in the tracks, their flags or the attachments"}
	}
	return diffs
}

func mediaProbeCap(o Options) capability.Capability {
	return fn{
		name: "media.probe",
		desc: "Read the technical metadata of up to 4 media files (video, audio) inside a folder released for reading on this node, with ffprobe: container, duration, size, and per track the codec, profile, resolution, HDR form (Dolby Vision profile, HDR10, HLG), audio channels, language, title and the default/forced flags; subtitle tracks say whether they are text or image-based; cover pictures and other attachments are listed. Only headers are read, no frame is decoded. With several files the answer has a `differences` list. Use it to explain why a player transcodes one file and not another.",
		schema: `{"type":"object","additionalProperties":false,"properties":{` +
			`"path":{"type":"string","minLength":1,"maxLength":1024,"description":"absolute path of one media file inside a released folder (from files.list)"},` +
			`"paths":{"type":"array","minItems":1,"maxItems":4,"items":{"type":"string","minLength":1,"maxLength":1024},"description":"up to 4 media files to read and compare (instead of path)"}}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct {
				Path  string   `json:"path"`
				Paths []string `json:"paths"`
			}
			if err := decodeInput(raw, &in); err != nil {
				return nil, err
			}
			paths := in.Paths
			if in.Path != "" {
				if len(paths) > 0 {
					return nil, inputErr("give either path or paths, not both")
				}
				paths = []string{in.Path}
			}
			if len(paths) == 0 {
				return nil, inputErr("path is required (or paths with up to %d files)", mediaMaxPaths)
			}
			if len(paths) > mediaMaxPaths {
				return nil, inputErr("at most %d files per call", mediaMaxPaths)
			}
			var files []map[string]any
			var sums []map[string]any
			var names []string
			for _, p := range paths {
				r, err := o.resolveRead(p)
				if err != nil {
					return nil, err
				}
				f, st, err := o.openChecked(r, false)
				if err != nil {
					return nil, err
				}
				rawOut, err := o.Media.Probe(ctx, f)
				_ = f.Close()
				if err != nil {
					return nil, err
				}
				sum, err := summarizeProbe(rawOut)
				if err != nil {
					return nil, err
				}
				sum["path"] = r.real
				if r.note != "" {
					sum["path_read_as"] = r.note
				}
				sum["mtime"] = st.ModTime().UTC().Format(time.RFC3339)
				files = append(files, sum)
				sums = append(sums, sum)
				names = append(names, fmt.Sprintf("file %d", len(names)+1))
			}
			out := map[string]any{"files": files}
			if len(files) > 1 {
				out["differences"] = compareProbes(names, sums)
			}
			return out, nil
		},
	}
}
