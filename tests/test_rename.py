"""After the rename from Jarvis to Benji: the window writes the new names and still reads the old."""

import json
import os
import time

from benji_code import app as app_module, names, presence, sessions


def test_env_reads_benji_first_then_jarvis():
    assert names.env("MODE", "auto", {}) == "auto"
    assert names.env("MODE", "auto", {"JARVIS_MODE": "plan"}) == "plan"
    assert names.env("MODE", "auto", {"JARVIS_MODE": "plan", "BENJI_MODE": "default"}) == "default"
    assert names.env("MODE", "auto", {"BENJI_MODE": ""}) == ""


def test_newest_prefers_the_new_file_unless_the_old_is_newer(tmp_path):
    new, old = str(tmp_path / "new.json"), str(tmp_path / "old.json")
    assert names.newest(new, old) == new  # neither
    open(old, "w").close()
    assert names.newest(new, old) == old  # only the old
    open(new, "w").close()
    os.utime(old, (time.time() - 60,) * 2)
    assert names.newest(new, old) == new
    os.utime(old, (time.time() + 60,) * 2)  # a window on the old code wrote it since
    assert names.newest(new, old) == old


def test_settings_carry_over_from_the_old_file(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "SETTINGS", str(tmp_path / "benji-window.json"))
    (tmp_path / "old").mkdir()
    with open(app_module.OLD_SETTINGS, "w") as f:
        json.dump({"colour": "grey", "manager_auto": False}, f)
    assert app_module.load_setting("colour", None) == "grey"
    app_module.save_setting("keep_going", True)
    with open(tmp_path / "benji-window.json") as f:
        assert json.load(f) == {"colour": "grey", "manager_auto": False, "keep_going": True}
    assert app_module.load_setting("manager_auto", True) is False


def test_threads_and_finished_from_before_the_rename(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "MANAGERS", str(tmp_path / "benji-manager"))
    monkeypatch.setattr(sessions, "FINISHED", str(tmp_path / "benji-finished.json"))
    os.makedirs(sessions.OLD_MANAGERS)
    with open(os.path.join(sessions.OLD_MANAGERS, "s1.json"), "w") as f:
        json.dump({"session": "s1", "threads": [{"number": 1, "session": "t1"}]}, f)
    with open(sessions.OLD_FINISHED, "w") as f:
        json.dump(["s0"], f)
    assert sessions.load_manager("s1") == [{"number": 1, "session": "t1"}]
    assert sessions.manager_sessions() == ({"s1"}, {"t1"})
    assert sessions.finished_sessions() == {"s0"}
    sessions.set_finished("s1")
    assert sessions.finished_sessions() == {"s0", "s1"} and os.path.exists(sessions.FINISHED)
    sessions.save_manager("s1", [{"number": 1, "session": "t1"}, {"number": 2, "session": "t2"}])
    assert len(sessions.load_manager("s1")) == 2 and os.path.exists(os.path.join(sessions.MANAGERS, "s1.json"))
    sessions.save_manager("s1", [])
    assert sessions.load_manager("s1") == [] and sessions.manager_sessions() == (set(), set())


def test_presence_says_which_tmux_socket(monkeypatch):
    monkeypatch.setenv("TMUX", "/tmp/tmux-1000/jarvis,4242,0")
    monkeypatch.delenv("BENJI_TMUX", raising=False)
    monkeypatch.setenv("JARVIS_TMUX", "jarvis-5")
    window = type("W", (), dict(busy=False, keep_going=False, stalled=None, manager=None, session_id="s", cwd="/"))
    presence.write(window)
    with open(presence.path()) as f:
        state = json.load(f)
    assert os.path.basename(presence.DIR) == "benji-windows"
    assert (state["detached_tmux"], state["tmux_socket"], state["tmux"]) == ("jarvis-5", "jarvis", None)
    presence.clear()
