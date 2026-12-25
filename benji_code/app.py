"""The Benji window: Claude Code's screen, rebuilt in blue, with Claude Code itself answering.

Everything Claude Code does as an engine (tools, MCP servers, skills, hooks, auto mode, saved
sessions, compaction) comes from the real `claude`, running headless (engine.py). This draws
what it does the way Claude Code would, and answers what it asks: permission to use a tool,
AskUserQuestion, approval of a plan.
"""

import asyncio
import difflib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import unquote, urlparse

from rich.console import Group
from rich.text import Text
from textual import events
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.theme import Theme
from textual.widgets import Markdown, Static

from . import (__version__, attach, budget, colour, config_items, detach, elsewhere, extras, files, memtrim, names, persona, presence, recall, runs, sessions, spoken, stats, stopat, stopat_sync, theme, usageplan,
               tools, watchdog)
from .engine import DETACHED, Engine, EngineError, claude_command, claude_path, clean_environment, reap, usage_limit
from .benji_settings import BenjiSettingsPage, BenjiSettingsPanel
from .manager import (AUTO_MANAGER_CONTINUE, AUTO_MANAGER_PROMPT, AUTO_SERVER, AUTO_TOOLS, CARRY_ON_PROMPT, KEEP_GOING_PROMPT,
                      KEEP_GOING_TRIES, MANAGER_PROMPT, SERVER, THREAD_LIMIT, Manager,
                      ManagerPane, update_notice)
from .panels import McpPanel, Panel, SettingsPanel, strftime
from .widgets import (AssistantEntry, Banner, Dialog, DoneEntry, Entry, Footer, NoticeEntry,
                      Picker, PromptBar, PromptInput, QueuedPanel, SearchBar, SideAnswer, Spinner,
                      SessionsPage, CoverPage, SuggestionMenu, TaskPanel, ThinkingEntry, ToolEntry, Transcript, UserEntry, notice,
                      quote_reply, repoint, shortcuts)

CHORD_TIME = 2       # seconds after ctrl+x in which s sends now
HISTORY_LIMIT = 300  # saved records redrawn on resume; older ones are left out
USAGE_REFRESH = 60   # seconds between asking for the plan's usage, so it keeps up with other windows
USAGE_NEAR = 10      # percentage points below a /stop-at threshold where the usage is asked for more often,
USAGE_NEAR_REFRESH = 15  # every this many seconds while anything's working, so the stop comes on time
USAGE_STALE = 90  # seconds with no reading before an estimate may stop it (get_usage's copy can be 60 old)
USAGE_TIMEOUT = 20
AGENT_TASKS = ("local_agent", "local_workflow", "remote_agent")  # background tasks that use the plan
SETTINGS = os.path.expanduser("~/.claude/benji-window.json")  # the window's own settings (/keepitgoin)
OLD_SETTINGS = os.path.expanduser("~/.claude/jarvis-window.json")  # read, from before the rename to Benji
# /mute's flags, one per window: the Claude Code hook (benji deploy/claude-hook.py) checks for
# its window's before saying "I'm finished".
MUTED = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "benji-claude", "muted")

MAX_THREAD_LIMIT = 50  # /manager-thread-limit at most: each thread is a Claude Code of its own

# --unattended (a job started with nobody watching, such as Benji's local tasks): Claude's
# questions are answered with this, and a permission prompt nobody answers in UNATTENDED_WAIT
# seconds is refused, so the job never stalls. Typing in the window ends it: you've taken over.
UNATTENDED_ANSWER = ("Nobody is watching this session to answer questions. Don't ask: go with "
                     "your best judgement, carry on, and list the assumptions you made at the end.")
UNATTENDED_REFUSAL = ("Nobody was here to approve this in time (an unattended session). Find a way "
                      "that doesn't need it, or skip it and say so at the end.")
UNATTENDED_WAIT = 120
# --close-when-done (also Benji's local tasks): once the job is finished, with nothing left
# working (no turn, background task, dialog or half-typed prompt), the window closes by itself
# after CLOSE_GRACE seconds, or CLOSE_IDLE once you've taken over, so a finished job doesn't
# keep a Claude Code running. `benji -r <id>` reopens the conversation.
CLOSE_GRACE = 60
TICK = 0.08       # seconds between ticks while anything is going on
IDLE_TICK = 0.5   # and while nothing is
LIVELY = 3.0      # seconds after a key, click or resize (or a turn starting) it keeps ticking fast
WARM_SESSIONS_AFTER = 3  # seconds after opening: read the saved conversations for the list
CLOSE_IDLE = 15 * 60

# Headless Claude Code doesn't title conversations, so the window asks for one (for the tab
# and /resume) in a separate, unsaved `claude -p` on Haiku, with no tools.
TITLE_PROMPT = """Write a title of 2 to 6 words for a conversation that starts with the message \
below. Reply with the title only.

<message>
{}
</message>"""
TITLE_ARGS = ["--model", "haiku", "--tools", "", "--strict-mcp-config"]

# /btw, as in Claude Code: a question about the conversation, answered in a fork of it that has
# no tools and isn't saved, so it never joins the conversation or holds up the turn in progress.
BTW_PROMPT = """The user has asked a side question with /btw while the main conversation carries \
on. Answer it directly and briefly from what is already in the conversation. You have no tools \
for this reply, and neither the question nor your answer will be kept in the conversation."""
BTW_TIMEOUT = 180

EFFORT_LEVELS = ["low", "medium", "high", "xhigh", "max"]
EFFORT_ABOUT = {"low": "Quick, straightforward", "medium": "Balanced", "high": "Thorough",
                "xhigh": "Very thorough", "max": "Deepest reasoning; slow and uses more of your plan"}

LOCAL_COMMANDS = {
    "help": "Show commands and shortcuts",
    "resume": "Resume an earlier conversation",
    "model": "Choose the model",
    "effort": "Choose the effort level",
    "default-usage": "Choose the effort new windows start with (/default-usage <level>, or off)",
    "usage": "Show session cost, plan usage, and what's using it",
    "status": "Show the version, account, model and MCP servers",
    "config": "Change Claude Code's settings (or /config key=value)",
    "stats": "Show your Claude Code activity and tokens over time",
    "mcp": "Manage MCP servers: status, tools, reconnect, disable",
    "copy": "Copy Benji's last reply to the clipboard",
    "export": "Save this conversation to a text file",
    "claude": "Open this conversation in regular Claude Code; exit it to come back",
    "btw": "Ask a quick side question without interrupting or adding to the conversation",
    "benji": "Benji's own settings (/benji settings): voice, Claude, alarms, do not disturb…",
    "manager": "Project manager mode: Benji hands the work to worker Benjis (/manager off to stop)",
    "manager-thread-limit": f"How many /manager threads work at once, at every level (default {THREAD_LIMIT})",
    "finished": "Mark this conversation as finished in the list of conversations (/finished off to undo)",
    "keepitgoin": "Carry on by itself when a usage limit resets (/keepitgoin on|off; no args toggles)",
    "budget": "Give a task a share of the 5-hour window; it all stops once that's used (/budget 20%, /budget off)",
    "stop-at": "Stop when the plan reaches a % (/stop-at 90, /stop-at week 100, /stop-at once 100: this window only)",
    "usage-plan": "Show the usage plan Benji follows across 5-hour windows (tell Benji to set one), or clear it (/usage-plan off)",
    "thinking-phrases": "The spinner's phrases while Benji works, or just \"Thinking\" (/thinking-phrases on|off)",
    "mute": "Benji stops saying when this window finishes (/mute again to unmute)",
    "colour": "Change the colour of the whole window (saved, for new windows too)",
    "rename": "Rename this conversation, and the terminal window's title with it",
    "computer": "Show which computer this window is running on",
    "tmux": "Over ssh: detach this window so it keeps running here; benji attach gets back to it",
    "fuck": "Stop Benji right now, like esc",
    "exit": "Exit Benji",
}
LOCAL_COMMANDS.update(extras.commands())  # private/'s, if it's there
ALIASES = {"quit": "exit", "q": "exit", "new": "clear", "reset": "clear", "continue": "resume",
           "cost": "usage", "cc": "claude", "color": "colour", "settings": "config", "default-effort": "default-usage",
           "jarvis": "benji"}
SETTINGS_TABS = {"usage": "usage", "status": "status", "config": "config", "stats": "stats"}
# Claude Code screens with no headless form; /claude opens them on the same conversation.
ONLY_IN_CLAUDE = {"login", "logout", "plugin", "plugins", "permissions", "allowed-tools", "hooks",
                  "memory", "theme", "terminal-setup", "ide", "vim", "statusline", "keybindings",
                  "privacy-settings", "bug", "feedback", "release-notes", "install-github-app",
                  "add-dir", "rewind", "checkpoint", "upgrade", "bashes", "tasks", "todos",
                  "sandbox", "migrate-installer", "remote-control"}

REJECTED = ("The user doesn't want to proceed with this tool use. The tool use was rejected (eg. if "
            "it was a file edit, the new_string was NOT written to the file). STOP what you are "
            "doing and wait for the user to tell you how to proceed.")

PERMISSION_TITLES = {"Bash": "Bash command", "Edit": "Edit file", "MultiEdit": "Edit file",
                     "Write": "Create file", "NotebookEdit": "Edit notebook", "Read": "Read file",
                     "WebFetch": "Fetch", "WebSearch": "Web search"}


@dataclass
class Options:
    cwd: str
    model: str | None = None
    effort: str | None = None
    permission_mode: str | None = None
    resume: str | None = None       # a session id, or "" to choose one
    continue_last: bool = False
    prompt: str | None = None
    persona: bool = True
    thinking_display: str = "summarized"
    engine_command: list | None = None  # tests swap in a fake Claude Code
    log_path: str | None = None
    colour: str | None = None       # this window's colour (/colour's saved one if None)
    system_prompt: str | None = None  # more instructions, after the persona's
    name: str | None = None         # the new conversation's name (/rename's kind of title)
    session_id: str | None = None   # the new conversation's id
    disallowed_tools: list = field(default_factory=list)
    unattended: bool = False        # nobody watching: see UNATTENDED_ANSWER
    close_when_done: bool = False   # close once the job is done: see CLOSE_GRACE
    extra: dict = field(default_factory=dict)


def pretty_model(model):
    """claude-opus-5-5 -> Opus 5.5, claude-fable-5-1[1m] -> Fable 5.1 (1M)."""
    if not model:
        return ""
    long_context = "[1m]" in model
    parts = model.replace("[1m]", "").removeprefix("claude-").split("-")
    family = parts[0].capitalize()
    numbers = [p for p in parts[1:] if p.isdigit() and len(p) < 3]
    label = f"{family} {'.'.join(numbers)}" if numbers else family
    return label + (" (1M)" if long_context else "")


def load_setting(key, default):
    try:
        with open(names.newest(SETTINGS, OLD_SETTINGS)) as f:
            return json.load(f).get(key, default)
    except (OSError, ValueError, AttributeError):
        return default


def thread_limit():
    """/manager-thread-limit's saved value, or the default."""
    value = load_setting("manager_thread_limit", None)
    return value if isinstance(value, int) and 1 <= value <= MAX_THREAD_LIMIT else THREAD_LIMIT


def save_setting(key, value):
    try:
        with open(names.newest(SETTINGS, OLD_SETTINGS)) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    saved[key] = value
    try:  # whole or not at all: a window reading half a file would save it back without the rest
        path = os.path.realpath(SETTINGS)
        with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(path), delete=False) as f:
            json.dump(saved, f, indent=2)
        os.replace(f.name, path)
    except OSError:
        pass


def git_branch(cwd):
    try:
        out = subprocess.run(["git", "branch", "--show-current"], cwd=cwd, capture_output=True,
                             text=True, timeout=2)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""



