"""Build a synthetic multi-track session for end-to-end testing (Windows only).

Uses the Windows speech synthesizer to voice a short scene, places each line on
its speaker's track, leaks a quiet copy of other voices into one player's track
(a player without headphones), splits one track into two segments (pause and
resume), encodes everything to WebM/Opus like MediaRecorder does, and feeds the
chunks into a SessionStore.

    uv run python scripts/make_synthetic_session.py [--data-dir DIR]
"""
from __future__ import annotations

import argparse
import io
import subprocess
import tempfile
import wave
from pathlib import Path

import av
import numpy as np

from scribbler.config import Config
from scribbler.sessions import Participant, SessionStore

SR = 48000

SPEAKERS = {
    "gm": {"voice": "Microsoft David Desktop", "rate": 0, "user_name": "Giorgos", "is_gm": True},
    "u_maria": {"voice": "Microsoft Zira Desktop", "rate": 0, "user_name": "Maria", "character_name": "Thalia"},
    "u_nikos": {"voice": "Microsoft David Desktop", "rate": 3, "user_name": "Nikos", "character_name": "Brother Oren"},
}

SCRIPT = [
    ("gm", "The rain hammers the roof of the Gilded Eel as you step inside. Behind the bar, a stout dwarf polishes a mug. He introduces himself as Bram Thistlewick."),
    ("u_maria", "Thalia walks up to the bar. Bram, we are looking for the Ember Key. The harbor master said you might know where it is."),
    ("gm", "Bram lowers his voice. The Ember Key was stolen by the Drowned Choir three nights ago. They took it to the old lighthouse on Saltmarsh point."),
    ("u_nikos", "Brother Oren asks, what does the Drowned Choir want with it?"),
    ("gm", "They mean to open the Sunken Gate under the lighthouse. If they do, the whole coast floods. Bram offers you fifty gold pieces to bring the key back."),
    ("u_maria", "We accept. But I want to see the gold first."),
    ("gm", "Bram slides a small pouch across the bar. It holds fifty gold pieces. He also gives Brother Oren a silver holy symbol that belonged to his late wife."),
    ("u_nikos", "I roll insight to see if he is lying. That is a seventeen."),
    ("gm", "He is telling the truth, but he is terrified. He keeps glancing at a hooded figure in the corner who leaves as soon as you notice him."),
    ("u_maria", "We follow the hooded figure outside!"),
]


def synthesize(lines: list[tuple[str, str]], rate_by_line: list[int], out_dir: Path) -> list[Path]:
    script = ["Add-Type -AssemblyName System.Speech", "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer"]
    paths = []
    for i, ((voice, text), rate) in enumerate(zip(lines, rate_by_line)):
        p = out_dir / f"line{i:02d}.wav"
        paths.append(p)
        safe = text.replace("'", "''")
        script += [f"$s.SelectVoice('{voice}')", f"$s.Rate = {rate}", f"$s.SetOutputToWaveFile('{p}')",
                   f"$s.Speak('{safe}')"]
    script.append("$s.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-Command", "; ".join(script)], check=True)
    return paths


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        data = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    # Linear resample to 48 kHz; good enough for a test fixture.
    x_old = np.linspace(0, 1, num=len(data), endpoint=False)
    x_new = np.linspace(0, 1, num=int(len(data) * SR / sr), endpoint=False)
    return np.interp(x_new, x_old, data).astype(np.float32)


def encode_webm(samples: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with av.open(buf, mode="w", format="webm") as out:
        stream = out.add_stream("libopus", rate=SR)
        stream.layout = "mono"
        stream.bit_rate = 48000
        pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
        frame_size = 960
        for i in range(0, len(pcm), frame_size):
            chunk = pcm[i:i + frame_size]
            frame = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate = SR
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, default=None)
    args = ap.parse_args()

    cfg = Config(args.data_dir)
    store = SessionStore(cfg.sessions_dir)

    with tempfile.TemporaryDirectory() as tmp:
        lines = [(SPEAKERS[s]["voice"], text) for s, text in SCRIPT]
        rates = [SPEAKERS[s]["rate"] for s, _ in SCRIPT]
        clips = [read_wav(p) for p in synthesize(lines, rates, Path(tmp))]

    # Timeline: lines back to back with 0.7 s gaps.
    gap = int(0.7 * SR)
    starts, t = [], SR  # one second of lead-in
    for clip in clips:
        starts.append(t)
        t += len(clip) + gap
    total = t + SR
    tracks = {k: np.zeros(total, dtype=np.float32) for k in SPEAKERS}
    for (speaker, _), clip, start in zip(SCRIPT, clips, starts):
        tracks[speaker][start:start + len(clip)] += clip * 0.8
        if speaker != "u_nikos":  # Nikos has no headphones: everyone else leaks in quietly
            tracks["u_nikos"][start:start + len(clip)] += clip * 0.12

    participants = [Participant(track_id=k, user_id=k, user_name=v["user_name"],
                                character_name=v.get("character_name", ""), is_gm=v.get("is_gm", False))
                    for k, v in SPEAKERS.items()]
    session = store.create("synthetic-world", "Synthetic World", participants=participants)
    t0 = session.started_at

    def feed(track_id: str, samples: np.ndarray, segment_id: str, offset_samples: int) -> None:
        data = encode_webm(samples)
        size = 16_000
        start_ms = t0 + int(offset_samples * 1000 / SR)
        for seq, i in enumerate(range(0, len(data), size)):
            store.add_chunk(session.id, track_id, segment_id, seq, data[i:i + size], start_ms, "audio/webm;codecs=opus")

    feed("gm", tracks["gm"], "seg1", 0)
    feed("u_nikos", tracks["u_nikos"], "seg1", 0)
    # Maria paused halfway through: two segments with their own start times.
    half = starts[5] - SR // 2
    feed("u_maria", tracks["u_maria"][:half], "seg1", 0)
    feed("u_maria", tracks["u_maria"][half:], "seg2", half)
    store.update(session.id, status="stopped")
    print(session.id)


if __name__ == "__main__":
    main()
