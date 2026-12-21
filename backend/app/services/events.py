"""Live change notifications for the web UI (server-sent events)."""

import asyncio
import json
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models import Document

_PENDING = "pending_changes"
# More different documents than this waiting for one slow client become a single "reload the
# batch". Together with keeping only the latest change per document, this bounds the memory.
_MAX_PENDING = 500


@dataclass(frozen=True, slots=True)
class Change:
    """``document_id`` is None when only the batch changed."""

    batch_id: int
    document_id: int | None = None
    status: str | None = None
    progress: float | None = None
    batch_deleted: bool = False

    def to_json(self) -> str:
        return json.dumps(
            {"document_id": self.document_id, "status": self.status, "progress": self.progress}
        )


class Subscription:
    """The changes one client has not received yet. Used only on the event loop."""

    def __init__(self, batch_id: int) -> None:
        self._batch_id = batch_id
        self._waiting: OrderedDict[int | None, Change] = OrderedDict()
        self._wake = asyncio.Event()
        self.closed = asyncio.Event()

    def put(self, change: Change) -> None:
        if len(self._waiting) >= _MAX_PENDING and change.document_id not in self._waiting:
            self._waiting.clear()
            change = Change(self._batch_id)
        self._waiting[change.document_id] = change
        self._waiting.move_to_end(change.document_id)
        self._wake.set()

    def close(self) -> None:
        self.closed.set()

    async def changes(self) -> AsyncIterator[Change]:
        while True:
            await self._wake.wait()
            while self._waiting:
                yield self._waiting.popitem(last=False)[1]
            self._wake.clear()


class EventHub:
    """Passes changes from the threads that make them to the clients on the event loop."""

    def __init__(self) -> None:
        self._subscriptions: dict[int, set[Subscription]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def open(self) -> None:
        """Call on the event loop that serves the clients."""
        self._loop = asyncio.get_running_loop()

    def close(self) -> None:
        """End every stream and accept no new ones. Safe from any thread or signal handler."""
        self._call(self._close_all)
        self._loop = None

    def _call(self, action: Callable[..., None], *args: object) -> None:
        loop = self._loop
        if loop is not None:
            with suppress(RuntimeError):  # Worker threads may outlive the loop.
                loop.call_soon_threadsafe(action, *args)

    def _close_all(self) -> None:
        for subscriptions in self._subscriptions.values():
            for subscription in subscriptions:
                subscription.close()

    @contextmanager
    def subscribe(self, batch_id: int) -> Iterator[Subscription]:
        subscription = Subscription(batch_id)
        if self._loop is None:
            subscription.close()
        self._subscriptions.setdefault(batch_id, set()).add(subscription)
        try:
            yield subscription
        finally:
            remaining = self._subscriptions[batch_id]
            remaining.discard(subscription)
            if not remaining:
                del self._subscriptions[batch_id]

    @property
    def client_count(self) -> int:
        return sum(len(subscriptions) for subscriptions in self._subscriptions.values())

    def publish(self, change: Change) -> None:
        """Safe from any thread."""
        self._call(self._deliver, change)

    def _deliver(self, change: Change) -> None:
        for subscription in self._subscriptions.get(change.batch_id, ()):
            if change.batch_deleted:
                subscription.close()
            else:
                subscription.put(change)

    def announce(self, session: Session, change: Change) -> None:
        """Publish ``change`` once the transaction has been committed, and never if it is not."""
        pending: dict[tuple[int, int | None], Change] | None = session.info.get(_PENDING)
        if pending is None:
            pending = session.info[_PENDING] = {}

            @event.listens_for(session, "after_commit", once=True)
            def publish_all(_: Session) -> None:
                for waiting in session.info.pop(_PENDING, {}).values():
                    self.publish(waiting)

        pending[change.batch_id, change.document_id] = change

    def announce_document(self, session: Session, document: Document, progress: float) -> None:
        change = Change(document.batch_id, document.id, document.status, progress)
        self.announce(session, change)
