"""/budget: how much of the 5-hour plan window one task may use. The window's own turns and
every /manager thread's (and theirs) count together; once they reach it, they all stop.

Claude Code only says how much of the plan the whole account has used (other windows, other
computers, claude.ai), so a task's share is counted from its own replies instead: each one's
tokens priced at API rates (stats.PRICES), as they stream in, then turned into % of the 5-hour
window at RATE, API dollars per 1%. Anthropic doesn't publish that rate. The default is hyde's
own: the three 5-hour windows it used up alone (Oct 24, 26 and 28, 2026) spent $22.2, $19.1 and
$21.7 of Opus at API prices getting there, about $0.21 per 1%. Each budgeted task then refines
it (learn()): the API dollars all of hyde's Claude Codes spent while it ran against how far the
5-hour % moved meanwhile, both read from the same machine's logs, so other windows here count
on both sides and only Claude used elsewhere at the time skews it.

Pure apart from spend_between(), which reads the logs; the window runs that off the main loop.
"""

import glob
import json
import os
import re
import time
from datetime import datetime

from . import stats

RATE = {"dollars": 21.0, "percent": 100.0, "tasks": 0}  # the default: one used-up window of hyde's
LEARN_FROM = 5     # a task's observation counts once the 5-hour % moved this many points (it's whole %)
REMEMBER = 400.0   # % of evidence kept: older tasks fade so the rate keeps up with plan changes
IDLE_GRACE = 3.0   # seconds with nothing working before a task counts as finished
CONTEXT = re.compile(r"\s*<budget>.*?</budget>\s*", re.S)  # Budget.context()'s line, in a saved prompt


def calibration(saved):
    """The saved calibration ({"dollars", "percent", "tasks"}), or RATE if there's none that works."""
    try:
        if saved["dollars"] > 0 and saved["percent"] > 0:
            return {"dollars": float(saved["dollars"]), "percent": float(saved["percent"]),
                    "tasks": int(saved.get("tasks") or 0)}
    except (TypeError, KeyError, ValueError):
        pass
    return dict(RATE)


def rate_of(saved):
    """API dollars per 1% of the 5-hour window, from the saved calibration."""
    saved = calibration(saved)
    return saved["dollars"] / saved["percent"]


def learn(saved, dollars, percent):
    """The calibration with one task's observation added: hyde spent `dollars` while the 5-hour
    % rose `percent`. Too little movement to tell, or far off the rate (Claude used on another
    computer at the time), changes nothing. Returns the calibration, new or as it was."""
    saved = calibration(saved)
    if not (percent >= LEARN_FROM and dollars > 0):
        return saved
    rate = rate_of(saved)
    if not rate / 4 <= dollars / percent <= rate * 4:
        return saved
    saved["dollars"] += dollars
    saved["percent"] += percent
    saved["tasks"] += 1
    if saved["percent"] > REMEMBER:
        scale = REMEMBER / saved["percent"]
        saved["dollars"], saved["percent"] = saved["dollars"] * scale, REMEMBER
    return saved


class Meter:
    """API dollars spent by the window's Claude Codes, counted from what they send: each reply's
    tokens as they stream in (message_start, then message_delta's output so far), and each turn's
    total_cost_usd when it ends, which also has what streaming doesn't show (Claude Code's own
    side calls). One running total per Claude Code (an Engine). Resumed, its total_cost_usd starts
    with the conversation's whole history, so only what it rises by from the first one counts."""

    def __init__(self):
        self.engines = {}  # engine -> {"replies": {id: (price, tokens)}, "current": {parent: id},
                           #            "streamed": dollars, "reported": dollars}

    def feed(self, engine, msg):
        """Count a message from engine's Claude Code; True if the total changed."""
        kind = msg.get("type")
        if kind not in ("stream_event", "assistant", "result") or msg.get("_history"):
            return False
        counts = self.engines.setdefault(engine, {"replies": {}, "current": {}, "streamed": 0.0, "reported": 0.0,
                                                  "extra": 0.0, "streamed_at": 0.0})
        parent = msg.get("parent_tool_use_id")
        if kind == "result":
            total = msg.get("total_cost_usd")
            if not isinstance(total, (int, float)) or total <= counts["reported"]:
                return False
            before = self.value(counts)
            resumed = getattr(engine, "resume", None) or getattr(engine, "continue_last", False)
            if counts["reported"] or not resumed:  # (resumed, the first total is mostly history)
                unseen = total - counts["reported"] - (counts["streamed"] - counts["streamed_at"])
                counts["extra"] += max(unseen, 0.0)
            counts["reported"], counts["streamed_at"] = float(total), counts["streamed"]
            return self.value(counts) != before
        if kind == "assistant":
            message = msg.get("message") or {}
            return self.count(counts, message.get("id"), message.get("model"), message.get("usage"))
        event = msg.get("event") or {}
        if event.get("type") == "message_start":
            message = event.get("message") or {}
            counts["current"][parent] = message.get("id")
            return self.count(counts, message.get("id"), message.get("model"), message.get("usage"))
        if event.get("type") == "message_delta":
            return self.count(counts, counts["current"].get(parent), None, event.get("usage"))
        return False

    def count(self, counts, message_id, model, usage):
        if not message_id or not isinstance(usage, dict):
            return False
        price, tokens = counts["replies"].get(message_id, (None, None))
        price = price or stats.price_of(model)
        if price is None:
            return False  # a model with no price (or <synthetic>): total_cost_usd has it at the turn's end
        before = stats.cost_of(price, tokens) if tokens else 0.0
        parts = stats._parts(usage)
        tokens = {k: max(v, (tokens or {}).get(k, 0)) for k, v in parts.items()}  # each kind only grows
        counts["replies"][message_id] = (price, tokens)
        after = stats.cost_of(price, tokens)
        old = self.value(counts)
        counts["streamed"] += after - before
        return self.value(counts) != old

    @staticmethod
    def value(counts):
        return counts["streamed"] + counts["extra"]

    def streamed(self):
        """API dollars streamed so far. Without the turn-end corrections, which are for spend
        from before the last reading of the plan's usage and would look like a jump since it."""
        return sum(counts["streamed"] for counts in self.engines.values())

    def snapshot(self):
        """Each Claude Code's total so far, for a budget to count from."""
        return {engine: self.value(counts) for engine, counts in self.engines.items()}

    def since(self, snapshot):
        """API dollars spent since snapshot, by every Claude Code (ones started since, in full)."""
        return sum(max(self.value(counts) - snapshot.get(engine, 0.0), 0.0) for engine, counts in self.engines.items())


