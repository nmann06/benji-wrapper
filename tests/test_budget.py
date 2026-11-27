import datetime as dt
import json

import pytest

from jarvis_code import budget, stats

HAIKU = "claude-haiku-5-5"


def start(mid, parent=None, model=HAIKU, **usage):
    return {"type": "stream_event", "parent_tool_use_id": parent,
            "event": {"type": "message_start", "message": {"id": mid, "model": model, "usage": usage}}}


def delta(parent=None, **usage):
    return {"type": "stream_event", "parent_tool_use_id": parent, "event": {"type": "message_delta", "usage": usage}}


def reply(mid, parent=None, model=HAIKU, **usage):
    return {"type": "assistant", "parent_tool_use_id": parent,
            "message": {"id": mid, "model": model, "content": [], "usage": usage}}


def test_meter_counts_replies_as_they_stream():
    meter, engine = budget.Meter(), object()
    assert meter.feed(engine, start("m1", input_tokens=1_000_000, output_tokens=1))
    assert meter.since({}) == pytest.approx(0.1 + 0.5e-6)  # Haiku 5.5: $0.10 a million in
    assert meter.feed(engine, delta(output_tokens=1_000_000))  # the output so far, not more of it
    assert not meter.feed(engine, reply("m1", input_tokens=1_000_000, output_tokens=1))  # the same reply again
    assert meter.since({}) == pytest.approx(0.6)
    # A subagent's reply streams alongside, and a delta goes with its own stream's reply.
    meter.feed(engine, start("m2", parent="toolu_1", cache_read_input_tokens=1_000_000))
    meter.feed(engine, delta(parent="toolu_1", output_tokens=200_000))
    assert meter.since({}) == pytest.approx(0.6 + 0.01 + 0.1)
    assert not meter.feed(engine, reply("x", model="<synthetic>", input_tokens=5))
    assert not meter.feed(engine, {**reply("h", input_tokens=5), "_history": True})


def test_meter_takes_the_turns_reported_cost_when_its_more():
    meter, engine, other = budget.Meter(), object(), object()
    meter.feed(engine, start("m1", input_tokens=1_000_000))
    assert meter.feed(engine, {"type": "result", "total_cost_usd": 0.25})  # with Claude Code's side calls
    assert meter.since({}) == pytest.approx(0.25)
    assert not meter.feed(engine, {"type": "result", "total_cost_usd": 0.2})
    mark = meter.snapshot()
    meter.feed(other, start("o1", model="claude-opus-5-5", output_tokens=100_000))  # a thread started since
    meter.feed(engine, {"type": "result", "total_cost_usd": 0.35})  # counts from its process's start
    assert meter.since(mark) == pytest.approx(2.0 + 0.1)


def test_budget_in_percent_of_the_window():
    meter, engine = budget.Meter(), object()
    meter.feed(engine, start("before", input_tokens=10_000_000))  # spent before it was set
    b = budget.Budget(10, meter, rate=0.2)
    assert b.used == 0 and not b.reached and b.left == 10
    meter.feed(engine, start("m1", input_tokens=10_000_000))  # $1: 5%
    assert b.used == pytest.approx(5) and b.left == pytest.approx(5)
    meter.feed(engine, start("m2", input_tokens=10_000_000))
    assert b.reached
    assert "budget of 10%" in b.context() and "about 10% is used so far, 0% left" in b.context()


def test_a_task_ends_once_nothing_has_worked_for_a_moment():
    b = budget.Budget(10, budget.Meter(), rate=0.2)
    assert not b.idle(False, now=0) and not b.idle(False, now=100)  # it hasn't started
    assert not b.idle(True, now=101)
    assert not b.idle(False, now=102)
    assert not b.idle(True, now=103)  # a thread update came in: the task goes on
    assert not b.idle(False, now=104)
    assert b.idle(False, now=104 + budget.IDLE_GRACE)


def test_the_rate_learns_from_tasks_within_reason():
    assert budget.rate_of(None) == pytest.approx(0.21)
    assert budget.rate_of({"dollars": "x"}) == pytest.approx(0.21)
    saved = budget.learn(None, 3.0, 10)  # $0.30 per 1% this time
    assert saved["tasks"] == 1 and budget.rate_of(saved) == pytest.approx(24 / 110)
    assert budget.learn(saved, 3.0, 4) == saved  # moved too little to tell
    assert budget.learn(saved, 30.0, 10) == saved  # far off: Claude used elsewhere meanwhile
    for _ in range(100):
        saved = budget.learn(saved, 3.0, 10)
    assert saved["percent"] == budget.REMEMBER and budget.rate_of(saved) == pytest.approx(0.3, abs=0.01)


def test_parse_and_pct():
    assert budget.parse("20%") == 20 and budget.parse("12.5") == 12.5
    assert budget.parse("0") is None and budget.parse("101%") is None and budget.parse("lots") is None
    assert [budget.pct(v) for v in (20, 12.4, 3.14, 0.04, 0)] == ["20%", "12%", "3.1%", "0.04%", "0%"]


def test_without_context():
    sent = "<budget>This task has a budget of 5%.</budget>\n\nfix the tests"
    assert budget.without_context(sent) == "fix the tests"
    update = '<thread-update thread="1">done</thread-update>\n\n<budget>2% left</budget>'
    assert budget.without_context(update) == '<thread-update thread="1">done</thread-update>'
    assert budget.without_context("plain") == "plain"


def test_spend_between_reads_this_computers_logs(tmp_path):
    def line(mid, when, model=HAIKU, **usage):
        return json.dumps({"type": "assistant", "timestamp": when.astimezone(dt.timezone.utc).isoformat(),
                           "message": {"id": mid, "model": model, "usage": usage}}) + "\n"
    t0 = dt.datetime(2026, 11, 7, 12, tzinfo=dt.timezone.utc)
    (tmp_path / "p" / "s1" / "subagents").mkdir(parents=True)
    (tmp_path / "p" / "s1.jsonl").write_text(
        line("a", t0, input_tokens=1_000_000) + line("a", t0, input_tokens=1_000_000)  # one reply, two blocks
        + line("b", t0 - dt.timedelta(hours=1), input_tokens=1_000_000)  # before
        + line("c", t0, model="<synthetic>", input_tokens=1_000_000))
    (tmp_path / "p" / "s1" / "subagents" / "a1.jsonl").write_text(line("d", t0, output_tokens=1_000_000))
    start = (t0 - dt.timedelta(minutes=5)).timestamp()
    assert budget.spend_between(start, start + 600, str(tmp_path)) == pytest.approx(0.1 + 0.5)
