"""The usage plan: how much of the coming 5-hour windows Benji may use, as you say it in plain
words ("use all of this window and the next, but none from 7:40 on"). The window's Claude sets
it with set_usage_plan, as steps: each one a share of the plan's 5-hour window (all, none, or up
to a %) until a local time; the last one lasts for good, or ends the plan at its time (then
/stop-at as usual). show_usage_plan gives it the reset times to work from, and /usage-plan shows
or clears it.

The steps go by the clock. The 5-hour windows run back to back while something works, so "the
7:40 window" is from 7:40 on; if one starts late (nothing was working at the reset), the plan's
times stay where they were. A time within SNAP of a reset the window knows of (this window's,
or one after it back to back) is taken as that reset.

While a step is on, its share stands in for /stop-at's 5-hour threshold (StopAt.threshold), so
the window stops Benji and every thread as at any /stop-at threshold (app.check_plan), and with
/keepitgoin on carries on by itself at the next time the plan allows some (resumes()): the
window resetting within a step that allows some, or the next step that does. "None" holds work
from its start without waiting for a reading. What you send yourself still goes ahead, as past
any /stop-at, until the 5-hour window resets.

Pure; stopat.StopAt keeps one Plan and saves it with its own settings, so every window follows it.
"""

import re
from datetime import datetime, time as clock_time, timedelta

WINDOW = 5 * 3600  # seconds in one of the plan's 5-hour windows
SNAP = 120         # seconds: a step's time this close to a known reset is that reset
WORDS = {"all": 100, "everything": 100, "full": 100, "100%": 100,
         "none": 0, "nothing": 0, "no": 0, "0": 0, "0%": 0}
TIME_OF_DAY = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m?\.?$|^(\d{1,2}):(\d{2})$", re.I)

LOADED = {"anthropic/alwaysLoad": True}  # not deferred behind ToolSearch
TOOLS = [
    {"name": "show_usage_plan", "_meta": LOADED,
     "description": "The owner's plan usage now and when its 5-hour windows reset (this one, and the ones after it "
                    "if work goes on back to back), the weekly usage, /stop-at, and the usage plan if one is set. "
                    "Call it before set_usage_plan, to turn what the owner says (\"the 7:40 window\", \"this window "
                    "and the next\") into times.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "set_usage_plan", "_meta": LOADED,
     "description": "Set how much of the owner's Claude plan the window (you and every /manager thread) may use "
                    "over the coming 5-hour usage windows, when they ask (\"use all of this window and the next but "
                    "none from 7:40 on\", \"only 50% of the next window\", \"stop at 6pm\"). Steps in order from now, "
                    "each with a share of the 5-hour window until a local time; the last step without until lasts "
                    "for good, with one the plan ends then and /stop-at applies as usual. \"The 7:40 window\" is "
                    "the 5-hour window that starts at 7:40, so its step starts at 7:40. The window stops all work "
                    "while the plan allows none (or its % is reached) and carries on by itself when it allows some "
                    "again. Replaces any plan. Afterwards tell the owner the plan in the words this returns.",
     "inputSchema": {"type": "object", "required": ["steps"], "properties": {
         "steps": {"type": "array", "items": {"type": "object", "required": ["use"], "properties": {
             "use": {"type": "string", "description": "\"all\", \"none\", or up to a % of the 5-hour window, "
                                                      "like \"50%\" (the plan's own %, every Claude's together)"},
             "until": {"type": "string", "description": "When this step ends, local time: \"19:40\" (the next "
                                                        "19:40 after the step before) or \"2026-12-07 07:40\". "
                                                        "Leave it out on the last step for \"from then on\"."}}}},
         "weekly": {"type": "number", "description": "Optional: the weekly % to stop at while the plan lasts, "
                                                     "if the owner says (instead of /stop-at's weekly one)"}}}},
    {"name": "clear_usage_plan", "_meta": LOADED,
     "description": "Clear the usage plan when the owner asks; /stop-at applies as usual again, and anything it "
                    "was holding carries on.",
     "inputSchema": {"type": "object", "properties": {}}},
]
NAMES = {t["name"] for t in TOOLS}


def share_of(value):
    """ "all" -> 100, "none" -> 0, "50%", "50" or 50 -> 50; anything else, or past 100 -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = value
    else:
        text = str(value or "").strip().lower()
        if text in WORDS:
            return WORDS[text]
        try:
            number = float(text.removesuffix("%").strip())
        except ValueError:
            return None
    if not 0 <= number <= 100:
        return None
    return int(number) if number == int(number) else number


def parse_time(text, after, tz=None):
    """A step's until as epoch seconds: "19:40", "7:40pm" or "7pm" (the first one after `after`),
    or a date and time ("2026-12-07 07:40", local unless it says otherwise). None if it isn't one."""
    text = text.strip()
    found = TIME_OF_DAY.match(text)
    if found:
        hour, minute, half = (int(found[1]), int(found[2] or 0), found[3].lower()) if found[1] else \
            (int(found[4]), int(found[5]), None)
        if half:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if half == "p" else 0)
        if hour > 23 or minute > 59:
            return None
        start = datetime.fromtimestamp(after, tz)
        when = datetime.combine(start.date(), clock_time(hour, minute), tzinfo=tz)
        while when.timestamp() <= after:
            when += timedelta(days=1)
        return when.timestamp()
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    if when.tzinfo is None and tz is not None:
        when = when.replace(tzinfo=tz)
    return when.timestamp()


