#!/bin/bash
# topcoat-snapshot: a cleaned, read-only snapshot of an Unraid host for a Topcoat tools node
# (issue #391, ARCHITECTURE D132 section 3).
#
# Runs as root from the User Scripts plugin every 5 minutes. It COPIES a fixed list of host files
# into one folder, masking secrets on the way, and writes nothing else anywhere. The tools node
# mounts that folder read-only and reads it with files.list / files.read. It makes no network
# call, downloads nothing, evaluates no file content and changes nothing on the host.
#
# What it copies, what it never copies and how it masks: D132 section 3, and the README.md it
# writes into the snapshot. UNVERIFIED on real hardware until the maintainer's first run.
#
# Settings (environment, all optional):
#   TOPCOAT_SNAPSHOT_DIR   output folder (default /var/local/topcoat/snapshot)
#   TOPCOAT_SNAPSHOT_ROOT  prefix of every source path; for the tests' fake tree only
#
# Exit codes: 0 every source ok or skipped, 1 a source failed (the rest still landed),
# 2 refused to run (output folder, user).

set -u
shopt -s lastpipe # "... | put" runs put in this shell, so its byte count adds up
umask 022
export LC_ALL=C

VERSION=1
OUT=${TOPCOAT_SNAPSHOT_DIR:-/var/local/topcoat/snapshot}
ROOT=${TOPCOAT_SNAPSHOT_ROOT:-}
MAX_FILE=262144   # 256 KiB per file
MAX_TOTAL=8388608 # 8 MiB in all
BUDGET=30         # seconds for the whole run
SYSLOG_LINES=2000
CMD_TIMEOUT=5

die() {
	echo "topcoat-snapshot: $*" >&2
	exit 2
}

# --- where the snapshot may go ----------------------------------------------------------------

case "$OUT" in
/*) ;;
*) die "the output folder must be an absolute path: $OUT" ;;
esac
case "$OUT/" in
*/../* | */./*) die "the output folder must be a plain path: $OUT" ;;
/ | /mnt/* | /boot/* | /root/*)
	die "refusing $OUT: under /mnt (shares, world-writable or exported), /boot (the flash and its secrets) or /root" ;;
esac
if [ "$(id -u)" != 0 ] && [ -z "$ROOT" ]; then
	die "run it as root (User Scripts does)"
fi
if [ -L "$OUT" ]; then
	die "refusing $OUT: it is a symbolic link"
fi
mkdir -p "$OUT" || die "cannot create $OUT"
chmod 0755 "$OUT"

START=$SECONDS
TOTAL=0
FAILED=0
MANIFEST_ROWS=""
WRITTEN="$(mktemp)" || die "no temporary file"
trap 'rm -f "$WRITTEN" "$OUT"/.*.tmp "$OUT"/*/.*.tmp "$OUT"/*/*/.*.tmp 2>/dev/null' EXIT

