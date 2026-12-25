import json
import os
from types import SimpleNamespace

from benji_code import presence


def window(**kw):
    state = dict(busy=False, keep_going=True, stalled=None, manager=None, session_id="abc", cwd="/tmp")
    state.update(kw)
    return SimpleNamespace(**state)


def thread(status="finished", dialog=None):
    return SimpleNamespace(busy=status in ("starting", "working"), dialog=dialog)


def test_idle_window():
    assert not presence.busy(window())


def test_busy_turn():
    assert presence.busy(window(busy=True))


def test_waiting_out_the_usage_limit():
    assert presence.busy(window(stalled=1730700000))
    assert not presence.busy(window(stalled=1730700000, keep_going=False))


def test_manager_threads():
    assert not presence.busy(window(manager=SimpleNamespace(threads=[thread(), thread("stopped")])))
    assert presence.busy(window(manager=SimpleNamespace(threads=[thread(), thread("working")])))
    assert presence.busy(window(manager=SimpleNamespace(threads=[thread(dialog=object())])))


def test_write_and_clear():
    presence.write(window(session_id="s1", cwd="/home"))
    with open(presence.path()) as f:
        state = json.load(f)
    assert (state["pid"], state["busy"], state["session"], state["cwd"]) == (os.getpid(), False, "s1", "/home")
    presence.clear()
    assert not os.path.exists(presence.path())


def test_what_benji_reads(monkeypatch):
    monkeypatch.setenv("BENJI_LOCAL_TASK", "353 prelab")
    presence.write(window(busy=True, tab_title="353 prelab", dialog=object(), page=None,
                          turn_started_at=100.0, turn_ended_at=50.0))
    with open(presence.path()) as f:
        state = json.load(f)
    presence.clear()
    assert state["title"] == "353 prelab" and state["waiting"] and state["local_task"] == "353 prelab"
    assert state["turn_started"] == 100.0 and state["turn_ended"] == 50.0 and state["threads"] == 0


def test_the_page_of_conversations_isnt_waiting():
    assert not presence.waiting(window(busy=True, dialog=object(), page=object()))
    assert not presence.waiting(window(dialog=object(), page=None))  # idle: a menu you opened


def test_inbox_messages_are_taken_once_oldest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(presence, "INBOX", str(tmp_path))
    folder = tmp_path / str(os.getpid())
    folder.mkdir()
    (folder / "2.json").write_text(json.dumps({"text": "and then push", "from": "voice"}))
    (folder / "1.json").write_text(json.dumps({"text": "commit", "from": "discord"}))
    (folder / ".3.json.tmp").write_text("half written")
    (folder / "4.json").write_text("not json")
    (folder / "5.json").write_text(json.dumps({"text": "   "}))
    assert presence.take_messages() == [{"text": "commit", "from": "discord"},
                                        {"text": "and then push", "from": "voice"}]
    assert sorted(p.name for p in folder.iterdir()) == [".3.json.tmp"]
    assert presence.take_messages() == []


def test_no_inbox_is_no_messages(tmp_path, monkeypatch):
    monkeypatch.setattr(presence, "INBOX", str(tmp_path / "none"))
    assert presence.take_messages() == []


def test_the_record_says_it_reads_its_inbox(tmp_path, monkeypatch):
    monkeypatch.setattr(presence, "DIR", str(tmp_path))
    monkeypatch.setattr(presence, "path", lambda pid=None: str(tmp_path / "me.json"))
    app = window(tab_title="t", dialog=None, page=None, manager=None)
    presence.write(app)
    assert json.loads((tmp_path / "me.json").read_text())["inbox"] is True


def test_thread_states_for_the_tasks_page():
    import time
    coordinator = SimpleNamespace(number=1, title="Hub", session="s1", look="working", activity="Bash(pytest)",
                                  turn_started=time.monotonic() - 60, ended=None, resumes=None, parent=None)
    worker = SimpleNamespace(number=2, title="Page", session=None, look="attention", activity="",
                             turn_started=time.monotonic() - 5, ended=time.monotonic(), resumes=None,
                             parent=coordinator)
    found = presence.thread_states(window(manager=SimpleNamespace(threads=[coordinator, worker])))
    assert [(t["number"], t["status"], t["parent"]) for t in found] == [(1, "working", None), (2, "attention", 1)]
    assert abs(found[0]["started"] - (time.time() - 60)) < 2 and found[0]["ended"] is None
    assert abs(found[1]["ended"] - time.time()) < 2
    assert presence.thread_states(window()) == []
