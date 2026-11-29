"""The DM assistant: retrieval, live context, prompt assembly and answer post-processing."""
from __future__ import annotations

import html
import json
import re

from .llm import Message
from .notes.render import to_html
from .rag import Hit
from .transcript import format_ts

DEFAULT_PERSONA = """You are the Dungeon Master's assistant for the {system} campaign "{world}". You help the GM run \
the game: recall what happened, keep NPCs and lore consistent, answer rules questions, and improvise names, \
descriptions, encounters and dialogue on request. Be concise and practical: the GM may be in the middle of a \
session and needs answers they can use right away."""

RULES = """How to work:
- Facts about this campaign must come from the numbered campaign context in the GM's message. Cite them inline \
as [1], [2] matching those numbers. If the context does not cover something about the campaign, say it is not \
in the notes, then offer an idea clearly marked as a suggestion.
- For rules questions, use the context when it contains the rule and cite it; otherwise answer from your own \
knowledge of the game system and say so.
- A <live_session> block, when present, holds what was said at the table in the last few minutes. Use it for \
questions about what just happened.
- When the GM asks you to create an NPC, location, faction, item, quest or handout for the campaign, answer \
normally, then add one fenced block per document, exactly like this:
```foundry-journal
{"type": "npc", "name": "Name", "summary": "One or two sentences.", "body": "Markdown details: appearance, \
personality, wants, secrets, hooks."}
```
  type is one of npc, location, faction, item, quest, handout.
- The GM can shelve documents (move them into storage compendiums) and recover them. When a <foundry_inventory> \
block is present and the GM asks to shelve, archive, put away, recover or bring something back, say in one or two \
sentences what you will move, then add one block per direction:
```scribbler-action
{"action": "shelve", "summary": "Chapter 1 scenes and its NPCs", "targets": [{"type": "Scene", "folder": \
"Saltmarsh/Chapter 1"}, {"type": "Actor", "name": "Bram Thistlewick"}]}
```
  action is shelve or recover. type is Actor, Item, Scene, JournalEntry, RollTable, Macro, Playlist or Cards. Use \
folder (a path joined with /, includes subfolders) for whole folders and name for single documents. Only use names \
and folders that appear in the inventory: shelve picks from "In the world", recover from "On the shelf". If the \
request is ambiguous, ask instead of guessing. Nothing moves until the GM confirms.
- When the GM corrects the records (a name the transcript or the notes got wrong, or a detail that is wrong), say \
in one or two sentences what you will change, then add one block:
```scribbler-action
{"action": "correct", "summary": "Alys is spelled Alice; Drogo is the cook", "names": [{"from": "Alys", "to": \
"Alice"}], "details": [{"before": "Drogo, a fisherman", "after": "Drogo, the cook"}]}
```
  names replaces a wrong spelling wherever it stands as a whole word, in every record: session notes, transcripts, \
journals, actors, tokens and the Nemesis records. Give every wrong spelling you can see in the context as its own \
name (Alys, Alis), each to the right one. details replaces an exact phrase: copy before word for word from the \
campaign context, only the few words that are wrong, and write after as the corrected words. Leave names or \
details out when there are none. If you cannot tell which spelling is right, ask. Nothing changes until the GM \
reviews every change and applies it, and the GM can undo it.
- When a picture comes with the GM's message (a view of the scene the GM is looking at in Foundry, or a stretch of \
the campaign map), use what you see in it, and say when something in it is unclear.
- A <session_notes> block, when present, holds the Scribbler's own notes of the session the GM asked about: the \
recap, the threads, what was planned for next time, the GM notes. Answer from it first; the <campaign_context> \
snippets are extra. Without such a block, say which session you are reading from when you quote notes.
- Answer in the language the GM writes in. Keep names as the campaign notes spell them.
- Use markdown. No headings for short answers."""

MAP_RULE = """
- The campaign map can be measured, and Foundry draws the way on its world map. When the GM asks how far it is \
between places, how long a journey takes, which way to go, what a party needs for the trip, or to show, draw or \
highlight a way on the map, and there is no <map_route> block for exactly that way yet, answer with nothing but \
one block:
```map-route
{"from": "Narkoc", "to": "Zugkatil", "via": ["Tigh"], "land": false}
```
  "via": the towns to pass through, in order; leave it out for the shortest way. "land": true when the GM wants \
no boat. When the GM changes the way ("go through X", "avoid the sea", "then on to Y"), send a new block with the \
whole way: it replaces the way drawn before. Use the place names as the GM wrote them. Foundry measures the way, \
draws it and sends it back in a <map_route> block, with a picture of the way; answer from that, by the game's \
rules (travel pace, food, water)."""


