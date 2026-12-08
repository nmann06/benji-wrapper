import asyncio
import io
import json
import os

import pytest

from benji_code import archive, recall


def record(kind, text, session="s", cwd="/w", **extra):
    if kind == "user":
        message = {"role": "user", "content": text}
    else:
        message = {"role": "assistant", "content": [{"type": "text", "text": text}]}
    return json.dumps({"type": kind, "message": message, "sessionId": session, "cwd": cwd, **extra})


def write(path, *lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        f.write("".join(line + "\n" for line in lines))
    return path


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "PROJECTS", str(tmp_path / "projects"))
    monkeypatch.setattr(archive, "SYNCED", str(tmp_path / "synced"))
    monkeypatch.setattr(archive, "SENT", str(tmp_path / "sent.json"))
    monkeypatch.setattr(archive, "computer", lambda: "hyde")
    return tmp_path


def test_find_sees_own_and_synced_conversations_newest_first(store):
    old = write(str(store / "projects" / "-w" / "aaaa1111.jsonl"),
                record("user", "fix the alarm clock"), record("assistant", "Fixed the alarm."))
    new = write(str(store / "synced" / "nates-laptop" / "bbbb2222.jsonl"),
                record("user", "power tracker page", cwd="C:\\Users\\nate"),
                json.dumps({"type": "ai-title", "aiTitle": "Power tracker"}))
    os.utime(old, (1000, 1000))
    found = archive.find()
    assert [(c.id, c.computer, c.title) for c in found] == [
        ("bbbb2222", "nates-laptop", "Power tracker"), ("aaaa1111", "hyde", "fix the alarm clock")]
    assert found[0].cwd == "C:\\Users\\nate"


def test_search_matches_prompts_and_replies_not_tool_output(store):
    write(str(store / "projects" / "-w" / "a1.jsonl"), record("user", "hello"),
          record("assistant", "The wake word model is retrained."))
    write(str(store / "projects" / "-w" / "b2.jsonl"), record("user", "hello"),
          json.dumps({"type": "user", "message": {"role": "user", "content": [
              {"type": "tool_result", "content": "wake word"}]}}))
    write(str(store / "projects" / "-w" / "c3.jsonl"), record("user", "nothing here"))
    assert [c.id for c in archive.find("pull up the wake word conversation")] == ["a1"]


def test_skips_empty_and_continued_and_meta(store):
    write(str(store / "projects" / "-w" / "e.jsonl"), record("user", "<command-name>/clear</command-name>"))
    write(str(store / "projects" / "-w" / "c.jsonl"), record("user", "hi"),
          json.dumps({"type": "continued-in", "sessionId": "x"}))
    assert archive.find() == []


def test_one_copy_per_conversation_the_newer(store):
    mine = write(str(store / "projects" / "-w" / "same.jsonl"), record("user", "hi"))
    theirs = write(str(store / "synced" / "nates-laptop" / "same.jsonl"), record("user", "hi"))
    os.utime(theirs, (1000, 1000))
    [found] = archive.find()
    assert found.path == mine


def test_read_gives_the_prompts_and_replies(store):
    write(str(store / "projects" / "-w" / "abcdef12.jsonl"),
          record("user", "what's the lab due date? <budget>12% used</budget>"),
          record("assistant", "Tuesday at 9:30."))
    got = archive.read("abcd")
    assert got["id"] == "abcdef12"
    assert got["transcript"] == "Owner: what's the lab due date?\n\nClaude: Tuesday at 9:30."


def test_transcript_trims_the_middle(store):
    path = write(str(store / "projects" / "-w" / "long.jsonl"),
                 record("user", "start " + "x" * 5000), record("assistant", "y" * 5000 + " end"))
    text = archive.transcript(path, chars=1000)
    assert text.startswith("Owner: start") and text.endswith("end") and "left out" in text
    assert len(text) < 1100


