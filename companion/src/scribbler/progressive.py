"""Progressive transcription: audio is transcribed during the session and deleted once it is.

A long session never piles up on disk, and when the GM presses Stop only the last few seconds
are left to transcribe. Two paces, chosen per session by the world's "Live transcript" setting:

- live: a batch about every 30 seconds per speaker (``whisper.live_batch_seconds``), so the GM
  panel and the assistant know what was said within a minute;
- rolling: a batch every few minutes (``whisper.rolling_minutes``).

Both use the main Whisper model, so what they write is the final transcript.

Per segment (one continuous recording of one speaker) the companion keeps, under
``progress/<track>/<segment>/``:

    progress.json   how far decoding and transcription got (survives a companion restart)
    header.bin      WebM: everything before the first cluster. Ogg/MP4: the first chunk.
    tail.bin        WebM: bytes from the last cluster boundary, so the next chunk decodes with true timestamps
    pending.pcm     decoded audio not yet transcribed (16 kHz mono s16)
    segments.jsonl  transcribed segments with word timestamps: the material for the final transcript

Raw MediaRecorder chunks are deleted as soon as they are decoded, unless
``retention.keep_raw_audio`` is on.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from . import fsutil
from .audio import PCM_MIME, SAMPLE_RATE, decode_bytes, decode_bytes_timed
from .sessions import Session, SegmentMeta, SessionStore
from .transcribe import Transcriber, build_hotwords
from .transcript import Segment, Word, format_ts, normalize, similarity_text, speaker_label

log = logging.getLogger(__name__)

CLUSTER_ID = b"\x1f\x43\xb6\x75"  # WebM Cluster element
HOLDBACK_S = 3.0      # the newest audio waits for the next batch, so no word is cut in half
IDLE_FLUSH_S = 20.0   # a speaker who paused or left still gets transcribed
MAX_WINDOW_S = 600.0  # never hand Whisper more than ten minutes at once
LINE_GAP_S = 1.2      # a pause this long starts a new live line

Key = tuple[str, str, str]


@dataclass
class Progress:
    seq: int = -1                       # last chunk decoded
    decoded_until: float = 0.0          # container time decoded so far
    pending_start: float = 0.0          # container time of the first sample in pending.pcm
    header_samples: int | None = None   # Ogg/MP4: audio contained in the header chunk itself
    last_audio_at: float = 0.0          # wall clock of the last ingest that brought audio
    last_word_end: float = 0.0          # session time where the last committed word ended
    tail_words: list | None = None      # the last few committed words, [normalized text, end], for seam checks


def quiet_point(pcm: np.ndarray, start_s: float, stop_s: float, run_s: float = 0.3) -> float | None:
    """Middle of the first stretch of ``run_s`` silence between two times (seconds into ``pcm``)."""
    frame = SAMPLE_RATE // 20  # 50 ms
    n = len(pcm) // frame
    if n == 0:
        return None
    rms = np.sqrt(np.mean(pcm[: n * frame].reshape(n, frame) ** 2, axis=1))
    threshold = max(0.004, 0.15 * float(np.percentile(rms, 90)))
    run = max(1, int(run_s * 20))
    for f in range(max(0, int(start_s * 20)), min(n - run, int(stop_s * 20))):
        if np.all(rms[f:f + run] < threshold):
            return (f + run / 2) / 20
    return None


def segment_to_dict(s: Segment) -> dict:
    return {"track_id": s.track_id, "start": s.start, "end": s.end, "text": s.text, "avg_logprob": s.avg_logprob,
            "no_speech_prob": s.no_speech_prob, "source": s.source,
            "words": [[w.start, w.end, w.text, w.prob, w.rms] for w in s.words]}


def segment_from_dict(d: dict) -> Segment:
    words = [Word(track_id=d["track_id"], start=w[0], end=w[1], text=w[2], prob=w[3], rms=w[4], source=d["source"])
             for w in d["words"]]
    return Segment(track_id=d["track_id"], start=d["start"], end=d["end"], text=d["text"], avg_logprob=d["avg_logprob"],
                   no_speech_prob=d["no_speech_prob"], words=words, source=d["source"])


class Progressive:
    def __init__(self, store: SessionStore, transcriber: Transcriber, config):
        self.store = store
        self.transcriber = transcriber
        self.config = config
        self.lines: dict[str, list[dict]] = {}
        self.counter: dict[str, int] = {}
        self._active: set[Key] = set()
        self._key_locks: dict[Key, threading.Lock] = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._resume()
        self._thread = threading.Thread(target=self._run, name="gs-progressive", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------- plumbing ---

    def pdir(self, key: Key) -> Path:
        session_id, track_id, segment_id = key
        return self.store.dir(session_id) / "progress" / track_id / segment_id

    def _key_lock(self, key: Key) -> threading.Lock:
        with self._lock:
            return self._key_locks.setdefault(key, threading.Lock())

    def _load(self, key: Key) -> Progress:
        path = self.pdir(key) / "progress.json"
        if path.exists():
            return Progress(**json.loads(fsutil.read_text(path)))
        return Progress()

    def _save(self, key: Key, st: Progress) -> None:
        d = self.pdir(key)
        d.mkdir(parents=True, exist_ok=True)
        fsutil.write_atomic(d / "progress.json", json.dumps(asdict(st)))

    def _meta(self, key: Key) -> SegmentMeta:
        session_id, track_id, segment_id = key
        path = self.store.audio_dir(session_id) / track_id / segment_id / "meta.json"
        return SegmentMeta.model_validate_json(fsutil.read_text(path))

    def _batch_seconds(self, session: Session) -> float:
        if session.live:
            return float(self.config.get("whisper", "live_batch_seconds", default=30))
        return float(self.config.get("whisper", "rolling_minutes", default=10)) * 60

    def _pending_seconds(self, key: Key) -> float:
        f = self.pdir(key) / "pending.pcm"
        return f.stat().st_size / 2 / SAMPLE_RATE if f.exists() else 0.0

    def _resume(self) -> None:
        """After a restart, pick up sessions that are still recording."""
        for session in self.store.list():
            if session.status == "recording":
                for meta in self.store.segments(session.id):
                    self._active.add((session.id, meta.track_id, meta.segment_id))

    def on_chunk(self, session_id: str, meta: SegmentMeta) -> None:
        with self._lock:
            self._active.add((session_id, meta.track_id, meta.segment_id))
        self._wake.set()

    # ------------------------------------------------------------ the loop ---

    def _run(self) -> None:
        while True:
            self._wake.wait(timeout=5)
            self._wake.clear()
            with self._lock:
                keys = list(self._active)
            for key in keys:
                try:
                    finished = self._tick(key)
                except (KeyError, FileNotFoundError):  # session or audio deleted meanwhile
                    finished = True
                except Exception:
                    log.exception("progressive transcription failed for %s", key)
                    finished = True
                if finished:
                    with self._lock:
                        self._active.discard(key)

    def _tick(self, key: Key) -> bool:
        """One look at a segment. Returns True once it needs no more background attention."""
        session = self.store.get(key[0])
        with self._key_lock(key):
            st = self._load(key)
            self._ingest(key, self._meta(key), st)
            pending = self._pending_seconds(key)
            idle = time.time() - st.last_audio_at >= IDLE_FLUSH_S
            if pending >= self._batch_seconds(session) or (idle and pending > HOLDBACK_S + 1):
                self._transcribe(key, session, self._meta(key), st, final=False)
        # Once recording stops, the "Transcribe + notes" step finishes the rest.
        return session.status != "recording"

    # ------------------------------------------------------------- decoding ---

    def _ingest(self, key: Key, meta: SegmentMeta, st: Progress) -> None:
        """Decode every newly arrived chunk into pending.pcm, then delete the raw chunks."""
        received = set(meta.chunks)
        upto = st.seq
        while upto + 1 in received:
            upto += 1
        if upto <= st.seq:
            return
        session_id, track_id, segment_id = key
        seg_dir = self.store.audio_dir(session_id) / track_id / segment_id
        parts = [seg_dir / f"{s:07d}.part" for s in range(st.seq + 1, upto + 1)]
        new_bytes = b"".join(p.read_bytes() for p in parts)
        d = self.pdir(key)
        d.mkdir(parents=True, exist_ok=True)
        audio, start = self._decode(d, st, new_bytes, parts[0].read_bytes() if st.seq < 0 else b"", meta.mime)
        if audio is not None and len(audio):
            gap = start - st.decoded_until
            if gap > 0.05:  # chunks went missing: keep the timeline with silence
                audio = np.concatenate([np.zeros(int(gap * SAMPLE_RATE), dtype=np.float32), audio])
            with (d / "pending.pcm").open("ab") as fh:
                fh.write((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
            st.decoded_until += len(audio) / SAMPLE_RATE
            st.last_audio_at = time.time()
        st.seq = upto
        self._save(key, st)
        if not self.config.get("retention", "keep_raw_audio", default=False):
            for p in parts:
                p.unlink(missing_ok=True)

    def _decode(self, d: Path, st: Progress, new_bytes: bytes, first_part: bytes, mime: str):
        """Returns (audio after ``st.decoded_until``, container time where it starts)."""
        if mime.startswith(PCM_MIME):
            return decode_bytes(new_bytes, mime), st.decoded_until
        header_f, tail_f = d / "header.bin", d / "tail.bin"

        if "webm" in mime:
            # MediaRecorder slices don't line up with WebM clusters. A slice that starts mid-cluster
            # only decodes with the right timestamps after its cluster's header, so each batch is
            # decoded as: container header + bytes from the last cluster boundary + new bytes.
            if st.seq < 0:
                first = new_bytes.find(CLUSTER_ID)
                if first > 0:
                    header_f.write_bytes(new_bytes[:first])
                data, carried = new_bytes, new_bytes
            elif header_f.exists():
                tail = tail_f.read_bytes() if tail_f.exists() else b""
                data, carried = header_f.read_bytes() + tail + new_bytes, tail + new_bytes
            else:
                data, carried = None, b""
            if data is not None:
                last = carried.rfind(CLUSTER_ID)
                tail_f.write_bytes(carried[last:] if last >= 0 else carried)
                audio, times = decode_bytes_timed(data, mime)
                start = next(((i, t) for i, t in times if t >= st.decoded_until - 0.02), None)
                if start is None:
                    return None, st.decoded_until
                return audio[start[0]:], max(start[1], st.decoded_until)

        # Ogg and MP4: the first chunk carries the header; decode it in front of new data, then cut its audio.
        if st.seq < 0:
            header_f.write_bytes(first_part)
            audio, times = decode_bytes_timed(new_bytes, mime)
            return audio, (times[0][1] if times else 0.0)
        header = header_f.read_bytes()
        if st.header_samples is None:
            st.header_samples = len(decode_bytes(header, mime))
        audio, times = decode_bytes_timed(header + new_bytes, mime)
        after = [t for i, t in times if i >= st.header_samples]
        return audio[st.header_samples:], (after[0] if after else st.decoded_until)

    # --------------------------------------------------------- transcribing ---

    def _transcribe(self, key: Key, session: Session, meta: SegmentMeta, st: Progress, *, final: bool) -> None:
        d = self.pdir(key)
        pending_f = d / "pending.pcm"
        if not pending_f.exists():
            return
        track_id = key[1]
        participant = session.participants.get(track_id)
        source = participant.source if participant else "browser"
        speaker = speaker_label(participant.model_dump() if participant else None, track_id)
        hotwords = build_hotwords(session.glossary)
        seg_offset = max(0.0, (meta.start_ms - session.started_at) / 1000)
        batch = self._batch_seconds(session)

        while True:
            total = pending_f.stat().st_size // 2
            if total == 0:
                break
            take = min(total, int(MAX_WINDOW_S * SAMPLE_RATE))
            last_window = take == total
            pcm = np.fromfile(pending_f, dtype="<i2", count=take).astype(np.float32) / 32768.0
            offset = seg_offset + st.pending_start
            end = offset + take / SAMPLE_RATE
            segments = self.transcriber.transcribe_audio(pcm, track_id=track_id, offset=offset, source=source,
                                                         hotwords=hotwords)
            if final and last_window:
                committed, cut = segments, take
            else:
                committed = [s for s in segments if s.end <= end - HOLDBACK_S]
                if committed:
                    # Cut in real silence after the last committed segment. Whisper's segment ends can
                    # land inside the last word; cutting there would transcribe that word twice.
                    last_end = committed[-1].end - offset
                    later = [s.start - offset for s in segments[len(committed):]]
                    limit = min([end - offset - HOLDBACK_S] + later)
                    quiet = quiet_point(pcm, max(0.0, last_end - 0.2), limit)
                    cut_rel = quiet if quiet is not None else (later[0] if later and later[0] >= last_end else last_end)
                elif not segments:
                    cut_rel = end - offset - HOLDBACK_S  # silence: let it go, keep only the holdback
                else:
                    cut_rel = 0.0                        # one long utterance still running: wait for more audio
                cut = min(take, max(0, int(cut_rel * SAMPLE_RATE)))

            committed = self._trim_seam(st, committed)

            if committed:
                with (d / "segments.jsonl").open("a", encoding="utf-8") as fh:
                    for s in committed:
                        fh.write(json.dumps(segment_to_dict(s), ensure_ascii=False) + "\n")
                for s in committed:
                    self._lines_from(session.id, s, speaker, source)

            rest = np.fromfile(pending_f, dtype="<i2", offset=cut * 2)
            pending_f.write_bytes(rest.tobytes())
            st.pending_start += cut / SAMPLE_RATE
            self._save(key, st)

            remaining = len(rest) / SAMPLE_RATE
            if final:
                if not len(rest):
                    break
                continue
            if cut == 0 or remaining < batch:
                break

    @staticmethod
    def _trim_seam(st: Progress, committed: list[Segment]) -> list[Segment]:
        """Drop words the previous batch already committed.

        Two checks: by time (a word that starts before the last committed word ended), and by text
        (the batch opens with the same words the last one closed on, within two seconds: Whisper
        sometimes places a seam word a little early, so the next batch hears it again).
        """
        for s in committed:
            s.words = [w for w in s.words if w.start >= st.last_word_end - 0.05]
        words = [w for s in committed for w in s.words]
        tail = st.tail_words or []
        if words and tail and words[0].start - tail[-1][1] < 2.0:
            for k in range(min(4, len(tail), len(words)), 0, -1):
                if [normalize(w.text) for w in words[:k]] == [t[0] for t in tail[-k:]]:
                    drop = {id(w) for w in words[:k]}
                    for s in committed:
                        s.words = [w for w in s.words if id(w) not in drop]
                    break
        committed = [s for s in committed if s.words or not s.text.strip()]
        kept = [w for s in committed for w in s.words]
        if kept:
            st.last_word_end = max(st.last_word_end, max(w.end for w in kept))
            st.tail_words = (tail + [[normalize(w.text), w.end] for w in kept])[-4:]
        return committed

    def finalize(self, session_id: str, progress: Callable[[float, str], None] | None = None) -> None:
        """Decode and transcribe whatever is left. Called when the GM processes the session."""
        session = self.store.get(session_id)
        metas = self.store.segments(session_id)
        for i, meta in enumerate(metas):
            key = (session_id, meta.track_id, meta.segment_id)
            participant = session.participants.get(meta.track_id)
            if progress:
                progress(i / max(1, len(metas)), f"Transcribing the rest of {participant.user_name if participant else meta.track_id}")
            with self._key_lock(key):
                st = self._load(key)
                self._ingest(key, meta, st)
                self._transcribe(key, session, meta, st, final=True)
        with self._lock:
            self._active = {k for k in self._active if k[0] != session_id}

    def load_segments(self, session_id: str) -> list[Segment]:
        out = []
        root = self.store.dir(session_id) / "progress"
        for f in sorted(root.glob("*/*/segments.jsonl")):
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    out.append(segment_from_dict(json.loads(line)))
        return out

    def stats(self, session_id: str) -> dict:
        """How far the session's audio has been received and transcribed, in session seconds."""
        session = self.store.get(session_id)
        received = transcribed = 0.0
        for meta in self.store.segments(session_id):
            st = self._load((session_id, meta.track_id, meta.segment_id))
            base = max(0.0, (meta.start_ms - session.started_at) / 1000)
            received = max(received, base + st.decoded_until)
            transcribed = max(transcribed, base + st.pending_start)
        return {"received_s": round(received, 1), "transcribed_s": round(transcribed, 1)}

    # ------------------------------------------------------------ live lines ---

    def _lines_from(self, session_id: str, seg: Segment, speaker: str, source: str) -> None:
        if not seg.text.strip() or (seg.no_speech_prob > 0.7 and seg.avg_logprob < -0.8):
            return
        groups, current = [], []
        for w in seg.words:
            if current and w.start - current[-1].end > LINE_GAP_S:
                groups.append(current)
                current = []
            current.append(w)
        if current:
            groups.append(current)
        for words in groups or [[]]:
            text = "".join(w.text for w in words).strip() if words else seg.text.strip()
            start = words[0].start if words else seg.start
            loud = float(np.mean([w.rms for w in words])) if words else 0.0
            if text:
                self._add_line(session_id, {"t": round(start, 2), "ts": format_ts(start), "track_id": seg.track_id,
                                            "speaker": speaker, "text": text, "rms": loud, "source": source})

    def _add_line(self, session_id: str, line: dict) -> None:
        with self._lock:
            lines = self.lines.setdefault(session_id, [])
            for i, other in enumerate(lines):
                if other["track_id"] == line["track_id"] or abs(other["t"] - line["t"]) > 4:
                    continue
                if similarity_text(other["text"], line["text"]) < 0.6:
                    continue
                # Same words on two tracks: one is bleed. Loopback and quieter copies lose.
                line_wins = (other["source"] == "loopback" and line["source"] != "loopback") or (
                    line["source"] == other["source"] and line["rms"] > other["rms"])
                if not line_wins:
                    return
                lines.pop(i)
                break
            n = self.counter.get(session_id, 0) + 1
            self.counter[session_id] = n
            line["n"] = n
            lines.append(line)
            lines.sort(key=lambda x: x["t"])

    def since(self, session_id: str, n: int) -> dict:
        with self._lock:
            lines = [dict(x) for x in self.lines.get(session_id, []) if x["n"] > n]
            last = self.counter.get(session_id, 0)
        return {"lines": [{k: x[k] for k in ("t", "ts", "speaker", "text", "n")} for x in lines], "next": last}

    def recent(self, session_id: str, minutes: float) -> list[dict]:
        with self._lock:
            lines = list(self.lines.get(session_id, []))
        if not lines:
            return []
        cutoff = lines[-1]["t"] - minutes * 60
        return [x for x in lines if x["t"] >= cutoff]
