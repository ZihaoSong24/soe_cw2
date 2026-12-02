"""Write-ahead intents for multi-document operations.

A bulk operation publishes a durable intent before it touches any record.
If the process dies midway, the next store start replays the intent, which
only ever deletes files, so replay is naturally idempotent.
"""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4
import xml.etree.ElementTree as ET

from .validation import now, require_id
from .xmlio import atomic_output, serialize, sync_dir


class IntentLog:
    """An atomic, replayable journal of pending bulk operations."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.directory = self.root / "journal"
        self.directory.mkdir(parents=True, exist_ok=True)
        sync_dir(self.root)

    def begin(self, operation, targets):
        """Publish an intent listing every document the operation will remove."""
        if operation != "clear_history":
            raise ValueError(f"unsupported journal operation: {operation}")
        identifier = uuid4().hex
        element = ET.Element("intent", schema="1", id=identifier,
                             operation=operation, created=now())
        for target in targets:
            ET.SubElement(element, "conversation", id=require_id(target))
        with atomic_output(self.path(identifier)) as handle:
            handle.write(serialize(element))
        return identifier

    def path(self, identifier):
        return self.directory / (require_id(identifier) + ".xml")

    def paths(self):
        return sorted(self.directory.glob("*.xml"))

    def discard(self, identifier):
        self.path(identifier).unlink(missing_ok=True)
        sync_dir(self.directory)

    def replay(self, remove):
        """Finish every pending intent; `remove` must tolerate missing files."""
        replayed = 0
        for path in self.paths():
            root = ET.parse(path).getroot()
            operation = root.get("operation")
            if operation != "clear_history":
                raise ValueError(f"unsupported journal operation: {operation}")
            for target in root.findall("conversation"):
                remove(require_id(target.attrib["id"]))
            path.unlink(missing_ok=True)
            sync_dir(self.directory)
            replayed += 1
        return replayed
