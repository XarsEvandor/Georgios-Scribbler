"""Progressive transcription without a GPU: a fake transcriber finds tone bursts at known times."""
import io

import av
import numpy as np
import pytest

from scribbler.config import Config
from scribbler.progressive import Progressive
from scribbler.sessions import Participant, SessionStore
from scribbler.transcript import Segment, Word

SR48 = 48000
BURSTS = [1.0 + 3.0 * i for i in range(13)]  # 1 s tones at 1, 4, 7, ... 37 s
LENGTH_S = 41.0


def tone_track() -> np.ndarray:
    t = np.arange(int(LENGTH_S * SR48)) / SR48
    audio = np.zeros_like(t, dtype=np.float32)
    for b in BURSTS:
        m = (t >= b) & (t < b + 1.0)
        audio[m] = 0.5 * np.sin(2 * np.pi * 440 * t[m])
    return audio


def encode_webm(samples: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with av.open(buf, mode="w", format="webm") as out:
        stream = out.add_stream("libopus", rate=SR48)
        stream.layout = "mono"
        pcm = (samples * 32767).astype(np.int16)
        for i in range(0, len(pcm), 960):
            frame = av.AudioFrame.from_ndarray(pcm[i:i + 960].reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate = SR48
            for p in stream.encode(frame):
                out.mux(p)
        for p in stream.encode(None):
            out.mux(p)
    return buf.getvalue()


class BurstTranscriber:
    """Stands in for Whisper: one segment per stretch of loud audio, timed like Whisper would."""

    def __init__(self):
        self.calls = []

    def transcribe_audio(self, audio, *, track_id, offset, source="browser", hotwords=None, **_):
        self.calls.append((offset, len(audio) / 16000))
        frame = 160
        n = len(audio) // frame
        loud = [np.sqrt(np.mean(audio[i * frame:(i + 1) * frame] ** 2)) > 0.05 for i in range(n)]
        out, start = [], None
        for i, on in enumerate(loud + [False]):
            if on and start is None:
                start = i
            elif not on and start is not None:
                s, e = offset + start * 0.01, offset + i * 0.01
                w = Word(track_id=track_id, start=s, end=e, text=f" tone{round(s)}", prob=0.9, rms=0.3, source=source)
                out.append(Segment(track_id=track_id, start=s, end=e, text=f"tone{round(s)}", avg_logprob=-0.1,
                                   no_speech_prob=0.01, words=[w], source=source))
                start = None
        return out


@pytest.fixture()
def setup(tmp_path):
    cfg = Config(tmp_path)
    cfg.update({"whisper": {"live_batch_seconds": 8}})
    store = SessionStore(cfg.sessions_dir)
    fake = BurstTranscriber()
    prog = Progressive(store, fake, cfg)
    s = store.create("w", participants=[Participant(track_id="u1", user_name="Maria")])
    data = encode_webm(tone_track())
    rng = np.random.default_rng(7)
    cuts = sorted(set(rng.integers(200, len(data) - 200, size=28).tolist()))
    chunks = [data[a:b] for a, b in zip([0] + cuts, cuts + [len(data)])]  # mid-cluster cuts, like MediaRecorder
    return cfg, store, prog, fake, s, chunks


def feed(store, s, chunks, lo, hi, start_ms):
    for seq in range(lo, hi):
        store.add_chunk(s.id, "u1", "seg1", seq, chunks[seq], start_ms, "audio/webm;codecs=opus")


def check_bursts(prog, s, shift):
    segs = prog.load_segments(s.id)
    starts = sorted(x.start for x in segs)
    assert len(starts) == len(BURSTS), starts
    for got, want in zip(starts, BURSTS):
        assert abs(got - (want + shift)) < 0.12, (got, want + shift)


def test_bursts_land_once_at_the_right_time(setup):
    _cfg, store, prog, fake, s, chunks = setup
    key = (s.id, "u1", "seg1")
    start_ms = s.started_at + 2000  # this player's mic opened 2 s into the session
    n = len(chunks)
    for lo, hi in [(0, n // 3), (n // 3, 2 * n // 3), (2 * n // 3, n)]:
        feed(store, s, chunks, lo, hi, start_ms)
        prog._tick(key)
    # Raw chunks are gone once decoded; only the unsent holdback stays pending.
    assert not list((store.audio_dir(s.id) / "u1" / "seg1").glob("*.part"))
    assert prog._pending_seconds(key) < 12
    assert len(fake.calls) >= 2  # transcribed during the "session", not only at the end
    store.update(s.id, status="stopped")
    prog.finalize(s.id)
    check_bursts(prog, s, 2.0)
    assert prog._pending_seconds(key) == 0
    st = prog.stats(s.id)
    assert st["transcribed_s"] == pytest.approx(st["received_s"], abs=0.2) and st["received_s"] > 42


def test_rolling_mode_waits_for_the_window(setup):
    _cfg, store, prog, fake, s, chunks = setup
    store.update(s.id, live=False)  # rolling: every 10 minutes by default
    feed(store, s, chunks, 0, len(chunks), s.started_at)
    prog._tick((s.id, "u1", "seg1"))
    assert fake.calls == []  # 41 s of audio is well under the rolling window
    prog.finalize(s.id)
    check_bursts(prog, s, 0.0)


def test_restart_resumes_from_disk(setup):
    cfg, store, prog, fake, s, chunks = setup
    key = (s.id, "u1", "seg1")
    half = len(chunks) // 2
    feed(store, s, chunks, 0, half, s.started_at)
    prog._tick(key)
    # The companion restarts: a fresh instance must pick up where the old one stopped.
    prog2 = Progressive(store, BurstTranscriber(), cfg)
    assert key in prog2._active
    feed(store, s, chunks, half, len(chunks), s.started_at)
    prog2._tick(key)
    prog2.finalize(s.id)
    check_bursts(prog2, s, 0.0)


def test_seam_drops_repeated_words():
    from scribbler.progressive import Progress

    def seg(words):
        ws = [Word(track_id="t", start=s, end=e, text=f" {txt}") for txt, s, e in words]
        return Segment(track_id="t", start=ws[0].start, end=ws[-1].end, text=" ".join(w for w, _, _ in words),
                       avg_logprob=-0.1, no_speech_prob=0.0, words=ws)

    st = Progress()
    first = Progressive._trim_seam(st, [seg([("across", 10.0, 10.4), ("the", 10.5, 10.6)])])
    assert [w.text for w in first[0].words] == [" across", " the"]
    # The next batch hears "the" again, a little later than the first batch placed it.
    second = Progressive._trim_seam(st, [seg([("The", 10.9, 11.0), ("bar.", 11.1, 11.4), ("It", 11.8, 11.9)])])
    assert [w.text for w in second[0].words] == [" bar.", " It"]
    # A genuine repeat much later is kept.
    third = Progressive._trim_seam(st, [seg([("It", 20.0, 20.1)])])
    assert [w.text for w in third[0].words] == [" It"]
