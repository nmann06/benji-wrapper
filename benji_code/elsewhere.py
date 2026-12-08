"""What the owner said to Benji elsewhere (by voice, in Discord, by text or email), sent along with
the window's next prompt, so the window knows it as Benji's other channels know the window's
turns (archive.note_turn). On hyde only, where Benji keeps its log; a window elsewhere can still
ask Benji's search_history tool through MCP.
"""

import json
import os
import re
import time
from datetime import datetime

EXCHANGES = os.path.expanduser("~/benji/data/exchanges.jsonl")
SHOWN = 6  # newest exchanges given with one prompt
FIRST_HOURS = 3  # a window's first prompt gets those from this far back
TAIL = 60000  # bytes of the log read
# Benji's channels, but "claude": that's a Claude session (often this window) asking Benji.
CHANNELS = {"voice": "by voice", "discord": "in Discord", "terminal": "in the terminal",
            "text": "by text message", "email": "by email"}
TAG = re.compile(r"\s*<benji-elsewhere>.*?</benji-elsewhere>\s*", re.S)


def _when(record):
    try:
        return datetime.fromisoformat(record["time"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return 0.0


def recent(since, path=EXCHANGES):
    """[(epoch, channel, heard, reply)] said to Benji after since, oldest first."""
    try:
        with open(path, "rb") as f:
            size = os.path.getsize(path)
            f.seek(max(0, size - TAIL))
            lines = f.read().decode("utf-8", errors="replace").splitlines()[size > TAIL:]
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        at = _when(r)
        if (at > since and r.get("channel") in CHANNELS and r.get("heard") and r.get("reply")
                and r.get("reply") != "IGNORE"):
            found.append((at, r["channel"], r["heard"], r["reply"]))
    return found[-SHOWN:]


class Tracker:
    """Per window: what it has already been told."""

    def __init__(self, path=EXCHANGES):
        self.path = path
        self.seen = time.time() - FIRST_HOURS * 3600

    def note(self):
        """The <benji-elsewhere> block for the next prompt, or "" if nothing new."""
        if not os.path.exists(self.path):
            return ""
        new = recent(self.seen, self.path)
        if not new:
            return ""
        self.seen = new[-1][0]
        lines = "\n".join(f"- {time.strftime('%a %H:%M', time.localtime(at))}, {CHANNELS[ch]}: "
                          f"the owner: {heard[:300]!r}; Benji: {reply[:400]!r}"
                          for at, ch, heard, reply in new)
        return ("<benji-elsewhere>Meanwhile the owner said this to Benji on its other channels "
                "(oldest first; for context only, not a request here):\n"
                f"{lines}</benji-elsewhere>")


def without(text):
    """A prompt without the note."""
    return TAG.sub("\n\n", text).strip() if "<benji-elsewhere>" in text else text
