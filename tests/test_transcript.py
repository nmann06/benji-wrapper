"""A long transcript puts its oldest entries away (unmounted) and the ▲ button brings them back."""

import json

import pytest
from textual.app import App

from benji_code import runs, sessions, widgets
from benji_code.widgets import (AssistantEntry, DoneEntry, EarlierButton, NoticeEntry, ThinkingEntry, ToolEntry,
                                 Transcript, UserEntry, notice)
from test_app import SIZE, entries, home, make, ready, send, text_of, until  # noqa: F401 (home is a fixture)


@pytest.fixture(autouse=True)
def small(monkeypatch):
    """Keep 6 entries mounted, put away past 8, bring back 4 a click."""
    monkeypatch.setattr(widgets, "TRANSCRIPT_KEEP", 6)
    monkeypatch.setattr(widgets, "TRANSCRIPT_MESSAGES", 1000)  # only the entry cap, unless a test sets it
    monkeypatch.setattr(widgets, "TRANSCRIPT_SLACK", 2)
    monkeypatch.setattr(widgets, "TRANSCRIPT_BATCH", 4)


class Box(App):
    """Just a transcript, filled the way the window fills its own (app.add)."""

    def __init__(self):
        super().__init__()
        self.verbose = False
        self.runs = runs.Runs()

    def compose(self):
        yield Transcript()

    async def add(self, widget):
        self.runs.add(widget)
        await self.query_one(Transcript).add_entry(widget)
        return widget


def tool(n, name="Bash"):
    entry = ToolEntry(f"t{n}", name, {"command": f"step {n}"}, "/tmp")
    entry.set_result(f"output {n}", None, False)
    return entry


async def test_old_entries_are_unmounted_and_come_back_as_they_were():
    app = Box()
    async with app.run_test(size=(80, 20)) as pilot:
        transcript = app.query_one(Transcript)
        for n in range(3):
            await app.add(UserEntry(f"old {n}"))
        first = await app.add(UserEntry("first prompt"))
        calls = [await app.add(tool(n)) for n in range(3)]  # a run of three calls, folded to one line
        await app.add(ThinkingEntry("pondering", done=True))
        assert transcript.button is None  # 8 entries: none put away yet
        await app.add(AssistantEntry("first answer"))
        await app.add(DoneEntry(12))
        await app.add(NoticeEntry(notice("a note")))
        await app.add(UserEntry("prompt 0"))
        await pilot.pause()
        # Past 8, back to about 6 mounted, cut where no run is split.
        mounted = transcript.entries()
        assert len(mounted) <= 6 and transcript.stash[3] is first
        assert len(transcript.stash) + len(mounted) == 12
        assert all(not e.is_attached for e in transcript.stash)
        assert transcript.button.display and "Show 4 earlier entries · 8 hidden" in str(transcript.button.content)
        assert transcript.all_entries()[3:5] == [first, calls[0]]

        # A call put away can still be told its result (an agent's, say): it shows once it's back.
        calls[2].set_result("output changed", None, False)

        # The button brings them back, newest first, a batch at a time (more, not to split the run).
        await pilot.click(EarlierButton)
        await pilot.pause()
        assert len(transcript.stash) == 3
        back = transcript.entries()
        await pilot.click(EarlierButton)
        await pilot.pause()
        assert not transcript.stash and not transcript.button.display
        assert [e.text for e in transcript.entries()[:3]] == ["old 0", "old 1", "old 2"]
        assert [type(e) for e in back[:8]] == [UserEntry, ToolEntry, ToolEntry, ToolEntry, ThinkingEntry,
                                              AssistantEntry, DoneEntry, NoticeEntry]
        assert back[0] is not first and back[0].text == "first prompt" and transcript.current(first) is back[0]
        assert "output changed" in back[3].plain()
        # The calls are a folded run again: the latest one's line stands for the other two.
        assert [e.display for e in back[1:4]] == [False, False, True]
        assert "+2 more" in text_of(back[3].header_view.content)


async def test_nothing_put_away_while_scrolled_up_or_a_call_waits_on_you():
    app = Box()
    async with app.run_test(size=(80, 20)) as pilot:
        transcript = app.query_one(Transcript)
        for n in range(8):
            await app.add(AssistantEntry(f"answer {n}\n\nwith\n\nsome\n\nlines") if n != 2 else tool(n))
        await pilot.pause()
        transcript.scroll_to(y=0, animate=False)  # reading from the top
        await pilot.pause()
        for n in range(4):
            await app.add(UserEntry(f"prompt {n}"))
        assert not transcript.stash  # what you're reading doesn't move
        transcript.anchor()  # back to following the end, as the window does
        await pilot.pause()
        transcript.entries()[2].set_waiting(True)  # its permission dialog is up
        await app.add(UserEntry("one more"))
        assert len(transcript.stash) == 1  # before it (and the run it's in), not past it


def saved(home, records):
    folder = home / "projects" / sessions.project_dir(str(home)).split("/")[-1]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "long.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n")


def long_conversation(home, turns=20):
    records = []
    for n in range(turns):
        records.append({"type": "user", "message": {"role": "user", "content": f"question {n:02d}"}})
        records.append({"type": "assistant", "message": {"id": f"m{n}", "role": "assistant",
                                                         "content": [{"type": "text", "text": f"answer {n:02d}"}]}})
    saved(home, records)


