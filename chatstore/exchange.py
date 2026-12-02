"""Shares embedded in conversations and whole-history XML export.

A share is a snapshot stored *inside* its conversation document. Its token is
the conversation id plus a nonce, so a token resolves to exactly one shard and
one record. Deleting a conversation therefore removes all of its shares in the
same atomic file replacement; no cross-document cleanup is required.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from uuid import uuid4
import xml.etree.ElementTree as ET

from . import validation
from .validation import now
from .xmlio import atomic_output, text_of


class ExchangeService:
    def __init__(self, conversations, gate_records, root):
        self.conversations = conversations
        self.gate_records = gate_records
        self.root = Path(root).resolve()

    @staticmethod
    def find_share(root, token):
        for element in root.findall("share"):
            if element.get("id") == token:
                return element
        raise FileNotFoundError(f"share token {token} not found")

    def share(self, conversation, *, messages=None):
        """Freeze a branch (or a selected subset) as a share in its record."""
        branch = conversation.branch()
        if messages is not None:
            selected = set(messages)
            if not selected or not selected.issubset({item.id for item in branch}):
                raise ValueError("share selection must be on the active branch")
            branch = tuple(item for item in branch if item.id in selected)
        conversation_id = conversation.summary.id
        with self.conversations.change(conversation_id, touch=False) as root:
            existing = {node.get("id") for node in root.findall("share")}
            while True:
                token = conversation_id + uuid4().hex[:16]
                if token not in existing:
                    break
            element = ET.SubElement(root, "share", schema="1", id=token,
                                    title=conversation.summary.title, created=now())
            for message in branch:
                item = ET.SubElement(element, "item", id=message.id,
                                     role=message.role)
                ET.SubElement(item, "text").text = message.text
        return token

    def get_share(self, token):
        token = validation.require_token(token)
        root = self.conversations.read(token[:32])
        element = self.find_share(root, token)
        return tuple((item.attrib["role"], text_of(item, "text"))
                     for item in element.findall("item"))

    def revoke_share(self, token):
        token = validation.require_token(token)
        with self.conversations.change(token[:32], touch=False) as root:
            element = self.find_share(root, token)
            root.remove(element)

    def list_shares(self):
        tokens = []
        for path in self.conversations.records.iter_paths():
            try:
                with self.conversations.records.open_record(path) as handle:
                    root = self.conversations.records.read(handle)
            except FileNotFoundError:
                continue  # A cooperating writer deleted the record meanwhile.
            tokens.extend(node.get("id") for node in root.findall("share"))
        return tuple(sorted(tokens))

    def export_history(self, destination):
        destination = Path(destination).resolve()
        # Writing inside the store could place the export under the scanned
        # conversations/ tree and make a later export include itself.
        if destination.is_relative_to(self.root):
            raise ValueError("export destination must be outside the store directory")
        with self.gate_records.gate_lock(), atomic_output(destination) as output:
            output.write(b'<?xml version="1.0" encoding="utf-8"?>\n<history schema="1">\n')
            for path in self.conversations.records.iter_paths():
                with path.open("rb") as source:
                    source.readline()  # Skip the XML declaration of this record.
                    shutil.copyfileobj(source, output)
                output.write(b"\n")
            output.write(b"</history>\n")
        return destination