def window_ends(ends, until):
    """The resets from `ends` on, back to back, up to `until` (and a little past, for SNAP)."""
    found = []
    while ends and (until is None or ends <= until + SNAP) and len(found) < 200:
        found.append(ends)
        ends += WINDOW
    return found


def near(resets, when):
    """Which of resets when is within SNAP of (readings of a reset wobble by a second), or None."""
    return next((k for k, reset in enumerate(resets) if abs(reset - when) <= SNAP), None)


def snap(when, ends):
    """when, or the known reset it's within SNAP of."""
    for reset in window_ends(ends, when):
        if abs(reset - when) <= SNAP:
            return reset
    return when


def clock(when, now, tz=None):
    """ "2:40pm", "7am tomorrow", "Tue 7:40am" or "Dec 14 7:40am", in local time."""
    at, today = datetime.fromtimestamp(when, tz), datetime.fromtimestamp(now, tz)
    text = f"{at.hour % 12 or 12}" + (f":{at.minute:02d}" if at.minute else "") + ("am" if at.hour < 12 else "pm")
    days = (at.date() - today.date()).days
    if days == 1:
        return text + " tomorrow"
    if 1 < days < 7:
        return f"{at:%a} {text}"
    if days:
        return f"{at:%b} {at.day} {text}"
    return text


def words(use):
    return "all" if use == 100 else "nothing" if use == 0 else f"up to {use}%"


def build(steps, now, ends=None, weekly=None, tz=None):
    """A Plan from set_usage_plan's steps, starting now; ends is when this 5-hour window resets,
    if known. Raises ValueError saying what's wrong, for the window's Claude to put right."""
    if not isinstance(steps, list) or not steps:
        raise ValueError("Give at least one step.")
    ends = ends if ends and ends > now else None
    made, after = [], now
    for n, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise ValueError(f"Step {n} isn't an object with use and until.")
        use = share_of(step.get("use"))
        if use is None:
            raise ValueError(f"Step {n}: use is \"all\", \"none\" or a % like \"50%\", not {step.get('use')!r}.")
        until = step.get("until")
        if until is None or str(until).strip() == "":
            if n != len(steps):
                raise ValueError(f"Step {n}: only the last step may leave out until.")
            made.append({"use": use, "until": None})
            break
        when = parse_time(str(until), after, tz)
        if when is None:
            raise ValueError(f"Step {n}: until {until!r} isn't a time like \"19:40\" or \"2026-12-07 07:40\".")
        when = snap(when, ends)
        if when <= after:
            raise ValueError(f"Step {n}: {clock(when, now, tz)} isn't after "
                             f"{'now' if after == now else 'the step before'}.")
        made.append({"use": use, "until": when})
        after = when
    if weekly is not None and (isinstance(weekly, bool) or not isinstance(weekly, (int, float))
                               or not 1 <= weekly <= 100):
        raise ValueError("weekly is a % from 1 to 100, or left out.")
    merged = []
    for step in made:  # "all until 2:40, all until 7:40" is all until 7:40
        if merged and merged[-1]["use"] == step["use"]:
            merged[-1]["until"] = step["until"]
        else:
            merged.append(step)
    return Plan(merged, now, weekly)


