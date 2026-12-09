"""sessions.summarize reads only what's been added since it last read a conversation file."""

import json
import os

from benji_code import sessions


def record(kind, **kw):
    return json.dumps({"type": kind, **kw}) + "\n"


def user(text, **kw):
    return record("user", message={"role": "user", "content": text}, cwd="/w", **kw)


def test_reads_on_from_where_it_stopped(tmp_path, monkeypatch):
    path = tmp_path / "s1.jsonl"
    path.write_text(user("plan the buck converter", gitBranch="main"))
    assert sessions.summarize(str(path)) == ("plan the buck converter", 1, "main", False, "/w")
    calls = []
    real = sessions._Summary.line
    monkeypatch.setattr(sessions._Summary, "line", lambda self, line: (calls.append(line), real(self, line)))
    assert sessions.summarize(str(path))[1] == 1 and calls == []  # nothing new: nothing read
    with open(path, "a") as f:
        f.write(user("now the layout") + record("custom-title", customTitle="Buck converter"))
    assert sessions.summarize(str(path)) == ("Buck converter", 2, "main", False, "/w")
    assert len(calls) == 2  # only the new lines


def test_half_written_line_waits(tmp_path):
    path = tmp_path / "s2.jsonl"
    path.write_text(user("first") + user("second")[:20])
    assert sessions.summarize(str(path))[1] == 1
    with open(path, "a") as f:
        f.write(user("second")[20:])
    assert sessions.summarize(str(path))[1] == 2


def test_replaced_file_is_read_again(tmp_path):
    path = tmp_path / "s3.jsonl"
    path.write_text(user("one") + user("two") + user("three"))
    assert sessions.summarize(str(path))[1] == 3
    other = tmp_path / "new.jsonl"
    other.write_text(user("only"))
    os.replace(other, path)  # a new file in its place (another inode)
    assert sessions.summarize(str(path)) == ("only", 1, "", False, "/w")
    path.write_text("")  # cut short
    assert sessions.summarize(str(path))[1] == 0
