package tools

import (
	"strings"
	"testing"
	"time"
)

func TestMaskHidesSecretsAndKeepsTheRest(t *testing.T) {
	for name, c := range map[string]struct {
		in   string
		gone []string // must not survive
		keep []string // must survive
	}{
		"env file": {
			in:   "POSTGRES_USER=app\nPOSTGRES_PASSWORD=hunter2hunter2\nTZ=Europe/Berlin\nJWT_SECRET=abc.def\n",
			gone: []string{"hunter2hunter2", "abc.def"},
			keep: []string{"POSTGRES_USER=app", "TZ=Europe/Berlin", "POSTGRES_PASSWORD="},
		},
		"compose environment list": {
			in:   "    environment:\n      - DB_PASSWORD=s3cr3t-value\n      - LOG_LEVEL=debug\n      API_TOKEN: \"tok-123456\"\n",
			gone: []string{"s3cr3t-value", "tok-123456"},
			keep: []string{"LOG_LEVEL=debug", "environment:", `API_TOKEN: "«masked:secret_key»"`},
		},
		"references are not secrets": {
			in:   "      DB_PASSWORD: ${DB_PASSWORD}\n      TOKEN: $TOKEN\n",
			keep: []string{"${DB_PASSWORD}", "$TOKEN"},
		},
		"author is not auth": {
			in:   "AUTHOR=Jane\nOAUTH_TOKEN=abc123456\n",
			gone: []string{"abc123456"},
			keep: []string{"AUTHOR=Jane"},
		},
		"json log line": {
			in:   `{"level":"info","msg":"login","password":"pw-for-jane","user":"jane"}`,
			gone: []string{"pw-for-jane"},
			keep: []string{`"user":"jane"`, `"msg":"login"`},
		},
		"url credentials": {
			in:   "connecting to postgres://app:pa55w0rd@db:5432/app ...",
			gone: []string{"pa55w0rd"},
			keep: []string{"postgres://app:", "@db:5432/app"},
		},
		"bearer and jwt": {
			in:   "Authorization: Bearer abcdefghijklmnopqrstuvwx\nid_token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlMTIzNDU2",
			gone: []string{"abcdefghijklmnopqrstuvwx", "eyJhbGciOiJIUzI1NiJ9", "c2lnbmF0dXJlMTIzNDU2"},
		},
		"connection string and command line": {
			in:   "Server=db;User Id=sa;Password=Sup3rSecret;\nexec mysqld --password=topsecret123 --port=3306",
			gone: []string{"Sup3rSecret", "topsecret123"},
			keep: []string{"Server=db;", "--port=3306"},
		},
		"private key": {
			in:   "before\n-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\nAAAAB\n-----END OPENSSH PRIVATE KEY-----\nafter",
			gone: []string{"b3BlbnNzaC1rZXktdjEAAAAA", "AAAAB"},
			keep: []string{"before", "after"},
		},
		"provider keys": {
			in:   "ghp_abcdefghijklmnopqrstuvwxyz0123 and AKIAIOSFODNN7EXAMPLE and sk-abcdefghijklmnopqrstuv",
			gone: []string{"ghp_abcdefghijklmnopqrstuvwxyz0123", "AKIAIOSFODNN7EXAMPLE", "sk-abcdefghijklmnopqrstuv"},
		},
		"container ids and digests stay": {
			in:   "container 3f4a5b6c7d8e9f0a1b2c3d4e5f60718293a4b5c6d7e8f9012345678901234567 image sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
			keep: []string{"3f4a5b6c7d8e9f0a1b2c3d4e5f60718293a4b5c6d7e8f9012345678901234567", "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"},
		},
	} {
		t.Run(name, func(t *testing.T) {
			out, n := Mask(c.in)
			for _, g := range c.gone {
				if strings.Contains(out, g) {
					t.Errorf("%q survived in %q", g, out)
				}
			}
			for _, k := range c.keep {
				if !strings.Contains(out, k) {
					t.Errorf("%q was lost in %q", k, out)
				}
			}
			if len(c.gone) > 0 && n == 0 {
				t.Errorf("nothing counted as masked")
			}
			if len(c.gone) == 0 && n != 0 {
				t.Errorf("%d masks where nothing is secret: %q", n, out)
			}
		})
	}
}

