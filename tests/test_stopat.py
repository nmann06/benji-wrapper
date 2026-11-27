from jarvis_code import stopat


def test_defaults_and_saved_values():
    stop = stopat.StopAt(None)
    assert stop.threshold("five_hour") == 95 and stop.threshold("seven_day") == 100
    assert stop.to_settings() is None
    stop = stopat.StopAt({"five_hour": 90, "seven_day": False, "once": {"percent": 100, "until": None}})
    assert stop.threshold("seven_day") is None and stop.limits["five_hour"] == 90
    assert stop.threshold("five_hour") == 100  # the one-time one first
    assert stopat.StopAt({"five_hour": "lots", "seven_day": 400}).limits == stopat.DEFAULTS


def test_the_one_time_stop_lasts_one_window():
    stop = stopat.StopAt({"once": {"percent": 100, "until": None}})
    assert stop.window(1000) and stop.once["until"] == 1000
    assert not stop.window(2000)  # it's for the window it was set in
    assert stop.threshold("five_hour", now=999) == 100
    assert stop.threshold("five_hour", now=1000) == 95 and stop.once is None
    assert stop.to_settings() is None


def test_waived_until_the_window_resets():
    stop = stopat.StopAt(None)
    stop.waive("five_hour", 1000)
    assert stop.threshold("five_hour", now=500) is None and stop.threshold("seven_day", now=500) == 100
    assert "waived until it resets" in stop.describe(now=500)
    assert stop.threshold("five_hour", now=1000) == 95
    stop.waive("seven_day", None)  # its reset not known yet: waived until the window says
    assert stop.threshold("seven_day", now=10**10) is None


def test_percent():
    assert stopat.percent("95") == 95 and stopat.percent("99.5%") == 99.5
    assert stopat.percent("0") is None and stopat.percent("101") is None and stopat.percent("x") is None
