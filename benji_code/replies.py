"""Terminal replies that leak into the window as keys, taken out before Textual reads them.

Over ssh the window runs in tmux, and tmux asks the terminal about itself as it attaches: its
version (DCS, ESC P >| ... ESC \\) and its colours (OSC 10 and 11, ESC ] 11;rgb:... ESC \\). The
replies normally go to tmux. But when ssh delivers a reply's last byte, the "\\", more than
tmux's escape-time after the rest, tmux takes what it has for keys and passes it on: the window
got ESC ]11;rgb:0c0c/0c0c/0c0c, a lone ESC and then "\\", and the "\\" ended up in the prompt.
No escape-time is long enough for every ssh hiccup, so the window drops them itself.

Nobody types these: ESC ] 11;rgb: or ESC P >| arrive in one read only from a terminal.
"""
import re
import time

START = re.compile(r"\x1b(?:\]1[0-9];rgb:|P>\|)")  # a colour reply or a version reply begins
WAIT = 1.0  # seconds the rest of a reply may lag behind its start


class Filter:
    """Called with each piece of input as read; returns it without leaked replies, including
    the rest of one that arrives in later pieces."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.state = None  # "body": inside a reply, up to its ESC; "end": after that ESC, before "\"
        self.since = 0.0

    def __call__(self, data):
        if self.state and self.clock() - self.since > WAIT:
            self.state = None  # what came after the start wasn't its rest after all
        kept, i = [], 0
        while i < len(data):
            if self.state == "body":
                end = min((j for j in (data.find("\x1b", i), data.find("\x07", i)) if j >= 0), default=-1)
                if end < 0:
                    break
                self.state = "end" if data[end] == "\x1b" else None
                i = end + 1
            elif self.state == "end":
                if data[i] == "\\":
                    i += 1
                self.state = None
            else:
                found = START.search(data, i)
                if not found:
                    kept.append(data[i:])
                    break
                kept.append(data[i:found.start()])
                i = found.end()
                self.state, self.since = "body", self.clock()
        return "".join(kept)


def install():
    """Have Textual's input on Linux and macOS go through a Filter (before the app runs)."""
    from textual.drivers import linux_driver  # imports termios, which Windows hasn't got

    class Parser(linux_driver.XTermParser):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.leaked = Filter()

        def feed(self, data):
            if not data:
                return super().feed(data)  # the end of input
            kept = self.leaked(data)
            return super().feed(kept) if kept else ()  # "" would be taken for the end

    linux_driver.XTermParser = Parser
