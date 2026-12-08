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

Every computer's conversations are kept together on hyde (`benji_code/archive.py`): a window
elsewhere copies its own there after each turn, over ssh to `BENJI_HYDE`, into
`~/.claude/benji-synced/<computer>/`, sending only what each gained since. Benji reads them
(`find_conversations`, `read_conversation`, by voice or in Discord), and the window's Claude
can pull one up when asked ("pull up the one where we fixed the alarm"): it finds it with
`find_conversations` and `open_conversation` switches the window to it when the turn ends,
copying it here first if it's from another computer (`benji_code/recall.py`).

You can tell the window's Claude how much of the coming 5-hour usage windows to use ("use all of
this window and the next, but none in the 7:40 window and on", "only 50% of the next one", "stop
at 6pm"). It reads the reset times with `show_usage_plan`, sets a usage plan with
`set_usage_plan` (steps of all / none / up to N% until a local time) and says it back ("Using all
of this window (to 2:40pm) and the next (to 7:40pm), then nothing from 7:40pm on"). While a step
is on, its share stands in for `/stop-at`'s 5-hour one: where it allows none or its % is used,
the window holds its own work and every `/manager` thread's, and with `/keepitgoin` on carries on
by itself when the plan allows some again; with nothing allowed from some time on, it stays
stopped. What you send yourself still goes ahead, until that 5-hour window resets. The plan is
saved with `/stop-at` (`~/.claude/benji-window.json`), so every window, and one opened later,
follows it; the footer shows it ("plan all till 7:40pm, then none"), and `/usage-plan` shows it
in full or clears it (`/usage-plan off`). `benji_code/usageplan.py` does it.

Long conversations stay quick: only the last 20 prompts and replies (and the tool calls and
thoughts between them, at most 120 entries) are drawn; older ones are put away, as they were,
and come back a batch at a time when you scroll to the top or click "▲ Show earlier"
(`Transcript` in `benji_code/widgets.py`: `TRANSCRIPT_MESSAGES`, `TRANSCRIPT_KEEP`). A conversation
opened again draws its last dozen entries first and the rest just after, so the latest part shows
in about half a second even for a long one.

The window and the rest of Benji (voice, Discord, @benji texts and emails) know what was said on
each other. At the end of each turn on hyde the window logs its last prompt and reply to
`~/.claude/benji-window-turns.jsonl` (`archive.note_turn`; a Windows window's turns are logged
when its copy arrives), which Benji's conversations read. A window on hyde sends what was said to
Benji since its last prompt along with the next one, in a `<benji-elsewhere>` note that the
transcript and the archive leave out (`benji_code/elsewhere.py`). For anything older, the
persona points the window's Claude at Benji's `search_history` tool.

Ideas for a 2.0 beyond the terminal (a web window with artifacts you can reply in) are in
[docs/wrapper-2.0-options.md](docs/wrapper-2.0-options.md).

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
