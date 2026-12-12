"""The laptop's end of Benji's laptop link (benji_code/laptop_link.py): what it will and won't open."""
import os

import pytest

from benji_code import laptop_link as link


@pytest.fixture
def opened(monkeypatch):
    found = []
    monkeypatch.setattr(link, "_start", found.append)
    monkeypatch.setattr(link.webbrowser, "open", lambda url: found.append(url) or True)
    return found


def test_web_links_only(opened):
    assert link.handle("h", {"id": "1", "kind": "url", "url": "https://onq.queensu.ca/x"}) == {"id": "1", "ok": True}
    for url in ("file:///C:/Windows/system32/calc.exe", "javascript:alert(1)", "ms-settings:", "", None):
        reply = link.handle("h", {"id": "2", "kind": "url", "url": url})
        assert reply["ok"] is False and "http" in reply["error"]
    assert opened == ["https://onq.queensu.ca/x"]


def test_programs_and_scripts_are_never_opened(opened, monkeypatch):
    monkeypatch.setattr(link, "fetch", lambda *a: pytest.fail("not even copied"))
    for name in ("setup.exe", "run.BAT", "x.ps1", "a.lnk", "macro.docm", "y.js"):
        reply = link.handle("h", {"id": "3", "kind": "file", "path": f"/home/nate/{name}", "name": name})
        assert reply["ok"] is False and "aren't opened" in reply["error"], name
    assert opened == []


def test_onedrive_copy_first(opened, tmp_path, monkeypatch):
    top = tmp_path / "OneDrive"
    (top / "353" / "PCB LAB").mkdir(parents=True)
    report = top / "353" / "PCB LAB" / "Report.docx"
    report.write_bytes(b"doc")
    monkeypatch.setenv("OneDrive", str(top))
    monkeypatch.setattr(link, "fetch", lambda *a: pytest.fail("the laptop has its own copy"))
    reply = link.handle("h", {"id": "4", "kind": "file", "path": "/home/nate/OneDrive/353/PCB LAB/Report.docx",
                              "onedrive": "353/PCB LAB/Report.docx", "name": "Report.docx"})
    assert reply["ok"] and opened == [str(report)]


def test_never_outside_onedrive(tmp_path, monkeypatch):
    top = tmp_path / "OneDrive"
    top.mkdir()
    (tmp_path / "secret.txt").write_text("x")
    monkeypatch.setenv("OneDrive", str(top))
    assert link.in_onedrive("../secret.txt") is None
    assert link.in_onedrive("/../secret.txt") is None
    assert link.in_onedrive("") is None


def test_not_in_onedrive_is_copied_over(opened, tmp_path, monkeypatch):
    monkeypatch.setattr(link, "OPENED", str(tmp_path / "opened"))
    fake_ssh = tmp_path / "ssh"
    fake_ssh.write_text("#!/bin/sh\nprintf 'pdf bytes'\n")
    fake_ssh.chmod(0o755)
    request = {"id": "5", "kind": "file", "path": "/home/nate/local-tasks/x/Lab 6: notes.pdf", "name": "Lab 6: notes.pdf"}
    assert link.handle("h", request, ssh=str(fake_ssh))["ok"]
    assert link.handle("h", request, ssh=str(fake_ssh))["ok"]  # the first may be open (locked): a second copy
    first, second = opened
    assert os.path.basename(first) == "Lab 6_ notes.pdf"
    assert os.path.basename(second) == "Lab 6_ notes (2).pdf"
    assert open(first, "rb").read() == b"pdf bytes"


def test_terminal_is_ssh_to_hyde(monkeypatch):
    monkeypatch.setattr(link.shutil, "which", lambda name: "/usr/bin/xterm" if name == "xterm" else None)
    argv = link.terminal_argv("nate@hyde", "tmux -L benji attach-session -t =benji-9", "Local task: x")
    assert argv[:3] == ["xterm", "-T", "Local task: x"]
    assert argv[-3:] == ["ConnectTimeout=10", "nate@hyde", "tmux -L benji attach-session -t =benji-9"]
    reply = link.handle("nate@hyde", {"id": "6", "kind": "terminal", "command": "a\nb"})
    assert reply["ok"] is False


