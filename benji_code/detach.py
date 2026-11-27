"""Detaching the window over ssh: it runs on in a tmux session of its own, and comes back later.

Over ssh, benji-code runs the window in a new tmux session on a socket of its own (`tmux -L
benji`, with tmux.conf from this folder: no status bar, no prefix key, so nothing of tmux
shows). /tmux detaches it there and the window keeps running on this machine; `benji attach`
gets back to it (or picks one of several). The window leaves tmux as it closes, the session
with it. Nothing else touches the owner's own tmux. Windows from before the rename to Benji
are on `tmux -L jarvis` (sessions jarvis-1, jarvis-2...): attach and the hint find those too.

    python -I detach.py start [window options]   from benji-code: the window in a new session
    python -I detach.py attach                     back to a detached window
    python -I detach.py inner FILE [options]       in the session: the window, with FILE's environment

hyde's nightly restart (deploy/nightly_reboot.py) brings detached windows back after boot with
revive(): the same session names, on the same socket, started the way start() does.

The environment goes over in a file only the owner can read, not on tmux's command line, where
anyone could see it in ps (and the tmux server keeps its first command line for good).

Standard library only, with no imports from the package: benji-code runs it as a script.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

SOCKET = "benji"
OLD_SOCKET = "jarvis"       # windows opened before the rename; read, never started on
SOCKETS = (SOCKET, OLD_SOCKET)
ENV = "BENJI_TMUX"          # the session's name, inside one benji-code started
OPT_OUT = "BENJI_NO_TMUX"   # set (or --no-tmux): the window opens without tmux
OLD_NAMES = {ENV: "JARVIS_TMUX", OPT_OUT: "JARVIS_NO_TMUX"}  # still read
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(HERE, "tmux.conf")
LAUNCHER = os.path.join(HERE, "benji-code")
NOT_PASSED = {"TMUX", "TMUX_PANE", "TERM", "TERMINFO"}  # tmux sets its own
CRASHES = os.path.join(os.path.expanduser("~"), ".cache")


def tmux(*args, socket=SOCKET):
    return ["tmux", "-L", socket, *args]


def getenv(env, name):
    """$name, or the Jarvis-era name it had."""
    value = env.get(name)
    return env.get(OLD_NAMES[name]) if value is None else value


def where(env=None):
    """(socket, session name) of the benji (or old jarvis) tmux session this window runs in,
    or None."""
    env = os.environ if env is None else env
    socket = os.path.basename(env.get("TMUX", "").split(",")[0])
    name = getenv(env, ENV)
    if name and socket in SOCKETS:
        return socket, name
    return None


def session(env=None):
    """The benji tmux session this window runs in, or None."""
    found = where(env)
    return found[1] if found else None


def why_not(env=None):
    """Why this window can't be detached with /tmux (it isn't in a benji tmux session)."""
    env = os.environ if env is None else env
    if env.get("TMUX"):
        return ("This window is in a tmux of your own, not the one benji starts, so detach it "
                "with your tmux's prefix key and d.")
    if sys.platform == "win32":
        return "This window is running on Windows, which has no tmux to detach into."
    if getenv(env, OPT_OUT):
        return "This window was opened with tmux turned off (--no-tmux or BENJI_NO_TMUX)."
    if not (env.get("SSH_CONNECTION") or env.get("SSH_TTY")):
        return ("This window isn't over ssh, so it opened without tmux (it does only over ssh). "
                "Close it and it's closed.")
    if not shutil.which("tmux"):
        return "This window opened without tmux: tmux isn't installed here."
    return ("This window opened without tmux, so it can't be detached (it was opened before "
            "/tmux existed, or not by benji-code). The next benji over ssh can be.")


def sessions(sockets=SOCKETS):
    """[{"name", "socket", "attached", "created", "cwd"}] for each Benji window in the benji
    tmux (and the old jarvis one)."""
    if not shutil.which("tmux"):
        return []
    found = []
    for socket in sockets:
        out = subprocess.run(tmux("list-sessions", "-F", "#{session_name}\t#{session_attached}\t"
                                  "#{session_created}\t#{pane_current_path}", socket=socket),
                             capture_output=True, text=True).stdout
        for line in out.splitlines():
            parts = line.split("\t", 3)
            if len(parts) == 4:
                found.append({"name": parts[0], "socket": socket, "attached": parts[1] not in ("", "0"),
                              "created": int(parts[2] or 0), "cwd": parts[3]})
    return found


def detached(exclude=None):
    """The sessions nobody's attached to, but `exclude` ((socket, name), this window's own)."""
    return [s for s in sessions() if not s["attached"] and (s["socket"], s["name"]) != exclude]


def hint(exclude=None):
    """A line saying detached windows are waiting, or None."""
    count = len(detached(exclude))
    if not count:
        return None
    return f"{count} detached window{'s' if count > 1 else ''}: benji attach"


def next_name(taken):
    n = 1
    while f"benji-{n}" in taken:
        n += 1
    return f"benji-{n}"


def short(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def erase_line():
    """tmux prints [exited] or [detached ...] as its client leaves; that line goes."""
    sys.stdout.write("\x1b[1A\x1b[2K\r")
    sys.stdout.flush()


def crash_path(name):
    return os.path.join(CRASHES, f"benji-tmux-{name}.txt")


def crashed(name):
    """What a window that closed with an error left on its screen (the traceback), saved by
    inner(), or None."""
    try:
        with open(crash_path(name)) as f:
            text = f.read().strip()
        os.remove(crash_path(name))
    except OSError:
        return None
    return text or None


def after(name, code, socket=SOCKET):
    """Back in the shell from a session: what tmux printed goes, a detach says how to get back,
    and a crash shows what the window printed as it went. The exit code for the shell."""
    if code:
        return code  # tmux itself failed: its error stays
    erase_line()
    if any(s["name"] == name for s in sessions([socket])):
        print(f"Benji is still running on this machine ({name}). benji attach gets back to it.")
        return 0
    shown = crashed(name)
    if shown:
        print(shown)
    return 1 if shown else 0


def start(args):
    """The window in a new benji tmux session, in this folder with this environment; back here
    once it closes or is detached."""
    name = next_name({s["name"] for s in sessions([SOCKET])})
    if sessions([SOCKET]):  # the server is already up: its config may be older than tmux.conf
        subprocess.run(tmux("source-file", CONFIG), capture_output=True)
    env = {k: v for k, v in os.environ.items() if k not in NOT_PASSED and k != OLD_NAMES[ENV]}
    env[ENV] = name
    fd, path = tempfile.mkstemp(prefix="benji-tmux-env-", dir=os.environ.get("XDG_RUNTIME_DIR"))
    with os.fdopen(fd, "w") as f:
        json.dump(env, f)
    command = "exec " + shlex.join([sys.executable, "-I", os.path.abspath(__file__), "inner", path, *args])
    try:
        code = subprocess.run(tmux("-f", CONFIG, "new-session", "-s", name, "-c", os.getcwd(),
                                   command)).returncode
    finally:
        if os.path.exists(path):  # tmux never got to inner(), which removes it as it starts
            os.remove(path)
    if code and not any(s["name"] == name for s in sessions([SOCKET])):
        print("Opening it without tmux instead.", file=sys.stderr)
        os.execv(sys.executable, [sys.executable, "-I", os.path.join(HERE, "launch.py"), *args])
    return after(name, code)


def revive(name, cwd, args, env, scope=()):
    """Opens the window in a new detached session `name` on the benji socket, as start() would
    have (same config, same launch through inner()), without a terminal: after a restart, where
    `benji attach` finds it. `env` is the window's whole environment. `scope` is a command
    to start tmux under (systemd-run --user --scope), so a first tmux server isn't tied to
    the service that's starting it. Raises OSError if it couldn't."""
    if any(s["name"] == name for s in sessions([SOCKET])):
        raise OSError(f"{name} is already there")
    if sessions([SOCKET]):  # the server is already up: its config may be older than tmux.conf
        subprocess.run(tmux("source-file", CONFIG), capture_output=True)
    env = {k: v for k, v in env.items() if k not in NOT_PASSED and k != OLD_NAMES[ENV]}
    env[ENV] = name
    fd, path = tempfile.mkstemp(prefix="benji-tmux-env-", dir=os.environ.get("XDG_RUNTIME_DIR"))
    with os.fdopen(fd, "w") as f:
        json.dump(env, f)
    command = "exec " + shlex.join([sys.executable, "-I", os.path.abspath(__file__), "inner", path, *args])
    new = tmux("-f", CONFIG, "new-session", "-d", "-s", name, "-c", cwd, "-x", "200", "-y", "50", command)
    made = subprocess.run([*scope, *new], capture_output=True, text=True)
    if made.returncode and scope and not sessions([SOCKET]):
        made = subprocess.run(new, capture_output=True, text=True)  # no systemd user manager
    if made.returncode:
        os.remove(path)
        raise OSError(made.stderr.strip() or f"tmux exited {made.returncode}")
    # inner() removes the file as it starts, a moment after tmux returns


def inner(path, args):
    """In the new session: the window, with exactly the environment benji-code had (only tmux's
    own TERM and TMUX* from here). If it closes with an error, what's on the screen is saved
    for after() to show back in the shell, as it would be without tmux."""
    with open(path) as f:
        env = json.load(f)
    os.remove(path)
    env.update({k: os.environ[k] for k in NOT_PASSED if k in os.environ})
    code = subprocess.run([LAUNCHER, *args], env=env).returncode
    if code:
        os.makedirs(CRASHES, exist_ok=True)
        with open(crash_path(getenv(env, ENV)), "w") as f:
            subprocess.run(tmux("capture-pane", "-p", "-J", "-S", "-", "-t", os.environ.get("TMUX_PANE", "")),
                           stdout=f, stderr=subprocess.DEVNULL)
    return code


def attach():
    waiting = detached()
    if not waiting:
        print("No detached Benji windows on this machine.")
        return 1
    if len(waiting) == 1:
        chosen = waiting[0]
    else:
        print("Detached Benji windows:")
        for n, s in enumerate(waiting, 1):
            started = time.strftime("%a %H:%M", time.localtime(s["created"]))
            print(f"  {n}. {s['name']}  {short(s['cwd'])}  started {started}")
        try:
            pick = input(f"Which one (1-{len(waiting)})? ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 1
        if not pick.isdigit() or not 1 <= int(pick) <= len(waiting):
            print("None picked.")
            return 1
        chosen = waiting[int(pick) - 1]
    if os.environ.get("TMUX"):
        print(f"You're inside tmux already; leave it first, or: tmux -L {chosen['socket']} attach -t {chosen['name']}")
        return 1
    code = subprocess.run(tmux("attach-session", "-t", f"={chosen['name']}", socket=chosen["socket"])).returncode
    return after(chosen["name"], code, chosen["socket"])


def main(argv):
    if argv[:1] == ["start"]:
        return start(argv[1:])
    if argv[:1] == ["attach"]:
        return attach()
    if argv[:1] == ["inner"] and len(argv) > 1:
        return inner(argv[1], argv[2:])
    print(__doc__.split("\n\n")[2], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
