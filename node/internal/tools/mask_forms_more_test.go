package tools

import (
	"strings"
	"testing"
)

func TestMaskMoreForms(t *testing.T) {
	v := "Zq7" + "vR2pLm9XkT4wB8n"
	for _, line := range []string{
		"GET /cb?code=" + v + "&state=1",
		"COMMAND=/usr/bin/mysql -u root -p" + v,
		"COMMAND=/usr/bin/curl -s -u admin:" + v + " http://x",
		"your token is " + v,
	} {
		if got, n := Mask(line); n == 0 || strings.Contains(got, v) {
			t.Errorf("not masked: %s", got)
		}
	}
	for _, line := range []string{
		"the token is invalid", "mysql -P 3306 -h db", "ssh -p 2222 host", "exit?code=1",
	} {
		if got, n := Mask(line); n != 0 {
			t.Errorf("masked for nothing: %s", got)
		}
	}
}
