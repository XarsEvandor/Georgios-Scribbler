"""Turns on the GPU, shared with the art server through Georgios' launcher.

The launcher (http://127.0.0.1:47100) hands the GPU to one job at a time, art first when both
wait. Transcription takes a turn per Whisper call; while an art render holds the GPU it waits,
and its audio stays queued until it is transcribed. Without a launcher, nothing waits.
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.request
import uuid
from contextlib import contextmanager
from typing import Iterator

log = logging.getLogger(__name__)
LAUNCHER = os.environ.get("GEORGIOS_LAUNCHER", "http://127.0.0.1:47100")


def _post(path: str, body: dict, timeout: float = 2.0) -> dict:
    req = urllib.request.Request(f"{LAUNCHER}{path}", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read())


@contextmanager
def gpu_turn(owner: str = "scribbler", *, priority: int = 1, ttl: int = 300,
             max_wait: float = 900.0) -> Iterator[None]:
    """Holds the GPU for the body. Waits while someone else (an art render) has it."""
    lease = str(uuid.uuid4())
    granted, said, started = False, False, time.monotonic()
    try:
        while True:
            try:
                reply = _post("/gpu/acquire", {"id": lease, "owner": owner, "priority": priority, "ttl": ttl})
            except (OSError, ValueError):
                break  # no launcher: no turns, carry on as before
            if reply.get("granted"):
                granted = True
                break
            if not said:
                log.info("waiting for the GPU (held by %s)", (reply.get("holder") or {}).get("owner", "another job"))
                said = True
            if time.monotonic() - started > max_wait:
                log.warning("waited %.0f s for the GPU; going ahead", max_wait)
                break
            time.sleep(1.0)
        yield
    finally:
        if granted:
            try:
                _post("/gpu/release", {"id": lease})
            except (OSError, ValueError):
                pass
