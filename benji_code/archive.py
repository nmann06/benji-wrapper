"""Every saved conversation, from every computer, kept together on hyde: so Benji (by voice or in
Discord) can look back through them, and any window can pull one up again when asked.

Claude Code keeps each computer's conversations in that computer's ~/.claude/projects. A window
on another computer (the Windows laptop) copies its own to hyde as they change (push(), at the
end of each turn, over ssh to BENJI_HYDE), into ~/.claude/benji-synced/<computer>/<id>.jsonl,
sending only what was added since the last copy (~/.claude/benji-synced.json says how much).
On hyde, find() and read() see hyde's own conversations and those copies together; another
computer's window asks hyde (remote()), so every window sees the same ones.

Standard library only, and runnable on its own (`python3 -I archive.py find|info|read|cat|receive`),
which is how other computers and Benji reach it.
"""

import json
import os
import re
import socket
import subprocess
import sys
import time
from dataclasses import asdict, dataclass

CLAUDE_DIR = os.path.expanduser("~/.claude")
PROJECTS = os.path.join(CLAUDE_DIR, "projects")
SYNCED = os.path.join(CLAUDE_DIR, "benji-synced")  # on hyde: <computer>/<id>.jsonl
SENT = os.path.join(CLAUDE_DIR, "benji-synced.json")  # elsewhere: {path: bytes sent to hyde}
REMOTE = "python3 -I ~/benji-wrapper/benji_code/archive.py"  # this file, run on hyde

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
NOT_A_PROMPT = ("<command-", "<local-command-", "<bash-", "<system-reminder>", "Caveat:",
                "[Request interrupted")
# The window's /budget line (budget.py) and its note of what was said to Benji (elsewhere.py)
BUDGET = re.compile(r"\s*<(budget|benji-elsewhere)>.*?</\1>\s*", re.S)
COMMON = {"the", "and", "for", "that", "this", "with", "about", "where", "what", "when", "which",
          "was", "were", "did", "had", "have", "our", "you", "your", "from", "conversation",
          "conversations", "chat", "talked", "talk", "session", "benji", "claude", "pull", "up"}


def computer():
    """This computer's name, as its folder under SYNCED: hyde, nates-laptop."""
    name = re.sub(r"[^a-z0-9._-]", "-", socket.gethostname().lower()).strip("-.")
    return name or "unknown"


@dataclass
class Conversation:
    id: str
    path: str
    computer: str
    title: str
    cwd: str
    modified: float
    prompts: int

    def line(self, now=None):
        """One line for a list: id · title · when · computer · folder."""
        return " · ".join(p for p in (self.id[:8], self.title[:90], ago(self.modified, now),
                                      self.computer, self.cwd) if p)


