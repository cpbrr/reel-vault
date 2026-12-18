"""Unstable internet: wait a dropped connection out instead of failing posts.

Calls retry network errors after WAITS; if the connection is still gone they
raise NetworkDown, and the pipeline pauses until it is back (`wait_until_online`)
and retries the same post. A dropped connection never counts as a failed attempt.
"""

from __future__ import annotations

import socket
import time
from collections.abc import Callable

WAITS = (10, 30, 90)  # seconds between tries of one call
PROBE = ("www.instagram.com", 443)


class NetworkDown(RuntimeError):
    """The connection dropped; nothing is wrong with the post itself."""


def retry_network(call: Callable, errors: tuple[type[BaseException], ...], what: str):
    for wait in (*WAITS, None):
        try:
            return call()
        except errors as e:
            if wait is None:
                raise NetworkDown(f"{what}: {str(e).splitlines()[0] if str(e) else type(e).__name__}") from e
            time.sleep(wait)


def online() -> bool:
    try:
        socket.create_connection(PROBE, timeout=10).close()
        return True
    except OSError:
        return False


def wait_until_online(log: Callable[[str], None], sleep: Callable[[float], None], max_wait: float = 1800) -> bool:
    """Check once a minute; False if the connection is still gone after `max_wait` seconds."""
    waited = 0.0
    while not online():
        if waited >= max_wait:
            return False
        log("  no connection; checking again in 60 s")
        sleep(60)
        waited += 60
    return True
