package workshop

import (
	"context"
	"crypto/sha256"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"sync"
	"time"

	"topcoat/node/internal/tools"
)

// Steps that may take minutes: the first clone of repo.sync, workshop.clone and repo.build_node.
// Like a background test run, such a step does not belong to the call that started it: the call
// waits a few seconds, then answers {running: true, job_id}, and the step goes on in the node. The
// same capability with that job_id waits for the rest and gives the result. The step holds no
// lock on the repository while it works, so other calls are not held up by it.
const (
	defaultStepWait = 15 // seconds a call waits when it does not say (a call itself has 20 s)
	stepMargin      = time.Second
	cloneTimeout    = 15 * time.Minute
	cloneSizeCheck  = 2 * time.Second
	clonesDir       = ".clones" // clones on their way in, deleted at the start of the node
)

const longProps = `"wait_seconds":{"type":"integer","minimum":1,"maximum":15,"description":"answer after this long at the latest; the work goes on by itself"},` +
	`"job_id":{"type":"string","pattern":"^[0-9a-f]{24}$","description":"the job_id of an answer with running: true: wait for that work instead of starting it"}`

const longDesc = " It can take minutes: an answer with running: true is not a result yet, the work goes on. Call again with the same input and its job_id until running is gone."

// longStep is one such step. key says what it works on besides the repository.
type longStep struct {
	id, kind, repo, key string
	started             time.Time
	done                chan struct{}

	mu       sync.Mutex
	log      string
	finished time.Time // zero while it works
	result   any
	err      error
	told     bool // somebody got the result
}

func (s *longStep) ended() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return !s.finished.IsZero()
}

func (s *longStep) setLog(tail string) {
	s.mu.Lock()
	s.log = tail
	s.mu.Unlock()
}

// longCall is what a call says about the step it wants.
type longCall struct {
	kind, repo, key string
	jobID           string
	wait            int
	// strict: a call without wait_seconds never answers "running" (workshop.clone: a hub that
	// does not know the answer would take it for a finished clone)
	strict bool
	// adopt: a finished step whose result nobody got yet is the answer to a new call for the same
	// (a clone cannot be made twice; the hub may have been restarted meanwhile)
	adopt bool
	// alone: only one step of this kind at a time on this node
	alone bool
}

// remoteKey says which remote a clone is of and with whose access: a clone is only shared by calls
// that could each have made it. The token itself is not kept.
func remoteKey(url string, auth *authHeader) string {
	if auth == nil {
		return url
	}
	return fmt.Sprintf("%s %x", url, sha256.Sum256([]byte(auth.value)))
}

