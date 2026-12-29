package reaper

import (
	"errors"
	"reflect"
	"strings"
	"testing"
)

func TestParseSettings(t *testing.T) {
	tests := []struct {
		name string
		in   string
		want Settings
	}{
		{"empty", "", Settings{}},
		{
			"all keys, CRLF and a byte order mark",
			"\ufeff[reaper]\r\nlastthemefn5=X:\\Example\\Themes\\dark.ReaperThemeZip\r\ndefsavepath=X:\\Example\\Projects\r\n" +
				"vstpath64=X:\\VST;;Y:\\More VST\r\n[Recent]\r\nrecent02=b.rpp\r\nrecent01=a.rpp\r\n",
			Settings{
				Theme:       `X:\Example\Themes\dark.ReaperThemeZip`,
				ProjectPath: `X:\Example\Projects`,
				VSTPaths:    []string{`X:\VST`, `Y:\More VST`},
				Recent:      []string{"a.rpp", "b.rpp"},
			},
		},
		{"recent order follows the number, not the path", "[recent]\nrecent10=a1\nrecent2=z9\n",
			Settings{Recent: []string{"z9", "a1"}}},
		{"other sections and broken lines", "[other]\nlastthemefn5=no\n[reaper]\njunk\n=x\nlastthemefn5=yes\n[Recent]\nrecent=no\nrecentxx=no\nrecent01=\n",
			Settings{Theme: "yes"}},
		{"an overlong line is skipped alone", "[reaper]\ndefsavepath=" + strings.Repeat("a", maxLine) + "\nlastthemefn5=t\n",
			Settings{Theme: "t"}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got, err := ParseSettings(strings.NewReader(tt.in))
			if err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(got, tt.want) {
				t.Errorf("got %#v, want %#v", got, tt.want)
			}
		})
	}
}

func TestParsePluginCache(t *testing.T) {
	tests := []struct {
		name string
		line string
		want []Plugin
	}{
		{"effect", "comp.dll=00A1B2C3,1234,Example Comp (Vendor)",
			[]Plugin{{File: "comp.dll", Name: "Example Comp", Vendor: "Vendor"}}},
		{"instrument with a vst3 id suffix", "s.vst3=00FF,123{5653494E,Example Synth (Vendor)!!!VSTi",
			[]Plugin{{File: "s.vst3", Name: "Example Synth", Vendor: "Vendor", Instrument: true}}},
		{"only the last group is the vendor", "s.dll=01,2,Synth (x86) (Vendor)",
			[]Plugin{{File: "s.dll", Name: "Synth (x86)", Vendor: "Vendor"}}},
		{"an output count is no vendor", "s.dll=01,2,Synth (Vendor) (4 out)!!!VSTi",
			[]Plugin{{File: "s.dll", Name: "Synth (4 out)", Vendor: "Vendor", Instrument: true}}},
		{"nested parentheses and commas", "s.dll=01,2,A, B (Maker (UK), Ltd)",
			[]Plugin{{File: "s.dll", Name: "A, B", Vendor: "Maker (UK), Ltd"}}},
		{"no vendor", "s.dll=01,2,Plain", []Plugin{{File: "s.dll", Name: "Plain"}}},
		{"unbalanced", "s.dll=01,2,Odd)", []Plugin{{File: "s.dll", Name: "Odd)"}}},
		{"only a group", "s.dll=01,2,(x)", []Plugin{{File: "s.dll", Name: "(x)"}}},
		{"failed scan", "s.dll=01AB", []Plugin{{File: "s.dll"}}},
		{"failed scan with id", "s.dll=01AB,0,", []Plugin{{File: "s.dll"}}},
		{"empty value", "s.dll=", nil},
		{"stamp is not hex", "s.dll=hello,1,X", nil},
		{"no file", "=01,2,X", nil},
		{"no equals sign", "junk", nil},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			in := "[xvst3_compat]\r\nother.dll=01,1,No\r\n[vstcache]\r\n" + tt.line + "\r\n[other]\r\nx.dll=01,1,No\r\n"
			got, err := ParsePluginCache(strings.NewReader(in))
			if err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(got, tt.want) {
				t.Errorf("got %#v, want %#v", got, tt.want)
			}
		})
	}
}

func TestAnOverlongLineDoesNotDropTheRest(t *testing.T) {
	in := "[vstcache]\nbig.dll=01,1," + strings.Repeat("n", 3*maxLine) + "\nok.dll=01,1,Ok\n"
	got, err := ParsePluginCache(strings.NewReader(in))
	if err != nil || len(got) != 1 || got[0].Name != "Ok" {
		t.Fatalf("got %#v, %v", got, err)
	}
}

func TestAnOversizedInputIsRefused(t *testing.T) {
	in := "[vstcache]\n" + strings.Repeat("a.dll=01,1,A\n", maxInput/12+1)
	if _, err := ParsePluginCache(strings.NewReader(in)); !errors.Is(err, ErrTooLarge) {
		t.Fatalf("got %v", err)
	}
	if _, err := ParseSettings(strings.NewReader(in)); !errors.Is(err, ErrTooLarge) {
		t.Fatalf("got %v", err)
	}
}
