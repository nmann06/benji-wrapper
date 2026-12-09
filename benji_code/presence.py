"""What each open window is doing, for whatever on the machine needs to know: a file per window
in DIR, rewritten every few seconds and removed as it closes.

hyde's nightly restart (~/benji/deploy/nightly_reboot.py) reads them: it restarts only when
every window says it's idle, and reopens each one on its conversation after the restart. A
window with no file, or one that hasn't been rewritten lately, counts as busy.

    {"pid": 1234, "busy": false, "session": "<session id>", "cwd": "/home/nate",
     "tmux": "%0", "detached_tmux": null, "tmux_socket": null, "updated": 1730700000.0,
     "title": "Fix the alarm", "waiting": false, "turn_started": null, "turn_ended": 1730699000.0,
     "threads": 0, "local_task": null}

Benji's window_status tool reads title, waiting, turn_started/turn_ended (wall-clock times),
threads (/manager's) and local_task (BENJI_LOCAL_TASK, set for a local task's window).

"tmux" is the pane in the owner's own tmux; a window benji-code started in its own tmux over ssh
(detach.py, `tmux -L benji`) has "detached_tmux" (the session's name) instead, since its pane ids
are another server's and would be mistaken for the owner's, and "tmux_socket" says which socket
it's on ("benji", or "jarvis" for one from before the rename).
DIR was jarvis-windows before the rename to Benji, and windows still running the old code
write there, so readers look in both.
"""
import json
import os
import tempfile
import time

from . import detach

DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(), "benji-windows")
EVERY = 5.0  # seconds between rewrites


def path(pid=None):
    return os.path.join(DIR, f"{pid or os.getpid()}.json")


def busy(app):
    """Mid-turn, or about to carry on by itself: the window or any of its /manager threads."""
    if app.busy or (app.keep_going and app.stalled):
        return True
    manager = app.manager
    return bool(manager and any(t.busy or t.dialog is not None for t in manager.threads))


def waiting(app):
    """Whether it's waiting for the owner: a question or permission prompt up (not the page of
    conversations or a menu they opened themselves)."""
    dialog = getattr(app, "dialog", None)
    return dialog is not None and getattr(app, "page", None) is None and app.busy


def write(app):
    found = detach.where()
    state = {"pid": os.getpid(), "busy": busy(app), "session": app.session_id, "cwd": app.cwd,
             "tmux": None if found else os.environ.get("TMUX_PANE"),
             "detached_tmux": found and found[1], "tmux_socket": found and found[0], "updated": time.time(),
             # for Benji's window_status ("how's the Benji window doing?")
             "title": getattr(app, "tab_title", None), "waiting": waiting(app),
             "turn_started": getattr(app, "turn_started_at", None) if app.busy else None,
             "turn_ended": getattr(app, "turn_ended_at", None),
             "threads": len(app.manager.threads) if app.manager else 0,
             "failed": bool(getattr(app, "turn_failed", False)),  # its last turn ended in an error
             "local_task": os.environ.get("BENJI_LOCAL_TASK")}
    try:
        os.makedirs(DIR, exist_ok=True)
        tmp = path() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, path())
    except OSError:
        pass


def clear():
    try:
        os.remove(path())
    except OSError:
        pass
