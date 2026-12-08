"""The app switches itself off -- by a rule that takes the time as an argument."""

from __future__ import annotations

from workshop.idle import CONFIRM_S, IDLE_TIMEOUT_S, IdleWatch


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_thirty_minutes_is_the_rule():
    assert IDLE_TIMEOUT_S == 30 * 60


def test_stops_after_thirty_quiet_minutes_and_not_before():
    clock = Clock()
    watch = IdleWatch(clock)
    clock.advance(IDLE_TIMEOUT_S - 1)
    assert not watch.should_stop()
    clock.advance(1)
    assert not watch.should_stop()  # first seen overdue: wait to be sure
    clock.advance(CONFIRM_S)
    assert watch.should_stop()


def test_a_request_starts_the_thirty_minutes_again():
    clock = Clock()
    watch = IdleWatch(clock)
    clock.advance(IDLE_TIMEOUT_S - 60)
    watch.touch()
    # Two looks, further apart than the confirmation: without the request
    # these are "overdue" and then "still overdue", which is a stop.
    clock.advance(IDLE_TIMEOUT_S - 300)
    assert not watch.should_stop()
    clock.advance(CONFIRM_S + 10)
    assert not watch.should_stop()
    # ...and thirty minutes after the request it does stop.
    clock.advance(300)
    assert not watch.should_stop()
    clock.advance(CONFIRM_S)
    assert watch.should_stop()


def test_never_while_something_is_running():
    clock = Clock()
    busy = {"on": True}
    watch = IdleWatch(clock, busy=lambda: busy["on"])
    clock.advance(IDLE_TIMEOUT_S * 3)
    assert not watch.should_stop()
    clock.advance(CONFIRM_S)
    assert not watch.should_stop()
    # ...and when it ends the thirty minutes start from there, not from before.
    busy["on"] = False
    clock.advance(IDLE_TIMEOUT_S - 1)
    assert not watch.should_stop()
    clock.advance(1)
    watch.should_stop()
    clock.advance(CONFIRM_S)
    assert watch.should_stop()


def test_a_laptop_that_slept_with_the_page_open_is_not_switched_off():
    """Asleep for hours: the clock jumps, and the open page asks a moment later."""
    clock = Clock()
    watch = IdleWatch(clock)
    clock.advance(8 * 3600)
    assert not watch.should_stop()  # seen overdue, not yet believed
    clock.advance(5)
    watch.touch()  # the page's next poll
    clock.advance(CONFIRM_S)
    assert not watch.should_stop()
