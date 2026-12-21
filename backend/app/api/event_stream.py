"""Server-sent events. A waiting client costs a coroutine: no thread, no database connection."""

from collections.abc import Awaitable, Callable

import anyio
from fastapi.responses import Response
from starlette.types import Receive, Scope, Send

from app.services.events import EventHub, Subscription

HEARTBEAT_SECONDS = 15.0
_CLOSING_SECONDS = 1.0


class EventStream(Response):
    """Sends the changes of one batch until the client leaves, the application stops, the batch is
    deleted or ``still_allowed`` says no. That is asked with every heartbeat.
    """

    media_type = "text/event-stream"

    def __init__(
        self,
        hub: EventHub,
        batch_id: int,
        still_allowed: Callable[[], Awaitable[bool]],
        heartbeat_seconds: float,
    ) -> None:
        # X-Accel-Buffering tells reverse proxies to pass every event on at once.
        super().__init__(headers={"X-Accel-Buffering": "no"})
        del self.headers["content-length"]
        self._hub = hub
        self._batch_id = batch_id
        self._still_allowed = still_allowed
        self._heartbeat_seconds = heartbeat_seconds

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def write(text: str) -> None:
            await send({"type": "http.response.body", "body": text.encode(), "more_body": True})

        async def until_disconnected() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        async def send_changes(subscription: Subscription) -> None:
            async for change in subscription.changes():
                await write(f"event: change\ndata: {change.to_json()}\n\n")

        async def send_heartbeats() -> None:
            while await self._still_allowed():
                await write(": connected\n\n")
                await anyio.sleep(self._heartbeat_seconds)

        with self._hub.subscribe(self._batch_id) as subscription:
            await send(
                {
                    "type": "http.response.start",
                    "status": self.status_code,
                    "headers": self.raw_headers,
                }
            )
            async with anyio.create_task_group() as tasks:

                async def end_after(step: Callable[[], Awaitable[object]]) -> None:
                    await step()
                    tasks.cancel_scope.cancel()

                # Whichever finishes first ends the stream, even while a client that stopped
                # reading holds up a write.
                tasks.start_soon(end_after, until_disconnected)
                tasks.start_soon(end_after, subscription.closed.wait)
                tasks.start_soon(end_after, send_heartbeats)
                tasks.start_soon(send_changes, subscription)
        with anyio.move_on_after(_CLOSING_SECONDS):
            await send({"type": "http.response.body", "body": b"", "more_body": False})
