"""The laptop link's app_update at the laptop's end (benji_code/laptop_link.py update_app): what it
will run, waiting for OneDrive, and the order of closing, installing and starting the app. The
Windows steps (registry, taskkill, the installer) are played here."""
import hashlib
import os

import pytest

from benji_code import laptop_link as link

SETUP = b"MZ new installer"
SHA = hashlib.sha256(SETUP).hexdigest()


@pytest.fixture
def onedrive(tmp_path, monkeypatch):
    top = tmp_path / "OneDrive"
    (top / "Benji").mkdir(parents=True)
    monkeypatch.setattr(link, "onedrive_folders", lambda: [str(top)])
    return top


def request(**extra):
    return {"id": "u1", "kind": "app_update", "onedrive": "Benji/Benji-setup.exe",
            "name": "Benji-setup.exe", "sha256": SHA, "size": len(SETUP), "sync_wait": 0, **extra}


class Laptop:
    """The Windows steps, recorded."""

    def __init__(self, installed=None, running=True, install_fails=False):
        self.dir, self.running, self.install_fails, self.did = installed, running, install_fails, []

    def ops(self):
        return {"installed_dir": lambda: self.dir, "close": self.close, "install": self.install,
                "start": self.start, "running": lambda: self.running, "settle": lambda: None}

    def close(self):
        was, self.running = self.running, False
        self.did.append("close")
        return was

    def install(self, setup, folder):
        with open(setup, "rb") as f:
            assert f.read() == SETUP
        self.did.append(("install", os.path.basename(setup), folder))
        if self.install_fails:
            raise link.Refused("the installer failed (exit code 2)")
        self.dir = self.dir or folder

    def start(self, folder):
        self.did.append(("start", folder))
        self.running = True


def test_first_install_goes_beside_not_into_the_window_folder(onedrive, tmp_path):
    (onedrive / "Benji" / "Benji-setup.exe").write_bytes(SETUP)
    pc = Laptop(installed=None, running=False)
    update = link.update_app(request(), ops=pc.ops(), updates=str(tmp_path / "updates"))
    assert pc.did == ["close", ("install", "Benji-setup.exe", link.APP_DIR), ("start", link.APP_DIR)]
    assert link.APP_DIR != link.STATE  # %LOCALAPPDATA%\Benji is the Benji window's
    assert update["installed"] == link.APP_DIR and update["started"] is True
    assert update["was_running"] is False
    assert (tmp_path / "updates" / "Benji-setup.exe").read_bytes() == SETUP  # run from a copy


def test_an_update_reuses_the_install_and_restarts_it(onedrive, tmp_path):
    (onedrive / "Benji" / "Benji-setup.exe").write_bytes(SETUP)
    pc = Laptop(installed=r"C:\Apps\Benji", running=True)
    update = link.update_app(request(), ops=pc.ops(), updates=str(tmp_path / "u"))
    assert pc.did == ["close", ("install", "Benji-setup.exe", None), ("start", r"C:\Apps\Benji")]
    assert update["was_running"] is True and update["started"] is True


def test_waits_for_onedrive_to_bring_the_new_one(onedrive, tmp_path):
    there = onedrive / "Benji" / "Benji-setup.exe"
    there.write_bytes(b"MZ old installer")
    looks = []

    def sleep(_):
        looks.append(1)
        if len(looks) == 2:
            there.write_bytes(SETUP)  # OneDrive syncs it
    clock = iter(range(100)).__next__
    assert link.synced_setup("Benji/Benji-setup.exe", SHA, 60, sleep=sleep, clock=clock) == str(there)
    assert len(looks) == 2


def test_gives_up_on_an_old_installer(onedrive, tmp_path):
    (onedrive / "Benji" / "Benji-setup.exe").write_bytes(b"MZ old installer")
    pc = Laptop(installed=r"C:\Apps\Benji")
    with pytest.raises(link.Refused) as caught:
        link.update_app(request(), ops=pc.ops(), updates=str(tmp_path / "u"))
    assert "an older one is there" in str(caught.value)
    assert pc.did == []  # nothing closed or installed


def test_a_failed_install_starts_the_old_app_again(onedrive, tmp_path):
    (onedrive / "Benji" / "Benji-setup.exe").write_bytes(SETUP)
    pc = Laptop(installed=r"C:\Apps\Benji", running=True, install_fails=True)
    with pytest.raises(link.Refused):
        link.update_app(request(), ops=pc.ops(), updates=str(tmp_path / "u"))
    assert pc.did == ["close", ("install", "Benji-setup.exe", None), ("start", r"C:\Apps\Benji")]


@pytest.mark.parametrize("bad", [
    {"onedrive": "Benji/evil.exe"}, {"onedrive": "Benji/sub/Benji-setup.exe"},
    {"onedrive": "Other/Benji-setup.exe"}, {"onedrive": "../Benji/Benji-setup.exe"},
    {"onedrive": "Benji/Benji-setup.exe.lnk"}, {"onedrive": ""}, {"sha256": "abc"}, {"sha256": None},
])
def test_runs_nothing_but_the_benji_installer(onedrive, tmp_path, bad):
    pc = Laptop()
    with pytest.raises(link.Refused):
        link.update_app(request(**bad), ops=pc.ops(), updates=str(tmp_path / "u"))
    assert pc.did == []


def test_only_on_windows_for_real(monkeypatch):
    monkeypatch.setattr(link, "WINDOWS", False)
    reply = link.handle("h", request())
    assert reply == {"id": "u1", "ok": False, "error": "the Benji app is only updated this way on Windows"}


def test_handle_sends_the_report_and_it_runs_in_a_thread(onedrive, monkeypatch):
    monkeypatch.setattr(link, "update_app", lambda r: {"installed": "C:\\B", "started": True})
    assert link.handle("h", request()) == {"id": "u1", "ok": True,
                                           "update": {"installed": "C:\\B", "started": True}}
    assert "app_update" in link.SLOW


def test_the_installer_command_line(monkeypatch):
    ran = []

    class Done:
        returncode, stdout = 0, b""
    monkeypatch.setattr(link, "WINDOWS", True)
    monkeypatch.setattr(link, "_hidden", lambda: {})
    monkeypatch.setattr(link.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or Done())
    link.run_installer(r"C:\Users\Some User\AppData\Local\Benji\app-update\Benji-setup.exe",
                       r"C:\Users\Some User\AppData\Local\Programs\Benji")
    link.run_installer(r"C:\x\Benji-setup.exe")
    # NSIS: /D= last and unquoted, spaces and all
    assert ran == [r'"C:\Users\Some User\AppData\Local\Benji\app-update\Benji-setup.exe" /S '
                   r"/D=C:\Users\Some User\AppData\Local\Programs\Benji",
                   r'"C:\x\Benji-setup.exe" /S']
