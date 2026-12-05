package voice

import (
	"context"
	"encoding/binary"
	"errors"
	"os"
	"path/filepath"
	"testing"
)

// toneSpeaker answers every text with quiet, a tone of the given length and quiet again.
type toneSpeaker struct {
	seconds float64
	asked   []string
}

func (*toneSpeaker) Voices() []string { return []string{"thorsten"} }

func (s *toneSpeaker) Speak(_ context.Context, text, voice string) ([]byte, error) {
	s.asked = append(s.asked, voice+": "+text)
	const rate = 22050
	quiet := make([]byte, rate) // 0.5 s
	tone := make([]byte, int(s.seconds*rate)*2)
	for i := 0; i+1 < len(tone); i += 2 {
		v := int16(3000)
		if (i/2/50)%2 == 1 {
			v = -3000
		}
		binary.LittleEndian.PutUint16(tone[i:], uint16(v))
	}
	pcm := append(append(append([]byte{}, quiet...), tone...), quiet...)
	return wavOf(pcm, rate), nil
}

func TestAReferenceIsTheToneWithoutTheQuietAtItsEnds(t *testing.T) {
	dir := t.TempDir()
	sp := &toneSpeaker{seconds: 4}
	if err := MakeReference(context.Background(), sp, "thorsten", "de-AT", dir); err != nil {
		t.Fatal(err)
	}
	b, err := os.ReadFile(filepath.Join(dir, "thorsten.wav"))
	if err != nil {
		t.Fatal(err)
	}
	rate, pcm, err := monoPCM(b)
	if err != nil || rate != 22050 {
		t.Fatalf("rate %d err %v", rate, err)
	}
	if secs := float64(len(pcm)/2) / float64(rate); secs < 3.95 || secs > 4.05 {
		t.Fatalf("%.2f s kept, want the 4 s of the tone", secs)
	}
	if len(sp.asked) != 1 || sp.asked[0] != "thorsten: "+ReferenceText("de") {
		t.Fatalf("asked %q", sp.asked)
	}
	if left, _ := filepath.Glob(filepath.Join(dir, ".*part")); len(left) != 0 {
		t.Fatalf("temporary files left: %v", left)
	}
}

func TestNoReferenceIsMadeFromTooLittleSoundOrAVoicePiperLacks(t *testing.T) {
	dir := t.TempDir()
	err := MakeReference(context.Background(), &toneSpeaker{seconds: 2}, "thorsten", "de", dir)
	if !errors.Is(err, ErrNoReference) {
		t.Fatalf("2 s of sound: %v", err)
	}
	err = MakeReference(context.Background(), &toneSpeaker{seconds: 4}, "anna", "de", dir)
	if !errors.Is(err, ErrNoReference) {
		t.Fatalf("a voice Piper lacks: %v", err)
	}
	err = MakeReference(context.Background(), &toneSpeaker{seconds: 4}, "../x", "de", dir)
	if !errors.Is(err, ErrNoReference) {
		t.Fatalf("a path as a name: %v", err)
	}
	if entries, _ := os.ReadDir(dir); len(entries) != 0 {
		t.Fatalf("files left: %v", entries)
	}
}

func TestAVoiceTheNodeHasIsKeptAsItIs(t *testing.T) {
	s := &Speech{DataDir: t.TempDir()}
	if err := os.MkdirAll(s.voiceDir(), 0o750); err != nil {
		t.Fatal(err)
	}
	own := filepath.Join(s.voiceDir(), "thorsten.wav")
	if err := os.WriteFile(own, []byte("placed by hand"), 0o600); err != nil {
		t.Fatal(err)
	}
	sp := &toneSpeaker{seconds: 4}
	if err := s.MakeVoice(context.Background(), "thorsten", "de", sp); err != nil || len(sp.asked) != 0 {
		t.Fatalf("err %v asked %v", err, sp.asked)
	}
	if b, _ := os.ReadFile(own); string(b) != "placed by hand" {
		t.Fatalf("the recording was replaced")
	}
}

// On Windows a file name is not case-sensitive: making "thorsten" would replace "Thorsten.wav".
func TestAVoiceThatDiffersOnlyInCaseIsNotReplaced(t *testing.T) {
	s := &Speech{DataDir: t.TempDir()}
	if err := os.MkdirAll(s.voiceDir(), 0o750); err != nil {
		t.Fatal(err)
	}
	own := filepath.Join(s.voiceDir(), "Thorsten.wav")
	if err := os.WriteFile(own, []byte("placed by hand"), 0o600); err != nil {
		t.Fatal(err)
	}
	sp := &toneSpeaker{seconds: 4}
	if err := s.MakeVoice(context.Background(), "thorsten", "de", sp); !errors.Is(err, ErrNoReference) || len(sp.asked) != 0 {
		t.Fatalf("err %v asked %v", err, sp.asked)
	}
	if b, _ := os.ReadFile(own); string(b) != "placed by hand" {
		t.Fatalf("the recording was replaced")
	}
}

func TestTheReferenceTextFollowsTheLanguage(t *testing.T) {
	if ReferenceText("de") == ReferenceText("en") || ReferenceText("fr") != ReferenceText("en") {
		t.Fatal("de and en differ, an unknown language reads English")
	}
	for lang, text := range referenceTexts {
		if n := len([]rune(text)); n > MaxTextRunes {
			t.Fatalf("%s: %d characters, voice.speak takes %d", lang, n, MaxTextRunes)
		}
	}
}
