"""Throw-away trial of the updater on a real systemd / Windows SCM (CI runner only). Removed after the run."""
import json, os, shutil, subprocess, sys, time, hashlib
from pathlib import Path

WIN = os.name == "nt"
ROOT = Path.cwd()
WORK = Path(r"C:\trial" if WIN else "/var/tmp/trial")
DATA = WORK / "data"
UPD = DATA / "update"
STATE = Path(r"C:\ProgramData\topcoat-node-updater" if WIN else "/var/lib/topcoat-node-updater")
PROG = Path(r"C:\Program Files\topcoat-node\topcoat-node.exe" if WIN else "/usr/local/bin/topcoat-node")
EXE = ".exe" if WIN else ""
ARCH = "amd64"
OSNAME = "windows" if WIN else "linux"


def run(*args, check=True, cwd=None, env=None):
    p = subprocess.run(args, capture_output=True, text=True, cwd=cwd, env=env)
    if check and p.returncode:
        sys.exit(f"{args}: {p.returncode}\n{p.stdout}\n{p.stderr}")
    return p.stdout


def build(out, pkg, ld=""):
    run("go", "build", "-ldflags", ld, "-o", str(out), pkg, cwd=ROOT / "node", env={**os.environ, "CGO_ENABLED": "0"})


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def read(p):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return None


def pid(name):
    if WIN:
        out = run("sc.exe", "queryex", name)
        return int([l for l in out.splitlines() if "PID" in l][0].split(":")[1])
    return int(run("systemctl", "show", "-p", "MainPID", "--value", name))


def wait(what, cond, seconds=60, tick=None):
    end = time.time() + seconds
    while time.time() < end:
        if tick:
            tick()
        v = cond()
        if v:
            print("ok:", what)
            return v
        time.sleep(0.5)
    dump()
    sys.exit("FAILED: " + what)


def dump():
    for p in (STATE / "status.json", STATE / "result.json", STATE / "applying.json", DATA / "logs" / "topcoat-node-updater.log"):
        print("----", p, p.read_text()[-4000:] if p.exists() else "(none)")
    if WIN:
        print(run("sc.exe", "queryex", "topcoat-node-updater", check=False))
    else:
        print(run("journalctl", "-u", "topcoat-node-updater", "-n", "60", "--no-pager", check=False))


def status():
    return (read(STATE / "status.json") or {}).get("version")


def expect(what, ok):
    if not ok:
        dump()
        sys.exit("FAILED: " + what)
    print("ok:", what)


shutil.rmtree(WORK, ignore_errors=True)
for d in (WORK, UPD, STATE, PROG.parent):
    d.mkdir(parents=True, exist_ok=True)
sign = WORK / ("sign" + EXE)
build(sign, "./cmd/topcoat-sign")
run(str(sign), "keygen", "--out", str(WORK / "key"))
pub = (WORK / "key.pub").read_text().split()[-1]
V = "topcoat/node/internal/version"
bins = {}
for ver, keyed in [("1.0.0", True), ("1.0.1", False), ("1.0.2", True), ("1.0.3", False), ("1.0.4", True)]:
    bins[ver] = WORK / (ver + EXE)
    ld = f"-X {V}.Version={ver}" + (f" -X {V}.UpdateKeys={pub}" if keyed else "")
    build(bins[ver], "./cmd/topcoat-node", ld)
shutil.copy(bins["1.0.0"], PROG)
os.chmod(PROG, 0o755)

if WIN:
    # The "node" is the same program file as an idle updater with its own directory: a real SCM
    # service that the updater has to stop and start and that holds the file open.
    run("sc.exe", "create", "topcoat-node", "binPath=", f'"{PROG}" updater --data-dir {WORK}\\fakenode')
    run("sc.exe", "create", "topcoat-node-updater", "binPath=", f'"{PROG}" updater --data-dir {DATA} --update-state-dir {STATE}')
    run("sc.exe", "failure", "topcoat-node-updater", "reset=", "60", "actions=", "restart/2000/restart/2000/restart/2000")
    run("sc.exe", "start", "topcoat-node")
    run("sc.exe", "start", "topcoat-node-updater")
else:
    unit = run("go", "run", "./cmd/trialunit", str(PROG), str(DATA), str(STATE), cwd=ROOT / "node")
    Path("/etc/systemd/system/topcoat-node-updater.service").write_text(unit)
    Path("/etc/systemd/system/topcoat-node.service").write_text("[Service]\nExecStart=/bin/sleep infinity\n")
    run("systemctl", "daemon-reload")
    run("systemctl", "start", "topcoat-node", "topcoat-node-updater")


def stage(ver):
    st = UPD / "staging"
    shutil.rmtree(st, ignore_errors=True)
    st.mkdir(parents=True)
    shutil.copy(bins[ver], st / "topcoat-node")
    run(str(sign), "sign", "--key", str(WORK / "key"), "--binary", str(st / "topcoat-node"), "--version", ver,
        "--os", OSNAME, "--arch", ARCH, "--out-dir", str(st))
    (UPD / "ready").write_text(json.dumps({"version": ver, "staged_at": "2027-01-01T00:00:00Z"}))


def result(ver, confirm=False):
    def tick():
        a = read(STATE / "applying.json")
        if confirm and a and a.get("phase") == "replaced":
            (UPD / "confirmed.json").write_text(json.dumps({"version": ver, "at": "2027-01-01T00:00:00Z"}))

    def got():
        r = read(STATE / "result.json")
        return r if r and r.get("version") == ver else None

    return wait(f"result for {ver}", got, 90, tick)


def swap(ver):
    new = PROG.with_name("swap.tmp")
    shutil.copy(bins[ver], new)
    os.chmod(new, 0o755)
    if WIN:  # a running .exe can be renamed, not overwritten
        os.replace(PROG, PROG.with_name(f"aside-{ver}.exe"))
    os.replace(new, PROG)


wait("updater 1.0.0 reports", lambda: status() == "1.0.0")
time.sleep(3)
node, upd = pid("topcoat-node"), pid("topcoat-node-updater")

stage("1.0.1")
r = result("1.0.1")
expect("a build whose updater does not start is refused: " + r.get("reason", ""), not r["ok"] and "does not start" in r["reason"])
expect("node was not touched", pid("topcoat-node") == node and pid("topcoat-node-updater") == upd and sha(PROG) == sha(bins["1.0.0"]))

stage("1.0.2")
r = result("1.0.2", confirm=True)
expect("a good build is applied: " + r.get("reason", ""), r["ok"] and sha(PROG) == sha(bins["1.0.2"]))
wait("the updater restarted as 1.0.2", lambda: status() == "1.0.2" and pid("topcoat-node-updater") not in (0, upd))
time.sleep(5)
upd = pid("topcoat-node-updater")

swap("1.0.3")
time.sleep(25)
expect("a broken program swapped by hand does not take over", status() == "1.0.2" and pid("topcoat-node-updater") == upd)

swap("1.0.4")
wait("a good program swapped by hand takes over", lambda: status() == "1.0.4" and pid("topcoat-node-updater") not in (0, upd))
print("ALL CHECKS PASSED on", OSNAME)
