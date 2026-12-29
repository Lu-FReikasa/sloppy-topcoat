// Package reaper reads the settings and the plugin list of the REAPER DAW from text the caller
// opened. It opens no file itself.
package reaper

import (
	"bufio"
	"errors"
	"io"
	"slices"
	"strconv"
	"strings"
)

const (
	maxInput = 8 << 20  // REAPER.ini and the plugin cache are far smaller
	maxLine  = 64 << 10 // a longer line is skipped
)

// ErrTooLarge is returned for an input above the size cap.
var ErrTooLarge = errors.New("reaper: input too large")

// Settings are the parts of REAPER.ini that are read.
type Settings struct {
	Theme       string   // the active theme file
	ProjectPath string   // the default folder for projects
	VSTPaths    []string // the folders searched for VST plugins
	Recent      []string // recently opened projects, by their number in the file
}

// Plugin is one entry of the VST plugin cache.
type Plugin struct {
	File       string
	Name       string // empty when REAPER could not scan the file
	Vendor     string
	Instrument bool
}

// ParseSettings reads REAPER.ini.
func ParseSettings(r io.Reader) (Settings, error) {
	var s Settings
	recent := map[int]string{}
	err := entries(r, func(section, key, value string) {
		switch {
		case value == "":
		case section == "reaper" && key == "lastthemefn5":
			s.Theme = value
		case section == "reaper" && key == "defsavepath":
			s.ProjectPath = value
		case section == "reaper" && key == "vstpath64":
			s.VSTPaths = nil
			for _, p := range strings.Split(value, ";") {
				if p = strings.TrimSpace(p); p != "" {
					s.VSTPaths = append(s.VSTPaths, p)
				}
			}
		case section == "recent":
			digits, ok := strings.CutPrefix(key, "recent")
			if n, err := strconv.Atoi(digits); ok && err == nil {
				recent[n] = value
			}
		}
	})
	if err != nil {
		return Settings{}, err
	}
	numbers := make([]int, 0, len(recent))
	for n := range recent {
		numbers = append(numbers, n)
	}
	slices.Sort(numbers)
	for _, n := range numbers {
		s.Recent = append(s.Recent, recent[n])
	}
	return s, nil
}

// ParsePluginCache reads the [vstcache] section of REAPER's VST cache file. A line there is
// "file=HEXSTAMP,ID,Name (Vendor)", with "!!!VSTi" at the end for an instrument.
func ParsePluginCache(r io.Reader) ([]Plugin, error) {
	var out []Plugin
	err := rawEntries(r, func(section, file, value string) {
		if section != "vstcache" {
			return
		}
		fields := strings.SplitN(value, ",", 3)
		if !isHex(fields[0]) {
			return
		}
		p := Plugin{File: file}
		if len(fields) == 3 {
			name, instrument := strings.CutSuffix(fields[2], "!!!VSTi")
			p.Instrument = instrument
			p.Name, p.Vendor = splitVendor(strings.TrimSpace(name))
		}
		out = append(out, p)
	})
	if err != nil {
		return nil, err
	}
	return out, nil
}

// splitVendor takes the last group in parentheses as the vendor. A group after it that counts
// channels, as in "Synth (Vendor) (4 out)", stays part of the name.
func splitVendor(full string) (name, vendor string) {
	head, group, ok := lastGroup(full)
	if !ok {
		return full, ""
	}
	if isChannels(group) {
		if rest, v, ok := lastGroup(head); ok {
			return rest + " (" + group + ")", v
		}
		return full, ""
	}
	return head, group
}

// lastGroup cuts a balanced "(...)" off the end of s. It fails when nothing would be left.
func lastGroup(s string) (head, group string, ok bool) {
	if !strings.HasSuffix(s, ")") {
		return "", "", false
	}
	depth := 0
	for i := len(s) - 1; i >= 0; i-- {
		switch s[i] {
		case ')':
			depth++
		case '(':
			if depth--; depth == 0 {
				head = strings.TrimSpace(s[:i])
				return head, s[i+1 : len(s)-1], head != ""
			}
		}
	}
	return "", "", false
}

func isChannels(group string) bool {
	if group == "mono" {
		return true
	}
	n, ok := strings.CutSuffix(group, " out")
	if !ok {
		n, ok = strings.CutSuffix(group, "ch")
	}
	_, err := strconv.Atoi(strings.TrimSpace(n))
	return ok && err == nil
}

func isHex(s string) bool {
	return s != "" && strings.Trim(s, "0123456789abcdefABCDEF") == ""
}

// entries calls fn for each "key=value" line, section and key in lower case.
func entries(r io.Reader, fn func(section, key, value string)) error {
	return rawEntries(r, func(section, key, value string) {
		fn(section, strings.ToLower(key), value)
	})
}

// rawEntries is entries with the key as written: the plugin cache uses file names as keys.
func rawEntries(r io.Reader, fn func(section, key, value string)) error {
	limited := &io.LimitedReader{R: r, N: maxInput + 1}
	br := bufio.NewReaderSize(limited, maxLine)
	section, first := "", true
	for {
		chunk, long, err := br.ReadLine()
		if errors.Is(err, io.EOF) {
			break
		}
		if err != nil {
			return err
		}
		if long {
			// drop the rest of this line only
			for long && err == nil {
				_, long, err = br.ReadLine()
			}
			if err != nil && !errors.Is(err, io.EOF) {
				return err
			}
			first = false
			continue
		}
		line := strings.ToValidUTF8(string(chunk), "\uFFFD")
		if first {
			line, first = strings.TrimPrefix(line, "\ufeff"), false
		}
		line = strings.TrimSpace(line)
		if strings.HasPrefix(line, "[") && strings.HasSuffix(line, "]") {
			section = strings.ToLower(line[1 : len(line)-1])
			continue
		}
		key, value, ok := strings.Cut(line, "=")
		if key = strings.TrimSpace(key); ok && key != "" {
			fn(section, key, strings.TrimSpace(value))
		}
	}
	if limited.N == 0 {
		return ErrTooLarge
	}
	return nil
}
