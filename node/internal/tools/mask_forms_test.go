package tools

import (
	"strings"
	"testing"
	"time"
)

func TestMaskReadsWhatBelongsToAName(t *testing.T) {
	for _, c := range []struct{ exts, text string }{
		// the argument behind the name
		{"go", `os.Setenv("PASSWORD", "horse")`},
		{"py", `os.environ.setdefault("PASSWORD", "horse")`},
		{"py", `x = os.environ.get("PASSWORD", default="horse")`},
		{"js", `define('PASSWORD', 'horse');`},
		{"js", `headers.set("Authorization", "Bearer " + "horse")`},
		{"go", "t.Setenv(\"PASSWORD\",\n\t\"horse\")"},
		{"py", `setattr(cfg, "password", "horse")`},
		{"py", `save("password", "horse staple")`},
		{"py", `run(["mysql", "--password", "horse"])`},
		{"py", `p.add_argument("--password", default="horse")`},
		// comparisons and members
		{"py js", `if ("horse" == cfg.password) {`},
		{"js", `if ('horse' === user.password) {}`},
		{"py", `if password in ("horse", "horse"):`},
		{"py", `if password not in ["horse"]:`},
		{"py", `if password.lower() == "horse":`},
		{"py", `if password.get_secret_value() == "horse":`},
		{"js", `if (password.trim().toLowerCase() === "horse") {`},
		{"py js", `x["password"]["a"] = "horse"`},
		{"py js", `x["password"].value = "horse"`},
		{"py js", `passwords["a"] = "horse"`},
		// the next lines
		{"js go", "const password = base\n  + \"horse\";"},
		{"js", "const password = ok\n  ? \"horse\"\n  : \"horse\";"},
		{"js", "const password = env.P\n\n  // or\n  ?? \"horse\";"},
		{"js", "const password = env.P\n  || \"horse\";"},
		{"rs", "let password = env::var(NAME)\n    .ok()\n    .unwrap_or(\"horse\".into());"},
		{"py js", "password = pick(\n    name,\n    \"horse\",\n)"},
		{"py js", "passwords = [\n    \"horse7\",\n    \"b\",\n]"},
		{"py js", "passwords = {\n    \"a\": \"horse7\",\n}"},
	} {
		for _, ext := range append(strings.Fields(c.exts), "md") {
			for _, text := range []string{c.text, strings.ReplaceAll(c.text, "\n", "\r\n")} {
				got, n := MaskLinesSource("a."+ext, text)
				if strings.Contains(got, "horse") || n == 0 {
					t.Errorf("%s %q: %q", ext, text, got)
				}
				if strings.Count(got, "\r\n") != strings.Count(text, "\r\n") {
					t.Errorf("%s %q: line ends changed: %q", ext, text, got)
				}
				if again, _ := MaskLinesSource("a."+ext, got); again != got {
					t.Errorf("%s %q: %q, again %q", ext, text, got, again)
				}
			}
		}
	}
}

func TestMaskReadsAWordInALineThatIsNoCode(t *testing.T) {
	for _, text := range []string{"password: horse", "  DB_PASSWORD=horse", "  - DB_PASSWORD=horse\r", "export DB_PASSWORD=horse", "ENV TOKEN=horse"} {
		for _, ext := range []string{"go", "py", "js", "rs"} {
			if got, _ := MaskLinesSource("a."+ext, "x\n"+text+"\ny"); strings.Contains(got, "horse") {
				t.Errorf("%s %q: %q", ext, text, got)
			}
		}
	}
}

func TestMaskKeepsCodeNextToAName(t *testing.T) {
	for _, c := range []struct{ ext, text string }{
		{"py", `if key in ("password", "horse"):`},
		{"py", `names = ["password", "horse"]`},
		{"py", `f(("password", "horse"))`},
		{"py", `run(["mysql", "--password", "--horse"])`},
		{"py", `p.add_argument("--password", help="horse")`},
		{"py", `raise OidcError("bad_token", "horse is not known")`},
		{"py", `raise _http(422, "secret_blocked", "the text holds a horse")`},
		{"js", `t("password", "your horse")`},
		{"py", `assert secretary.lines(sm, other) == "horse"`},
		{"py", "    token: str"}, {"js", "  token: string"}, {"py", "  token=token"}, {"py", "  password: Password"},
		{"js", "const token = useCallback(\n  async () => {\n    say(\"horse\");\n  }, [])"},
		{"js", "const token = f(a);\nsay(\"horse\");"},
		{"py", "tokens = [\n    \"and\",\n    \"or\",\n]"},
	} {
		if got, n := MaskLinesSource("a."+c.ext, c.text); got != c.text || n != 0 {
			t.Errorf("%s %q: %q", c.ext, c.text, got)
		}
	}
}

