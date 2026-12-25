"""stopat_sync.py: one /stopat on every computer, hyde's. Temp files only; "ssh to hyde" runs the
script's own hyde end against a temp file standing in for hyde's settings."""

import io
import json
import os
import subprocess
import sys

import pytest
from test_app import epoch, home, make, plan, ready, send, until  # noqa: F401 (fixtures)

from benji_code import app as app_module, stopat_sync


@pytest.fixture
def hyde(tmp_path, monkeypatch):
    """hyde's settings and pulls in a folder of their own; _ssh answers from them."""
    folder = tmp_path / "hyde"
    folder.mkdir()
    settings, pulls = folder / "benji-window.json", folder / "pulls.json"
    calls = []

    def ssh(host, args, data=""):
        calls.append(args)
        if host == "asleep":
            raise OSError("ssh: connect to host hyde: Connection timed out")
        return stopat_sync.serve(args.split(), io.StringIO(data), path=str(settings), pulls=str(pulls))
    monkeypatch.setattr(stopat_sync, "_ssh", ssh)
    monkeypatch.setattr(stopat_sync, "computer", lambda: "nates-laptop")
    return {"settings": settings, "pulls": pulls, "calls": calls}


def read(path):
    return json.loads(path.read_text())


def test_takes_hydes_value_keeping_its_other_settings(tmp_path, hyde):
    local = tmp_path / "local.json"
    local.write_text(json.dumps({"colour": "green", "stop_at": {"five_hour": 70}}))
    hyde["settings"].write_text(json.dumps({"stop_at": {"five_hour": 90, "seven_day": 95}}))
    assert stopat_sync.sync("hyde", str(local)) is True
    assert read(local) == {"colour": "green", "stop_at": {"five_hour": 90, "seven_day": 95}}
    assert read(hyde["pulls"])["nates-laptop"]["stop_at"] == {"five_hour": 90, "seven_day": 95}
    assert stopat_sync.sync("hyde", str(local)) is False  # nothing new


def test_sends_its_own_change_to_hyde(tmp_path, hyde):
    local = tmp_path / "local.json"
    local.write_text(json.dumps({"stop_at": {"five_hour": 80}}))
    hyde["settings"].write_text(json.dumps({"keep_going": True, "stop_at": None}))
    stopat_sync.sync("hyde", str(local), push=True)
    assert read(hyde["settings"]) == {"keep_going": True, "stop_at": {"five_hour": 80}}
    assert stopat_sync.UNSYNCED not in read(local)
    assert read(hyde["pulls"])["nates-laptop"]["stop_at"] == {"five_hour": 80}


def test_a_change_made_while_hyde_is_asleep_goes_later_and_isnt_overwritten(tmp_path, hyde):
    local = tmp_path / "local.json"
    local.write_text(json.dumps({"stop_at": {"five_hour": 60}}))
    hyde["settings"].write_text(json.dumps({"stop_at": {"five_hour": 90}}))
    with pytest.raises(OSError):
        stopat_sync.sync("asleep", str(local), push=True)
    assert read(local)[stopat_sync.UNSYNCED] is True
    stopat_sync.sync("hyde", str(local))  # the next ordinary sync sends it rather than taking hyde's
    assert read(hyde["settings"])["stop_at"] == {"five_hour": 60}
    assert read(local) == {"stop_at": {"five_hour": 60}}


def test_hub_push_keeps_a_change_not_yet_sent(tmp_path):
    settings = tmp_path / "benji-window.json"
    settings.write_text(json.dumps({"stop_at": {"five_hour": 60}, stopat_sync.UNSYNCED: True}))
    import base64
    data = base64.b64encode(json.dumps({"stop_at": {"five_hour": 99}}).encode()).decode()
    out = stopat_sync.serve(["put", "hyde", "--from-hub", data], io.StringIO(""), path=str(settings),
                            pulls=str(tmp_path / "pulls.json"))
    assert out["kept"] is True
    assert read(settings)["stop_at"] == {"five_hour": 60}


def test_runs_as_a_stdlib_script_from_stdin(tmp_path):
    """How the hub sends it to quattro: python3 -I - put hyde --from-hub BASE64, the file on stdin."""
    import base64
    (tmp_path / ".claude").mkdir()
    data = base64.b64encode(json.dumps({"stop_at": {"seven_day": 90}}).encode()).decode()
    source = open(stopat_sync.__file__).read()
    r = subprocess.run([sys.executable, "-I", "-", "put", "hyde", "--from-hub", data], input=source,
                       capture_output=True, text=True, env={**os.environ, "HOME": str(tmp_path)}, timeout=20)
    assert json.loads(r.stdout) == {"ok": True}
    assert read(tmp_path / ".claude" / "benji-window.json") == {"stop_at": {"seven_day": 90}}


def test_remote_only_off_hyde(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("BENJI_HYDE", "nate@hyde")
    assert stopat_sync.remote() == "nate@hyde"
    (tmp_path / "benji").mkdir()
    assert stopat_sync.remote() is None


# The window --------------------------------------------------------------------------------

@pytest.fixture
def elsewhere(hyde, monkeypatch):
    """The window believes it's on another computer, with hyde reachable."""
    monkeypatch.setattr(stopat_sync, "remote", lambda: "hyde")
    return hyde


async def test_window_elsewhere_takes_hydes_stopat_when_it_opens(home, epoch, elsewhere):
    elsewhere["settings"].write_text(json.dumps({"stop_at": {"five_hour": 80}}))
    plan(home, epoch, 10)
    app = make(home)
    async with app.run_test() as pilot:
        await ready(pilot)
        await until(pilot, lambda: app.stop_at.limits["five_hour"] == 80)
        assert app_module.load_setting("stop_at", None) == {"five_hour": 80}


async def test_window_elsewhere_sends_its_stopat_to_hyde(home, epoch, elsewhere):
    plan(home, epoch, 10)
    app = make(home)
    async with app.run_test() as pilot:
        await ready(pilot)
        await send(pilot, "/stopat 85")
        await until(pilot, lambda: elsewhere["settings"].exists()
                    and read(elsewhere["settings"]).get("stop_at") == {"five_hour": 85})
        assert app.stop_at.limits["five_hour"] == 85


async def test_window_on_hyde_never_syncs(home, epoch, hyde, monkeypatch):
    monkeypatch.setattr(stopat_sync, "remote", lambda: None)
    plan(home, epoch, 10)
    app = make(home)
    async with app.run_test() as pilot:
        await ready(pilot)
        await send(pilot, "/stopat 85")
        await until(pilot, lambda: app.stop_at.limits["five_hour"] == 85)
    assert hyde["calls"] == []
