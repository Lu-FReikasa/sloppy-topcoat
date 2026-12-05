package voice

import (
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"slices"
	"strings"
)

// One voice per conversation (D127 "One conversation" V1, #438): the dialogue model (Haru) takes its
// voice from a reference recording, the agent's answers are spoken by Piper. So the node makes the
// reference recording of a dialogue voice from the Piper voice of the same name: it reads a fixed
// text (compiled in, one per language, no input from the hub) with Piper, cuts the silence at both
// ends and keeps it as voice-models/dialogue-voices/<voice>.wav. Both then sound alike.
// UNVERIFIED on real hardware: how close Haru's clone of a Piper recording sounds.

// referenceTexts are read to make a reference recording: about 20 s of varied, calm speech.
var referenceTexts = map[string]string{
	"de": "Guten Tag, schön, dass du da bist. Ich erzähle dir kurz, wie mein Tag war. Am Morgen " +
		"habe ich Kaffee gekocht und die Nachrichten gelesen. Danach war ich im Garten, die Sonne " +
		"schien, und die Vögel waren laut. Am Nachmittag habe ich ein Buch gelesen und dabei Musik " +
		"gehört. Wie war denn dein Tag? Erzähl mir ruhig, was dir heute gefallen hat.",
	"en": "Hello, it is nice to have you here. Let me tell you briefly how my day went. In the " +
		"morning I made coffee and read the news. After that I was in the garden, the sun was " +
		"shining and the birds were loud. In the afternoon I read a book and listened to some " +
		"music. How was your day? Feel free to tell me what you liked about it.",
}

// Limits of a reference recording (speech.cpp: at least 3 s of sound, its last 3 minutes kept).
const (
	minReferenceSeconds = 3.0
	silenceRMS          = 300 // a 20 ms window quieter than this counts as silence
)

// ErrNoReference is returned when a reference recording cannot be made.
var ErrNoReference = errors.New("no reference recording")

// ReferenceText is the text read for a language ("de-AT" reads German; an unknown one English).
func ReferenceText(language string) string {
	lang, _, _ := strings.Cut(strings.ToLower(language), "-")
	if t, ok := referenceTexts[lang]; ok {
		return t
	}
	return referenceTexts["en"]
}

// MakeReference renders the reference recording of voice with sp and stores it in dir as
// <voice>.wav (written to a temporary file first, then renamed, so a dialogue never reads half
// of one).
func MakeReference(ctx context.Context, sp Speaker, voice, language, dir string) error {
	if !nameRe.MatchString(voice) {
		return fmt.Errorf("%w: %q is not a voice name", ErrNoReference, voice)
	}
	if !slices.Contains(sp.Voices(), voice) {
		return fmt.Errorf("%w: no Piper voice %q", ErrNoReference, voice)
	}
	wav, err := sp.Speak(ctx, ReferenceText(language), voice)
	if err != nil {
		return fmt.Errorf("%w: %w", ErrNoReference, err)
	}
	rate, pcm, err := monoPCM(wav)
	if err != nil {
		return fmt.Errorf("%w: %w", ErrNoReference, err)
	}
	pcm = trimSilence(pcm, rate)
	if float64(len(pcm)/2)/float64(rate) < minReferenceSeconds {
		return fmt.Errorf("%w: under %.0f s of sound", ErrNoReference, minReferenceSeconds)
	}
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(dir, "."+voice+"-*.part")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name()) //nolint:errcheck // gone after the rename; best effort otherwise
	if _, err := tmp.Write(wavOf(pcm, rate)); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	return os.Rename(tmp.Name(), filepath.Join(dir, voice+".wav"))
}

