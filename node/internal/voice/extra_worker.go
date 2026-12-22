package voice

import (
	"bufio"
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sync"
	"time"

	"topcoat/node/internal/proc"
)

// extraAsk is one text for the worker (extra/worker.py).
type extraAsk struct {
	ID       int     `json:"id"`
	Text     string  `json:"text"`
	Speaker  string  `json:"speaker"`
	Language string  `json:"language"`
	Speed    float64 `json:"speed,omitempty"`
}

type extraAnswer struct {
	Ready bool   `json:"ready"`
	ID    int    `json:"id"`
	WAV   string `json:"wav"`
	Error string `json:"error"`
}

// ErrWorker is returned when an extra engine's process failed.
var ErrWorker = errors.New("voice engine failed")

const (
	extraLoadTimeout  = 2 * time.Minute // from start to ready: the model is read from disk
	extraSpeakTimeout = time.Minute     // one text of at most MaxTextRunes
	extraStderrKept   = 4096
)

// extraPipe is a running worker: its two pipes and how to end it.
type extraPipe struct {
	in      io.WriteCloser
	answers <-chan extraAnswer // closed when the process ended
	stop    func()
	stderr  func() string
}

// extraProcess keeps one worker: started by the first text, stopped after a while without one.
type extraProcess struct {
	start func() (*extraPipe, error)

	mu     sync.Mutex // guards the fields below
	turn   chan struct{}
	pipe   *extraPipe
	timer  *time.Timer
	nextID int
}

// take waits for the worker: it speaks one text at a time.
func (p *extraProcess) take(ctx context.Context) error {
	p.mu.Lock()
	if p.turn == nil {
		p.turn = make(chan struct{}, 1)
	}
	turn := p.turn
	p.mu.Unlock()
	select {
	case turn <- struct{}{}:
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

func (p *extraProcess) speak(ctx context.Context, idle time.Duration, ask extraAsk) ([]byte, error) {
	if err := p.take(ctx); err != nil {
		return nil, err
	}
	defer func() { <-p.turn }()
	pipe, err := p.running(ctx)
	if pipe != nil {
		defer p.coolAfter(pipe, idle)
	}
	if err != nil {
		return nil, err
	}
	p.nextID++
	ask.ID = p.nextID
	line, err := json.Marshal(ask)
	if err != nil {
		return nil, err
	}
	if _, err := pipe.in.Write(append(line, '\n')); err != nil {
		p.drop(pipe)
		return nil, fmt.Errorf("%w: %w: %s", ErrWorker, err, pipe.stderr())
	}
	answer, err := p.wait(ctx, pipe, extraSpeakTimeout, func(a extraAnswer) bool { return a.ID == ask.ID })
	if err != nil {
		return nil, err
	}
	if answer.Error != "" {
		return nil, fmt.Errorf("%w: %s", ErrWorker, answer.Error)
	}
	return base64.StdEncoding.DecodeString(answer.WAV)
}

// running returns the worker, started and loaded when there is none. A caller that goes away while it
// loads gets the error and the worker: the next text finds it loaded.
func (p *extraProcess) running(ctx context.Context) (*extraPipe, error) {
	p.mu.Lock()
	pipe := p.pipe
	if p.timer != nil {
		p.timer.Stop()
	}
	p.mu.Unlock()
	if pipe != nil {
		return pipe, nil
	}
	pipe, err := p.start()
	if err != nil {
		return nil, fmt.Errorf("%w: %w", ErrWorker, err)
	}
	p.mu.Lock()
	p.pipe = pipe
	p.mu.Unlock()
	if _, err := p.wait(ctx, pipe, extraLoadTimeout, func(a extraAnswer) bool { return a.Ready }); err != nil {
		return pipe, err
	}
	return pipe, nil
}

// wait returns the first answer that fits. The answer to a text whose caller went away is skipped by
// the next one; a worker that says nothing in time is ended.
func (p *extraProcess) wait(ctx context.Context, pipe *extraPipe, limit time.Duration, fits func(extraAnswer) bool) (extraAnswer, error) {
	t := time.NewTimer(limit)
	defer t.Stop()
	for {
		select {
		case a, ok := <-pipe.answers:
			if !ok {
				p.drop(pipe)
				return extraAnswer{}, fmt.Errorf("%w: it ended: %s", ErrWorker, pipe.stderr())
			}
			if fits(a) {
				return a, nil
			}
		case <-t.C:
			p.drop(pipe)
			return extraAnswer{}, fmt.Errorf("%w: no answer within %s", ErrWorker, limit)
		case <-ctx.Done():
			return extraAnswer{}, ctx.Err()
		}
	}
}

func (p *extraProcess) drop(pipe *extraPipe) {
	p.mu.Lock()
	if p.pipe == pipe {
		p.pipe = nil
	}
	p.mu.Unlock()
	pipe.stop()
}

func (p *extraProcess) coolAfter(pipe *extraPipe, idle time.Duration) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.pipe != pipe {
		return
	}
	if p.timer != nil {
		p.timer.Stop()
	}
	p.timer = time.AfterFunc(idle, func() {
		select {
		case p.turn <- struct{}{}: // not while it speaks
			defer func() { <-p.turn }()
			p.drop(pipe)
		default:
		}
	})
}

func (p *extraProcess) close() {
	p.mu.Lock()
	pipe := p.pipe
	p.mu.Unlock()
	if pipe != nil {
		p.drop(pipe)
	}
}

// launch starts the worker with the environment's own Python, isolated (-I) and offline.
func (x *Extra) launch() (*extraPipe, error) {
	ctx, cancel := context.WithCancel(context.Background()) // it outlives the text that started it
	cmd := proc.CommandContext(ctx, x.pythonBin(), "-I", filepath.Join(x.envDir(), "worker.py"),
		x.Engine, x.modelDir(), fmt.Sprint(x.Threads))
	cmd.Dir = x.envDir()
	cmd.Env = append(os.Environ(), "HF_HUB_OFFLINE=1", "HF_HUB_DISABLE_TELEMETRY=1", "PYTHONUTF8=1")
	tail := &tailBuffer{}
	cmd.Stderr = tail
	in, err := cmd.StdinPipe()
	if err != nil {
		cancel()
		return nil, err
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		cancel()
		return nil, err
	}
	if err := cmd.Start(); err != nil {
		cancel()
		return nil, err
	}
	answers := make(chan extraAnswer, 4)
	go func() {
		defer close(answers)
		readAnswers(ctx, out, answers)
		cancel()
		_ = cmd.Wait()
	}()
	return &extraPipe{in: in, answers: answers, stop: cancel, stderr: tail.last}, nil
}

func readAnswers(ctx context.Context, r io.Reader, answers chan<- extraAnswer) {
	sc := bufio.NewScanner(r)
	sc.Buffer(make([]byte, 64<<10), 16<<20) // a WAV as base64 in one line
	for sc.Scan() {
		var a extraAnswer
		if json.Unmarshal(sc.Bytes(), &a) != nil {
			return
		}
		select {
		case answers <- a:
		case <-ctx.Done():
			return
		}
	}
}

// tailBuffer keeps the end of the worker's stderr for error messages.
type tailBuffer struct {
	mu sync.Mutex
	b  []byte
}

func (t *tailBuffer) Write(p []byte) (int, error) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.b = append(t.b, p...)
	if n := len(t.b) - extraStderrKept; n > 0 {
		t.b = bytes.Clone(t.b[n:])
	}
	return len(p), nil
}

func (t *tailBuffer) last() string {
	t.mu.Lock()
	defer t.mu.Unlock()
	return lastLine(t.b)
}