SHEETS_RULE = """
- A <foundry_view> block shows what the GM has open in Foundry: the scene, the tokens on it, and the full sheets of \
the tokens the GM selected or named. The sheets there and in a <foundry_documents> block are campaign facts: use \
them without citation numbers. The GM often means a token by what it is ("the bull fighter", "the priest by the \
door"): pick it from the tokens on the scene, and if two fit, ask which.
- To read a sheet or a journal in full (one that is not in the context, or only as a search snippet), answer with \
nothing but one block, and Foundry sends the documents back in a <foundry_documents> block:
```foundry-read
{"documents": [{"name": "Vinnet Thistlebeard"}, {"uuid": "JournalEntry.abc123"}]}
```
  Give the uuid when the context shows one, else the name as the GM wrote it. At most 4 documents.
- The GM can change sheets through you. When the GM asks to change an actor or a token (ability scores, hit \
points, armour class, speed, resistances, an item, a new feature), say in one sentence what you will change and \
the numbers you picked, then add one block per actor or token:
```scribbler-action
{"action": "edit", "summary": "Grukk Hornsby: STR 18 to 22", "target": "Scene.a1.Token.b2", "changes": [{"path": \
"system.abilities.str.value", "value": 22}], "add_items": [{"name": "Berserk", "type": "feat", "description": \
"Below half hit points, +2 to damage."}], "remove_items": ["Strike"], "item_changes": [{"item": "Peat Spade", \
"path": "name", "value": "Great Spade"}]}
```
  target: the uuid from the context. Use the token's uuid when the GM means that one token, the actor's uuid when \
the GM means the sheet itself and every token made from it. An unlinked token has its own copy of the sheet, so \
changing it leaves the other tokens alone.
  changes: the new value of each path, taken from the sheet's "data" line (system.<path>). Write the whole new \
value, never a difference. When the GM says "more" or "increased" without a number, pick a step that shows at the \
table (an ability score +2 to +4, hit points by about a quarter) and say it.
  add_items: a new item or feature. "compendium": true copies the official item of that name when one exists (a \
Greataxe, Fireball); otherwise give type (feat, weapon, equipment, consumable, loot, spell) and a description. \
remove_items: names of items on the sheet. item_changes: an item on the sheet by name, a path in its data (name, \
system.description.value, or a path the sheet shows), and the new value.
  Leave out what is not needed. Nothing changes until the GM presses Apply, and the GM can undo it."""


def map_rule(here: str = "", drawn: str = "") -> str:
    """The map rule, with what "here" means (the town of the scene the GM has open, when there is
    one) and the way drawn on the map now (the GM may have clicked it there)."""
    here = " ".join(str(here or "").split())[:120]
    drawn = " ".join(str(drawn or "").split())[:300]
    rule = (f'{MAP_RULE}\n  "Here" means {here}, the town of the scene the GM has open.' if here
            else f'{MAP_RULE}\n  The scene the GM has open is not in a town: if the GM says "here", ask which town.')
    if drawn:
        rule += (f'\n  The way drawn on the map now: {drawn}. When the GM means it ("this route", "the way on the '
                 'map"), measure it with those towns in that order: the first is "from", the last "to", the rest "via".')
    return rule


_ROUTE = re.compile(r"```map-route\s*(\{.*?\})\s*```", re.DOTALL)
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_IMAGES = 3
MAX_IMAGE_CHARS = 7_000_000  # base64, about 5 MB


def clean_images(images: list) -> list[dict]:
    """The pictures that may go to the model: known types, base64, at most three, none too big."""
    out = []
    for img in images or []:
        if not isinstance(img, dict):
            continue
        kind, data = str(img.get("media_type") or ""), str(img.get("data") or "")
        if kind in IMAGE_TYPES and data and len(data) <= MAX_IMAGE_CHARS and re.fullmatch(r"[A-Za-z0-9+/=\s]+", data[:200]):
            out.append({"media_type": kind, "data": data})
    return out[:MAX_IMAGES]

