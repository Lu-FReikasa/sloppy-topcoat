#!/usr/bin/env python3
"""Read and write the hub's infrastructure knowledge base (D145) from a dev machine.

    kb.py list                         the pages (kind, name, verified, title)
    kb.py get NAME                     one page's whole text (name or alias)
    kb.py put FILE... -m "why"         write pages as one change (each file is a whole page)
    kb.py put FILE... -m "why" --import   the same, recorded as an import
    kb.py delete NAME -m "why"         delete a page (it stays in the history)
    kb.py history [NAME]               the changes with their diffs
    kb.py core                         what Administration always has in its context
    kb.py export DIR                   every page as DIR/<kind>/<name>.md

The calls go over ssh to the hub host and through its ``hubapi.py`` there, which reads the admin
token from the hub's env file: the token never comes to this machine, onto a command line or into
the output. Host: TOPCOAT_OVERLAY_HOST (from .dev/hosts.env); helper: TOPCOAT_HUBAPI (default
``~/topcoat/livetest/hubapi.py`` on the host).
"""

import argparse
import json
import os
import shlex
import subprocess
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    hosts = ROOT / ".dev" / "hosts.env"
    if hosts.exists():
        for line in hosts.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() and not key.startswith("#"):
                env.setdefault(key.strip(), value.strip().strip("'\""))
    return env


def call(method: str, path: str, body: dict | None = None) -> dict:
    env = _env()
    host = env.get("TOPCOAT_OVERLAY_HOST")
    if not host:
        sys.exit("TOPCOAT_OVERLAY_HOST is not set (.dev/hosts.env)")
    helper = env.get("TOPCOAT_HUBAPI", "~/topcoat/livetest/hubapi.py")
    if body is None:
        remote = f"python3 {helper} {method} {shlex.quote(path)}"
        data = None
    else:
        remote = (
            f'f=$(mktemp) && cat > "$f" && python3 {helper} {method} {shlex.quote(path)} "$f";'
            ' rc=$?; rm -f "$f"; exit $rc'
        )
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    out = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", host, remote], input=data, capture_output=True, check=False
    )
    text = out.stdout.decode("utf-8", "replace").strip()
    try:
        answer = json.loads(text) if text else {}
    except json.JSONDecodeError:
        sys.exit(f"the hub answered: {text[:2000]}\n{out.stderr.decode('utf-8', 'replace')[:500]}")
    if out.returncode != 0 or (isinstance(answer, dict) and "detail" in answer):
        sys.exit(f"refused: {json.dumps(answer.get('detail', answer), ensure_ascii=False)}")
    return answer


def _print_change(result: dict) -> None:
    change = result.get("change")
    if change is None:
        print("nothing changed")
    else:
        names = ", ".join(p["name"] for p in change["pages"])
        print(f"change #{change['id']} ({change['kind']}): {names}")
    for warning in result.get("warnings", []):
        print(f"warning: {warning}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("get").add_argument("name")
    put = sub.add_parser("put")
    put.add_argument("files", nargs="+")
    put.add_argument("-m", "--reason", required=True)
    put.add_argument("--import", dest="as_import", action="store_true")
    delete = sub.add_parser("delete")
    delete.add_argument("name")
    delete.add_argument("-m", "--reason", required=True)
    sub.add_parser("history").add_argument("name", nargs="?")
    sub.add_parser("core")
    sub.add_parser("export").add_argument("dir")
    args = ap.parse_args(argv)
    q = urllib.parse.quote

    if args.cmd == "list":
        for p in call("GET", "/api/kb/pages")["pages"]:
            mark = " (unchecked)" if p["stale"] else ""
            day = p["verified_on"] or "-"
            print(f"{p['kind']:<9} {p['name']:<28} {day} {p['verified_how']:<9}{mark} {p['title']}")
    elif args.cmd == "get":
        # bytes as they are: a page fetched, edited and put back must not gain CRLF on Windows
        sys.stdout.buffer.write(
            call("GET", f"/api/kb/pages/{q(args.name)}")["text"].encode("utf-8")
        )
    elif args.cmd == "put":
        pages = [{"text": Path(f).read_text(encoding="utf-8")} for f in args.files]
        body = {
            "reason": args.reason,
            "kind": "import" if args.as_import else "edit",
            "pages": pages,
        }
        _print_change(call("POST", "/api/kb/changes", body))
    elif args.cmd == "delete":
        body = {"reason": args.reason, "pages": [{"name": args.name, "delete": True}]}
        _print_change(call("POST", "/api/kb/changes", body))
    elif args.cmd == "history":
        path = "/api/kb/history" + (f"?page={q(args.name)}" if args.name else "")
        for c in call("GET", path)["changes"]:
            print(f"#{c['id']} {c['at']} {c['kind']} by {c['author']}: {c['reason']}")
            for p in c["pages"]:
                print(f"  {p['name']} v{p['version']}")
                for line in p["diff"]:
                    print(f"    {line}")
    elif args.cmd == "core":
        sys.stdout.buffer.write((call("GET", "/api/kb/core")["text"] + "\n").encode("utf-8"))
    elif args.cmd == "export":
        files = call("GET", "/api/kb/export")["files"]
        for rel, text in files.items():
            target = Path(args.dir) / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
        print(f"{len(files)} pages written to {args.dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
