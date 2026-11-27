"""Hooks for private/, a gitignored package of extras next to jarvis_code that aren't part of
this repository (its own README.md says what's in it). Each hook calls the function of the same
name in private/__init__.py, if there is one. Without private/, or without that function, a hook
does nothing, so the window runs as published.

The extras can add slash commands and tools on the window's own MCP server (mcp__window__*).
A hook that fails is logged and skipped, so a broken extra never stops the window.
"""

import logging

log = logging.getLogger(__name__)

try:
    import private
except ModuleNotFoundError as e:
    if e.name != "private":
        raise
    private = None


def _hook(name):
    return getattr(private, name, None)


def commands():
    """The extras' slash commands: {name: what it does}, for the / menu."""
    hook = _hook("commands")
    try:
        return dict(hook()) if hook else {}
    except Exception:
        log.exception("private commands() failed")
        return {}


async def run_command(app, name, args):
    """Run an extra's slash command; False if it isn't one."""
    hook = _hook("run_command")
    if hook is None or name not in commands():
        return False
    try:
        await hook(app, name, args)
    except Exception as e:
        log.exception("private run_command(%s) failed", name)
        await app.note(f"/{name} failed: {e}")
    return True


def keeps_history(text):
    """Whether a prompt goes in the prompt history: an extra's command can keep its lines out."""
    hook = _hook("keeps_history")
    try:
        return bool(hook(text)) if hook else True
    except Exception:
        log.exception("private keeps_history() failed")
        return False


def window_tools(app):
    """The extras' tools for the window's MCP server, as tools/list gives them."""
    hook = _hook("window_tools")
    try:
        return list(hook(app)) if hook else []
    except Exception:
        log.exception("private window_tools() failed")
        return []


async def call_tool(app, name, arguments):
    """Call an extra's tool: (text, is_error), or None if it isn't one."""
    hook = _hook("call_tool")
    if hook is None or name not in {t["name"] for t in window_tools(app)}:
        return None
    try:
        return await hook(app, name, arguments)
    except Exception as e:
        log.exception("private call_tool(%s) failed", name)
        return f"{name} failed: {e}", True