func TestLongLinesOfNamesTakeLittleTime(t *testing.T) {
	for _, part := range []string{
		`set("password", "a"), `, `"a" == password `, `password["a"]`, `password["a"]=`, `password in (`, `x.lower()`, `"password",`,
		`f("password",`, `["--password",`, `password.lower(`, `"password"`, `password[`, `"a" `, "password(",
	} {
		text := strings.Repeat(part, (32<<10)/len(part))
		for _, ext := range []string{"js", "md"} {
			at := time.Now()
			MaskLinesSource("a."+ext, text)
			if d := time.Since(at); d > 20*time.Second {
				t.Errorf("%s %s: %s", ext, part, d)
			}
		}
	}
}

func TestMaskReadsTheEndOfAKey(t *testing.T) {
	line := strings.Repeat("horse+A1", 8)
	for _, stop := range []string{"-----END PRIVATE KEY-----", "-----END PGP PRIVATE KEY BLOCK-----", "---- END SSH2 PRIVATE KEY ----", "Private-MAC: 00aa"} {
		for _, end := range []string{"\n", "\r\n"} {
			text := strings.Join([]string{"[cut]", line, line, "horse==", "=horse", stop, "after"}, end)
			for _, mask := range []func(string) (string, int){Mask, MaskLines} {
				got, _ := mask(text)
				if strings.Contains(got, "horse") || !strings.HasPrefix(got, "[cut]") || !strings.HasSuffix(got, "after") {
					t.Errorf("%q: %q", text, got)
				}
			}
			if got, _ := MaskLines(text); strings.Count(got, end) != strings.Count(text, end) {
				t.Errorf("%q: lines changed: %q", text, got)
			}
		}
	}
	public := line + "\n-----END PUBLIC KEY-----"
	if got, _ := Mask(public); got != public {
		t.Errorf("%q", got)
	}
}

func TestMaskJSONReadsTheElementsOfAPageTogether(t *testing.T) {
	for in, want := range map[string]string{
		`{"nodes":[{"name":"Password:","role":"text"},{"name":"horse","role":"text"},{"name":"Save","role":"button"}]}`:       `{"nodes":[{"name":"Password:","role":"text"},{"name":"«masked:secret_key»","role":"text"},{"name":"Save","role":"button"}]}`,
		`{"nodes":[{"name":"API token","role":"textbox","state":{"focused":true,"value":"horse"}}]}`:                          `{"nodes":[{"name":"API token","role":"textbox","state":{"focused":true,"value":"«masked:secret_key»"}}]}`,
		`["text|Password:","text|horse","link|Home"]`:                                                                         `["text|Password:","«masked:secret_key»","link|Home"]`,
		`{"nodes":[{"name":"Password:","role":"heading"},{"name":"Password:","role":"text"},{"name":"horse","role":"text"}]}`: `{"nodes":[{"name":"Password:","role":"heading"},{"name":"Password:","role":"text"},{"name":"«masked:secret_key»","role":"text"}]}`,
		`{"nodes":[{"name":"API token:","role":"text"},{"name":"horse77","role":"button"},{"name":"Copy","role":"button"}]}`:  `{"nodes":[{"name":"API token:","role":"text"},{"name":"«masked:secret_key»","role":"button"},{"name":"Copy","role":"button"}]}`,
	} {
		got, n, err := MaskJSON([]byte(in))
		if err != nil || n != 1 || string(got) != want {
			t.Errorf("%s: %s, %d, %v", in, got, n, err)
		}
	}
	for _, in := range []string{
		`{"nodes":[{"name":"Passwords","role":"link"},{"name":"horse","role":"link"}]}`,
		`{"nodes":[{"name":"Name:","role":"text"},{"name":"horse","role":"text"}]}`,
		// a form: a label, its field, and the buttons behind it
		`{"nodes":[{"name":"Password:","role":"text"},{"name":"Password:","role":"textbox"},{"name":"Sign in","role":"button"}]}`,
		`{"nodes":[{"name":"Password:","role":"text"},{"name":"At least 8 letters","role":"textbox"}]}`,
		`{"nodes":[{"name":"Password:","role":"text"},{"name":"Change","role":"link"}]}`,
		`["text|Password:","textbox|Password:","button|Sign in"]`,
		`{"nodes":[{"name":"Show password","role":"checkbox","state":{"checked":false}}]}`,
	} {
		if got, n, err := MaskJSON([]byte(in)); err != nil || n != 0 || string(got) != in {
			t.Errorf("%s: %s, %d, %v", in, got, n, err)
		}
	}
}
