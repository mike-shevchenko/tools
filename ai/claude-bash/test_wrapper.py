"""Compares Git for Windows' bash.exe started directly with the claude-bash wrapper, both started
as Claude Code starts its shell: by CreateProcess with a command line quoted by the Microsoft C
runtime's rules, which Python's subprocess uses on Windows too.
Usage: test_wrapper.py <git bash.exe> <wrapper bash.exe>"""
# Written with the help of Claude Opus 5.5.

import ctypes
import os
import subprocess
import sys
import time

BS = "\\"
PAYLOADS = [
    "", "plain", "a b", "a" + BS + "b", "a" + BS * 2 + "b", BS * 4, "x" + BS, "x" + BS * 2,
    BS * 3 + "x", BS * 5 + "x", '"', BS + '"', BS * 2 + '"', BS * 3 + '"', 'a"b"c', "'",
    "it's", 'say "hi" ' + BS + "n", "C:" + BS + "Program Files" + BS + "x", "C:", "c:" + BS * 2,
    "C:" + BS + BS + "." + BS + "PhysicalDrive1", BS * 2 + "." + BS + "PhysicalDrive1", "@file",
    "*", "?", "[a]", "{a,b}", "~", "~/x", "$HOME", "`x`", "a\tb", "line1\nline2",
    "printf '%s' 'a" + BS * 2 + "b' \"" + BS * 2 + "$x\"",
    "U" + chr(0xdc) + " n" + chr(0xf1) + " " + chr(0x416) + " " + chr(0x4e2d),
    "".join(chr(c) for c in range(32, 127)),
    ("ab" + BS * 3 + '"cd' + BS * 2) * 400,
]
# Windows' limit of a command line, without its null, and the MSYS2 runtime's of an argument.
MAX_LINE = 32766
MAX_ARG = 8186


def run(prog, args, stdin=b"", env=None):
    return subprocess.run([prog] + args, input=stdin, capture_output=True, timeout=60, env=env)


def transport(prog):
    bad = []
    for p in PAYLOADS:
        r = run(prog, ["-c", 'printf "%s" "$1"', "arg0", p])
        if r.stdout != p.encode("utf-8"):
            bad.append((p, r.stdout.decode("utf-8", "replace"), r.stderr[-200:]))
    # The way Claude Code passes a command: all of it in the -c script.
    for p in PAYLOADS[:-1]:
        script = "printf '%s' '" + p.replace("'", "'" + BS + "''") + "'"
        r = run(prog, ["-c", script])
        if r.stdout != p.encode("utf-8"):
            bad.append(("-c " + p, r.stdout.decode("utf-8", "replace"), r.stderr[-200:]))
    return bad


def limits(prog):
    """Runs a backslash run that just fits the MSYS2 runtime's limit of an argument and one that
    does not, arguments over Windows' limit of a command line once quoted, and a missing target;
    returns what went wrong."""
    bad = []
    args = ["-c", 'printf "%s" "$1"', "arg0"]
    fits = BS * MAX_ARG
    r = run(prog, args + [fits])
    if r.stdout != fits.encode():
        bad.append("%d backslashes, which fit, came back as %d: %r" % (
            len(fits), len(r.stdout), r.stderr[-200:]))
    r = run(prog, args + [fits + BS])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 126 or "argument 4 is %d" % (MAX_ARG + 1) not in err:
        bad.append("argument too long: exit %d, %r" % (r.returncode, err[-200:]))
    r = run(prog, args + [BS * 4000] * 5)
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 126 or "limit of %d" % MAX_LINE not in err:
        bad.append("line too long: exit %d, %r" % (r.returncode, err[-200:]))
    env = dict(os.environ, CLAUDE_BASH_TARGET="C:" + BS + "nowhere" + BS + "bash.exe")
    r = run(prog, ["-c", "true"], env=env)
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 126 or "nowhere" not in err or "(error 3)" not in err:
        bad.append("missing target: exit %d, %r" % (r.returncode, err[-200:]))
    return bad, err.strip()


def processes():
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process | ForEach-Object { '{0} {1} {2}' -f "
         "$_.ProcessId, $_.ParentProcessId, $_.Name }"],
        capture_output=True, text=True).stdout
    procs = {}
    for line in out.splitlines():
        f = line.split(" ", 2)
        if len(f) == 3:
            procs[int(f[0])] = (int(f[1]), f[2])
    return procs


OURS = ("bash.exe", "sleep.exe", "conhost.exe")


def descendants(pid, procs, before):
    """The processes below @pid by parent PID, but for any that ran already in @before, whose
    parent PID may be a dead process's reused by one of ours, and any of other names."""
    found, todo = [], [pid]
    while todo:
        p = todo.pop()
        for q, (parent, name) in procs.items():
            if parent == p and q not in found and q not in before and name in OURS:
                found.append(q)
                todo.append(q)
    return found


def alive(pid):
    h = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not h:
        return False
    r = ctypes.windll.kernel32.WaitForSingleObject(h, 0)
    ctypes.windll.kernel32.CloseHandle(h)
    return r == 0x102  # WAIT_TIMEOUT


def terminate(pid):
    h = ctypes.windll.kernel32.OpenProcess(1, False, pid)  # PROCESS_TERMINATE
    if h:
        ctypes.windll.kernel32.TerminateProcess(h, 1)
        ctypes.windll.kernel32.CloseHandle(h)


def lifetime(prog):
    """Whether bash goes on when the program is killed, and whether a background job outlives
    a normal exit; every process left is then ended by its PID."""
    before = set(processes())
    p = subprocess.Popen([prog, "-c", "sleep 30"], stdout=subprocess.DEVNULL)
    time.sleep(2)
    procs = processes()
    kids = descendants(p.pid, procs, before)
    p.kill()
    p.wait()
    time.sleep(1)
    left = [k for k in kids if alive(k)]
    for k in left:
        terminate(k)
    killed = "%d descendants, %d left running after the kill (%s)" % (
        len(kids), len(left), ", ".join(procs[k][1] for k in left))
    r = run(prog, ["-c", "sleep 20 & cat /proc/$!/winpid"])
    bg = int(r.stdout.split()[0])
    time.sleep(1)
    survived = alive(bg)
    terminate(bg)
    return killed + "; background job " + ("outlives" if survived else "dies with") + " bash"


def main():
    git, wrapper = sys.argv[1], sys.argv[2]
    for name, prog in (("git bash.exe", git), ("wrapper", wrapper)):
        bad = transport(prog)
        print("%s: %d of %d transports wrong" % (name, len(bad), 2 * len(PAYLOADS) - 1))
        for p, got, err in bad[:6]:
            print("  sent %r\n  got  %r %s" % (p[:60], got[:60], err.decode(errors="replace")))
        r = run(prog, ["-c", "exit 7"])
        s = run(prog, ["-c", "cat"], b"in" + b"\n")
        t0 = time.perf_counter()
        for _ in range(20):
            run(prog, ["-c", ":"])
        dt = (time.perf_counter() - t0) / 20
        print("  exit code %d, stdin %r, %.1f ms a run" % (r.returncode, s.stdout, dt * 1000))
        print("  " + lifetime(prog))
    bad, err = limits(wrapper)
    print("wrapper limits: %s; missing target says: %s" % (
        "; ".join(bad) if bad else "ok", err))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
