package workshop

import (
	"strings"
	"testing"
	"time"
)

func TestOutputIsMaskedBeforeItIsCut(t *testing.T) {
	key := "-----BEGIN PRIVATE KEY-----\n" + strings.Repeat("BodyAAAABodyAAAA\n", 1000) + "-----END PRIVATE KEY-----\n"
	w := &Workshop{o: Options{Now: time.Now}}
	for _, after := range []int{0, 5000, testOutputBytes - 10} {
		out := "start\n" + key + strings.Repeat("x", after) + "\nend\n"
		run := &testRun{state: runRunning, tail: out}
		for name, got := range map[string]string{
			"status": w.viewRun(run)["log"].(string), "step": maskedTail(out), "run": keepEnds(out, outputHeadBytes, outputTailBytes),
		} {
			if strings.Contains(got, "BodyAAAA") || !strings.HasSuffix(got, "\nend\n") {
				t.Errorf("%s, %d: %.200q", name, after, got)
			}
		}
	}
}