def ago(timestamp, now=None):
    seconds = max(0, (now or time.time()) - timestamp)
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{int(seconds // size)}{unit} ago"
    return "just now"


def prompt_text(message):
    """The words of a prompt the owner typed, or None (a tool result, a command, bookkeeping)."""
    content = (message or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    if not isinstance(content, str) or not content.strip():
        return None
    if "<budget>" in content or "<benji-elsewhere>" in content:
        content = BUDGET.sub("\n\n", content)
    content = content.strip()
    return None if not content or content.startswith(NOT_A_PROMPT) else content


def reply_text(message):
    """The words of one of Claude's replies (no tool calls, no thinking), or None."""
    content = (message or {}).get("content")
    if isinstance(content, str):
        return content.strip() or None
    if not isinstance(content, list):
        return None
    text = "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return text.strip() or None


def turns(path):
    """("owner" or "claude", text) for each prompt and reply, in order."""
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return
    with f:
        for who, text, _ in _turns(f):
            yield who, text


def _turns(lines):
    """(who, text, timestamp) for each prompt and reply in a file's lines."""
    for line in lines:
        if '"user"' not in line and '"assistant"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("isSidechain") or record.get("isMeta") or record.get("isCompactSummary"):
            continue
        if record.get("type") == "user":
            text, who = prompt_text(record.get("message")), "owner"
        elif record.get("type") == "assistant":
            text, who = reply_text(record.get("message")), "claude"
        else:
            continue
        if text:
            yield who, text, record.get("timestamp")


def last_exchange(path, tail=600_000):
    """(the owner's last prompt, Claude's last reply after it, when that was as an ISO time),
    read from the end of the file (all of it if a long turn's tool calls fill the end); None
    if it has no prompt."""
    try:
        with open(path, "rb") as f:
            size = os.path.getsize(path)
            f.seek(max(0, size - tail))
            lines = f.read().decode("utf-8", errors="replace").splitlines()[size > tail:]
    except OSError:
        return None
    heard = reply = at = None
    for who, text, when in _turns(lines):
        if who == "owner":
            heard, reply, at = text, None, when
        else:
            reply, at = text, when or at
    if heard is None and size > tail:
        return last_exchange(path, size + 1)
    return (heard, reply, at) if heard else None


# What was said lately in every window, for Benji's other channels (voice, Discord...): one line
# per turn, {"time", "computer", "session", "heard", "reply"}, written at the end of each turn
# on hyde (and for another computer's window, when its copy arrives). benji's llm.py reads it.
TURNS_LOG = os.path.join(CLAUDE_DIR, "benji-window-turns.jsonl")
TURNS_KEEP = 300  # lines kept once it passes 1 MB


def note_turn(path, owner=None, session_id=None):
    """Log the latest exchange of the conversation at path to TURNS_LOG, unless it's already
    there. Never raises: it's only a note."""
    try:
        found = last_exchange(path)
        if not found or not found[1]:
            return False
        heard, reply, at = found
        session_id = session_id or os.path.basename(path).removesuffix(".jsonl")
        entry = {"time": at or time.strftime("%Y-%m-%dT%H:%M:%S"), "computer": owner or computer(),
                 "session": session_id, "heard": heard[:600], "reply": reply[:1200]}
        try:
            with open(TURNS_LOG, "rb") as f:
                size = os.path.getsize(TURNS_LOG)
                f.seek(max(0, size - 20000))
                recent = f.read().decode("utf-8", errors="replace").splitlines()[size > 20000:]
        except OSError:
            recent = []
        for line in recent:
            try:
                old = json.loads(line)
            except ValueError:
                continue
            if old.get("session") == session_id and old.get("time") == entry["time"]:
                return False
        with open(TURNS_LOG, "a", encoding="utf-8") as f:
            os.chmod(TURNS_LOG, 0o600)  # quotes the owner's work: owner only
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if os.path.getsize(TURNS_LOG) > 1_000_000:
            with open(TURNS_LOG, encoding="utf-8") as f:
                keep = f.read().splitlines()[-TURNS_KEEP:]
            with open(TURNS_LOG + ".tmp", "w", encoding="utf-8") as f:
                f.write("\n".join(keep) + "\n")
            os.replace(TURNS_LOG + ".tmp", TURNS_LOG)
        return True
    except Exception:  # noqa: BLE001 - a note must never break the window or a copy
        return False


def session_path(session_id):
    """This computer's own file for a session id, or None."""
    try:
        projects = os.listdir(PROJECTS)
    except OSError:
        return None
    for name in projects:
        path = os.path.join(PROJECTS, name, session_id + ".jsonl")
        if os.path.exists(path):
            return path
    return None


def summarize(path, owner):
    """The Conversation saved at path, or None if it has no prompts or went on in another file."""
    title = ai_title = first = None
    prompts, cwd = 0, ""
    try:
        modified = os.path.getmtime(path)
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return None
    with f:
        for line in f:
            if '"type":"user"' in line or '"type": "user"' in line:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if record.get("isSidechain") or record.get("isMeta") or record.get("isCompactSummary"):
                    continue
                text = prompt_text(record.get("message"))
                if text:
                    prompts += 1
                    first = first or text
                cwd = cwd or record.get("cwd") or ""
            elif "custom-title" in line or "ai-title" in line or "continued-in" in line:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if record.get("type") == "custom-title":
                    title = record.get("customTitle") or title
                elif record.get("type") == "ai-title":
                    ai_title = record.get("aiTitle") or ai_title
                elif record.get("type") == "continued-in":
                    return None
    if not prompts:
        return None
    return Conversation(os.path.basename(path)[:-6], path, owner,
                        " ".join((title or ai_title or first).split()), cwd, modified, prompts)


def _jsonl(directory):
    try:
        return [os.path.join(directory, n) for n in os.listdir(directory) if n.endswith(".jsonl")]
    except OSError:
        return []


def files():
    """(path, computer) of every saved conversation here: this computer's own, and on hyde the
    copies from the others."""
    here = computer()
    found = []
    try:
        projects = os.listdir(PROJECTS)
    except OSError:
        projects = []
    for name in projects:
        found += [(p, here) for p in _jsonl(os.path.join(PROJECTS, name))]
    try:
        others = os.listdir(SYNCED)
    except OSError:
        others = []
    for name in others:
        if name != here:
            found += [(p, name) for p in _jsonl(os.path.join(SYNCED, name))]
    return found


def conversations():
    """Every conversation, newest first, once each: one pulled up on another computer has a
    copy on each, and the newer one is the one that went on."""
    newest = {}
    for path, owner in files():
        c = summarize(path, owner)
        if c and (c.id not in newest or c.modified > newest[c.id].modified):
            newest[c.id] = c
    return sorted(newest.values(), key=lambda c: c.modified, reverse=True)


def words(query):
    return [w for w in re.findall(r"[a-z0-9][a-z0-9+#.'-]*", query.lower())
            if (len(w) > 2 or w.isdigit()) and w not in COMMON]


def matches(c, wanted):
    """How well a conversation matches the words: (words in its title, words in its prompts and
    replies, times they come up). Only lines that hold one of the words are read in full."""
    title = c.title.lower()
    in_title = {w for w in wanted if w in title}
    found, hits = set(), 0
    try:
        f = open(c.path, encoding="utf-8", errors="replace")
    except OSError:
        return len(in_title), 0, 0
    with f:
        for line in f:
            low = line.lower()
            if not any(w in low for w in wanted):
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("isSidechain") or record.get("isMeta"):
                continue
            kind = record.get("type")
            text = (prompt_text(record.get("message")) if kind == "user" else
                    reply_text(record.get("message")) if kind == "assistant" else None)
            if not text:
                continue
            text = text.lower()
            for w in wanted:
                n = text.count(w)
                if n:
                    found.add(w)
                    hits += n
    return len(in_title), len(found | in_title), hits


def find(search="", days=0, limit=10, now=None):
    """Conversations, newest first; with search, the best matches for its words first."""
    found = conversations()
    if days:
        since = (now or time.time()) - float(days) * 86400
        found = [c for c in found if c.modified >= since]
    wanted = words(search or "")
    if not wanted:
        return found[:limit]
    scored = []
    for c in found:
        in_title, matched, hits = matches(c, wanted)
        if matched:
            scored.append(((matched, in_title, min(hits, 50), c.modified), c))
    scored.sort(key=lambda s: s[0], reverse=True)
    return [c for _, c in scored[:limit]]


def locate(session_id):
    """The Conversation with this id, or the one id (or more) it's the start of, newest copy.
    Raises LookupError."""
    session_id = (session_id or "").strip()
    if not session_id:
        raise LookupError("No conversation id given")
    found = [c for c in conversations() if c.id.startswith(session_id)]
    exact = [c for c in found if c.id == session_id]
    if exact or len(found) == 1:
        return (exact or found)[0]
    if not found:
        raise LookupError(f"No conversation {session_id}")
    raise LookupError(f"{session_id} is the start of {len(found)} conversations' ids; give more of it")


def transcript(path, chars=12000):
    """The prompts and replies as text ("Owner: ..." / "Claude: ..."). Past chars, the start and
    the end of it, with the middle left out."""
    parts = [("Owner: " if who == "owner" else "Claude: ") + text for who, text in turns(path)]
    text = "\n\n".join(parts)
    if chars and len(text) > chars:
        head = chars // 4
        text = (text[:head].rstrip() + f"\n\n[... {len(text) - chars} characters left out ...]\n\n"
                + text[len(text) - (chars - head):].lstrip())
    return text


def read(session_id, chars=12000):
    c = locate(session_id)
    return {**asdict(c), "when": ago(c.modified), "transcript": transcript(c.path, chars)}


# Copying to hyde ------------------------------------------------------------------------------

def receive(stream, out):
    """On hyde: copies sent by another computer's push(). stream holds, for each file, a JSON
    line {"computer", "id", "offset", "size"} then that many bytes, the file's bytes from offset
    on. Each is added to the copy when the copy is offset bytes long (or written anew from 0);
    otherwise it's left as is and {"id", "need": its length} is written to out, so the sender
    can send again from there. Done ones are written as {"id", "size"}."""
    while True:
        header = stream.readline()
        if not header:
            return
        item = json.loads(header)
        owner, session_id = str(item["computer"]), str(item["id"])
        offset, size = int(item["offset"]), int(item["size"])
        data = stream.read(size)
        if not (NAME.fullmatch(owner) and NAME.fullmatch(session_id)) or owner == computer():
            out.write(json.dumps({"id": session_id, "error": "bad name"}) + "\n")
            continue
        folder = os.path.join(SYNCED, owner)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, session_id + ".jsonl")
        try:
            have = os.path.getsize(path)
        except OSError:
            have = 0
        if offset == 0:
            with open(path + ".tmp", "wb") as f:
                f.write(data)
            os.replace(path + ".tmp", path)
        elif offset == have:
            with open(path, "ab") as f:
                f.write(data)
        else:
            out.write(json.dumps({"id": session_id, "need": have}) + "\n")
            continue
        out.write(json.dumps({"id": session_id, "size": offset + len(data)}) + "\n")
        out.flush()
        note_turn(path, owner, session_id)


def _ssh(host, command, data=b"", timeout=120):
    """Run a command on hyde; its output. Raises RuntimeError."""
    try:
        done = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, command],
                              input=data, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"ssh to {host}: {e}") from None
    if done.returncode != 0:
        why = done.stderr.decode(errors="replace").strip()
        raise RuntimeError(why[-300:] or f"ssh to {host} failed ({done.returncode})")
    return done.stdout


