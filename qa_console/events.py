"""In-process pub/sub for Server-Sent Events: every ingested result is pushed to open dashboards."""
from __future__ import annotations

import json
import queue
import threading

_subscribers: set[queue.Queue] = set()
_lock = threading.Lock()


def subscribe() -> queue.Queue:
    q: queue.Queue = queue.Queue(maxsize=1000)
    with _lock:
        _subscribers.add(q)
    return q


def unsubscribe(q: queue.Queue) -> None:
    with _lock:
        _subscribers.discard(q)


def publish(kind: str, data: dict) -> None:
    msg = f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"
    with _lock:
        subs = list(_subscribers)
    for q in subs:
        try:
            q.put_nowait(msg)
        except queue.Full:  # slow client: drop it, it will reconnect and resync
            unsubscribe(q)


def stream(q: queue.Queue):
    yield "retry: 2000\n\n"
    try:
        while True:
            try:
                yield q.get(timeout=15)
            except queue.Empty:
                yield ": keepalive\n\n"
    finally:
        unsubscribe(q)
