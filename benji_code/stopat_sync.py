"""One /stopat for every computer: hyde's ~/.claude/benji-window.json "stop_at" is the value every
Benji follows (the windows on hyde, the laptop and quattro, and the Benji app's chats).

- On hyde, windows and the hub (~/benji/benji/hub/stop_at.py) read and write that file directly.
- A window on another computer (no ~/benji there, BENJI_HYDE set) takes hyde's value when it opens
  and every EVERY seconds after (sync()), and sends hyde its own /stopat or usage-plan change as
  soon as it's made. A change made while hyde can't be reached is kept here, marked UNSYNCED, and
  sent at the next sync instead of being overwritten by hyde's.
- The hub sends hyde's value to quattro over ssh (this file goes on ssh's stdin, so quattro needn't
  have the newest wrapper); that never overwrites a change quattro hasn't sent yet.

Stdlib only, so hyde can run it as a script:
    python3 -I ~/benji-wrapper/benji_code/stopat_sync.py get COMPUTER
    python3 -I ~/benji-wrapper/benji_code/stopat_sync.py put COMPUTER      (JSON {"stop_at": ...} on stdin)
Each get or put from another computer is noted in ~/.claude/benji-stopat-pulls.json on hyde, so
the app can say which computers have the value.
"""

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time

SETTINGS = os.path.expanduser("~/.claude/benji-window.json")
PULLS = os.path.expanduser("~/.claude/benji-stopat-pulls.json")  # on hyde: computer -> what it last got
KEY = "stop_at"
UNSYNCED = "stop_at_unsynced"  # elsewhere: this computer's change hasn't reached hyde yet
EVERY = 120  # seconds between a window's syncs with hyde
REMOTE = "python3 -I ~/benji-wrapper/benji_code/stopat_sync.py"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
TIMEOUT = 25


def read(path=SETTINGS):
    """The settings file as a dict ({} if missing or broken)."""
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write(path=SETTINGS, **changes):
    """Set keys in the settings file, keeping the rest; written whole, as the window's
    save_setting does. A value of ... removes the key."""
    saved = read(path)
    for key, value in changes.items():
        if value is ...:
            saved.pop(key, None)
        else:
            saved[key] = value
    path = os.path.realpath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(path), delete=False) as f:
        json.dump(saved, f, indent=2)
    os.replace(f.name, path)


def same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def computer():
    """This computer's name: hyde, nates-laptop, quattro."""
    return socket.gethostname().split(".")[0].lower() or "computer"


def remote():
    """hyde's ssh host when this computer isn't hyde (it has no ~/benji), else None."""
    if os.path.isdir(os.path.expanduser("~/benji")):
        return None
    return os.environ.get("BENJI_HYDE") or os.environ.get("JARVIS_HYDE") or None


def _ssh(host, args, data=""):
    """What `REMOTE args` printed on hyde, as a dict; OSError if hyde can't be reached."""
    extra = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # CREATE_NO_WINDOW
    try:
        r = subprocess.run(SSH + [host, f"{REMOTE} {args}"], input=data, capture_output=True,
                           text=True, timeout=TIMEOUT, **extra)
    except subprocess.SubprocessError as e:
        raise OSError(f"ssh to hyde: {e}") from None
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise OSError((r.stderr.strip() or f"ssh exit {r.returncode}")[-300:]) from None


def sync(host=None, path=SETTINGS, push=False):
    """One sync with hyde, from a window elsewhere: send this computer's value if it has a change
    hyde hasn't got (or push), else take hyde's. True if the value here changed. OSError if hyde
    can't be reached; a change to send stays marked and goes next time."""
    host = host or remote()
    if not host:
        return False
    local = read(path)
    if push or local.get(UNSYNCED):
        value = local.get(KEY)
        if not local.get(UNSYNCED):
            write(path, **{UNSYNCED: True})  # marked first, so a failed send is tried again
        _ssh(host, f"put {computer()}", json.dumps({KEY: value}))
        if same(read(path).get(KEY), value):  # unless it changed again meanwhile
            write(path, **{UNSYNCED: ...})
        return False
    got = _ssh(host, f"get {computer()}").get(KEY)
    if same(got, local.get(KEY)) or read(path).get(UNSYNCED):
        return False
    write(path, **{KEY: got})
    return True


# The hyde end (and quattro's, for the hub's put --from-hub) ------------------------------------

def note_pull(name, value, pulls=PULLS):
    """On hyde: name now has value."""
    try:
        with open(pulls) as f:
            seen = json.load(f)
    except (OSError, ValueError):
        seen = {}
    if not isinstance(seen, dict):
        seen = {}
    seen[name] = {"at": int(time.time()), KEY: value}
    path = os.path.realpath(pulls)
    with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(path), delete=False) as f:
        json.dump(seen, f, indent=2)
    os.replace(f.name, path)


def serve(argv, stdin, path=SETTINGS, pulls=PULLS):
    """The script's commands; returns the dict to print.
    get NAME: this computer's value (NAME has it now).
    put NAME [--from-hub] [BASE64]: set it from {"stop_at": ...} (BASE64 or stdin). From the hub,
    a change here that hasn't been sent yet is kept instead."""
    if len(argv) < 2 or argv[0] not in ("get", "put"):
        return {"error": "usage: get NAME | put NAME [--from-hub] [BASE64] (JSON on stdin)"}
    command, name, rest = argv[0], argv[1], argv[2:]
    if command == "get":
        value = read(path).get(KEY)
        note_pull(name, value, pulls)
        return {KEY: value}
    words = [w for w in rest if not w.startswith("--")]
    try:
        body = json.loads(base64.b64decode(words[0]).decode() if words else stdin.read())
        value = body[KEY]
    except (ValueError, KeyError, TypeError):
        return {"error": 'send {"stop_at": ...}'}
    if value is not None and not isinstance(value, dict):
        return {"error": "stop_at must be an object or null"}
    saved = read(path)
    if "--from-hub" in rest:
        if saved.get(UNSYNCED):
            return {"kept": True, KEY: saved.get(KEY)}
    elif os.path.isdir(os.path.expanduser("~/benji")):
        note_pull(name, value, pulls)  # a window elsewhere sent hyde its change: it has it
    if not same(saved.get(KEY), value):
        write(path, **{KEY: value})
    return {"ok": True}


if __name__ == "__main__":
    print(json.dumps(serve(sys.argv[1:], sys.stdin)))
