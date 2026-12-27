package workshop

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"sort"
	"strings"
	"time"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/providers/capability"
)

// repo.build_node and repo.build_list (E6-01 S3): cross-build topcoat-node from the worktree in a
// throw-away container and keep the unsigned binaries in the node's own output folder
// (<workshop>/out/<repo>/<version>/). The command is fixed here, like a test template; the
// repository supplies only the source. Nothing is signed, uploaded or announced: that stays with
// the maintainer (D52). The hub image is not built here: it needs a rootless image builder, which
// is decided after a spike on the server (brief E6-01-dev-workshop).
const (
	buildKey        = protocol.WorkshopBuildNode
	buildSeconds    = 900
	maxArtefacts    = 12
	maxArtefactMB   = 200
	outDirName      = "out"
	versionPatternS = `^[0-9A-Za-z][0-9A-Za-z._+-]{0,39}$`
)

var versionRe = regexp.MustCompile(versionPatternS)

// buildCmd runs the repository's own release script from node/ with the version as an argument
// (never spliced into the command line). The script is the one `make build` and the maintainer use.
var buildCmd = []string{"sh", "-c", `cd node && bash ../scripts/build-node-release.sh "$0" /work/.out`}

// A build with a network (build-node in network_templates) runs in two steps, so that nothing of
// the worktree ever runs with a network: the worktree's script, its go.mod and its code are the
// model's, and the Go module proxy fetches any module path it is asked for, from any host.
//  1. modules: only the default branch's node/go.mod and node/go.sum (from origin, which only the
//     person changes), `go mod download` into a module cache, with the network;
//  2. build: the worktree with that cache and no network at all, GOFLAGS=-mod=readonly and
//     GOPROXY=off: a module the default branch does not list fails the build instead of being
//     fetched.
const modCacheDir = ".gomodcache"

var modDownloadCmd = []string{"sh", "-c", "cd /work && go mod download"}

// modEnv is the environment of the module step: no workspace file (a go.work could add modules),
// the toolchain of the image, a cache the node can remove afterwards.
var modEnv = []string{"GOWORK=off", "GOTOOLCHAIN=local", "GOFLAGS=-modcacherw", "GOMODCACHE=/work/" + modCacheDir}

// offlineBuildEnv is the environment of the build step after a module step.
var offlineBuildEnv = []string{
	"GOTOOLCHAIN=local", "GOPROXY=off", "GOFLAGS=-mod=readonly -modcacherw",
	"GOMODCACHE=/work/" + modCacheDir,
}

// defaultModules writes the default branch's node/go.mod and node/go.sum (when it has one) into
// to, and says whether the worktree's differ from them.
func (w *Workshop) defaultModules(ctx context.Context, dir, branch, to string) (changed bool, err error) {
	ref := "origin/" + branch
	mod, err := w.git(ctx, dir, nil, "", "show", ref+":node/go.mod")
	if err != nil {
		return false, inputErr("the default branch %s has no node/go.mod: a build with a network gets its modules from there", branch)
	}
	if err := os.MkdirAll(to, 0o755); err != nil { //nolint:gosec // G301: mounted into the module container like the worktree copy
		return false, err
	}
	if err := os.WriteFile(filepath.Join(to, "go.mod"), []byte(mod), 0o644); err != nil { //nolint:gosec // G306: read by the container's user
		return false, err
	}
	if sum, err := w.git(ctx, dir, nil, "", "show", ref+":node/go.sum"); err == nil {
		if err := os.WriteFile(filepath.Join(to, "go.sum"), []byte(sum), 0o644); err != nil { //nolint:gosec // G306: as above
			return false, err
		}
	}
	// the worktree against the default branch (committed or not)
	_, diffErr := w.git(ctx, dir, nil, "", "diff", "--quiet", ref, "--", "node/go.mod", "node/go.sum")
	return diffErr != nil, nil
}

// artifact is one file a build produced.
type artifact struct {
	Name   string `json:"name"`
	Bytes  int64  `json:"bytes"`
	SHA256 string `json:"sha256"`
}

func (w *Workshop) outDir(repo, version string) string {
	return filepath.Join(w.dir, outDirName, repo, version)
}