def _load_sent():
    try:
        with open(SENT) as f:
            sent = json.load(f)
    except (OSError, ValueError):
        return {}
    return sent if isinstance(sent, dict) else {}


def push(host):
    """Copy this computer's conversations to hyde: what each gained since the last time, all of
    it for new ones. How many went. Raises RuntimeError if hyde can't be reached."""
    sent = _load_sent()
    owner = computer()
    todo = {}  # id -> (path, offset to send from, size now)
    for path, _ in files():
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        before = sent.get(path, 0)
        if size != before:
            todo[os.path.basename(path)[:-6]] = (path, before if before < size else 0, size)
    copied = 0
    for _ in range(2):  # again from where hyde's copy ends, for any it had a different length of
        if not todo:
            break
        payload = bytearray()
        for session_id, (path, offset, size) in todo.items():
            try:
                with open(path, "rb") as f:
                    f.seek(offset)
                    data = f.read(size - offset)
            except OSError:
                continue
            payload += (json.dumps({"computer": owner, "id": session_id, "offset": offset,
                                    "size": len(data)}) + "\n").encode() + data
        replies = _ssh(host, REMOTE + " receive", bytes(payload)).decode(errors="replace")
        again = {}
        for line in replies.splitlines():
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            path, offset, size = todo.get(reply.get("id"), (None, 0, 0))
            if path is None:
                continue
            if "size" in reply:
                sent[path] = reply["size"]
                copied += 1
            elif "need" in reply:
                need = int(reply["need"])
                again[reply["id"]] = (path, need if need <= size else 0, size)
        todo = again
    _save_sent(sent)
    return copied


