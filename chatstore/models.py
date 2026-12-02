"""Immutable domain values shared by the storage subsystems.

This module deliberately knows nothing about XML, locking or file paths. It only
describes what a conversation, a message or a persona *is*.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Summary:
    id: str
    title: str
    pinned: bool
    updated: str


@dataclass(frozen=True)
class Persona:
    """A reusable, text-only character that can speak in a conversation."""

    id: str
    name: str
    avatar: str
    color: str
    description: str
    created: str
    updated: str


@dataclass(frozen=True)
class PersonaSnapshot:
    """The persona identity frozen into a message at the moment it was written."""

    id: str
    name: str
    avatar: str
    color: str


@dataclass(frozen=True)
class Message:
    id: str
    parent: str | None
    role: str
    text: str
    status: str
    kind: str
    feedback: str | None
    reasoning: str | None
    sources: tuple[str, ...]
    attachments: tuple[str, ...]
    persona: PersonaSnapshot | None = None


@dataclass(frozen=True)
class Conversation:
    summary: Summary
    active: str | None
    messages: tuple[Message, ...]
    user_persona: str | None = None
    assistant_persona: str | None = None

    def branch(self, tip=None):
        """Walk the parent chain back to the root, oldest message first.

        A stored chain may be damaged by an external XML edit or a partial
        import. Detect both a dangling parent and a cycle instead of leaking
        a KeyError or looping forever.
        """
        by_id = {message.id: message for message in self.messages}
        current = self.active if tip is None else tip
        lineage = []
        seen = set()
        while current is not None:
            if current in seen:
                raise ValueError("message parent chain contains a cycle")
            message = by_id.get(current)
            if message is None:
                raise ValueError(f"message parent chain references unknown id {current}")
            seen.add(current)
            lineage.append(message)
            current = message.parent
        return tuple(reversed(lineage))
