"""The window's names after Jarvis became Benji: what it writes uses the new name, and what it
reads still takes the old one, until the old names are dropped.

Environment variables: BENJI_X first, then JARVIS_X. Files: the new path, or the old one when
only it is there or it was written more recently (a window still running the old code writes
the old name).
"""

import os


def env(name, default=None, environ=None):
    """$BENJI_<name>, else $JARVIS_<name>, else default."""
    environ = os.environ if environ is None else environ
    for prefix in ("BENJI_", "JARVIS_"):
        value = environ.get(prefix + name)
        if value is not None:
            return value
    return default


def newest(new, old):
    """The path to read: `new`, unless `old` is there and newer (or `new` isn't there)."""
    try:
        old_time = os.path.getmtime(old)
    except OSError:
        return new
    try:
        return new if os.path.getmtime(new) >= old_time else old
    except OSError:
        return old