func TestMaskIsIdempotentAndNamesTheRule(t *testing.T) {
	once, n := Mask("DB_PASSWORD=abcdef123456")
	twice, n2 := Mask(once)
	if once != twice || n != 1 || n2 != 0 {
		t.Fatalf("%q %d / %q %d", once, n, twice, n2)
	}
	if !strings.Contains(once, "«masked:secret_key»") {
		t.Fatal(once)
	}
}

// The line from the real-hardware test (T9): only the first secret of the line used to go.
func TestMaskInlineKeysAnywhereInTheLine(t *testing.T) {
	in := "login password=letmein123 api_key=not-a-real-key-123456 token=ghp_abcdefghijklmnopqrstuvwxyz0123"
	out, n := Mask(in)
	for _, g := range []string{"letmein123", "not-a-real-key-123456", "ghp_abcdefghijklmnopqrstuvwxyz0123"} {
		if strings.Contains(out, g) {
			t.Errorf("%q survived in %q", g, out)
		}
	}
	if !strings.HasPrefix(out, "login password=") || !strings.Contains(out, " api_key=«masked:") || !strings.Contains(out, " token=«masked:") || n != 3 {
		t.Fatalf("%q (%d)", out, n)
	}
}

func TestMaskKeysWhateverTheValueLooksLike(t *testing.T) {
	for name, c := range map[string]struct {
		in   string
		gone []string
		keep []string
	}{
		"dotenv of a vpn container": {
			in: "WIREGUARD_PRIVATE_KEY=wOEI9rqqbDwnN8/Bpp22sVz48T71vJ4fYmFWujulwUU=\nOPENVPN_USER=alice\nOPENVPN_PASSWORD=p@ss w0rd with spaces\n" +
				"SERVER_COUNTRIES=Netherlands\nFIREWALL_OUTBOUND_SUBNETS=10.0.0.0/24\n",
			gone: []string{"wOEI9rqqbDwnN8", "p@ss w0rd", "with spaces"},
			keep: []string{"OPENVPN_USER=alice", "SERVER_COUNTRIES=Netherlands", "FIREWALL_OUTBOUND_SUBNETS=10.0.0.0/24", "WIREGUARD_PRIVATE_KEY="},
		},
		"dotenv api keys and urls": {
			in: "OPENAI_API_KEY=abc\nSONARR_API_KEY=0123456789abcdef\nSTRIPE_APIKEY=x1\nDATABASE_URL=postgres://app:s3cret/with/slash@db:5432/app\n" +
				"REDIS_URL=redis://:redispw@cache:6379/0\nBROKER=amqp://guest:guest@mq/\nTZ=Europe/Berlin\n",
			gone: []string{"abc", "0123456789abcdef", "x1", "s3cret", "redispw"},
			keep: []string{"TZ=Europe/Berlin", "@db:5432/app", "@cache:6379/0", "OPENAI_API_KEY="},
		},
		"short and odd values": {
			in:   "password=1\nsecret: true\nDB_PASS=no\nclient_secret=0\n",
			gone: []string{"=1", ": true", "=no", "=0"},
		},
		"json with neighbors": {
			in:   "{\n  \"user\": \"jane\",\n  \"password\": \"pw1\",\n  \"apiKey\": \"k-2\",\n  \"n_tokens\": 512\n}\n",
			gone: []string{"pw1", "k-2"},
			keep: []string{`"user": "jane"`, `"password": "«masked:secret_key»",`, `"n_tokens": 512`},
		},
		"json inside a log line": {
			in:   `level=info msg="{\"client_secret\":\"abc123\",\"user\":\"jane\"}" pw=zzz`,
			gone: []string{"abc123", "zzz"},
			keep: []string{`\"user\":\"jane\"`, "level=info"},
		},
		"yaml": {
			in:   "auth:\n  username: jane\n  password: 'my pass'\n  credential: abc def\nprivate_key: |\n  not a pem\n",
			gone: []string{"my pass", "abc def"},
			keep: []string{"username: jane", "auth:"},
		},
		"authorization headers": {
			in:   "Authorization: Bearer short\nproxy-authorization: Basic dXNlcjpwdw==\n> GET / -H \"Authorization: Bearer tok123\"\nAuthorization: secret-without-scheme",
			gone: []string{"short", "dXNlcjpwdw", "tok123", "secret-without-scheme"},
			keep: []string{"Authorization: Bearer ", "proxy-authorization: Basic ", "-H \"Authorization: Bearer "},
		},
		"url query and userinfo": {
			in:   "GET /hook?user=jane&token=abc123&x=1 from ftp://bob:hunter2@files/x and https://h/?password=pw&a=b",
			gone: []string{"abc123", "hunter2", "=pw&"},
			keep: []string{"user=jane", "&x=1", "&a=b", "ftp://bob:"},
		},
		"connection string": {
			in:   "Server=db;User Id=sa;Password=Sup3rSecret;Encrypt=true",
			gone: []string{"Sup3rSecret"},
			keep: []string{"Server=db;", "Encrypt=true"},
		},
		"names that are no secrets": {
			in:   "passed=3 failed=0 author=jane n_tokens = 512 prompt_tokens=10 compass=north keyboard=us\nmsg: author: Jane\n",
			keep: []string{"passed=3", "author=jane", "n_tokens = 512", "prompt_tokens=10", "compass=north", "keyboard=us", "author: Jane"},
		},
	} {
		t.Run(name, func(t *testing.T) {
			out, n := Mask(c.in)
			for _, g := range c.gone {
				if strings.Contains(out, g) {
					t.Errorf("%q survived in %q", g, out)
				}
			}
			for _, k := range c.keep {
				if !strings.Contains(out, k) {
					t.Errorf("%q was lost in %q", k, out)
				}
			}
			if len(c.gone) > 0 && n == 0 {
				t.Errorf("nothing counted as masked")
			}
			if len(c.gone) == 0 && n != 0 {
				t.Errorf("%d masks where nothing is secret: %q", n, out)
			}
			again, n2 := Mask(out)
			if again != out || n2 != 0 {
				t.Errorf("not idempotent: %q -> %q (%d)", out, again, n2)
			}
		})
	}
}

