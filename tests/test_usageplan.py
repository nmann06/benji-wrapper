"""The usage plan: its steps from what the window's Claude sends, what it allows when, and the
window following it end to end."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from test_app import epoch, home, make, notices, plan, read_plan, ready, send, until

from benji_code import stopat, usageplan

TZ = ZoneInfo("America/Toronto")
HOUR = 3600


def at(text):
    """Epoch seconds of a Toronto time on 2026-12-06 ("11:05"), or a full one."""
    return datetime.fromisoformat(text if "-" in text else f"2026-12-06 {text}").replace(tzinfo=TZ).timestamp()


NOW, ENDS = at("11:05"), at("14:40")


def build(*steps, **kw):
    return usageplan.build(list(steps), NOW, kw.pop("ends", ENDS), tz=TZ, **kw)


def test_the_owners_example_reads_back_by_its_windows():
    made = build({"use": "all", "until": "14:40"}, {"use": "all", "until": "19:40"}, {"use": "none"})
    assert made.steps == [{"use": 100, "until": at("19:40")}, {"use": 0, "until": None}]  # the two alls are one
    assert made.describe(NOW, ENDS, tz=TZ) == \
        "Using all of this window (to 2:40pm) and the next (to 7:40pm), then nothing from 7:40pm on."
    assert made.short(NOW, tz=TZ) == "plan all till 7:40pm, then none"
    assert made.share("five_hour", at("19:39")) == 100 and made.share("five_hour", at("19:40")) == 0
    assert made.share("five_hour", at("2026-12-09 12:00")) == 0 and not made.over(at("2026-12-09 12:00"))
    assert made.share("seven_day", NOW) is None  # the weekly one stays /stop-at's


def test_windows_by_name_and_times_that_are_not_resets():
    made = build({"use": "all", "until": "2:40pm"}, {"use": "none", "until": "7:40pm"}, {"use": "50%"})
    assert made.describe(NOW, ENDS, tz=TZ) == ("Using all of this window (to 2:40pm), then nothing in the next "
                                               "window (to 7:40pm), then up to 50% from 7:40pm on.")
    made = build({"use": "all", "until": "18:00"})
    assert made.describe(NOW, ENDS, usual="the usual 95% stop-at", tz=TZ) == \
        "Using all until 6pm, then the usual 95% stop-at from 6pm."
    made = build({"use": "none", "until": "19:40"}, {"use": "all", "until": "2026-12-07 05:40"})
    assert made.describe(NOW, ENDS, tz=TZ) == ("Using nothing in this window (to 2:40pm) and the next (to 7:40pm), "
                                               "then all of the window after next (to 12:40am tomorrow) and the one "
                                               "after (to 5:40am tomorrow), then as usual from 5:40am tomorrow.")
    # A reset read a second off from when it was set is still the same window.
    assert build({"use": "all", "until": "14:40"}).describe(NOW, ENDS + 1, tz=TZ) == \
        "Using all of this window (to 2:40pm), then as usual from 2:40pm."


def test_times_are_local_and_follow_one_another():
    assert usageplan.parse_time("7:40pm", NOW, TZ) == at("19:40")
    assert usageplan.parse_time("7pm", NOW, TZ) == at("19:00")
    assert usageplan.parse_time("7:40", NOW, TZ) == at("2026-12-07 07:40")  # 24-hour: the next 7:40 is tomorrow
    assert usageplan.parse_time("12:40am", at("19:40"), TZ) == at("2026-12-07 00:40")
    assert usageplan.parse_time("2026-12-07 07:40", NOW, TZ) == at("2026-12-07 07:40")
    assert usageplan.parse_time("2026-12-07T12:40:00+00:00", NOW, TZ) == at("2026-12-07 07:40")
    for bad in ("7", "25:00", "13pm", "soon", ""):
        assert usageplan.parse_time(bad, NOW, TZ) is None
    # Bare times come one after another: 2:40 then 7:40 then 12:40 is overnight.
    made = build({"use": "all", "until": "2:40pm"}, {"use": "50%", "until": "7:40pm"}, {"use": "none", "until": "00:40"})
    assert [s["until"] for s in made.steps] == [at("14:40"), at("19:40"), at("2026-12-07 00:40")]
    assert build({"use": "all", "until": "14:41"}).steps[0]["until"] == ENDS  # a minute off a reset is the reset


def test_what_the_window_claude_gets_wrong_is_said():
    for steps, says in [([], "at least one step"),
                        ([{"use": "most", "until": "14:40"}], "Step 1: use is"),
                        ([{"use": "all"}, {"use": "none"}], "only the last step"),
                        ([{"use": "all", "until": "whenever"}], "isn't a time"),
                        ([{"use": "all", "until": "2026-12-06 09:00"}], "isn't after now"),
                        ([{"use": "all", "until": "2026-12-06 19:40"}, {"use": "none", "until": "2026-12-06 14:40"}],
                         "isn't after the step before")]:
        with pytest.raises(ValueError, match=says):
            usageplan.build(steps, NOW, ENDS, tz=TZ)
    with pytest.raises(ValueError, match="weekly"):
        build({"use": "all"}, weekly=0)
    assert usageplan.share_of("50%") == 50 and usageplan.share_of(12.5) == 12.5 and usageplan.share_of("None") == 0
    assert usageplan.share_of(101) is None and usageplan.share_of(True) is None


def test_when_held_work_may_go_on():
    made = build({"use": "none", "until": "19:40"}, {"use": "all"})
    assert made.resumes(NOW, ENDS) == at("19:40")  # not at 2:40: the next window is none too
    made = build({"use": "50%", "until": "19:40"}, {"use": "none"})
    assert made.resumes(NOW, ENDS) == ENDS  # 50% of the next window as well
    assert made.resumes(at("15:00"), at("19:40")) is None  # its 50% used, then none for good
    assert build({"use": "none", "until": "18:00"}).resumes(NOW, ENDS) == at("18:00")  # the plan's over then
    assert build({"use": "all", "until": "18:00"}, {"use": "none"}).changes(NOW) == at("18:00")


def test_saved_and_followed_with_stop_at():
    made = build({"use": "all", "until": "19:40"}, {"use": "none"}, weekly=80)
    stop = stopat.StopAt({"five_hour": 90, "plan": made.to_settings()})
    assert stop.threshold("five_hour", now=NOW) == 100 and stop.threshold("seven_day", now=NOW) == 80
    assert stop.threshold("five_hour", now=at("20:00")) == 0 and stop.planned("five_hour", now=at("20:00"))
    assert "5-hour 0% for now, by the usage plan" in stop.describe(now=at("20:00"))
    stop.waive("five_hour", at("21:00"))  # you went on past it
    assert stop.threshold("five_hour", now=at("20:00")) is None
    assert stopat.StopAt(stop.to_settings()).plan.steps == [{"use": 0, "until": None}]  # 7:40's step is over
    ends = stopat.StopAt({"plan": build({"use": "none", "until": "18:00"}).to_settings()})
    assert ends.threshold("five_hour", now=at("17:00")) == 0
    assert ends.expire(now=at("18:00")) and ends.plan is None and ends.threshold("five_hour", now=at("18:00")) == 95
    assert ends.to_settings() is None
    assert stopat.StopAt({"plan": {"steps": [{"use": "lots"}], "start": 0}}).plan is None


# The window following it ------------------------------------------------------------------------

def local(when):
    return datetime.fromtimestamp(when).strftime("%Y-%m-%d %H:%M")


def holds(app):
    return [n for n in notices(app) if "usage plan" in n.lower() and ("Stopping" in n or "usage at ~" in n)]


async def call(app, name, arguments=None):
    reply = await app.handle_window_mcp("window", {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                                   "params": {"name": name, "arguments": arguments or {}}})
    result = reply["result"]
    return result["content"][0]["text"], result["isError"]


async def test_the_window_claude_sets_it_and_new_windows_keep_it(home, epoch):
    plan(home, epoch, 10, seven_day=30)
    app = make(home)
    async with app.run_test(size=(180, 40)) as pilot:
        await ready(pilot)
        await read_plan(pilot, 10)
        listed = await app.handle_window_mcp("window", {"jsonrpc": "2.0", "id": 8, "method": "tools/list"})
        assert usageplan.NAMES <= {t["name"] for t in listed["result"]["tools"]}
        shown, failed = await call(app, "show_usage_plan")
        assert not failed and f"resets {local(app.session_ends)}" in shown and "No usage plan" in shown
        assert local(app.session_ends + 5 * HOUR) in shown and "Weekly: 30% used" in shown
        nxt = app.session_ends + 5 * HOUR
        text, failed = await call(app, "set_usage_plan", {"steps": [
            {"use": "all", "until": local(app.session_ends)}, {"use": "all", "until": local(nxt)}, {"use": "none"}]})
        clock = lambda when: usageplan.clock(when, epoch.time())
        assert not failed and text.startswith(
            f"Set. Using all of this window (to {clock(app.session_ends)}) and the next (to {clock(nxt)}), "
            f"then nothing from {clock(nxt)} on.")
        assert f"plan all till {clock(nxt)}, then none" in app.footer.right
        saved = json.loads((home / "benji-window.json").read_text())["stop_at"]["plan"]
        assert saved["steps"] == [{"use": 100, "until": nxt}, {"use": 0, "until": None}]
        text, failed = await call(app, "set_usage_plan", {"steps": [{"use": "all", "until": "yesterday"}]})
        assert failed and "Nothing changed" in text and app.stop_at.plan.steps[0]["until"] == nxt
    again = make(home)  # a window opened later follows it
    async with again.run_test(size=(180, 40)) as pilot:
        await ready(pilot)
        assert again.stop_at.plan is not None and "plan all till" in again.footer.right
        await send(pilot, "/usage-plan")
        await until(pilot, lambda: any("Using all of" in n for n in notices(again)))
        await send(pilot, "/usage-plan off")
        await until(pilot, lambda: any("Usage plan cleared" in n for n in notices(again)))
        assert again.stop_at.plan is None and "plan" not in json.loads((home / "benji-window.json").read_text())


async def test_it_holds_every_thread_through_none_then_carries_on(home, epoch):
    plan(home, epoch, 10)
    app = make(home)
    async with app.run_test(size=(180, 40)) as pilot:
        await ready(pilot)
        await read_plan(pilot, 10)
        await send(pilot, '/manager "spend in threads"')
        await until(pilot, lambda: app.manager is not None and len(app.manager.threads) == 2)
        one, two = app.manager.threads
        await until(pilot, lambda: one.busy and two.busy)
        reset = app.session_ends
        # None for the rest of this window, then up to 15% of each one after.
        text, failed = await call(app, "set_usage_plan", {"steps": [{"use": "none", "until": local(reset)},
                                                                     {"use": "15%"}]})
        assert not failed and "Using nothing in this window" in text
        await until(pilot, lambda: one.look == "paused" and two.look == "paused" and not app.busy, timeout=15)
        assert "The usage plan allows none of the plan's usage now. Stopping" in holds(app)[0]
        assert app.plan_stop["resets"] == reset and "usage plan: none till" in app.footer.right
        assert (await app.manager.call("start_thread", {"title": "More", "prompt": "hello"}))[1]
        # The window resets: the plan allows some again, and they carry on until it's used.
        epoch.offset += reset - epoch.time() + 1
        plan(home, epoch, 0, ends_in=5 * HOUR)
        app.plan_boundary()
        await until(pilot, lambda: one.busy and two.busy)
        await until(pilot, lambda: len(holds(app)) == 2 and one.look == "paused" and two.look == "paused", timeout=20)
        assert "(the usage plan's 15%)" in holds(app)[1] and "carries on at" in holds(app)[1]
        assert app.plan_stop["resets"] == app.session_ends


async def test_what_you_send_goes_past_a_plan_of_none(home, epoch):
    plan(home, epoch, 10)
    app = make(home)
    async with app.run_test(size=(180, 40)) as pilot:
        await ready(pilot)
        await read_plan(pilot, 10)
        text, failed = await call(app, "set_usage_plan", {"steps": [{"use": "none"}]})
        assert not failed and "Using nothing from now on." in text and "plan none from now on" in app.footer.right
        await send(pilot, "hello")
        await until(pilot, lambda: "Hello, sir. How may I help?" in
                    [e.text.strip() for e in app.transcript.children if hasattr(e, "text")] and not app.busy)
        assert any("The usage plan allows none now: going on since you asked" in n for n in notices(app))
        assert "five_hour" in app.stop_at.waived and app.plan_stop is None
        text, failed = await call(app, "clear_usage_plan")
        assert not failed and text.startswith("Cleared.") and app.stop_at.plan is None
