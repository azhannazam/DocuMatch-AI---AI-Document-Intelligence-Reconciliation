"""Threads that take jobs from the queue and process them."""

import logging
import threading
import time
from collections.abc import Callable

from app.models import JobType
from app.services.job_queue import WORKER_JOBS, ClaimedJob, JobQueue

logger = logging.getLogger(__name__)

_POLL_SECONDS = 1.0
_PAUSE_AFTER_ERROR_SECONDS = 5.0


class Worker:
    """``process`` must store every outcome itself; an exception from it means that the database or
    the disk cannot be used at the moment.
    """

    def __init__(
        self,
        queue: JobQueue,
        process: Callable[[ClaimedJob], None],
        threads: int,
        job_types: tuple[JobType, ...] = WORKER_JOBS,
        name: str = "worker",
    ) -> None:
        self._queue = queue
        self._process = process
        self._job_types = job_types
        # Daemons, because a model call cannot be interrupted and must not keep Python alive.
        self._threads = [
            threading.Thread(target=self._loop, name=f"{name}-{number}", daemon=True)
            for number in range(1, threads + 1)
        ]
        self._lock = threading.Lock()
        self._active: dict[int, ClaimedJob] = {}
        self._stopping = threading.Event()

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def run_one(self) -> bool:
        """Process one due job, if there is one. Tests call this instead of ``start``."""
        claimed = self._queue.claim(self._job_types)
        if claimed is None:
            return False
        with self._lock:
            stopping = self._stopping.is_set()
            if not stopping:
                self._active[claimed.id] = claimed
        if stopping:
            self._queue.release(claimed)
            return False
        logger.info("job_started", extra=claimed.log_context | {"attempt": claimed.attempt})
        try:
            self._process(claimed)
        except Exception:
            # Not left as RUNNING, which would block the document until the next restart.
            self._release_when_possible(claimed)
            raise
        finally:
            with self._lock:
                self._active.pop(claimed.id, None)
        return True

    def _release_when_possible(self, claimed: ClaimedJob) -> None:
        while not self._stopping.is_set():
            try:
                self._queue.give_up(claimed)
            except Exception:
                logger.exception("job_not_released", extra=claimed.log_context)
                self._stopping.wait(_PAUSE_AFTER_ERROR_SECONDS)
            else:
                return

    def _loop(self) -> None:
        while not self._stopping.is_set():
            try:
                if not self.run_one():
                    self._queue.work_available.wait(_POLL_SECONDS)
                    self._queue.work_available.clear()
            except Exception as error:
                logger.error("worker_error", extra={"error_type": type(error).__name__})  # noqa: TRY400 - the message may quote a document
                self._stopping.wait(_PAUSE_AFTER_ERROR_SECONDS)

    def stop(self, grace_seconds: float, before_waiting: Callable[[], None] = lambda: None) -> None:
        """Give running jobs back to the queue and wait briefly for the threads to notice.

        A thread that is waiting for the model is left behind; whatever it returns is ignored.
        """
        with self._lock:
            self._stopping.set()
            active = list(self._active.values())
        for claimed in active:
            try:
                self._queue.release(claimed)
            except Exception:  # The next start requeues it as well.
                logger.exception("job_not_released", extra=claimed.log_context)
        self._queue.work_available.set()
        before_waiting()
        deadline = time.monotonic() + grace_seconds
        for thread in self._threads:
            if thread.is_alive():
                thread.join(max(0.0, deadline - time.monotonic()))