def test_unknown_kinds(opened):
    assert link.handle("h", {"id": "7", "kind": "run", "command": "calc"})["ok"] is False


def test_only_one_runs():
    held = link.single()
    if held is None:
        pytest.skip("a laptop link is running on this machine")
    try:
        assert link.single() is None
    finally:
        held.close()


APPS = [("Spotify", "Spotify.exe"), ("Uninstall Spotify", "unins.exe"), ("Calculator", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
        ("Google Chrome", "Chrome"), ("Word", "Microsoft.Office.WINWORD.EXE.15"), ("WordPad", "wordpad"),
        ("LTspice", "LTspice"), ("LTspice Help", "LTspiceHelp")]


def test_apps_by_start_menu_name():
    assert link.find_app("spotify", APPS) == ("Spotify", "Spotify.exe")
    assert link.find_app("Calc", APPS)[0] == "Calculator"
    assert link.find_app("chrome", APPS)[0] == "Google Chrome"
    assert link.find_app("word", APPS)[0] == "Word"          # exact beats WordPad
    assert link.find_app("ltspice", APPS)[0] == "LTspice"
    with pytest.raises(link.Refused, match="several"):
        link.find_app("l", APPS)
    with pytest.raises(link.Refused, match="no app"):
        link.find_app("cmd.exe /c del", APPS)
    with pytest.raises(link.Refused, match="no app"):
        link.find_app("uninstall", APPS)                     # never an uninstaller


def test_app_request_starts_only_the_menu_entry(monkeypatch):
    started = []
    monkeypatch.setattr(link, "start_apps", lambda: APPS)
    monkeypatch.setattr(link.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(link.subprocess, "Popen", lambda argv, **kw: started.append(argv))
    assert link.handle("h", {"id": "8", "kind": "app", "name": "spotify"}) == {"id": "8", "ok": True}
    reply = link.handle("h", {"id": "9", "kind": "app", "name": "notepad.exe"})
    assert reply["ok"] is False and "no app" in reply["error"]
    assert started == [["gtk-launch", "Spotify.exe"]]


def test_vnc_tunnels_then_starts_tigervnc(monkeypatch):
    started, up = [], []
    monkeypatch.setattr(link, "find_vncviewer", lambda: "/opt/vncviewer")
    monkeypatch.setattr(link, "_listening", lambda port, timeout=0.5: bool(up))
    def popen(argv, **kw):
        started.append(argv)
        up.append(1)  # the tunnel is listening once ssh has started
    monkeypatch.setattr(link.subprocess, "Popen", popen)
    assert link.handle("nate@hyde", {"id": "10", "kind": "vnc", "host": "evil:1"}) == {"id": "10", "ok": True}
    ssh, viewer = started
    assert ssh[0] == "ssh" and "127.0.0.1:59011:127.0.0.1:5901" in ssh and "nate@hyde" in ssh
    assert viewer == ["/opt/vncviewer", "-RemoteResize=0", "127.0.0.1::59011"]
    # a second time reuses the tunnel that's still up
    started.clear()
    assert link.handle("nate@hyde", {"id": "11", "kind": "vnc"})["ok"] is True
    assert started == [["/opt/vncviewer", "-RemoteResize=0", "127.0.0.1::59011"]]


def test_vnc_without_tigervnc(monkeypatch):
    monkeypatch.setattr(link, "find_vncviewer", lambda: None)
    reply = link.handle("h", {"id": "12", "kind": "vnc"})
    assert reply["ok"] is False and "TigerVNC" in reply["error"]


def test_battery_is_read_not_opened(monkeypatch):
    monkeypatch.setattr(link, "battery", lambda: {"percent": 55, "plugged": True, "secs_left": None})
    assert link.handle("hyde", {"id": "b1", "kind": "battery"}) == {
        "id": "b1", "ok": True, "battery": {"percent": 55, "plugged": True, "secs_left": None}}


def test_no_battery(monkeypatch):
    def none():
        raise link.Refused("this laptop reports no battery")
    monkeypatch.setattr(link, "battery", none)
    assert link.handle("hyde", {"id": "b2", "kind": "battery"}) == {
        "id": "b2", "ok": False, "error": "this laptop reports no battery"}
