"""Background job queue. One worker: the GPU and the LLM backends are shared."""
from __future__ import annotations

import logging
import queue
import threading
import traceback
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger(__name__)


@dataclass
class Job:
    key: str
    fn: Callable[[], None]
    label: str = ""
    meta: dict = field(default_factory=dict)


class JobRunner:
    def __init__(self):
        self._q: queue.Queue[Job | None] = queue.Queue()
        self._pending: dict[str, Job] = {}
        self._current: Job | None = None
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="gs-jobs", daemon=True)
        self._thread.start()

    def submit(self, job: Job) -> bool:
        with self._lock:
            if job.key in self._pending or (self._current and self._current.key == job.key):
                return False
            self._pending[job.key] = job
        self._q.put(job)
        return True

    def position(self, key: str) -> int | None:
        with self._lock:
            if self._current and self._current.key == key:
                return 0
            keys = list(self._pending)
        return keys.index(key) + 1 if key in keys else None

    def busy(self) -> dict:
        with self._lock:
            return {"current": self._current.label if self._current else None, "queued": len(self._pending)}

    def _run(self) -> None:
        while True:
            job = self._q.get()
            if job is None:
                return
            with self._lock:
                self._pending.pop(job.key, None)
                self._current = job
            try:
                job.fn()
            except Exception:  # the job reports its own error state; this is the last line of defense
                log.error("job %s crashed:\n%s", job.key, traceback.format_exc())
            finally:
                with self._lock:
                    self._current = None

    def stop(self) -> None:
        self._q.put(None)