// long runs work as a long step, or waits for the one that is running already.
func (w *Workshop) long(ctx context.Context, c longCall, work func(ctx context.Context, s *longStep) (any, error)) (any, error) {
	s, err := w.longFor(ctx, c, work)
	if err != nil {
		return nil, err
	}
	var enough <-chan time.Time
	if c.wait > 0 || !c.strict {
		wait := time.Duration(min(orDefault(c.wait, defaultStepWait), defaultStepWait)) * time.Second
		if end, ok := ctx.Deadline(); ok {
			wait = max(min(wait, time.Until(end)-stepMargin), 0)
		}
		t := time.NewTimer(wait)
		defer t.Stop()
		enough = t.C
	}
	select {
	case <-s.done:
	case <-enough:
	case <-ctx.Done():
		return nil, ctx.Err()
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.finished.IsZero() {
		if ctx.Err() == nil { // a call that is over reaches nobody
			s.told = true
		}
		return s.result, s.err
	}
	m := map[string]any{
		"repo": s.repo, "running": true, "job_id": s.id, "elapsed_ms": w.o.Now().Sub(s.started).Milliseconds(),
	}
	if s.log != "" {
		m["log"] = maskedTail(s.log)
	}
	return m, nil
}

// longFor finds the step a call asks for, or starts it.
func (w *Workshop) longFor(ctx context.Context, c longCall, work func(ctx context.Context, s *longStep) (any, error)) (*longStep, error) {
	now := w.o.Now()
	w.stepsMu.Lock()
	defer w.stepsMu.Unlock()
	w.gcSteps(now)
	if c.jobID != "" {
		s, ok := w.steps[c.jobID]
		if !ok || s.kind != c.kind || s.repo != c.repo {
			return nil, inputErr("no step %q of repository %q on this node (it ended long ago or the node was restarted): start it again", c.jobID, c.repo)
		}
		return s, nil
	}
	for _, s := range w.steps {
		if s.kind != c.kind {
			continue
		}
		same := s.repo == c.repo && s.key == c.key
		if s.ended() {
			s.mu.Lock()
			waiting := !s.told && s.err == nil
			s.mu.Unlock()
			if c.adopt && same && waiting {
				return s, nil
			}
			continue
		}
		if same {
			return s, nil
		}
		if c.alone || s.repo == c.repo {
			return nil, inputErr("this node is still busy with %s of %q: try again when it has ended", c.kind, s.repo)
		}
	}
	s := &longStep{id: newRunID(), kind: c.kind, repo: c.repo, key: c.key, started: now, done: make(chan struct{})}
	// the step keeps what the call carries (the repository and its token), not the call's end; each
	// kind of work has its own time limit
	sctx := context.WithoutCancel(ctx)
	w.steps[s.id] = s
	go func() {
		result, err := guardedStep(sctx, s, work)
		s.mu.Lock()
		s.result, s.err, s.finished = result, err, w.o.Now()
		s.mu.Unlock()
		close(s.done)
	}()
	return s, nil
}

// guardedStep turns a panic of the work into a failed step: outside a call nobody else catches it,
// and it would end the node.
func guardedStep(ctx context.Context, s *longStep, work func(ctx context.Context, s *longStep) (any, error)) (result any, err error) {
	defer func() {
		if r := recover(); r != nil {
			result, err = nil, fmt.Errorf("%s failed with an internal error", s.kind)
		}
	}()
	return work(ctx, s)
}

// gcSteps forgets ended steps that are old or too many. Caller holds w.stepsMu.
func (w *Workshop) gcSteps(now time.Time) {
	var ended []*longStep
	for id, s := range w.steps {
		if !s.ended() {
			continue
		}
		if now.Sub(s.finished) > keepFinished {
			delete(w.steps, id)
			continue
		}
		ended = append(ended, s)
	}
	if len(ended) > keepMax {
		sort.Slice(ended, func(i, j int) bool { return ended[i].finished.Before(ended[j].finished) })
		for _, s := range ended[:len(ended)-keepMax] {
			delete(w.steps, s.id)
		}
	}
}

// maskedTail is the end of a program's output, without what looks like a secret.
func maskedTail(s string) string {
	out, _ := tools.Mask(s)
	if len(out) > testOutputBytes {
		out = "[… earlier output left out]\n" + out[len(out)-testOutputBytes:]
	}
	return out
}

// cloneAside clones into a folder of its own and returns it; the caller renames it to its place.
// Until then the repository is not there, for every other call. A clone that grows beyond the
// workshop's limit is stopped on the way: it has minutes now, not seconds.
func (w *Workshop) cloneAside(ctx context.Context, name string, auth *authHeader, args ...string) (string, error) {
	base := filepath.Join(w.dir, clonesDir)
	if err := os.MkdirAll(base, 0o700); err != nil {
		return "", err
	}
	dir, err := os.MkdirTemp(base, name+"-")
	if err != nil {
		return "", err
	}
	cctx, cancel := context.WithCancel(ctx)
	watched := make(chan struct{})
	tooBig := false
	go func() {
		defer close(watched)
		t := time.NewTicker(cloneSizeCheck)
		defer t.Stop()
		for {
			select {
			case <-cctx.Done():
				return
			case <-t.C:
				if dirSizeMB(dir) > w.o.MaxRepoMB {
					tooBig = true
					cancel()
					return
				}
			}
		}
	}()
	_, err = w.gitWithin(cctx, cloneTimeout, "", auth, "", append(args, dir)...)
	cancel()
	<-watched
	mb := dirSizeMB(dir)
	switch {
	case tooBig || (err == nil && mb > w.o.MaxRepoMB):
		err = inputErr("the repository is %d MB or more, larger than the %d MB this workshop keeps", mb, w.o.MaxRepoMB)
	case err != nil:
		err = fmt.Errorf("clone failed: %w", err)
	default:
		return dir, nil
	}
	_ = os.RemoveAll(dir)
	return "", err
}