func (w *Workshop) capBuildNode() capability.Capability {
	return wcap{
		name: "repo.build_node",
		desc: "Cross-build topcoat-node (Linux and Windows) from the worktree in a throw-away container and keep the UNSIGNED binaries in the workshop's output folder. Needs a node/ directory in the repository. Returns file names, sizes and SHA-256. Signing, uploading and rolling out stay with the maintainer. One build at a time per node." + longDesc,
		schema: `{"type":"object","additionalProperties":false,"required":["repo","version"],"properties":{` + repoProp + `,` +
			`"version":{"type":"string","minLength":1,"maxLength":40,"pattern":"` + versionPatternS + `","description":"the version string built in, e.g. 0.1.6-dev1"},` + longProps + `}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct {
				Repo    string `json:"repo"`
				Version string `json:"version"`
				Wait    int    `json:"wait_seconds"`
				JobID   string `json:"job_id"`
			}
			if err := decode(raw, &in); err != nil {
				return nil, err
			}
			if !versionRe.MatchString(in.Version) {
				return nil, inputErr("the version may hold letters, digits and . _ + - (at most 40 characters)")
			}
			spec, err := w.specFor(ctx)
			if err != nil {
				return nil, err
			}
			dir, err := w.clone(in.Repo)
			if err != nil {
				return nil, err
			}
			rc := w.o.RunnerConfig
			image := rc.Images[buildKey]
			if image == "" {
				return nil, inputErr("this node has no image for builds (config.tools.workshop.runner.images[%s])", buildKey)
			}
			if st, err := os.Stat(filepath.Join(dir, "node", "cmd", "topcoat-node")); err != nil || !st.IsDir() {
				return nil, inputErr("this repository has no node/cmd/topcoat-node: repo.build_node builds Topcoat's node")
			}
			network := ""
			if rc.Network != "" && slices.Contains(rc.NetworkTemplates, buildKey) {
				network = rc.Network // for the module step only
			}
			c := longCall{kind: "repo.build_node", repo: in.Repo, key: in.Version, jobID: in.JobID, wait: in.Wait, alone: true}
			return w.long(ctx, c, func(ctx context.Context, step *longStep) (any, error) {
				return w.buildNode(ctx, step, spec, dir, in.Version, image, network)
			})
		},
	}
}

// buildNode is the build itself. The repository is locked only while its files are read: the build
// works on a copy.
func (w *Workshop) buildNode(ctx context.Context, step *longStep, spec Spec, dir, version, image, network string) (any, error) {
	repo, rc := step.repo, w.o.RunnerConfig
	run := filepath.Join(w.dir, ".runs", fmt.Sprintf("%s-build-%d", repo, w.o.Now().UnixNano()))
	defer os.RemoveAll(run)
	deps := run + "-modules" // step 1: the default branch's modules
	defer os.RemoveAll(deps)
	branch, changed, err := w.buildSources(ctx, repo, dir, spec.Branch, run, deps, network != "")
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(filepath.Join(run, ".out"), 0o755); err != nil { //nolint:gosec // G301: mounted into the build container like the worktree copy (copyWorktree, 0755)
		return nil, err
	}
	limits := func(j Job) Job {
		j.Template, j.Image, j.OnOutput = buildKey, image, step.setLog
		j.MemoryMB, j.CPUMilli = orDefault(rc.MemoryMB, defaultTestMemoryMB), orDefault(rc.CPUMilli, defaultTestCPUMilli)
		j.TmpMB = orDefault(rc.TmpMB, defaultTestTmpMB)
		j.Timeout = time.Duration(orDefault(rc.TimeoutSeconds, buildSeconds)) * time.Second
		return j
	}
	reply := map[string]any{
		"repo": repo, "version": version, "branch": branch,
		"built": false, "signed": false, "network": network != "", "base": spec.Branch,
	}
	job := limits(Job{Cmd: append(append([]string{}, buildCmd...), version), Dir: w.hostPath(run)})
	if network != "" {
		// step 1: the default branch's modules, with the network; nothing of the worktree
		res, err := w.o.Runner.Run(ctx, limits(Job{Cmd: modDownloadCmd, Dir: w.hostPath(deps), Network: network, Env: modEnv}))
		if err != nil {
			return nil, fmt.Errorf("the module download could not start: %w", err)
		}
		if res.ExitCode != 0 || res.TimedOut {
			reply["step"] = "modules"
			reply["exit_code"], reply["timed_out"] = res.ExitCode, res.TimedOut
			reply["duration_ms"], reply["output"] = res.Duration.Milliseconds(), maskedTail(res.Output)
			return reply, nil
		}
		// a .gomodcache of the worktree's own is replaced by the one just downloaded
		if err := os.RemoveAll(filepath.Join(run, modCacheDir)); err != nil {
			return nil, err
		}
		if err := os.Rename(filepath.Join(deps, modCacheDir), filepath.Join(run, modCacheDir)); err != nil {
			return nil, fmt.Errorf("the module cache could not be moved: %w", err)
		}
		defer os.RemoveAll(filepath.Join(run, modCacheDir))
		// step 2: the build, without a network
		job.Env = offlineBuildEnv
		if changed {
			reply["modules_note"] = "node/go.mod or node/go.sum differ from " + spec.Branch +
				": the build gets only the default branch's modules (a module it does not list fails the build)"
		}
	}
	res, err := w.o.Runner.Run(ctx, job)
	if err != nil {
		return nil, fmt.Errorf("the build could not start: %w", err)
	}
	reply["exit_code"], reply["timed_out"] = res.ExitCode, res.TimedOut
	reply["duration_ms"], reply["output"] = res.Duration.Milliseconds(), maskedTail(res.Output)
	if res.ExitCode != 0 || res.TimedOut {
		return reply, nil
	}
	files, err := w.keepArtifacts(filepath.Join(run, ".out"), w.outDir(repo, version))
	if err != nil {
		return nil, err
	}
	reply["built"] = len(files) > 0
	reply["artefacts"] = files //nolint:misspell // wire field read by the web GUI (DevWorkshop.tsx)
	reply["folder"] = filepath.ToSlash(filepath.Join(outDirName, repo, version))
	return reply, nil
}

// buildSources copies what a build reads from the worktree, in one piece: the worktree to run and,
// for a build with a network, the default branch's module files to deps (changed: the worktree's
// differ from them).
func (w *Workshop) buildSources(ctx context.Context, repo, dir, def, run, deps string, modules bool) (branch string, changed bool, err error) {
	unlock := w.lock(repo)
	defer unlock()
	if err := w.copyWorktree(ctx, dir, run); err != nil {
		return "", false, err
	}
	if modules {
		if changed, err = w.defaultModules(ctx, dir, def, deps); err != nil {
			return "", false, err
		}
	}
	return w.currentBranch(ctx, dir), changed, nil
}

// keepArtifacts moves the regular files of a finished build to the output folder of the version
// (replacing an earlier build of the same version) and describes them.
func (w *Workshop) keepArtifacts(from, to string) ([]artifact, error) {
	entries, err := os.ReadDir(from)
	if err != nil {
		return nil, err
	}
	if len(entries) > maxArtefacts {
		return nil, inputErr("the build produced %d files; at most %d are kept", len(entries), maxArtefacts)
	}
	var total int64
	for _, e := range entries {
		info, err := e.Info()
		if err != nil || !info.Mode().IsRegular() {
			return nil, inputErr("the build produced %q, which is not a plain file", e.Name())
		}
		total += info.Size()
	}
	if total > int64(maxArtefactMB)<<20 {
		return nil, inputErr("the build output is larger than %d MB", maxArtefactMB)
	}
	if err := os.RemoveAll(to); err != nil {
		return nil, err
	}
	if err := os.MkdirAll(to, 0o755); err != nil { //nolint:gosec // G301: unsigned build output for the maintainer to sign, not secret; files are 0644 too
		return nil, err
	}
	var files []artifact
	for _, e := range entries {
		dst := filepath.Join(to, e.Name())
		if err := copyFile(filepath.Join(from, e.Name()), dst, 0o644); err != nil {
			return nil, err
		}
		a, err := describe(dst)
		if err != nil {
			return nil, err
		}
		files = append(files, a)
	}
	sort.Slice(files, func(i, j int) bool { return files[i].Name < files[j].Name })
	return files, nil
}

func describe(p string) (artifact, error) {
	f, err := os.Open(p)
	if err != nil {
		return artifact{}, err
	}
	defer f.Close()
	h := sha256.New()
	n, err := io.Copy(h, f)
	if err != nil {
		return artifact{}, err
	}
	return artifact{Name: filepath.Base(p), Bytes: n, SHA256: hex.EncodeToString(h.Sum(nil))}, nil
}

func (w *Workshop) capBuildList() capability.Capability {
	return wcap{
		name: "repo.build_list", readOnly: true,
		desc:   "The builds kept in the workshop's output folder for a repository: version, files, sizes and SHA-256.",
		schema: `{"type":"object","additionalProperties":false,"required":["repo"],"properties":{` + repoProp + `}}`,
		run: func(ctx context.Context, raw json.RawMessage) (any, error) {
			var in struct {
				Repo string `json:"repo"`
			}
			if err := decode(raw, &in); err != nil {
				return nil, err
			}
			if _, err := w.repoDir(in.Repo); err != nil {
				return nil, err
			}
			base := filepath.Join(w.dir, outDirName, in.Repo)
			versions, err := os.ReadDir(base)
			if err != nil {
				if os.IsNotExist(err) {
					return map[string]any{"repo": in.Repo, "builds": []any{}}, nil
				}
				return nil, err
			}
			var builds []map[string]any
			for _, v := range versions {
				if !v.IsDir() || !versionRe.MatchString(v.Name()) {
					continue
				}
				entries, _ := os.ReadDir(filepath.Join(base, v.Name()))
				var files []artifact
				var newest time.Time
				for _, e := range entries {
					info, err := e.Info()
					if err != nil || !info.Mode().IsRegular() {
						continue
					}
					a, err := describe(filepath.Join(base, v.Name(), e.Name()))
					if err != nil {
						continue
					}
					files = append(files, a)
					if info.ModTime().After(newest) {
						newest = info.ModTime()
					}
				}
				builds = append(builds, map[string]any{
					"version": v.Name(), "files": files, "built_at": newest.UTC().Format(time.RFC3339),
					"folder": filepath.ToSlash(filepath.Join(outDirName, in.Repo, v.Name())), "signed": false,
				})
			}
			sort.Slice(builds, func(i, j int) bool { return builds[i]["built_at"].(string) > builds[j]["built_at"].(string) })
			if len(builds) > 20 {
				builds = builds[:20]
			}
			return map[string]any{"repo": in.Repo, "builds": builds, "unsigned": true, "where": strings.TrimSpace(w.dir) + "/" + outDirName + "/" + in.Repo}, nil
		},
	}
}
