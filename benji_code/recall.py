"""Pulling up an earlier conversation when asked ("pull up the one where we fixed the alarm"),
from this computer or another, and copying this computer's conversations to hyde.

The window's Claude finds one with find_conversations and opens it with open_conversation; the
window switches to it when the turn ends. Conversations live in archive.py's store on hyde, so
a window elsewhere asks hyde over ssh (BENJI_HYDE), and one from another computer is copied
into this computer's ~/.claude/projects first (into the folder it ran in, if that's here too,
else this window's), since Claude Code resumes only its own files.
"""

import asyncio
import json
import os
import shutil
from pathlib import Path

from . import archive, names, sessions
# benji_settings.BENJI, without importing its screens: the hub (~/benji/benji/hub/chat_window.py)
# imports this module and has no Textual.
BENJI = Path.home() / "benji"

LOADED = {"anthropic/alwaysLoad": True}  # not deferred behind ToolSearch

TOOLS = [
    {"name": "find_conversations", "_meta": LOADED,
     "description": "Find the owner's earlier Claude Code conversations (this window's and other ones, on hyde "
                    "and their other computers), newest first or best matches for a search. Use it when they ask "
                    "to pull up, open, go back to or look at an earlier conversation. Each line: id · title · "
                    "when · computer · folder.",
     "inputSchema": {"type": "object", "properties": {
         "search": {"type": "string", "description": "Words it's about (empty for the latest ones)"},
         "days": {"type": "number", "description": "Only ones from the last this many days (0 for any)"}}}},
    {"name": "open_conversation", "_meta": LOADED,
     "description": "Switch this window to an earlier conversation (an id from find_conversations, or its first "
                    "8 characters), when the owner asks to pull one up. It opens when this turn ends: end your "
                    "turn at once with one short line saying which one you're opening. If several match what "
                    "they asked for and it isn't clear which, ask first.",
     "inputSchema": {"type": "object", "required": ["id"], "properties": {
         "id": {"type": "string", "description": "The conversation's id"}}}},
]
NAMES = {t["name"] for t in TOOLS}


def hyde():
    """The ssh host to reach hyde on, or None on hyde itself (Benji, ~/benji, is here)."""
    return None if BENJI.exists() else names.env("HYDE") or None


def find(search, days, limit=12):
    """(conversations, a note about where they're from or None)."""
    host = hyde()
    if host is None:
        return archive.find(search, days, limit), None
    try:
        args = ["find", search or "", "--limit", str(limit)] + (["--days", str(days)] if days else [])
        found = archive.remote(host, *args)
        return [archive.from_json(item) for item in json.loads(found)], None
    except (RuntimeError, ValueError, KeyError, TypeError) as e:
        return archive.find(search, days, limit), f"Couldn't reach hyde ({e}); these are this computer's only."


def prepare(session_id, cwd):
    """Make the conversation resumable here: (its id, its title). One from another computer is
    copied here first. Raises LookupError, RuntimeError (ssh)."""
    host = hyde()
    here = archive.computer()
    try:
        local = archive.locate(session_id)
    except LookupError:
        if host is None:
            raise
        local = None
    if host is None:
        if local.computer == here:
            return local.id, local.title
        _put(local.id, local.cwd, cwd, src=local.path)
        return local.id, local.title
    try:
        info = json.loads(archive.remote(host, "info", local.id if local else session_id))
    except ValueError:
        info = {}
    if "error" in info or not info:
        if local is None:
            raise LookupError(info.get("error") or f"No conversation {session_id}")
        return local.id, local.title
    theirs = archive.from_json(info)
    if local is not None and (theirs.computer == here or local.modified >= theirs.modified):
        return local.id, local.title
    data = archive.remote(host, "cat", theirs.id, timeout=120)
    _put(theirs.id, theirs.cwd, cwd, data=data)
    return theirs.id, theirs.title


def _put(session_id, ran_in, cwd, src=None, data=None):
    """Copy a conversation into this computer's projects: next to an older copy of it, else in
    the folder it ran in if that's here, else this window's. A copy here that's longer (it went
    on here) is kept."""
    path = sessions.find_session(cwd, session_id)
    if path is None:
        folder = sessions.project_dir(ran_in if ran_in and os.path.isdir(ran_in) else cwd)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, session_id + ".jsonl")
    size = len(data) if data is not None else os.path.getsize(src)
    if os.path.exists(path) and os.path.getsize(path) > size:
        return path
    if data is not None:
        with open(path + ".tmp", "wb") as f:
            f.write(data)
        os.replace(path + ".tmp", path)
    else:
        shutil.copyfile(src, path)
    archive.forget(path)  # it's not what hyde was sent last: send it whole next time
    return path


async def call(app, name, args):
    """(text, is_error) for a window tool call."""
    if name == "find_conversations":
        try:
            days = float(args.get("days") or 0)
        except (TypeError, ValueError):
            days = 0
        found, note = await asyncio.to_thread(find, str(args.get("search") or ""), days)
        lines = [c.line() for c in found if c.id != app.session_id]
        text = "\n".join(lines) if lines else "No conversations found."
        return (text + "\n\n" + note if note else text), False
    session_id = str(args.get("id") or "").strip()
    if app.session_id and session_id and app.session_id.startswith(session_id):
        return "That's this conversation.", True
    try:
        found, title = await asyncio.to_thread(prepare, session_id, app.cwd)
    except (LookupError, RuntimeError, OSError) as e:
        return str(e.args[0] if e.args else e), True
    app.pull_up = found
    return (f"\"{title}\" opens when this turn ends. End your turn now with one short line to the owner."), False


async def note_turn(session_id):
    """On hyde, log the turn just finished for Benji's other channels (archive.note_turn);
    elsewhere it's noted when its copy reaches hyde."""
    if hyde() is not None or not session_id:
        return
    path = archive.session_path(session_id)
    if path:
        await asyncio.to_thread(archive.note_turn, path)


async def push():
    """Copy this computer's conversations to hyde (nothing on hyde itself): how many went."""
    host = hyde()
    if host is None:
        return 0
    return await asyncio.to_thread(archive.push, host)
