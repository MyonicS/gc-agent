"""Every open tab's WebSocket, and what is pushed to it.

One WebSocket per tab carries every setup's events, each with a sequence
number of the backend's. A tab that connects gets every setup's snapshot
first, then the live events, with nothing between the two. A tab that reads
too slowly is closed (it reconnects and gets a fresh snapshot); nothing that
publishes ever waits for a tab, so a bridge's reader is never held up. The
browser never sends actions on it: those are POST requests.
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import Callable

# How far a tab may fall behind, in messages, before it is closed.
TAB_LIMIT = 5000


class Tab:
    def __init__(self, limit: int = TAB_LIMIT):
        self.queue: asyncio.Queue[dict | None] = asyncio.Queue(limit + 1)
        self.limit = limit
        self.closed = False

    def put(self, message: dict) -> None:
        if self.closed:
            return
        if self.queue.qsize() >= self.limit:
            self.close()
            return
        self.queue.put_nowait(message)

    def close(self) -> None:
        """No more messages; the reader gets None and ends the connection."""
        if not self.closed:
            self.closed = True
            try:
                self.queue.put_nowait(None)
            except asyncio.QueueFull:
                pass

    async def next(self) -> dict | None:
        if self.closed and self.queue.empty():
            return None
        return await self.queue.get()


class Hub:
    def __init__(self, tab_limit: int = TAB_LIMIT):
        self.tabs: set[Tab] = set()
        self.seq = itertools.count(1)
        self.tab_limit = tab_limit

    def publish(self, setup: str | None, message: dict) -> None:
        """One message to every tab, numbered; never waits."""
        numbered = {"seq": next(self.seq), "setup": setup, **message}
        for tab in list(self.tabs):
            tab.put(numbered)
            if tab.closed:
                self.tabs.discard(tab)

    def join(self, snapshots: Callable[[], list[dict]]) -> Tab:
        """A new tab: the snapshots and joining in one step, with no await
        between, so no live message comes before them or falls between."""
        tab = Tab(self.tab_limit)
        for snapshot in snapshots():
            tab.put({"seq": next(self.seq), **snapshot})
        self.tabs.add(tab)
        return tab

    def leave(self, tab: Tab) -> None:
        self.tabs.discard(tab)
        tab.close()
