"""Scanning and pagination of conversation summaries."""
from __future__ import annotations

import heapq
import xml.etree.ElementTree as ET

from .xmlio import text_of


def scan(repo, path, term=None, content=False):
    with repo.records.open_record(path) as handle:
        events = ET.iterparse(handle, events=("start", "end"))
        _, root = next(events)
        summary = repo.summary(root)
        if term is None or term in summary.title.casefold():
            return summary
        if content:
            for event, element in events:
                if event == "end" and element.tag == "message":
                    if term in text_of(element, "text").casefold():
                        return summary
                    root.remove(element)  # Keep memory flat on large documents.
    return None


def summaries(repo, term=None, content=False):
    for path in repo.records.iter_paths():
        try:
            summary = scan(repo, path, term, content)
        except FileNotFoundError:
            continue  # A cooperating writer may have deleted the entry.
        if summary is not None:
            yield summary


def page(rows, limit, before):
    if not 1 <= limit <= 1000:
        raise ValueError("limit must be from 1 to 1000")
    if before is not None:
        valid = (isinstance(before, tuple) and len(before) == 3
                 and isinstance(before[0], bool)
                 and isinstance(before[1], str) and isinstance(before[2], str))
        if not valid:
            raise ValueError("before must be a (pinned, updated, id) tuple")

    def key(item):
        return (item.pinned, item.updated, item.id)

    return heapq.nlargest(limit, (row for row in rows
                                  if before is None or key(row) < before), key=key)
