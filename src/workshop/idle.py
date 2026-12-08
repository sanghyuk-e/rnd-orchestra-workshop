"""When the app switches itself off.

The page asks the server how things are every few seconds for as long as a
browser window with it is open. So "no request for thirty minutes" means every
window was closed thirty minutes ago -- and then, if nothing is running, the
server ends itself rather than sitting in the background of a student's laptop
until the next restart. The 끄기 button is the ordinary way; this is for the
window that was simply closed.

Time is passed in, never read here, so the rule can be tested in microseconds.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

#: No request for this long, and nothing running: stop.
IDLE_TIMEOUT_S = 30 * 60

#: ...but only once the silence has been *seen* for this long as well. A laptop
#: that slept for an hour wakes with an hour of silence on the clock and an
#: open window that has not had a chance to ask yet; a background tab asks at
#: most once a minute. Two minutes covers both.
CONFIRM_S = 120


class IdleWatch:
    def __init__(
        self,
        clock: Callable[[], float],
        busy: Callable[[], bool] = lambda: False,
        timeout_s: float = IDLE_TIMEOUT_S,
        confirm_s: float = CONFIRM_S,
    ):
        self._clock = clock
        self._busy = busy
        self._timeout_s = timeout_s
        self._confirm_s = confirm_s
        self._last = clock()
        self._overdue_since: float | None = None
        self._lock = threading.Lock()

    def touch(self) -> None:
        """A request came in: somebody has the page open."""
        with self._lock:
            self._last = self._clock()
            self._overdue_since = None

    def idle_for(self) -> float:
        with self._lock:
            return self._clock() - self._last

    def should_stop(self) -> bool:
        """Asked every so often by the watch thread. True once, when it is time."""
        with self._lock:
            now = self._clock()
            if self._busy():
                # Work in hand is not idleness, however quiet the page is --
                # and the thirty minutes start again when it ends.
                self._last = now
                self._overdue_since = None
                return False
            if now - self._last < self._timeout_s:
                self._overdue_since = None
                return False
            if self._overdue_since is None:
                self._overdue_since = now
                return False
            return now - self._overdue_since >= self._confirm_s
