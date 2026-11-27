"""The line Jarvis speaks when this window's Claude finishes or needs the owner.

Claude picks it with the window's own tool, mcp__window__say(kind, line). The window checks it
(clean) and leaves it in a file for the hook (~/jarvis/deploy/claude-hook.py), named for the
Claude Code session so a coordinator, its threads and other windows never share one. The hook
checks it again, says it once and deletes it. Without a line the hook says its usual one.
"""

import os
import re

DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "jarvis-claude", "say")
KINDS = ("done", "need")  # done: the turn is ending; need: a question, plan or permission waits on the owner
MAX_CHARS, MAX_WORDS = 80, 12

PROMPT = ("After real work, call mcp__window__say(kind=done) before your final reply; before a question, plan "
          "or tool call that waits on the owner, call it alone first with kind=need.")
TOOL = {"name": "say", "_meta": {"anthropic/alwaysLoad": True},
        "description": "Choose what Jarvis says aloud when your turn ends (done) or waits on the owner (need). One "
                       "plain sentence, at most 12 words, like \"The alarm fix is done, all tests pass\" or \"I need "
                       "you to pick a Mandarin voice\". No code, paths or secrets. Used once, for this turn only.",
        "inputSchema": {"type": "object", "required": ["kind", "line"], "properties": {
            "kind": {"type": "string", "enum": list(KINDS)}, "line": {"type": "string"}}}}

# The same rules are in claude-hook.py, which doesn't trust this file.
URL = re.compile(r"https?://\S+|www\.\S+")
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")
MARKDOWN = re.compile(r"[*_#>~]+")
SENTENCES = re.compile(r"[.!?]\s+\S")
SHELLISH = re.compile(r"[`$|;<>\\{}\[\]=/&@]|(?:^|\s)--?[A-Za-z]")
SECRET = re.compile(r"[A-Za-z0-9_+-]{24,}|[0-9a-fA-F]{16,}|\b(?:sk|pk|ghp|gho|ghs|xox[a-z]|AKIA|AIza|eyJ)[-_A-Za-z0-9]{6,}"
                    r"|(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[A-Za-z0-9]{12,}"
                    r"|\b(?:password|passphrase|secret|token|api key)\s+(?:is|was)\b", re.I)


def clean(text):
    """(the line to speak, None), or (None, what's wrong with it)."""
    if not isinstance(text, str):
        return None, "the line must be text"
    if "`" in text:
        return None, "no code or commands: plain words only"
    line = LINK.sub(r"\1", text)
    line = " ".join(MARKDOWN.sub("", URL.sub("", CONTROL.sub(" ", line))).split())
    if not line:
        return None, "the line is empty"
    if len(line) > MAX_CHARS or len(line.split()) > MAX_WORDS:
        return None, f"too long: one sentence of at most {MAX_WORDS} words and {MAX_CHARS} characters"
    if SENTENCES.search(line):
        return None, "one sentence only"
    if SHELLISH.search(line) or SECRET.search(line):
        return None, "no commands, paths, symbols or secrets: plain words only"
    return line, None


def path(session, kind):
    return os.path.join(DIR, re.sub(r"[^\w-]", "", session or "") + "." + kind)


def save(session, kind, line):
    """Leave line for the hook, which says it at this session's next stop (done) or prompt (need)."""
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    target = path(session, kind)
    temp = f"{target}.{os.getpid()}.tmp"
    with open(temp, "w", encoding="utf-8") as f:
        f.write(line)
    os.replace(temp, target)


def clear(session, kind="done"):
    try:
        os.remove(path(session, kind))
    except OSError:
        pass


def say(session, kind, line, working=False):
    """What the tool answers: (text, failed). working: threads are still at it, so no "done"."""
    if kind not in KINDS:
        return f"kind must be one of {', '.join(KINDS)}.", True
    if not re.sub(r"[^\w-]", "", session or ""):
        return "This conversation has no id yet; nothing to say.", True
    line, problem = clean(line)
    if problem:
        return f"Not spoken: {problem}. Jarvis will say its usual line.", True
    if kind == "done" and working:
        return "Threads are still working, so this isn't finished; Jarvis will say its usual line.", True
    try:
        save(session, kind, line)
    except OSError as e:
        return f"Not spoken: {e}", True
    return "Noted.", False
