"""Request dependencies: the wiring, the clock, the rate limiter and the calling user."""

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import Depends, Header, Request

from vetlab.errors import AuthenticationError, VetlabError
from vetlab.services import users
from vetlab.services.users import Actor
from vetlab.wiring import Wiring


class RateLimiter:
    """At most `per_minute` calls per user and action in any 60 seconds, in this process."""

    class Exceeded(VetlabError):
        pass

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._per_minute = per_minute
        self._clock = clock
        self._calls: defaultdict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()  # sync routes run on a thread pool

    def check(self, key: str) -> None:
        with self._lock:
            now = self._clock()
            calls = self._calls[key]
            while calls and now - calls[0] >= 60:
                calls.popleft()
            if len(calls) >= self._per_minute:
                raise RateLimiter.Exceeded("too many requests; try again in a minute")
            calls.append(now)


def get_wiring(request: Request) -> Wiring:
    wiring: Wiring = request.app.state.wiring
    return wiring


def get_clock(request: Request) -> Callable[[], datetime]:
    clock: Callable[[], datetime] = request.app.state.clock
    return clock


def get_limiter(request: Request) -> RateLimiter:
    limiter: RateLimiter = request.app.state.limiter
    return limiter


def current_actor(
    wiring: Annotated[Wiring, Depends(get_wiring)],
    authorization: Annotated[str | None, Header()] = None,
) -> Actor:
    scheme, _, key = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not key:
        raise AuthenticationError("send the API key as 'Authorization: Bearer <key>'")
    with wiring.sessions() as session:
        return users.authenticate(session, key.strip())
