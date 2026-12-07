from benji_code.replies import Filter


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_typing_goes_through():
    leaked = Filter()
    assert leaked("hello \\ there") == "hello \\ there"
    assert leaked("\x1b") == "\x1b"            # the Esc key
    assert leaked("\x1b]") == "\x1b]"          # alt+]
    assert leaked("\x1b[A") == "\x1b[A"


def test_a_colour_reply_split_before_its_backslash_is_dropped():
    leaked = Filter()
    assert leaked("\x1b]11;rgb:0c0c/0c0c/0c0c") == ""
    assert leaked("\x1b") == ""
    assert leaked("\\") == ""
    assert leaked("hi") == "hi"


def test_a_whole_reply_amid_typing_is_dropped():
    leaked = Filter()
    assert leaked("a\x1b]10;rgb:cccc/cccc/cccc\x1b\\b") == "ab"
    assert leaked("a\x1b]11;rgb:0c0c/0c0c/0c0c\x07b") == "ab"
    assert leaked("a\x1bP>|Microsoft Terminal\x1b\\b") == "ab"


def test_the_backslash_only_goes_when_it_ends_the_reply():
    leaked = Filter()
    assert leaked("\x1b]11;rgb:0c0c/0c0c/0c0c\x1b") == ""
    assert leaked("x\\") == "x\\"


def test_a_start_without_its_rest_lets_typing_through_later():
    clock = Clock()
    leaked = Filter(clock)
    assert leaked("\x1bP>|Microsoft") == ""
    clock.now = 2.0
    assert leaked("typed") == "typed"


def test_install_drops_replies_but_not_the_end_of_input():
    from textual.drivers import linux_driver

    from benji_code import replies

    original = linux_driver.XTermParser
    try:
        replies.install()
        parser = linux_driver.XTermParser()
        assert list(parser.feed("\x1b]11;rgb:0c0c/0c0c/0c0c")) == []
        assert list(parser.feed("\x1b")) == []
        keys = [event.key for event in parser.feed("\\a")]
        assert keys == ["a"]
    finally:
        linux_driver.XTermParser = original
