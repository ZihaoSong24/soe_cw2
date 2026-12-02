"""Persona persistence and snapshot semantics."""
from __future__ import annotations

import multiprocessing as mp
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

from chatstore import ChatStore


def persona_worker(root, name, barrier):
    barrier.wait(timeout=15)
    ChatStore(root).create_persona(name)


class PersonaTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "store"
        self.store = ChatStore(self.root)

    def test_crud_and_xml_persistence(self):
        identifier = self.store.create_persona(
            "Ming", avatar="🧑‍🎓", color="#2f7a61", description="Database TA"
        )
        persona = self.store.get_persona(identifier)
        self.assertEqual(("Ming", "#2F7A61", "Database TA"),
                         (persona.name, persona.color, persona.description))
        self.assertEqual([identifier], [p.id for p in self.store.list_personas()])
        updated = self.store.update_persona(identifier, name="Ming Chen", description="Updated")
        self.assertEqual("Ming Chen", updated.name)
        path = next((self.root / "personas").glob("*/*.xml"))
        element = ET.parse(path).getroot()
        self.assertEqual("persona", element.tag)
        self.assertEqual("Updated", element.findtext("description"))
        self.store.delete_persona(identifier)
        self.assertEqual((), self.store.list_personas())

    def test_message_keeps_persona_snapshot(self):
        user = self.store.create_persona("Ming")
        helper = self.store.create_persona("XML Mentor")
        cid = self.store.create("Persona test", user_persona=user, assistant_persona=helper)
        self.store.append(cid, "user", "Question")
        self.store.append(cid, "assistant", "Answer")
        self.store.update_persona(user, name="Renamed")
        branch = self.store.get(cid).branch()
        self.assertEqual("Ming", branch[0].persona.name)
        self.assertEqual("XML Mentor", branch[1].persona.name)
        self.store.delete_persona(user)
        self.assertEqual(user, self.store.get(cid).user_persona)
        self.store.append(cid, "user", "Another question")
        self.assertIsNone(self.store.get(cid).branch()[-1].persona)

    def test_validation(self):
        with self.assertRaises(ValueError):
            self.store.create_persona("")
        with self.assertRaises(ValueError):
            self.store.create_persona("x", color="red")
        with self.assertRaises(ValueError):
            self.store.create_persona("x", avatar="")
        identifier = self.store.create_persona("Normal")
        cid = self.store.create()
        with self.assertRaises(ValueError):
            self.store.assign_persona(cid, "user", "0" * 32)
        with self.assertRaises(ValueError):
            self.store.update_persona(identifier, unexpected=1)
        with self.assertRaises(ValueError):
            self.store.append(cid, "system", "Unsupported role")

    def test_concurrent_persona_creation(self):
        context = mp.get_context("spawn")
        barrier = context.Barrier(4)
        processes = [context.Process(target=persona_worker,
                                     args=(str(self.root), f"Person {i}", barrier))
                     for i in range(4)]
        for process in processes:
            process.start()
        for process in processes:
            process.join(20)
            self.assertFalse(process.is_alive())
            self.assertEqual(0, process.exitcode)
        self.assertEqual(4, len(self.store.list_personas()))


if __name__ == "__main__":
    unittest.main()
