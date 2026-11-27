import json
import os
import shlex
import subprocess

import pytest

from benji_code import detach

INSIDE = {"TMUX": "/tmp/tmux-1000/benji,4242,0", "BENJI_TMUX": "benji-2", "SSH_CONNECTION": "x"}
OLD_INSIDE = {"TMUX": "/tmp/tmux-1000/jarvis,4242,0", "JARVIS_TMUX": "jarvis-2", "SSH_CONNECTION": "x"}


def test_session_only_in_the_benji_socket():
    assert detach.session(INSIDE) == "benji-2"
    assert detach.where(INSIDE) == ("benji", "benji-2")
    assert detach.session({**INSIDE, "TMUX": "/tmp/tmux-1000/default,1,0"}) is None
    assert detach.session({"TMUX": INSIDE["TMUX"]}) is None
    assert detach.session({}) is None


def test_a_window_from_before_the_rename_is_still_in_its_session():
    assert detach.where(OLD_INSIDE) == ("jarvis", "jarvis-2")
    assert detach.session({**OLD_INSIDE, "TMUX": "/tmp/tmux-1000/default,1,0"}) is None


def test_why_not(monkeypatch):
    monkeypatch.setattr(detach.sys, "platform", "linux")
    monkeypatch.setattr(detach.shutil, "which", lambda name: "/usr/bin/tmux")
    assert "tmux of your own" in detach.why_not({"TMUX": "/tmp/tmux-1000/default,1,0"})
    assert "isn't over ssh" in detach.why_not({})
    assert "--no-tmux" in detach.why_not({"SSH_CONNECTION": "x", "BENJI_NO_TMUX": "1"})
    assert "--no-tmux" in detach.why_not({"SSH_CONNECTION": "x", "JARVIS_NO_TMUX": "1"})
    assert "opened before" in detach.why_not({"SSH_TTY": "/dev/pts/3"})
    monkeypatch.setattr(detach.shutil, "which", lambda name: None)
    assert "isn't installed" in detach.why_not({"SSH_TTY": "/dev/pts/3"})


def test_names_and_hint(monkeypatch):
    assert detach.next_name(set()) == "benji-1"
    assert detach.next_name({"benji-1", "benji-3", "jarvis-2"}) == "benji-2"
    found = [{"name": "benji-1", "socket": "benji", "attached": False, "created": 0, "cwd": "/"},
             {"name": "benji-2", "socket": "benji", "attached": True, "created": 0, "cwd": "/"},
             {"name": "benji-1", "socket": "jarvis", "attached": True, "created": 0, "cwd": "/"}]
    monkeypatch.setattr(detach, "sessions", lambda: found)
    assert detach.hint(("benji", "benji-2")) == "1 detached window: benji attach"
    assert detach.hint(("benji", "benji-1")) is None
    assert detach.hint(("jarvis", "benji-1")) == "1 detached window: benji attach"


def test_sessions_on_both_sockets(monkeypatch):
    def run(cmd, **kw):
        out = {"benji": "benji-1\t0\t1730700000\t/home\n", "jarvis": "jarvis-4\t1\t1730600000\t/\n"}[cmd[2]]
        return subprocess.CompletedProcess(cmd, 0, stdout=out)

    monkeypatch.setattr(detach.shutil, "which", lambda name: "/usr/bin/tmux")
    monkeypatch.setattr(detach.subprocess, "run", run)
    assert [(s["socket"], s["name"], s["attached"]) for s in detach.sessions()] == [
        ("benji", "benji-1", False), ("jarvis", "jarvis-4", True)]
    assert [s["name"] for s in detach.sessions(["benji"])] == ["benji-1"]


def test_attach_goes_to_a_window_on_the_old_socket(monkeypatch):
    runs = []
    waiting = [{"name": "jarvis-3", "socket": "jarvis", "attached": False, "created": 0, "cwd": "/"}]
    monkeypatch.setattr(detach, "sessions", lambda sockets=detach.SOCKETS: waiting)
    monkeypatch.setattr(detach.subprocess, "run", lambda cmd, **kw: runs.append(cmd) or subprocess.CompletedProcess(cmd, 1))
    monkeypatch.delenv("TMUX", raising=False)
    detach.attach()
    assert runs == [["tmux", "-L", "jarvis", "attach-session", "-t", "=jarvis-3"]]


