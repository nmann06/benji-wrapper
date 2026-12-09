"""Give memory freed by Python back to the system.

glibc keeps freed heap for reuse, so a window that has opened a few long conversations stays at
the size of the biggest moment. malloc_trim returns it: after 18 switches, 138 MB came down to
112 MB, in about 3 ms. Elsewhere (Windows, macOS) there's nothing to do."""

import ctypes
import logging

log = logging.getLogger(__name__)

TRIM_EVERY = 600  # seconds between the app's trims

try:
    _libc = ctypes.CDLL("libc.so.6")
except OSError:
    _libc = None


def trim():
    """Hand the free heap back to the system. Never raises."""
    if _libc is None:
        return
    try:
        _libc.malloc_trim(0)
    except (AttributeError, OSError) as e:
        log.debug("malloc_trim: %s", e)
