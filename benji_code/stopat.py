"""/stop-at: Benji stops when the plan itself reaches a share of its 5-hour or weekly window.

Unlike /budget, which counts one task's own tokens, these go by the plan's usage as Claude Code
reports it, the whole account's (every window, claude.ai). The 5-hour one stops at 95% unless
changed, the weekly one at 100%. A one-time 5-hour threshold ("/stop-at once 100") replaces the
5-hour one for the window it's set in only; once that window resets, the usual one is back. So
overnight with /keepitgoin on, `/stop-at once 100` uses all of the first window, then 95% of
each window after it.

When one is reached, the window stops its turn and every thread's, as /budget does, and with
/keepitgoin on carries on by itself when that window resets (app.plan_stop_over). Something you
send yourself while past one goes ahead: that threshold is waived until its window resets.

A usage plan (usageplan.py: "all of this window and the next, none from 7:40 on") stands in
for the 5-hour threshold while it lasts, and for the weekly one if it gives one.

The plan's own readings decide: every reply's, from Benji and every thread, and get_usage's.
An estimate from tokens only stands in while none has come for a while (app.USAGE_STALE).

Pure; the window keeps one StopAt and saves what to_settings() gives it.
"""

import time

from . import usageplan

KINDS = ("five_hour", "seven_day")
DEFAULTS = {"five_hour": 95, "seven_day": 100}
LABELS = {"five_hour": "5-hour", "seven_day": "weekly"}
NAMES = {"5h": "five_hour", "5-hour": "five_hour", "5hour": "five_hour", "session": "five_hour",
         "week": "seven_day", "weekly": "seven_day", "7d": "seven_day"}
RECHECK = 300  # seconds: a window still over its threshold when it should have reset is checked again


def percent(text):
    """ "95", "95%" -> 95; anything else, or not 1 to 100 -> None."""
    try:
        value = float(text.strip().removesuffix("%"))
    except ValueError:
        return None
    return (int(value) if value == int(value) else value) if 1 <= value <= 100 else None


class StopAt:
    def __init__(self, saved=None):
        saved = saved if isinstance(saved, dict) else {}
        self.limits = {}   # kind -> % (None: off)
        for kind in KINDS:
            value = saved.get(kind, DEFAULTS[kind])
            self.limits[kind] = None if value is False else value if isinstance(value, (int, float)) \
                and 1 <= value <= 100 else DEFAULTS[kind]
        once = saved.get("once")
        self.once = None   # {"percent", "until"}: the one-time 5-hour threshold, until its window ends
        if isinstance(once, dict) and isinstance(once.get("percent"), (int, float)):
            self.once = {"percent": once["percent"], "until": once.get("until")}
        self.plan = usageplan.Plan.from_settings(saved.get("plan"))  # the usage plan, if one's set
        self.waived = {}   # kind -> when its window resets: you went on past it

    def to_settings(self):
        """What to save: only what differs from the defaults (False for off)."""
        saved = {kind: (False if value is None else value) for kind, value in self.limits.items()
                 if value != DEFAULTS[kind]}
        if self.once is not None:
            saved["once"] = dict(self.once)
        if self.plan is not None:
            saved["plan"] = self.plan.to_settings()
        return saved or None

    def window(self, ends):
        """The 5-hour window's end, as the plan last said: the one-time threshold set before it was
        known belongs to it."""
        if self.once is not None and self.once["until"] is None and ends:
            self.once["until"] = ends
            return True
        return False

    def expire(self, now=None):
        """Drop the one-time threshold, the usage plan's steps that are over (the plan, once
        they all are) and waivers whose window has reset; True if anything saved went."""
        now = time.time() if now is None else now
        changed = False
        if self.once is not None and self.once["until"] and self.once["until"] <= now:
            self.once, changed = None, True
        if self.plan is not None and self.plan.expire(now):
            changed = True
            if self.plan.over(now):
                self.plan = None
        for kind, until in list(self.waived.items()):
            if until and until <= now:  # (not known when: the 5-hour one goes when the window's over)
                del self.waived[kind]
        return changed

    def threshold(self, kind, now=None):
        """The % kind stops at now (None: it doesn't): the usage plan's first, then the one-time one."""
        self.expire(now)
        if kind in self.waived:
            return None
        if self.planned(kind, now):
            return self.plan.share(kind, time.time() if now is None else now)
        if kind == "five_hour" and self.once is not None:
            return self.once["percent"]
        return self.limits[kind]

    def planned(self, kind, now=None):
        """Whether the usage plan decides kind's threshold now."""
        now = time.time() if now is None else now
        return self.plan is not None and self.plan.share(kind, now) is not None

    def follow(self, saved):
        """Take on what was saved, perhaps by another window; what's waived here stays."""
        self.limits, self.once, self.plan = saved.limits, saved.once, saved.plan

    def waive(self, kind, until):
        self.waived[kind] = until

    def describe(self, now=None):
        """One line for /stop-at: what each window stops at."""
        now = time.time() if now is None else now
        self.expire(now)
        parts = []
        for kind in KINDS:
            limit = self.limits[kind]
            text = f"{LABELS[kind]} {limit}%" if limit is not None else f"{LABELS[kind]} off"
            if kind == "five_hour" and self.once is not None:
                text = f"5-hour {self.once['percent']}% this window (then {limit}%)" if limit is not None else \
                    f"5-hour {self.once['percent']}% this window (then off)"
            if self.planned(kind, now):
                text = f"{LABELS[kind]} {self.plan.share(kind, now)}% for now, by the usage plan"
            if kind in self.waived:
                text += ", waived until it resets"
            parts.append(text)
        return "; ".join(parts)