_BLOCK = re.compile(r"```foundry-journal\s*(\{.*?\})\s*```", re.DOTALL)
_ACTION = re.compile(r"```scribbler-action\s*(\{.*?\})\s*```", re.DOTALL)
_READ = re.compile(r"```foundry-read\s*(\{.*?\})\s*```", re.DOTALL)
SHELF_TYPES = {"Actor", "Item", "Scene", "JournalEntry", "RollTable", "Macro", "Playlist", "Cards"}
_CITE = re.compile(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]")
# A path on a sheet the assistant may write: the name, or a leaf under system.
_EDIT_PATH = re.compile(r"(name|system(\.[A-Za-z0-9_-]{1,40}){1,8})")
MAX_VIEW_CHARS = 60_000


def build_system(persona: str, world_title: str, system_id: str, map_available: bool = False,
                 map_here: str = "", map_drawn: str = "", sheets: bool = False) -> str:
    base = (persona or "").strip() or DEFAULT_PERSONA
    base = base.replace("{world}", world_title or "this campaign").replace("{system}", system_id or "tabletop")
    return f"{base}\n\n{RULES}{SHEETS_RULE if sheets else ''}{map_rule(map_here, map_drawn) if map_available else ''}"


def edit_value(value):
    """A value the assistant may write on a sheet: a number, text, true/false, nothing, or a short list of those.
    Returns (ok, value)."""
    if value is None or isinstance(value, (bool, int, float)):
        return True, value
    if isinstance(value, str):
        return True, value[:4000]
    if isinstance(value, list) and len(value) <= 50 and all(isinstance(v, (str, int, float)) for v in value):
        return True, [v[:200] if isinstance(v, str) else v for v in value]
    return False, None


def edit_action(data: dict) -> dict | None:
    """The sheet edit the assistant proposed, cleaned: only paths and values Foundry can take."""
    target = data.get("target")
    if isinstance(target, dict):
        target = target.get("uuid") or target.get("name")
    target = str(target or "").strip()[:200]
    if not target:
        return None

    def sets(items, key: str | None, limit: int) -> list[dict]:
        out = []
        for x in (items if isinstance(items, list) else [])[:limit]:
            if not isinstance(x, dict):
                continue
            path = str(x.get("path") or "").strip()
            ok, value = edit_value(x.get("value"))
            if not ok or not _EDIT_PATH.fullmatch(path):
                continue
            row = {"path": path, "value": value}
            if key:
                item = str(x.get(key) or "").strip()[:120]
                if not item:
                    continue
                row = {key: item, **row}
            out.append(row)
        return out

    adds = []
    for x in (data.get("add_items") if isinstance(data.get("add_items"), list) else [])[:10]:
        if isinstance(x, dict) and str(x.get("name") or "").strip():
            add = {"name": str(x["name"]).strip()[:120]}
            if x.get("type"):
                add["type"] = str(x["type"]).strip()[:30]
            if x.get("description"):
                add["description"] = str(x["description"])[:4000]
            if x.get("compendium") is True:
                add["compendium"] = True
            adds.append(add)
    removes = [str(x).strip()[:120] for x in (data.get("remove_items") if isinstance(data.get("remove_items"), list) else [])[:20]
               if str(x).strip()]
    edit = {"action": "edit", "summary": str(data.get("summary") or "")[:200], "target": target,
            "changes": sets(data.get("changes"), None, 30), "add_items": adds, "remove_items": removes,
            "item_changes": sets(data.get("item_changes"), "item", 30)}
    return edit if edit["changes"] or adds or removes or edit["item_changes"] else None


def retrieval_query(messages: list[dict]) -> str:
    users = [m["content"] for m in messages if m["role"] == "user"]
    if not users:
        return ""
    q = users[-1]
    if len(q.split()) < 8 and len(users) > 1:
        q = f"{users[-2]}\n{q}"
    return q


def source_label(hit: Hit, session_numbers: dict[str, int]) -> str:
    label = hit.title
    if hit.kind == "transcript" and hit.meta.get("start") is not None:
        label += f" at {format_ts(hit.meta['start'])}"
    if hit.kind == "pdf" and hit.meta.get("page"):
        label += f", p. {hit.meta['page']}"
    return label


