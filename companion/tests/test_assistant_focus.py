from scribbler import assistant as asst
from scribbler.sessions import Session


def _sessions():
    return [
        Session(id="s1", world_id="w", number=1, title="Dracula Shows Them the Door", date="2026-11-08", status="published"),
        Session(id="s2", world_id="w", number=2, title="The Temple That Ate Its Flock", date="2026-11-22", status="published"),
        Session(id="s3", world_id="w", number=3, title="", status="recording"),
    ]


def _ask(text):
    return [{"role": "user", "content": text}]


def test_last_session_is_the_latest_finished_one_not_the_live_one():
    assert asst.session_focus(_ask("what happened last session?"), _sessions(), "s3").id == "s2"
    assert asst.session_focus(_ask("remind me where we stopped"), _sessions(), "s3").id == "s2"
    assert asst.session_focus(_ask("give me the recap"), _sessions(), "s3").id == "s2"


def test_a_numbered_session_is_found_by_number_or_code():
    assert asst.session_focus(_ask("what happened in session 1?"), _sessions(), "s3").id == "s1"
    assert asst.session_focus(_ask("notes of S002"), _sessions(), "s3").id == "s2"
    assert asst.session_focus(_ask("session 9 notes"), _sessions(), "s3") is None


def test_other_questions_leave_retrieval_alone():
    assert asst.session_focus(_ask("who is Rovald?"), _sessions(), "s3") is None
    assert asst.session_focus(_ask("how far is Zugkatil"), _sessions(), "s3") is None
    assert asst.session_focus(_ask("what happened last session"), [], None) is None


def test_the_notes_block_keeps_the_recap_whole_and_trims_the_gm_notes():
    notes = {"title": "The Temple That Ate Its Flock", "tagline": "A temple ate its flock.", "recap": "R" * 3000,
             "threads": [{"thread": "Wizard Tower lead", "status": "advanced", "notes": "next destination"}],
             "next_session": ["The Wizard Tower is the party's lead."], "gm_notes": "G" * 20000}
    block = asst.session_notes_block(_sessions()[1], notes, budget=6000)
    assert block.startswith('<session_notes session="S002 · 2026-11-22 · The Temple That Ate Its Flock">')
    assert "R" * 3000 in block
    assert "- Wizard Tower lead (advanced): next destination" in block
    assert "Planned for next time:" in block
    assert "[...]" in block and len(block) < 6400
    assert block.endswith("</session_notes>")
