"""XML parsing, serialization and crash-safe file replacement.

Only this module touches ElementTree serialization details, so a change of
storage format never leaks into the domain or service layers.
"""
from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
import xml.etree.ElementTree as ET


def sync_dir(path):
    if os.name == "nt":
        # The standard library cannot open a Windows directory for fsync.
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def atomic_output(path):
    fd, name = tempfile.mkstemp(prefix=".write-", dir=Path(path).parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
        sync_dir(Path(path).parent)
    finally:
        temp.unlink(missing_ok=True)


def parse(source):
    return ET.parse(source).getroot()


def serialize(root):
    # A literal CR would be normalized to LF by an XML parser.
    body = ET.tostring(root, encoding="utf-8").replace(b"\r", b"&#13;")
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + body


def text_of(element, tag, default=""):
    return element.findtext(tag, default)


def texts_of(element, tag):
    return tuple(item.text or "" for item in element.findall(tag))