def forget(path):
    """Send this file to hyde whole next time (it was replaced, not added to)."""
    sent = _load_sent()
    if sent.pop(path, None) is not None:
        _save_sent(sent)


def _save_sent(sent):
    try:
        with open(SENT + ".tmp", "w") as f:
            json.dump(sent, f)
        os.replace(SENT + ".tmp", SENT)
    except OSError:
        pass


def remote(host, *args, timeout=60):
    """This file's command line run on hyde (find, info, read, cat): what it printed."""
    command = REMOTE + " " + " ".join(_quote(a) for a in args)
    return _ssh(host, command, timeout=timeout)


def _quote(arg):
    return "'" + str(arg).replace("'", "'\\''") + "'"


def from_json(item):
    """A Conversation from find's JSON (asdict)."""
    return Conversation(**{k: item[k] for k in Conversation.__dataclass_fields__})


def main(argv):
    """find [SEARCH] [--days N] [--limit N] | info ID | read ID [--chars N] | cat ID | receive (stdin)"""
    command, args = (argv[0] if argv else ""), argv[1:]
    options = {}
    rest = []
    while args:
        if args[0] in ("--days", "--limit", "--chars") and len(args) > 1:
            options[args[0][2:]] = float(args[1]) if args[0] == "--days" else int(args[1])
            args = args[2:]
        else:
            rest.append(args.pop(0))
    try:
        if command == "find":
            found = find(" ".join(rest), options.get("days", 0), options.get("limit", 10))
            print(json.dumps([asdict(c) for c in found]))
        elif command == "info" and rest:
            print(json.dumps(asdict(locate(rest[0]))))
        elif command == "read" and rest:
            print(json.dumps(read(rest[0], options.get("chars", 12000))))
        elif command == "cat" and rest:
            with open(locate(rest[0]).path, "rb") as f:
                sys.stdout.buffer.write(f.read())
        elif command == "receive":
            receive(sys.stdin.buffer, sys.stdout)
        else:
            print(main.__doc__, file=sys.stderr)
            return 2
    except LookupError as e:
        print(json.dumps({"error": str(e.args[0] if e.args else e)}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