class Budget:
    """One task's budget: `limit` % of the 5-hour window, counted from when it was set. It waits
    ("set") until something is working, runs ("running") until the window and every thread have
    been idle IDLE_GRACE seconds (the task is done) or it's used up."""

    def __init__(self, limit, meter, rate, five_hour=None, window_end=None):
        self.limit = limit
        self.meter = meter
        self.rate = rate
        self.start = meter.snapshot()
        self.started = time.time()
        self.five_hour = five_hour      # the plan's 5-hour % when it was set, for learn()
        self.window_end = window_end    # and when that window ends: a reset in between spoils it
        self.state = "set"
        self.idle_since = None

    @property
    def dollars(self):
        return self.meter.since(self.start)

    @property
    def used(self):
        """% of the 5-hour window used so far."""
        return self.dollars / self.rate

    @property
    def left(self):
        return max(self.limit - self.used, 0.0)

    @property
    def reached(self):
        return self.used >= self.limit

    def idle(self, working, now=None):
        """Called every second or so with whether anything is working; True once the task is done."""
        now = time.monotonic() if now is None else now
        if working:
            self.state, self.idle_since = "running", None
            return False
        if self.state != "running":
            return False
        if self.idle_since is None:
            self.idle_since = now
        return now - self.idle_since >= IDLE_GRACE

    def context(self):
        """A line for Jarvis with each prompt and thread update, so it plans within the budget."""
        return (f"<budget>This task has a budget of {pct(self.limit)} of the owner's 5-hour plan window; "
                f"about {pct(self.used)} is used so far, {pct(self.left)} left. When it runs out, the window "
                "stops you and every thread. Plan to finish within it: cheaper models and fewer threads where "
                "they'll do.</budget>")


def without_context(text):
    """A prompt as you typed it: without the <budget> line the window sent along with it."""
    return CONTEXT.sub("\n\n", text).strip() if "<budget>" in text else text


def pct(value):
    """12.0 -> "12%", 3.14 -> "3.1%", 0.04 -> "0.04%"."""
    if value >= 10 or value == int(value):
        return f"{value:.0f}%"
    return f"{value:.1f}%" if value >= 1 else f"{value:.2g}%"


def parse(text):
    """ "20%", "20", "12.5%" -> the limit; anything else (or not above 0, or over 100) -> None."""
    try:
        value = float(text.strip().removesuffix("%"))
    except ValueError:
        return None
    return value if 0 < value <= 100 else None


def spend_between(start, end, projects=None):
    """API dollars every Claude Code on this machine spent between two times (epoch seconds),
    from the saved conversations (subagents' too)."""
    projects = projects or os.path.join(stats.CLAUDE_DIR, "projects")
    seen, total = set(), 0.0
    for path in glob.glob(os.path.join(projects, "**", "*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(path) < start:
                continue
            f = open(path, errors="replace")
        except OSError:
            continue
        with f:
            for line in f:
                if '"usage"' not in line or '"assistant"' not in line:
                    continue
                try:
                    record = json.loads(line)
                    at = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00")).timestamp()
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
                message = record.get("message") or {}
                price = stats.price_of(message.get("model"))
                if (record.get("type") != "assistant" or not start <= at <= end or price is None
                        or not message.get("usage") or message.get("id") in seen):
                    continue
                seen.add(message.get("id"))  # every block of a reply repeats the same usage
                total += stats.cost_of(price, stats._parts(message["usage"]))
    return total
