"""The line Benji speaks when a window's Claude finishes or needs the owner (spoken.py), end to end
with the hook in ~/benji/deploy/claude-hook.py: Claude picks it with mcp__window__say, the window
leaves it for the hook, the hook says it once. Nothing here touches the real alert socket."""

import importlib.util
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_app import entries, home, make, ready, send, sent, until

from benji_code import spoken
from benji_code.widgets import ToolEntry

HOOK = Path.home() / "benji" / "deploy" / "claude-hook.py"
needs_hook = pytest.mark.skipif(not HOOK.exists(), reason="Benji's hook isn't on this machine")
LINE = "The alarm fix is done, all tests pass"


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    """Where the window leaves lines and the hook looks for them: a runtime dir of its own."""
    monkeypatch.setattr(spoken, "DIR", str(tmp_path / "benji-claude" / "say"))
    return tmp_path


def run_hook(runtime, event, window="w1"):
    """What the hook sends for event to a fake alert socket (None if nothing), as Claude Code runs it."""
    path = str(runtime / "alerts.sock")
    if os.path.exists(path):
        os.remove(path)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    server.settimeout(0.5)
    try:
        (runtime / "benji-claude").mkdir(exist_ok=True)
        (runtime / "benji-claude" / event["session_id"]).write_text(str(time.time() - 120))  # a long turn
        env = {k: v for k, v in os.environ.items()
               if k not in {p + n for p in ("BENJI_", "JARVIS_") for n in ("WINDOW", "PROJECT", "LOCAL_TASK")}}
        env.update(XDG_RUNTIME_DIR=str(runtime), ALERT_SOCKET=path, BENJI_WINDOW=window)
        subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"cwd": "/home/nate/benji", **event}),
                       text=True, env=env, timeout=10, check=True)
        try:
            conn, _ = server.accept()
        except socket.timeout:
            return None
        with conn:
            return json.loads(conn.makefile().readline())["text"]
    finally:
        server.close()


def test_clean_keeps_one_short_plain_sentence():
    assert spoken.clean(LINE) == (LINE, None)
    assert spoken.clean("I need you to pick a Mandarin voice.") == ("I need you to pick a Mandarin voice.", None)
    assert spoken.clean("**The alarm fix**\n is done, see https://a.b/c\x07 [now](http://x)")[0] == \
        "The alarm fix is done, see now"


@pytest.mark.parametrize("bad", [
    "", "  \n ", "word " * 13, "x" * 81, "It is done. All of it is done.", "Run rm -rf build now", "I ran `make test`",
    "The key is sk-abcdefgh12345678", "Token is ghp_abcdefghij", "Open /etc/passwd now", "Pipe it | to grep",
    "Set A=1 first", "Build 3f2a9c1b7d4e6a80 is ready", None, 5])
def test_clean_refuses_the_rest_rather_than_cutting_it_short(bad):
    line, problem = spoken.clean(bad)
    assert line is None and problem


@needs_hook
def test_the_hook_and_the_window_agree_on_what_may_be_said():
    spec = importlib.util.spec_from_file_location("claude_hook", HOOK)
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    for text in (LINE, "I need you to pick a Mandarin voice.", "", "word " * 13, "x" * 81, "One. Two.", "`ls`",
                 "**bold** see https://a.b now", "Run rm -rf build now", "Open /etc/passwd", "Done\nnow\x00",
                 "Key is sk-abcdefgh12345678", "Build 3f2a9c1b7d4e6a80", "Token is ghp_abcdefghij", "It's 9am; go"):
        assert hook.clean_line(text) == spoken.clean(text)[0], text
    assert hook.SAY_CHARS == spoken.MAX_CHARS
    assert hook.SAY_WORDS == spoken.MAX_WORDS


def test_say_saves_by_session_and_kind(runtime):
    assert spoken.say("s-1", "done", LINE) == ("Noted.", False)
    assert spoken.say("s-1", "need", "I need a voice")[1] is False
    assert Path(spoken.path("s-1", "done")).read_text() == LINE
    assert Path(spoken.path("s-1", "need")).read_text() == "I need a voice"
    assert not Path(spoken.path("s-2", "done")).exists()
    assert not [n for n in os.listdir(spoken.DIR) if n.endswith(".tmp")]