# --- the masker: one awk program, mode ini | lines | xml --------------------------------------
# POSIX awk only (Unraid has gawk, CI may have mawk): no IGNORECASE, no {n} intervals.
MASK_AWK='
BEGIN {
	SECRET = "(pass|secret|token|key|auth|psk|cred|private|claim|session|cookie|salt|jwt|bearer|signature)"
	KC = "[a-z0-9_.-]"
	PAIR = KC "*" SECRET KC "*[ \t]*[=:][ \t]*(\"[^\"]*\"|\047[^\047]*\047|[^ \t,;&<\"\047]+)"
	FLAG = "--?[a-z0-9_-]*" SECRET "[a-z0-9_-]*[ \t]+[^ \t<-][^ \t<]*"
	URL = "[a-z][a-z0-9+.-]*://[^/@ \t\"\047]+@"
	BEARER = "(bearer|basic)[ \t]+[a-z0-9._~+/=-]+"
	HEX = ""; for (i = 0; i < 32; i++) HEX = HEX "[0-9a-f]"
	B64 = ""; for (i = 0; i < 40; i++) B64 = B64 "[a-z0-9+_-]"
	B64 = B64 "[a-z0-9+_-]*=*"
}
# mask_re replaces every match of re (matched on the lower-case text) in s by a masked form.
function mask_re(s, re, kind,    l, out, seg, k, at, len) {
	out = ""; l = tolower(s)
	while (match(l, re)) {
		at = RSTART; len = RLENGTH # the matches below overwrite RSTART and RLENGTH
		seg = substr(s, at, len)
		if (kind == "url") { k = index(seg, "://") + 2; seg = substr(seg, 1, k) "***@" }
		else if (kind == "bearer") { k = match(seg, /[ \t]+/); seg = substr(seg, 1, k + RLENGTH - 1) "***" }
		else if (kind == "pair") { k = match(seg, /[=:][ \t]*/); seg = substr(seg, 1, k + RLENGTH - 1) "***" }
		else if (kind == "flag") { k = match(seg, /[ \t]+/); seg = substr(seg, 1, k + RLENGTH - 1) "***" }
		else if (kind == "b64" && seg !~ /[0-9]/) { }
		else { seg = "***" }
		out = out substr(s, 1, at - 1) seg
		s = substr(s, at + len); l = substr(l, at + len)
	}
	return out s
}
function shapes(s) {
	s = mask_re(s, URL, "url")
	s = mask_re(s, BEARER, "bearer")
	s = mask_re(s, HEX, "hex")
	return mask_re(s, B64, "b64")
}
function lines(s) {
	s = mask_re(s, BEARER, "bearer") # before the pairs: "Authorization: Bearer x" masks x
	s = mask_re(s, PAIR, "pair")
	s = mask_re(s, FLAG, "flag")
	return shapes(s)
}
function attr(s, name,    l) {
	if (match(s, name "=\"[^\"]*\"")) return tolower(substr(s, RSTART + length(name) + 2, RLENGTH - length(name) - 3))
	return ""
}
mode == "lines" { print lines($0); next }
mode == "ini" {
	line = $0
	if (line ~ /^[ \t]*$/ || line ~ /^[ \t]*[#;]/) { print lines(line); next }
	if (line ~ /^[ \t]*\[[^]]*\][ \t]*$/) { print line; next }
	p = index(line, "=")
	if (p == 0) { print "***"; next }
	key = substr(line, 1, p - 1); val = substr(line, p + 1)
	if (tolower(key) ~ SECRET) {
		print key "=" (substr(val, 1, 1) == "\"" ? "\"***\"" : "***")
	} else {
		print key "=" lines(val)
	}
	next
}
mode == "xml" {
	line = $0
	if (index(line, "<![CDATA[")) { exit 3 }
	if (line ~ /<Config[ >\/]/) {
		if (line !~ /<\/Config>/ && line !~ /\/>[ \t]*$/) { exit 3 }
		secret = (tolower(line) ~ /mask="true"/) || attr(line, "Name") ~ SECRET || attr(line, "Target") ~ SECRET
		if (secret) {
			gsub(/Default="[^"]*"/, "Default=\"***\"", line)
			if (match(line, />[^<]*<\/Config>/)) line = substr(line, 1, RSTART) "***</Config>" substr(line, RSTART + RLENGTH)
			print line
		} else {
			print lines(line)
		}
		next
	}
	print lines(line)
}
'

mask() { awk -v mode="$1" "$MASK_AWK"; }

# --- writing ----------------------------------------------------------------------------------

json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g' | tr -d '\000-\037'; }

note() { # note <source> <state> [reason]
	local row
	row="{\"source\":\"$(json_escape "$1")\",\"state\":\"$2\""
	[ -n "${3:-}" ] && row="$row,\"reason\":\"$(json_escape "$3")\""
	MANIFEST_ROWS="${MANIFEST_ROWS:+$MANIFEST_ROWS,
}  $row}"
	[ "$2" = failed ] && FAILED=1
	return 0
}

over_budget() { [ $((SECONDS - START)) -ge "$BUDGET" ]; }

# put <relative name>: stdin becomes the file, cut at MAX_FILE, written as .<name>.tmp and renamed
put() {
	local rel=$1 dir base tmp size
	dir=$(dirname "$OUT/$rel")
	base=$(basename "$rel")
	mkdir -p "$dir" || return 1
	tmp="$dir/.$base.tmp"
	head -c "$MAX_FILE" >"$tmp" || return 1
	size=$(wc -c <"$tmp")
	if [ "$size" -ge "$MAX_FILE" ]; then
		printf '\n[... cut at %d bytes by topcoat-snapshot]\n' "$MAX_FILE" >>"$tmp"
	fi
	if [ $((TOTAL + size)) -gt "$MAX_TOTAL" ]; then
		rm -f "$tmp"
		return 4
	fi
	TOTAL=$((TOTAL + size))
	chmod 0644 "$tmp"
	mv -f "$tmp" "$OUT/$rel" || return 1
	printf '%s\n' "$rel" >>"$WRITTEN"
}

