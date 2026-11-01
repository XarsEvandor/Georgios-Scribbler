"""The structured shape every backend must return for session notes."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from ..llm import strict_schema

EntityType = Literal["npc", "location", "faction", "item", "quest"]


class Scene(BaseModel):
    title: str
    start: str
    end: str
    location: str
    summary: str
    key_events: list[str]


class Quote(BaseModel):
    speaker: str
    text: str
    timestamp: str
    context: str


class Loot(BaseModel):
    item: str
    recipient: str
    notes: str


class Thread(BaseModel):
    thread: str
    status: Literal["new", "advanced", "resolved", "abandoned"]
    notes: str


class Ruling(BaseModel):
    timestamp: str
    ruling: str


class Relationship(BaseModel):
    target: str
    relation: str


class EntityProposal(BaseModel):
    type: EntityType
    name: str
    aliases: list[str]
    existing_id: str
    summary: str
    facts: list[str]
    status: str
    relationships: list[Relationship]
    gm_only: bool


class SessionNotes(BaseModel):
    title: str
    tagline: str
    recap: str
    gm_notes: str
    scenes: list[Scene]
    quotes: list[Quote]
    loot: list[Loot]
    threads: list[Thread]
    rulings: list[Ruling]
    next_session: list[str]
    entities: list[EntityProposal]


class Synthesis(BaseModel):
    """Final pass when notes were built chunk by chunk."""
    title: str
    tagline: str
    recap: str
    gm_notes: str
    next_session: list[str]


def notes_schema() -> dict:
    return strict_schema(SessionNotes.model_json_schema())


def synthesis_schema() -> dict:
    return strict_schema(Synthesis.model_json_schema())