def test_say_says_what_is_wrong_and_saves_nothing(runtime):
    for args in (("s-1", "done", "x" * 90), ("s-1", "later", LINE), ("", "done", LINE), (None, "done", LINE),
                 ("s-1", "done", LINE, True)):
        text, failed = spoken.say(*args)
        assert failed and text
    assert not os.path.exists(spoken.DIR) or not os.listdir(spoken.DIR)
    assert spoken.say("s-1", "need", LINE, True)[1] is False  # asking is fine with threads at work


async def test_claude_picks_the_line_and_the_hook_says_it_once(home, runtime):
    app = make(home)
    async with app.run_test(size=(110, 40)) as pilot:
        await ready(pilot)
        argv = next(m["argv"] for m in sent(home) if "argv" in m)
        assert argv[argv.index("--append-system-prompt") + 1].endswith(spoken.PROMPT)
        assert "say" in {t["name"] for t in app.window_tools()}
        await send(pilot, f"say line: done {LINE}")
        await until(pilot, lambda: not app.busy and os.path.exists(spoken.path(app.session_id, "done")))
        assert Path(spoken.path(app.session_id, "done")).read_text() == LINE
        shown = [e for e in entries(app, ToolEntry) if e.tool_name == "mcp__window__say"]
        assert shown and all(not e.display for e in shown)  # off the transcript until ctrl+o
        if HOOK.exists():
            stop = {"session_id": app.session_id, "hook_event_name": "Stop"}
            assert run_hook(runtime, stop) == LINE
            assert run_hook(runtime, stop) == "I'm finished in benji."  # a line is used once


@needs_hook
async def test_a_line_that_is_too_long_comes_back_to_claude_and_the_hook_says_the_usual_one(home, runtime):
    app = make(home)
    async with app.run_test(size=(110, 40)) as pilot:
        await ready(pilot)
        await send(pilot, "say line: done " + "and then some more " * 8)
        await until(pilot, lambda: not app.busy and any(
            "isError" in json.dumps(m) or "Not spoken" in json.dumps(m) for m in sent(home)))
        assert not os.path.exists(spoken.path(app.session_id, "done"))
        assert run_hook(runtime, {"session_id": app.session_id, "hook_event_name": "Stop"}) == "I'm finished in benji."


async def test_a_local_task_has_no_say(home, runtime):
    app = make(home, unattended=True, system_prompt="Work on your own.")
    async with app.run_test(size=(110, 40)) as pilot:
        await ready(pilot)
        argv = next(m["argv"] for m in sent(home) if "argv" in m)
        assert spoken.PROMPT not in argv[argv.index("--append-system-prompt") + 1]
        assert "say" not in {t["name"] for t in app.window_tools()}


async def test_a_thread_has_its_own_say_and_a_coordinator_cant_claim_it_is_finished_with_threads_at_work(home, runtime):
    app = make(home)
    async with app.run_test(size=(110, 40)) as pilot:
        await ready(pilot)
        call = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": "say", "arguments": {"kind": "done", "line": LINE}}}
        worker = SimpleNamespace(session="thread-sess", status="working", parent=None)
        app.session_id = "coord-sess"
        app.manager = SimpleNamespace(threads=[worker])
        # The coordinator, with a thread still working: nothing saved, and it's told why.
        reply = (await app.handle_window_mcp("window", call))["result"]
        assert reply["isError"] and "still working" in reply["content"][0]["text"]
        assert not os.path.exists(spoken.path("coord-sess", "done"))
        # The thread's own line goes under its own session, not the coordinator's.
        reply = (await app.handle_window_mcp("window", call, worker))["result"]
        assert not reply["isError"]
        assert Path(spoken.path("thread-sess", "done")).read_text() == LINE
        assert not os.path.exists(spoken.path("coord-sess", "done"))
        # A thread's tools are say alone.
        listed = (await app.handle_window_mcp("window", {"jsonrpc": "2.0", "id": 8, "method": "tools/list"}, worker))
        assert [t["name"] for t in listed["result"]["tools"]] == ["say"]
        # Once its threads are done, the coordinator can.
        worker.status = "done"
        reply = (await app.handle_window_mcp("window", call))["result"]
        assert not reply["isError"] and Path(spoken.path("coord-sess", "done")).read_text() == LINE
        app.manager = None
