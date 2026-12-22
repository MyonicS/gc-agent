"""A client of the bridge, for the tests, `pi-bridge ping` and the lab page's
backend: connect (and get the `hello`), send a command and await its reply,
answer a question, read the events (protocol.md)."""

import asyncio
import itertools
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path

from .pi import Lines, encode

DEFAULT_SOCKET = Path("/run/pi-bridge/bridge.sock")

# The records that answer a request, by its id.
REPLIES = {"response", "refused", "pong", "sessions"}


class BridgeClient:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, hello: dict, lines: Lines):
        self.writer = writer
        self.hello = hello
        self._lines = lines
        self._ids = itertools.count(1)
        self._replies: dict[object, asyncio.Future] = {}   # request id -> its reply
        self._answers: dict[str, asyncio.Future] = {}      # dialog id -> dialog_closed or refused
        self._events: asyncio.Queue[dict | None] = asyncio.Queue()
        self._reader = asyncio.create_task(self._read())

    @classmethod
    async def connect(cls, path: Path | str = DEFAULT_SOCKET, timeout: float = 10.0) -> "BridgeClient":
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(str(path)), timeout)
        lines = Lines(reader)
        line = await asyncio.wait_for(lines.next(), timeout)
        hello = json.loads(line) if line is not None else None
        if not isinstance(hello, dict) or hello.get("type") != "hello":
            writer.close()
            raise ConnectionError("the bridge did not say hello")
        return cls(reader, writer, hello, lines)

    async def _read(self) -> None:
        try:
            while (line := await self._lines.next()) is not None:
                record = json.loads(line)
                kind, record_id = record.get("type"), record.get("id")
                waiting = self._replies.pop(record_id, None) if kind in REPLIES else None
                if waiting is None and kind in ("refused", "dialog_closed"):
                    waiting = self._answers.pop(record_id, None)
                if waiting is not None and not waiting.done():
                    waiting.set_result(record)
                    if kind != "dialog_closed":
                        continue     # dialog_closed is also an event for everyone
                await self._events.put(record)
        except (ConnectionError, OSError):
            pass
        finally:
            for future in [*self._replies.values(), *self._answers.values()]:
                if not future.done():
                    future.set_exception(ConnectionError("the bridge closed the connection"))
            await self._events.put(None)

    async def send(self, record: dict) -> None:
        """Send a record and await nothing."""
        self.writer.write(encode(record))
        await self.writer.drain()

    async def send_raw(self, data: bytes) -> None:
        self.writer.write(data.rstrip(b"\n") + b"\n")
        await self.writer.drain()

    async def request(self, record: dict, timeout: float = 30.0) -> dict:
        """Send a command (given an id if it has none) and await its reply:
        pi's response, or the bridge's refused, pong or sessions."""
        record = dict(record)
        record.setdefault("id", f"c{next(self._ids)}")
        future = asyncio.get_running_loop().create_future()
        self._replies[record["id"]] = future
        await self.send(record)
        return await asyncio.wait_for(future, timeout)

    async def answer(self, dialog_id: str, timeout: float = 10.0, **fields) -> dict:
        """Answer an open question (`value=...`, `confirmed=...` or
        `cancelled=True`); the bridge's dialog_closed if it was passed on, or
        its refused."""
        future = asyncio.get_running_loop().create_future()
        self._answers[dialog_id] = future
        await self.send({"type": "extension_ui_response", "id": dialog_id, **fields})
        return await asyncio.wait_for(future, timeout)

    async def next_event(self, timeout: float | None = None) -> dict:
        """The next event, in the order the bridge sent it."""
        record = await asyncio.wait_for(self._events.get(), timeout)
        if record is None:
            await self._events.put(None)   # stays closed for the next reader
            raise ConnectionError("the bridge closed the connection")
        return record

    async def wait_for(self, match: Callable[[dict], bool], timeout: float = 10.0) -> dict:
        """The next event that matches; the ones before it are passed over."""
        async def find():
            while not match(event := await self.next_event()):
                pass
            return event
        return await asyncio.wait_for(find(), timeout)

    async def events(self) -> AsyncIterator[dict]:
        while True:
            try:
                yield await self.next_event()
            except ConnectionError:
                return

    def pending_events(self) -> list[dict]:
        """The events received and not yet read, without reading them."""
        return [r for r in list(self._events._queue) if r is not None]   # noqa: SLF001

    def pause(self) -> None:
        """Stop reading from the bridge (for the tests: a client that stalls)."""
        self._reader.cancel()

    async def close(self) -> None:
        self._reader.cancel()
        self.writer.close()
        try:
            await self.writer.wait_closed()
        except (ConnectionError, OSError):
            pass
