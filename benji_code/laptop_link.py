"""The laptop's end of Benji's laptop link: lets Benji on hyde open things on this laptop ("pull
it up for me", "open it on my laptop"): a web page, a file (a Word document, a PDF...) or a
window on hyde, such as a local task, in a terminal over ssh.

It runs hidden from login (`benji --update` puts a shortcut to it in the Startup folder, run by
pythonw.exe) and keeps an ssh connection to hyde open, running ~/benji/deploy/laptop_link.py
there, which hands it what Benji wants opened, a JSON line each:

    {"id": "...", "kind": "url", "url": "https://..."}
    {"id": "...", "kind": "file", "path": "/home/nate/OneDrive/353/Lab.docx",
     "onedrive": "353/Lab.docx", "name": "Lab.docx"}
    {"id": "...", "kind": "terminal", "command": "tmux -L benji attach -t =benji-9",
     "title": "Local task: PCB lab 6"}
    {"id": "...", "kind": "app", "name": "Spotify"}
    {"id": "...", "kind": "vnc"}                  the Mac VM's screen, in TigerVNC
    {"id": "...", "kind": "battery"}              read this laptop's battery (opens nothing)
    {"kind": "ping"}

and gets back a line for each: {"id": "...", "ok": true} or {"id": "...", "ok": false,
"error": "..."}; for battery also "battery": {"percent", "plugged", "secs_left"}. Being the one that connects (not a server here), it needs no open port, admin
rights or firewall rule, only the ssh key `benji` already uses, and it comes back by itself
after sleep or a network change.

What it will open is limited, so that a web page or email telling Benji to "open" something
can't do much: web pages only over http(s); files only from the laptop's own OneDrive or copied
from hyde, never programs or scripts (OPENS_NOTHING); terminals only as ssh to hyde; apps only
by their name in the Start menu, started as the Start menu would, with nothing passed to them.

    pythonw -I laptop_link.py --hyde nate@100.71.163.55     what the Startup shortcut runs
    python -I laptop_link.py --hyde ... --once                connect once, printing what happens

Standard library only (it runs on the window's venv Python, but needs nothing from it). Works on
Linux too (xdg-open, a terminal emulator), where its tests run.
"""

import argparse
import json
import logging
import os
import queue
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser

HOME = os.path.expanduser("~")
LOCAL = os.environ.get("LOCALAPPDATA") or os.path.join(HOME, ".cache")
STATE = os.path.join(LOCAL, "Benji")
LOG = os.path.join(STATE, "laptop-link.log")
OPENED = os.path.join(STATE, "opened")  # files copied from hyde to open here
REMOTE = "python3 -I ~/benji/deploy/laptop_link.py listen"
SINGLE_PORT = 47613  # bound on 127.0.0.1 while one runs, so a second one leaves at once
SILENT_FOR = 45      # seconds without a line from hyde (it pings every 10): the link is dead
BACKOFF = (5, 10, 20, 40, 60)
MAX_FILE = 200 * 1024 * 1024
# Files never opened, whatever Benji asks: anything Windows would run rather than show.
OPENS_NOTHING = {
    ".exe", ".com", ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".vbs", ".vbe", ".js", ".jse",
    ".wsf", ".wsh", ".msi", ".msp", ".msc", ".scr", ".pif", ".lnk", ".url", ".hta", ".cpl",
    ".reg", ".inf", ".jar", ".appx", ".appxbundle", ".msix", ".application", ".gadget",
    ".scf", ".sh", ".py", ".pyw", ".pyz", ".dll", ".sys", ".iso", ".img", ".vhd", ".vhdx",
    ".library-ms", ".settingcontent-ms", ".chm", ".xll", ".docm", ".xlsm", ".pptm", ".dotm",
}
WINDOWS = sys.platform == "win32"

log = logging.getLogger("benji.laptop_link")


class Refused(Exception):
    """A request this end won't carry out; its text goes back to Benji."""


# Doing what's asked -----------------------------------------------------------------------

