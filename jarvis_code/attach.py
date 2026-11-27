"""Images and files put into the prompt: a screenshot from the clipboard (ctrl+v, or alt+v
where the terminal keeps ctrl+v for itself), or files dragged in or pasted as paths.

An image goes to Claude Code as an image block, shown in the prompt as [Image #n] the way
Claude Code shows one; any other file becomes an @-mention, which Claude Code reads in itself.
"""

import asyncio
import base64
import os
import re
import shlex
import shutil
import sys
import tempfile
import uuid
from urllib.parse import unquote, urlparse

from .engine import DETACHED, reap

# The API takes up to 5 MB of base64 per image. One bigger than that goes as a file to read
# instead, which Claude Code scales down itself.
MAX_IMAGE_BYTES = 5 * 1024 * 1024 * 3 // 4
MAX_PATHS = 20
IMAGE_REF = re.compile(r"\[Image #(\d+)\]")
PASTE_DIR = os.path.join(tempfile.gettempdir(), "jarvis-paste")


def image_type(data):
    """The media type of image bytes the API takes (PNG, JPEG, GIF, WebP), or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def image_block(data):
    """An image content block for the bytes, or None if they aren't an image the API takes or
    are too big to send as one."""
    media_type = image_type(data)
    if media_type is None or len(data) > MAX_IMAGE_BYTES:
        return None
    return {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                        "data": base64.b64encode(data).decode()}}


def read_image(path):
    """An image block for the file at path, or None if it isn't one (or is too big)."""
    try:
        with open(path, "rb") as f:
            if image_type(f.read(12)) is None:
                return None
            f.seek(0)
            return image_block(f.read(MAX_IMAGE_BYTES + 1))
    except OSError:
        return None


def save_paste(data, suffix=".png"):
    """Bytes from the clipboard kept as a file, for an image too big to send as a block."""
    os.makedirs(PASTE_DIR, exist_ok=True)
    path = os.path.join(PASTE_DIR, f"paste-{uuid.uuid4().hex[:8]}{suffix}")
    with open(path, "wb") as f:
        f.write(data)
    return path


def mention(path, cwd):
    """An @-mention of path: relative when it's inside cwd, quoted when it has spaces."""
    path = os.path.abspath(path)
    try:
        rel = os.path.relpath(path, cwd)
    except ValueError:  # another drive, on Windows
        rel = path
    if not rel.startswith(".."):
        path = rel
    return f'@"{path}"' if re.search(r"\s", path) else f"@{path}"


def pasted_paths(text):
    """The files a paste names, if it's nothing but paths to existing files: what a terminal
    pastes for files dragged into it ('quoted' or with \\ before spaces, or "quoted" on
    Windows), or file:// URIs. None for anything else, which is pasted as text."""
    text = text.strip()
    if not text or len(text) > 8192:
        return None
    whole = _local_path(text)
    if whole and os.path.isfile(whole):  # one path, spaces and all, as some terminals paste it
        return [whole]
    if os.name == "nt":
        words = [a or b for a, b in re.findall(r'"([^"]+)"|(\S+)', text)]
    else:
        try:
            words = shlex.split(text)
        except ValueError:
            return None
    paths = [_local_path(word) for word in words]
    if not paths or len(paths) > MAX_PATHS or not all(p and os.path.isfile(p) for p in paths):
        return None
    return paths


def _local_path(word):
    """word as an absolute local path, or None if it doesn't look like one (a bare name could
    be any word, so only absolute paths, ~ and file:// count)."""
    if word.startswith("file://"):
        word = unquote(urlparse(word).path)
        if os.name == "nt" and re.match(r"/[A-Za-z]:", word):
            word = word[1:]
    word = os.path.expanduser(word)
    return word if os.path.isabs(word) else None


def with_images(text, images):
    """The message content for a prompt: the text alone, or the images its [Image #n] refer to
    followed by the text."""
    blocks, seen = [], set()
    for match in IMAGE_REF.finditer(text):
        n = int(match.group(1))
        if n in images and n not in seen:
            seen.add(n)
            blocks.append(images[n])
    return blocks + [{"type": "text", "text": text}] if blocks else text


# The clipboard -------------------------------------------------------------------------------

