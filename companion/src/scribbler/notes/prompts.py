"""Prompts for turning a transcript into campaign notes."""
from __future__ import annotations

import json

NOTES_SYSTEM = """You are the chronicler for a tabletop roleplaying campaign. You turn a raw, speaker-labeled \
session transcript into campaign notes the Game Master will rely on for months. Accuracy and organization \
matter more than flourish.

How to read the transcript:
- Each line is "[hh:mm:ss] Speaker: words". Players appear as "Character (Player)". The GM appears as \
"GM (Name)" and voices every NPC, so decide from context who is speaking in-world.
- Speech recognition makes mistakes, mostly with invented names. When a misspelled name clearly means a known \
entity or a name from the glossary, use the correct spelling.
- Tables mix story with table talk: rules questions, jokes, snacks, scheduling. Keep table talk out of the \
story. Rules decisions the GM made go in `rulings`.

Ground rules:
- Use only what happened in the transcript. Never invent events, names, numbers or motives. If something is \
unclear from the audio, say so in plain words.
- Attribute actions to characters, not players, everywhere except `quotes.speaker`.
- Wrap every mention of an entity in recap, gm_notes, scene summaries, key events, scene locations and facts as \
[[Exact Name]], using the same `name` you give that entity in `entities`. Do not wrap party members' names.
- Write markdown without headings. Use short paragraphs and bullet lists.

Field guide:
- title: 2 to 6 words, evocative, specific to this session.
- tagline: one sentence that sums the session up.
- recap: what the characters experienced, in past tense, for the players to read before next session. \
Leave out anything the characters did not witness or learn (GM secrets, off-screen villain moves). Length \
should follow the session: about 3 paragraphs for a short session, up to 8 for a long one.
- gm_notes: for the GM only. Secrets revealed or hinted, foreshadowing planted, NPC motives on display, player \
theories and plans, promises the party made, things the GM said they would decide later, and concrete prep \
suggestions for next session.
- scenes: chronological. start and end come from transcript timestamps. Summaries of 2 to 5 sentences.
- quotes: up to 10 memorable lines (funny, dramatic, in character), verbatim except for fixing obvious \
recognition errors. speaker is the label as it appears in the transcript.
- loot: every item, coin or reward gained or lost, with who got it.
- threads: plot threads and quests that were opened, advanced, resolved or dropped this session.
- rulings: rules calls the GM made, with the timestamp.
- next_session: where things stand, as short bullets the players can read: location, immediate goal, open \
choices.
- entities: every named NPC, location, faction, notable item and quest that mattered this session.
  - If it matches a known entity (same thing, even under a different spelling or alias), copy its id into \
existing_id and use its canonical name. Otherwise existing_id is "".
  - aliases: other names or descriptions used for it this session ("the innkeeper", "Old Kettle").
  - summary: for a new entity, 1 to 3 sentences that stand on their own. For a known entity, a revised summary \
only if this session changed the picture; otherwise "".
  - facts: what was learned or what changed this session, one standalone sentence each, ending with the \
timestamp like [01:12:40].
  - status: npc: alive, dead, missing or unknown. quest: open, advanced, completed or failed. Others: "".
  - relationships: links to other entities or party members shown this session.
  - gm_only: true when the characters do not know this entity exists or only the GM's narration revealed it."""


SYNTHESIS_SYSTEM = """You are the chronicler for a tabletop roleplaying campaign. You receive notes written \
separately for consecutive parts of one long session. Merge them into one coherent account. Keep every fact, \
remove repetition, keep [[Entity Name]] markers exactly as written, and follow the same rules: the recap is \
player-facing and past tense, gm_notes are for the GM only, write markdown without headings."""


def _block(tag: str, body: str) -> str:
    return f"<{tag}>\n{body.strip()}\n</{tag}>"


def context_blocks(context: dict, session: dict) -> list[str]:
    world = context.get("world") or {}
    blocks = [_block("session", json.dumps({
        "campaign": world.get("title") or session.get("world_title"),
        "game_system": world.get("system", ""),
        "session_number": session.get("number"),
        "date": session.get("date"),
    }, ensure_ascii=False))]
    party = context.get("party") or []
    if party:
        blocks.append(_block("party", "\n".join(
            "- " + ", ".join(f"{k}: {v}" for k, v in member.items() if v) for member in party)))
    entities = context.get("entities") or []
    if entities:
        lines = []
        for e in entities:
            aliases = f" | aliases: {', '.join(e['aliases'])}" if e.get("aliases") else ""
            # Spellings the transcript got wrong before: the same entity, never the right spelling.
            aliases += f" | misheard as: {', '.join(e['heard'])}" if e.get("heard") else ""
            status = f" | status: {e['status']}" if e.get("status") else ""
            summary = (e.get("summary") or "").replace("\n", " ")[:300]
            lines.append(f"- id: {e['id']} | {e.get('type', '')} | {e['name']}{aliases}{status} | {summary}")
        blocks.append(_block("known_entities", "\n".join(lines)))
    if context.get("glossary"):
        blocks.append(_block("glossary", ", ".join(context["glossary"])))
    if context.get("previous_recap"):
        blocks.append(_block("previous_session_recap", context["previous_recap"]))
    if context.get("gm_context"):
        blocks.append(_block("gm_context", context["gm_context"]))
    return blocks


def notes_prompt(context: dict, session: dict, transcript: str, part: tuple[int, int] | None = None) -> str:
    blocks = context_blocks(context, session)
    if part:
        i, n = part
        blocks.append(f"This is part {i} of {n} of the session transcript. Write notes for this part only. "
                      f"Leave next_session empty unless this is the last part.")
    blocks.append(_block("transcript", transcript))
    blocks.append("Write the session notes now.")
    return "\n\n".join(blocks)


def synthesis_prompt(context: dict, session: dict, parts: list[dict]) -> str:
    blocks = context_blocks(context, session)
    slim = [{k: p[k] for k in ("title", "tagline", "recap", "gm_notes", "next_session")} for p in parts]
    blocks.append(_block("part_notes", json.dumps(slim, ensure_ascii=False, indent=1)))
    blocks.append("Merge these into the final title, tagline, recap, gm_notes and next_session.")
    return "\n\n".join(blocks)
