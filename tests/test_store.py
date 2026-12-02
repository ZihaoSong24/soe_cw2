import multiprocessing as mp
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from chatstore import ChatStore


def append_worker(root, cid, label, count, barrier):
    store = ChatStore(root)
    barrier.wait(timeout=15)
    for i in range(count):
        store.append(cid, "user", f"{label}:{i}")


def exit_before_commit(root, cid):
    with patch("chatstore.store.os.replace", side_effect=lambda *args: os._exit(23)):
        ChatStore(root).rename(cid, "Should not commit")


def rename_worker(root, cid, ready, finished):
    store = ChatStore(root)
    ready.set()
    store.rename(cid, "New title")
    finished.set()


class ChatStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "store"
        self.store = ChatStore(self.root)

    def test_history_and_search(self):
        one = self.store.create("XML notes")
        two = self.store.create("Python notes")
        self.store.append(one, "user", "XML <A> & café\r\nStraße")
        self.store.rename(two, "Database notes")
        self.store.pin(one)
        page = self.store.list(limit=1)
        self.assertEqual([one], [item.id for item in page])
        next_page = self.store.list(before=(True, page[0].updated, one))
        self.assertEqual([two], [item.id for item in next_page])
        self.assertEqual([two], [item.id for item in self.store.search("database")])
        self.assertEqual([], self.store.search("STRASSE"))
        self.assertEqual([one], [item.id for item in self.store.search("STRASSE", content=True)])
        reopened = ChatStore(self.root)
        self.assertEqual("XML <A> & café\r\nStraße", reopened.get(one).branch()[0].text)
        reopened.pin(one, False)
        self.assertEqual(two, reopened.list()[0].id)
        reopened.delete(two)
        with self.assertRaises(FileNotFoundError):
            reopened.get(two)
        self.assertEqual(1, reopened.delete_all())
        self.assertEqual([], reopened.list())

    def test_branches_and_feedback(self):
        cid = self.store.create()
        original = self.store.append(cid, "user", "Original", attachments=("notes.pdf",))
        reply = self.store.append(cid, "assistant", "First reply", reasoning="Reason",
                                  sources=("source-url",))
        self.store.feedback(cid, reply, "down")
        self.store.feedback(cid, reply, None)
        self.store.feedback(cid, reply, "up")
        edited = self.store.edit(cid, original, "Revised")
        revised_reply = self.store.append(cid, "assistant", "Partial", status="stopped",
                                          expected_active=edited)
        continued = self.store.continue_reply(cid, revised_reply, " remainder")
        retry = self.store.regenerate(cid, revised_reply, "Different")
        self.assertEqual([edited, retry], [m.id for m in self.store.get(cid).branch()])
        self.assertEqual("Partial remainder", self.store.copy_message(cid, continued))
        self.assertEqual(("notes.pdf",), self.store.get(cid).branch()[0].attachments)
        with self.assertRaises(ValueError):
            self.store.append(cid, "user", "Stale", expected_active=original)
        self.store.select(cid, reply)
        first = self.store.get(cid).branch()[-1]
        self.assertEqual(("up", "Reason", ("source-url",)), (first.feedback, first.reasoning, first.sources))

    def test_share_export(self):
        cid = self.store.create("Share sample")
        one = self.store.append(cid, "user", "Hidden prompt")
        two = self.store.append(cid, "assistant", "Chosen reply")
        with self.assertRaises(ValueError):
            self.store.share(cid, messages=[])
        token = self.store.share(cid, messages=[two])
        self.store.edit(cid, one, "Revised prompt")
        self.assertEqual((("assistant", "Chosen reply"),), self.store.get_share(token))
        export = self.store.export_history(Path(self.temp.name) / "history.xml")
        self.assertEqual(cid, ET.parse(export).find("conversation").attrib["id"])
        self.store.revoke_share(token)
        with self.assertRaises(FileNotFoundError):
            self.store.get_share(token)

    def test_validation_and_replace_error(self):
        cid = self.store.create("Initial")
        with self.assertRaises(ValueError):
            self.store.get("../wrong")
        with self.assertRaises(ValueError):
            self.store.append(cid, "user", "invalid\0")
        self.assertEqual((), self.store.get(cid).messages)
        with patch("chatstore.store.os.replace", side_effect=OSError("simulated write failure")):
            with self.assertRaises(OSError):
                self.store.rename(cid, "Failed")
        self.assertEqual("Initial", self.store.get(cid).summary.title)
        self.assertEqual([], list(self.root.glob("conversations/*/.write-*")))

    def test_four_processes_same_document(self):
        cid = self.store.create()
        ctx = mp.get_context("spawn")
        barrier = ctx.Barrier(4)
        processes = [ctx.Process(target=append_worker, args=(self.root, cid, p, 30, barrier))
                     for p in range(4)]
        for process in processes:
            process.start()
        for process in processes:
            process.join(20)
            if process.is_alive():
                process.terminate()
                process.join()
                self.fail("worker timed out")
            self.assertEqual(0, process.exitcode)
        branch = self.store.get(cid).branch()
        self.assertEqual(120, len(branch))
        self.assertEqual({f"{p}:{i}" for p in range(4) for i in range(30)},
                         {message.text for message in branch})

    def test_process_exit_before_publish(self):
        cid = self.store.create("Committed")
        process = mp.get_context("spawn").Process(target=exit_before_commit, args=(self.root, cid))
        process.start()
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join()
            self.fail("worker timed out")
        self.assertEqual(23, process.exitcode)
        self.assertEqual("Committed", self.store.get(cid).summary.title)
        self.store.rename(cid, "Later write")
        self.assertEqual("Later write", self.store.get(cid).summary.title)

    def test_locked_reader_finishes_before_record_replacement(self):
        cid = self.store.create("Old title")
        ctx = mp.get_context("spawn")
        ready = ctx.Event()
        finished = ctx.Event()
        process = ctx.Process(target=rename_worker,
                              args=(self.root, cid, ready, finished))
        with patch("chatstore.store.LOCK_RECORD_READS", True):
            try:
                with self.store._open_record(self.store._path(cid)) as record:
                    process.start()
                    self.assertTrue(ready.wait(10), "writer did not start")
                    self.assertFalse(finished.wait(0.25), "writer replaced an open record")
                    self.assertEqual("Old title", ET.parse(record).getroot().get("title"))
                process.join(10)
                self.assertEqual(0, process.exitcode)
            finally:
                if process.is_alive():
                    process.terminate()
                    process.join()
            self.assertEqual("New title", self.store.get(cid).summary.title)


if __name__ == "__main__":
    unittest.main()