def test_locate_ambiguous_and_missing(store):
    write(str(store / "projects" / "-w" / "ab1.jsonl"), record("user", "one"))
    write(str(store / "projects" / "-w" / "ab2.jsonl"), record("user", "two"))
    with pytest.raises(LookupError, match="2 conversations"):
        archive.locate("ab")
    with pytest.raises(LookupError):
        archive.locate("zz")


def fake_hyde(store, monkeypatch):
    """ssh to hyde: runs archive.py's commands here, against a store of hyde's own."""
    hyde = store / "hyde"
    calls = []

    def ssh(host, command, data=b"", timeout=120):
        calls.append(command)
        saved = archive.PROJECTS, archive.SYNCED, archive.computer
        archive.PROJECTS, archive.SYNCED = str(hyde / "projects"), str(hyde / "synced")
        archive.computer = lambda: "hyde"
        try:
            args = command.split(" ", 3)[3]
            if args == "receive":
                out = io.StringIO()
                archive.receive(io.BytesIO(data), out)
                return out.getvalue().encode()
            import shlex
            import contextlib
            raw = io.BytesIO()
            text = io.TextIOWrapper(raw, write_through=True)
            with contextlib.redirect_stdout(text):
                archive.main(shlex.split(args))
            return raw.getvalue()
        finally:
            archive.PROJECTS, archive.SYNCED, archive.computer = saved
    monkeypatch.setattr(archive, "_ssh", ssh)
    return hyde, calls


def test_push_sends_only_whats_new(store, monkeypatch):
    monkeypatch.setattr(archive, "computer", lambda: "nates-laptop")
    hyde, calls = fake_hyde(store, monkeypatch)
    path = write(str(store / "projects" / "C--w" / "s1.jsonl"), record("user", "first"))
    assert archive.push("hyde") == 1
    copy = hyde / "synced" / "nates-laptop" / "s1.jsonl"
    assert copy.read_bytes() == open(path, "rb").read()
    assert archive.push("hyde") == 0  # nothing changed
    write(path, record("assistant", "second"))
    assert archive.push("hyde") == 1
    assert copy.read_bytes() == open(path, "rb").read()


def test_push_starts_over_when_hydes_copy_differs(store, monkeypatch):
    monkeypatch.setattr(archive, "computer", lambda: "nates-laptop")
    hyde, _ = fake_hyde(store, monkeypatch)
    path = write(str(store / "projects" / "C--w" / "s1.jsonl"), record("user", "first"))
    archive.push("hyde")
    copy = hyde / "synced" / "nates-laptop" / "s1.jsonl"
    copy.write_bytes(copy.read_bytes()[:10])  # hyde's copy is shorter than we think
    write(path, record("assistant", "second"))
    assert archive.push("hyde") == 1
    assert copy.read_bytes() == open(path, "rb").read()


def test_receive_refuses_bad_names(store):
    out = io.StringIO()
    archive.receive(io.BytesIO(b'{"computer": "../x", "id": "s", "offset": 0, "size": 2}\nhi'), out)
    assert "bad name" in out.getvalue()
    assert not os.path.exists(store / "synced")


def test_pull_up_from_hyde_copies_it_here(store, monkeypatch, tmp_path):
    monkeypatch.setattr(archive, "computer", lambda: "nates-laptop")
    monkeypatch.setattr(recall, "hyde", lambda: "nate@hyde")
    monkeypatch.setattr(recall.sessions, "PROJECTS", archive.PROJECTS)
    hyde, _ = fake_hyde(store, monkeypatch)
    write(str(hyde / "projects" / "-home-nate" / "h1.jsonl"),
          record("user", "the panel power page", cwd="/nowhere/home/nate"))
    found, _ = recall.find("power", 0)
    assert [c.id for c in found] == ["h1"]
    here = str(tmp_path / "here")
    os.makedirs(here)
    assert recall.prepare("h1", here) == ("h1", "the panel power page")
    copied = os.path.join(recall.sessions.project_dir(here), "h1.jsonl")
    assert open(copied).read() == open(hyde / "projects" / "-home-nate" / "h1.jsonl").read()


