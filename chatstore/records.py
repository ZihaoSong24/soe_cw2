"""Concurrent, crash-safe access to one XML document per record.

A RecordStore owns a directory of sharded XML files and the locks guarding
them. It knows nothing about what a conversation or a persona means; both
repositories below reuse it unchanged.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from pathlib import Path

from .locking import file_lock
from .validation import now, require_id
from .xmlio import atomic_output, parse, serialize, sync_dir


class RecordStore:
    def __init__(self, root, folder, *, lock_reads=lambda: False, sharded=True):
        self.root = Path(root).resolve()
        self.directory = self.root / folder
        self.sharded = sharded
        self.locks = self.root / "locks"
        self.gate = self.locks / "store.lock"
        for entry in (self.directory, self.locks):
            entry.mkdir(parents=True, exist_ok=True)
        sync_dir(self.root)
        sync_dir(self.root.parent)
        # A callable keeps runtime changes to the reader-lock policy visible.
        self._lock_reads = lock_reads

    def path(self, identifier):
        identifier = require_id(identifier)
        if not self.sharded:
            return self.directory / (identifier + ".xml")
        return self.directory / identifier[:2] / (identifier + ".xml")

    @contextmanager
    def gate_lock(self, exclusive=True, blocking=True):
        with file_lock(self.gate, exclusive, blocking):
            yield

    @contextmanager
    def record_lock(self, identifier, *, exclusive=True):
        identifier = require_id(identifier)
        with file_lock(self.gate, False), file_lock(
            self.locks / (identifier[:2] + ".lock"), exclusive
        ):
            yield

    @contextmanager
    def open_record(self, path):
        # Windows readers keep a shared lock until their XML handle closes.
        guard = (self.record_lock(Path(path).stem, exclusive=False)
                 if self._lock_reads() else nullcontext())
        with guard, Path(path).open("rb") as handle:
            yield handle

    @staticmethod
    def read(source):
        return parse(source)

    @staticmethod
    def save(path, root):
        with atomic_output(path) as handle:
            handle.write(serialize(root))

    @contextmanager
    def change(self, identifier, *, touch=True):
        """Mutate one document under an exclusive lock, then publish atomically."""
        path = self.path(identifier)
        with self.record_lock(identifier):
            root = self.read(path)
            yield root
            if touch:
                root.set("updated", now())
            self.save(path, root)

    def insert(self, identifier, root):
        path = self.path(identifier)
        with self.record_lock(identifier):
            if path.exists():
                raise FileExistsError(path)
            if not path.parent.exists():
                path.parent.mkdir()
                sync_dir(self.directory)
            self.save(path, root)
        return path

    def delete(self, identifier):
        path = self.path(identifier)
        with self.record_lock(identifier):
            path.unlink()
            sync_dir(path.parent)

    def iter_paths(self):
        pattern = "*/*.xml" if self.sharded else "*.xml"
        return self.directory.glob(pattern)
