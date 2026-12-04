// Package secretkey tells key names that hold secrets (environment variables, config keys,
// container labels). The node's masker and the Docker read proxy share it.
package secretkey

import (
	"regexp"
	"strings"
	"unicode"
)

var camelBoundary = regexp.MustCompile(`([a-z0-9])([A-Z])`)

// secretParts are key-name words that say the value is a secret when they stand alone
// (DB_PASS, apiPw, X-Auth); as substrings they would hide "passed", "author" or "n_tokens".
var secretParts = map[string]bool{
	"pass": true, "pw": true, "pwd": true, "auth": true, "authorization": true, "authorisation": true,
	"salt": true, "jwt": true, "dsn": true, "psk": true, "token": true,
}

// secretSubstrings are specific enough to count inside a longer name (OPENVPN_PASSWORD,
// WIREGUARD_PRIVATE_KEY, clientSecret); matched against the name without separators.
var secretSubstrings = []string{
	"password", "passwd", "passphrase", "secret", "credential", "privatekey", "apikey", "accesskey",
	"signingkey", "encryptionkey", "licensekey", "bearer", "cookie", "webhook", "connectionstring",
	"basicauth", "digestauth", "accesstoken", "refreshtoken", "authtoken", "apitoken", "idtoken", "bottoken",
}

// Is says a key or variable name names a secret (DB_PASSWORD, apiToken, X-Auth, a label such as
// com.example.api-token), so its value must not be shown.
func Is(key string) bool {
	parts := strings.FieldsFunc(strings.ToLower(camelBoundary.ReplaceAllString(key, "${1}_${2}")), func(r rune) bool {
		return !unicode.IsLetter(r) && !unicode.IsDigit(r)
	})
	for _, p := range parts {
		if secretParts[p] {
			return true
		}
	}
	joined := strings.Join(parts, "")
	for _, w := range secretSubstrings {
		if strings.Contains(joined, w) {
			return true
		}
	}
	return false
}