// monoPCM returns the rate and the samples of a 16-bit mono PCM WAV (Piper's output).
func monoPCM(wav []byte) (int, []byte, error) {
	if !isWAV(wav) {
		return 0, nil, ErrBadAudio
	}
	var rate int
	for at := 12; at+8 <= len(wav); {
		id, size := string(wav[at:at+4]), int(binary.LittleEndian.Uint32(wav[at+4:at+8]))
		body := at + 8
		if size < 0 || body+size > len(wav) {
			size = len(wav) - body // a stream writer may leave the size open
		}
		switch id {
		case "fmt ":
			if size < 16 {
				return 0, nil, ErrBadAudio
			}
			format := binary.LittleEndian.Uint16(wav[body:])
			channels := binary.LittleEndian.Uint16(wav[body+2:])
			bits := binary.LittleEndian.Uint16(wav[body+14:])
			if format != 1 || channels != 1 || bits != 16 {
				return 0, nil, fmt.Errorf("%w: needs 16-bit mono PCM", ErrBadAudio)
			}
			rate = int(binary.LittleEndian.Uint32(wav[body+4:]))
		case "data":
			if rate == 0 {
				return 0, nil, ErrBadAudio
			}
			return rate, wav[body : body+size-size%2], nil
		}
		at = body + size + size%2
	}
	return 0, nil, ErrBadAudio
}

// trimSilence cuts the quiet 20 ms windows at both ends.
func trimSilence(pcm []byte, rate int) []byte {
	win := rate / 50 * 2
	if win <= 0 || len(pcm) < win {
		return pcm
	}
	loud := func(at int) bool { return windowRMS(pcm[at:min(at+win, len(pcm))]) >= silenceRMS }
	start := 0
	for start < len(pcm) && !loud(start) {
		start += win
	}
	end := len(pcm) - (len(pcm) % win)
	for end > start && !loud(end-win) {
		end -= win
	}
	if start >= end {
		return nil
	}
	return pcm[start:min(end, len(pcm))]
}

func windowRMS(pcm []byte) float64 {
	n := len(pcm) / 2
	if n == 0 {
		return 0
	}
	var sum float64
	for i := range n {
		s := float64(int16(binary.LittleEndian.Uint16(pcm[2*i:]))) //nolint:gosec // two bytes of a signed sample
		sum += s * s
	}
	return math.Sqrt(sum / float64(n))
}

// wavOf wraps 16-bit mono samples in a WAV header.
func wavOf(pcm []byte, rate int) []byte {
	out := make([]byte, 44, 44+len(pcm))
	copy(out[0:], "RIFF")
	binary.LittleEndian.PutUint32(out[4:], uint32(36+len(pcm))) //nolint:gosec // at most MaxSpeechBytes
	copy(out[8:], "WAVEfmt ")
	binary.LittleEndian.PutUint32(out[16:], 16)
	binary.LittleEndian.PutUint16(out[20:], 1)
	binary.LittleEndian.PutUint16(out[22:], 1)
	binary.LittleEndian.PutUint32(out[24:], uint32(rate))   //nolint:gosec // 8000..48000
	binary.LittleEndian.PutUint32(out[28:], uint32(rate*2)) //nolint:gosec // 8000..48000
	binary.LittleEndian.PutUint16(out[32:], 2)
	binary.LittleEndian.PutUint16(out[34:], 16)
	copy(out[36:], "data")
	binary.LittleEndian.PutUint32(out[40:], uint32(len(pcm))) //nolint:gosec // at most MaxSpeechBytes
	return append(out, pcm...)
}

// MakeVoice makes the reference recording of a dialogue voice from the Piper voice of the same
// name when the node has none yet (D127 V1). A voice the node has already is kept as it is: a
// recording someone placed by hand wins, also one whose name differs only in case: on Windows
// the rename would replace it.
func (s *Speech) MakeVoice(ctx context.Context, name, language string, sp Speaker) error {
	have := func() (bool, error) {
		for _, v := range s.Voices() {
			if v == name {
				return true, nil
			}
			if strings.EqualFold(v, name) {
				return false, fmt.Errorf("%w: the recording %q differs from %q only in case", ErrNoReference, v, name)
			}
		}
		return false, nil
	}
	if ok, err := have(); ok || err != nil {
		return err
	}
	s.making.Lock()
	defer s.making.Unlock() // two dialogues opening at once make it once
	if ok, err := have(); ok || err != nil {
		return err
	}
	return MakeReference(ctx, sp, name, language, s.voiceDir())
}
