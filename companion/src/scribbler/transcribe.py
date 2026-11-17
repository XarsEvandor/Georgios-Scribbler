"""Whisper transcription (faster-whisper / CTranslate2)."""
from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path
from typing import Callable

import numpy as np

from .audio import SAMPLE_RATE, rms
from .config import Config
from .gputurn import gpu_turn
from .languages import whisper_options
from .sessions import SessionStore
from .transcript import Segment, Word, build_turns, clean, dedup_words, render_markdown, render_plain

log = logging.getLogger(__name__)

_dll_dirs_added = False


def add_cuda_dll_dirs() -> None:
    """Expose the pip-installed cuBLAS/cuDNN DLLs to CTranslate2 on Windows."""
    global _dll_dirs_added
    if _dll_dirs_added or sys.platform != "win32":
        return
    _dll_dirs_added = True
    try:
        import nvidia  # namespace package from nvidia-cublas-cu12 / nvidia-cudnn-cu12
    except ImportError:
        return
    for base in list(getattr(nvidia, "__path__", [])):
        for sub in ("cublas", "cudnn", "cuda_runtime", "cuda_nvrtc"):
            bin_dir = Path(base) / sub / "bin"
            if bin_dir.is_dir():
                os.add_dll_directory(str(bin_dir))
                os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


def build_hotwords(glossary: list[str], limit_chars: int = 400) -> str | None:
    """Names Whisper should prefer. Applied to every 30-second window."""
    names, total = [], 0
    for name in dict.fromkeys(n.strip() for n in glossary if n and n.strip()):
        if total + len(name) + 2 > limit_chars:
            break
        names.append(name)
        total += len(name) + 2
    return ", ".join(names) if names else None


class Transcriber:
    def __init__(self, config: Config):
        self.config = config
        self._models: dict[str, object] = {}
        self._lock = threading.Lock()

    def model(self, name: str):
        with self._lock:
            if name not in self._models:
                add_cuda_dll_dirs()
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                from faster_whisper import WhisperModel

                from .onboarding import resolve_device
                device, compute_type = resolve_device(self.config)
                log.info("loading whisper model %s on %s (%s)", name, device, compute_type)
                self._models[name] = WhisperModel(
                    name, device=device, compute_type=compute_type,
                    download_root=str(self.config.models_dir / "whisper"),
                )
            return self._models[name]

    def unload(self) -> None:
        with self._lock:
            self._models.clear()

    def transcribe_audio(self, audio: np.ndarray, *, track_id: str, offset: float, source: str = "browser",
                         model_name: str | None = None, hotwords: str | None = None,
                         batched: bool | None = None) -> list[Segment]:
        """Transcribe one recording. Times in the result are session-relative."""
        if audio.size < SAMPLE_RATE // 2:
            return []
        from faster_whisper import BatchedInferencePipeline

        w = self.config.get("whisper")
        model = self.model(model_name or w["model"])
        kwargs = dict(
            beam_size=int(w.get("beam_size", 5)),
            vad_filter=True,
            word_timestamps=True,
            condition_on_previous_text=False,
            hotwords=hotwords,
            **whisper_options(w),
        )
        if batched is None:
            batched = bool(w.get("batched", False))
        out = []
        # One turn on the GPU per call, shared with art renders through Georgios' launcher. The
        # segments are a lazy generator (the GPU works while they are read), so the turn covers that.
        with gpu_turn("scribbler"):
            if batched:
                segments, _ = BatchedInferencePipeline(model).transcribe(
                    audio, batch_size=int(w.get("batch_size", 8)), **kwargs)
            else:
                segments, _ = model.transcribe(audio, vad_parameters={"min_silence_duration_ms": 500}, **kwargs)
            for s in segments:
                words = [
                    Word(track_id=track_id, start=offset + x.start, end=offset + x.end, text=x.word,
                         prob=x.probability, rms=rms(audio, x.start - 0.05, x.end + 0.05), source=source)
                    for x in (s.words or [])
                ]
                out.append(Segment(track_id=track_id, start=offset + s.start, end=offset + s.end, text=s.text.strip(),
                                   avg_logprob=s.avg_logprob, no_speech_prob=s.no_speech_prob, words=words,
                                   source=source))
        return out


def transcribe_session(store: SessionStore, session_id: str, progressive, *,
                       progress: Callable[[float, str], None] | None = None) -> dict:
    """Finish the progressive transcription, then assemble the speaker-attributed transcript.

    Most of the audio was transcribed (and deleted) during the session; ``finalize`` handles the
    rest. A session recorded with progressive transcription off gets fully transcribed here.
    """
    session = store.get(session_id)
    if not store.segments(session_id):
        raise RuntimeError("This session has no recorded audio.")
    participants = {k: v.model_dump() for k, v in session.participants.items()}
    progressive.finalize(session_id, progress=(lambda p, m: progress(0.9 * p, m)) if progress else None)
    segments: list[Segment] = progressive.load_segments(session_id)

    kept = clean(segments)
    words = [w for s in kept for w in s.words]
    deduped = dedup_words(words)
    turns = build_turns(deduped)
    transcript = {
        "session_id": session_id,
        "participants": participants,
        "stats": {"segments": len(segments), "kept_segments": len(kept), "words": len(words),
                  "words_after_dedup": len(deduped), "turns": len(turns),
                  "duration_s": round(max((t.end for t in turns), default=0), 1)},
        "turns": [t.to_dict() for t in turns],
    }
    store.write_json(session_id, "transcript.json", transcript)
    store.write_text(session_id, "transcript.md", render_markdown(turns, participants))
    store.write_text(session_id, "transcript.txt", render_plain(turns, participants))
    if progress:
        progress(1.0, "Transcript ready")
    return transcript
