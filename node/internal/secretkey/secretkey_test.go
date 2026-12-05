package secretkey

import "testing"

func TestIs(t *testing.T) {
	for _, k := range []string{
		"DB_PASSWORD", "apiToken", "X-Auth", "com.example.api-token",
		"traefik.http.middlewares.a.basicauth.users", "traefik.http.middlewares.a.digestauth.users",
	} {
		if !Is(k) {
			t.Errorf("%s names a secret", k)
		}
	}
	for _, k := range []string{"com.docker.compose.project", "author", "n_tokens", "passed", "traefik.http.routers.a.rule"} {
		if Is(k) {
			t.Errorf("%s names no secret", k)
		}
	}
}
