"""
Open chat connections. In memory, so this works for one API instance. To run
several, replace it with Redis pub/sub.
"""

from collections import defaultdict

from fastapi import WebSocket

_open: dict[tuple[str, str], set[WebSocket]] = defaultdict(set)


def add(thread_id, user_id, ws: WebSocket) -> None:
    _open[(str(thread_id), str(user_id))].add(ws)


def remove(thread_id, user_id, ws: WebSocket) -> None:
    key = (str(thread_id), str(user_id))
    _open[key].discard(ws)
    if not _open[key]:
        _open.pop(key, None)


async def push(thread_id, user_id, event: dict) -> None:
    for ws in list(_open.get((str(thread_id), str(user_id)), ())):
        try:
            await ws.send_json(event)
        except Exception:
            remove(thread_id, user_id, ws)
