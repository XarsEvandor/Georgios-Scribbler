"""Pure transcript logic: hallucination cleanup, cross-track de-duplication, turn building, rendering.

Everything works on word timestamps. Segment boundaries from Whisper are not
reliable for interleaving speakers: VAD glues speech chunks together, so one
segment can span half a minute of someone else talking.

Kept free of model code so it can be unit tested without a GPU.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher

# Phrases Whisper invents over silence or music.
HALLUCINATIONS = {
    "thank you for watching",
    "thanks for watching",
    "please subscribe",
    "subtitles by the amaraorg community",
    "subtitles by",
    "transcribed by",
    "you",
    "thank you",
    "bye",
    "music",
}


@dataclass
class Word:
    track_id: str
    start: float
    end: float
    text: str
    prob: float = 1.0
    rms: float = 0.0
    source: str = "browser"


@dataclass
class Segment:
    """One Whisper segment with its words, before cleanup."""
    track_id: str
    start: float
    end: float
    text: str
    avg_logprob: float
    no_speech_prob: float
    words: list[Word]
    source: str = "browser"


@dataclass
class Turn:
    track_id: str
    start: float
    end: float
    text: str
    confidence: float = 1.0
    source: str = "browser"

    def to_dict(self) -> dict:
        return asdict(self)


_PUNCT = re.compile(r"[^\w\s']+", re.UNICODE)


def normalize(text: str) -> str:
    return " ".join(_PUNCT.sub(" ", text.lower()).split())


def is_hallucination(seg: Segment) -> bool:
    norm = normalize(seg.text)
    if not norm:
        return True
    if norm in HALLUCINATIONS and (seg.no_speech_prob > 0.3 or seg.avg_logprob < -0.7):
        return True
    if seg.no_speech_prob > 0.75 and seg.avg_logprob < -0.8:
        return True
    words = norm.split()
    # Repetition loops: "the the the the ..." or one phrase repeated many times.
    if len(words) >= 8 and len(set(words)) / len(words) < 0.2:
        return True
    return False


def clean(segments: list[Segment]) -> list[Segment]:
    return [s for s in segments if not is_hallucination(s)]


def similarity_text(a: str, b: str) -> float:
    """Word-sequence similarity of two utterances, 0..1."""
    wa, wb = normalize(a).split(), normalize(b).split()
    if not wa or not wb:
        return 0.0
    return SequenceMatcher(None, wa, wb).ratio()


def word_similarity(a: str, b: str) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def dedup_words(words: list[Word], *, tolerance: float = 0.6, min_similarity: float = 0.75,
                genuine_ratio: float = 0.6, run_gap: float = 0.6, run_drop: float = 0.5,
                run_partial: float = 0.25) -> list[Word]:
    """Drop words that are a leaked copy of someone else's speech.

    A player without headphones leaks other voices into their mic, and the
    Discord-app loopback track hears everyone. For each word we look for the
    same word on another track at nearly the same moment. The quieter copy is
    flagged (the loopback copy always loses). Two copies of similar loudness
    count as two people saying the same thing, and both stay.

    Flags are then judged per run of speech: a run that is mostly flagged is
    bleed and loses its flagged words plus any word about as quiet as them
    (Whisper mishears bleed, so some copies never match); words clearly louder
    than the bleed are the player's own voice and stay. A run with a few
    flags loses only those; a run with a stray flag keeps everything.
    """
    if not words:
        return []
    by_track: dict[str, list[int]] = {}
    for i in sorted(range(len(words)), key=lambda k: words[k].start):
        by_track.setdefault(words[i].track_id, []).append(i)
    starts = {t: [words[i].start for i in idxs] for t, idxs in by_track.items()}

    used: set[int] = set()
    flagged: set[int] = set()
    for i in sorted(range(len(words)), key=lambda k: words[k].start):
        if i in used:
            continue
        w = words[i]
        best: tuple[float, int] | None = None
        for track, idxs in by_track.items():
            if track == w.track_id:
                continue
            lo = bisect.bisect_left(starts[track], w.start - tolerance)
            hi = bisect.bisect_right(starts[track], w.start + tolerance)
            for j in idxs[lo:hi]:
                if j in used or word_similarity(w.text, words[j].text) < min_similarity:
                    continue
                d = abs(words[j].start - w.start)
                if best is None or d < best[0]:
                    best = (d, j)
        if best is None:
            continue
        j = best[1]
        other = words[j]
        used.update((i, j))
        if w.source == "loopback" and other.source != "loopback":
            flagged.add(i)
            continue
        if other.source == "loopback" and w.source != "loopback":
            flagged.add(j)
            continue
        quiet, loud = (i, j) if w.rms < other.rms else (j, i)
        if words[loud].rms > 0 and words[quiet].rms / words[loud].rms > genuine_ratio:
            continue  # similar loudness: two people really said it
        flagged.add(quiet)

    drop: set[int] = set()
    for idxs in by_track.values():
        run: list[int] = []
        for k, i in enumerate(idxs + [None]):
            if i is not None and run and words[i].start - words[run[-1]].end <= run_gap:
                run.append(i)
                continue
            if run:
                frac = sum(1 for r in run if r in flagged) / len(run)
                if frac >= run_drop:
                    bleed_rms = sorted(words[r].rms for r in run if r in flagged)
                    ceiling = 2.0 * bleed_rms[len(bleed_rms) // 2]
                    drop.update(r for r in run if r in flagged or words[r].rms <= ceiling)
                elif frac >= run_partial:
                    drop.update(r for r in run if r in flagged)
            run = [i] if i is not None else []
    return [w for k, w in enumerate(words) if k not in drop]


def build_turns(words: list[Word], *, turn_gap: float = 2.0, max_chars: int = 1500) -> list[Turn]:
    """Group surviving words into speaker turns in time order."""
    turns: list[Turn] = []
    for w in sorted(words, key=lambda x: x.start):
        text = w.text.strip()
        if not text:
            continue
        last = turns[-1] if turns else None
        if (last and last.track_id == w.track_id and w.start - last.end <= turn_gap
                and len(last.text) + len(text) < max_chars):
            joiner = "" if text[0] in ",.!?;:'" else " "
            last.text = f"{last.text}{joiner}{text}"
            n = len(last.text.split())
            last.confidence = (last.confidence * (n - 1) + w.prob) / n
            last.end = max(last.end, w.end)
        else:
            turns.append(Turn(track_id=w.track_id, start=w.start, end=w.end, text=text, confidence=w.prob,
                              source=w.source))
    return turns


def format_ts(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def speaker_label(participant: dict | None, track_id: str) -> str:
    if not participant:
        return "Unknown speaker" if track_id != "loopback" else "Voice chat (unattributed)"
    if participant.get("source") == "loopback":
        return "Voice chat (unattributed)"
    name = participant.get("user_name") or track_id
    if participant.get("is_gm"):
        return f"GM ({name})"
    character = participant.get("character_name")
    return f"{character} ({name})" if character else name


def render_plain(turns: list[Turn], participants: dict[str, dict]) -> str:
    """One line per turn: what the LLM reads."""
    return "\n".join(
        f"[{format_ts(t.start)}] {speaker_label(participants.get(t.track_id), t.track_id)}: {t.text}" for t in turns
    )


def render_markdown(turns: list[Turn], participants: dict[str, dict]) -> str:
    lines = []
    for t in turns:
        label = speaker_label(participants.get(t.track_id), t.track_id)
        lines.append(f"`{format_ts(t.start)}` **{label}:** {t.text}\n")
    return "\n".join(lines)