# copy <source name> <relative name> <masker mode|raw> <file>
copy() {
	local src=$1 rel=$2 how=$3 file=$4 rc
	if over_budget; then note "$src" skipped "time budget of ${BUDGET}s used up"; return; fi
	if [ ! -f "$file" ]; then note "$src" skipped "not present"; return; fi
	if [ "$how" = raw ]; then
		put "$rel" <"$file"
	else
		local masked
		masked=$(mktemp) || { note "$src" failed "no temporary file"; return; }
		if mask "$how" <"$file" >"$masked"; then
			put "$rel" <"$masked"
			rc=$?
		else
			rc=3
		fi
		rm -f "$masked"
		case $rc in
		0) note "$src" ok ;;
		3) note "$src" failed "the masker could not read it, so it was not copied" ;;
		4) note "$src" skipped "the snapshot is full (${MAX_TOTAL} bytes)" ;;
		*) note "$src" failed "could not be written" ;;
		esac
		return
	fi
	case $? in
	0) note "$src" ok ;;
	4) note "$src" skipped "the snapshot is full (${MAX_TOTAL} bytes)" ;;
	*) note "$src" failed "could not be written" ;;
	esac
}

# --- the sources (a positive list: nothing else is ever read) ----------------------------------

EM="$ROOT/var/local/emhttp"
CFG="$ROOT/boot/config"

for f in var.ini disks.ini shares.ini network.ini; do
	copy "emhttp/$f" "emhttp/$f" ini "$EM/$f"
done

# SMART summaries as emhttp keeps them; never smartctl on a schedule (it wakes sleeping disks)
if [ -d "$EM/smart" ]; then
	for f in "$EM"/smart/*; do
		[ -f "$f" ] || continue
		b=$(basename "$f")
		case "$b" in *[!A-Za-z0-9_.-]*) continue ;; esac
		copy "emhttp/smart/$b" "emhttp/smart/$b" raw "$f"
	done
else
	note "emhttp/smart" skipped "not present"
fi

for f in ident.cfg disk.cfg network.cfg docker.cfg domain.cfg share.cfg; do
	copy "config/$f" "config/$f" ini "$CFG/$f"
done
copy "go" "go" lines "$CFG/go"

# Docker templates: secrets masked; an XML the masker cannot walk is not copied
if [ -d "$CFG/plugins/dockerMan/templates-user" ]; then
	for f in "$CFG"/plugins/dockerMan/templates-user/*.xml; do
		[ -f "$f" ] || continue
		b=$(basename "$f")
		copy "templates/$b" "templates/$b" xml "$f"
	done
else
	note "templates" skipped "no user templates"
fi

# compose projects of the compose plugin: the compose file and .env only
if [ -d "$CFG/plugins/compose.manager/projects" ]; then
	for d in "$CFG"/plugins/compose.manager/projects/*/; do
		[ -d "$d" ] || continue
		p=$(basename "$d")
		case "$p" in *[!A-Za-z0-9_.-]*) note "compose/$p" skipped "unusual folder name"; continue ;; esac
		for c in docker-compose.yml compose.yml compose.yaml; do
			[ -f "$d$c" ] && copy "compose/$p/$c" "compose/$p/$c" lines "$d$c"
		done
		[ -f "$d.env" ] && copy "compose/$p/.env" "compose/$p/env" ini "$d.env"
	done
else
	note "compose" skipped "no compose plugin projects"
fi

# plugins: names and versions only
if [ -d "$CFG/plugins" ] && ! over_budget; then
	for f in "$CFG"/plugins/*.plg; do
		[ -f "$f" ] || continue
		v=$(sed -n 's/.*<!ENTITY[ \t]*version[ \t]*"\([^"]*\)".*/\1/p' "$f" | head -n 1)
		[ -n "$v" ] || v=$(sed -n 's/.*<PLUGIN.* version="\([^"&]*\)".*/\1/p' "$f" | head -n 1)
		printf '%s %s\n' "$(basename "$f" .plg)" "${v:-?}"
	done | put "plugins.txt" && note "plugins.txt" ok || note "plugins.txt" failed "could not be written"
else
	note "plugins.txt" skipped "no plugins folder"
fi

