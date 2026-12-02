"""Regression tests for damaged stores and public-API boundary checks."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

from chatstore import ChatStore


class RobustnessTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "store"
        self.store = ChatStore(self.root)

    def rewrite(self, conversation, edit):
        path = self.store._path(conversation)
        root = ET.parse(path).getroot()
        edit(root)
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)

    def test_branch_rejects_dangling_parent(self):
        cid = self.store.create("dangling")
        message = self.store.append(cid, "user", "hello")
        missing = "deadbeef" * 4
        self.rewrite(cid, lambda root: next(
            m for m in root.findall("message") if m.get("id") == message
        ).set("parent", missing))
        with self.assertRaises(ValueError) as caught:
            self.store.get(cid).branch()
        self.assertIn(missing, str(caught.exception))

    def test_branch_rejects_cycle_without_hanging(self):
        cid = self.store.create("cycle")
        first = self.store.append(cid, "user", "one")
        second = self.store.append(cid, "assistant", "two")

        def make_cycle(root):
            by_id = {m.get("id"): m for m in root.findall("message")}
            by_id[first].set("parent", second)
            by_id[second].set("parent", first)
            root.set("active", second)

        self.rewrite(cid, make_cycle)
        with self.assertRaises(ValueError) as caught:
            self.store.get(cid).branch()
        self.assertIn("cycle", str(caught.exception))

    def test_export_destination_must_be_outside_store(self):
        cid = self.store.create("export")
        self.store.append(cid, "user", "data")
        with self.assertRaises(ValueError) as caught:
            self.store.export_history(self.root / "inside.xml")
        self.assertIn("outside", str(caught.exception))
        outside = self.store.export_history(Path(self.temp.name) / "outside.xml")
        self.assertEqual(cid, ET.parse(outside).find("conversation").attrib["id"])

    def test_deleting_conversation_revokes_its_tokens(self):
        cid = self.store.create("private")
        self.store.append(cid, "user", "secret")
        other = self.store.create("other")
        self.store.append(other, "user", "keep")
        token = self.store.share(cid)
        other_token = self.store.share(other)
        self.store.delete(cid)
        with self.assertRaises(FileNotFoundError):
            self.store.get_share(token)
        self.assertEqual((("user", "keep"),), self.store.get_share(other_token))

    def test_clear_history_revokes_all_tokens(self):
        cid = self.store.create("wipe")
        self.store.append(cid, "user", "secret")
        token = self.store.share(cid)
        self.assertGreaterEqual(self.store.delete_all(), 1)
        self.assertEqual([], self.store.list())
        with self.assertRaises(FileNotFoundError):
            self.store.get_share(token)

    def test_append_with_same_prefix_persona_no_deadlock(self):
        # Force the reader-lock policy used on Windows; with the old code an
        # explicit persona sharing the conversation's shard prefix deadlocked:
        # the writer held the shard exclusively, then re-entered it for a read.
        original = self.store._records._lock_reads
        self.store._records._lock_reads = lambda: True
        self.store._persona_records._lock_reads = lambda: True
        try:
            persona_id = self.store.create_persona("Grace")
            conversation_id = persona_id[:2] + "0" * 30
            self.store._records.insert(
                conversation_id,
                self.store._conversations.build(conversation_id, "same shard"),
            )
            message = self.store.append(
                conversation_id, "user", "hello", persona=persona_id
            )
            speaker = next(
                m for m in self.store.get(conversation_id).messages if m.id == message
            ).persona
            self.assertIsNotNone(speaker)
            self.assertEqual(persona_id, speaker.id)
        finally:
            self.store._records._lock_reads = original
            self.store._persona_records._lock_reads = original

    def test_page_rejects_malformed_before(self):
        for bad in ("abc", 123, (True, "timestamp"), [True, "t", "id"]):
            with self.subTest(before=bad), self.assertRaises(ValueError):
                self.store.list(before=bad)
        row = self.store.create("pageable")
        updated = self.store.get(row).summary.updated
        equal = (False, updated, row)
        self.assertEqual([], [item.id for item in self.store.list(before=equal)])
        after = (True, updated, row)
        self.assertEqual([row], [item.id for item in self.store.list(before=after)])


if __name__ == "__main__":
    unittest.main()
