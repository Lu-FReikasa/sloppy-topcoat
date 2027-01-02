package jail

import (
	"slices"
	"testing"
)

func TestValidateRefusesWhatReleasesTooMuch(t *testing.T) {
	ok := Spec{UID: 10001, GID: 100, Data: "/mnt/cache/topcoat", Read: []string{"/mnt/user/media"}, Write: []string{"/mnt/user/media/films"}}
	if err := ok.Validate(); err != nil {
		t.Fatal(err)
	}
	for name, change := range map[string]func(*Spec){
		"root uid":        func(s *Spec) { s.UID = 0 },
		"root group":      func(s *Spec) { s.Groups = []int{0} },
		"key on a share":  func(s *Spec) { s.Data = "/mnt/user/appdata/topcoat" },
		"a whole pool":    func(s *Spec) { s.Data = "/mnt/cache" },
		"key outside mnt": func(s *Spec) { s.Data = "/etc/topcoat" },
		"all shares":      func(s *Spec) { s.Read = []string{"/mnt/user"} },
		"flash":           func(s *Spec) { s.Read = []string{"/boot/config/x"} },
		"dot dot":         func(s *Spec) { s.Read = []string{"/mnt/user/media/../appdata"} },
		"write appdata":   func(s *Spec) { s.Write = []string{"/mnt/user/appdata"} },
		"write a vm disk": func(s *Spec) { s.Write = []string{"/mnt/cache/domains/vm"} },
	} {
		s := ok
		s.Groups, s.Read, s.Write = slices.Clone(ok.Groups), slices.Clone(ok.Read), slices.Clone(ok.Write)
		change(&s)
		if s.Validate() == nil {
			t.Errorf("%s accepted", name)
		}
	}
}
