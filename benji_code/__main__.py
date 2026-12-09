"""Open the Benji window in this folder.

    benji                    a new conversation
    benji -c                 continue the last conversation here
    benji -r [id]            resume one (without an id, pick from a list)
    benji --model sonnet     start on another model (also --effort)
    benji --mode default     start in another permission mode (auto unless told otherwise)
    benji -p "fix the tests" start with a prompt
    benji --colour grey      this window in another colour (/colour changes it for good)
    benji --compact          a one-line ◆ BENJI on top instead of the big letters
    benji-grey               both: grey, without the big letters

jarvis, the old name, still works the same.

For a job run with nobody watching (Benji's local tasks):
    benji -p "..." --unattended --name "Local task: 353 prelab" --session-id <uuid> \
          --append-system-prompt "..." --disallowed-tools AskUserQuestion --close-when-done
"""

import argparse
import os
import sys

from . import names

MODES = ["default", "acceptEdits", "plan", "auto", "bypassPermissions"]
COLOURS = ["blue", "cyan", "teal", "green", "yellow", "orange", "red", "pink", "purple", "dark-purple", "grey"]  # as colour.py


def parse(argv):
    parser = argparse.ArgumentParser(prog="benji", description="Benji: Claude Code, in a window of its own.")
    parser.add_argument("-c", "--continue", dest="continue_last", action="store_true",
                        help="continue the most recent conversation in this folder")
    parser.add_argument("-r", "--resume", nargs="?", const="", default=None, metavar="ID",
                        help="resume a conversation (pick one if no id is given)")
    parser.add_argument("-p", "--prompt", help="send this as the first message")
    parser.add_argument("--model", help="model to start with (opus, sonnet, haiku, fable, or a full name)")
    parser.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max", "auto"])
    parser.add_argument("--mode", "--permission-mode", dest="mode", choices=MODES,
                        default=names.env("MODE", "auto"),
                        help="permission mode to start in (default: auto; shift+tab switches later)")
    parser.add_argument("--plain", action="store_true", help="answer as plain Claude Code, without the Benji persona")
    parser.add_argument("--thinking", choices=["summarized", "omitted"],
                        default=names.env("THINKING", "summarized"),
                        help="show summaries of Claude's thinking (default), or not")
    parser.add_argument("--colour", "--color", dest="colour", metavar="NAME",
                        help="this window's colour: " + ", ".join(COLOURS) + " (default: /colour's choice)")
    parser.add_argument("--compact", action="store_true",
                        help="a one-line ◆ BENJI on top instead of the big letters")
    parser.add_argument("--append-system-prompt", dest="system_prompt", metavar="TEXT",
                        help="more instructions for Claude, after the persona's")
    parser.add_argument("--name", help="name the new conversation (its title in /resume and the window's)")
    parser.add_argument("--session-id", metavar="UUID", help="the new conversation's id")
    parser.add_argument("--disallowed-tools", metavar="TOOLS",
                        help="tools Claude may not use, comma- or space-separated (e.g. AskUserQuestion)")
    parser.add_argument("--unattended", action="store_true",
                        help="nobody is watching: questions are answered with \"go with your best guess\", and "
                             "permission prompts are refused if nobody answers them in time, until you type here")
    parser.add_argument("--close-when-done", action="store_true",
                        help="close the window once the job is finished and nothing is left running "
                             "(after a minute; 15 once you've typed here)")
    parser.add_argument("--no-tmux", action="store_true",
                        help="over ssh, open without the tmux session /tmux detaches (benji-code takes it)")
    parser.add_argument("--log", metavar="FILE", help="write everything said with Claude Code to FILE, each line timed")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse(sys.argv[1:] if argv is None else argv)
    from .app import BenjiApp, Options, console_title  # after parsing, so --help is instant
    from . import colour, replies, theme, watchdog

    if args.colour and colour.name_of(args.colour) is None:
        print(f"benji: no colour {args.colour!r} (there's {', '.join(colour.COLOURS)})", file=sys.stderr)
        return 2
    theme.BIG_LETTERS = not args.compact

    watchdog.install()  # a terminal that stops reading no longer freezes the window
    if os.name != "nt":
        replies.install()  # a terminal reply tmux let through late is no longer typed in the prompt

    options = Options(cwd=os.getcwd(), model=args.model, effort=args.effort,
                      permission_mode=args.mode, resume=args.resume, continue_last=args.continue_last,
                      prompt=args.prompt, persona=not args.plain, thinking_display=args.thinking,
                      log_path=args.log, colour=args.colour, system_prompt=args.system_prompt,
                      name=args.name, session_id=args.session_id,
                      disallowed_tools=(args.disallowed_tools or "").replace(",", " ").split(),
                      unattended=args.unattended, close_when_done=args.close_when_done)
    tty = sys.stdout.isatty()
    old_title = console_title() if tty else None
    if old_title is not None:
        console_title("Benji")  # Windows: escape codes may not be on yet, and it restores the same way
    elif tty:
        sys.stdout.write("\033[22;0t\033]0;Benji\007")  # keep the old title, show Benji
        sys.stdout.flush()
    try:
        session = BenjiApp(options).run()
    finally:
        if old_title is not None:
            console_title(old_title)
        elif tty:
            sys.stdout.write("\033[23;0t")
            sys.stdout.flush()
    if session and tty:
        print(f"\033[2mResume this conversation with: benji -r {session}\033[0m")
    return 0


if __name__ == "__main__":
    sys.exit(main())