# User Scripts: names and schedules, never the scripts themselves
US="$CFG/plugins/user.scripts"
if [ -d "$US/scripts" ] && ! over_budget; then
	{
		for d in "$US"/scripts/*/; do
			[ -d "$d" ] || continue
			n=$(basename "$d")
			[ -f "$d/name" ] && n="$n: $(head -c 200 "$d/name" | tr -d '\n')"
			printf '%s\n' "$n"
		done
		if [ -f "$US/schedule.json" ]; then
			printf '\n# schedule.json\n'
			head -c 65536 "$US/schedule.json"
			printf '\n'
		fi
	} | mask lines | put "user-scripts.txt" && note "user-scripts.txt" ok || note "user-scripts.txt" failed "could not be written"
else
	note "user-scripts.txt" skipped "User Scripts not installed"
fi

# VMs through the read-only libvirt connection; never the domain XML (it can carry passwords)
if command -v virsh >/dev/null 2>&1 && ! over_budget; then
	tmp=$(mktemp)
	{
		timeout "$CMD_TIMEOUT" virsh -r list --all
		timeout "$CMD_TIMEOUT" virsh -r list --all --name | while IFS= read -r vm; do
			[ -n "$vm" ] || continue
			printf '\n# %s\n' "$vm"
			timeout "$CMD_TIMEOUT" virsh -r dominfo "$vm"
		done
	} >"$tmp" 2>/dev/null
	if [ -s "$tmp" ]; then
		mask lines <"$tmp" | put "vms.txt" && note "vms.txt" ok || note "vms.txt" failed "could not be written"
	else
		note "vms.txt" failed "virsh gave no answer"
	fi
	rm -f "$tmp"
else
	note "vms.txt" skipped "virsh is not installed"
fi

if [ -f "$ROOT/var/log/syslog" ] && ! over_budget; then
	tail -n "$SYSLOG_LINES" "$ROOT/var/log/syslog" | mask lines | put "syslog.txt" && note "syslog.txt" ok ||
		note "syslog.txt" failed "could not be written"
else
	note "syslog.txt" skipped "not present"
fi

# --- the README for the reader -----------------------------------------------------------------

cat <<'EOF' | put "README.md"
# Snapshot of this Unraid host (topcoat-snapshot)

A cleaned copy of host files, refreshed every few minutes by a root script. Secrets (passwords,
tokens, keys) are replaced by `***`; names of users and devices are kept. Read the files with
files.list and files.read; manifest.json says when the snapshot was taken and which source is
missing and why. Do not guess other paths: only what is listed here exists.

- emhttp/var.ini: Unraid state (version, array state, parity check)
- emhttp/disks.ini: every disk of the array and the pools (state, size, free space, temperature, errors)
- emhttp/shares.ini: the shares (allocation, free space, cache use)
- emhttp/network.ini: network interfaces
- emhttp/smart/<disk>: SMART summary per disk, as Unraid keeps it
- config/*.cfg: selected settings from the flash (identity, disks, network, Docker, VMs, shares)
- go: the start script of the flash
- templates/*.xml: the Docker templates of the containers (image, ports, paths, variables)
- compose/<project>/: compose files of the compose plugin (`env` holds the project's .env)
- plugins.txt: installed plugins and their versions
- user-scripts.txt: User Scripts and their schedules
- vms.txt: virtual machines (list and state)
- syslog.txt: the last lines of the system log
EOF
note "README.md" ok

# --- never copied: checked again on the finished snapshot ---------------------------------------

while IFS= read -r rel; do
	b=$(basename "$rel")
	case "$b" in
	shadow | passwd | smbpasswd | *.key | *.pem | *.crt | id_rsa* | id_ecdsa* | id_ed25519* | secrets* | *.plg)
		rm -f "$OUT/$rel"
		note "check" failed "a file of the never-copied list was found and removed: $rel"
		;;
	esac
	case "/$rel/" in
	*/ssl/* | */wireguard/* | */root/*)
		rm -f "$OUT/$rel"
		note "check" failed "a file of the never-copied list was found and removed: $rel"
		;;
	esac
done <"$WRITTEN"

# a file whose source is gone goes too (the folder itself stays: the node's mount follows it)
find "$OUT" -type f ! -name 'manifest.json' ! -name '.*.tmp' | while IFS= read -r f; do
	rel=${f#"$OUT"/}
	grep -qxF "$rel" "$WRITTEN" || rm -f "$f"
done
find "$OUT" -mindepth 1 -type d -empty -delete 2>/dev/null

# --- the manifest, last ----------------------------------------------------------------------------

unraid_version=$(sed -n 's/^version="\([^"]*\)".*/\1/p' "$EM/var.ini" 2>/dev/null | head -n 1)
{
	printf '{\n'
	printf '  "script": "topcoat-snapshot",\n  "version": %d,\n' "$VERSION"
	printf '  "taken_at": "%s",\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
	printf '  "unraid_version": "%s",\n' "$(json_escape "${unraid_version:-}")"
	printf '  "seconds": %d,\n  "bytes": %d,\n' $((SECONDS - START)) "$TOTAL"
	printf '  "sources": [\n%s\n  ]\n}\n' "$MANIFEST_ROWS"
} >"$OUT/.manifest.json.tmp" && chmod 0644 "$OUT/.manifest.json.tmp" && mv -f "$OUT/.manifest.json.tmp" "$OUT/manifest.json"

exit "$FAILED"
