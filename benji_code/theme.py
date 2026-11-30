"""Benji's look: Claude Code's layout and glyphs, in arc-reactor blue where Claude Code is orange.

Red and green keep their meaning (diffs, errors, a tool that worked); everything Claude Code
draws in its own orange, and the extra UI around it (thinking, modes, dialogs), is blue here.
"""

import random

LETTERS = {
    "B": ["██████╗ ", "██╔══██╗", "██████╔╝", "██╔══██╗", "██████╔╝", "╚═════╝ "],
    "E": ["███████╗", "██╔════╝", "█████╗  ", "██╔══╝  ", "███████╗", "╚══════╝"],
    "N": ["███╗   ██╗", "████╗  ██║", "██╔██╗ ██║", "██║╚██╗██║", "██║ ╚████║", "╚═╝  ╚═══╝"],
    "J": ["     ██╗", "     ██║", "     ██║", "██   ██║", "╚█████╔╝", " ╚════╝ "],
    "I": ["██╗", "██║", "██║", "██║", "██║", "╚═╝"],
}
NAME = "BENJI"
NAME_ROWS = ["".join(LETTERS[c][row] for c in NAME) for row in range(6)]
TAGLINE = "At your service"  # under the big letters
BIG_LETTERS = True  # False (--compact): the one-line ◆ BENJI on top instead, however wide the window

# Light at the top of the letters to deep at the bottom.
GRADIENT = ["#96e6ff", "#5acdff", "#28afff", "#148cf0", "#0f69d7", "#0a4bb4"]

ACCENT = "#3cbeff"        # Claude Code's orange: spinner, thinking, the ◆ BENJI mark
SHIMMER = "#c2efff"       # the light that runs across the spinner's word
CURSOR = "#96e6ff"        # the block cursor in the prompt
LABEL = "#6e96be"         # labels, hints and the prompt's rules
DIM = "#8592a6"           # dim text
CODE = "#8ccfff"          # inline code
USER_BG = "#16202e"       # behind your own messages
PICKED_BG = "#223552"     # behind the message alt+up / alt+down jumped to
PERMISSION = "#5aa9ff"    # permission and question dialogs
SUCCESS = "#4eba65"
ERROR = "#ff6b80"
WARNING = "#e8b75a"       # usage-limit warnings only
ATTENTION = "#ff9e3d"     # a /manager thread waiting for you

DIFF_ADDED = "#1d3a28"
DIFF_REMOVED = "#45202a"

# Permission modes, in the order shift+tab cycles them.
MODES = ["default", "acceptEdits", "plan", "auto"]
MODE_LOOK = {
    # mode: (symbol, footer label, colour)
    "default": ("", "", LABEL),
    "acceptEdits": ("⏵⏵", "accept edits on", "#7aa2f7"),
    "plan": ("⏸", "plan mode on", "#4fd1e8"),
    "auto": ("⏵⏵", "auto mode on", ACCENT),
    "bypassPermissions": ("⏵⏵", "bypass permissions on", ERROR),
    "dontAsk": ("⏵⏵", "don't ask on", ERROR),
}
BASH_MODE = "#4fd1e8"  # the prompt after a leading !

# /manager's threads, by what they're doing.
THREAD_LOOK = {
    # status: (glyph, colour, word)
    "starting": ("○", DIM, "starting"),
    "working": ("●", ACCENT, "working"),
    "paused": ("◔", LABEL, "paused"),
    "attention": ("◆", ATTENTION, "needs you"),
    "done": ("✔", SUCCESS, "finished"),
    "error": ("✘", ERROR, "failed"),
    "stopped": ("■", LABEL, "stopped"),
}

BULLET = "●"
RESULT = "⎿"
# No ✳ (U+2733): many terminals draw it as the green ✳️ emoji.
SPINNER_FRAMES = ["·", "✢", "✶", "✻", "✽", "✽", "✻", "✶", "✢", "·"]

VERBS = [
    "Helping single mothers", "Curing cancer", "Strokin' it", "Saving orphans from a burning building",
    "Helping an old lady cross the street", "Stripping screw heads", "Breaking up a fight", "Playing with fire",
    "Calling the cops", "Boobs", "Snapping bolts", "Stripping bolts", "Adding oil to the fire",
    "Finding the right socket", "Throwing you under the bus", "(.)(.)", "Spinning my tires", "Combobulating",
    "Reinventing the wheel", "Making up some bullshit",
]
PHRASES = True  # /thinking-phrases: off shows just "Thinking"
PHRASE_EVERY = 3  # seconds before the spinner moves on to the next phrase
DONE_VERBS = ["Analysed", "Assembled", "Calculated", "Calibrated", "Computed", "Deliberated",
              "Synthesised", "Worked"]


_bag = []


def verb():
    """The next phrase, through VERBS in a shuffled order so none repeats until all have shown."""
    if not PHRASES:
        return "Thinking"
    if not _bag:
        _bag.extend(random.sample(VERBS, len(VERBS)))
    return _bag.pop()


def done_verb():
    return random.choice(DONE_VERBS)


def greeting(hour):
    if hour < 5:
        return "Burning the midnight oil, sir?"
    if hour < 12:
        return "Good morning, sir."
    if hour < 18:
        return "Good afternoon, sir."
    return "Good evening, sir."
