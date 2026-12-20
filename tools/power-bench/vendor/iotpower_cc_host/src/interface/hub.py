"""Fan-out hub: one acquisition producer, many consumers (nginx-worker style).

Why
---
The USB device is exclusive, so exactly one process may own it.  But recording, the GUI,
a browser and an ad-hoc script all want the same samples, and a slow consumer must never
stall the producer or the other consumers.

Design
------
* :class:`DataHub` is a synchronous, lock-light fan-out. ``publish()`` copies the payload
  reference into each subscriber's **bounded** queue using ``put_nowait``; a full queue
  drops its oldest item and increments that subscriber's counter.  The producer therefore
  never blocks, and a stalled subscriber only loses its own frames.
* Subscribers are named; :meth:`DataHub.stats` exposes per-subscriber queue depth and
  drop counts so the UI can show "viewer lagging, dropped N frames" instead of silently
  degrading.
* Payloads are immutable-by-convention dataclasses; nobody mutates them after publish.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True, slots=True)
class SamplePacket:
    """One device frame (800 samples) plus the sample index of its first point."""

    t_start: float
    sample_index: int
    voltage: np.ndarray
    current: np.ndarray

    @property
    def count(self) -> int:
        return int(self.voltage.size)


@dataclass(frozen=True, slots=True)
class BucketPacket:
    """One completed 1-second aggregate."""

    t_end: float
    v_avg: float
    v_min: float
    v_max: float
    i_avg: float
    i_min: float
    i_max: float
    p_avg: float
    p_max: float
    energy_j: float
    total_j: float


@dataclass(frozen=True, slots=True)
class StatusPacket:
    """Periodic summary (also used as the first message for late joiners)."""

    snapshot: dict


@dataclass
class Subscription:
    """A consumer's bounded mailbox. ``queue`` content is (kind, payload) tuples."""

    name: str
    queue: "queue.Queue[tuple[str, object]]"
    dropped: int = 0
    received: int = 0
    created_at: float = field(default_factory=time.time)

    def get_nowait(self) -> tuple[str, object] | None:
        try:
            kind, payload = self.queue.get_nowait()
        except queue.Empty:
            return None
        self.received += 1
        return kind, payload

    def drain(self, limit: int = 1000) -> list[tuple[str, object]]:
        out: list[tuple[str, object]] = []
        while len(out) < limit:
            item = self.get_nowait()
            if item is None:
                break
            out.append(item)
        return out


class DataHub:
    """Thread-safe producer/consumer fan-out with per-consumer back-pressure accounting."""

    def __init__(self, maxsize: int = 256) -> None:
        self._maxsize = max(1, int(maxsize))
        self._subs: dict[str, Subscription] = {}
        self._lock = threading.Lock()
        self.published = 0
        self.total_dropped = 0

    # ------------------------------------------------------------ lifecycle
    def subscribe(self, name: str, maxsize: int | None = None) -> Subscription:
        with self._lock:
            existing = self._subs.get(name)
            if existing is not None:
                return existing
            sub = Subscription(name=name, queue=queue.Queue(maxsize=maxsize or self._maxsize))
            self._subs[name] = sub
            return sub

    def unsubscribe(self, name: str) -> None:
        with self._lock:
            self._subs.pop(name, None)

    @property
    def subscribers(self) -> list[str]:
        with self._lock:
            return sorted(self._subs)

    # ------------------------------------------------------------- publishing
    def publish(self, kind: str, payload: object) -> int:
        """Fan out one message. Never blocks: full queues drop their oldest entry."""
        dropped_here = 0
        with self._lock:
            subs = list(self._subs.values())
        for sub in subs:
            try:
                sub.queue.put_nowait((kind, payload))
            except queue.Full:
                try:
                    sub.queue.get_nowait()  # drop oldest for this subscriber only
                except queue.Empty:
                    pass
                try:
                    sub.queue.put_nowait((kind, payload))
                except queue.Full:
                    pass
                sub.dropped += 1
                dropped_here += 1
        self.published += 1
        self.total_dropped += dropped_here
        return dropped_here

    # ----------------------------------------------------------------- status
    def stats(self) -> dict[str, object]:
        with self._lock:
            subs = {
                name: {
                    "queue": sub.queue.qsize(),
                    "maxsize": sub.queue.maxsize,
                    "received": sub.received,
                    "dropped": sub.dropped,
                }
                for name, sub in self._subs.items()
            }
        return {"published": self.published, "dropped": self.total_dropped, "subscribers": subs}