func TestMaskLinesKeepsTheLines(t *testing.T) {
	const key = "-----BEGIN RSA PRIVATE KEY-----\nAAAA\n\nBBBB\n-----END RSA PRIVATE KEY-----"
	m := PrivateKeyMarker
	for name, c := range map[string]struct {
		in, out string
		n       int
	}{
		"no secret":     {"a\nb\n", "a\nb\n", 0},
		"key":           {"a\n" + key + "\nb\n", "a\n" + strings.Repeat(m+"\n", 5) + "b\n", 1},
		"text around":   {"k: \"" + key + "\" # x", "k: \"" + strings.Repeat(m+"\n", 4) + m + "\" # x", 1},
		"no end":        {"a\n-----BEGIN PRIVATE KEY-----\nAAAA\n", "a\n" + m + "\n" + m + "\n", 1},
		"other secrets": {key + "\nPASSWORD=hunter2\nc", strings.Repeat(m+"\n", 5) + "PASSWORD=«masked:password»\nc", 2},
	} {
		t.Run(name, func(t *testing.T) {
			if out, n := MaskLines(c.in); out != c.out || n != c.n {
				t.Errorf("%q (%d), want %q (%d)", out, n, c.out, c.n)
			}
			if out, _ := MaskKeyBlocks(strings.ReplaceAll(c.in, "\n", "\r\n")); strings.Count(out, "\r\n") != strings.Count(c.in, "\n") {
				t.Errorf("line ends changed: %q", out)
			}
		})
	}
}

