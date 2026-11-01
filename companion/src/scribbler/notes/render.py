"""Notes to Foundry journal pages (HTML).

Entity mentions stay as [[Name]] markers. The Foundry module turns them into
@UUID links when it writes the journal, because only Foundry knows the UUIDs.
"""
from __future__ import annotations

import html
import re

import markdown as md

from ..transcript import format_ts, speaker_label
from .schema import SessionNotes

_TS = re.compile(r"\[(\d{1,2}:\d{2}:\d{2})\]")
_MD = md.Markdown(extensions=["extra", "sane_lists"], output_format="html")


_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


def separate_lists(text: str) -> str:
    """Markdown needs a blank line before a list; models often skip it."""
    out: list[str] = []
    for line in text.split("\n"):
        if _LIST_ITEM.match(line) and out and out[-1].strip() and not _LIST_ITEM.match(out[-1]):
            out.append("")
        out.append(line)
    return "\n".join(out)


def to_html(text: str) -> str:
    """Markdown to HTML with raw HTML neutralized (model output is untrusted)."""
    if not text:
        return ""
    safe = separate_lists(text).replace("<", "&lt;")
    _MD.reset()
    out = _MD.convert(safe)
    return _TS.sub(r'<span class="gs-ts">\1</span>', out)


def esc(text: str) -> str:
    return html.escape(text or "", quote=False)


def journal_name(number: int, date: str, title: str) -> str:
    return f"S{number:03d} · {date} · {title}".strip(" ·")


def _list(items: list[str]) -> str:
    return "".join(f"<li>{to_html(i).removeprefix('<p>').removesuffix('</p>')}</li>" for i in items)


def render_recap(n: SessionNotes) -> str:
    parts = [f'<p class="gs-tagline"><em>{esc(n.tagline)}</em></p>', to_html(n.recap)]
    if n.loot:
        rows = "".join(f"<li><strong>{esc(x.item)}</strong>{(' to ' + esc(x.recipient)) if x.recipient else ''}"
                       f"{(': ' + esc(x.notes)) if x.notes else ''}</li>" for x in n.loot)
        parts.append(f"<h2>Loot</h2><ul>{rows}</ul>")
    if n.next_session:
        parts.append(f"<h2>Where we left off</h2><ul>{_list(n.next_session)}</ul>")
    return "\n".join(parts)


def render_scenes(n: SessionNotes) -> str:
    out = []
    for s in n.scenes:
        where = f" · {esc(s.location)}" if s.location else ""
        out.append(f'<h2>{esc(s.title)}</h2><p class="gs-meta"><span class="gs-ts">{esc(s.start)}</span> to '
                   f'<span class="gs-ts">{esc(s.end)}</span>{where}</p>')
        out.append(to_html(s.summary))
        if s.key_events:
            out.append(f"<ul>{_list(s.key_events)}</ul>")
    return "\n".join(out) or "<p>No scenes recorded.</p>"


def render_gm_notes(n: SessionNotes) -> str:
    out = [to_html(n.gm_notes)]
    if n.threads:
        rows = "".join(f"<tr><td>{to_html(t.thread).removeprefix('<p>').removesuffix('</p>')}</td>"
                       f"<td>{esc(t.status)}</td><td>{to_html(t.notes).removeprefix('<p>').removesuffix('</p>')}</td></tr>"
                       for t in n.threads)
        out.append(f"<h2>Threads</h2><table><thead><tr><th>Thread</th><th>Status</th><th>Notes</th></tr></thead>"
                   f"<tbody>{rows}</tbody></table>")
    if n.rulings:
        out.append("<h2>Rulings</h2><ul>" + "".join(
            f'<li><span class="gs-ts">{esc(r.timestamp)}</span> {esc(r.ruling)}</li>' for r in n.rulings) + "</ul>")
    return "\n".join(out)


def render_quotes(n: SessionNotes) -> str:
    if not n.quotes:
        return "<p>No quotes this time.</p>"
    return "\n".join(
        f'<blockquote><p>{esc(q.text)}</p><p class="gs-meta">{esc(q.speaker)} · '
        f'<span class="gs-ts">{esc(q.timestamp)}</span>{(" · " + esc(q.context)) if q.context else ""}</p></blockquote>'
        for q in n.quotes)


def render_transcript(transcript: dict) -> str:
    participants = transcript.get("participants") or {}
    rows = []
    for t in transcript.get("turns") or []:
        label = speaker_label(participants.get(t["track_id"]), t["track_id"])
        rows.append(f'<p><span class="gs-ts">{format_ts(t["start"])}</span> <strong>{esc(label)}:</strong> '
                    f'{esc(t["text"])}</p>')
    return "\n".join(rows) or "<p>Empty transcript.</p>"


def render_journal(session: dict, notes: SessionNotes, transcript: dict) -> dict:
    proposals = []
    for i, e in enumerate(notes.entities, 1):
        proposals.append({
            **e.model_dump(),
            "id": f"p{i}",
            "review": "pending",  # review state; "status" is the entity's own (alive, open, ...)
            "facts_html": f"<ul>{_list(e.facts)}</ul>" if e.facts else "",
            "summary_html": to_html(e.summary),
        })
    return {
        "session": {k: session.get(k) for k in ("id", "number", "date", "world_id", "world_title")},
        "title": notes.title,
        "tagline": notes.tagline,
        "journal_name": journal_name(session.get("number") or 0, session.get("date") or "", notes.title),
        "pages": [
            {"key": "recap", "name": "Recap", "visibility": "players", "html": render_recap(notes)},
            {"key": "scenes", "name": "Scenes & Timeline", "visibility": "gm", "html": render_scenes(notes)},
            {"key": "gm_notes", "name": "GM Notes", "visibility": "gm", "html": render_gm_notes(notes)},
            {"key": "quotes", "name": "Quotes", "visibility": "players", "html": render_quotes(notes)},
            {"key": "transcript", "name": "Transcript", "visibility": "gm", "html": render_transcript(transcript)},
        ],
        "threads": [t.model_dump() for t in notes.threads],
        "proposals": proposals,
    }
