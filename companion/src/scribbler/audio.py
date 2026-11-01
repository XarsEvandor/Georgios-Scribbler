"""Audio decoding helpers."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000


PCM_MIME = "audio/L16"  # raw 16 kHz mono s16le, written by the loopback capture


def decode_bytes(data: bytes, mime: str = "") -> np.ndarray:
    return decode_bytes_timed(data, mime)[0]


def decode_bytes_timed(data: bytes, mime: str = "") -> tuple[np.ndarray, list[tuple[int, float]]]:
    """Like decode_bytes, plus (sample index, container time in seconds) for each decoded frame."""
    if mime.startswith(PCM_MIME):
        audio = np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        return audio, [(0, 0.0)]
    return _decode(io.BytesIO(data))


def decode_to_16k_mono(path: Path | str | io.BytesIO) -> np.ndarray:
    """Decode any container PyAV understands into 16 kHz mono float32.

    MediaRecorder streams can end mid-cluster (tab closed, network drop). We keep
    everything decoded up to the first unreadable packet instead of failing.
    """
    return _decode(path)[0]


def _decode(path) -> tuple[np.ndarray, list[tuple[int, float]]]:
    import av

    pieces: list[np.ndarray] = []
    times: list[tuple[int, float]] = []
    n = 0
    try:
        container = av.open(path if isinstance(path, io.BytesIO) else str(path))
    except Exception:
        return np.zeros(0, dtype=np.float32), []
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    with container:
        if not container.streams.audio:
            return np.zeros(0, dtype=np.float32), []
        stream = container.streams.audio[0]
        try:
            for packet in container.demux(stream):
                try:
                    frames = packet.decode()
                except Exception:
                    continue
                for frame in frames:
                    if frame.pts is not None and frame.time_base is not None:
                        times.append((n, float(frame.pts * frame.time_base)))
                    frame.pts = None  # let the resampler ignore broken timestamps
                    for out in resampler.resample(frame):
                        arr = out.to_ndarray().reshape(-1)
                        pieces.append(arr)
                        n += len(arr)
        except Exception:
            pass
        try:
            for out in resampler.resample(None):
                pieces.append(out.to_ndarray().reshape(-1))
        except Exception:
            pass
    if not pieces:
        return np.zeros(0, dtype=np.float32), times
    return np.concatenate(pieces).astype(np.float32) / 32768.0, times


def rms(audio: np.ndarray, start: float, end: float) -> float:
    a = max(0, int(start * SAMPLE_RATE))
    b = min(len(audio), int(end * SAMPLE_RATE))
    if b <= a:
        return 0.0
    window = audio[a:b]
    return float(np.sqrt(np.mean(window * window)))
