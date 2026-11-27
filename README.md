# benji-wrapper

The Benji window: Claude Code with a screen of its own, in blue. It runs the real `claude`
headless (`claude -p`, stream-json both ways) and draws the conversation in a Textual app, with
Benji's persona on top. What it does and how it's used are in "The Benji window" in the
[benji](https://github.com/nmann06/benji) README and its `docs/terminal.md`.

On hyde it lives in `~/benji-wrapper`; `benji` in the shell (`~/.bashrc`) runs `benji-code`,
and `benji` in PowerShell (`deploy/benji.ps1` in benji) copies `benji_code/`, `launch.py`
and `requirements.txt` from here to the Windows laptop with `benji --update`. `benji-grey`
runs `benji-code --colour grey --compact` (symlinked into `~/.local/bin` on hyde).

Over ssh, `benji-code` opens the window in a tmux session of its own (`tmux -L benji`, with
`tmux.conf` from here: no status bar, no prefix key, so it looks and works as without tmux).
`/tmux` in the window detaches it and it keeps running on hyde (so does a dropped ssh link);
`benji attach` gets back to it, or lists the detached ones to pick from. The session ends
with the window. `--no-tmux` (or `BENJI_NO_TMUX=1`) opens it without; locally, or inside your
own tmux, there's none. `benji_code/detach.py` does it.

What Benji says aloud when a window finishes or needs you is the window Claude's own short line:
it calls `mcp__window__say` (kind `done` or `need`; `benji_code/spoken.py`), the window checks it
(one plain sentence, 12 words and 80 characters at most) and leaves it for benji's
`deploy/claude-hook.py`, which says it once for that session only, else its usual line.
Threads have `say` too; local tasks and plain Claude Code sessions don't.

Benji was called Jarvis before, and the old names still work for now (`benji_code/names.py`):
`jarvis` and `/jarvis settings`, `JARVIS_*` variables (read after `BENJI_*`), the window's
saved state under `~/.claude/jarvis-*` (read when it's newer than the `benji-*` one), and
windows still open on `tmux -L jarvis` (found by `benji attach`).

## Setup

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./benji-code
```

## Tests

```
.venv/bin/python -m pytest
```

They run against a fake Claude Code (`tests/fake_claude.py`); `benji-code --log FILE` records
everything said with the real one.