class Plan:
    def __init__(self, steps, start, weekly=None):
        self.steps = steps    # [{"use": % of the 5-hour window, "until": epoch, or None for good}], in order
        self.start = start    # when the first step began
        self.weekly = weekly  # the weekly % to stop at while the plan lasts (None: /stop-at's)

    @classmethod
    def from_settings(cls, saved):
        """The plan as saved, or None if there isn't one that works."""
        try:
            steps, start = saved["steps"], float(saved["start"])
            clean, after = [], start
            for n, step in enumerate(steps, 1):
                use, until = share_of(step["use"]), step.get("until")
                if use is None or (until is None and n != len(steps)) or \
                        (until is not None and float(until) <= after):
                    return None
                clean.append({"use": use, "until": None if until is None else float(until)})
                after = clean[-1]["until"]
            weekly = saved.get("weekly")
            if weekly is not None and not (isinstance(weekly, (int, float)) and 1 <= weekly <= 100):
                weekly = None
            return cls(clean, start, weekly) if clean else None
        except (TypeError, KeyError, ValueError, AttributeError):
            return None

    def to_settings(self):
        saved = {"start": self.start, "steps": [dict(step) for step in self.steps]}
        if self.weekly is not None:
            saved["weekly"] = self.weekly
        return saved

    def spans(self):
        """(start, until, use) of each step."""
        start = self.start
        for step in self.steps:
            yield start, step["until"], step["use"]
            start = step["until"]

    def expire(self, now):
        """Drop the steps that are over; True if any went. With none left, the plan is over."""
        changed = False
        while self.steps and self.steps[0]["until"] is not None and self.steps[0]["until"] <= now:
            self.start = self.steps.pop(0)["until"]
            changed = True
        return changed

    def over(self, now):
        return not self.steps or (self.steps[-1]["until"] is not None and self.steps[-1]["until"] <= now)

    def current(self, now):
        """(start, until, use) of the step on now, or None once the plan is over."""
        for span in self.spans():
            if span[1] is None or span[1] > now:
                return span
        return None

    def share(self, kind, now):
        """The % of kind's window the plan allows now (None: it says nothing of it, /stop-at's)."""
        span = self.current(now)
        if span is None:
            return None
        return span[2] if kind == "five_hour" else self.weekly

    def changes(self, now):
        """When the next step begins, or the plan ends (None: never)."""
        span = self.current(now)
        return span[1] if span is not None else None

    def resumes(self, now, ends):
        """When work stopped by the plan may go on again (ends: when this 5-hour window resets):
        this window's reset if the step allows some of the next one too, else the next step that
        allows some, else the plan's end. None if it allows none from here on."""
        for start, until, use in self.spans():
            if until is not None and until <= now:
                continue
            if start > now and use > 0:
                return start
            if start <= now and use > 0 and ends and ends > now and (until is None or ends < until):
                return ends
            if until is None:
                return None
        return self.steps[-1]["until"] if self.steps else None

    def describe(self, now, ends=None, usual="as usual", tz=None):
        """The plan in a sentence, by its windows where its times are their resets: "Using all of
        this window (to 2:40pm) and the next (to 7:40pm), then nothing from 7:40pm on." usual:
        what follows a plan that ends (/stop-at's)."""
        ends = ends if ends and ends > now else None
        resets = window_ends(ends, max([s["until"] for s in self.steps if s["until"]] or [0]))
        parts = []
        for start, until, use in self.spans():
            if until is not None and until <= now:
                continue
            what, of = words(use), "in" if use == 0 else "of"
            started = start <= now
            if until is None:
                parts.append(f"{what} from {'now' if started else clock(start, now, tz)} on")
                continue
            first = 0 if started and resets and until >= resets[0] - SNAP else \
                None if started or near(resets, start) is None else near(resets, start) + 1
            last = near(resets, until)
            if last is not None and first is not None and last >= first:
                parts.append(f"{what} {of} {self.windows(first, last, resets, now, tz)}")
            elif started:
                parts.append(f"{what} until {clock(until, now, tz)}")
            else:
                parts.append(f"{what} from {clock(start, now, tz)} until {clock(until, now, tz)}")
        if not parts:
            return "The usage plan is over."
        text = "Using " + ", then ".join(parts)
        if self.steps[-1]["until"] is not None:
            text += f", then {usual} from {clock(self.steps[-1]['until'], now, tz)}"
        if self.weekly is not None:
            text += f"; weekly stops at {self.weekly}% meanwhile"
        return text + "."

    @staticmethod
    def windows(first, last, resets, now, tz):
        """ "this window (to 2:40pm) and the next (to 7:40pm)", for windows first to last (0: this one)."""
        name = {0: "this window", 1: "the next window", 2: "the window after next"}.get(
            first, f"the window from {clock(resets[first - 1], now, tz)}" if first else "")
        if last - first >= 3:
            return f"{name} and the {last - first} after it (to {clock(resets[last], now, tz)})"
        names = [name] + ["the next", "the one after"][:last - first] if first == 0 else \
            [name] + ["the one after", "the one after that"][:last - first]
        listed = [f"{n} (to {clock(resets[k], now, tz)})" for n, k in zip(names, range(first, last + 1))]
        return listed[0] if len(listed) == 1 else ", ".join(listed[:-1]) + " and " + listed[-1]

    def short(self, now, tz=None):
        """For the footer: "plan all till 7:40pm, then none"."""
        span = self.current(now)
        if span is None:
            return ""
        _, until, use = span
        what = {100: "all", 0: "none"}.get(use, f"≤{use}%")
        if until is None:
            return f"plan {what} from now on" if use == 0 else f"plan {what}"
        later = next((s["use"] for s in self.steps if s["until"] is None or s["until"] > until), None)
        then = "usual" if later is None else {100: "all", 0: "none"}.get(later, f"≤{later}%")
        return f"plan {what} till {clock(until, now, tz)}, then {then}"