def sources_payload(hits: list[Hit], session_numbers: dict[str, int]) -> list[dict]:
    return [{"n": i, "title": source_label(h, session_numbers), "kind": h.kind, "uuid": h.uuid,
             "session_id": h.session_id} for i, h in enumerate(hits, 1)]


_LAST_SESSION = re.compile(r"\b(last|previous|prior|earlier)\s+(session|game|night|time)\b", re.I)
_SESSION_NUMBER = re.compile(r"\bsession\s*#?\s*(\d{1,3})\b|\bS0*(\d{1,3})\b", re.I)
_NOTES_WORDS = re.compile(r"\b(recap|notes|summary|summari[sz]e|what happened|where (did|do) we (leave|stop)|remind me)\b", re.I)


def session_focus(messages: list[dict], sessions: list, active_id: str | None):
    """The finished session the GM's last message is about: "session 2" or "S002" by number, "last session" or a
    plain "recap", "notes", "what happened" for the latest finished one. None when the question is about
    something else (the search index answers those)."""
    users = [m.get("content", "") for m in messages if m.get("role") == "user"]
    if not users:
        return None
    q = users[-1]
    finished = [x for x in sessions if x.id != active_id and x.status in ("ready", "published")]
    finished.sort(key=lambda x: (x.number, x.started_at))
    m = _SESSION_NUMBER.search(q)
    if m:
        n = int(m.group(1) or m.group(2))
        return next((x for x in finished if x.number == n), None)
    if not finished:
        return None
    if _LAST_SESSION.search(q) or _NOTES_WORDS.search(q):
        return finished[-1]
    return None


def session_notes_block(session, notes: dict, budget: int = 14000) -> str:
    """The Scribbler's notes of one session for the assistant: title, recap, threads, next time, GM notes, within
    a budget of characters (the recap keeps its whole length; the GM notes take what is left)."""
    label = f"S{session.number:03d} · {session.date or ''} · {notes.get('title') or session.title}".strip(" ·")
    parts = [f"<session_notes session=\"{label}\">"]
    if notes.get("tagline"):
        parts.append(str(notes["tagline"]).strip())
    recap = str(notes.get("recap") or "").strip()
    if recap:
        parts.append(f"Recap:\n{recap}")
    threads = [t for t in notes.get("threads") or [] if isinstance(t, dict) and t.get("thread")]
    if threads:
        parts.append("Threads:\n" + "\n".join(f"- {t['thread']} ({t.get('status') or 'open'}): {t.get('notes') or ''}".rstrip(": ") for t in threads))
    nxt = [str(x) for x in notes.get("next_session") or [] if x]
    if nxt:
        parts.append("Planned for next time:\n" + "\n".join(f"- {x}" for x in nxt))
    gm = str(notes.get("gm_notes") or "").strip()
    if gm:
        room = budget - sum(len(p) for p in parts) - 40
        if room > 400:
            parts.append("GM notes:\n" + (gm if len(gm) <= room else gm[:room].rsplit(" ", 1)[0] + " [...]"))
    parts.append("</session_notes>")
    return "\n\n".join(parts)


def context_block(hits: list[Hit], session_numbers: dict[str, int]) -> str:
    if not hits:
        return ""
    parts = ["<campaign_context>"]
    for i, h in enumerate(hits, 1):
        parts.append(f"[{i}] {source_label(h, session_numbers)} ({h.kind})\n{h.text}")
    parts.append("</campaign_context>")
    return "\n\n".join(parts)


def live_block(lines: list[dict]) -> str:
    if not lines:
        return ""
    body = "\n".join(f"[{x['ts']}] {x['speaker']}: {x['text']}" for x in lines)
    return f"<live_session>\n{body}\n</live_session>"


def inventory_block(inventory: str) -> str:
    return f"<foundry_inventory>\n{inventory.strip()}\n</foundry_inventory>" if inventory.strip() else ""


def view_block(view: str) -> str:
    view = (view or "").strip()[:MAX_VIEW_CHARS]
    return f"<foundry_view>\n{view}\n</foundry_view>" if view else ""


