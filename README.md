# jarvis-wrapper

The Jarvis window: Claude Code with a screen of its own, in blue. It runs the real `claude`
headless (`claude -p`, stream-json both ways) and draws the conversation in a Textual app, with
Jarvis's persona on top. What it does and how it's used are in "The Jarvis window" in the
[jarvis](https://github.com/nmann06/jarvis) README and its `docs/terminal.md`.

On hyde it lives in `~/jarvis-wrapper`; `jarvis` in the shell (`~/.bashrc`) runs `jarvis-code`,
and `jarvis` in PowerShell (`deploy/jarvis.ps1` in jarvis) copies `jarvis_code/`, `launch.py`
and `requirements.txt` from here to the Windows laptop with `jarvis --update`. `jarvis-grey`
runs `jarvis-code --colour grey --compact` (symlinked into `~/.local/bin` on hyde).

Over ssh, `jarvis-code` opens the window in a tmux session of its own (`tmux -L jarvis`, with
`tmux.conf` from here: no status bar, no prefix key, so it looks and works as without tmux).
`/tmux` in the window detaches it and it keeps running on hyde (so does a dropped ssh link);
`jarvis attach` gets back to it, or lists the detached ones to pick from. The session ends
with the window. `--no-tmux` (or `JARVIS_NO_TMUX=1`) opens it without; locally, or inside your
own tmux, there's none. `jarvis_code/detach.py` does it.

What Jarvis says aloud when a window finishes or needs you is the window Claude's own short line:
it calls `mcp__window__say` (kind `done` or `need`; `jarvis_code/spoken.py`), the window checks it
(one plain sentence, 12 words and 80 characters at most) and leaves it for jarvis's
`deploy/claude-hook.py`, which says it once for that session only, else its usual line.
Threads have `say` too; local tasks and plain Claude Code sessions don't.

## Setup

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./jarvis-code
```

## Tests

```
.venv/bin/python -m pytest
```

They run against a fake Claude Code (`tests/fake_claude.py`); `jarvis-code --log FILE` records
everything said with the real one.