def test_start_runs_the_launcher_in_a_new_session(monkeypatch, tmp_path):
    runs, handed = [], {}

    def run(cmd, **kw):
        runs.append(cmd)
        if "new-session" in cmd:  # what inner() would get, read before start() tidies up
            path = shlex.split(cmd[-1])[5]
            handed.update(json.load(open(path)), mode=oct(os.stat(path).st_mode & 0o777))
        out = "" if "list-sessions" not in cmd else "benji-1\t0\t1730700000\t/home\n"
        return subprocess.CompletedProcess(cmd, 0, stdout=out)

    monkeypatch.setattr(detach.subprocess, "run", run)
    monkeypatch.setattr(detach, "erase_line", lambda: None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("COLORTERM", "truecolor")
    monkeypatch.setenv("SECRET_TOKEN", "hunter2")
    monkeypatch.setenv("TERM", "xterm-256color")
    assert detach.start(["-c", "--model", "opus 5"]) == 0
    new = next(c for c in runs if "new-session" in c)
    assert new[:5] == ["tmux", "-L", "benji", "-f", detach.CONFIG]
    assert new[new.index("-s") + 1] == "benji-2" and new[new.index("-c") + 1] == str(tmp_path)
    assert not any("hunter2" in x for x in new)  # not on a command line ps shows
    inner = shlex.split(new[-1])
    assert inner[0] == "exec" and inner[3:5] == [detach.__file__, "inner"] and inner[6:] == ["-c", "--model", "opus 5"]
    assert handed["SECRET_TOKEN"] == "hunter2" and handed["BENJI_TMUX"] == "benji-2" and handed["mode"] == "0o600"
    assert "TERM" not in handed  # tmux's own, for the inside
    assert not list(tmp_path.glob("benji-tmux-env-*"))


def test_a_crash_shows_what_the_window_printed(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(detach, "CRASHES", str(tmp_path / ".cache"))
    (tmp_path / ".cache").mkdir()
    (tmp_path / ".cache" / "benji-tmux-benji-4.txt").write_text(
        "Traceback (most recent call last):\nValueError: boom\n\n\n")
    monkeypatch.setattr(detach, "sessions", lambda sockets=detach.SOCKETS: [])
    monkeypatch.setattr(detach, "erase_line", lambda: None)
    assert detach.after("benji-4", 0) == 1
    assert capsys.readouterr().out == "Traceback (most recent call last):\nValueError: boom\n"
    assert not (tmp_path / ".cache" / "benji-tmux-benji-4.txt").exists()


def test_a_detach_says_how_to_get_back(monkeypatch, capsys):
    monkeypatch.setattr(detach, "sessions", lambda sockets=detach.SOCKETS: [{"name": "benji-1", "attached": False, "created": 0, "cwd": "/"}])
    monkeypatch.setattr(detach, "erase_line", lambda: None)
    assert detach.after("benji-1", 0) == 0
    assert "benji attach" in capsys.readouterr().out


def test_revive_opens_a_detached_session_with_the_given_environment(monkeypatch, tmp_path):
    runs, handed = [], {}

    def run(cmd, **kw):
        runs.append(cmd)
        if "new-session" in cmd:
            path = shlex.split(cmd[-1])[5]
            handed.update(json.load(open(path)), mode=oct(os.stat(path).st_mode & 0o777))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(detach.subprocess, "run", run)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    detach.revive("jarvis-2", str(tmp_path), ["-r", "abc"], {"PATH": "/x", "TERM": "dumb", "TMUX": "y", "JARVIS_TMUX": "jarvis-2"},
                  ["systemd-run", "--scope"])
    new = runs[-1]
    assert new[:3] == ["systemd-run", "--scope", "tmux"] and new[3:5] == ["-L", "benji"]  # an old window, reopened on the new socket
    assert "-d" in new and new[new.index("-s") + 1] == "jarvis-2" and new[new.index("-f") + 1] == detach.CONFIG
    assert shlex.split(new[-1])[3:5] == [detach.__file__, "inner"] and shlex.split(new[-1])[6:] == ["-r", "abc"]
    assert handed["PATH"] == "/x" and handed["BENJI_TMUX"] == "jarvis-2" and handed["mode"] == "0o600"
    assert "TERM" not in handed and "TMUX" not in handed and "JARVIS_TMUX" not in handed
    assert len(list(tmp_path.glob("benji-tmux-env-*"))) == 1  # inner() removes it as it starts


def test_revive_refuses_a_name_in_use_and_cleans_up_a_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(detach, "sessions", lambda sockets=detach.SOCKETS: [{"name": "benji-1", "attached": False, "created": 0, "cwd": "/"}])
    with pytest.raises(OSError, match="already"):
        detach.revive("benji-1", "/", [], {})
    monkeypatch.setattr(detach, "sessions", lambda sockets=detach.SOCKETS: [])
    monkeypatch.setattr(detach.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom"))
    with pytest.raises(OSError, match="boom"):
        detach.revive("benji-1", "/", [], {}, ["systemd-run"])
    assert not list(tmp_path.glob("benji-tmux-env-*"))
