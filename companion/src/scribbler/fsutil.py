"""File helpers that survive Windows' locking.

On Windows a file can't be replaced while another thread has it open, and opening it can fail for
the instant a replace is in progress. The transcription thread reads session files every few seconds
while requests write them, so both sides retry briefly instead of failing.
"""
from __future__ import annotations

import time
from pathlib import Path

TRIES = 60
DELAY = 0.025


def replace(tmp: Path, dest: Path) -> None:
    for attempt in range(TRIES):
        try:
            tmp.replace(dest)
            return
        except PermissionError:
            if attempt == TRIES - 1:
                raise
            time.sleep(DELAY)


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    replace(tmp, path)


def read_text(path: Path) -> str:
    for attempt in range(TRIES):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt == TRIES - 1:
                raise
            time.sleep(DELAY)
    raise PermissionError(path)
