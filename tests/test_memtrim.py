from benji_code import memtrim


def test_trim_never_raises(monkeypatch):
    memtrim.trim()
    monkeypatch.setattr(memtrim, "_libc", None)  # Windows, macOS
    memtrim.trim()

    class Broken:
        def malloc_trim(self, pad):
            raise OSError("no")
    monkeypatch.setattr(memtrim, "_libc", Broken())
    memtrim.trim()