def test_pull_up_on_hyde_of_another_computers_conversation(store, monkeypatch, tmp_path):
    monkeypatch.setattr(recall, "hyde", lambda: None)
    monkeypatch.setattr(recall.sessions, "PROJECTS", archive.PROJECTS)
    write(str(store / "synced" / "nates-laptop" / "w1.jsonl"), record("user", "lab 4", cwd="C:\\lab"))
    here = str(tmp_path / "home")
    os.makedirs(here)
    assert recall.prepare("w1", here) == ("w1", "lab 4")
    assert os.path.exists(os.path.join(recall.sessions.project_dir(here), "w1.jsonl"))
    [only] = archive.find()  # the copy here and hyde's synced one are the same conversation
    assert only.id == "w1"


def test_window_tools(store, monkeypatch):
    monkeypatch.setattr(recall, "hyde", lambda: None)
    monkeypatch.setattr(recall.sessions, "PROJECTS", archive.PROJECTS)
    write(str(store / "projects" / "-w" / "abc.jsonl"), record("user", "alarm fix", cwd="/w"))

    class App:
        session_id, cwd, pull_up = "current", "/w", None
    app = App()
    text, failed = asyncio.run(recall.call(app, "find_conversations", {"search": "alarm"}))
    assert not failed and text.startswith("abc · alarm fix")
    text, failed = asyncio.run(recall.call(app, "open_conversation", {"id": "abc"}))
    assert not failed and app.pull_up == "abc"
    text, failed = asyncio.run(recall.call(app, "open_conversation", {"id": "nope"}))
    assert failed


def test_a_finished_turn_is_noted_once_for_benji(store, tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "TURNS_LOG", str(tmp_path / "turns.jsonl"))
    path = write(str(tmp_path / "projects" / "p" / "abc.jsonl"),
                 record("user", "first"), record("assistant", "one", timestamp="2026-12-07T01:00:00Z"),
                 record("user", "<budget>half</budget>\n\nfix the alarm"),
                 record("assistant", "Looking.", timestamp="2026-12-07T02:00:00Z"),
                 record("assistant", "Fixed, sir.", timestamp="2026-12-07T02:01:00Z"))
    assert archive.last_exchange(path) == ("fix the alarm", "Fixed, sir.", "2026-12-07T02:01:00Z")
    assert archive.last_exchange(path, tail=60)[0] == "fix the alarm"  # read whole when the end has no prompt
    assert archive.note_turn(path) and not archive.note_turn(path)
    logged = [json.loads(line) for line in open(tmp_path / "turns.jsonl")]
    assert [(t["session"], t["heard"], t["reply"]) for t in logged] == [("abc", "fix the alarm", "Fixed, sir.")]


def test_what_was_said_to_benji_goes_with_the_next_prompt_once(tmp_path):
    import time
    from datetime import datetime
    from benji_code import elsewhere
    log = tmp_path / "exchanges.jsonl"
    now = time.time()
    rows = [("voice", "lights off", "Lights off, sir."), ("claude", "from a window", "x"),
            ("discord", "what's due", "Lab 6, sir.")]
    log.write_text("".join(json.dumps({"time": datetime.fromtimestamp(now - 60 + n).isoformat(),
                                       "channel": ch, "heard": h, "reply": r}) + "\n"
                           for n, (ch, h, r) in enumerate(rows)))
    tracker = elsewhere.Tracker(str(log))
    note = tracker.note()
    assert "lights off" in note and "Lab 6" in note and "from a window" not in note
    assert tracker.note() == ""  # told once
    assert archive.prompt_text({"content": note + "\n\nhello"}) == "hello"
    assert elsewhere.without(note + "\n\nhello") == "hello"