def tmux_syncs():
    """Whether this window is in a tmux that holds back a pane's redraws between DECSET 2026's
    start and end (3.4 on), so each frame reaches the screen whole. tmux doesn't answer
    Textual's question about it (DECRQM), so Textual never uses it by itself."""
    if not os.environ.get("TMUX"):
        return False
    try:
        out = subprocess.run(["tmux", "-V"], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    m = re.search(r"(\d+)\.(\d+)", out)
    return bool(m) and (int(m[1]), int(m[2])) >= (3, 4)


def erase_is_delete():
    """Whether the terminal's backspace sends DEL (^?), leaving ^H to ctrl+backspace: true of
    GNOME Terminal, Konsole, Windows Terminal and most others (stty erase says which)."""
    if os.name == "nt":
        return True
    import termios
    try:
        return termios.tcgetattr(sys.stdin.fileno())[6][termios.VERASE] in (b"\x7f", 127)
    except (AttributeError, OSError, ValueError, termios.error):
        return True


ERASE_IS_DELETE = erase_is_delete()


def is_modifier(key):
    """A modifier key pressed on its own. Terminals with the kitty keyboard protocol report
    these, so letting go of ctrl between the x and the s of ctrl+x s sends one."""
    return key.rsplit("_", 1)[-1] in ("shift", "control", "alt", "super", "meta", "hyper") \
        or key in ("caps_lock", "num_lock")


def is_word_backspace(event):
    """ctrl+backspace (or alt+backspace). Textual reads the ^H most terminals send for it as a
    plain backspace, and its Input deletes the word to the right on ctrl+backspace."""
    if event.key in ("ctrl+backspace", "alt+backspace"):
        return True
    return event.key == "backspace" and event.character == "\x08" and ERASE_IS_DELETE


def console_title(title=None):
    """On Windows, the console's title: set to title, or read (None to leave it). PowerShell's
    window and Windows Terminal's tab show it, escape codes on or not. Elsewhere, None."""
    if os.name != "nt":
        return None
    import ctypes
    kernel32 = ctypes.windll.kernel32
    if title is not None:
        kernel32.SetConsoleTitleW(title)
        return title
    buf = ctypes.create_unicode_buffer(1024)
    return buf.value if kernel32.GetConsoleTitleW(buf, len(buf)) else None

def system_copy(text):
    """Puts text on the clipboard with the system's own command, for terminals that ignore
    OSC 52 (VTE ones: xfce4-terminal, GNOME Terminal; macOS Terminal). False if there's none."""
    if sys.platform == "darwin":
        commands = [["pbcopy"]]
    elif sys.platform.startswith("linux"):
        commands = [["wl-copy"]] if os.environ.get("WAYLAND_DISPLAY") else []
        if os.environ.get("DISPLAY"):
            commands += [["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]
    else:
        return False  # Windows Terminal takes OSC 52
    for command in commands:
        if shutil.which(command[0]):
            try:
                proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, start_new_session=True)
                proc.stdin.write(text.encode())
                proc.stdin.close()
                return True
            except OSError:
                continue
    return False


def over_ssh():
    return bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"))


def open_here(target):
    """Opens a URL or file with the system's own handler, on the screen in front of the owner.
    False where that can't be done: over ssh (it would open on the other computer's screen, if
    anywhere) or on Linux with no display."""
    if over_ssh() or (sys.platform.startswith("linux")
                      and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))):
        return False
    try:
        if sys.platform == "win32":
            os.startfile(target)
            return True
        command = "open" if sys.platform == "darwin" else "xdg-open"
        if shutil.which(command):
            subprocess.Popen([command, target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return True
        return webbrowser.open(target)
    except OSError:
        return False


def user_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def tag(text, name):
    match = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
    return match.group(1) if match else None


def folded(entry):
    """Whether an entry is out of sight in its folded run (a tool call or a thought)."""
    run = getattr(entry, "run", None)
    return run is not None and run.hides(entry)


def preview_patch(path, old, new, replace_all=False):
    """The hunks an edit would make, for the permission dialog (Claude Code shows the diff)."""
    try:
        with open(path, errors="replace") as f:
            before = f.read()
    except OSError:
        before = ""
    if old and old in before:
        after = before.replace(old, new) if replace_all else before.replace(old, new, 1)
    elif not old:
        after = new
    else:
        before, after = old, new
    return hunks(before, after)


def hunks(before, after):
    out = []
    a, b = before.splitlines(), after.splitlines()
    for group in difflib.SequenceMatcher(None, a, b).get_grouped_opcodes(3):
        first, last = group[0], group[-1]
        lines = []
        for op, i1, i2, j1, j2 in group:
            if op == "equal":
                lines += [" " + line for line in a[i1:i2]]
            else:
                lines += ["-" + line for line in a[i1:i2]]
                lines += ["+" + line for line in b[j1:j2]]
        out.append({"oldStart": first[1] + 1, "oldLines": last[2] - first[1],
                    "newStart": first[3] + 1, "newLines": last[4] - first[3], "lines": lines})
    return out


# The terminal's own background and text colour (as Claude Code uses them), with Benji blue
# for everything Textual draws by itself: focus, selection, scrollbars, links, headings.
BENJI_THEME = Theme(
    name="benji", ansi=True, dark=True,
    primary=theme.ACCENT, secondary=theme.LABEL, accent=theme.ACCENT,
    warning=theme.WARNING, error=theme.ERROR, success=theme.SUCCESS,
    foreground="ansi_default", background="ansi_default", surface="ansi_default",
    panel="ansi_default", boost="ansi_default",
    variables={
        "ansi-background": "ansi_black", "ansi-foreground": "ansi_white",
        "border": theme.ACCENT, "border-blurred": theme.LABEL,
        "block-cursor-foreground": "ansi_black", "block-cursor-background": theme.ACCENT,
        "input-cursor-background": theme.CURSOR, "input-cursor-foreground": "ansi_black",
        "input-cursor-text-style": "none",
        "input-selection-background": "#1f4f7a", "input-selection-foreground": "ansi_default",
        "screen-selection-background": "#1f4f7a", "screen-selection-foreground": "ansi_default",
        "scrollbar": "#22364f", "scrollbar-hover": theme.LABEL, "scrollbar-active": theme.ACCENT,
        "scrollbar-background": "ansi_default", "scrollbar-background-hover": "ansi_default",
        "scrollbar-background-active": "ansi_default", "scrollbar-corner-color": "ansi_default",
        "link-color": theme.CODE, "link-color-hover": theme.SHIMMER, "link-background-hover": "transparent",
        "markdown-h1-color": "ansi_default", "markdown-h2-color": "ansi_default",
        "markdown-h3-color": "ansi_default", "markdown-h4-color": "ansi_default",
        "markdown-h1-background": "transparent", "markdown-h2-background": "transparent",
        "markdown-h3-background": "transparent",
    },
)


class BenjiApp(App):
    TITLE = "Benji"
    ENABLE_COMMAND_PALETTE = False

    CSS = f"""
    Screen {{ background: ansi_default; layout: vertical; }}
    #panes {{ height: 1fr; }}
    #main {{ width: 1fr; height: 1fr; }}
    #dock {{ height: auto; padding: 0 1; }}
    SuggestionMenu, Footer {{ background: ansi_default; }}
    Markdown.reply, Markdown.plan {{ padding: 0; margin: 0; background: transparent; color: ansi_default; }}
    Markdown.reply > MarkdownParagraph, Markdown.plan > MarkdownParagraph {{ margin: 0 0 1 0; }}
    Markdown.reply MarkdownH1, Markdown.reply MarkdownH2, Markdown.reply MarkdownH3,
    Markdown.plan MarkdownH1, Markdown.plan MarkdownH2, Markdown.plan MarkdownH3 {{
        content-align: left top; background: transparent; color: ansi_default; margin: 0 0 1 0;
    }}
    Markdown.reply MarkdownH1, Markdown.plan MarkdownH1 {{ text-style: bold underline; }}
    Markdown.reply MarkdownH2, Markdown.plan MarkdownH2 {{ text-style: bold; }}
    Markdown.reply MarkdownH3, Markdown.plan MarkdownH3 {{ text-style: bold italic; }}
    Markdown.reply MarkdownBlock > .code_inline, Markdown.plan MarkdownBlock > .code_inline {{
        background: transparent !important; color: {theme.CODE} !important;
    }}
    Markdown.reply MarkdownBlock > .strong, Markdown.plan MarkdownBlock > .strong {{ text-style: bold; }}
    Markdown.reply MarkdownFence, Markdown.plan MarkdownFence {{ background: transparent; margin: 0 0 1 0; }}
    Markdown.reply MarkdownFence > Label, Markdown.plan MarkdownFence > Label {{ padding: 0 0 0 2; }}
    Markdown.reply MarkdownBlockQuote, Markdown.plan MarkdownBlockQuote {{
        background: transparent; border-left: outer {theme.ACCENT}; margin: 0 0 1 0;
    }}
    Markdown.reply MarkdownBullet, Markdown.plan MarkdownBullet {{ color: {theme.ACCENT}; }}
    Markdown.reply MarkdownTable, Markdown.plan MarkdownTable {{ background: transparent; margin: 0 0 1 0; }}
    Markdown.reply MarkdownTableContent, Markdown.plan MarkdownTableContent {{
        grid-gutter: 0 1; keyline: thin {theme.LABEL} 50%;
    }}
    Markdown.reply MarkdownTableContent > .header, Markdown.plan MarkdownTableContent > .header {{
        color: {theme.ACCENT}; text-style: bold;
    }}
    Markdown.reply MarkdownHorizontalRule {{ border-bottom: solid {theme.LABEL}; }}
    Markdown.command-output {{ padding: 0 0 0 3; }}
    #plan-view {{ height: auto; max-height: 24; border-left: outer {theme.ACCENT}; padding: 0 1;
                  margin: 1 0 0 0; }}
    """

    BINDINGS = [
        Binding("ctrl+c", "ctrl_c", "Copy, clear or exit", priority=True, show=False),
        Binding("shift+tab", "cycle_mode", "Switch mode", priority=True, show=False),
        Binding("ctrl+o", "toggle_verbose", "Details", priority=True, show=False),
        Binding("ctrl+t", "toggle_tasks", "Tasks", show=False),
        Binding("ctrl+g", "external_editor", "Edit in $EDITOR", show=False),
        Binding("escape", "escape", "Interrupt", show=False),
        Binding("ctrl+l", "scroll_bottom", show=False),
        Binding("pageup", "page(-1)", show=False, priority=True),
        Binding("pagedown", "page(1)", show=False, priority=True),
    ]

    async def on_event(self, event):
        if isinstance(event, (events.Key, events.MouseDown, events.MouseScrollUp, events.MouseScrollDown,
                              events.Resize, events.Paste)):
            self.wake()
        if isinstance(event, events.Key) and is_word_backspace(event):
            event = events.Key("ctrl+w", None)  # delete a word, in the prompt and in every Input
        if isinstance(event, events.Key) and not event.is_forwarded and self.window_key(event.key):
            return
        await super().on_event(event)

    def window_key(self, key):
        """Keys taken before whatever has focus sees them (the transcript or a dialog may have
        it): ctrl+x s, ctrl+q (Textual's quit otherwise), alt+up and alt+down, ctrl+r, ctrl+f.
        True if taken."""
        if self.chord_until and not is_modifier(key):
            pending, self.chord_until = time.monotonic() < self.chord_until, 0.0
            if pending and key in ("s", "ctrl+s"):
                self.footer.flash_text = None
                self.footer.redraw()
                text = self.prompt.text if self.dialog is None else ""
                self.prompt.post_message(PromptInput.Submitted(text, now=True))
                return True
        if key == "ctrl+x":  # instead of TextArea's cut: the start of ctrl+x s
            self.chord_until = time.monotonic() + CHORD_TIME
            self.footer.flash("ctrl+x · s to send now", CHORD_TIME)
            return True
        if key == "ctrl+q":
            self.unqueue()
            return True
        if key in ("alt+up", "alt+down") and self.dialog is None:
            self.jump_to_prompt(-1 if key == "alt+up" else 1)
            return True
        if key == "ctrl+r" and self.dialog is None:
            self.reply_to_selection()
            return True
        if key == "ctrl+f" and self.dialog is None:  # instead of TextArea's delete-word-right
            self.search_bar.open()
            self.search(self.search_bar.input.value)
            return True
        return False

    def __init__(self, options: Options):
        super().__init__(ansi_color=True)
        self.options = options
        self.cwd = options.cwd
        self.engine = None
        self.stopping_engine = False
        self.engines_stopping = set()  # stop_engine(wait=False)'s, still exiting
        self.info = {}
        self.commands = {}
        self.models = []
        self.mcp_servers = []
        self.session_id = None
        self.mode = options.permission_mode or "default"
        self.model = None
        self.effort = None
        self.model_override = options.model
        self.effort_override = options.effort or load_setting("default_effort", None)  # /default-usage
        self.busy = False
        self.interrupting = False  # True, or "now": stopped by ctrl+x s for the next prompt
        self.turn_started = 0.0
        self.tokens_done = self.tokens_current = 0
        self.verbose = False
        self.show_tasks = True
        self.tasks = {}      # TaskCreate id -> {"content", "status", "activeForm"}
        self.todos = []      # TodoWrite's list
        self.tools = {}      # tool_use_id -> ToolEntry
        self.runs = runs.Runs()  # tool calls one after another, folded to one line
        self.agent_of = {}   # a subagent's tool_use_id -> its agent's ToolEntry
        self.blocks = {}     # (message id, block index) -> entry being streamed
        self.waiting = {}    # message id -> streamed entries waiting for their final text
        self.message_id = None
        self.sent = []       # [text, shown, uuid] prompts not yet taken in by Claude Code
        self.updates = set() # uuids of /manager's thread updates not yet taken in
        self.manager = None  # project manager mode's threads (manager.py), when it's on
        self.thread_limit = thread_limit()  # /manager-thread-limit
        self.auto_manager = load_setting("manager_auto", True)  # Benji may turn manager mode on (/manager auto)
        self.auto_manager_reason = None  # it asked to, this turn: why
        self.pull_up = None  # a conversation to switch to when the turn ends (open_conversation)
        self.syncing = self.sync_again = False  # copying conversations to hyde (recall.push)
        self.sync_error = None  # why the last copy didn't go
        self.renaming = False  # /rename ran: read the conversation's title again after it
        self.unattended = self.options.unattended  # until you type something here
        self.close_when_done = self.options.close_when_done
        self.done_turns = 0        # turns finished: --close-when-done waits for the first
        self.turn_failed = False   # the last one ended in an error: --close-when-done leaves it open
        self.idle_since = None     # since when nothing has been working (--close-when-done)
        self.announce_close = False  # say when it will close, once the turn's idle time starts
        self.closing = False
        self.first_start = True    # --session-id and --name are for the first conversation only
        self.pending_name = self.options.name  # given to the first conversation once it's saved
        self.painter = colour.Painter(colour.name_of(self.options.colour) or load_setting("colour", colour.DEFAULT))
        self.capabilities = set()  # what Claude Code says it can do, on system/init
        self.chord_until = 0.0     # ctrl+x was pressed; s before this sends now
        self.jumped = None   # the message of yours alt+up / alt+down last scrolled to
        self.page = None     # the page of conversations, while it's up (show_page)
        self.tick_timer = self.idle_tick_timer = None  # on_mount's
        self.turn_started_at = self.turn_ended_at = None  # wall-clock times, for presence
        self.ticking_slowly = False
        self.reply = None    # the highlighted text the next prompt replies to (ctrl+r)
        self.found = []      # the entries matching the ctrl+f search, oldest first
        self.found_index = -1
        self.pending_context = []  # ! output that goes along with the next prompt
        self.elsewhere = elsewhere.Tracker()  # what was said to Benji by voice, Discord... meanwhile
        self.images = {}  # n -> the image block an [Image #n] in a prompt stands for
        self.history = []
        self.history_index = -1
        self.history_draft = ""
        self.dialog = None
        self.dialog_request = None
        self.cancelled = set()
        self.last_exit_press = 0.0
        self.last_escape = 0.0
        self.context_pct = None
        self.limit_note = ""
        self.keep_going = load_setting("keep_going", True)  # /keepitgoin
        theme.PHRASES = load_setting("thinking_phrases", True)  # /thinking-phrases
        self.stalled = None               # a turn hit the usage limit: when it resets (epoch seconds)
        self.kept_going = 0               # times in a row /keepitgoin has carried on
        self.window_id = uuid.uuid4().hex[:12]  # BENJI_WINDOW for its Claude Codes, which /mute goes by
        self.muted = False                # /mute: unmuted again in the next window
        self.session_ends = None          # when the 5-hour usage window resets (epoch seconds)
        self.usage = {}                   # % of the plan used: {"five_hour": 13, "seven_day": 28}
        self.tab_title = None             # the terminal tab's title: what the conversation is about
        self.finished = False             # a turn ended and you haven't typed since: ✓ in the tab's title
        self.title_shown = None           # the title as last written to the terminal
        self.titled = None                # the session a title was looked for (once each)
        self.file_index = files.FileIndex(self.cwd)
        self.permission_queue = None
        self.branch = ""
        self.engine_state = "connecting"  # connecting, running, stopped
        self.batch = None                 # entries collected while redrawing a saved conversation
        self.hooks = {}                   # the hooks in Claude Code's settings, by event
        self.background = {}              # task id -> what's running in the background
        self.config_options = None        # what /config takes, as Claude Code lists it
        self.engine_started = 0.0
        self.stats_cache = (0.0, None)    # (when, stats.Stats)
        self.commands_pending = False     # a /model or /effort ran: read the settings again after it
        self.show_tasks_idle = False
        self.watchdog = watchdog.Watchdog(self)  # writes down why, should the window stop drawing
        self.alarms = {}                  # name -> the timer for a time of day (alarm())
        self.meter = budget.Meter()       # API dollars the window's Claude Codes (threads' too) have spent
        self.budget = None                # /budget: the task's share of the 5-hour window (budget.Budget)
        self.halted = False               # a budget ran out: nothing carries on by itself until you send something
        self.observing = None             # (a budget that ended, when): to learn the rate from (budget.learn)
        self.update_texts = {}            # uuid -> a thread update sent the coordinator, until it's taken in
        self.budget_rate = budget.rate_of(load_setting("budget_rate", None))  # API dollars per 1% of 5 hours
        self.stop_at = stopat.StopAt(load_setting("stop_at", None))  # /stop-at: the plan's thresholds
        self.plan_stop = None             # stopped at one: {"kind", "limit", "used", "resets", "carry"}
        self.usage_mark = None            # meter.streamed() when the 5-hour % was last read (plan_estimate)
        self.usage_read_at = None         # and when that was (monotonic)
        self.usage_event_at = 0.0         # when a reply's own headers last said (monotonic)
        self.usage_asked = 0.0
        self.usage_again = False          # asked again while a get_usage was on its way
        self.active_engine = None         # the Claude Code heard from last: its get_usage is the freshest
        self.agents = {}                  # background agents' task id -> their Claude Code
        self.week_ends = None             # when the weekly usage window resets (epoch seconds)
        self.reading_usage = False        # a get_usage is on its way (refresh_near_stop waits for it)
        self.plan_setting = False         # this turn set the usage plan: it isn't stopped for it (end_turn checks)
        self.plan_next = None             # when the usage plan's next step begins (watch_usage_plan's alarm)

    # Layout ---------------------------------------------------------------------------------

    def compose(self):
        with Horizontal(id="panes"):
            with Vertical(id="main"):
                with Transcript(id="transcript"):
                    yield Banner()
                yield Spinner(id="spinner")
                yield TaskPanel(id="tasks")
                yield QueuedPanel(id="queued")
                with Vertical(id="dock"):
                    yield SideAnswer(id="btw")
                    yield SearchBar(id="search")
                    yield PromptBar(id="prompt-bar")
                yield SuggestionMenu(id="menu")
            yield ManagerPane(id="manager")  # /manager's threads, on the right
        yield Footer(id="footer")

    async def on_mount(self):
        self.paint_output()
        self.register_theme(BENJI_THEME)
        self.theme = "benji"
        self.transcript = self.query_one(Transcript)
        self.transcript.on_revive = lambda old, new: repoint(old, new, self.tools, self.agent_of)
        self.banner = self.query_one(Banner)
        self.spinner = self.query_one(Spinner)
        self.task_panel = self.query_one(TaskPanel)
        self.queued_panel = self.query_one(QueuedPanel)
        self.side_answer = self.query_one(SideAnswer)
        self.search_bar = self.query_one(SearchBar)
        self.manager_pane = self.query_one(ManagerPane)
        self.dock = self.query_one("#dock")
        self.prompt_bar = self.query_one(PromptBar)
        self.prompt = self.prompt_bar.input
        self.menu = self.query_one(SuggestionMenu)
        self.footer = self.query_one(Footer)
        self.branch = git_branch(self.cwd)
        self.banner.set_info(cwd=tools.short_path(self.cwd, None), branch=self.branch)
        self.history = sessions.read_history(self.cwd)
        if not self.is_headless and self._driver is not None and not self._driver.is_inline and tmux_syncs():
            self._sync_available = True  # Textual's own switch, set as its DECRQM reply would
        self.permission_queue = asyncio.Queue()
        self.submissions = asyncio.Queue()
        # The tick animates and keeps the transcript at its end: 12.5 a second while anything
        # is going on, twice a second while the window just sits there (a third of its idle CPU).
        self.tick_timer = self.set_interval(TICK, self.tick)
        self.idle_tick_timer = self.set_interval(IDLE_TICK, self.tick, pause=True)
        self.lively_until = time.monotonic() + LIVELY  # fast till then, whatever else
        self.set_interval(USAGE_REFRESH, self.refresh_usage)
        self.set_interval(USAGE_NEAR_REFRESH, self.refresh_near_stop)
        self.set_interval(1, self.watch_budget)
        self.set_interval(1, self.watch_close)
        self.set_interval(1, self.watch_inbox)
        self.watch_usage_plan()
        self.set_interval(stopat_sync.EVERY, self.sync_stop_at)  # hyde's /stopat, on other computers
        self.sync_stop_at()
        self.set_interval(presence.EVERY, lambda: presence.write(self))  # for hyde's nightly restart
        presence.write(self)
        if detach.session():
            self.run_worker(self.detached_hint(), group="tmux")
        self.run_worker(self.permission_loop(), group="permissions")
        self.run_worker(self.submission_loop(), group="submissions")
        self.run_worker(self.file_index.load(), group="files")
        self.prompt_bar.set_mode(self.mode)
        self.footer.mode = self.mode
        self.update_footer()
        self.prompt.focus()
        if not self.is_headless:
            self.watchdog.start()
        self.run_worker(self.boot(), group="boot")
        self.set_timer(WARM_SESSIONS_AFTER, lambda: self.run_worker(self.warm_sessions(), group="warm"))
        self.set_interval(memtrim.TRIM_EVERY, memtrim.trim)

    async def warm_sessions(self):
        """Read every saved conversation once, a little after the window opens, so the list
        (left arrow) opens straight away: sessions.summarize then reads only what's new."""
        try:
            await asyncio.to_thread(sessions.list_all_sessions)
        except Exception as e:  # only a head start: the list reads them itself anyway
            self.log.warning(f"warming the conversation list: {e!r}")

    async def boot(self):
        resume = self.options.resume
        if self.options.name and resume is None and not self.options.continue_last:
            self.set_tab_title(tools.one_line(self.options.name, 60))
        else:
            self.pending_name = None
        if self.unattended:
            await self.note(f"Running unattended: Claude's questions get \"use your best judgement\", and "
                            f"permission prompts are refused after {UNATTENDED_WAIT // 60} minutes "
                            "unless you answer. Type anything to take over.")
        if resume == "":
            resume = await self.pick_session()
        elif self.options.continue_last:
            recent = sessions.list_sessions(self.cwd, limit=1)
            resume = recent[0].id if recent else None
            if not recent:
                await self.note("No earlier conversation in this folder; starting a new one.")
        if resume:
            path = sessions.find_session(self.cwd, resume)
            if path:
                resume = os.path.basename(path)[:-6]
                # BENJI covers the window while it's drawn, as the page of conversations does
                # when switching: not its last entries at the top and then a jump to the end.
                self.page = CoverPage()
                await self.push_screen(self.page)
                try:
                    await self.show_history(path)
                    await self.reopen_manager(resume)
                finally:
                    await self.close_page()
            else:
                await self.note(f"No conversation {resume} found; starting a new one.", theme.ERROR)
                resume = None
        self.run_worker(self.sync_conversations(), group="sync")
        if await self.start_engine(resume=resume):
            if resume or self.options.continue_last:
                self.name_conversation()
            if self.options.prompt:
                self.submissions.put_nowait((self.options.prompt, False))

    # The engine -----------------------------------------------------------------------------

    async def start_engine(self, resume=None):
        system_prompt = persona.PERSONA if self.options.persona else None
        auto = self.manager is None and self.auto_manager  # it may turn manager mode on itself
        window = auto or self.says() or bool(extras.window_tools(self))  # the window's own tools (mcp__window__*)
        if self.manager is not None:  # the coordinator, with the tools to run its threads
            system_prompt = (system_prompt + "\n\n" if system_prompt else "") + MANAGER_PROMPT
        elif auto:
            system_prompt = (system_prompt + "\n\n" if system_prompt else "") + AUTO_MANAGER_PROMPT
        if self.options.system_prompt:
            system_prompt = (system_prompt + "\n\n" if system_prompt else "") + self.options.system_prompt
        if self.says():
            system_prompt = (system_prompt + "\n\n" if system_prompt else "") + spoken.PROMPT
        first, self.first_start = self.first_start and not resume, False
        engine = Engine(self.cwd, None, None, model=self.model_override, effort=self.effort_override,
                        permission_mode=self.mode if self.mode != "default" else None,
                        resume=resume, append_system_prompt=system_prompt,
                        thinking_display=self.options.thinking_display,
                        sdk_mcp_servers=([SERVER] if self.manager is not None else []) + ([AUTO_SERVER] if window else []),
                        on_mcp=self.mcp_handler(self.manager, window),
                        env={"BENJI_WINDOW": self.window_id},
                        command=self.options.engine_command, log_path=self.options.log_path,
                        session_id=self.options.session_id if first else None,
                        name=self.options.name if first else None,
                        disallowed_tools=self.options.disallowed_tools)
        engine.on_message = lambda msg: self.on_engine_message(engine, msg)
        engine.on_permission = lambda rid, req: self.permission_queue.put_nowait((engine, rid, req))
        self.engine = engine
        self.session_id = resume
        self.updates.clear()
        self.engine_state = "connecting"
        self.update_footer()
        try:
            self.info = await engine.start()
        except (EngineError, OSError) as e:
            tail = "\n".join(list(engine.stderr)[-6:])
            await self.note(f"Couldn't start Claude Code: {e}" + (f"\n{tail}" if tail else ""), theme.ERROR)
            self.engine_state = "stopped"
            self.update_footer()
            return False
        self.engine_state = "running"
        self.engine_started = time.monotonic()
        self.commands = {c["name"]: c for c in self.info.get("commands", [])}
        self.models = self.info.get("models", [])
        self.set_mode(self.info.get("current_permission_mode") or self.mode)
        account = self.info.get("account") or {}
        self.banner.set_info(plan=account.get("subscriptionType"), version=self.info.get("claude_code_version"))
        await self.refresh_settings()
        self.refresh_usage()
        return True

    def refresh_usage(self):
        """Ask again how much of the plan is used. It's shared with every other Claude (other
        windows, Claude Code, claude.ai), so a turn here isn't the only thing that moves it.
        The Claude Code that had a reply last is asked: an idle one answers from a copy up to a
        minute old. One already on its way is never cancelled (under load none would finish)."""
        if self.reading_usage:
            self.usage_again = True
            return
        engines = [self.active_engine, self.engine] + \
            [t.engine for t in (self.manager.threads if self.manager is not None else [])]
        engine = next((e for e in engines if e is not None and e.running), None)
        if engine is not None:
            self.reading_usage, self.usage_asked = True, time.monotonic()
            self.run_worker(self.fetch_usage(engine), group="usage")

    def on_app_focus(self):
        self.refresh_usage()  # back from another window, maybe one that used some

    async def fetch_usage(self, engine):
        """How much of the plan is used (5-hour and weekly) and when the 5-hour window resets,
        for the footer: when Claude Code starts, after each turn, every minute and on coming back to the window."""
        asked, asked_at, mark = time.time(), time.monotonic(), self.meter.streamed()
        self.reading_usage = True
        try:
            limits = (await engine.request("get_usage", timeout=USAGE_TIMEOUT, skip_behaviors=True)
                      ).get("rate_limits") or {}
        except EngineError:
            return
        finally:
            self.reading_usage = False
            if self.usage_again:
                self.usage_again = False
                self.call_later(self.refresh_usage)
        listed = {l.get("kind"): l for l in limits.get("limits") or [] if isinstance(l, dict)}
        when = (limits.get("five_hour") or {}).get("resets_at") or (listed.get("session") or {}).get("resets_at")
        try:
            ends = datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp()
        except (AttributeError, ValueError):
            ends = None
        current = not ends or (ends > time.time() and (not self.session_ends or ends >= self.session_ends - 120))
        if ends and current:
            self.set_session_end(ends)  # first: a new window forgets the last one's %
        for name, kind in (("five_hour", "session"), ("seven_day", "weekly_all")):
            percent = (limits.get(name) or {}).get("utilization")
            if percent is None:
                percent = (listed.get(kind) or {}).get("percent")
            if percent is None:
                continue
            if name == "five_hour" and (not current or self.usage_event_at > asked_at):
                continue  # for a window that's over, or a reply has said since
            if name == "five_hour" and round(percent) < self.usage.get(name, 0):
                continue  # a window's % only rises: an older copy (Claude Code's can be an hour old)
            self.usage[name] = round(percent)
            if name == "five_hour":
                self.usage_mark, self.usage_read_at = mark, asked_at  # plan_estimate counts from here
        week = (limits.get("seven_day") or {}).get("resets_at") or (listed.get("weekly_all") or {}).get("resets_at")
        try:
            self.week_ends = datetime.fromisoformat(week.replace("Z", "+00:00")).timestamp()
        except (AttributeError, ValueError):
            pass
        if self.budget is not None and self.budget.state == "set" and "five_hour" in self.usage:
            # Nothing of the task's yet: where it starts from.
            self.budget.five_hour, self.budget.window_end = self.usage["five_hour"], self.session_ends
        if self.observing and self.observing[1] < asked and "five_hour" in self.usage:
            (spent, ended), self.observing = self.observing, None
            self.run_worker(self.learn_rate(spent, ended, self.usage["five_hour"]), group="budget-rate")
        self.follow_stop_at()  # a usage plan another window set, say
        self.check_plan()
        self.update_footer()

    def set_session_end(self, when):
        if when and when != self.session_ends:
            if self.session_ends and when > self.session_ends + 120:
                self.forget_window()
            self.session_ends = when
            if "five_hour" in self.stop_at.waived and not self.stop_at.waived["five_hour"]:
                self.stop_at.waive("five_hour", when)
            if self.stop_at.window(when):  # /stop-at once, set before the window was known, is for this one
                self.save_stop_at(lambda saved: saved.window(when))
            self.alarm("session", when, self.session_over)
            self.update_footer()

    def alarm(self, name, when, callback):
        """callback a second after when (epoch seconds), replacing the last alarm of that name:
        the usage numbers come in again every minute, and a timer each time piled up."""
        old = self.alarms.pop(name, None)
        if old is not None:
            old.stop()
        self.alarms[name] = self.set_timer(max(0.0, when - time.time()) + 1, callback)

    def session_over(self):
        """The 5-hour window's end came: what it used no longer counts. Ask for the new one."""
        if self.session_ends and self.session_ends <= time.time():
            self.forget_window()
            self.session_ends = None
            self.save_stop_at(lambda saved: saved.expire(time.time()))  # /stop-at once was for that window
            self.update_footer()
            self.refresh_usage()

    def forget_window(self):
        """Nothing of the 5-hour window that ended counts in the next one."""
        self.usage.pop("five_hour", None)
        self.stop_at.waived.pop("five_hour", None)
        self.usage_mark = self.usage_read_at = None

    def save_stop_at(self, change, share=False):
        """Make one change to /stop-at as saved now, so what another window saved stays. share: one
        you made (not an expiry), which on another computer goes to hyde for every Benji."""
        saved = stopat.StopAt(load_setting("stop_at", None))
        change(saved)
        save_setting("stop_at", saved.to_settings())
        self.stop_at.follow(saved)
        self.watch_usage_plan()
        if share:
            self.sync_stop_at(push=True)

    def sync_stop_at(self, push=False):
        """/stopat is hyde's on every computer (stopat_sync.py): on another one, take hyde's value,
        or (push) send it this window's change. Nothing to do on hyde."""
        if not stopat_sync.remote():
            return

        async def run():
            try:
                changed = await asyncio.to_thread(stopat_sync.sync, None, SETTINGS, push)
            except (OSError, ValueError) as e:
                self.log.info(f"/stopat sync with hyde: {e}")  # tried again in stopat_sync.EVERY
                return
            if changed:
                self.follow_stop_at()
                self.update_footer()
        self.run_worker(run(), group="stopat-sync")

    def follow_stop_at(self):
        """Take on /stop-at and the usage plan as saved, perhaps by another window since."""
        before = self.stop_at.to_settings()
        self.stop_at.follow(stopat.StopAt(load_setting("stop_at", None)))
        if self.stop_at.to_settings() != before:
            self.watch_usage_plan()

    async def stop_engine(self, wait=True):
        """Stop Claude Code. Without wait it's left to exit in the background (closing takes it
        half a second), for switching to another conversation: what it says from now on is
        ignored, as it's no longer self.engine."""
        engine, self.engine = self.engine, None
        if engine is not None and wait:
            self.stopping_engine = True
            await engine.stop()
            self.stopping_engine = False
        elif engine is not None:
            task = asyncio.create_task(engine.stop())
            self.engines_stopping.add(task)
            task.add_done_callback(self.engines_stopping.discard)
        self.end_turn()

    async def refresh_settings(self):
        if not self.engine:
            return
        try:
            settings = await self.engine.request("get_settings", timeout=10)
        except EngineError:
            return
        applied = settings.get("applied") or {}
        self.hooks = (settings.get("effective") or {}).get("hooks") or {}
        self.set_model(applied.get("model"))
        self.effort = applied.get("effort") or self.effort
        self.banner.set_info(model=self.model_label(), effort=self.effort)
        self.update_footer()

    async def refresh_context(self):
        if not self.engine or not self.engine.running:
            return
        try:
            usage = await self.engine.request("get_context_usage", timeout=10)
        except EngineError:
            return
        self.context_pct = usage.get("percentage")
        self.update_footer()

    def model_label(self):
        for m in self.models:
            if m.get("value") != "default" and m.get("resolvedModel") == self.model:
                return m.get("displayName") or pretty_model(self.model)
        return pretty_model(self.model)

    def set_model(self, model):
        if model and model != "<synthetic>" and model != self.model:
            self.model = model
            self.banner.set_info(model=self.model_label())
            self.update_footer()

    def set_mode(self, mode):
        if not mode:
            return
        self.mode = mode
        self.footer.mode = mode
        self.prompt_bar.set_mode(mode)
        self.update_footer()

    def update_footer(self):
        if self.engine_state == "connecting":
            self.footer.right = "connecting to Claude Code…"
        elif self.engine_state == "stopped":
            self.footer.right = "Claude Code isn't running"
        else:
            running = len(self.background)
            session = f"5-hour {self.usage['five_hour']}%" if "five_hour" in self.usage else ""
            if self.session_ends and self.session_ends > time.time() and "resets" not in self.limit_note:
                clock = strftime(datetime.fromtimestamp(self.session_ends), "%-I:%M%p")
                session = (session or "5-hour session") + " ends " + clock.lower().replace(":00", "")
            limit = self.limit_note
            if limit and self.stalled and self.keep_going:
                limit += " · keeps going then"
            spent = (f"budget {budget.pct(self.budget.used)} of {budget.pct(self.budget.limit)}"
                     if self.budget is not None else "")
            stop = self.plan_stop
            if stop is not None and stop.get("plan") and stop["limit"] == 0:
                stop_at = "usage plan: none from here on" if not stop["resets"] else \
                    "usage plan: none till " + usageplan.clock(stop["resets"], time.time())
            elif stop is not None:
                stop_at = f"stopped at {stopat.LABELS[stop['kind']]} {stop['limit']}%"
                if self.keep_going and stop["resets"]:
                    stop_at += " · keeps going " + strftime(datetime.fromtimestamp(stop["resets"]), "%-I:%M%p") \
                        .lower().replace(":00", "")
            elif "five_hour" in self.stop_at.waived:
                stop_at = "stop-at waived until the reset"
            elif self.stop_at.plan is not None and not self.stop_at.plan.over(time.time()):
                stop_at = self.stop_at.plan.short(time.time())
            elif self.stop_at.once is not None:
                stop_at = f"stops at {self.stop_at.once['percent']}% this window"
            elif self.near_stop("five_hour"):
                stop_at = f"stops at {self.stop_at.threshold('five_hour')}%"
            else:
                stop_at = ""
            parts = ("muted" if self.muted else "", limit, stop_at, spent, session,
                     f"weekly {self.usage['seven_day']}%" if "seven_day" in self.usage else "",
                     f"{running} background task{'s' if running != 1 else ''}" if running else "",
                     self.model_label(), self.effort and f"{self.effort} effort",
                     f"{self.context_pct}% context" if self.context_pct is not None else "")
            self.footer.right = " · ".join(p for p in parts if p)
        self.footer.redraw()

    # Messages from Claude Code ----------------------------------------------------------------

    async def on_engine_message(self, engine, msg):
        self.watch_engine(engine, msg)
        if engine is not self.engine:
            return
        kind = msg.get("type")
        try:
            if kind == "stream_event":
                await self.on_stream(msg)
            elif kind == "assistant":
                await self.on_assistant(msg)
            elif kind == "user":
                await self.on_user(msg)
            elif kind == "system":
                await self.on_system(msg)
            elif kind == "result":
                await self.on_result(msg)
            elif kind == "rate_limit_event":
                self.on_rate_limit(msg)
            elif kind == "conversation_reset":
                await self.on_reset(msg)
            elif kind == "control_cancel_request":
                self.cancel_dialog(msg.get("request_id"))
            elif kind == "_exit":
                await self.on_engine_exit(msg)
        except Exception as e:  # a drawing problem must never stop the conversation
            self.log.error(f"handling {kind}: {e!r}")
            if names.env("DEBUG"):
                raise

    def watch_engine(self, engine, msg):
        """What every Claude Code of the window's says about the plan, the threads' too: what
        it spends, the % in each reply's headers, and what starts during a /stop-at stop."""
        kind = msg.get("type")
        if msg.get("_history"):
            return
        if kind == "rate_limit_event":
            self.active_engine = engine
            self.read_windows(msg.get("rate_limit_info") or {})
            self.check_plan()
            self.update_footer()
        elif kind == "system" and msg.get("subtype") == "task_started" and msg.get("task_type") in AGENT_TASKS:
            self.agents[msg.get("task_id")] = engine
        elif kind == "system" and msg.get("subtype") == "task_notification":
            self.agents.pop(msg.get("task_id"), None)
        began = kind == "stream_event" and (msg.get("event") or {}).get("type") == "message_start"
        if began:
            self.active_engine = engine
        if self.meter.feed(engine, msg):
            self.on_spend(working=kind != "result")
        if began and self.plan_stop is not None and engine is self.engine and not msg.get("parent_tool_use_id"):
            # It began as the stop came, or by itself (a background task waking it).
            if not self.busy:
                self.begin_turn()
            self.run_worker(self.interrupt(), group="plan-stop")

    def read_windows(self, info):
        """A rate_limit_event's % of each window, from the reply's own headers: as fresh as it gets."""
        windows = info.get("unifiedWindows") or {}
        for name in ("five_hour", "seven_day"):
            window = windows.get(name) or {}
            utilization, resets = window.get("utilization"), window.get("resetsAt")
            if name == "five_hour" and resets:
                if resets <= time.time() or (self.session_ends and resets < self.session_ends - 120):
                    continue  # for a 5-hour window that has ended
                self.set_session_end(resets)
            elif resets:
                self.week_ends = resets
            if utilization is not None:
                self.usage[name] = round(utilization * 100)  # a fraction here, a percent in get_usage
                if name == "five_hour":
                    self.usage_mark = self.meter.streamed()
                    self.usage_read_at = self.usage_event_at = time.monotonic()

    async def on_stream(self, msg):
        if msg.get("parent_tool_use_id"):
            return  # subagents show as their tool calls
        event = msg.get("event") or {}
        kind = event.get("type")
        if kind == "message_start":
            message = event.get("message") or {}
            self.message_id = message.get("id")
            self.set_model(message.get("model"))
            self.tokens_current = 0
        elif kind == "content_block_start":
            block = event.get("content_block") or {}
            key = (self.message_id, event.get("index"))
            btype = block.get("type")
            if btype == "text":
                entry = AssistantEntry()
                self.spinner.mode = "responding"
            elif btype in ("thinking", "redacted_thinking"):
                entry = ThinkingEntry(verbose=self.verbose)
                self.spinner.mode = "thinking"
            elif btype in ("tool_use", "server_tool_use", "mcp_tool_use"):
                entry = self.tools.get(block.get("id"))
                if entry is None:
                    entry = self.tool_entry(block.get("id"), block.get("name", "?"), None)
                    await self.add(entry)
                self.blocks[key] = entry
                self.spinner.mode = "tool-input"
                return
            else:
                return
            self.blocks[key] = entry
            self.waiting.setdefault(self.message_id, []).append(entry)
            await self.add(entry)
        elif kind == "content_block_delta":
            entry = self.blocks.get((self.message_id, event.get("index")))
            delta = event.get("delta") or {}
            if delta.get("type") == "text_delta" and isinstance(entry, AssistantEntry):
                await entry.append(delta.get("text", ""))
                self.tokens_current += max(1, len(delta.get("text", "")) // 4)
            elif delta.get("type") == "thinking_delta" and isinstance(entry, ThinkingEntry):
                entry.append(delta.get("thinking", ""))
        elif kind == "content_block_stop":
            entry = self.blocks.pop((self.message_id, event.get("index")), None)
            if isinstance(entry, AssistantEntry):
                await entry.finish()
            elif isinstance(entry, ThinkingEntry):
                entry.finish()
        elif kind == "message_delta":
            usage = event.get("usage") or {}
            if usage.get("output_tokens"):
                self.tokens_current = usage["output_tokens"]
        elif kind == "message_stop":
            self.tokens_done += self.tokens_current
            self.tokens_current = 0
        self.spinner.tokens = self.tokens_done + self.tokens_current

    def tool_entry(self, tool_id, name, tool_input):
        entry = ToolEntry(tool_id, name, tool_input, self.cwd, self.verbose)
        if name in tools.QUIET_TOOLS:
            entry.add_class("quiet")
            entry.display = self.verbose
        self.tools[tool_id] = entry
        return entry

    def take_waiting(self, message_id, kind):
        entries = self.waiting.get(message_id) or []
        for entry in entries:
            if isinstance(entry, kind):
                entries.remove(entry)
                return entry
        return None

    async def on_assistant(self, msg):
        message = msg.get("message") or {}
        content = message.get("content") or []
        parent = msg.get("parent_tool_use_id")
        if parent:
            agent = self.tools.get(parent)
            if agent is not None:
                for block in content:
                    if block.get("type") == "tool_use":
                        agent.add_child(block.get("id"), block.get("name"), block.get("input"))
                        self.agent_of[block.get("id")] = agent
            return
        info = usage_limit(msg)
        if info is not None and self.busy and not self.limit_note and not msg.get("_history"):
            # The limit cut this turn off without a rate_limit_event: /keepitgoin still carries on.
            self.on_rate_limit({"rate_limit_info": {**info, "status": "rejected",
                                                    "resetsAt": info.get("resetsAt") or self.session_ends}})
        if message.get("model") == "<synthetic>":
            text = user_text(content).strip()
            if text and not msg.get("_history"):
                await self.add(NoticeEntry(self.command_output(text)))
            return
        self.set_model(message.get("model"))
        history = msg.get("_history")
        message_id = message.get("id")
        for block in content:
            btype = block.get("type")
            if btype == "text":
                entry = None if history else self.take_waiting(message_id, AssistantEntry)
                if entry is not None:
                    await entry.finish(block.get("text", ""))
                elif block.get("text", "").strip():
                    await self.add(AssistantEntry(block["text"], at=msg.get("timestamp")))
            elif btype in ("thinking", "redacted_thinking"):
                entry = None if history else self.take_waiting(message_id, ThinkingEntry)
                if entry is not None:
                    entry.finish(block.get("thinking"))
                elif history and (block.get("thinking") or "").strip():
                    await self.add(ThinkingEntry(block["thinking"], self.verbose, done=True))
            elif btype in ("tool_use", "server_tool_use", "mcp_tool_use"):
                entry = self.tools.get(block.get("id"))
                if entry is None:
                    entry = self.tool_entry(block.get("id"), block.get("name", "?"), block.get("input"))
                    await self.add(entry)
                else:
                    entry.set_input(block.get("input"))
                self.track_tasks(block.get("name"), block.get("input") or {})

    async def on_user(self, msg):
        message = msg.get("message") or {}
        content = message.get("content")
        parent = msg.get("parent_tool_use_id")
        results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"] \
            if isinstance(content, list) else []
        if results:
            for block in results:
                tool_id = block.get("tool_use_id")
                if parent or tool_id in self.agent_of:
                    agent = self.agent_of.get(tool_id) or self.tools.get(parent)
                    if agent is not None:
                        agent.child_done(tool_id, block.get("is_error"))
                    continue
                entry = self.tools.get(tool_id)
                if entry is None:
                    continue
                text = tools.content_text(block.get("content"))
                if block.get("is_error") and ("doesn't want to proceed" in text or "rejected" in text):
                    entry.mark("rejected")
                elif block.get("is_error") and "Interrupted" in text and not text.startswith("Error"):
                    entry.mark("interrupted")
                else:
                    entry.set_result(block.get("content"), msg.get("tool_use_result"), block.get("is_error"))
                self.track_result(entry, msg.get("tool_use_result"))
            return
        if parent:
            return  # the prompt Benji gave a subagent
        if msg.get("_history"):
            await self.show_saved_prompt(user_text(content), msg.get("timestamp"))
            return
        if msg.get("isReplay"):
            await self.on_replay(user_text(content), msg.get("uuid"))

    async def on_replay(self, text, message_uuid=None):
        """Claude Code took in a prompt: show it if it was waiting in the queue."""
        if message_uuid in self.updates:  # a /manager thread's news, for the coordinator
            self.updates.discard(message_uuid)
            self.update_texts.pop(message_uuid, None)
            fallback = "Carrying on as coordinator" if text.startswith("<manager-mode>") else "A thread update"
            await self.add(NoticeEntry(update_notice(text) or notice(fallback), attached=False))
            if not self.busy:
                self.begin_turn()
            return
        if text.lstrip().startswith(("<command-", "/")) or not self.sent:
            return
        item = next((item for item in self.sent if message_uuid and item[2] == message_uuid), self.sent[0])
        self.sent = [other for other in self.sent if other is not item]
        prompt, shown, _ = item
        if not shown:
            self.show_queued()
            await self.add(UserEntry(prompt))
        if not self.busy:
            self.begin_turn()

    @property
    def queued(self):
        """Prompts typed while Benji was busy, still waiting in Claude Code's queue."""
        return [text for text, shown, _ in self.sent if not shown]

    def show_queued(self):
        self.queued_panel.show([(message_uuid, text) for text, shown, message_uuid in self.sent if not shown])

    async def show_saved_prompt(self, text, at=None):
        """A user record from a saved conversation: a prompt, a command, or ! output (at: its
        ISO timestamp)."""
        text = elsewhere.without(budget.without_context(text)).strip()
        if not text or text.startswith(("<system-reminder>", "<local-command-caveat>", "Caveat:")):
            return
        if update_notice(text) is not None:
            await self.add(NoticeEntry(update_notice(text), attached=False))
            return
        if text.startswith("[Request interrupted"):
            await self.add(NoticeEntry(tools.interrupted()))
            return
        name = tag(text, "command-name")
        if name:
            args = (tag(text, "command-args") or "").strip()
            await self.add(UserEntry(f"{name} {args}".strip(), at=at))
            return
        stdout = tag(text, "local-command-stdout")
        if stdout is not None:
            if stdout.strip():
                await self.add(NoticeEntry(self.command_output(stdout)))
            return
        command = tag(text, "bash-input")
        if command is not None:
            await self.add(UserEntry(command, "!", f"bold {theme.BASH_MODE}", at=at))
            return
        if text.startswith("<bash-stdout>"):
            out = (tag(text, "bash-stdout") or "") + (tag(text, "bash-stderr") or "")
            await self.add(NoticeEntry(draw=lambda verbose: tools.block(
                tools.plain_lines(out, verbose) or [Text("(No output)", style=theme.DIM)]), verbose=self.verbose))
            return
        await self.add(UserEntry(text, at=at))

    def command_output(self, text):
        """What a slash command printed: Markdown when it's a table or headed report."""
        text = re.sub(r"</?local-command-stdout>", "", text).strip()
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)
        if "\n" in text and ("|" in text or "#" in text or "**" in text):
            return Markdown(text, classes="reply command-output")
        return tools.block([Text(line) for line in text.split("\n")])

    async def on_system(self, msg):
        sub = msg.get("subtype")
        if sub == "init":
            self.session_id = msg.get("session_id") or self.session_id
            self.set_model(msg.get("model"))
            self.set_mode(msg.get("permissionMode"))
            self.mcp_servers = msg.get("mcp_servers") or self.mcp_servers
            self.capabilities = set(msg.get("capabilities") or [])
            if not self.busy and self.sent:
                self.begin_turn()
        elif sub == "status":
            if msg.get("permissionMode"):
                self.set_mode(msg["permissionMode"])
            status = msg.get("status")
            if status == "compacting":
                if not self.busy:
                    self.begin_turn()
                self.spinner.message = "Compacting conversation"
            elif status == "requesting" and self.spinner.message == "Compacting conversation":
                self.spinner.message = None
        elif sub == "thinking_tokens":
            self.tokens_current = max(self.tokens_current, msg.get("estimated_tokens") or 0)
            self.spinner.tokens = self.tokens_done + self.tokens_current
        elif sub == "compact_boundary":
            await self.add(NoticeEntry(Text("✻ Conversation compacted · ctrl+o for history",
                                            style=theme.DIM), attached=False))
        elif sub == "api_retry":
            attempt, most = msg.get("attempt"), msg.get("max_retries")
            self.spinner.extra = f"retrying {attempt}/{most}" if attempt else "retrying"
        elif sub in ("task_started", "task_progress"):
            entry = self.tools.get(msg.get("tool_use_id"))
            if entry is not None and entry.tool_name in ("Agent", "Task"):
                entry.set_activity(msg.get("description") or "")
            if sub == "task_started" and msg.get("is_backgrounded"):
                self.background[msg.get("task_id")] = msg.get("description") or ""
                self.update_footer()
        elif sub in ("task_notification", "task_updated"):
            status = msg.get("status") or (msg.get("patch") or {}).get("status")
            if status in ("completed", "failed", "killed", "stopped") and msg.get("task_id") in self.background:
                del self.background[msg["task_id"]]
                self.update_footer()
        elif sub in ("model_fallback", "model_refusal_fallback", "notification", "informational",
                     "memory_saved", "instruction_size_warning"):
            text = msg.get("message") or msg.get("text") or msg.get("content") or ""
            if isinstance(text, str) and text.strip():
                await self.add(NoticeEntry(notice(text.strip()), attached=False))
        elif sub == "local_command":
            text = msg.get("content") or msg.get("output") or ""
            if isinstance(text, str) and text.strip():
                await self.add(NoticeEntry(self.command_output(text)))

    async def on_result(self, msg):
        took = time.monotonic() - self.turn_started if self.turn_started else 0
        self.session_id = msg.get("session_id") or self.session_id
        self.turn_failed = bool(msg.get("is_error")) and not self.interrupting
        if self.interrupting:
            for entry in self.tools.values():
                if entry.state == "running":
                    entry.mark("interrupted")
            if self.interrupting != "now":  # not when stopped for the prompt sent now
                await self.add(NoticeEntry(tools.interrupted()))
        elif msg.get("is_error"):
            errors = [e for e in (msg.get("errors") or []) if isinstance(e, str)]
            text = "; ".join(errors) or msg.get("result") or msg.get("subtype", "error").replace("_", " ")
            await self.add(NoticeEntry(notice(str(text), theme.ERROR)))
        elif took >= 8 and msg.get("num_turns"):
            await self.add(DoneEntry(took))
        if not self.limit_note:  # it got through: nothing left to carry on
            self.stalled, self.kept_going = None, 0
        # Prompts shown already were taken in; ones still queued come next, as a new turn.
        # Claude Code keeps them through an interrupt too (that's how ctrl+x s sends them now).
        self.sent = [item for item in self.sent if not item[1]]
        if self.sent or self.updates:
            self.interrupting = False
            self.turn_started = time.monotonic()
        else:
            self.show_queued()
            self.end_turn()
            self.done_turns += 1
            self.announce_close = self.close_when_done
            if self.auto_manager_reason is not None:
                self.run_worker(self.enter_auto_manager(), group="auto-manager")
            elif self.pull_up is not None:
                self.run_worker(self.open_pulled_up(), group="pull-up")
            self.run_worker(self.sync_conversations(), group="sync")
            if self.renaming:
                self.renaming = False
                self.titled = None  # read it again: Claude Code has just saved the new one
        self.run_worker(self.refresh_context(), group="context")
        self.refresh_usage()
        self.name_conversation()
        if self.commands_pending:
            self.commands_pending = False
            self.run_worker(self.refresh_settings(), group="settings")

    def on_rate_limit(self, msg):
        info = msg.get("rate_limit_info") or {}
        windows = info.get("unifiedWindows") or {}
        resets = info.get("resetsAt")
        five_hour = (windows.get("five_hour") or {}).get("resetsAt")
        if not five_hour and info.get("rateLimitType") == "five_hour":
            five_hour = resets
        over = bool(five_hour) and five_hour <= time.time()  # for a 5-hour window that has ended
        if five_hour and not over:
            self.set_session_end(five_hour)
        self.read_windows(info)
        week = (windows.get("seven_day") or {}).get("resetsAt")
        if week:
            self.week_ends = week
        when = strftime(datetime.fromtimestamp(resets), "%-I:%M %p").lower() if resets else ""
        self.limit_note = f"usage limit reached · resets {when}".strip() if info.get("status") == "rejected" else ""
        if self.limit_note and self.busy:
            self.stalled = resets or None  # cut off mid-turn: /keepitgoin carries on at the reset
        if self.limit_note and resets:
            self.alarm("limit", resets, lambda: self.limit_over(resets))
        self.check_plan()
        self.update_footer()

    def limit_over(self, resets):
        if resets > time.time():
            return
        if self.limit_note:
            self.limit_note = ""
            self.update_footer()
            self.refresh_usage()
        self.keep_it_going()

    def keep_it_going(self):
        """/keepitgoin: the limit that cut a turn off has reset, so Benji carries on by itself."""
        if not (self.keep_going and self.stalled and self.stalled <= time.time()) or self.busy or self.halted:
            return
        if self.hold_work():  # a /stop-at stop carries on when its own window resets
            return
        self.stalled = None
        if self.kept_going >= KEEP_GOING_TRIES:
            self.footer.flash(f"Usage limit still there after {KEEP_GOING_TRIES} tries; not carrying on", 5)
            return
        self.kept_going += 1
        self.submissions.put_nowait((KEEP_GOING_PROMPT, False))

    async def cmd_keep_going(self, args):
        arg = args.lower()
        if arg not in ("", "on", "off"):
            self.footer.flash("Usage: /keepitgoin [on|off]", 3)
            return
        self.keep_going = (arg == "on") if arg else not self.keep_going
        save_setting("keep_going", self.keep_going)
        self.update_footer()
        if self.keep_going:
            await self.note("Keep it goin' is on: when a usage limit cuts Benji off mid-task, it carries "
                            "on by itself once the limit resets. /keepitgoin again turns it off.")
            self.keep_it_going()  # it may have reset already
        else:
            await self.note("Keep it goin' is off: after a usage limit, Benji waits for you.")

    async def cmd_thinking_phrases(self, args):
        arg = args.lower()
        if arg not in ("", "on", "off"):
            self.footer.flash("Usage: /thinking-phrases [on|off]", 3)
            return
        theme.PHRASES = (arg == "on") if arg else not theme.PHRASES
        save_setting("thinking_phrases", theme.PHRASES)
        self.spinner.word = theme.verb()
        if theme.PHRASES:
            await self.note("Thinking phrases are on: the spinner cycles through them while Benji works.")
        else:
            await self.note('Thinking phrases are off: the spinner just says "Thinking".')

    async def cmd_budget(self, args):
        """/budget [n%|off] [task]: how much of the 5-hour window a task may use, Benji's turns
        and every /manager thread's together, counted from their own tokens (budget.py). The
        task runs from the first turn after it's set until Benji and every thread have
        finished; if it's used up first, they all stop. Words after the % go as the prompt."""
        word, _, task = args.partition(" ")
        if not args:
            await self.note(self.budget_status())
            return
        if word.lower() == "off":
            if self.budget is None:
                self.footer.flash("No budget is set")
                return
            spent, self.budget = self.budget, None
            self.observe(spent)
            self.update_footer()
            await self.note(f"Budget off: the task had used ~{budget.pct(spent.used)} of the 5-hour window.")
            return
        limit = budget.parse(word)
        if limit is None:
            self.footer.flash("Usage: /budget <% of the 5-hour window, like 20%>|off [task]", 3)
            return
        if self.budget is not None:
            self.budget.limit = limit
            await self.note(f"This task's budget is {budget.pct(limit)} of the 5-hour window now; "
                            f"~{budget.pct(self.budget.used)} used so far.")
        else:
            rate = budget.rate_of(load_setting("budget_rate", None))
            self.budget = budget.Budget(limit, self.meter, rate, self.usage.get("five_hour"), self.session_ends)
            which = "This task" if self.task_working() else "The next task"
            await self.note(f"{which} may use {budget.pct(limit)} of the 5-hour window, Benji and its /manager "
                            "threads together; once it's used, everything stops. /budget shows how it's going.")
            self.refresh_usage()  # where the 5-hour % starts from, for learning the rate
        self.on_spend()  # a lower budget may be used up already
        if task.strip():
            await self.send_prompt(task.strip())

    def budget_status(self):
        saved = budget.calibration(load_setting("budget_rate", None))
        rate = self.budget.rate if self.budget is not None else budget.rate_of(saved)
        tasks = saved["tasks"]
        source = (f"learned from {tasks} task{'s' if tasks != 1 else ''} on this computer" if tasks else
                  "the default, from the 5-hour windows hyde used up by itself" if saved == budget.RATE else
                  "as set in the window's settings")
        method = (f"It's counted from the task's own tokens priced at API rates, ~${rate:.2g} of them per 1% of "
                  f"the 5-hour window ({source}), so other windows don't count against it.")
        if self.budget is None:
            return ("No budget set. /budget 20% gives the next task 20% of the 5-hour window: Benji's turns and its "
                    f"/manager threads together, and everything stops once it's used. {method}")
        b = self.budget
        when = "waiting for the task to start" if b.state == "set" else \
            "until Benji and every thread have finished, or /budget off"
        return (f"Budget: ~{budget.pct(b.used)} of {budget.pct(b.limit)} used, {budget.pct(b.left)} left "
                f"(${b.dollars:.2f} at API prices; {when}). {method}")

    def on_spend(self, working=False):
        """The meter moved: the footer shows the budget, and once it's used up everything stops;
        the plan's 5-hour % is estimated afresh against /stop-at."""
        self.check_plan(starting=working)  # spending is working, whatever the turn's state says
        if self.budget is None:
            return
        if self.budget.state == "set" and self.budget.dollars > 0:
            self.budget.state = "running"  # however short the turn, the task has begun
        if self.budget.reached:
            spent, self.budget = self.budget, None
            self.halted = True
            self.stalled, self.kept_going, self.auto_manager_reason = None, 0, None
            self.run_worker(self.stop_for_budget(spent, spent.used), group="budget")
        self.update_footer()

    async def stop_for_budget(self, spent, used):
        """The task's budget is used up (used: % of the 5-hour window when it was): Benji's turn
        and every thread's stop, what waits in Claude Code's queue comes back out (thread updates
        go with your next message), and nothing carries on by itself, /keepitgoin included, until
        you send something."""
        threads = [t for t in self.manager.threads if t.busy or t.status == "paused"] if self.manager else []
        await self.add(NoticeEntry(notice(
            f"Budget reached: used ~{budget.pct(used)} of the 5-hour window (the budget was "
            f"{budget.pct(spent.limit)})." + self.stopping(threads)
            + " Nothing carries on by itself; send a message to go on.", theme.ERROR), attached=False))
        unqueued = await self.take_back_queue()
        await self.interrupt()
        await asyncio.gather(*(t.halt() for t in threads), return_exceptions=True)
        if unqueued:
            await self.note(f"Took {unqueued} queued prompt{'s' if unqueued != 1 else ''} back out; ↑ brings "
                            f"{'them' if unqueued != 1 else 'it'} back.")
        self.observe(spent)

    def stopping(self, threads):
        """ " Stopping Benji and 2 threads." for a stop's notice ("" if nothing's working)."""
        parts = (["Benji"] if self.busy else []) + \
            ([f"{len(threads)} thread{'s' if len(threads) != 1 else ''}"] if threads else [])
        return f" Stopping {' and '.join(parts)}." if parts else ""

    async def take_back_queue(self):
        """What waits in Claude Code's queue comes back out before a stop, so it doesn't start a
        turn of its own: thread updates go with your next message. Returns how many prompts of
        yours came out."""
        unqueued = 0
        if self.engine is not None and self.engine.running:
            for message_uuid in [item[2] for item in self.sent if not item[1]] + list(self.updates):
                try:
                    if not await self.engine.cancel_queued(message_uuid):
                        continue
                except EngineError:
                    continue
                held = self.update_texts.pop(message_uuid, None)
                if held:
                    self.pending_context.append(budget.without_context(held).strip())
                else:
                    unqueued += 1
                self.updates.discard(message_uuid)
                self.sent = [item for item in self.sent if item[2] != message_uuid]
            self.show_queued()
        return unqueued

    def task_working(self):
        """Whether anything of the task is under way: a turn, a prompt or thread update waiting,
        a thread working or waiting out a usage limit, Benji waiting out a /stop-at stop to
        carry on, Claude Code starting (manager mode on)."""
        threads = self.manager.threads if self.manager is not None else []
        return bool(self.busy or self.sent or self.updates or (self.stalled and self.keep_going)
                    or (self.plan_stop is not None and self.keep_going)
                    or self.engine_state == "connecting" or self.auto_manager_reason is not None
                    or any(t.busy or t.status == "paused" for t in threads))

    def watch_budget(self):
        """Every second: a budgeted task with nothing left working has finished."""
        if self.budget is None or not self.budget.idle(self.task_working()):
            return
        spent, self.budget = self.budget, None
        self.observe(spent)
        self.update_footer()
        self.run_worker(self.note(f"Task finished within its budget: used ~{budget.pct(spent.used)} of the 5-hour "
                                  f"window (the budget was {budget.pct(spent.limit)})."), group="budget")

    def close_wait(self):
        return CLOSE_GRACE if self.unattended else CLOSE_IDLE

    def watch_inbox(self):
        """Every second: what the owner told Benji to pass on to this window (presence.py's
        inbox) goes in as a prompt, queued if a turn is going."""
        messages = presence.take_messages()
        if messages:
            self.run_worker(self.send_inbox(messages), group="inbox")

    async def send_inbox(self, messages):
        for message in messages:
            await self.send_prompt(message["text"])

    def watch_close(self):
        """Every second, with --close-when-done: close the window once the job has been done
        and idle for close_wait() seconds."""
        if not self.close_when_done or self.closing or not self.done_turns:
            return
        if self.turn_failed:  # it didn't get done: left open, to be seen (and carried on)
            if self.announce_close:
                self.announce_close = False
                self.run_worker(self.note("This window stays open: the last turn ended in an error.",
                                          theme.ERROR), group="close")
            self.idle_since = None
            return
        if (self.task_working() or self.background or self.agents or self.dialog is not None
                or self.prompt.text.strip() or self.syncing or self.manager is not None):
            self.idle_since = None
            return
        now = time.monotonic()
        if self.idle_since is None:
            self.idle_since = now
            if self.announce_close:
                self.announce_close = False
                wait = self.close_wait()
                when = f"{wait} seconds" if wait < 120 else f"{wait // 60} minutes"
                again = f" Reopen it later with: benji -r {self.session_id}" if self.session_id else ""
                self.run_worker(self.note(f"Done: this window closes in {when} if nothing else happens "
                                          f"(type anything to keep it open).{again}"), group="close")
            return
        if now - self.idle_since >= self.close_wait():
            self.closing = True
            self.log.info("closing: the job is done")
            self.run_worker(self.quit(), group="close")

    def observe(self, spent):
        """A budgeted task is over: once the plan's 5-hour % is read again, learn_rate sees how
        far it moved while the task ran."""
        if spent.state == "running" and spent.five_hour is not None:
            self.observing = (spent, time.time())
            self.refresh_usage()

    async def learn_rate(self, spent, ended, five_hour):
        """Refine the rate (budget.learn) from how far the 5-hour % moved while a task ran and
        what every Claude Code on this computer spent meanwhile. Not across a reset."""
        moved = five_hour - spent.five_hour
        if moved < budget.LEARN_FROM or not (spent.window_end and self.session_ends
                                              and abs(spent.window_end - self.session_ends) < 60):
            return  # its resets_at wobbles by a second between readings; a new window is hours on
        dollars = await asyncio.to_thread(budget.spend_between, spent.started, ended)
        saved = budget.learn(load_setting("budget_rate", None), dollars, moved)
        save_setting("budget_rate", saved)
        self.budget_rate = budget.rate_of(saved)

    # /stop-at ---------------------------------------------------------------------------------

    async def cmd_stop_at(self, args):
        """/stop-at [5h|week <n>|off|default] [once <n>|off]: the plan's % Benji stops at
        (stopat.py), saved for new windows too; once is for this 5-hour window only."""
        words = args.lower().split()
        if not words:
            self.save_stop_at(lambda saved: None)  # as another window may have set it
            await self.note(f"Benji stops at: {self.stop_at.describe()}. Those are the plan's own %, every "
                            "window's and claude.ai's together; with /keepitgoin on, it carries on when the "
                            "window resets. /stop-at 5h 90, /stop-at week off, /stop-at once 100 (this "
                            "5-hour window only).")
            return
        if len(words) == 1 and stopat.percent(words[0]) is not None:
            words.insert(0, "5h")  # /stop-at 90
        kind = "once" if words[0] == "once" else stopat.NAMES.get(words[0])
        value = words[1] if len(words) == 2 else None
        number = stopat.percent(value) if value else None
        if kind is None or value is None or (number is None and value not in ("off", "default")) \
                or (kind == "once" and value == "default"):
            self.footer.flash("Usage: /stop-at 5h|week <1-100>|off|default, or /stop-at once <1-100>|off", 4)
            await self.note(f"/stop-at {args} isn't one, so nothing changed. Benji stops at: "
                            f"{self.stop_at.describe()}.", theme.ERROR)
            return
        if kind == "once":
            once = {"percent": number, "until": self.session_ends} if number else None
            self.save_stop_at(lambda saved: setattr(saved, "once", once), share=True)
            text = (f"Benji stops at {number}% of this 5-hour window, then at the usual "
                    f"{self.stop_at.limits['five_hour'] or 'no'}% once it resets." if number else
                    "No one-time stop: the usual 5-hour one applies.")
        else:
            new = number if number else None if value == "off" else stopat.DEFAULTS[kind]
            self.save_stop_at(lambda saved: saved.limits.update({kind: new}), share=True)
            limit = self.stop_at.limits[kind]
            text = (f"Benji stops when the plan's {stopat.LABELS[kind]} usage reaches {limit}%."
                    if limit is not None else f"Benji doesn't stop for the {stopat.LABELS[kind]} usage now "
                                             "(the plan's own limit still does).")
        self.update_footer()
        await self.note(text)
        self.check_plan()

    def plan_estimate(self):
        """The plan's 5-hour % now: the last reading, plus what this window's Claude Codes (its
        threads' too) have spent since, at /budget's rate. Other windows' use shows at the next."""
        read = self.usage["five_hour"]
        since = max(self.meter.streamed() - self.usage_mark, 0.0) if self.usage_mark is not None else 0.0
        return max(read, min(read + since / self.budget_rate, 100))  # no estimate is past the whole window

    def plan_used(self, kind):
        """The plan's % of kind's current window (None: not known). The 5-hour one counts from the
        window that resets at session_ends, never across it: once that time has come, the last
        reading and what was spent after it were the old window's, so nothing is known until
        the new window is read (session_over asks)."""
        if kind not in self.usage:
            return None
        if kind == "five_hour":
            if self.session_ends and self.session_ends <= time.time():
                return None
            return self.plan_estimate()
        return self.usage[kind]

    def anything_working(self):
        threads = self.manager.threads if self.manager is not None else []
        return self.busy or any(t.busy for t in threads)

    def plan_reached(self):
        """(kind, its limit, the %, whether that's estimated) of a threshold that's been reached,
        or None. A reading decides; the estimate only once none has come for USAGE_STALE, until
        then it just has the usage read again. A usage plan that allows none now needs no reading."""
        for kind in stopat.KINDS:
            limit, used = self.stop_at.threshold(kind), self.plan_used(kind)
            if limit == 0:
                return kind, 0, used or 0, False
            if limit is None or used is None or used < limit:
                continue
            if self.usage[kind] >= limit:
                return kind, limit, self.usage[kind], False
            if self.usage_read_at is None or time.monotonic() - self.usage_read_at >= USAGE_STALE:
                return kind, limit, used, True
            if time.monotonic() - self.usage_asked >= 3:
                self.refresh_usage()
        return None

    def hold_work(self):
        """Whether what would start by itself (a task, a message, a thread's news) has to wait:
        a /stop-at stop, or a threshold already reached, which makes one."""
        if self.plan_stop is None:
            self.check_plan(starting=True)
        return self.plan_stop is not None

    def near_stop(self, *kinds):
        """Whether the plan is within USAGE_NEAR points of a /stop-at threshold."""
        for kind in kinds or stopat.KINDS:
            limit, used = self.stop_at.threshold(kind), self.plan_used(kind)
            if limit is not None and used is not None and used >= limit - USAGE_NEAR:
                return True
        return False

    def refresh_near_stop(self):
        """Every USAGE_NEAR_REFRESH seconds: close to a /stop-at threshold with Benji or any
        thread working (threads spend it too, the coordinator idle or not), the usage is read
        again rather than a minute on, as other windows and claude.ai move it too. Not while a
        reading is on its way, which refresh_usage would cancel."""
        if self.session_ends and self.session_ends <= time.time():
            self.session_over()  # its alarm can be late: timers stand still while the laptop sleeps
        if self.plan_next and self.plan_next <= time.time() - 2:
            self.plan_boundary()  # so can the usage plan's
        if self.plan_stop is None and not self.halted and not self.reading_usage and self.anything_working() \
                and self.near_stop():
            self.refresh_usage()

    def check_plan(self, starting=False):
        """Stop everything once the plan reaches a /stop-at threshold while Benji or a thread is
        working (starting: or something is about to). Idle, nothing needs stopping; what you send
        then goes ahead (go_past_stops)."""
        if self.plan_stop is not None or self.halted or not (starting or self.agents or self.anything_working()):
            return
        if self.plan_setting and self.busy:
            return  # the turn that set the usage plan finishes first, to tell you the plan
        reached = self.plan_reached()
        if reached is None:
            return
        kind, limit, used, estimated = reached
        self.plan_stop = {"kind": kind, "limit": limit, "used": used, "resets": self.stop_resets(kind),
                          "estimated": estimated, "carry": self.busy or bool(self.queued),
                          "plan": self.stop_at.planned(kind)}
        self.stalled, self.auto_manager_reason = None, None  # the stop carries on at its reset
        self.run_worker(self.stop_for_plan(self.plan_stop), group="plan-stop")
        self.update_footer()

    def stop_resets(self, kind):
        """When a stop at kind's threshold may lift: its window's reset, or under the usage plan
        the next time the plan allows some (None: it allows none from here on)."""
        ends = self.session_ends if kind == "five_hour" else self.week_ends
        if kind != "five_hour" or not self.stop_at.planned(kind):
            return ends
        return self.stop_at.plan.resumes(time.time(), ends)

    def plan_stop_text(self, stop):
        """What a stop says of why: the % and threshold, or the usage plan allowing none."""
        if stop.get("plan") and stop["limit"] == 0:
            return "The usage plan allows none of the plan's usage now."
        label = stopat.LABELS[stop["kind"]]
        if stop.get("plan"):
            why = f"the usage plan's {stop['limit']}%"
        else:
            once = " this window" if stop["kind"] == "five_hour" and self.stop_at.once is not None else ""
            why = f"stop-at {stop['limit']}%{once}"
        return (f"{label.capitalize()} usage at ~{budget.pct(stop['used'])} ({why})"
                + (", estimated." if stop.get("estimated") else "."))

    async def stop_for_plan(self, stop):
        """The plan reached a /stop-at threshold: Benji's turn and every thread's stop, as for a
        budget, and with /keepitgoin on they carry on once that window resets (plan_stop_over).
        Every level's: a manager thread's threads too. One paused for the usage limit waits for
        this reset as well, and nothing starts meanwhile (Thread.park)."""
        threads = [t for t in self.manager.threads if t.busy or (t.status == "paused" and t.held_until is None)] \
            if self.manager is not None else []
        resets = stop["resets"]
        when = strftime(datetime.fromtimestamp(resets), "%-I:%M %p").lower() if resets else ""
        if stop.get("plan") and resets and resets - time.time() > 20 * 3600:
            when = usageplan.clock(resets, time.time())  # a day or more on: which day
        after = (f"carries on at {when} with /keepitgoin" if self.keep_going and resets else
                 "allows none from here on: send a message to go on, or /usage-plan off"
                 if stop.get("plan") and not resets else "send a message to go on")
        await self.add(NoticeEntry(notice(self.plan_stop_text(stop) + self.stopping(threads) + f" It {after}.",
                                          theme.WARNING), attached=False))
        if self.plan_stop is not stop:
            return  # you went on already
        for thread in threads:
            if not thread.busy:
                thread.park(resets)

        async def stop_benji():
            try:
                return await self.take_back_queue()
            finally:
                await self.interrupt()

        agents, self.agents = self.agents, {}
        # All at once: a slow answer from one mustn't leave the others working.
        unqueued, *_ = await asyncio.gather(
            stop_benji(), *(t.hold(resets) for t in threads if t.busy),
            *(e.request("stop_task", timeout=10, task_id=task) for task, e in agents.items()),
            return_exceptions=True)
        unqueued = unqueued if isinstance(unqueued, int) else 0
        if unqueued:
            await self.note(f"Took {unqueued} queued prompt{'s' if unqueued != 1 else ''} back out; ↑ brings "
                            f"{'them' if unqueued != 1 else 'it'} back.")
        if stop.get("estimated"):  # looked at again soon, in case a reading says otherwise
            soon = time.time() + stopat.RECHECK
            self.alarm("plan-stop", min(resets or soon, soon),
                       lambda: self.run_worker(self.plan_stop_over(stop), group="plan-stop"))
        elif resets:
            self.alarm("plan-stop", resets, lambda: self.run_worker(self.plan_stop_over(stop), group="plan-stop"))

    async def plan_stop_over(self, stop):
        """The window a /stop-at stop waited on has reset: with /keepitgoin on, Benji (if it was
        working) and the threads it stopped carry on, as after the usage limit. Still over the
        threshold (no reset after all): looked at again a few minutes on."""
        if self.plan_stop is not stop:
            return  # you went on yourself
        if self.engine is not None and self.engine.running:
            await self.fetch_usage(self.engine)
        self.save_stop_at(lambda saved: saved.expire(time.time()))  # a one-time threshold's window may be over
        if self.plan_stop is not stop:
            return
        if reached := self.plan_reached():  # this one still, or the other window's
            was_plan = stop.get("plan") and stop["limit"] == 0
            stop["kind"], stop["limit"], stop["used"], stop["estimated"] = reached
            stop["plan"], stop["resets"] = self.stop_at.planned(reached[0]), self.stop_resets(reached[0])
            self.update_footer()
            if stop["plan"] and stop["limit"] == 0 and not was_plan:  # the window it waited for is the plan's none
                await self.note(self.plan_stop_text(stop) + (
                    f" Still holding, until {usageplan.clock(stop['resets'], time.time())}." if stop["resets"] else
                    " Still holding, as it allows none from here on: send a message to go on, or /usage-plan off."))
            if stop["plan"] and stop["resets"] is None:
                return  # until you send something, or the plan changes
            later = time.time() + stopat.RECHECK
            if stop["plan"] and stop["resets"] and stop["resets"] > time.time():  # (a % reached: checked again soon)
                later = stop["resets"] if stop["limit"] == 0 else min(later, stop["resets"])
            self.alarm("plan-stop", later, lambda: self.run_worker(self.plan_stop_over(stop), group="plan-stop"))
            return
        self.plan_stop = None
        self.update_footer()
        self.carry_on_held(KEEP_GOING_PROMPT)
        if self.keep_going and (stop["carry"] or self.pending_context) and not self.halted and not self.busy:
            self.submissions.put_nowait((KEEP_GOING_PROMPT, False))  # with any thread updates held back

    def carry_on_held(self, prompt):
        """The threads a /stop-at stop paused carry on (Thread.carry_on: with /keepitgoin off they
        wait to be messaged, and their manager hears). One paused for a usage limit that hasn't
        reset yet waits for that (its own alarm) instead."""
        for thread in self.manager.threads if self.manager is not None else []:
            if thread.status == "paused" and thread.held_until is not None and thread.resumes != thread.held_until \
                    and thread.resumes and thread.resumes > time.time():
                thread.held_until = None
            elif thread.status == "paused" and thread.held_until is not None:
                self.run_worker(thread.carry_on(thread.resumes, thread.held_for, counted=False, prompt=prompt),
                                group=f"thread-{thread.number}")

    async def go_past_stops(self):
        """You sent something yourself: a /stop-at stop doesn't hold it up, nor does a threshold
        already passed, which waits for its window to reset now. The threads the stop paused
        carry on too."""
        stop, self.plan_stop = self.plan_stop, None
        for kind in stopat.KINDS:
            limit, used = self.stop_at.threshold(kind), self.plan_used(kind)
            if limit == 0:  # the usage plan allows none: waived for this 5-hour window
                resets = self.session_ends if self.session_ends and self.session_ends > time.time() else None
                self.stop_at.waive(kind, resets)
                when = " at " + strftime(datetime.fromtimestamp(resets), "%-I:%M %p").lower() if resets else ""
                await self.note("The usage plan allows none now: going on since you asked. It holds work again "
                                f"once this 5-hour window resets{when} (/usage-plan off clears it).")
                continue
            if limit is None or used is None:
                continue
            stopped = stop and stop["kind"] == kind and (not stop["resets"] or stop["resets"] > time.time())
            if not stopped:  # only a reading, never the estimate, nor a stop from the window before
                used = self.usage[kind]
                if used < limit:
                    continue
            resets = self.session_ends if kind == "five_hour" else self.week_ends
            self.stop_at.waive(kind, resets)
            when = " at " + strftime(datetime.fromtimestamp(resets), "%-I:%M %p").lower() if resets else ""
            past = f"the usage plan's {limit}%" if self.stop_at.planned(kind) else f"stop-at {limit}%"
            await self.note(f"The {stopat.LABELS[kind]} usage is at ~{budget.pct(used)}, past {past}: "
                            f"going on since you asked. It won't stop for it again until it resets{when}.")
        if stop is not None:
            old = self.alarms.pop("plan-stop", None)
            if old is not None:
                old.stop()
            self.carry_on_held(CARRY_ON_PROMPT)
            self.update_footer()

    # The usage plan --------------------------------------------------------------------------

    async def cmd_usage_plan(self, args):
        """/usage-plan [off]: the usage plan Benji follows across 5-hour windows (usageplan.py),
        which it sets when you tell it one; off clears it. Saved for every window, as /stop-at is."""
        word = args.strip().lower()
        if word in ("off", "clear"):
            if self.stop_at.plan is None:
                self.footer.flash("No usage plan is set")
                return
            self.clear_usage_plan()
            await self.note(f"Usage plan cleared. Benji stops at: {self.stop_at.describe()}.")
            return
        if word:
            self.footer.flash("Usage: /usage-plan [off]. Tell Benji a plan to set one", 3)
            return
        self.follow_stop_at()
        await self.note(self.usage_plan_line() + " /usage-plan off clears it." if self.stop_at.plan is not None else
                        "No usage plan. Tell Benji one, like \"use all of this window and the next, but none from "
                        "7:40 on\", and it holds all work (its own and every thread's) where the plan allows none.")

    def usage_plan_line(self):
        """The usage plan in a sentence ("Using all of this window (to 2:40pm) and ...")."""
        plan = self.stop_at.plan
        if plan is None or plan.over(time.time()):
            return "No usage plan."
        limit = self.stop_at.limits["five_hour"]
        usual = f"the usual {limit}% stop-at" if limit is not None else "no stop-at"
        return plan.describe(time.time(), self.session_ends, usual=usual)

    def usage_plan_status(self):
        """What show_usage_plan tells the window's Claude: the time, the windows' resets, the
        usage, /stop-at and the plan."""
        now = time.time()
        exact = lambda when: datetime.fromtimestamp(when).strftime("%Y-%m-%d %H:%M")
        lines = [f"Now: {exact(now)} local time ({datetime.fromtimestamp(now):%A})."]
        if self.session_ends and self.session_ends > now:
            used = f"{self.usage['five_hour']}% used, " if "five_hour" in self.usage else ""
            later = usageplan.window_ends(self.session_ends + usageplan.WINDOW,
                                          self.session_ends + 3 * usageplan.WINDOW)
            lines.append(f"This 5-hour window: {used}resets {exact(self.session_ends)}. If work goes on back to "
                         "back, the next ones reset at " + ", ".join(exact(t) for t in later) +
                         " (each starts at the reset before it; one that starts later, with nothing working at "
                         "the reset, resets later). Use those times for \"this window\", \"the next\", \"the 7:40 "
                         "window\".")
        else:
            lines.append("No 5-hour window is on now that the window knows of: the next one starts with the next "
                         "use and resets 5 hours after.")
        if "seven_day" in self.usage:
            week = f", resets {exact(self.week_ends)}" if self.week_ends else ""
            lines.append(f"Weekly: {self.usage['seven_day']}% used{week}.")
        lines.append(f"/stop-at: {self.stop_at.describe()}. /keepitgoin is {'on' if self.keep_going else 'off'}"
                     + ("" if self.keep_going else ": work the plan holds waits for the owner instead of carrying "
                                                   "on by itself") + ".")
        if self.stop_at.plan is not None and not self.stop_at.plan.over(now):
            lines.append("Usage plan: " + self.usage_plan_line())
            lines.append("Steps: " + "; ".join(
                f"{usageplan.words(use)} until {exact(until) if until else 'for good'}"
                for start, until, use in self.stop_at.plan.spans() if until is None or until > now) + ".")
        else:
            lines.append("No usage plan is set.")
        return "\n".join(lines)

    async def usage_plan_tool(self, name, args):
        """(text, is_error) for a usage plan window tool (usageplan.TOOLS)."""
        if name == "show_usage_plan":
            self.follow_stop_at()
            return self.usage_plan_status(), False
        if name == "clear_usage_plan":
            if self.stop_at.plan is None:
                return "There was no usage plan.", False
            self.clear_usage_plan()
            return f"Cleared. Benji stops at: {self.stop_at.describe()}. Tell the owner in a few words.", False
        try:
            made = usageplan.build(args.get("steps"), time.time(), self.session_ends, args.get("weekly"))
        except ValueError as e:
            return f"{e} Nothing changed.\n\n{self.usage_plan_status()}", True

        def keep(saved):
            saved.plan = made
        self.save_stop_at(keep, share=True)
        self.stop_at.waived.clear()  # what you went past before, the new plan decides now
        self.plan_setting = self.busy
        self.after_plan_change()
        text = f"Set. {self.usage_plan_line()} Tell the owner the plan in about those words."
        if not self.keep_going:
            text += (" /keepitgoin is off, so work the plan holds won't carry on by itself when it allows some "
                     "again: say so, and that /keepitgoin on changes it.")
        if not (self.session_ends and self.session_ends > time.time()):
            text += " (No 5-hour window was on, so the times are as given, not matched to resets.)"
        return text, False

    def clear_usage_plan(self):
        self.save_stop_at(lambda saved: setattr(saved, "plan", None), share=True)
        self.after_plan_change()

    def after_plan_change(self):
        """The usage plan changed: a stop waiting looks again at whether it still holds, and what's
        working stops if the plan allows less now."""
        self.update_footer()
        stop = self.plan_stop
        if stop is None:
            self.check_plan()
        elif stop.get("plan") or self.stop_at.planned(stop["kind"]):
            self.run_worker(self.plan_stop_over(stop), group="plan-stop")

    def watch_usage_plan(self):
        """An alarm for when the usage plan's next step begins (or it ends): plan_boundary."""
        plan = self.stop_at.plan
        when = self.plan_next = plan.changes(time.time()) if plan is not None else None
        if when is None:
            old = self.alarms.pop("usage-plan", None)
            if old is not None:
                old.stop()
            return
        self.alarm("usage-plan", when, self.plan_boundary)

    def plan_boundary(self):
        """A step of the usage plan began, or the plan ended: what's working stops if it allows
        less now, and a stop waiting looks again (it may allow some now)."""
        self.save_stop_at(lambda saved: saved.expire(time.time()))  # watch_usage_plan: the next one
        self.after_plan_change()

    async def detached_hint(self):
        """Over ssh, as the window opens: other windows waiting detached, and how to get to them."""
        hint = await asyncio.to_thread(detach.hint, detach.where())
        if hint:
            self.footer.flash(hint, 10)

    async def cmd_tmux(self):
        """/tmux: over ssh the window runs in a tmux session of its own (detach.py); this
        detaches it there, so it keeps running on this machine until `benji attach`."""
        found = detach.where()
        if not found:
            await self.note(detach.why_not())
            return
        socket, name = found
        await self.note(f"Detached: this window keeps running on {platform.node()} ({name}). "
                        "To get back to it, ssh in and type benji attach.")
        await asyncio.sleep(0.2)  # drawn before the terminal lets go, so it's there on the way back
        try:
            proc = await asyncio.create_subprocess_exec(*detach.tmux("detach-client", "-s", f"={name}", socket=socket),
                                                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await proc.communicate()
        except OSError as e:
            proc, err = None, str(e).encode()
        if proc is None or proc.returncode:
            await self.note(f"Couldn't detach: {err.decode().strip() or 'tmux failed'}", theme.ERROR)

    async def cmd_mute(self):
        """/mute: Benji doesn't say "I'm finished" for this window (its threads too) until
        /mute again, or the window closes. A flag file, so its Claude Codes go on as they are."""
        try:
            self.set_muted(not self.muted)
        except OSError as e:
            await self.note(f"Couldn't change /mute: {e}", theme.ERROR)
            return
        self.update_footer()
        if self.muted:
            await self.note("Muted: Benji won't say when this window finishes. /mute again to unmute.")
        else:
            await self.note("Unmuted: Benji says when this window finishes a long task again.")

    def paint_output(self):
        """Everything written to the terminal goes through the painter, which turns Benji blue
        into the window's colour (colour.py)."""
        driver = getattr(self, "_driver", None)
        if driver is None or getattr(driver, "benji_painted", False):
            return
        write = driver.write
        driver.write = lambda data: write(self.painter.paint(data))
        driver.benji_painted = True

    async def cmd_colour(self, args):
        """/colour [name]: the whole window in another colour, this one and new ones (saved)."""
        name = args
        if not name:
            items = [(c, c + ("  (current)" if c == self.painter.name else ""), "Benji's own" if c == colour.DEFAULT
                      else "") for c in colour.COLOURS]
            name = await self.show_dialog(Picker("Choose Benji's colour", items))
            if not name:
                return
        name = colour.name_of(name)
        if name is None:
            self.footer.flash(f"Usage: /colour <{'|'.join(colour.COLOURS)}>", 3)
            return
        self.painter.name = name
        save_setting("colour", None if name == colour.DEFAULT else name)
        self.screen.refresh()  # the whole screen again, in the new colour
        await self.note(f"Benji is {name} now, here and in new windows.")

    async def cmd_rename(self, args):
        """/rename [name]: Claude Code renames the conversation; the terminal window's title
        follows, at once with a name given, or once Claude Code has thought of one."""
        if args:
            self.set_tab_title(tools.one_line(args, 60))
            self.titled = self.session_id  # named now: don't go looking for another
        self.renaming = True
        await self.run_engine_command("/rename" + (f" {args}" if args else ""))

    def set_muted(self, muted):
        path = os.path.join(MUTED, self.window_id)
        if muted:
            os.makedirs(MUTED, mode=0o700, exist_ok=True)
            open(path, "w").close()
        elif os.path.exists(path):
            os.remove(path)
        self.muted = muted

    async def on_reset(self, msg):
        """/clear: a new conversation, same window. In manager mode the old conversation's
        threads stop and leave the pane (saved with it, for /resume)."""
        if self.manager is not None:
            await self.manager.clear()
        await self.clear_transcript()
        self.stalled, self.kept_going = None, 0  # /keepitgoin has nothing of the old one to carry on
        self.session_id = msg.get("new_conversation_id") or self.session_id
        self.set_tab_title(None)
        await self.note("Started a new conversation. The last one stays saved: /resume brings it back.")

    async def on_engine_exit(self, msg):
        self.end_turn()
        if self.stopping_engine or self.engine_state == "connecting":
            return  # stopped on purpose, or start_engine reports it
        tail = "\n".join((msg.get("stderr") or "").splitlines()[-6:])
        text = f"Claude Code stopped (exit code {msg.get('code')})."
        if tail:
            text += f"\n{tail}"
        await self.add(NoticeEntry(notice(text + "\nSend a message to start it again.", theme.ERROR), attached=False))
        self.engine_state = "stopped"
        self.update_footer()

    # Turns ----------------------------------------------------------------------------------

    def begin_turn(self):
        self.wake()
        self.turn_started_at = time.time()  # for presence (Benji's window_status)
        self.set_finished(False)
        self.busy = True
        self.interrupting = False
        self.turn_started = time.monotonic()
        self.tokens_done = self.tokens_current = 0
        presence.write(self)
        theme.PHRASES = load_setting("thinking_phrases", True)  # another window may have changed it
        self.spinner.start()
        self.spinner.message = self.active_task()
        self.refresh_tasks()

    def end_turn(self):
        if self.busy:
            self.set_finished(True)
            self.turn_ended_at = time.time()
        self.busy = False
        self.interrupting = False
        self.turn_started = 0.0
        self.spinner.stop()
        self.blocks.clear()
        self.waiting.clear()
        self.refresh_tasks()
        if self.plan_setting:  # the turn that set the usage plan has said so: now it applies
            self.plan_setting = False
            self.check_plan()

    async def interrupt(self, now=False):
        if not self.busy or not self.engine:
            return
        self.interrupting = "now" if now else True
        try:
            await self.engine.interrupt()
        except EngineError:
            self.end_turn()

    async def stop_turn(self, timeout=15):
        """Interrupt the turn in progress and wait for it to end, so the next prompt (ctrl+x s)
        starts a turn of its own instead of waiting for this one (prompts already queued still
        go first)."""
        if not self.busy:
            return
        await self.interrupt(now=True)
        deadline = time.monotonic() + timeout
        while self.busy and self.interrupting and time.monotonic() < deadline:
            await asyncio.sleep(0.05)

    def wake(self):
        """Something's going on: tick fast again (straight away, not at the next slow tick)."""
        self.lively_until = time.monotonic() + LIVELY
        if self.ticking_slowly:
            self.ticking_slowly = False
            self.idle_tick_timer.pause()
            self.tick_timer.resume()

    def pace_tick(self):
        """Tick slowly once nothing has happened for LIVELY seconds: no turn, spinner, threads,
        dialog, page, flash or key."""
        lively = (self.busy or self.spinner.display or self.manager_pane.display or self.dialog is not None
                  or self.page is not None or self.footer.flash_text or self.engine_state != "running"
                  or time.monotonic() < self.lively_until)
        if lively and self.ticking_slowly:
            self.wake()
        elif not lively and not self.ticking_slowly:
            self.ticking_slowly = True
            self.tick_timer.pause()
            self.idle_tick_timer.resume()

    def tick(self):
        self.watchdog.beat()
        self.pace_tick()
        # Follow new output once there's more than a screenful (anchoring sooner would sit
        # the banner at the bottom); scrolling up lets go until you're back at the end. Once
        # it all fits again (a dialog that squeezed it has closed), let go, banner at the top.
        if self.transcript.max_scroll_y > 0:
            if not self.transcript.is_anchored:
                self.transcript.anchor()
        else:
            if self.transcript.is_anchored:
                self.transcript.anchor(False)
            if self.transcript.scroll_y:  # anchoring leaves it below 0, where scroll_home won't go
                self.transcript.scroll_y = 0
        self.spinner.tick()
        self.manager_pane.tick()
        on = int(time.monotonic() * 2.5) % 2 == 0
        for entry in self.tools.values():
            if entry.state == "running":
                entry.blink(on)
        if self.footer.flash_text and time.monotonic() >= self.footer.flash_until:
            self.footer.flash_text = None
            self.footer.redraw()

    # Tasks ------------------------------------------------------------------------------------

    def track_tasks(self, name, tool_input):
        if name == "TodoWrite":
            self.todos = tool_input.get("todos") or []
        elif name == "TaskUpdate" and tool_input.get("taskId") in self.tasks:
            task = self.tasks[tool_input["taskId"]]
            if tool_input.get("status") == "deleted":
                del self.tasks[tool_input["taskId"]]
            else:
                for key in ("status", "activeForm"):
                    if tool_input.get(key):
                        task[key] = tool_input[key]
                if tool_input.get("subject"):
                    task["content"] = tool_input["subject"]
        self.refresh_tasks()

    def track_result(self, entry, data):
        if entry.tool_name == "TaskCreate" and isinstance(data, dict) and data.get("task"):
            task = data["task"]
            self.tasks[str(task.get("id"))] = {"content": task.get("subject") or entry.input.get("subject", ""),
                                               "status": "pending",
                                               "activeForm": entry.input.get("activeForm")}
            self.refresh_tasks()

    def task_list(self):
        return self.todos + list(self.tasks.values())

    def active_task(self):
        for task in self.task_list():
            if task.get("status") == "in_progress":
                return task.get("activeForm") or task.get("content")
        return None

    def refresh_tasks(self):
        tasks = self.task_list()
        if tasks and all(t.get("status") == "completed" for t in tasks) and not self.busy:
            self.todos, self.tasks = [], {}
            tasks = []
        self.task_panel.show(tasks, self.show_tasks and (self.busy or self.show_tasks_idle))
        if self.busy:
            self.spinner.message = self.active_task()

    # Permission, questions and plans ---------------------------------------------------------

    async def permission_loop(self):
        while True:
            engine, request_id, request = await self.permission_queue.get()
            if engine is not self.engine or not engine.running:
                continue
            try:
                response = await self.decide(request_id, request)
            except Exception as e:
                self.log.error(f"permission dialog: {e!r}")
                response = {"behavior": "deny", "message": f"Benji couldn't show the prompt: {e}"}
            if request_id in self.cancelled or engine is not self.engine:
                continue
            try:
                await engine.respond(request_id, response)
            except EngineError:
                pass

    async def decide(self, request_id, request, view=None):
        """Answer a can_use_tool request with a dialog. view is where it's shown and what it
        changes: the window, or a /manager thread (manager.Thread), each with show_dialog,
        tools and set_mode."""
        view = view or self
        name = request.get("tool_name") or ""
        if name.startswith((f"mcp__{SERVER}__", f"mcp__{AUTO_SERVER}__")):  # the window's own tools for /manager
            return {"behavior": "allow", "updatedInput": request.get("input") or {}}
        if self.unattended:
            if name == "AskUserQuestion":
                return {"behavior": "deny", "message": UNATTENDED_ANSWER}
            if name == "ExitPlanMode":
                return {"behavior": "allow", "updatedInput": request.get("input") or {}}
            return await self.ask_unattended(request_id, request, view)
        if name == "AskUserQuestion":
            return await self.ask_questions(request_id, request.get("input") or {}, view)
        if name == "ExitPlanMode":
            return await self.approve_plan(request_id, request.get("input") or {}, view)
        return await self.ask_permission(request_id, request, view)

    async def ask_unattended(self, request_id, request, view):
        """The usual permission dialog, refused by itself if nobody answers it in time."""
        asking = asyncio.create_task(self.ask_permission(request_id, request, view))
        done, _ = await asyncio.wait({asking}, timeout=UNATTENDED_WAIT)
        if done:
            return asking.result()
        if view.dialog is not None and view.dialog_request == request_id:
            view.dialog.finish(None)  # closes it the way esc would
        else:
            asking.cancel()  # still waiting behind another dialog
        await asyncio.gather(asking, return_exceptions=True)
        return {"behavior": "deny", "message": UNATTENDED_REFUSAL}

    async def show_dialog(self, dialog, request_id=None):
        while self.dialog is not None:  # one at a time: this one waits for the one that's up
            await asyncio.sleep(0.05)
        if request_id is not None and request_id in self.cancelled:
            return None
        self.menu.hide()
        self.prompt_bar.display = False
        self.footer.hint = " " if isinstance(dialog, Panel) else "Esc to cancel"  # panels say it themselves
        self.footer.redraw()
        self.dialog, self.dialog_request = dialog, request_id
        self.spinner.display = False
        await self.dock.mount(dialog)
        self.transcript.scroll_end(animate=False)
        try:
            return await dialog.result
        finally:
            self.dialog = self.dialog_request = None
            await dialog.remove()
            self.spinner.display = self.busy
            self.prompt_bar.display = True
            self.footer.hint = None
            self.footer.redraw()
            self.prompt.focus()

    def on_descendant_focus(self, event):
        """The prompt is hidden while a dialog is up: focus that lands on it then (a paste or a
        search finishing) goes back to the dialog, so keys meant for the dialog don't end up
        in the prompt."""
        if event.widget is self.prompt and self.dialog is not None and not self.prompt_bar.display:
            getattr(self.dialog, "take_focus", self.dialog.focus)()

    def cancel_dialog(self, request_id):
        self.cancelled.add(request_id)
        if self.dialog is not None and self.dialog_request == request_id:
            self.dialog.finish(None)

    def suggestion_label(self, suggestion, tool_name):
        kind = suggestion.get("type")
        where = "in this project" if suggestion.get("destination") in ("localSettings", "projectSettings") \
            else "during this session" if suggestion.get("destination") == "session" else "from now on"
        if kind == "setMode":
            if suggestion.get("mode") == "acceptEdits":
                return "Yes, allow all edits during this session (shift+tab)"
            return f"Yes, and switch to {suggestion.get('mode')} mode"
        if kind in ("addRules", "replaceRules"):
            rules = suggestion.get("rules") or []
            names = []
            for rule in rules:
                content = rule.get("ruleContent")
                names.append(f"{content}" if rule.get("toolName") == "Bash" and content
                             else f"{rule.get('toolName')}({content})" if content else rule.get("toolName", tool_name))
            what = ", ".join(names) or tool_name
            if tool_name == "Bash":
                return f"Yes, and don't ask again for {what} commands {where}"
            return f"Yes, and don't ask again for {what} {where}"
        if kind == "addDirectories":
            dirs = ", ".join(tools.short_path(d, None) for d in suggestion.get("directories") or [])
            return f"Yes, and always allow access to {dirs} {where}"
        return "Yes, and don't ask again"

    async def ask_permission(self, request_id, request, view):
        name = request.get("tool_name") or "?"
        tool_input = request.get("input") or {}
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        short = tools.short_path(path, self.cwd)
        title = PERMISSION_TITLES.get(name) or ("MCP tool" if name.startswith("mcp__") else "Tool use")
        question = "Do you want to proceed?"
        rows = []
        if name == "Bash":
            rows = [Text(tool_input.get("command", ""), style="bold italic")]
            if tool_input.get("description"):
                rows.append(Text(tool_input["description"], style=theme.DIM))
        elif name in ("Edit", "MultiEdit"):
            edits = tool_input.get("edits") or [tool_input]
            patch = []
            for edit in edits:
                patch += preview_patch(path, edit.get("old_string", ""), edit.get("new_string", ""),
                                       edit.get("replace_all", False))
            rows = [Text(short, style="bold"), tools.DiffView(patch, path, verbose=True)]
            question = f"Do you want to make this edit to {os.path.basename(path)}?"
        elif name == "Write":
            exists = os.path.exists(path)
            if exists:
                title = "Overwrite file"
                try:
                    before = open(path, errors="replace").read()
                except OSError:
                    before = ""
                rows = [Text(short, style="bold"), tools.DiffView(hunks(before, tool_input.get("content", "")), path, verbose=True)]
                question = f"Do you want to overwrite {os.path.basename(path)}?"
            else:
                rows = [Text(short, style="bold")] + tools.numbered(tool_input.get("content", ""), path, False, limit=20)
                question = f"Do you want to create {os.path.basename(path)}?"
        elif name == "WebFetch":
            rows = [Text(tool_input.get("url", ""), style="bold")]
            if tool_input.get("prompt"):
                rows.append(Text(tools.one_line(tool_input["prompt"], 200), style=theme.DIM))
            question = "Do you want to allow Benji to fetch this content?"
        else:
            rows = [tools.header(name, tool_input, self.cwd)]
            if request.get("description") and request.get("description") != name:
                rows.append(Text(request["description"], style=theme.DIM))
        if request.get("decision_reason") and isinstance(request["decision_reason"], str):
            rows.append(Text(request["decision_reason"], style=theme.DIM))
        suggestions = request.get("permission_suggestions") or []
        choices = ["Yes"] + [self.suggestion_label(s, name) for s in suggestions]
        choices.append("No, and tell Benji what to do differently (esc)")
        dialog = Dialog(title, Static(Group(*rows)), question, choices)
        self.notify_hooks("permission_prompt", f"Claude needs your permission to use {name}",
                          self.session_id if view is self else (view.session or ""))
        entry = view.tools.get(request.get("tool_use_id"))
        if entry is not None:
            entry.set_waiting(True)
        try:
            picked = await view.show_dialog(dialog, request_id)
        finally:
            if entry is not None:
                entry.set_waiting(False)
        if picked is None or picked == len(choices) - 1:
            if entry is not None:
                entry.mark("rejected")
            return {"behavior": "deny", "message": REJECTED, "interrupt": True}
        response = {"behavior": "allow", "updatedInput": tool_input}
        if 1 <= picked <= len(suggestions):
            suggestion = suggestions[picked - 1]
            response["updatedPermissions"] = [suggestion]
            if suggestion.get("type") == "setMode":
                view.set_mode(suggestion.get("mode"))
        return response

    def notify_hooks(self, kind, message, session=None):
        """Run the settings' Notification hooks, as Claude Code does when it shows a prompt.

        With its prompts handed to this window, headless Claude Code doesn't fire them itself,
        and they're how Benji says "Sir, Claude needs your permission" (deploy/claude-hook.py).
        session is the conversation asking: a /manager thread's, or (None) the window's own.
        """
        groups = self.hooks.get("Notification") or []
        session = session if session is not None else self.session_id
        payload = json.dumps({"session_id": session or "", "cwd": self.cwd,
                              "hook_event_name": "Notification", "notification_type": kind,
                              "message": message,
                              "transcript_path": sessions.find_session(self.cwd, session or "-") or ""})
        for group in groups:
            matcher = group.get("matcher") or ""
            try:
                if matcher not in ("", "*") and not re.fullmatch(matcher, kind):
                    continue
            except re.error:
                continue
            for hook in group.get("hooks") or []:
                if hook.get("type") == "command" and hook.get("command"):
                    self.run_worker(self.run_hook(hook["command"], payload, hook.get("timeout", 60)),
                                    group="hooks")

    async def run_hook(self, command, payload, timeout):
        env = clean_environment()
        env["CLAUDE_PROJECT_DIR"] = self.cwd
        env["BENJI_WINDOW"] = self.window_id
        try:
            proc = await asyncio.create_subprocess_shell(
                command, cwd=self.cwd, env=env, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        except OSError:
            return
        try:
            await asyncio.wait_for(proc.communicate(payload.encode()), timeout)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            if proc.returncode is None:  # timed out, or cancelled
                await reap(proc)

    async def ask_questions(self, request_id, tool_input, view):
        answers = {}
        questions = tool_input.get("questions") or []
        for n, q in enumerate(questions, 1):
            options = [(o.get("label", ""), o.get("description", "")) for o in q.get("options") or []]
            multi = bool(q.get("multiSelect"))
            choices = options + [("Type something else…", "")]
            if multi:
                choices.append(("Submit", ""))
            header = q.get("header") or "Question"
            count = f" ({n}/{len(questions)})" if len(questions) > 1 else ""
            dialog = Dialog(f"☐ {header}{count}", None, q.get("question", ""), choices,
                            text_choice=len(options), multi=multi,
                            hint="Enter to choose" + (" · Space to tick" if multi else "") + " · Esc to cancel")
            picked = await view.show_dialog(dialog, request_id)
            if picked is None:
                return {"behavior": "deny", "message": "The user declined to answer the questions.",
                        "interrupt": True}
            if isinstance(picked, tuple):
                answers[q.get("question", "")] = picked[1]
            elif multi:
                labels = [options[i][0] for i in sorted(dialog.picked) if i < len(options)]
                answers[q.get("question", "")] = ", ".join(labels)
            else:
                answers[q.get("question", "")] = options[picked][0]
        return {"behavior": "allow", "updatedInput": {**tool_input, "answers": answers}}

    async def approve_plan(self, request_id, tool_input, view):
        plan = tool_input.get("plan") or ""
        if not plan and tool_input.get("planFilePath"):
            try:
                plan = open(tool_input["planFilePath"], errors="replace").read()
            except OSError:
                pass
        plan_view = VerticalScroll(Markdown(plan or "(no plan text)", classes="plan"), id="plan-view")
        choices = ["Yes, and use auto mode", "Yes, and auto-accept edits",
                   "Yes, and manually approve edits", "No, keep planning (tell Benji what to change)"]
        dialog = Dialog("Ready to code? Here is Benji's plan:", plan_view, "Would you like to proceed?",
                        choices, text_choice=3)
        picked = await view.show_dialog(dialog, request_id)
        if picked is None:
            return {"behavior": "deny", "message": "The user rejected the plan and wants to give "
                    "other instructions. Wait for them.", "interrupt": True}
        if isinstance(picked, tuple):
            return {"behavior": "deny", "message": f"The user wants to keep planning. Their feedback: {picked[1]}"}
        mode = ["auto", "acceptEdits", "default"][picked]
        view.set_mode(mode)
        return {"behavior": "allow", "updatedInput": tool_input,
                "updatedPermissions": [{"type": "setMode", "mode": mode, "destination": "session"}]}

    # The prompt -----------------------------------------------------------------------------

    async def on_prompt_input_submitted(self, event):
        text = event.text
        if not text.strip():
            if event.now:
                self.send_queued_now()
            return
        if self.dialog is not None and not self.prompt_bar.display:
            return  # the prompt is hidden behind a dialog: nothing in it is sent until it's back
        self.prompt.clear()
        self.menu.hide()
        if self.unattended:
            self.unattended = False
            await self.note("You've taken over: questions and permission prompts wait for you again.")
        if text.strip().lower() == "/fuck":  # here, not in the queue, so nothing ahead of it holds it up
            if self.busy:
                self.run_worker(self.interrupt(), group="interrupt")
            else:
                self.footer.flash("Nothing to stop")
            return
        self.history_index = -1
        if self.jumped is not None:
            self.unjump()
            self.transcript.scroll_end(animate=False)
        if extras.keeps_history(text):
            if text in self.history:
                self.history.remove(text)
            self.history.insert(0, text)
            sessions.add_history(text, self.cwd, self.session_id)
        if self.reply and not text.strip().startswith(("/", "!")):  # a command keeps the reply for the next prompt
            text = quote_reply(self.reply, text)
            self.set_reply(None)
        self.submissions.put_nowait((text, event.now))

    def send_queued_now(self):
        """ctrl+x s on an empty prompt: the prompts queued behind the turn in progress run
        straight away (Claude Code stops that turn for them, or moves what it waits on to the
        background)."""
        if not self.queued:
            self.footer.flash("Nothing queued")
            return
        self.run_worker(self.send_waiting_now(), group="interrupt")

    async def send_waiting_now(self):
        if not self.busy or not self.engine:
            return
        if "interrupt_send_now_v1" not in self.capabilities:
            await self.interrupt(now=True)  # an older Claude Code: it keeps the queue through an interrupt
            return
        self.interrupting = "now"  # if the turn is stopped, its result reads as one, without the notice
        try:
            done = await self.engine.send_now()
        except EngineError as e:
            done = None
            self.footer.flash(str(e), 3)
        if done != "stopped" and self.busy:
            self.interrupting = False

    def unqueue(self, message_uuid=None):
        """ctrl+q, or a queued prompt's ✕: take it back out of Claude Code's queue (ctrl+q: the
        newest). It stays in the prompt history."""
        waiting = [item for item in self.sent if not item[1]]
        if not waiting:
            self.footer.flash("Nothing queued")
            return
        item = next((item for item in waiting if item[2] == message_uuid), None) if message_uuid else waiting[-1]
        if item is not None and self.engine is not None:
            self.run_worker(self.cancel_queued(item), group="unqueue")

    async def cancel_queued(self, item):
        try:
            cancelled = await self.engine.cancel_queued(item[2])
        except EngineError as e:
            self.footer.flash(f"Couldn't unqueue it: {e}", 3)
            return
        if not cancelled:
            self.footer.flash("Too late to unqueue: Benji has taken it in", 3)
            return
        self.sent = [other for other in self.sent if other is not item]
        self.show_queued()
        self.footer.flash("Unqueued · ↑ brings it back", 3)

    def on_queued_panel_unqueue(self, event):
        self.unqueue(event.message_uuid)

    def open_url(self, url, *, new_tab=True):
        """A link clicked in a reply (Textual calls this): a web link opens in the browser, and
        a file Claude linked to (a path from the folder, maybe with #L42) in its own app. Where
        nothing can be opened (over ssh, or no display) it's copied instead, so it can be
        pasted on the computer in front of the owner."""
        target, what = url, "link"
        if url.lower().startswith("file://"):
            target, what = unquote(urlparse(url).path), "path"
        elif not re.match(r"[a-z][a-z0-9+.-]+:", url, re.I) and not url.startswith("#"):
            path = os.path.join(self.cwd, os.path.expanduser(unquote(url.split("#")[0])))
            if os.path.exists(path):
                target, what = os.path.abspath(path), "path"
        if open_here(target):
            self.footer.flash(f"Opened {url}", 2)
            return
        self.copy_text(target)
        why = "over ssh" if over_ssh() else "with no browser here"
        self.footer.flash(f"Copied the {what} ({why}): {target}", 4)

    def copy_text(self, text):
        """Copies text by OSC 52, for terminals that take it (and over ssh), and by the system's
        own clipboard command, for those that don't."""
        self.copy_to_clipboard(text)
        system_copy(text)

    def on_text_selected(self, event):
        """Text selected with the mouse is copied, as a terminal would."""
        selected = self.screen.get_selected_text()
        if selected:
            self.copy_text(selected)
            self.footer.flash("Copied")

    async def submission_loop(self):
        """Prompts run here, one at a time and in order, never in a key handler: a command
        that opens a dialog (/resume, /model) waits for keys a key handler would hold up."""
        while True:
            text, now = await self.submissions.get()
            try:
                if callable(text):  # a picker opened by a key (left arrow)
                    await text()
                    continue
                if now:
                    await self.stop_turn()
                await self.submit(text)
            except Exception as e:
                self.log.error(f"submitting {str(text)[:40]!r}: {e!r}")
                await self.note(f"Benji hit a problem: {e}", theme.ERROR)

    async def submit(self, text):
        stripped = text.strip()
        if stripped.startswith("!"):
            await self.run_shell(stripped[1:].strip())
            return
        if stripped.startswith("/") and not stripped.startswith("//"):
            await self.slash(stripped)
            return
        await self.send_prompt(text)

    async def ensure_engine(self):
        if self.engine is not None and self.engine.running:
            return True
        if self.engine_state == "connecting" and self.engine is not None:
            await self.note("Still connecting to Claude Code; try again in a moment.")
            return False
        await self.note("Starting Claude Code again…")
        return await self.start_engine(resume=self.session_id)

    async def send_prompt(self, text):
        if not await self.ensure_engine():
            return
        if text != KEEP_GOING_PROMPT:  # you've sent something: things may carry on by themselves again
            self.halted = False
            await self.go_past_stops()
        content = text
        if self.pending_context:
            content = "\n".join(self.pending_context) + "\n\n" + text
            self.pending_context = []
        if self.budget is not None:  # so Benji plans within it
            content = self.budget.context() + "\n\n" + content
        if recall.hyde() is None and (said := self.elsewhere.note()):
            content = said + "\n\n" + content
        content = attach.with_images(content, self.images)
        message_uuid = str(uuid.uuid4())
        if self.busy:
            self.sent.append([text, False, message_uuid])
            self.show_queued()
        else:
            await self.add(UserEntry(text))
            self.sent.append([text, True, message_uuid])
            self.begin_turn()
        try:
            await self.engine.send(content, message_uuid)
        except EngineError as e:
            await self.note(str(e), theme.ERROR)

    # Pasting images and files ---------------------------------------------------------------

    def paste_paths(self, text):
        """A paste into the prompt that's only paths to files (files dragged in): attaches
        them and returns True. Not in shell mode or a command, where a path is just a path."""
        if self.prompt.text.lstrip().startswith(("!", "/")):
            return False
        paths = attach.pasted_paths(text)
        if not paths:
            return False
        self.run_worker(self.attach_paths(paths), group="paste")
        return True

    async def attach_paths(self, paths):
        """Images as [Image #n], other files as @-mentions."""
        if self.prompt.text.lstrip().startswith(("!", "/")):
            quote = (lambda p: f'"{p}"' if " " in p else p) if os.name == "nt" else shlex.quote
            self.insert_pasted(" ".join(quote(p) for p in paths))
            return
        parts = []
        for path in paths:
            block = await asyncio.to_thread(attach.read_image, path)
            parts.append(self.add_image(block) if block else attach.mention(path, self.cwd))
        self.insert_pasted(" ".join(parts))

    async def paste_clipboard(self):
        kind, value = await attach.read_clipboard()
        if kind == "image":
            block = attach.image_block(value)
            if block is None:  # too big for an image block: a file Claude Code scales down itself
                path = await asyncio.to_thread(attach.save_paste, value)
                self.insert_pasted(attach.mention(path, self.cwd))
                self.footer.flash("Too big to send as an image; attached as a file to read", 3)
            else:
                self.insert_pasted(self.add_image(block))
        elif kind == "files":
            await self.attach_paths(value)
        elif kind == "text":
            if not self.paste_paths(value):
                self.prompt.insert(value)
        elif self.clipboard:  # no system clipboard to read: what the window copied itself
            self.prompt.insert(self.clipboard)
        else:
            self.footer.flash(value, 3)

    def add_image(self, block):
        """Keeps an image for the prompt and returns its [Image #n]. Numbered for the whole
        window, so a prompt brought back from the history or the queue still has it."""
        n = len(self.images) + 1
        self.images[n] = block
        return f"[Image #{n}]"

    def insert_pasted(self, text):
        row, col = self.prompt.cursor_location
        before = self.prompt.document.get_line(row)[:col]
        self.prompt.insert((" " if before and not before[-1].isspace() else "") + text + " ")
        self.prompt.focus()

    def on_text_area_changed(self, event):
        if event.text_area is not self.prompt:
            return
        text = self.prompt.text
        if text:
            self.set_finished(False)  # you're back at it: the tab's ✓ has been seen
        if self.history_index >= 0 and text != self.history[self.history_index]:
            self.history_index = -1  # typing after the arrows starts a new prompt
        self.prompt_bar.set_bash(text.startswith("!"))
        self.refresh_menu()

    def refresh_menu(self):
        """Show what matches the prompt as it is now (called again before using the menu,
        since a change can still be on its way when Enter arrives)."""
        text = self.prompt.text
        row, col = self.prompt.cursor_location
        before = self.prompt.document.get_line(row)[:col]
        if text == "?":
            self.menu.show("help", [])
            self.menu.display = True
            self.menu.update(shortcuts())
            return
        if re.fullmatch(r"/[\w:.-]*", text):
            self.menu.show("command", self.command_matches(text[1:]))
            return
        match = re.search(r"(?:^|\s)@([^\s]*)$", before)
        if match:
            self.menu.show("file", [(p, p, "") for p in self.file_index.search(match.group(1))])
            return
        self.menu.hide()

    def command_matches(self, query):
        q = query.lower()
        found = {}
        for name, description in LOCAL_COMMANDS.items():
            found[name] = description
        for name, command in self.commands.items():
            if name.startswith("__") or "(removed)" in (command.get("description") or ""):
                continue
            found.setdefault(name, command.get("description") or "")
        ranked = []
        for name, description in found.items():
            if name.startswith(q):
                ranked.append((0, len(name), name, description))
            elif q and q in name:
                ranked.append((1, len(name), name, description))
            elif q and q in description.lower():
                ranked.append((2, len(name), name, description))
        ranked.sort(key=(lambda r: r[2]) if not q else None)
        return [(name, f"/{name}", description) for _, _, name, description in ranked[:40]]

    def menu_accept(self, run):
        self.refresh_menu()
        if not self.menu.open or self.menu.kind not in ("command", "file"):
            return False
        value = self.menu.current()[0]
        if self.menu.kind == "command":
            self.menu.hide()
            if run:
                self.prompt.clear()
                self.prompt.post_message(self.prompt.Submitted(f"/{value}"))
            else:
                self.prompt.set_text(f"/{value} ")
            return True
        row, col = self.prompt.cursor_location
        line = self.prompt.document.get_line(row)
        start = line.rfind("@", 0, col)
        self.prompt.replace(f"@{value}" + ("" if value.endswith("/") else " "), (row, start), (row, col))
        if not value.endswith("/"):
            self.menu.hide()
        return True

    def menu_move(self, step):
        if not self.menu.open or self.menu.kind not in ("command", "file"):
            return False
        if self.menu.kind == "command" and not re.fullmatch(r"/[\w:.-]*", self.prompt.text):
            self.menu.hide()
            return False
        self.menu.move(step)
        return True

    def menu_close(self):
        if self.menu.display:
            self.menu.hide()
            return True
        return False

    def history_move(self, step):
        if not self.history:
            return False
        if self.history_index == -1:
            self.history_draft = self.prompt.text
        index = self.history_index + (1 if step < 0 else -1)
        if index < -1 or index >= len(self.history):
            return True
        self.history_index = index
        self.prompt.set_text(self.history_draft if index == -1 else self.history[index])
        self.menu.hide()
        return True

    # Commands -------------------------------------------------------------------------------

    async def slash(self, text):
        name, _, args = text[1:].partition(" ")
        name, args = name.lower(), args.strip()
        name = ALIASES.get(name, name)
        if name == "exit":
            await self.quit()
        elif name == "help":
            await self.show_help()
        elif name == "resume":
            await self.cmd_resume(args)
        elif name == "model" and not args:
            await self.cmd_model()
        elif name == "effort" and not args:
            await self.cmd_effort()
        elif name == "default-usage":
            await self.cmd_default_effort(args)
        elif name in SETTINGS_TABS and not (name == "config" and args):
            await self.show_dialog(SettingsPanel(SETTINGS_TABS[name]))
        elif name == "config":
            await self.cmd_config_set(args)
        elif name == "mcp" and not args:
            await self.show_dialog(McpPanel())
        elif name == "copy":
            await self.cmd_copy()
        elif name == "export":
            await self.cmd_export(args)
        elif name == "claude":
            await self.cmd_claude()
        elif name == "btw":
            self.cmd_btw(args)
        elif name == "benji":
            await self.cmd_benji(args)
        elif name == "manager":
            await self.cmd_manager(args)
        elif name == "manager-thread-limit":
            await self.cmd_thread_limit(args)
        elif name == "keepitgoin":
            await self.cmd_keep_going(args)
        elif name == "budget":
            await self.cmd_budget(args)
        elif name == "stop-at":
            await self.cmd_stop_at(args)
        elif name == "usage-plan":
            await self.cmd_usage_plan(args)
        elif name == "thinking-phrases":
            await self.cmd_thinking_phrases(args)
        elif name == "mute":
            await self.cmd_mute()
        elif name == "colour":
            await self.cmd_colour(args)
        elif name == "rename":
            await self.cmd_rename(args)
        elif name == "finished":
            await self.cmd_finished(args)
        elif name == "computer":
            await self.note(f"Running on {platform.node()} ({platform.system()} {platform.release()})")
        elif name == "tmux":
            await self.cmd_tmux()
        elif await extras.run_command(self, name, args):
            pass
        elif name in ONLY_IN_CLAUDE and name not in self.commands:
            await self.add(UserEntry(text))
            await self.add(NoticeEntry(notice(f"/{name} is one of regular Claude Code's own screens. Type /claude to "
                                              "open this conversation there, use it, then exit to come back.")))
        else:
            await self.run_engine_command(f"/{name}" + (f" {args}" if args else ""))

    async def run_engine_command(self, text):
        if not await self.ensure_engine():
            return
        await self.add(UserEntry(text))
        if text.split()[0] in ("/model", "/effort", "/fast", "/config", "/clear"):
            self.commands_pending = True
            if text.startswith("/model ") or text.startswith("/effort "):
                key, value = text[1:].split(" ", 1)
                if key == "model":
                    self.model_override = value.strip()
                else:
                    self.effort_override = value.strip()
        if not self.busy:
            self.begin_turn()
        try:
            await self.engine.send(text)
        except EngineError as e:
            await self.note(str(e), theme.ERROR)

    async def cmd_benji(self, args):
        """/benji settings (or /jarvis, its old name): the voice assistant's own settings, on a
        page of their own."""
        if args.lower() not in ("", "settings", "setting", "config"):
            self.footer.flash("Usage: /benji settings", 3)
            return
        self.menu.hide()
        panel = BenjiSettingsPanel()
        self.dialog, self.dialog_request = panel, None
        page = BenjiSettingsPage(panel)
        await self.push_screen(page)
        try:
            await panel.result
        finally:
            self.dialog = None
            if self.screen_stack and self.screen is page:  # not if the window is closing
                await self.pop_screen()
                self.prompt.focus()

    def cmd_btw(self, question):
        if not question:
            self.footer.flash("Usage: /btw <your question>", 3)
            return
        self.side_answer.show(question)
        self.run_worker(self.side_question(question), group="btw", exclusive=True)

    async def side_question(self, question):
        extra = ["--tools", "", "--strict-mcp-config",
                 "--append-system-prompt", (persona.PERSONA + "\n\n" if self.options.persona else "") + BTW_PROMPT]
        if self.session_id:
            extra += ["--resume", self.session_id, "--fork-session"]
        if self.model:
            extra += ["--model", self.model]
        if self.effort:
            extra += ["--effort", self.effort]
        try:
            answer = await self.claude_print(question, timeout=BTW_TIMEOUT, extra=extra)
        except EngineError as e:
            self.side_answer.show(question, f"Couldn't answer: {e}", error=True)
            return
        self.side_answer.show(question, answer or "(No answer)")

    def dismiss_side_answer(self):
        self.workers.cancel_group(self, "btw")
        self.side_answer.hide()

    async def cmd_manager(self, args):
        """/manager [what to do]: this conversation becomes the coordinator, with tools to hand
        tasks to worker Benjis shown on the right. /manager off stops them all."""
        if len(args) >= 2 and args[0] == args[-1] and args[0] in "\"'":
            args = args[1:-1].strip()
        if args.lower() == "off":
            await self.leave_manager()
            return
        if args.lower() in ("auto", "auto on", "auto off"):
            await self.cmd_auto_manager(args.lower().removeprefix("auto").strip())
            return
        if self.manager is None:
            if self.busy:
                await self.note("Benji is in the middle of something; try /manager once it's done.")
                return
            self.manager = Manager(self, self.manager_pane)
            self.manager_pane.display = True
            await self.stop_engine()  # again with the coordinator's prompt and tools
            await self.note("Project manager mode: Benji coordinates here and hands the work to threads on "
                            "the right. → on an empty prompt goes to them; /manager off stops them.")
            if not await self.start_engine(resume=self.session_id):
                return
        elif not args:
            self.show_threads()
            return
        if args:
            await self.send_prompt(args)

    async def cmd_auto_manager(self, value):
        """/manager auto [on|off]: whether Benji turns manager mode on by itself for a task
        that's worth it (saved; on unless turned off). No value toggles it."""
        self.auto_manager = {"on": True, "off": False}.get(value, not self.auto_manager)
        save_setting("manager_auto", None if self.auto_manager else False)
        await self.note("Benji turns project manager mode on by itself when a task is worth it. /manager auto off "
                        "stops that." if self.auto_manager else
                        "Benji won't turn project manager mode on by itself now. /manager auto on to undo.")
        if self.manager is None and not self.busy and self.engine is not None and self.engine.running:
            await self.stop_engine()  # again, with the tool for it or without
            await self.start_engine(resume=self.session_id)

    def mcp_handler(self, manager, window):
        """What answers the MCP servers the window hosts: the manager's (/manager), the window's own."""
        if manager is None:
            return self.handle_window_mcp if window else None

        async def handle(server_name, message):
            if server_name == AUTO_SERVER:
                return await self.handle_window_mcp(server_name, message)
            return await manager.handle_mcp(server_name, message)
        return handle

    def says(self):
        """Claude picks what Benji says aloud (spoken.py), unless nobody's watching (a local task)."""
        return not self.unattended

    def window_tools(self, thread=None):
        """The window's own tools: manager_mode outside manager mode (unless /manager auto is
        off), the conversations and usage plan ones, private/'s extras, and say. A /manager
        thread has say alone."""
        say = [spoken.TOOL] if self.says() else []
        if thread is not None:
            return say
        auto = AUTO_TOOLS if self.manager is None and self.auto_manager else []
        return auto + (recall.TOOLS if self.says() else []) + usageplan.TOOLS + extras.window_tools(self) + say

    async def handle_window_mcp(self, server_name, message, thread=None):
        """A JSON-RPC message to the window's own server (from a /manager thread's Claude Code, or
        the window's): manager_mode turns manager mode on once the turn ends; say leaves the line
        for the hook; private/'s extras answer their own tools."""
        method, message_id = message.get("method"), message.get("id")
        if message_id is None:
            return {"jsonrpc": "2.0", "id": None, "result": {}}
        if server_name != AUTO_SERVER:
            return {"jsonrpc": "2.0", "id": message_id, "error": {"code": -32601, "message": f"No server {server_name}"}}
        if method == "initialize":
            version = (message.get("params") or {}).get("protocolVersion") or "2025-06-18"
            result = {"protocolVersion": version, "capabilities": {"tools": {}},
                      "serverInfo": {"name": AUTO_SERVER, "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": self.window_tools(thread)}
        elif method == "tools/call":
            params = message.get("params") or {}
            args = params.get("arguments") or {}
            extra = None if thread is not None else await extras.call_tool(self, params.get("name"), args)
            if params.get("name") == "say" and self.says():
                mine = [] if self.manager is None else [t for t in self.manager.threads if t.parent is thread]
                text, failed = spoken.say(thread.session if thread is not None else self.session_id,
                                          args.get("kind"), args.get("line"),
                                          working=any(t.status in ("starting", "working", "paused") for t in mine))
            elif thread is not None:
                text, failed = f"No tool {params.get('name')}", True
            elif params.get("name") in recall.NAMES and self.says():
                text, failed = await recall.call(self, params.get("name"), args)
            elif params.get("name") in usageplan.NAMES:
                text, failed = await self.usage_plan_tool(params.get("name"), args)
            elif extra is not None:
                text, failed = extra
            elif params.get("name") != "manager_mode" or not self.auto_manager:
                text, failed = f"No tool {params.get('name')}", True
            elif self.manager is not None:
                text, failed = "Project manager mode is already on.", True
            else:
                self.auto_manager_reason = tools.one_line(str((params.get("arguments") or {}).get("reason") or ""), 120)
                text, failed = ("Project manager mode turns on when this turn ends. End your turn now with one short "
                                "line to the owner; the window then restarts you as the coordinator and sends you "
                                "a message to carry on with the task."), False
            result = {"content": [{"type": "text", "text": text}], "isError": failed}
        elif method == "ping":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": message_id, "error": {"code": -32601, "message": f"No method {method}"}}
        return {"jsonrpc": "2.0", "id": message_id, "result": result}

    async def open_pulled_up(self):
        """Benji found the conversation the owner asked for (open_conversation) and its turn is
        over: switch to it."""
        session_id, self.pull_up = self.pull_up, None
        if session_id is None or self.busy:
            return
        await self.switch_session(session_id)

    async def sync_conversations(self):
        """Copy this computer's conversations to hyde (recall.push), one copy at a time; asked
        again while copying, it copies again after."""
        if self.syncing:
            self.sync_again = True
            return
        self.syncing = True
        try:
            await recall.note_turn(self.session_id)
            while True:
                self.sync_again = False
                try:
                    await recall.push()
                except (RuntimeError, OSError) as e:  # hyde's off or out of reach: next turn, then
                    self.sync_error = str(e)
                    return
                self.sync_error = None
                if not self.sync_again:
                    return
        finally:
            self.syncing = False

    async def enter_auto_manager(self):
        """Benji asked for manager mode and its turn is over: turn it on, and send it back to
        the task as the coordinator."""
        reason, self.auto_manager_reason = self.auto_manager_reason, None
        if self.manager is not None or self.busy:
            return
        await self.note("Benji turned project manager mode on for this" + (f": {reason}" if reason else "") + ".")
        await self.cmd_manager("")
        if self.manager is not None and self.engine is not None and self.engine.running:
            message_uuid = str(uuid.uuid4())
            self.updates.add(message_uuid)  # shown as a line, not as a message of yours
            try:
                if self.hold_work():  # with what you send next, or at the reset
                    self.updates.discard(message_uuid)
                    self.pending_context.append(AUTO_MANAGER_CONTINUE)
                else:
                    await self.engine.send(AUTO_MANAGER_CONTINUE, message_uuid)
            except EngineError as e:
                self.updates.discard(message_uuid)
                await self.note(str(e), theme.ERROR)

    async def cmd_thread_limit(self, args):
        """/manager-thread-limit [n]: how many /manager threads may work at once, counting
        every level (saved, for new windows too)."""
        if not args:
            await self.note(f"Up to {self.thread_limit} /manager threads work at once, counting every level. "
                            f"/manager-thread-limit <n> changes it (default {THREAD_LIMIT}).")
            return
        value = THREAD_LIMIT if args.lower() == "default" else int(args) if args.isdigit() else 0
        if not 1 <= value <= MAX_THREAD_LIMIT:
            self.footer.flash(f"Usage: /manager-thread-limit <1 to {MAX_THREAD_LIMIT}|default>", 3)
            return
        self.thread_limit = value
        save_setting("manager_thread_limit", None if value == THREAD_LIMIT else value)
        await self.note(f"Up to {value} /manager thread{'s' if value != 1 else ''} work at once now, "
                        "counting every level.")

    async def leave_manager(self):
        if self.manager is None:
            self.footer.flash("Project manager mode isn't on")
            return
        await self.stop_turn()
        await self.close_manager()
        if self.session_id:  # a plain conversation again: its threads aren't kept for it
            sessions.save_manager(self.session_id, [])
        await self.stop_engine()
        await self.start_engine(resume=self.session_id)
        await self.note("Project manager mode is off; its threads are stopped.")

    async def close_manager(self):
        """Stop the threads and close the pane; what was saved of them stays."""
        if self.manager is not None:
            manager, self.manager = self.manager, None
            await manager.close()
            self.manager_pane.display = False

    async def reopen_manager(self, session_id):
        """A conversation that was in manager mode: its threads back on the right as they were,
        each picked up again when it's next messaged. Call before the coordinator starts."""
        saved = await asyncio.to_thread(sessions.load_manager, session_id)
        if not saved:
            return
        self.manager = Manager(self, self.manager_pane)
        self.manager_pane.display = True
        await self.manager.restore(saved)
        count = len(self.manager.threads)
        await self.note(f"Project manager mode, with its {count} thread{'s' if count != 1 else ''} on the right. "
                        "→ on an empty prompt goes to them; /manager off stops them.")

    def show_threads(self):
        """Right arrow on an empty prompt in manager mode: the threads."""
        if self.manager is None or self.dialog is not None or self.menu.display:
            return False
        self.manager_pane.focus_list()
        return True

    async def send_update(self, text):
        """News from a /manager thread for the coordinator: shown as a line in the transcript
        when Claude Code takes it in, not as a message of yours."""
        if self.manager is None or self.engine is None or not self.engine.running:
            return
        if self.halted or self.hold_work():  # stopped: it goes with the next message instead
            self.pending_context.append(text)
            return
        if self.budget is not None:
            text += "\n\n" + self.budget.context()
        message_uuid = str(uuid.uuid4())
        self.updates.add(message_uuid)
        self.update_texts[message_uuid] = text
        try:
            await self.engine.send(text, message_uuid)
        except EngineError as e:
            self.updates.discard(message_uuid)
            self.update_texts.pop(message_uuid, None)
            await self.note(str(e), theme.ERROR)

    async def show_help(self):
        await self.add(UserEntry("/help"))
        local = [Text.assemble((f"/{name}", f"bold {theme.ACCENT}"), "  ", (d, theme.DIM))
                 for name, d in LOCAL_COMMANDS.items()]
        engine = [n for n, c in self.commands.items() if not n.startswith("__") and n not in LOCAL_COMMANDS]
        rows = [Text(f"Benji {__version__}, with Claude Code v{self.info.get('claude_code_version', '?')} "
                     "doing the work underneath.", style="bold"), Text(""),
                Text("Shortcuts", style=f"bold {theme.ACCENT}"), shortcuts(), Text(""),
                Text("Benji's commands", style=f"bold {theme.ACCENT}"), *local, Text(""),
                Text("Claude Code's commands and skills (type / to see them with descriptions)",
                     style=f"bold {theme.ACCENT}"),
                Text("  ".join(f"/{n}" for n in sorted(engine)), style=theme.DIM)]
        await self.add(NoticeEntry(tools.block(rows)))

    async def pick_session(self, everywhere=False, new=False, keep=False):
        """A conversation to resume: from this folder, or (everywhere) from any folder. With
        new, typing starts a new one instead, returned as ("new", prompt); ctrl+f searches.
        keep: once one is picked, the page stays up until close_page (see show_page)."""
        if everywhere:
            found = await asyncio.to_thread(sessions.list_all_sessions)
        else:
            found = sessions.list_sessions(self.cwd)
        if not found and not new:
            await self.note("No earlier conversations." if everywhere else "No earlier conversations in this folder.")
            return None

        def about(s):
            parts = [sessions.time_ago(s.modified), f"{s.prompts} prompt{'s' if s.prompts != 1 else ''}"]
            if everywhere and s.cwd:
                parts.append(tools.short_path(s.cwd, None))
            if s.branch:
                parts.append(f"⎇ {s.branch}")
            return " · ".join(parts)

        items = [(s.id, tools.one_line(f"Manager mode · {s.title}" if s.manager else s.title, 70), about(s))
                 for s in found]
        finished = {s.id for s in found if s.finished}  # a ✓ where the number goes
        title = f"Resume a conversation ({len(found)}, every folder)" if everywhere else "Resume a conversation"
        if new:
            title = title.replace("Resume a conversation", "Conversations", 1)
            picker = Picker(title, items, new_text="Type to start a new conversation…",
                            open_on_right=True, marked=finished)
        else:
            picker = Picker(title, items, open_on_right=True, marked=finished,
                            hint="Type to filter · ↑↓ to scroll · Enter or → to pick · Esc to cancel")
        return await self.show_page(picker, keep=keep)

    async def show_page(self, picker, keep=False):
        """A list of conversations, on a page of its own in place of this one. With keep, the
        page stays up once something is picked, covering the window while it switches to that
        conversation (so the old one, a blank transcript and the new one drawn in parts never
        show), until close_page takes it away."""
        self.menu.hide()
        self.dialog, self.dialog_request = picker, None
        page = SessionsPage(picker)
        await self.push_screen(page)
        self.page = page
        picked = None
        try:
            picked = await picker.result
            return picked
        finally:
            self.dialog = None
            if not (keep and picked):
                await self.close_page()

    async def close_page(self):
        """Take the page of conversations away (if it's up), showing the window again, at the
        end of what's in it."""
        page, self.page = self.page, None
        if page is None or not self.screen_stack or self.screen is not page:  # closing, or gone
            return
        following = self.transcript.max_scroll_y > 0 or self.transcript.is_anchored
        with self.batch_update():
            await self.pop_screen()
            if following:
                self.transcript.scroll_end(animate=False, immediate=True)
        self.prompt.focus()

    def show_all_sessions(self):
        """Left arrow on an empty prompt: every saved conversation, from every folder."""
        if self.dialog is not None or self.menu.display or self.prompt.text:
            return False
        self.submissions.put_nowait((self.cmd_all_sessions, False))
        return True

    async def cmd_all_sessions(self):
        picked = await self.pick_session(everywhere=True, new=True, keep=True)
        try:
            if isinstance(picked, tuple):
                await self.new_session(picked[1])
            elif picked:
                await self.switch_session(picked)
        finally:
            await self.close_page()

    async def new_session(self, text):
        """A new conversation, in this folder, started with text."""
        await self.stop_engine(wait=False)
        await self.close_manager()
        await self.clear_transcript()
        await self.close_page()
        self.set_tab_title(None)
        self.history_index = -1
        if text in self.history:
            self.history.remove(text)
        self.history.insert(0, text)
        sessions.add_history(text, self.cwd, None)
        if await self.start_engine():
            await self.submit(text)

    async def cmd_finished(self, args):
        """/finished: mark this conversation done, shown so in the list; /finished off undoes it."""
        if not self.session_id:
            await self.note("There's no conversation to mark yet.")
            return
        undo = args.strip().lower() in ("off", "undo", "no")
        await asyncio.to_thread(sessions.set_finished, self.session_id, not undo)
        await self.note("This conversation is no longer marked finished." if undo else
                        "Marked this conversation as finished: the list of conversations shows it so. "
                        "/finished off undoes it.")

    async def cmd_resume(self, args):
        session_id = args or await self.pick_session(keep=True)
        try:
            if session_id:
                await self.switch_session(session_id)
        finally:
            await self.close_page()

    async def switch_session(self, session_id):
        path = sessions.find_session(self.cwd, session_id)
        if not path:
            await self.note(f"No conversation {session_id} found.", theme.ERROR)
            return
        # Another conversation: the old Claude Code can finish exiting while this one is drawn.
        await self.stop_engine(wait=os.path.basename(path)[:-6] == self.session_id)
        await self.close_manager()
        await self.clear_transcript()
        cwd = sessions.summarize(path)[4]
        if cwd and cwd != self.cwd and os.path.isdir(cwd):
            self.change_dir(cwd)  # Claude Code resumes a conversation from the folder it ran in
            await self.note(f"Now in {tools.short_path(cwd, None)}")
        await self.show_history(path)
        await self.reopen_manager(os.path.basename(path)[:-6])
        self.set_tab_title(None)
        await self.close_page()  # it's all there: show it (the page covered it till now)
        if await self.start_engine(resume=os.path.basename(path)[:-6]):
            self.name_conversation()
        self.call_after_refresh(memtrim.trim)  # the old conversation's memory, back to the system

    def change_dir(self, cwd):
        """Move the window to another folder: a conversation from there is being resumed."""
        self.cwd = cwd
        os.chdir(cwd)
        self.file_index = files.FileIndex(cwd)
        self.run_worker(self.file_index.load(), group="files")
        self.branch = git_branch(cwd)
        self.banner.set_info(cwd=tools.short_path(cwd, None), branch=self.branch)
        self.history = sessions.read_history(cwd)
        self.history_index = -1

    def name_conversation(self):
        """Put what this conversation is about in the terminal tab, once per conversation."""
        if self.session_id and self.titled != self.session_id:
            self.titled = self.session_id
            self.run_worker(self.find_title(self.session_id), group="title")

    async def find_title(self, session_id):
        path = sessions.find_session(self.cwd, session_id)
        if not path:
            return
        title = await asyncio.to_thread(sessions.saved_title, path)
        if self.pending_name:  # --name: this, as /rename would save it
            name, self.pending_name = tools.one_line(self.pending_name, 60), None
            if title != name:
                try:
                    await asyncio.to_thread(sessions.add_title, path, session_id, name, True)
                except OSError:
                    pass
            title = name
        if not title:
            first = (await asyncio.to_thread(sessions.summarize, path))[0]
            if first == "(no prompt)":
                self.titled = None  # nothing to go on yet: try again after the next turn
                return
            try:
                answer = await self.claude_print(TITLE_PROMPT.format(first[:2000]), extra=TITLE_ARGS)
            except EngineError:
                return
            title = tools.one_line(answer.strip().strip('"\'*#').rstrip("."), 60)
            if not title or session_id != self.session_id:
                return
            try:
                await asyncio.to_thread(sessions.add_title, path, session_id, title)
            except OSError:
                pass
        if session_id == self.session_id:
            self.set_tab_title(title)

    def set_tab_title(self, title):
        """The terminal tab's title: the conversation's, or Benji (None) for a new one."""
        self.tab_title = title
        if title is None:
            self.titled = None
        self.show_tab_title()

    def set_finished(self, finished):
        if finished != self.finished:
            self.finished = finished
            self.show_tab_title()

    def show_tab_title(self):
        clean = re.sub(r"[\x00-\x1f\x7f]", "", ("✓ " if self.finished else "") + (self.tab_title or "Benji"))
        self.title_shown = clean
        driver = getattr(self, "_driver", None)
        if sys.stdout.isatty():
            if driver is not None:
                driver.write(f"\033]0;{clean}\007")
            console_title(clean)

    async def show_history(self, path):
        messages = sessions.load_conversation(path)
        if len(messages) > HISTORY_LIMIT:
            skipped = len(messages) - HISTORY_LIMIT
            messages = messages[-HISTORY_LIMIT:]
            await self.note(f"… {skipped} earlier records not shown (they're still in the conversation)")
        # Build every entry first and mount them together: one layout instead of hundreds.
        self.batch = []
        try:
            for msg in messages:
                if msg["type"] == "assistant":
                    await self.on_assistant(msg)
                elif msg["type"] == "user":
                    await self.on_user(msg)
                elif msg["type"] == "system":
                    await self.on_system(msg)
            for entry in self.tools.values():
                if entry.state == "running":
                    entry.mark("done")
        finally:
            batch, self.batch = self.batch, None
        await self.transcript.add_entries(batch)
        if self.page is not None and self.transcript.entries():
            self.transcript.anchor()  # it comes into view at the end (close_page)
        self.transcript.scroll_end(animate=False)

    async def cmd_model(self):
        items = [(m["value"], m.get("displayName") or m["value"], m.get("description", ""))
                 for m in self.models]
        value = await self.show_dialog(Picker("Choose a model", items))
        if value:
            await self.run_engine_command(f"/model {value}")

    def effort_levels(self):
        for m in self.models:
            if m.get("resolvedModel") == self.model and m.get("supportedEffortLevels"):
                return m["supportedEffortLevels"]
        return EFFORT_LEVELS

    async def cmd_effort(self):
        items = [(level, level + ("  (current)" if level == self.effort else ""), EFFORT_ABOUT.get(level, ""))
                 for level in self.effort_levels()]
        value = await self.show_dialog(Picker("Choose an effort level", items))
        if value:
            await self.run_engine_command(f"/effort {value}")

    async def cmd_default_effort(self, args):
        """/default-usage: the effort new windows start with (saved; --effort still overrides
        it), and this window's too."""
        saved = load_setting("default_effort", None)
        value = args.lower()
        if not value:
            items = [(level, level + ("  (default)" if level == saved else ""), EFFORT_ABOUT.get(level, ""))
                     for level in EFFORT_LEVELS]  # every level: a new window may be on another model
            items.append(("off", "off" + ("" if saved else "  (default)"), "Whatever Claude Code itself starts on"))
            value = await self.show_dialog(Picker("Choose the effort new windows start with", items))
            if not value:
                return
        if value not in EFFORT_LEVELS + ["off"]:
            self.footer.flash(f"Usage: /default-usage <{'|'.join(EFFORT_LEVELS)}|off>", 3)
            return
        save_setting("default_effort", None if value == "off" else value)
        if value == "off":
            await self.note("New windows start on Claude Code's own effort level.")
            return
        await self.note(f"New windows start on {value} effort.")
        if value != self.effort and value in self.effort_levels():
            await self.run_engine_command(f"/effort {value}")

    # Data for the menus (panels.py) -------------------------------------------------------------

    async def claude_print(self, prompt, timeout=60, extra=()):
        """Run one command in a separate, unsaved Claude Code (`claude -p ... --no-session-
        persistence`), so it never lands in the conversation; returns what it printed."""
        argv = claude_command(self.options.engine_command) + ["-p", prompt, "--no-session-persistence", *extra]
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=self.cwd, env=clean_environment(), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **DETACHED)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            raise EngineError("Claude Code took too long") from None
        finally:
            if proc.returncode is None:  # timed out, or a /btw dismissed before its answer came
                await reap(proc)
        text = out.decode(errors="replace").strip()
        if proc.returncode and not text:
            raise EngineError(err.decode(errors="replace").strip()[-300:] or f"exit code {proc.returncode}")
        return text

    def live_engine(self):
        if self.engine is None or not self.engine.running:
            raise EngineError("Claude Code isn't running")
        return self.engine

    def pretty_model(self, model):
        for m in self.models:
            if m.get("value") != "default" and m.get("resolvedModel") == model:
                return m.get("displayName") or pretty_model(model)
        return pretty_model(model)

    def mcp_summary(self, servers):
        counts = {}
        for server in servers:
            counts[server.get("status")] = counts.get(server.get("status"), 0) + 1
        parts = []
        for status, words in (("connected", "connected"), ("needs-auth", "need auth"), ("failed", "failed"),
                              ("pending", "connecting"), ("disabled", "disabled")):
            if counts.get(status):
                parts.append(f"{counts[status]} {words}")
        if parts:
            return ", ".join(parts) + " · /mcp"
        return "connecting… · /mcp" if time.monotonic() - self.engine_started < 30 else "none"

    async def panel_status(self):
        status = await self.live_engine().request("get_status", timeout=15)
        rows = []
        for group in status.get("sections") or []:
            for row in group.get("rows") or []:
                label, value = row.get("label"), row.get("value", "")
                if not label or label == "Peer address":
                    continue
                if label == "Model":
                    value = " · ".join(x for x in (self.model_label() or value,
                                                   self.effort and f"{self.effort} effort") if x)
                rows.append((label, value))
                if label == "Version":
                    rows.append(("Benji", f"{__version__} (this window)"))
                if label == "Session ID" and self.session_id:
                    path = sessions.find_session(self.cwd, self.session_id)
                    if path:
                        title = sessions.summarize(path)[0]
                        rows.insert(len(rows) - 1, ("Session name", tools.one_line(title, 70)))
        try:
            servers = await self.panel_mcp()
        except EngineError:
            servers = self.mcp_servers
        rows.append(("MCP servers", self.mcp_summary(servers)))
        rows.append(("Permission mode", theme.MODE_LOOK.get(self.mode, ("", self.mode, ""))[1] or "default"))
        return rows

    async def panel_usage(self):
        engine = self.live_engine()
        data = await engine.request("get_usage", timeout=90)
        try:
            data["cost_text"] = (await engine.request("get_session_cost", timeout=15)).get("text")
        except EngineError:
            pass
        try:
            data["api_cost"] = stats.api_costs(await self.panel_stats())
        except Exception:
            pass  # the stats are a nicety on this page
        return data

    async def panel_config(self):
        if self.config_options is None:
            self.config_options = config_items.parse_options(await self.claude_print("/config"))
        settings = {}
        if self.engine is not None and self.engine.running:
            settings = (await self.engine.request("get_settings", timeout=15)).get("effective") or {}
        try:
            with open(os.path.expanduser("~/.claude.json")) as f:
                global_config = json.load(f)
        except (OSError, ValueError):
            global_config = {}
        return config_items.build(self.config_options, settings, global_config)

    async def panel_set_config(self, item_id, value):
        said = await self.claude_print(f"/config {item_id}={value}")
        if item_id == "model" and self.engine is not None and self.engine.running:
            self.model_override = None if value == "default" else value
            try:
                await self.engine.request("set_model", model=self.model_override)
            except EngineError:
                pass
        await asyncio.sleep(0.6)  # Claude Code notices the settings file change by then
        await self.refresh_settings()
        return said.strip().splitlines()[-1] if said.strip() else ""

    async def panel_stats(self):
        when, cached = self.stats_cache
        if cached is None or time.monotonic() - when > 60:
            cached = await asyncio.to_thread(stats.load)
            self.stats_cache = (time.monotonic(), cached)
        return cached

    async def panel_mcp(self):
        servers = []
        if self.engine is not None and self.engine.running:
            servers = (await self.engine.request("mcp_status", timeout=20)).get("mcpServers") or []
        if not servers:  # they connect with the first message; until then, what init said
            servers = [dict(s) for s in self.mcp_servers]
        return servers

    async def panel_mcp_action(self, name, action):
        engine = self.live_engine()
        if action == "reconnect":
            await engine.request("mcp_reconnect", serverName=name, timeout=90)
            return f"Reconnected {name}"
        if action in ("enable", "disable"):
            await engine.request("mcp_toggle", serverName=name, enabled=action == "enable", timeout=30)
            return f"{action.capitalize()}d {name}"
        if action == "clear-auth":
            await engine.request("mcp_clear_auth", serverName=name, timeout=30)
            return f"Cleared {name}'s sign-in"
        return ""

    def fill_prompt(self, text):
        self.prompt.set_text(text)
        self.footer.flash("The fix is in the prompt: Enter sends it", 4)

    async def cmd_config_set(self, args):
        await self.add(UserEntry(f"/config {args}"))
        try:
            said = await self.claude_print(f"/config {args}")
        except EngineError as e:
            await self.add(NoticeEntry(notice(str(e), theme.ERROR)))
            return
        await self.add(NoticeEntry(self.command_output(said or "Done")))
        self.run_worker(self.refresh_settings(), group="settings")

    async def cmd_copy(self):
        replies = [e for e in self.transcript.all_entries() if isinstance(e, AssistantEntry)]
        if not replies:
            self.footer.flash("Nothing to copy yet")
            return
        self.copy_text(replies[-1].text)
        self.footer.flash("Copied Benji's last reply")

    async def cmd_export(self, args):
        name = args or time.strftime("benji-%Y-%m-%d-%H%M.txt")
        path = os.path.join(self.cwd, os.path.expanduser(name))
        text = "\n\n".join(p for p in (e.plain() for e in self.transcript.all_entries() if isinstance(e, Entry)) if p)
        try:
            with open(path, "w") as f:
                f.write(text + "\n")
        except OSError as e:
            await self.note(f"Couldn't save: {e}", theme.ERROR)
            return
        await self.note(f"Saved this conversation to {tools.short_path(path, self.cwd)}")

    async def cmd_claude(self):
        session_id = self.session_id
        await self.stop_engine()
        argv = [claude_path()] + (["--resume", session_id] if session_id else [])
        env = clean_environment()
        started = time.time()
        with self.hand_over():
            print("\nOpening this conversation in regular Claude Code. Exit it (/exit) to come back to Benji.\n",
                  flush=True)
            subprocess.run(argv, cwd=self.cwd, env=env)
        self.set_tab_title(self.tab_title)  # Claude Code titled the tab its own way
        if not session_id:
            recent = [s for s in sessions.list_sessions(self.cwd, limit=1) if s.modified >= started]
            session_id = recent[0].id if recent else None
        await self.clear_transcript()
        if session_id:
            path = sessions.find_session(self.cwd, session_id)
            if path:
                await self.show_history(path)
        await self.start_engine(resume=session_id)

    async def run_shell(self, command):
        if not command:
            return
        await self.add(UserEntry(command, "!", f"bold {theme.BASH_MODE}"))
        env = clean_environment()
        proc = await asyncio.create_subprocess_shell(command, cwd=self.cwd, env=env,
                                                     stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), 600)
        except asyncio.TimeoutError:
            out, err = b"", b"Timed out after 10 minutes"
        finally:
            if proc.returncode is None:  # timed out, or the window closed while it ran
                await reap(proc)
        out, err = out.decode(errors="replace"), err.decode(errors="replace")
        data = {"stdout": out, "stderr": err}
        await self.add(NoticeEntry(draw=lambda verbose: tools.shell_output(out, data, verbose), verbose=self.verbose))
        self.pending_context.append(f"<bash-input>{command}</bash-input>\n<bash-stdout>{out[-30000:]}</bash-stdout>"
                                    f"<bash-stderr>{err[-5000:]}</bash-stderr>")

    # Actions --------------------------------------------------------------------------------

    def action_ctrl_c(self):
        selected = self.screen.get_selected_text()
        if not selected and self.prompt.has_focus and self.prompt.selected_text:
            self.copy_text(self.prompt.selected_text)
            self.footer.flash("Copied")
            return
        if selected:
            self.copy_text(selected)
            self.screen.clear_selection()
            self.footer.flash("Copied")
            return
        if self.dialog is not None:
            self.dialog.finish(None)
            return
        if self.manager_pane.has_focus_within:
            self.manager_pane.ctrl_c()
            return
        if self.prompt.text:
            self.prompt.clear()
            return
        if self.busy:
            self.run_worker(self.interrupt(), group="interrupt")
            return
        self.press_to_exit("Ctrl-C")

    def action_ctrl_d(self):
        self.press_to_exit("Ctrl-D")

    def press_to_exit(self, key):
        now = time.monotonic()
        if now - self.last_exit_press < 1.5:
            self.run_worker(self.quit(), group="quit")
        else:
            self.last_exit_press = now
            self.footer.flash(f"Press {key} again to exit")

    def action_escape(self):
        if self.dialog is not None:
            self.dialog.finish(None)
            return
        if self.menu.display:
            self.menu.hide()
            return
        if self.side_answer.display:
            self.dismiss_side_answer()
            return
        if self.busy:
            self.run_worker(self.interrupt(), group="interrupt")
            return
        if self.reply and not self.prompt.text:
            self.set_reply(None)
            return
        if self.prompt.text:
            now = time.monotonic()
            if now - self.last_escape < 0.8:
                self.prompt.clear()
            else:
                self.footer.flash("Esc again to clear", 0.8)
            self.last_escape = now

    def action_cycle_mode(self):
        if isinstance(self.dialog, (SettingsPanel, BenjiSettingsPanel)):
            self.dialog.press("shift+tab", None)
            self.dialog.redraw()
            return
        if self.dialog is not None or self.manager_pane.has_focus_within:
            return
        modes = theme.MODES
        mode = modes[(modes.index(self.mode) + 1) % len(modes)] if self.mode in modes else "default"
        self.set_mode(mode)
        if self.engine and self.engine.running:
            self.run_worker(self.send_mode(mode), group="mode")

    async def send_mode(self, mode):
        try:
            await self.engine.request("set_permission_mode", mode=mode)
        except EngineError as e:
            await self.note(f"Couldn't switch mode: {e}", theme.ERROR)

    def action_toggle_verbose(self):
        self.verbose = not self.verbose
        transcripts = [self.transcript] + [t.view.transcript for t in (self.manager.threads if self.manager else [])]
        with self.batch_update():
            for entry in (e for transcript in transcripts for e in transcript.children):
                if isinstance(entry, (ToolEntry, ThinkingEntry, NoticeEntry)):
                    entry.set_verbose(self.verbose)
                if entry.has_class("quiet"):
                    entry.display = self.verbose
        self.footer.flash("Showing details (ctrl+o to hide)" if self.verbose else "Details hidden")

    def action_toggle_tasks(self):
        if self.busy:
            self.show_tasks = not self.show_tasks
        else:
            self.show_tasks_idle = not self.show_tasks_idle
            self.show_tasks = True
            if not self.task_list():
                self.footer.flash("No tasks")
        self.refresh_tasks()

    def action_scroll_bottom(self):
        self.unjump()
        self.transcript.scroll_end(animate=False)

    def jump_to_prompt(self, step):
        """alt+up (step -1) and alt+down (step 1): scroll to the previous or next of your messages.
        alt+up starts from the last one and alt+down from the first; going past the last is back
        to the end of the conversation."""
        prompts = [e for e in self.transcript.children if isinstance(e, UserEntry) and e.display]
        earlier = [e for e in self.transcript.stash if isinstance(e, UserEntry) and e.display]
        if not prompts and not earlier:
            self.footer.flash("No messages of yours yet")
            return
        if self.jumped in prompts:
            index = prompts.index(self.jumped) + step
        else:
            index = len(prompts) - 1 if step < 0 else 0
        self.unjump()
        if index >= len(prompts):
            self.transcript.scroll_end(animate=False)
            return
        if index < 0 and earlier:  # put away at the top: bring it back first
            self.run_worker(self.jump_back_to(earlier[-1]), group="jump")
            return
        if index < 0:
            index = 0
            self.footer.flash("That's your first message")
        self.jumped = prompts[index]
        self.jumped.add_class("picked")
        self.transcript.scroll_to_widget(self.jumped, top=True, animate=False)

    async def jump_back_to(self, entry):
        entry = await self.transcript.reveal(entry)
        self.unjump()
        self.jumped = entry
        entry.add_class("picked")
        self.call_after_refresh(self.transcript.scroll_to_widget, entry, top=True, animate=False)

    def reply_to_selection(self):
        """ctrl+r: the next prompt replies to the text highlighted in the conversation."""
        selected = (self.screen.get_selected_text() or "").strip()
        if not selected:
            self.footer.flash("Highlight some text to reply to it")
            return
        self.screen.clear_selection()
        self.set_reply(selected)
        self.prompt.focus()

    def search(self, text):
        """The entries with text in them (any case), newest on show."""
        query = text.strip().lower()
        self.show_found(None)
        self.found = [e for e in self.transcript.all_entries()
                      if query and isinstance(e, Entry) and (e.display or folded(e))
                      and query in e.plain().lower()]
        if self.found:
            self.show_found(len(self.found) - 1)
        self.search_bar.set_count("" if not query else "No matches" if not self.found else self.found_count())

    def found_count(self):
        return f"{self.found_index + 1} of {len(self.found)} · ↑↓ · esc"

    def show_found(self, index):
        if 0 <= self.found_index < len(self.found):
            self.found[self.found_index].remove_class("found")
        self.found_index = -1 if index is None else index
        if index is not None:
            entry = self.found[index] = self.transcript.current(self.found[index])
            if self.transcript.put_away(entry):  # at the top, out of the transcript: bring it back first
                self.run_worker(self.reveal_found(self.found, index), group="found")
                return
            entry.add_class("found")
            if not entry.display and folded(entry):  # folded into its run's line
                entry.run.open()
                self.call_after_refresh(self.transcript.scroll_to_widget, entry, top=True, animate=False)
            else:
                self.transcript.scroll_to_widget(entry, top=True, animate=False)

    async def reveal_found(self, found, index):
        await self.transcript.reveal(found[index])
        if found is self.found and self.found_index == index:  # still the one on show
            self.show_found(index)
            self.call_after_refresh(self.transcript.scroll_to_widget, self.found[index], top=True, animate=False)

    def on_search_bar_changed(self, event):
        self.search(event.text)

    def on_search_bar_step(self, event):
        if self.found:  # around from the oldest to the newest, and back
            self.show_found((self.found_index + event.step) % len(self.found))
            self.search_bar.set_count(self.found_count())

    def on_search_bar_closed(self, event):
        self.show_found(None)
        self.found = []
        self.search_bar.close()
        self.prompt.focus()

    def set_reply(self, quoted):
        self.reply = quoted
        self.prompt_bar.set_reply(quoted)

    def unjump(self):
        if self.jumped is not None:
            self.jumped.remove_class("picked")
            self.jumped = None

    def action_page(self, direction):
        if isinstance(self.dialog, Picker):
            self.dialog.dialog_key("pageup" if direction < 0 else "pagedown")
            self.dialog.redraw()
            return
        if isinstance(self.dialog, BenjiSettingsPanel):
            self.dialog.press("pageup" if direction < 0 else "pagedown", None)
            self.dialog.redraw()
            return
        opened = self.manager_pane.opened
        transcript = opened.view.transcript if opened and self.manager_pane.has_focus_within else self.transcript
        if direction < 0:
            transcript.scroll_page_up()
        else:
            transcript.scroll_page_down()

    def action_external_editor(self):
        editor = (os.environ.get("VISUAL") or os.environ.get("EDITOR") or shutil.which("nano")
                  or ("notepad" if os.name == "nt" else "vi"))
        with tempfile.NamedTemporaryFile("w+", suffix=".md", delete=False) as f:
            f.write(self.prompt.text)
            path = f.name
        try:
            with self.hand_over():
                subprocess.run([*editor.split(), path])
            with open(path) as f:
                self.prompt.set_text(f.read().rstrip("\n"))
        finally:
            os.unlink(path)
        self.prompt.focus()

    @contextmanager
    def hand_over(self):
        """suspend(): the terminal goes to another program (/claude, ctrl+g), which the watchdog
        doesn't count as the window being stuck."""
        self.watchdog.paused = True
        try:
            with self.suspend():
                yield
        finally:
            self.watchdog.paused = False
            self.watchdog.beat()

    def redraw_all(self):
        """The terminal has caught up after some of what was drawn was left out (watchdog.py):
        draw the whole screen again."""
        self.screen.refresh()
        self.refresh(layout=True)

    def recovered(self, took):
        log = watchdog.LOG.replace(os.path.expanduser("~"), "~", 1)
        self.footer.flash(f"Benji was stuck for {took:.0f}s · what it was doing is in {log}", 8)

    async def quit(self):
        if self.manager is not None:
            await self.manager.close()
        await self.stop_engine()
        if self.engines_stopping:
            await asyncio.gather(*self.engines_stopping, return_exceptions=True)
        self.exit(self.session_id)

    async def on_unmount(self):
        self.watchdog.stop()
        presence.clear()
        if self.muted:  # the next window starts unmuted
            try:
                self.set_muted(False)
            except OSError:
                pass
        if self.manager is not None:  # the window closed some other way
            await asyncio.gather(*(t.close() for t in self.manager.threads), return_exceptions=True)
        if self.engine is not None:
            engine, self.engine = self.engine, None
            await engine.stop()

    # Transcript -----------------------------------------------------------------------------

    async def add(self, widget):
        # A reply's Markdown ends in a blank line of its own, so what follows it needs no gap.
        # (Trimming that line with :last-child instead makes Textual restyle every block of
        # every reply on each mount.)
        shown = [w for w in (self.batch if self.batch else self.transcript.children) if not w.has_class("quiet")]
        previous = shown[-1] if shown else None
        if isinstance(previous, AssistantEntry):
            widget.add_class("after-reply")
        self.runs.add(widget)
        if self.batch is not None:
            self.batch.append(widget)
        else:
            await self.transcript.add_entry(widget)
        return widget

    async def note(self, text, style=theme.DIM):
        await self.add(NoticeEntry(notice(text, style), attached=False))

    async def clear_transcript(self):
        # Forget what's put away first: scrolling to the top as it empties would bring it back.
        self.transcript.forget()
        # One removal for the lot: one at a time, a long conversation took half a second.
        await self.transcript.remove_children([c for c in self.transcript.children if not isinstance(c, Banner)])
        self.tools.clear()
        self.runs.clear()
        self.agent_of.clear()
        self.blocks.clear()
        self.waiting.clear()
        self.todos, self.tasks = [], {}
        self.sent.clear()
        self.updates.clear()
        self.show_queued()
        self.jumped = None
        self.context_pct = None
        self.transcript.anchor(False)
        self.transcript.scroll_home(animate=False)
        self.refresh_tasks()
        self.update_footer()