async def run(argv, timeout=5):
    """argv's stdout, or None if it can't be run or fails."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, **DETACHED)
    except OSError:
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        return None
    finally:
        if proc.returncode is None:
            await reap(proc)
    return out if proc.returncode == 0 else None


def uri_list(text):
    """Paths from a text/uri-list (files copied in a file manager)."""
    paths = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("file://"):
            path = _local_path(line)
            if path and os.path.exists(path):
                paths.append(path)
    return paths


async def read_clipboard():
    """What's on the system clipboard: ("image", bytes), ("files", [paths]), ("text", str), or
    (None, why not)."""
    if sys.platform == "win32":
        return await _windows_clipboard()
    if sys.platform == "darwin":
        return await _mac_clipboard()
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        targets = lambda: ["wl-paste", "--list-types"]
        get = lambda kind: ["wl-paste", "--no-newline", "--type", kind]
    elif os.environ.get("DISPLAY") and shutil.which("xclip"):
        targets = lambda: ["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"]
        get = lambda kind: ["xclip", "-selection", "clipboard", "-t", kind, "-o"]
    elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return None, "Reading the clipboard needs xclip (or wl-paste on Wayland)"
    else:
        return None, "No clipboard here" + (" (over ssh)" if os.environ.get("SSH_CONNECTION") else "")
    out = await run(targets())
    if out is None:
        return None, "The clipboard is empty"
    kinds = out.decode(errors="replace").split()
    images = [k for k in kinds if k.startswith("image/")]
    if images:
        kind = "image/png" if "image/png" in images else images[0]
        data = await run(get(kind))
        if data:
            return "image", data
    if "text/uri-list" in kinds:
        data = await run(get("text/uri-list"))
        paths = uri_list(data.decode(errors="replace")) if data else []
        if paths:
            return "files", paths
    for kind in ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain", "STRING", "TEXT"):
        if kind in kinds:
            data = await run(get(kind))
            if data:
                return "text", data.decode(errors="replace")
    return None, "Nothing on the clipboard to paste"


WINDOWS_CLIPBOARD = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[Console]::OutputEncoding = [Text.Encoding]::UTF8
if ([Windows.Forms.Clipboard]::ContainsImage()) {
  $path = [IO.Path]::Combine([IO.Path]::GetTempPath(), "jarvis-clipboard-$PID.png")
  [Windows.Forms.Clipboard]::GetImage().Save($path, [Drawing.Imaging.ImageFormat]::Png)
  "image`n$path"
} elseif ([Windows.Forms.Clipboard]::ContainsFileDropList()) {
  "files"; [Windows.Forms.Clipboard]::GetFileDropList()
} elseif ([Windows.Forms.Clipboard]::ContainsText()) {
  "text"; [Windows.Forms.Clipboard]::GetText()
}
"""


async def _windows_clipboard():
    out = await run(["powershell.exe", "-NoProfile", "-STA", "-Command", WINDOWS_CLIPBOARD], timeout=10)
    if out is None:
        return None, "Couldn't read the clipboard"
    kind, _, rest = out.decode("utf-8", errors="replace").replace("\r\n", "\n").partition("\n")
    if kind == "image":
        path = rest.strip()
        try:
            with open(path, "rb") as f:
                return "image", f.read()
        except OSError:
            return None, "Couldn't read the clipboard's image"
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    if kind == "files":
        return "files", [line for line in rest.splitlines() if line.strip()]
    if kind == "text":
        return "text", rest[:-1] if rest.endswith("\n") else rest
    return None, "Nothing on the clipboard to paste"


async def _mac_clipboard():
    path = os.path.join(tempfile.gettempdir(), f"jarvis-clipboard-{os.getpid()}.png")
    script = ['-e', 'set png to (the clipboard as «class PNGf»)',
              '-e', f'set f to open for access POSIX file "{path}" with write permission',
              '-e', 'write png to f', '-e', 'close access f']
    if await run(["osascript", *script]) is not None:
        try:
            with open(path, "rb") as f:
                return "image", f.read()
        except OSError:
            pass
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    text = await run(["pbpaste"])
    if text:
        return "text", text.decode(errors="replace")
    return None, "Nothing on the clipboard to paste"
