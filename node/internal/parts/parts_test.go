//go:build !windows

// Parts are containers of a Linux host's stack, reached over unix:///path sockets only (#845).

package parts

import (
	"context"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"topcoat/node/internal/protocol"
	"topcoat/node/internal/version"
)

func serve(t *testing.T, h http.Handler) string {
	t.Helper()
	sock := filepath.Join(t.TempDir(), "p.sock")
	ln, err := net.Listen("unix", sock)
	if err != nil {
		t.Fatal(err)
	}
	srv := &http.Server{Handler: h}
	go func() { _ = srv.Serve(ln) }()
	t.Cleanup(func() { _ = srv.Shutdown(context.Background()) })
	return sock
}

func probe(sock, kind string) protocol.PartInfo {
	return Probe(context.Background(), Spec{Name: kind, Kind: kind, Socket: "unix://" + sock})
}

func TestAPartOfTheRightKindAndVersionIsOK(t *testing.T) {
	sock := serve(t, WithStatus(protocol.PartDockerRead, http.NotFoundHandler()))
	got := probe(sock, protocol.PartDockerRead)
	if got.State != protocol.PartOK || got.Version != version.Version || got.Detail != "" {
		t.Fatalf("got %+v", got)
	}
}

func TestTheStatusPathAnswersOnlyAPlainGet(t *testing.T) {
	next := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { http.Error(w, "forbidden", http.StatusForbidden) })
	h := WithStatus(protocol.PartDockerRead, next)
	for _, tc := range []struct{ method, target string }{
		{http.MethodPost, StatusPath},
		{http.MethodGet, StatusPath + "?x=1"},
		{http.MethodGet, "/_topcoat/part/../part"},
		{http.MethodGet, "/containers/json"},
	} {
		rec := &recorder{header: http.Header{}}
		req, _ := http.NewRequest(tc.method, "http://part"+tc.target, nil)
		h.ServeHTTP(rec, req)
		if rec.code != http.StatusForbidden {
			t.Errorf("%s %s answered %d, want it passed on", tc.method, tc.target, rec.code)
		}
	}
}

type recorder struct {
	header http.Header
	code   int
}

func (r *recorder) Header() http.Header         { return r.header }
func (r *recorder) Write(b []byte) (int, error) { return len(b), nil }
func (r *recorder) WriteHeader(c int)           { r.code = c }

func TestAMissingSocketIsMissing(t *testing.T) {
	got := probe(filepath.Join(t.TempDir(), "none.sock"), protocol.PartDockerRead)
	if got.State != protocol.PartMissing {
		t.Fatalf("got %+v", got)
	}
}

func TestASocketTheNodeMayNotOpenIsDenied(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("root opens every socket")
	}
	sock := serve(t, WithStatus(protocol.PartDockerRead, http.NotFoundHandler()))
	if err := os.Chmod(sock, 0o000); err != nil {
		t.Fatal(err)
	}
	if got := probe(sock, protocol.PartDockerRead); got.State != protocol.PartDenied {
		t.Fatalf("got %+v", got)
	}
}

func TestAnOlderPartAndAnotherVersionAreWrongVersion(t *testing.T) {
	old := serve(t, http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { http.Error(w, "forbidden", http.StatusForbidden) }))
	if got := probe(old, protocol.PartDockerRead); got.State != protocol.PartWrongVersion {
		t.Fatalf("a part before #845: %+v", got)
	}
	other := serve(t, http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`{"kind":"docker-read-proxy","version":"0.0.1"}`))
	}))
	got := probe(other, protocol.PartDockerRead)
	if got.State != protocol.PartWrongVersion || got.Version != "0.0.1" || !strings.Contains(got.Detail, "update the stack") {
		t.Fatalf("another version: %+v", got)
	}
}

func TestASocketOfAnotherKindIsAnError(t *testing.T) {
	sock := serve(t, WithStatus(protocol.PartDockerRestart, http.NotFoundHandler()))
	if got := probe(sock, protocol.PartDockerRead); got.State != protocol.PartError {
		t.Fatalf("got %+v", got)
	}
}

func TestPartsExistOnlyWithConfigParts(t *testing.T) {
	tools := &protocol.ToolsConfig{DockerHost: "unix:///run/dr/docker.sock", DockerWriteHost: "unix:///run/rs/docker.sock"}
	if s := Specs(&protocol.NodeConfig{Tools: tools}); s != nil {
		t.Fatalf("without config.parts: %+v", s)
	}
	s := Specs(&protocol.NodeConfig{Tools: tools, Parts: true})
	if len(s) != 2 || s[0].Kind != protocol.PartDockerRead || s[1].Kind != protocol.PartDockerRestart {
		t.Fatalf("got %+v", s)
	}
}

func TestTheMonitorReportsChangesAndNamesTheMissingPart(t *testing.T) {
	m := NewMonitor()
	state := protocol.PartOK
	m.SetProbe(func(_ context.Context, s Spec) protocol.PartInfo {
		return protocol.PartInfo{Name: s.Name, Kind: s.Kind, State: state}
	})
	m.Configure([]Spec{{Name: "docker-read-proxy", Kind: protocol.PartDockerRead, Socket: "unix:///x"}})
	if _, changed := m.Check(context.Background()); !changed {
		t.Fatal("the first check is a change")
	}
	if _, changed := m.Check(context.Background()); changed {
		t.Fatal("nothing changed")
	}
	if p, _ := m.Missing("docker.ps"); p != "" {
		t.Fatalf("docker.ps while the part answers: %q", p)
	}
	state = protocol.PartMissing
	if _, changed := m.Check(context.Background()); !changed {
		t.Fatal("the part stopped: a change")
	}
	if p, _ := m.Missing("docker.ps"); p != "docker-read-proxy" {
		t.Fatalf("docker.ps: %q", p)
	}
	if p, _ := m.Missing("docker.restart"); p != "" {
		t.Fatalf("docker.restart needs another part: %q", p)
	}
	if p, _ := m.Missing("system.info"); p != "" {
		t.Fatalf("system.info needs no part: %q", p)
	}
	// a half-updated stack: the part answers in another version and still serves (D132 amendment rule 4)
	state = protocol.PartWrongVersion
	if _, changed := m.Check(context.Background()); !changed {
		t.Fatal("another version: a change")
	}
	if p, _ := m.Missing("docker.ps"); p != "" {
		t.Fatalf("docker.ps with a part of another version: %q, want it kept", p)
	}
	for _, st := range []string{protocol.PartDenied, protocol.PartError} {
		state = st
		m.Check(context.Background())
		if p, _ := m.Missing("docker.ps"); p != "docker-read-proxy" {
			t.Fatalf("docker.ps with the part %s: %q", st, p)
		}
	}
}
