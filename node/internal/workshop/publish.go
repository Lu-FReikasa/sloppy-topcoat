package workshop

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"
)

// publishedRefs is where a local origin keeps the branches its remote had at the last publish.
const publishedRefs = "refs/published/"

// publishReserve is the part of a call's time that is kept for the push.
const publishReserve = 8 * time.Second

// checkCommits refuses to publish head when the message or the change of a commit that the remote
// does not have holds something that looks like a secret. Each change is read as repo.push reads it.
func (w *Workshop) checkCommits(ctx context.Context, origin, repo, head string, spec Spec) error {
	if _, err := w.bare(ctx, origin, authFor(spec), "", "fetch", "--quiet", "--no-tags", "--prune", "--", spec.URL, "+refs/heads/*:"+publishedRefs+"*"); err != nil {
		return fmt.Errorf("publish failed: %w", err)
	}
	out, err := w.bare(ctx, origin, nil, "", "rev-list", "--reverse", "--topo-order", "--parents", head, "--not", "--glob="+publishedRefs+"*")
	if err != nil {
		return err
	}
	if len(out) >= gitOutputLimit {
		return inputErr("the branch has too many commits to be checked: nothing was published")
	}
	if strings.TrimSpace(out) == "" {
		return nil
	}
	dir, remove, err := w.tempWorktree(ctx, origin, repo, head, "--detach", "--no-checkout")
	if err != nil {
		return err
	}
	defer remove()
	n := 0 // checked in this call
	for line := range strings.Lines(out) {
		ids := strings.Fields(line)
		if _, done := w.readCommits.Load(ids[0]); done { // a long history takes more than one call
			continue
		}
		if end, ok := ctx.Deadline(); ok && n > 0 && time.Until(end) < publishReserve {
			return inputErr("the branch has many commits the remote does not have, %d more were checked now and nothing is published yet: publish again to go on", n)
		}
		if err := w.checkCommit(ctx, dir, ids[0], ids[1:]); err != nil {
			return fmt.Errorf("commit %s: %w", ids[0][:12], err)
		}
		w.readCommits.Store(ids[0], true)
		n++
	}
	return nil
}

// checkCommit checks one commit in dir, a worktree without files: its index takes the commit and its
// HEAD the parent, so the change is a staged one. What a merge took over from one of its parents is
// not its own change, so a merge is fine when one parent leaves nothing to find.
func (w *Workshop) checkCommit(ctx context.Context, dir, commit string, parents []string) error {
	msg, err := w.git(ctx, dir, nil, "", "show", "--no-patch", "--format=%B", commit)
	if err != nil {
		return err
	}
	if err := checkMessage(msg); err != nil {
		return err
	}
	if len(parents) == 0 {
		tree, err := w.git(ctx, dir, nil, "", "mktree")
		if err != nil {
			return err
		}
		empty, err := w.git(ctx, dir, nil, "", "commit-tree", "-m", "empty", strings.TrimSpace(tree))
		if err != nil {
			return err
		}
		parents = []string{strings.TrimSpace(empty)}
	}
	if len(parents) > 1 { // the files that differ from those of every parent
		own, err := w.git(ctx, dir, nil, "", "diff-tree", "-r", "-c", "--name-only", "--no-commit-id", commit)
		if err != nil {
			return err
		}
		if own == "" {
			return nil
		}
	}
	if _, err := w.git(ctx, dir, nil, "", "read-tree", commit); err != nil {
		return err
	}
	var refused error
	for _, p := range parents {
		if _, err := w.git(ctx, dir, nil, "", "update-ref", "--no-deref", "HEAD", p); err != nil {
			return err
		}
		diff, err := w.git(ctx, dir, nil, "", append(diffArgs[:len(diffArgs):len(diffArgs)], "HEAD")...)
		if err != nil {
			return err
		}
		n, err := w.secretsIn(ctx, dir, diff)
		if errors.Is(err, errTooLarge) { // perhaps not against the next parent
			refused = err
			continue
		}
		if err != nil {
			return err
		}
		if n == 0 {
			return nil
		}
		refused = inputErr("the change contains %d value(s) that look like secrets: nothing was published", n)
	}
	return refused
}
