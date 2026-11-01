"""Fallback capture on the GM's PC: what the voice-chat app plays, as an extra "loopback" track.

Players whose Foundry tab can't record (phone, no HTTPS, declined mic) are
still heard through Discord. Speech already on a player's own track is
removed later by the bleed de-duplication, so only the missing voices stay.

On Windows 10 2004+ the companion records just the chosen app (process
loopback), so Foundry music and other sounds stay out. If that fails, it falls
back to everything playing on the default output device.
"""
from __future__ import annotations

import logging
import sys
import threading
import time

import numpy as np

from .audio import PCM_MIME, SAMPLE_RATE
from .sessions import Participant, SessionStore, now_ms

log = logging.getLogger(__name__)

CHUNK_SECONDS = 5


def list_audio_apps() -> list[str]:
    try:
        import psutil
    except ImportError:
        return []
    known = {"discord.exe", "discordptb.exe", "discordcanary.exe", "teamspeak.exe", "ts3client_win64.exe",
             "mumble.exe", "zoom.exe", "ms-teams.exe", "skype.exe", "signal.exe", "chrome.exe", "msedge.exe",
             "firefox.exe", "vesktop.exe"}
    names = set()
    for p in psutil.process_iter(["name"]):
        n = (p.info.get("name") or "")
        if n.lower() in known:
            names.add(n)
    return sorted(names)


def find_pids(process_name: str) -> list[int]:
    """Matching PIDs, root processes first (Discord plays voice from a child of its main process)."""
    import psutil
    target = process_name.lower()
    procs = [p for p in psutil.process_iter(["name", "ppid"]) if (p.info.get("name") or "").lower() == target]
    pids = {p.pid for p in procs}
    return sorted((p.pid for p in procs), key=lambda pid: next(p.info["ppid"] for p in procs if p.pid == pid) in pids)


class _Resampler:
    """Any rate, any channel count, float32 -> 16 kHz mono int16."""

    def __init__(self, rate: int, channels: int):
        self.rate = rate
        self.channels = channels
        self._carry = np.zeros(0, dtype=np.float32)

    def __call__(self, frames: np.ndarray) -> bytes:
        mono = frames.reshape(-1, self.channels).mean(axis=1) if self.channels > 1 else frames.reshape(-1)
        mono = np.concatenate([self._carry, mono.astype(np.float32)])
        if self.rate == SAMPLE_RATE:
            out, self._carry = mono, np.zeros(0, dtype=np.float32)
        else:
            n_out = int(len(mono) * SAMPLE_RATE / self.rate)
            used = int(n_out * self.rate / SAMPLE_RATE)
            src = np.arange(used)
            out = np.interp(np.linspace(0, used - 1, n_out), src, mono[:used]) if n_out else np.zeros(0)
            self._carry = mono[used:]
        return (np.clip(out, -1, 1) * 32767).astype("<i2").tobytes()


class LoopbackCapture:
    def __init__(self, store: SessionStore):
        self.store = store
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.session_id: str | None = None
        self.mode = ""
        self.error = ""
        self.on_chunk = None

    @property
    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def start(self, session_id: str, process_name: str) -> str:
        if sys.platform != "win32":
            raise RuntimeError("App audio capture is only available on Windows.")
        if self.running:
            return self.mode
        session = self.store.get(session_id)
        self.store.upsert_participant(session_id, Participant(
            track_id="loopback", user_id="", user_name=process_name.removesuffix(".exe"), source="loopback"))
        self.session_id = session_id
        self.stop_event.clear()
        self.error = ""
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(session_id, session.started_at, process_name, ready),
                                       name="gs-loopback", daemon=True)
        self.thread.start()
        ready.wait(timeout=5)
        if self.error and not self.running:
            raise RuntimeError(self.error)
        return self.mode

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=8)
        self.thread = None
        self.session_id = None

    def _sink(self, session_id: str):
        segment_id = f"l{int(time.time()):x}"
        start_ms = now_ms()
        seq = 0
        buf = bytearray()

        def write(pcm: bytes, final: bool = False):
            nonlocal seq
            buf.extend(pcm)
            if len(buf) >= SAMPLE_RATE * 2 * CHUNK_SECONDS or (final and buf):
                meta = self.store.add_chunk(session_id, "loopback", segment_id, seq, bytes(buf), start_ms, PCM_MIME)
                seq += 1
                buf.clear()
                if self.on_chunk:
                    self.on_chunk(session_id, meta)
        return write

    def _run(self, session_id: str, _started_at: int, process_name: str, ready: threading.Event) -> None:
        try:
            pids = find_pids(process_name)
            if pids:
                try:
                    from .process_loopback import ProcessLoopback
                    with ProcessLoopback(pids[0]) as cap:
                        self.mode = f"{process_name} only"
                        ready.set()
                        self._pump(session_id, cap.read, cap.rate, cap.channels)
                        return
                except Exception as exc:
                    log.warning("process loopback unavailable (%s); capturing the whole output device", exc)
            self.mode = "all PC audio (default output device)"
            self._device_loopback(session_id, ready)
        except Exception as exc:
            self.error = str(exc)
            log.exception("loopback capture failed")
        finally:
            ready.set()

    def _pump(self, session_id: str, read, rate: int, channels: int) -> None:
        write = self._sink(session_id)
        resample = _Resampler(rate, channels)
        while not self.stop_event.is_set():
            frames = read()
            if frames is None:
                time.sleep(0.01)
                continue
            if frames.size:
                write(resample(frames))
        write(b"", final=True)

    def _device_loopback(self, session_id: str, ready: threading.Event) -> None:
        import pyaudiowpatch as pyaudio

        with pyaudio.PyAudio() as p:
            device = p.get_default_wasapi_loopback()
            rate, channels = int(device["defaultSampleRate"]), int(device["maxInputChannels"])
            stream = p.open(format=pyaudio.paFloat32, channels=channels, rate=rate, input=True,
                            input_device_index=device["index"], frames_per_buffer=rate // 10)
            ready.set()

            def read():
                avail = stream.get_read_available()
                if not avail:
                    return None
                return np.frombuffer(stream.read(avail, exception_on_overflow=False), dtype=np.float32)

            try:
                self._pump(session_id, read, rate, channels)
            finally:
                stream.stop_stream()
                stream.close()