func TestMaskReadsALongLineInOneGo(t *testing.T) {
	line := strings.Repeat("a=", 256<<10) + " token=abc"
	start := time.Now()
	out, n := Mask(line)
	if n != 1 || !strings.HasSuffix(out, " token=«masked:secret_key»") {
		t.Fatalf("masked %d: …%q", n, out[len(out)-40:])
	}
	if d := time.Since(start); d > time.Minute {
		t.Fatalf("took %s", d)
	}
}

func TestMaskReadsLongValuesInOneGo(t *testing.T) {
	start := time.Now()
	for _, part := range []string{`token="a" + `, `token=(`, `token: {"a":`, `"token"] = `, `user, token = "a", `, `token=\"`, "token='", "x::", `\`} {
		Mask(strings.Repeat(part, 1<<17/len(part)))
	}
	Mask("token=" + strings.Repeat(`\`, 1<<19))
	if d := time.Since(start); d > time.Minute {
		t.Fatalf("took %s", d)
	}
}

func TestMaskSourceKeepsCodeAndHidesLiterals(t *testing.T) {
	for _, code := range []string{
		`    def for_repo(cls, settings: Settings, token: str, repo: str) -> "GitHubReader":`,
		`        reader._token = token`,
		`                "Authorization": f"Bearer {self._token}",`,
		`            .where(ApiKey.user_id == uuid.UUID(user.id), ApiKey.revoked_at.is_(None))`,
		`    key = load_pem_private_key(path.read_bytes(), password=None)`,
		`                    "code_verifier": login.verifier,`,
		`def dev_token_problem(token: str) -> str | None:`,
		`    token: str = ""`,
		`_SECRET_PARTS = {`,
		`    for x in history[-SECRETARY_TURNS:]`,
		`        if secretary:  # a reading task goes back to it`,
	} {
		if got, n := MaskSource("hub/x.py", code); got != code || n != 0 {
			t.Errorf("code changed: %q -> %q", code, got)
		}
	}
	for in, gone := range map[string]string{
		`PASSWORD = "hunter2hunter2"`:                    "hunter2hunter2",
		`    api_token = b"s3cr3t-value"`:                "s3cr3t-value",
		`    connect(password='pw with space')`:          "pw with space",
		`# password: hunter2hunter2`:                     "hunter2hunter2",
		`    KEY = "ghp_abcdefghijklmnopqrstuvwxyz0123"`: "ghp_abcdefghijklmnopqrstuvwxyz0123",
		`dsn = "postgres://app:pa55w0rd@db/app"`:         "pa55w0rd",
	} {
		if got, _ := MaskSource("hub/x.py", in); strings.Contains(got, gone) {
			t.Errorf("secret left in %q", got)
		}
	}
	in := "a\n-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\ntoken = token"
	if got, n := MaskLinesSource("x.py", in); n != 1 || strings.Contains(got, "AAAA") || !strings.HasSuffix(got, "token = token") {
		t.Errorf("%q (%d)", got, n)
	}
	// other files are read as before
	if got, _ := MaskSource("deploy/app.env", "DB_PASSWORD=swordfish"); strings.Contains(got, "swordfish") {
		t.Errorf("secret left in %q", got)
	}
}

func TestMaskSourceHidesALiteralAnywhereInTheValue(t *testing.T) {
	// § stands for the secret in the line, and for the mask in the result
	for _, c := range []struct{ path, line, want string }{
		{"a.go", `	token := "§"`, ""},
		{"a.go", "	password := `§`", ""},
		{"a.go", "	password := `§", ""},
		{"a.go", `	h := Header{Token: string("§"), Name: "n"}`, ""},
		{"a.py", `password: str = "§"`, ""},
		{"a.py", `    api_key: str | None = '§'`, ""},
		{"a.py", `password = SecretStr("§")`, ""},
		{"a.py", `password = os.getenv("PW") or "§"`, ""},
		{"a.py", `password = os.getenv("PW", "§")`, ""},
		{"a.py", `passwords = {"admin": "§"}`, `passwords = {"§": "§"}`},
		{"a.py", `if password == "§":`, ""},
		{"a.py", `password = """§"""`, ""},
		{"a.py", "token = \"\"\"§\r", ""},
		{"a.py", `token = f"§-{name}"`, `token = f"§"`},
		{"a.ts", `const password: string = "§";`, ""},
		{"a.ts", "const token = ok ? `§` : x;", ""},
		{"a.rs", `const PASSWORD: &'static str = "§";`, ""},
		{"a.rs", `password: String::from("§"),`, ""},
		{"a.rs", `let password = r#"§ "x" y"#;`, `let password = «masked:secret_key»"§"#;`},
		{"a.go", `const password string = "§"`, ""},
		{"a.go", `var password = "§"`, ""},
		{"a.go", `/* c */ password := "§"`, ""},
		{"a.go", `// password := "§"`, ""},
		{"a.py", `# password: str = "§"`, ""},
		{"a.py", `password = f"{x or '§'}"`, `password = f"§"`},
		{"a.py", `password = f"{{§}}"`, `password = f"§"`},
		{"a.py", `    Don't call it with password = f(1, '§')`, ""},
		{"a.js", `x.replace(/"/g, ""); const token = "§";`, ""},
		{"a.js", "const token = `${a ? `§` : ``}`;", "const token = `§`;"},
		{"a.tsx", `<p>Don't</p><X token='§' />`, ""},
	} {
		want := c.want
		if want == "" {
			want = c.line
		}
		want = strings.ReplaceAll(want, "§", "«masked:secret_key»")
		if got, n := MaskSource(c.path, strings.ReplaceAll(c.line, "§", "correct horse9")); got != want || n == 0 {
			t.Errorf("%s: %q, want %q", c.path, got, want)
		}
	}
}

func TestMaskSourceReadsStringsAndCommentsAsText(t *testing.T) {
	for in, want := range map[string]string{
		`run("app --password swordfish")`:            `run("app --password «masked:password»")`,
		`x = "host=db password=swordfish user=x"`:    `x = "host=db password=«masked:secret_key» user=x"`,
		`h = "Authorization: Basic swordfish"`:       `h = "Authorization: Basic «masked:secret_key»"`,
		`x = 1  # password: sword.fish9`:             `x = 1  # password: «masked:secret_key»`,
		`x = 1  # password: swordfish`:               `x = 1  # password: «masked:secret_key»`,
		`log("no token: the hub asks for one")`:      `log("no token: the hub asks for one")`,
		`x = 1  # no token: the hub asks for one`:    `x = 1  # no token: the hub asks for one`,
		`url = f"/x?token={row['id']}"`:              `url = f"/x?token={row['id']}"`,
		`token = row["token"] or os.getenv("TOKEN")`: `token = row["token"] or os.getenv("TOKEN")`,
	} {
		if got, _ := MaskSource("a.py", in); got != want {
			t.Errorf("%q, want %q", got, want)
		}
	}
	for path, code := range map[string]string{
		"a.tsx": `<Page token={token} secret={() => null} />`,
		"a.rs":  `let e = TOKEN::default(); f(token: &'a str, b: &'a str)`,
		"a.go":  `func f(token []string, m map[string]string) { token = !ok; password = (a.b) }`,
	} {
		if got, n := MaskSource(path, code); got != code || n != 0 {
			t.Errorf("code changed: %q -> %q", code, got)
		}
	}
}

func TestMaskSourceHidesUnquotedWordsWithDigits(t *testing.T) {
	// the inner lines of a string over several lines, for instance a configuration
	for _, pw := range []string{"Summer!2024", "Winter.2024", "Pass:w0rd9", "Pass|w0rd9", "ab<cd9", "ab(cd9", "(ab9cd", "correct-horse9"} {
		if got, n := MaskSource("a.go", "  DB_PASSWORD: "+pw); got != "  DB_PASSWORD: «masked:secret_key»" || n != 1 {
			t.Errorf("%s: %q (%d)", pw, got, n)
		}
	}
}

func TestMaskSourceKeepsTheBracketsOfTheCode(t *testing.T) {
	const m = "«masked:secret_key»"
	for _, c := range []struct{ path, line, want string }{
		{"a.py", `token = sha256(x)`, ""},
		{"a.py", `f(token=b64encode(a1, b).decode(), n=row1["x"])`, ""},
		{"a.go", `x := T{Secret: []byte(x1), Token: x2.Token}`, `x := T{Secret: []byte(x1), Token: ` + m + `}`},
		{"a.py", `token = {**a1, b: 1}`, `token = {**` + m + `, b: 1}`},
		{"a.rs", `struct K { token: [u8; 32], secret: Vec<u8>, pw: i64 }`, ""},
		{"a.ts", `f(token!, a.token?.x1); const secret = <T1>(y);`, `f(token!, a.token?.x1); const secret = ` + m + `;`},
	} {
		want := c.want
		if want == "" {
			want = c.line
		}
		if got, _ := MaskSource(c.path, c.line); got != want {
			t.Errorf("%s: %q, want %q", c.path, got, want)
		}
	}
}

func TestMaskSourceReadsALongLineInOneGo(t *testing.T) {
	start := time.Now()
	for _, part := range []string{`token="a",`, `f(token=`, `"token",`, `["token"] = `, `user, token = "a", `, `token: basic 'a `, "token=`", `,/[a`, `token=((`, "${`"} {
		MaskSource("a.js", strings.Repeat(part, 1<<15/len(part)))
	}
	if d := time.Since(start); d > 20*time.Second {
		t.Fatalf("took %s", d)
	}
}

func TestMaskReadsAValueToItsEnd(t *testing.T) {
	// § stands for the secret in the text, and for the mask in the result
	for _, c := range []struct{ in, want string }{
		{`f(password: str = "§")`, `f(password: § = "§")`},
		{`const password string = "§"`, ""},
		{`x["password"] = "§"`, ""},
		{`os.environ['PASSWORD'] = '§'`, ""},
		{`auth = password: "§"`, `auth = §`},
		{`x; auth = password: "§"`, `x; auth = § "§"`},
		{`password += "§"`, ""},
		{`password ??= "§"`, ""},
		{`password != "§"`, ""},
		{`password: "a" + "§"`, `password: "§" + "§"`},
		{`user, password = "a", "§"; b = "c"`, `user, password = "§", "§"; b = "c"`},
		{`password, user = "§", "a"`, ""},
		{`(user, password) = ("a", "§")`, ""},
		{"password:\n  '§'\nuser: 'a'", ""},
		{"x: password:\n\n  # c\n  '§'\nuser = 'a'", ""},
		{"{\\\"password\\\":\\\"§\\\",\\\"user\\\":\\\"a b\\\"}", "{\\\"password\\\":§\\\",\\\"user\\\":\\\"a b\\\"}"},
		{`password := "§" + "§"`, `password := §`},
		{"password=x\r\nb", "password=«masked:password»\r\nb"},
		{`password = "a""§"`, `password = "§""§"`},
		{`password = """§"""`, ""},
		{`password = b"§"`, `password = «masked:password»"§"`},
		{`password = new String("§")`, `password = §`},
		{"password = 'a' \\\n  '§'\nuser = 'a'", "password = '§' \\\n  '§'\nuser = 'a'"},
	} {
		want := c.want
		if want == "" {
			want = c.in
		}
		want = strings.ReplaceAll(want, "§", "«masked:secret_key»")
		if got, _ := Mask(strings.ReplaceAll(c.in, "§", "correct horse9")); got != want {
			t.Errorf("%q, want %q", got, want)
		}
	}
	for _, c := range []struct{ in, gone, keep string }{
		{`Foo(password=SecretStr("§"), name="jane")`, "§", `name="jane"`},
		{`x password=os.getenv("A", "§") user="jane"`, "§", `user="jane"`},
		{"password = (\n  '§'\n  '§'\n)\nuser = 'jane'", "§", "user = 'jane'"},
		{"password = SecretStr(\r\n  '§',\r\n)\r\nuser = 'jane'", "§", "user = 'jane'"},
		{`password=a user="jane"`, "=a", `user="jane"`},
		{`msg="password=a" user="jane"`, "=a", `user="jane"`},
		{`invalid token user="jane"`, "«", `user="jane"`},
		{"PASSWORD:\nNAME: 'jane'", "«", "NAME: 'jane'"},
		{"auth:\n  'user': 'jane'", "«", "'user': 'jane'"},
		{"class Token:\n    'jane'", "«", "'jane'"},
		{"token = (\n  'jane',\n  'joe',\n)", "'joe',\n)«", "'jane'"},
		{`token, err := load("jane")`, "«", `load("jane")`},
		{"see `password: a`, or \"jane\"", ": a", `or "jane"`},
	} {
		got, _ := Mask(strings.ReplaceAll(c.in, "§", "correct horse9"))
		if strings.Contains(got, strings.ReplaceAll(c.gone, "§", "horse9")) || !strings.Contains(got, c.keep) {
			t.Errorf("%q -> %q", c.in, got)
		}
	}
}

func TestMaskSourceReadsAValueToItsEnd(t *testing.T) {
	for _, c := range []struct{ path, in, want string }{
		{"a.py", `x["password"] = "§"`, ""},
		{"a.go", `m["password"] = "§"`, ""},
		{"a.py", `password += "§"`, ""},
		{"a.ts", `password ??= "§";`, ""},
		{"a.ts", `password ||= "§";`, ""},
		{"a.py", `password, user = "§", "a"`, ""},
		{"a.go", `user, password := "a", "§"`, `user, password := "§", "§"`},
		{"a.rs", `let (user, password) = ("a", "§");`, ""},
		{"a.py", "password = (\n    '§'\n    'b'\n)\nx = 'c'", "password = (\n    '§'\n    '§'\n)\nx = 'c'"},
		{"a.py", "password = \\\n    '§'\nx = 'c'", ""},
		{"a.py", "password = x or \\\n    '§'\nx = 'c'", ""},
		{"a.py", "password = '§\r\nx = 'c'", ""},
		{"a.py", `ok = password == "a" or "§"`, `ok = password == "§" or "§"`},
		{"a.go", `var user, password string = "a", "§"`, `var user, password string = "§", "§"`},
		{"a.ts", "const password =\r\n  '§';\r\nx = 'c'", ""},
		{"a.ts", "  password:\n    '§',\n  x: 'c'", ""},
		{"a.py", "password = os.getenv(\n    'A',\n    '§',\n)\nx = 'c'", "password = os.getenv(\n    '§',\n    '§',\n)\nx = 'c'"},
	} {
		want := c.want
		if want == "" {
			want = c.in
		}
		want = strings.ReplaceAll(want, "§", "«masked:secret_key»")
		if got, _ := MaskSource(c.path, strings.ReplaceAll(c.in, "§", "correct horse9")); got != want {
			t.Errorf("%s: %q, want %q", c.path, got, want)
		}
	}
	for path, code := range map[string]string{
		"a.py":  "token, name = load('a')\ncounts[token] = 'a'\nif token != other and x == 'a':\n    'b'\nNAMES_TOKEN = (\n    'a',\n    'b',\n)\nif token:\n    'c'\nr.auth == 'Bearer ' + token",
		"a.go":  "token, err := load(\"a\")\nf(user, token)\ncase Token:\n\t\"a\"",
		"a.tsx": "const { token, user } = useAuth('a');\nconst tokenField = (\n  <>\n    <p id='a' />\n  </>\n);",
	} {
		if got, n := MaskSource(path, code); got != code || n != 0 {
			t.Errorf("code changed: %q", got)
		}
	}
}