async def test_a_resumed_long_conversation_mounts_only_the_latest(home):
    long_conversation(home)
    app = make(home, resume="long")
    async with app.run_test(size=(100, 16)) as pilot:
        await ready(pilot)
        transcript = app.transcript
        assert len(transcript.entries()) == 6 and len(transcript.stash) == 34
        assert not any(e.is_attached for e in transcript.stash)  # never mounted at all
        assert [e.text for e in entries(app, UserEntry)] == ["question 17", "question 18", "question 19"]
        assert "34 hidden" in str(transcript.button.content)

        # Copying and saving still have the whole of it.
        await send(pilot, "/copy")
        await until(pilot, lambda: app.clipboard == "answer 19")
        await send(pilot, "/export all.txt")
        await until(pilot, lambda: (home / "all.txt").exists())
        saved_text = (home / "all.txt").read_text()
        assert "> question 00" in saved_text and "● answer 19" in saved_text

        # A click brings 4 back above, and what was at the top stays where it was on screen.
        transcript.scroll_to_widget(transcript.button, top=True, animate=False)  # scrolled up to it
        await pilot.pause()
        top = transcript.entries()[0]
        y = top.region.y
        await pilot.click(EarlierButton)
        await until(pilot, lambda: len(transcript.stash) == 30)
        await pilot.pause()
        assert top.region.y == y
        assert [e.text for e in entries(app, UserEntry)][:2] == ["question 15", "question 16"]

        # Back at the end, new entries put the old ones away again.
        app.action_scroll_bottom()
        await pilot.pause()
        app.prompt.focus()  # the click left it in the transcript, as a click on any entry does
        await send(pilot, "hello")
        await until(pilot, lambda: not app.busy and any(e.text == "hello" for e in entries(app, UserEntry)))
        await pilot.pause()
        assert len(transcript.entries()) <= 8
        assert [e.text for e in transcript.all_entries() if isinstance(e, UserEntry)] == \
            [f"question {n:02d}" for n in range(20)] + ["hello"]


async def test_search_and_alt_up_bring_back_what_was_put_away(home):
    long_conversation(home)
    app = make(home, resume="long")
    async with app.run_test(size=SIZE) as pilot:
        await ready(pilot)
        transcript = app.transcript
        await pilot.press("ctrl+f", *"question 03")
        await until(pilot, lambda: len(app.found) == 1 and app.found[0].is_attached and app.found[0].has_class("found"))
        assert app.found[0].text == "question 03" and len(transcript.stash) <= 6
        await pilot.press("escape")

        # alt+up past the first of your messages on show brings back the one before it.
        await until(pilot, lambda: transcript.entries()[0].is_attached)
        mine = entries(app, UserEntry)
        app.jumped = mine[0]
        await pilot.press("alt+up")
        await until(pilot, lambda: app.jumped is not None and app.jumped.text == "question 02" and app.jumped.is_attached)
        assert app.jumped.has_class("picked") and not transcript.put_away(app.jumped)


async def test_a_threads_transcript_puts_entries_away_too(home):
    app = make(home)
    async with app.run_test(size=(140, 40)) as pilot:
        await ready(pilot)
        await send(pilot, "/manager hand off commands")
        await until(pilot, lambda: app.manager is not None and app.manager.threads
                    and app.manager.threads[0].look == "done")
        transcript = app.manager.threads[0].view.transcript
        everything = transcript.all_entries()
        assert transcript.stash and len(transcript.entries()) <= 8
        assert isinstance(everything[0], UserEntry)
        await transcript.show_earlier(len(transcript.stash))  # all of it back: the run folds as it did
        await pilot.pause()
        assert not transcript.stash and [type(e) for e in transcript.entries()] == [type(e) for e in everything]
        calls = [e for e in transcript.entries() if isinstance(e, ToolEntry)]
        assert [t.display for t in calls] == [False, False, True, False, True]
        assert calls[2].header_view.content.plain.endswith("(+2 more · 1 failed)")


async def test_keeps_from_the_last_prompts_and_replies(monkeypatch):
    monkeypatch.setattr(widgets, "TRANSCRIPT_MESSAGES", 3)
    monkeypatch.setattr(widgets, "TRANSCRIPT_KEEP", 100)
    async with Box().run_test(size=(80, 20)):
        made = [UserEntry("a"), AssistantEntry("b"), tool(1), tool(2), UserEntry("c"), tool(3),
                AssistantEntry("d")]
        assert Transcript.keep_for(made) == 6  # from "b": three messages and the calls between them
        monkeypatch.setattr(widgets, "TRANSCRIPT_KEEP", 4)
        assert Transcript.keep_for(made) == 4  # never past the entry cap
        assert Transcript.keep_for(made[:2]) == 2


async def test_scrolling_to_the_top_brings_earlier_back(monkeypatch):
    monkeypatch.setattr(widgets, "TRANSCRIPT_MESSAGES", 4)
    monkeypatch.setattr(widgets, "TRANSCRIPT_KEEP", 100)
    app = Box()
    async with app.run_test(size=(80, 10)) as pilot:
        transcript = app.query_one(Transcript)
        transcript.anchor()  # following the end, as the window's does
        for n in range(12):
            await app.add(UserEntry(f"prompt {n}"))
            await app.add(AssistantEntry(f"answer {n}"))
            await pilot.pause()
        assert transcript.stash and len(transcript.entries()) <= 4 + 2
        hidden = len(transcript.stash)
        transcript.scroll_end(animate=False)
        await pilot.pause()
        transcript.scroll_home(animate=False)
        # Brought back above, with the view kept on what was at the top (so not at 0).
        await until(pilot, lambda: len(transcript.stash) < hidden and transcript.scroll_y > 0)