def _start(target):
    """Open a file or link with whatever this computer opens it with."""
    if WINDOWS:
        os.startfile(target)  # noqa: the default app, as a double-click would
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        raise Refused("nothing here opens files")


def open_url(url):
    if not re.match(r"(?i)^https?://[^\s/]+", url or ""):
        raise Refused("only http and https links are opened")
    if WINDOWS:
        _start(url)
    elif not webbrowser.open(url):
        raise Refused("no web browser here")


def onedrive_folders():
    """This laptop's OneDrive folders: personal first."""
    found = []
    for key in ("OneDriveConsumer", "OneDrive", "OneDriveCommercial"):
        folder = os.environ.get(key)
        if folder and os.path.isdir(folder) and folder not in found:
            found.append(folder)
    default = os.path.join(HOME, "OneDrive")
    if os.path.isdir(default) and default not in found:
        found.append(default)
    return found


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", os.path.basename(name or "")).strip(" .")
    return name or "file"


def check_type(name):
    ext = os.path.splitext(name)[1].lower()
    if ext in OPENS_NOTHING:
        raise Refused(f"{ext} files aren't opened from Benji (they'd run, not open)")


def in_onedrive(relative):
    """This laptop's copy of a file in OneDrive (relative to its top, / separated), or None.
    Never outside the OneDrive folder."""
    if not relative:
        return None
    parts = [p for p in relative.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return None
    for top in onedrive_folders():
        path = os.path.join(top, *parts)
        real, base = os.path.realpath(path), os.path.realpath(top)
        if real.startswith(base + os.sep) and os.path.isfile(path):
            return path
    return None


def fetch(hyde, path, name, ssh="ssh"):
    """Copy a file from hyde into OPENED (cat over ssh, so no quoting can go wrong in between);
    its path here."""
    os.makedirs(OPENED, exist_ok=True)
    stem, ext = os.path.splitext(safe_name(name or os.path.basename(path)))
    target = os.path.join(OPENED, stem + ext)
    n = 1
    while os.path.exists(target):  # an earlier copy may be open in Word, which locks it
        n += 1
        target = os.path.join(OPENED, f"{stem} ({n}){ext}")
    part = target + ".part"
    try:
        with open(part, "wb") as out:
            done = subprocess.run([ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", hyde,
                                   "head -c " + str(MAX_FILE + 1) + " -- " + shlex.quote(path)],
                                  stdout=out, stderr=subprocess.PIPE, timeout=300,
                                  **_hidden())
        if done.returncode:
            raise Refused("couldn't copy it from hyde: " + done.stderr.decode(errors="replace").strip()[-200:])
        if os.path.getsize(part) > MAX_FILE:
            raise Refused("it's too big to copy over")
        os.replace(part, target)
    finally:
        if os.path.exists(part):
            os.remove(part)
    return target


def open_file(hyde, request, ssh="ssh"):
    name = safe_name(request.get("name") or os.path.basename(request.get("path") or ""))
    check_type(name)
    here = in_onedrive(request.get("onedrive"))
    if here is None:
        if not request.get("path"):
            raise Refused("no such file here")
        here = fetch(hyde, request["path"], name, ssh)
    check_type(here)
    _start(here)
    return here


def _hidden():
    """Popen arguments that keep a console window from flashing up on Windows."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


def terminal_argv(hyde, command, title, ssh="ssh"):
    """The command line for a terminal running `command` on hyde over ssh."""
    remote = [ssh, "-t", "-o", "ConnectTimeout=10", hyde, command]
    if WINDOWS:
        # ssh in a console of its own (CREATE_NEW_CONSOLE): Windows Terminal when it's the
        # default terminal, as it is on Windows 11. Not wt.exe's own command line, which
        # re-splits its arguments (on ";", and its own way with quotes).
        return remote
    for term in ("x-terminal-emulator", "gnome-terminal", "xfce4-terminal", "konsole", "xterm"):
        if shutil.which(term):
            if term == "gnome-terminal":
                return [term, "--title", title, "--", *remote]
            if term == "xfce4-terminal":
                return [term, "--title", title, "-x", *remote]
            return [term, "-T", title, "-e", *remote]
    raise Refused("no terminal here to open it in")


def open_terminal(hyde, request, ssh="ssh"):
    command = request.get("command") or ""
    if not command.strip() or "\n" in command:
        raise Refused("no command to run on hyde")
    argv = terminal_argv(hyde, command, request.get("title") or "Benji", ssh)
    env = {**os.environ, "COLORTERM": "truecolor"}
    if WINDOWS:
        subprocess.Popen(argv, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
    else:
        subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, start_new_session=True)


def _plain(name):
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def start_apps():
    """The apps in this computer's Start menu, [(name, id)]: on Windows from Get-StartApps
    (which has Store apps such as Calculator too, id = their AppUserModelID); elsewhere from
    the .desktop files a menu would show (id = the file's name, for gtk-launch)."""
    if WINDOWS:
        done = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=30, **_hidden())
        try:
            found = json.loads(done.stdout or "[]")
        except ValueError:
            raise Refused("couldn't read the Start menu")
        if isinstance(found, dict):
            found = [found]
        return [(a["Name"], a["AppID"]) for a in found
                if isinstance(a, dict) and a.get("Name") and a.get("AppID")]
    apps = []
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    for top in [os.path.join(HOME, ".local", "share"), *data_dirs.split(":")]:
        folder = os.path.join(top, "applications")
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for file in names:
            if not file.endswith(".desktop"):
                continue
            try:
                with open(os.path.join(folder, file), encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            entry = text.split("[Desktop Entry]", 1)[-1].split("\n[", 1)[0]
            fields = dict(line.split("=", 1) for line in entry.splitlines() if "=" in line)
            if fields.get("Type") == "Application" and fields.get("Name") and \
                    fields.get("NoDisplay", "").lower() != "true":
                apps.append((fields["Name"], file[:-len(".desktop")]))
    return apps


def find_app(name, apps):
    """The (name, id) of the app `name` asks for: the exact name, else the only one whose name
    starts with or contains it. Never an uninstaller."""
    want = _plain(name)
    if not want:
        raise Refused("no app named")
    apps = [(n, i) for n, i in apps if not _plain(n).startswith("uninstall")]
    for test in (lambda p: p == want,
                 lambda p: p.startswith(want),
                 lambda p: f" {want}" in f" {p}",
                 lambda p: want in p):
        matches = list({_plain(n): (n, i) for n, i in apps if test(_plain(n))}.values())
        if len(matches) == 1:
            return matches[0]
        if matches:
            names = ", ".join(sorted(n for n, _ in matches)[:8])
            raise Refused(f"several apps match {name!r}: {names}")
    raise Refused(f"there's no app called {name!r} in the Start menu")


def open_app(request):
    """Open an app the way its Start menu entry would: by its name there, with nothing else
    passed to it, so a request can't run an arbitrary program or command line."""
    name, app_id = find_app(request.get("name"), start_apps())
    if WINDOWS:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], **_hidden())
    elif shutil.which("gtk-launch"):
        subprocess.Popen(["gtk-launch", app_id], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        raise Refused("nothing here starts apps")
    return name


# The Mac VM's screen ----------------------------------------------------------------------
# The Mac runs in a VM on hyde with its VNC server on hyde's 127.0.0.1:5901 only, so this end
# forwards a local port to it over ssh and points TigerVNC's viewer at that. Nothing in the
# request is used: the port, the target and the program are fixed here.

VNC_PORT = 5901        # the Mac VM's VNC server, on hyde's loopback
VNC_LOCAL = 59011      # the forwarded port here
VNC_NAMES = ("vncviewer", "vncviewer64", "xtigervncviewer")


def _listening(port, timeout=0.5):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def find_vncviewer():
    """TigerVNC's viewer on this computer, or None: on PATH, installed under Program Files, or
    the standalone vncviewer*.exe in Downloads or on the Desktop."""
    for name in VNC_NAMES:
        if shutil.which(name):
            return shutil.which(name)
    if not WINDOWS:
        return None
    places = []
    for key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if os.environ.get(key):
            places.append(os.path.join(os.environ[key], "TigerVNC"))
            places.append(os.path.join(os.environ[key], "Programs", "TigerVNC"))
    places += [os.path.join(HOME, "Downloads"), os.path.join(HOME, "Desktop"),
               os.path.join(HOME, "OneDrive", "Desktop")]
    for folder in places:
        try:
            files = sorted(os.listdir(folder), reverse=True)  # newest version first
        except OSError:
            continue
        for file in files:
            if re.fullmatch(r"(?i)vncviewer[\w.-]*\.exe", file):
                return os.path.join(folder, file)
    return None


def open_vnc(hyde, ssh="ssh", wait=20):
    """Open TigerVNC here on the Mac VM's screen, through an ssh tunnel to hyde. The tunnel's
    remote command ends after a minute, and ssh then stays only while the viewer is connected,
    so it goes away by itself when the viewer closes."""
    viewer = find_vncviewer()
    if not viewer:
        raise Refused("TigerVNC isn't installed on the laptop (get the viewer from tigervnc.org)")
    if not _listening(VNC_LOCAL):
        subprocess.Popen(
            [ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
             "-o", "ExitOnForwardFailure=yes",
             "-L", f"127.0.0.1:{VNC_LOCAL}:127.0.0.1:{VNC_PORT}", hyde, "sleep 60"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **(_hidden() if WINDOWS else {"start_new_session": True}))
        deadline = time.monotonic() + wait
        while not _listening(VNC_LOCAL):
            if time.monotonic() > deadline:
                raise Refused("couldn't open the ssh tunnel to the Mac's screen on hyde")
            time.sleep(0.3)
    subprocess.Popen([viewer, "-RemoteResize=0", f"127.0.0.1::{VNC_LOCAL}"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL,
                     **({} if WINDOWS else {"start_new_session": True}))


# The battery -----------------------------------------------------------------------------

def battery():
    """This laptop's battery now: {"percent", "plugged", "secs_left"}, each None if unknown.
    Windows: GetSystemPowerStatus; elsewhere the kernel's power supply files."""
    if WINDOWS:
        import ctypes
        from ctypes import wintypes

        class Status(ctypes.Structure):
            _fields_ = [("ACLineStatus", wintypes.BYTE), ("BatteryFlag", wintypes.BYTE),
                        ("BatteryLifePercent", wintypes.BYTE), ("SystemStatusFlag", wintypes.BYTE),
                        ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]

        status = Status()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            raise Refused("Windows didn't give the battery status")
        if status.BatteryFlag & 0xFF == 128:
            raise Refused("this laptop reports no battery")
        percent = status.BatteryLifePercent & 0xFF
        line = status.ACLineStatus & 0xFF
        left = status.BatteryLifeTime
        return {"percent": percent if percent <= 100 else None,
                "plugged": {0: False, 1: True}.get(line),
                "secs_left": left if left != 0xFFFFFFFF else None}
    base = "/sys/class/power_supply"
    info = {"percent": None, "plugged": None, "secs_left": None}
    try:
        supplies = sorted(os.listdir(base))
    except OSError:
        raise Refused("no battery information here")

    def read(name, field):
        try:
            with open(os.path.join(base, name, field)) as f:
                return f.read().strip()
        except OSError:
            return None
    found = False
    for name in supplies:
        kind = read(name, "type")
        if kind == "Mains" and read(name, "online") is not None:
            info["plugged"] = read(name, "online") == "1"
        elif kind == "Battery" and not found and (read(name, "capacity") or "").isdigit():
            info["percent"], found = int(read(name, "capacity")), True
    if not found:
        raise Refused("this laptop reports no battery")
    return info


def handle(hyde, request, ssh="ssh"):
    """Carry out one request; the reply line for it."""
    kind = request.get("kind")
    if kind == "battery":  # opens nothing: only reads
        try:
            return {"id": request.get("id"), "ok": True, "battery": battery()}
        except Refused as e:
            return {"id": request.get("id"), "ok": False, "error": str(e)}
        except Exception as e:  # noqa: the reason goes back to Benji to say
            log.exception("reading the battery failed")
            return {"id": request.get("id"), "ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        if kind == "url":
            open_url(request.get("url"))
        elif kind == "file":
            open_file(hyde, request, ssh)
        elif kind == "terminal":
            open_terminal(hyde, request, ssh)
        elif kind == "app":
            request = {**request, "name": open_app(request)}
        elif kind == "vnc":
            open_vnc(hyde, ssh)
            request = {**request, "name": "the Mac's screen"}
        else:
            raise Refused(f"don't know how to open a {kind!r}")
    except Refused as e:
        return {"id": request.get("id"), "ok": False, "error": str(e)}
    except Exception as e:  # noqa: whatever went wrong goes back to Benji to say
        log.exception("opening %r failed", request)
        return {"id": request.get("id"), "ok": False, "error": f"{type(e).__name__}: {e}"}
    log.info("opened %s %s", kind, request.get("url") or request.get("path")
             or request.get("command") or request.get("name"))
    return {"id": request.get("id"), "ok": True}


# The link --------------------------------------------------------------------------------

def computer():
    return re.sub(r"[^A-Za-z0-9_.-]", "-", socket.gethostname().split(".")[0].lower()) or "laptop"


def connect(hyde, ssh="ssh", remote=REMOTE):
    """The ssh to hyde running the other end, its stdout and stdin piped here."""
    argv = [ssh, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3", hyde,
            f"{remote} --computer {shlex.quote(computer())}"]
    return subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, **_hidden())


def _reader(stream, lines):
    for raw in iter(stream.readline, b""):
        lines.put(raw)
    lines.put(None)


def session(hyde, ssh="ssh", remote=REMOTE, silent_for=SILENT_FOR):
    """One connection, until it drops: True if it got as far as hearing from hyde."""
    proc = connect(hyde, ssh, remote)
    lines = queue.Queue()
    threading.Thread(target=_reader, args=(proc.stdout, lines), daemon=True).start()
    heard = False
    try:
        while True:
            try:
                raw = lines.get(timeout=silent_for)
            except queue.Empty:
                log.warning("nothing from hyde for %d s: connecting again", silent_for)
                return heard
            if raw is None:
                err = proc.stderr.read().decode(errors="replace").strip() if proc.stderr else ""
                log.warning("the link closed%s", f": {err[-300:]}" if err else "")
                return heard
            if not heard:
                log.info("connected to %s", hyde)
            heard = True
            try:
                request = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(request, dict) or request.get("kind") == "ping":
                continue
            reply = handle(hyde, request, ssh)
            proc.stdin.write((json.dumps(reply) + "\n").encode())
            proc.stdin.flush()
    except OSError as e:
        log.warning("the link broke: %s", e)
        return heard
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def single():
    """A socket held while this runs, or None if another one already is."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", SINGLE_PORT))
    except OSError:
        s.close()
        return None
    return s


def main(argv=None):
    parser = argparse.ArgumentParser(description="Benji's laptop link (see the docstring).")
    parser.add_argument("--hyde", default=os.environ.get("BENJI_HYDE") or "nate@100.71.163.55")
    parser.add_argument("--ssh", default="ssh")
    parser.add_argument("--once", action="store_true", help="connect once, logging to the screen")
    args = parser.parse_args(argv)
    os.makedirs(STATE, exist_ok=True)
    if args.once or sys.stdout is not None and sys.stdout.isatty():
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    else:  # pythonw: no console, so a log file (kept short)
        if os.path.exists(LOG) and os.path.getsize(LOG) > 1_000_000:
            os.replace(LOG, LOG + ".old")
        logging.basicConfig(filename=LOG, level=logging.INFO, format="%(asctime)s %(message)s")
    held = single()
    if held is None:
        log.info("the laptop link is already running")
        return 0
    if args.once:
        return 0 if session(args.hyde, args.ssh) else 1
    failures = 0
    while True:
        if session(args.hyde, args.ssh):
            failures = 0
        time.sleep(BACKOFF[min(failures, len(BACKOFF) - 1)])
        failures += 1


if __name__ == "__main__":
    sys.exit(main())
