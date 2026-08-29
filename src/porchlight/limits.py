"""What keeps a public copy from being overused: answers per day, requests per minute and the size of a request.

Every limit is off unless it is set. Answers are counted in the database, so a restart doesn't reset them. Addresses are
stored only as salted hashes, and the salt and the counts are deleted when the day ends.
"""

import hashlib
import ipaddress
import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from .config import Settings
from .store import Store

BODY_LIMIT = 64 * 1024


class LimitReached(Exception):
    def __init__(self, text: str, seconds: int):
        super().__init__(text)
        self.seconds = seconds  # until it is worth trying again


def _utc() -> datetime:
    return datetime.now(UTC)


class Limits:
    def __init__(self, settings: Settings, store: Store, now: Callable[[], datetime] = _utc):
        self._settings, self._store, self._now = settings, store, now
        self._minute, self._requests = 0, Counter()
        self._lock = threading.Lock()

    def request(self, address: str) -> None:
        """Counts one request of any kind."""
        most = self._settings.address_requests
        if not most:
            return
        minute = int(time.monotonic() // 60)
        with self._lock:
            if minute != self._minute:
                self._minute, self._requests = minute, Counter()
            self._requests[network(address)] += 1
            if self._requests[network(address)] > most:
                raise LimitReached("Too many requests. Wait a minute, then try again.", 60)

    def answer(self, visitor: int, address: str) -> None:
        """Counts one answer against the visitor, their address and the whole site, or none of them if any is used up."""
        settings, now = self._settings, self._now()
        if not (settings.daily_answers or settings.visitor_answers or settings.address_answers):
            return
        day = now.date().isoformat()
        who = hashlib.sha256((self._store.salt(day) + network(address)).encode()).hexdigest()
        full = self._store.count_answer(
            day,
            {
                "site": settings.daily_answers,
                f"visitor {visitor}": settings.visitor_answers,
                f"address {who}": settings.address_answers,
            },
        )
        if full is None:
            return
        midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), UTC)
        whose = (
            "This site has given all the answers it can" if full == "site" else "You've had all the answers you can get"
        )
        raise LimitReached(
            f"{whose} today. Chat opens again at midnight UTC. You can still browse homes and use the dials.",
            int((midnight - now).total_seconds()) + 1,
        )


def network(address: str) -> str:
    """The part of an address that belongs to one customer. With IPv6 that is a whole /64, not a single address."""
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return "unknown"
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip) if ip.version == 4 else str(ipaddress.ip_network((ip, 64), strict=False))


class SmallBodies:
    """Refuses requests whose body is large or of unknown size, before any of it is read."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            size = headers.get(b"content-length", b"0")
            if b"transfer-encoding" in headers or not size.isdigit() or int(size) > BODY_LIMIT:
                start = {
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [(b"content-type", b"application/json")],
                }
                await send(start)
                await send({"type": "http.response.body", "body": b'{"detail":"That request is too large."}'})
                return
        await self.app(scope, receive, send)
