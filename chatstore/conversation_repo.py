"""Conversation-specific XML mapping and message version operations."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from uuid import uuid4

from .models import Conversation, Message, PersonaSnapshot, Summary
from .validation import (
    now, require_choice, require_id, require_text, require_title,
)
from .xmlio import text_of, texts_of


class ConversationRepository:
    def __init__(self, records):
        self.records = records

    def path(self, identifier):
        return self.records.path(identifier)

    def open(self, identifier):
        return self.records.open_record(self.path(identifier))

    def change(self, identifier, *, touch=True):
        return self.records.change(identifier, touch=touch)

    def read(self, identifier):
        with self.open(identifier) as handle:
            return self.records.read(handle)

    def build(self, identifier, title, *, user_persona=None, assistant_persona=None):
        timestamp = now()
        attributes = {"id": identifier, "schema": "1", "title": require_title(title),
                      "pinned": "false", "created": timestamp, "updated": timestamp}
        if user_persona is not None:
            attributes["user_persona"] = require_id(user_persona)
        if assistant_persona is not None:
            attributes["assistant_persona"] = require_id(assistant_persona)
        return ET.Element("conversation", attributes)

    @staticmethod
    def summary(root):
        return Summary(root.attrib["id"], root.attrib["title"],
                       root.get("pinned") == "true", root.attrib["updated"])

    @staticmethod
    def speaker_of(element):
        node = element.find("speaker")
        if node is None:
            return None
        return PersonaSnapshot(node.attrib["id"], node.attrib["name"],
                               node.attrib["avatar"], node.attrib["color"])

    @staticmethod
    def parse_message(element):
        return Message(
            element.attrib["id"], element.get("parent"), element.attrib["role"],
            text_of(element, "text"), element.attrib["status"],
            element.attrib["kind"], element.get("feedback"),
            text_of(element, "reasoning", None),
            texts_of(element, "source"), texts_of(element, "attachment"),
            ConversationRepository.speaker_of(element),
        )

    def conversation_of(self, root):
        return Conversation(
            self.summary(root), root.get("active"),
            tuple(self.parse_message(x) for x in root.findall("message")),
            root.get("user_persona"), root.get("assistant_persona"),
        )

    @staticmethod
    def find_message(root, message):
        for element in root.findall("message"):
            if element.get("id") == message:
                return element
        raise KeyError(message)

    @staticmethod
    def add_message(root, *, role, text, parent, kind, status, reasoning,
                    sources, attachments, speaker=None):
        require_choice(role, ("user", "assistant"), "role")
        require_choice(status, ("complete", "stopped"), "status")
        if role == "user" and status != "complete":
            raise ValueError("only assistant messages can be stopped")
        attributes = {"id": uuid4().hex, "role": role, "kind": kind, "status": status,
                      "created": now()}
        if parent is not None:
            attributes["parent"] = parent
        element = ET.SubElement(root, "message", attributes)
        if speaker is not None:
            ET.SubElement(element, "speaker", {"id": speaker.id, "name": speaker.name,
                                               "avatar": speaker.avatar,
                                               "color": speaker.color})
        ET.SubElement(element, "text").text = require_text(text)
        if reasoning is not None:
            ET.SubElement(element, "reasoning").text = require_text(reasoning)
        for tag, values in (("source", sources), ("attachment", attachments)):
            if isinstance(values, str):
                raise ValueError(f"pass a sequence of {tag} strings")
            for value in values:
                ET.SubElement(element, tag).text = require_text(value)
        root.set("active", attributes["id"])
        return attributes["id"]
