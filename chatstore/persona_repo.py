"""Persona library: one text-only XML document per character."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from uuid import uuid4

from .models import Persona, PersonaSnapshot
from .validation import (
    now, require_avatar, require_color, require_description, require_id, require_name,
)
from .xmlio import text_of


class PersonaRepository:
    FIELDS = ("name", "avatar", "color", "description")

    def __init__(self, records):
        self.records = records

    @staticmethod
    def build(identifier, name, avatar, color, description, created, updated=None):
        attributes = {"id": identifier, "name": name, "avatar": avatar,
                      "color": color, "created": created,
                      "updated": updated or created}
        root = ET.Element("persona", attributes)
        ET.SubElement(root, "description").text = description
        return root

    @staticmethod
    def parse(element):
        return Persona(
            element.attrib["id"], element.attrib["name"], element.attrib["avatar"],
            element.attrib["color"], text_of(element, "description"),
            element.attrib["created"], element.attrib["updated"],
        )

    def create(self, name, avatar, color, description):
        identifier = uuid4().hex
        root = self.build(
            identifier, require_name(name), require_avatar(avatar),
            require_color(color), require_description(description), now(),
        )
        self.records.insert(identifier, root)
        return self.parse(root)

    def get(self, identifier):
        with self.records.open_record(self.records.path(identifier)) as handle:
            return self.parse(self.records.read(handle))

    def list(self):
        for path in self.records.iter_paths():
            try:
                with self.records.open_record(path) as handle:
                    yield self.parse(self.records.read(handle))
            except FileNotFoundError:
                continue  # A cooperating writer may have deleted the entry.

    def update(self, identifier, changes):
        unknown = set(changes) - set(self.FIELDS)
        if unknown:
            raise ValueError(f"unknown persona field: {sorted(unknown)[0]}")
        checked = {}
        if "name" in changes:
            checked["name"] = require_name(changes["name"])
        if "avatar" in changes:
            checked["avatar"] = require_avatar(changes["avatar"])
        if "color" in changes:
            checked["color"] = require_color(changes["color"])
        if "description" in changes:
            checked["description"] = require_description(changes["description"])
        with self.records.change(identifier) as root:
            for field, value in checked.items():
                if field == "description":
                    root.find("description").text = value
                else:
                    root.set(field, value)
        return self.get(identifier)

    def delete(self, identifier):
        self.records.delete(identifier)

    def snapshot(self, identifier):
        persona = self.get(require_id(identifier))
        return PersonaSnapshot(persona.id, persona.name, persona.avatar, persona.color)

    def snapshot_unlocked(self, identifier):
        """Read a speaker snapshot without taking a shard read lock.

        Records are published by atomic replacement, so any open handle reads
        one complete document. This variant exists for callers that already
        hold the exclusive lock on the *same* shard: re-entering it for a
        shared read deadlocks on Windows (LockFileEx on a second handle) and
        on POSIX with a second flock descriptor. The identifier is still
        validated, and a missing persona still raises FileNotFoundError so
        callers can fall back to the current role binding.
        """
        path = self.records.path(require_id(identifier))
        with path.open("rb") as handle:
            persona = self.parse(self.records.read(handle))
        return PersonaSnapshot(persona.id, persona.name, persona.avatar, persona.color)
