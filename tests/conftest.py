import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(autouse=True)
def no_system_clipboard(monkeypatch):
    """Copies stay in the app (app.clipboard), off the desktop's clipboard."""
    from benji_code import app
    monkeypatch.setattr(app, "system_copy", lambda text: False)


@pytest.fixture(autouse=True)
def private_presence(monkeypatch, tmp_path):
    """Test windows report what they're doing in a folder of their own, not the real one that
    hyde's nightly restart reads."""
    from benji_code import presence
    monkeypatch.setattr(presence, "DIR", str(tmp_path / "benji-windows"))
    monkeypatch.setattr(presence, "INBOX", str(tmp_path / "benji-windows" / "inbox"))


@pytest.fixture(autouse=True)
def no_old_state(monkeypatch, tmp_path):
    """The window still reads its state under the names from before the rename to Benji; tests
    never see the real ones."""
    from benji_code import app, sessions
    monkeypatch.setattr(app, "OLD_SETTINGS", str(tmp_path / "old" / "jarvis-window.json"))
    monkeypatch.setattr(sessions, "OLD_MANAGERS", str(tmp_path / "old" / "jarvis-manager"))
    monkeypatch.setattr(sessions, "OLD_FINISHED", str(tmp_path / "old" / "jarvis-finished.json"))


@pytest.fixture(autouse=True)
def private_archive(monkeypatch, tmp_path):
    """Conversations searched and pulled up are the test's own, and none are copied to hyde."""
    from benji_code import archive, recall
    monkeypatch.setattr(archive, "PROJECTS", str(tmp_path / "projects"))
    monkeypatch.setattr(archive, "SYNCED", str(tmp_path / "benji-synced"))
    monkeypatch.setattr(archive, "SENT", str(tmp_path / "benji-synced.json"))
    monkeypatch.setattr(recall, "hyde", lambda: None)


@pytest.fixture(autouse=True)
def private_elsewhere(monkeypatch, tmp_path):
    """What was said to Benji by voice or Discord comes from the test's own (empty) log, not
    hyde's real one, so prompts sent in tests carry no <benji-elsewhere> note."""
    from benji_code import elsewhere
    monkeypatch.setattr(elsewhere, "EXCHANGES", str(tmp_path / "exchanges.jsonl"))
    monkeypatch.setattr(elsewhere.Tracker.__init__, "__defaults__", (str(tmp_path / "exchanges.jsonl"),))
