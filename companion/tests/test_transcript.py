from scribbler.transcript import (Segment, Word, build_turns, clean, dedup_words, format_ts, render_plain,
                                        speaker_label)


def words_from(track, start, text, rms, step=0.3, source="browser"):
    out = []
    for i, w in enumerate(text.split()):
        out.append(Word(track_id=track, start=start + i * step, end=start + i * step + 0.25, text=" " + w,
                        prob=0.9, rms=rms, source=source))
    return out


def test_bleed_copy_is_dropped_and_own_speech_kept():
    gm = words_from("gm", 0.0, "The Ember Key was stolen three nights ago", rms=0.30)
    # Nikos hears the GM through speakers (quiet, slightly late), then speaks loudly himself.
    nikos = words_from("nikos", 0.15, "The Ember Key was stolen three nights ago", rms=0.04)
    nikos += words_from("nikos", 2.9, "What does the Choir want with it", rms=0.28)
    kept = dedup_words(gm + nikos)
    text_by_track = {}
    for w in kept:
        text_by_track.setdefault(w.track_id, []).append(w.text.strip())
    assert " ".join(text_by_track["gm"]) == "The Ember Key was stolen three nights ago"
    assert " ".join(text_by_track["nikos"]) == "What does the Choir want with it"


def test_misheard_bleed_words_go_with_their_run():
    gm = words_from("gm", 0.0, "I roll insight to see if he lies", rms=0.3)
    leak = words_from("maria", 0.1, "I roll inside to see if he lies", rms=0.05)
    kept = dedup_words(gm + leak)
    assert all(w.track_id == "gm" for w in kept)


def test_simultaneous_equal_loudness_keeps_both():
    a = words_from("a", 0.0, "yes", rms=0.3)
    b = words_from("b", 0.05, "yes", rms=0.28)
    assert len(dedup_words(a + b)) == 2


def test_loopback_copy_always_loses():
    player = words_from("p1", 0.0, "we follow the hooded figure", rms=0.1)
    loop = words_from("loopback", 0.2, "we follow the hooded figure", rms=0.5, source="loopback")
    kept = dedup_words(player + loop)
    assert {w.track_id for w in kept} == {"p1"}


def test_build_turns_interleaves_by_time():
    words = (words_from("gm", 0.0, "Bram lowers his voice", 0.3)
             + words_from("maria", 3.0, "We accept", 0.3)
             + words_from("gm", 6.0, "He slides a pouch across", 0.3))
    turns = build_turns(words)
    assert [t.track_id for t in turns] == ["gm", "maria", "gm"]
    assert turns[0].text == "Bram lowers his voice"


def test_hallucinations_removed():
    good = Segment("gm", 0, 2, "Roll initiative.", -0.2, 0.01, [])
    junk = Segment("gm", 5, 6, "Thank you for watching!", -1.0, 0.6, [])
    loop = Segment("gm", 8, 20, "the the the the the the the the the", -0.5, 0.1, [])
    assert clean([good, junk, loop]) == [good]


def test_labels_and_render():
    parts = {"gm": {"user_name": "Giorgos", "is_gm": True}, "u1": {"user_name": "Maria", "character_name": "Thalia"}}
    assert speaker_label(parts["gm"], "gm") == "GM (Giorgos)"
    assert speaker_label(parts["u1"], "u1") == "Thalia (Maria)"
    assert speaker_label(None, "loopback") == "Voice chat (unattributed)"
    assert format_ts(3725.9) == "01:02:05"
    turns = build_turns(words_from("u1", 61, "Hello there", 0.3))
    assert render_plain(turns, parts) == "[00:01:01] Thalia (Maria): Hello there"
