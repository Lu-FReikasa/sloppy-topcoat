package workshop

import (
	"strings"
	"testing"

	"topcoat/node/internal/tools"
)

func TestDiffKnowsTheFormatsOfPrivateKeys(t *testing.T) {
	body := strings.Repeat("BodyAAAA\n", 20)
	for name, key := range map[string][2]string{
		"pgp":   {"-----BEGIN PGP PRIVATE KEY BLOCK-----\n", "-----END PGP PRIVATE KEY BLOCK-----\n"},
		"ssh2":  {"---- BEGIN SSH2 PRIVATE KEY ----\n", "---- END SSH2 PRIVATE KEY ----\n"},
		"putty": {"Private-Lines: 20\n", "Private-MAC: 00\n"},
	} {
		t.Run(name, func(t *testing.T) {
			f := newFixture(t, nil)
			text := key[0] + body + key[1] + "end\n"
			write(t, f.src, "app/notes.txt", text)
			run(t, f.src, "add", "-A")
			run(t, f.src, "commit", "-q", "-m", "notes")
			f.must(t, "repo.sync", repoIn{"repo": "demo"})
			dir, _ := f.w.clone("demo")
			write(t, dir, "app/notes.txt", strings.Replace(text, key[1], "BodyBBBB\n"+key[1], 1))
			got := f.must(t, "repo.diff", repoIn{"repo": "demo"})
			if diff := got["diff"].(string); strings.Contains(diff, "Body") || !strings.Contains(diff, "+"+tools.PrivateKeyMarker) || !strings.Contains(diff, "\n end") {
				t.Fatalf("%s", diff)
			}
		})
	}
}
