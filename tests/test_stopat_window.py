"""/stop-at end to end: each way it once failed to stop, or stopped at a % the plan wasn't at."""

import json
import os
import signal
import subprocess
import sys
import time

import pytest
from test_app import FAKE, epoch, home, make, notices, plan, read_plan, ready, send, stops, until, user_prompts

from jarvis_code import app as app_module, budget, stopat


async def manager_on(pilot, at=90):
    await send(pilot, f"/stop-at {at}")
    await send(pilot, "/manager")
    await until(pilot, lambda: pilot.app.manager is not None and pilot.app.engine_state == "running")


async def test_bare_number_sets_the_five_hour_threshold(home, epoch):
    plan(home, epoch, 10)
    app = make(home)
    async with app.run_test() as pilot:
        await ready(pilot)
        await send(pilot, "/stop-at 90")
        await until(pilot, lambda: app.stop_at.limits["five_hour"] == 90)
        assert app_module.load_setting("stop_at", None) == {"five_hour": 90}


async def test_idle_coordinator_every_level_stops_at_90_then_the_window_resets(home, epoch, monkeypatch):
    monkeypatch.setattr(app_module, "USAGE_STALE", 999)
    plan(home, epoch, 82, events=True)
    app = make(home)
    async with app.run_test(size=(180, 40)) as pilot:
        await ready(pilot)
        await manager_on(pilot)
        await app.manager.start_thread("Boss", "costly", manager=True)
        boss = app.manager.threads[0]
        await until(pilot, lambda: boss.status == "working")
        await app.manager.start_thread("Sub", "costly", parent=boss)
        sub = app.manager.threads[1]
        await until(pilot, lambda: sub.status == "working" and app.usage.get("five_hour") == 82)
        assert not app.busy and not stops(app)
        plan(home, epoch, 90, events=True, cached=82)  # only the threads' own replies say so
        await until(pilot, lambda: boss.look == sub.look == "paused", timeout=6)
        assert app.usage["five_hour"] == 90 and "stop-at 90%" in stops(app)[0] and "5-hour 90%" in app.footer.right
        assert (await app.manager.call("start_thread", {"title": "More", "prompt": "hello"}))[1]
        await boss.send("more work")  # sent as the stop came
        await pilot.pause(0.3)
        assert "more work" not in user_prompts(home) and boss.look == "paused"
        stop = app.plan_stop
        epoch.offset += stop["resets"] - epoch.time() + 1
        plan(home, epoch, 3, ends_in=18000, events=True)
        await app.plan_stop_over(stop)
        await until(pilot, lambda: boss.busy and sub.busy and app.usage.get("five_hour") == 3)
        await pilot.pause(0.5)
        assert app.plan_stop is None and app.plan_used("five_hour") < 101 and len(stops(app)) == 1


async def test_estimate_does_not_overrule_a_reading_or_pass_100(home, epoch, monkeypatch):
    monkeypatch.setattr(app_module, "USAGE_STALE", 999)
    plan(home, epoch, 80)
    app = make(home)
    async with app.run_test() as pilot:
        await ready(pilot)
        await read_plan(pilot, 80)
        await send(pilot, "costly")
        await pilot.pause(2)
        assert app.busy and not stops(app) and app.plan_used("five_hour") <= 100
        app.budget_rate = 1e-9
        assert app.plan_used("five_hour") <= 100
        plan(home, epoch, 80, fails=True)  # no readings to go by any more: the estimate stops it
        app_module.USAGE_STALE = 0
        await until(pilot, lambda: stops(app) and not app.busy)
        assert "estimated" in stops(app)[0] and app.plan_stop["used"] <= 100


async def test_an_older_copy_does_not_lower_the_reading(home, epoch):
    plan(home, epoch, 88)
    app = make(home)
    async with app.run_test() as pilot:
        await ready(pilot)
        await read_plan(pilot, 88)
        plan(home, epoch, 88, cached=70)
        app.refresh_usage()
        await pilot.pause(0.5)
        assert app.usage["five_hour"] == 88


async def test_only_a_real_reading_or_this_windows_stop_is_waived(home, epoch):
    plan(home, epoch, 40)
    app = make(home)
    async with app.run_test() as pilot:
        await ready(pilot)
        await read_plan(pilot, 40)
        app.usage_mark = -1.0  # the estimate alone is past it
        await app.go_past_stops()
        assert not app.stop_at.waived
        app.plan_stop = {"kind": "five_hour", "limit": 95, "used": 96, "resets": epoch.time() - 5, "carry": False}
        await app.go_past_stops()
        assert not app.stop_at.waived


async def test_another_window_keeps_the_threshold_set_here(home, epoch):
    plan(home, epoch, 10)
    app = make(home)
    async with app.run_test() as pilot:
        await ready(pilot)
        await read_plan(pilot, 10)
        app_module.save_setting("stop_at", {"five_hour": 90})  # by another window
        await send(pilot, "/stop-at week 80")
        await until(pilot, lambda: app.stop_at.limits["seven_day"] == 80)
        assert app_module.load_setting("stop_at", None) == {"five_hour": 90, "seven_day": 80}


async def test_a_turn_that_starts_itself_while_stopped_is_stopped(home, epoch):
    plan(home, epoch, 50)
    app = make(home)
    async with app.run_test() as pilot:
        await ready(pilot)
        await manager_on(pilot)
        await app.manager.start_thread("One", "hello")
        one = app.manager.threads[0]
        await until(pilot, lambda: one.look == "done")
        await pilot.pause(0.3)
        app.plan_stop = {"kind": "five_hour", "limit": 90, "used": 90, "resets": epoch.time() + 600, "carry": False}
        await one.engine.send("costly")  # as a background task finishing wakes it
        await until(pilot, lambda: one.look == "paused")


def test_a_resumed_sessions_history_is_not_new_spend():
    class Resumed:
        resume, continue_last = "session", False
    meter, engine = budget.Meter(), Resumed()
    assert not meter.feed(engine, {"type": "result", "total_cost_usd": 11.54})
    assert meter.feed(engine, {"type": "result", "total_cost_usd": 12.04})
    assert meter.since({}) == pytest.approx(0.5)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux's parent-death signal")
def test_claude_code_ends_when_its_window_is_killed(tmp_path):
    script = ("import asyncio, sys\nfrom jarvis_code.engine import Engine\n"
              "async def main():\n"
              "    e = Engine(sys.argv[1], None, None, command=[sys.executable, '-c', sys.argv[2]])\n"
              "    async def nothing(*a, **k): return {}\n"
              "    e.request = e.on_message = nothing\n"
              "    await e.start()\n"
              "    print(e.proc.pid, flush=True)\n"
              "    await asyncio.sleep(30)\n"
              "asyncio.run(main())\n")
    window = subprocess.Popen([sys.executable, "-c", script, str(tmp_path), "import time; time.sleep(15)"],
                              stdout=subprocess.PIPE, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        child = int(window.stdout.readline())
        time.sleep(0.5)  # in its main work, not reading stdin
    finally:
        os.kill(window.pid, signal.SIGKILL)  # this test's own child
        window.wait()
    for _ in range(50):
        try:
            if open(f"/proc/{child}/stat").read().split(") ")[1][0] == "Z":
                return
        except FileNotFoundError:
            return
        time.sleep(0.1)
    raise AssertionError("Claude Code outlived its window")