def build_messages(messages: list[dict], context: str, live: str, inventory: str = "",
                   images: list[dict] | None = None, view: str = "") -> list[Message]:
    out = [Message(role=m["role"], content=m["content"]) for m in messages[:-1] if m.get("content")]
    last = messages[-1]["content"]
    extra = "\n\n".join(x for x in (context, live, inventory_block(inventory), view_block(view)) if x)
    out.append(Message(role="user", content=f"{extra}\n\nGM: {last}" if extra else last, images=list(images or [])))
    return out


def postprocess(text: str, sources: list[dict]) -> dict:
    proposals = []
    for m in _BLOCK.finditer(text):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        if not data.get("name"):
            continue
        proposals.append({
            "type": str(data.get("type") or "handout").lower(),
            "name": str(data["name"])[:120],
            "summary_html": to_html(str(data.get("summary") or "")),
            "body_html": to_html(str(data.get("body") or "")),
            "status": str(data.get("status") or ""),
        })
    actions = []
    for m in _ACTION.finditer(text):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        if data.get("action") == "correct":
            def pairs(items, a: str, b: str, limit: int) -> list[dict]:
                out = []
                for x in (items or [])[:20] if isinstance(items, list) else []:
                    if isinstance(x, dict):
                        src, dst = str(x.get(a) or "").strip()[:limit], str(x.get(b) or "").strip()[:limit]
                        if src and src != dst:
                            out.append({a: src, b: dst})
                return out
            names = pairs(data.get("names"), "from", "to", 80)
            details = pairs(data.get("details"), "before", "after", 400)
            if names or details:
                actions.append({"action": "correct", "summary": str(data.get("summary") or "")[:200],
                                "names": names, "details": details})
            continue
        if data.get("action") == "edit":
            edit = edit_action(data)
            if edit:
                actions.append(edit)
            continue
        if data.get("action") not in ("shelve", "recover"):
            continue
        targets = []
        for t in data.get("targets") or []:
            if not isinstance(t, dict) or not (t.get("name") or t.get("folder")):
                continue
            target = {k: str(t[k])[:200] for k in ("name", "folder") if t.get(k)}
            if t.get("type") in SHELF_TYPES:
                target["type"] = t["type"]
            targets.append(target)
        if targets:
            actions.append({"action": data["action"], "summary": str(data.get("summary") or "")[:200],
                            "targets": targets})
    # The assistant asks Foundry to measure a route on the campaign map (Georgios' Map Maker).
    requests = []
    for m in _ROUTE.finditer(text):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        src, dst = str(data.get("from") or "").strip()[:120], str(data.get("to") or "").strip()[:120]
        raw = data.get("via") or []
        via = [str(v).strip()[:120] for v in (raw if isinstance(raw, list) else [raw]) if str(v).strip()][:6]
        if src and dst and (src != dst or via):
            req = {"type": "route", "from": src, "to": dst}
            if via:
                req["via"] = via
            if data.get("land") is True:
                req["land"] = True
            requests.append(req)
    # The assistant asks Foundry for whole sheets or journals.
    for m in _READ.finditer(text):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        docs = []
        for d in (data.get("documents") if isinstance(data.get("documents"), list) else [])[:20]:
            if isinstance(d, str):
                d = {"name": d}
            if isinstance(d, dict):
                doc = {k: str(d[k]).strip()[:200] for k in ("uuid", "name") if str(d.get(k) or "").strip()}
                if doc:
                    docs.append(doc)
        if docs:
            requests.append({"type": "read", "documents": docs[:4]})
    body = _READ.sub("", _ROUTE.sub("", _ACTION.sub("", _BLOCK.sub("", text)))).strip()
    rendered = to_html(body)

    def cite(match: re.Match) -> str:
        out = []
        for num in re.split(r"\s*,\s*", match.group(1)):
            n = int(num)
            src = sources[n - 1] if 0 < n <= len(sources) else None
            if src and src.get("uuid"):
                out.append(f"@UUID[{src['uuid']}]{{{n}}}")
            elif src:
                out.append(f'<span class="gs-cite" title="{html.escape(src["title"])}">{n}</span>')
            else:
                out.append(num)
        return "[" + ", ".join(out) + "]"

    return {"html": _CITE.sub(cite, rendered), "proposals": proposals, "actions": actions, "requests": requests[:2]}
