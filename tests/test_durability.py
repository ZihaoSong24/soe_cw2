"""Embedded shares, write-ahead intents, and crash recovery."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import xml.etree.ElementTree as ET

from chatstore import ChatStore


class DurabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "store"
        self.store = ChatStore(self.root)

    def test_share_is_embedded_and_token_encodes_conversation(self):
        cid = self.store.create("Embedded share")
        self.store.append(cid, "user", "A secret")
        token = self.store.share(cid)
        self.assertEqual(cid, token[:32])
        self.assertEqual(48, len(token))
        document = ET.parse(self.store._path(cid)).getroot()
        node = document.find("share")
        self.assertIsNotNone(node)
        self.assertEqual(token, node.get("id"))
        self.assertEqual((("user", "A secret"),), self.store.get_share(token))
        self.assertEqual((token,), self.store.list_shares())

    def test_share_survives_edit_and_revoke_removes_element(self):
        cid = self.store.create("Snapshot")
        prompt = self.store.append(cid, "user", "Original")
        token = self.store.share(cid)
        self.store.edit(cid, prompt, "Revised")
        self.assertEqual((("user", "Original"),), self.store.get_share(token))
        self.store.revoke_share(token)
        self.assertEqual((), self.store.list_shares())
        with self.assertRaises(FileNotFoundError):
            self.store.get_share(token)

    def test_deleting_conversation_removes_its_embedded_shares(self):
        cid = self.store.create("Private")
        self.store.append(cid, "user", "Secret")
        token = self.store.share(cid)
        self.store.delete(cid)
        self.assertEqual((), self.store.list_shares())
        with self.assertRaises(FileNotFoundError):
            self.store.get_share(token)

    def test_clear_history_deletes_every_token(self):
        for name in ("one", "two"):
            cid = self.store.create(name)
            self.store.append(cid, "user", name)
            self.store.share(cid)
        self.assertEqual(2, len(self.store.list_shares()))
        self.assertEqual(2, self.store.delete_all())
        self.assertEqual((), self.store.list_shares())
        self.assertEqual((), tuple(self.store.journal.glob("*.xml")))

    def test_malformed_token_is_rejected(self):
        for bad in ("abc", "0" * 32, "0" * 64):
            with self.subTest(token=bad), self.assertRaises(ValueError):
                self.store.get_share(bad)

    def test_crash_during_clear_is_replayed_on_reopen(self):
        for name in ("alpha", "beta", "gamma"):
            cid = self.store.create(name)
            self.store.append(cid, "user", name)
        # Simulate a process dying after the intent and one deletion.
        with patch("chatstore.store.sync_dir", side_effect=OSError("simulated crash")):
            with self.assertRaises(OSError):
                self.store.delete_all()
        self.assertEqual(1, len(tuple(self.store.journal.glob("*.xml"))))
        self.assertGreater(len(self.store.list()), 0)
        reopened = ChatStore(self.root)
        self.assertEqual([], reopened.list())
        self.assertEqual((), tuple(reopened.journal.glob("*.xml")))
        self.assertEqual(0, reopened.recover())  # Replay is idempotent.

    def test_replay_ignores_already_removed_files(self):
        cid = self.store.create("gone")
        identifier = self.store._journal.begin("clear_history", [cid])
        self.store._remove_record(cid)
        self.assertEqual(1, self.store.recover())
        self.assertEqual((), tuple(self.store.journal.glob("*.xml")))

    def test_journal_rejects_unknown_operation(self):
        with self.assertRaises(ValueError):
            self.store._journal.begin("unsupported_operation", [])


if __name__ == "__main__":
    unittest.main()
