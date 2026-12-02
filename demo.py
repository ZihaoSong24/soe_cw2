"""Exercise the public API against a fresh temporary store."""
import argparse
import json
import multiprocessing as mp
from pathlib import Path
from tempfile import TemporaryDirectory
import xml.dom.minidom

from chatstore import ChatStore


def worker(root, cid, label, start):
    store = ChatStore(root)
    start.wait(timeout=10)
    store.append(cid, "user", label)


def run_demo(root):
    store = ChatStore(root)
    transcript = []

    def record(title, lines):
        transcript.append({"title": title, "lines": lines})

    identifier = store.create("Database study")
    prompt = store.append(identifier, "user", "What is XML?")
    first = store.append(identifier, "assistant", "XML represents structured text.")
    store.rename(identifier, "XML study notes")
    store.pin(identifier)
    results = store.search("xml")
    assert [item.id for item in results] == [identifier]
    record("Create and find a conversation", [
        ('$ python3 demo.py', "prompt"),
        ('>>> cid = store.create("Database study")', "code"),
        ('>>> store.append(cid, "user", "What is XML?")', "code"),
        ('>>> store.rename(cid, "XML study notes")', "code"),
        ('>>> store.pin(cid)', "code"),
        ('>>> store.search("xml")', "code"),
        (f'1 match: "{results[0].title}"  |  pinned={results[0].pinned}', "result"),
    ])

    retry = store.regenerate(identifier, first, "XML represents data with named tags.")
    active = store.get(identifier).branch()[-1].text
    before = store.get(identifier).branch(first)[-1].text
    assert retry != first and active != before
    record("Keep reply alternatives", [
        ('>>> alt = store.regenerate(cid, old_reply, supplied_text)', "code"),
        ('>>> store.get(cid).branch()[-1].text', "code"),
        (active, "result"),
        ('>>> store.get(cid).branch(old_reply)[-1].text', "code"),
        (before, "result"),
    ])

    reopened = ChatStore(root)
    assert reopened.get(identifier).active == retry
    path = next((root / "conversations").glob("*/*.xml"))
    document = xml.dom.minidom.parse(str(path))
    node = next(m for m in document.getElementsByTagName("message") if m.getAttribute("id") == retry)
    # Show an authentic, readable fragment of the persisted document.
    record("Reopen the persisted XML", [
        ('>>> ChatStore(root).get(cid).active == alt', "code"),
        ('True', "result"),
        (f'{path.relative_to(root)}', "note"),
        (f'<message role="{node.getAttribute("role")}" kind="{node.getAttribute("kind")}">', "xml"),
        ('  ' + node.getElementsByTagName("text")[0].toxml(), "xml"),
        ('</message>', "xml"),
    ])

    ctx = mp.get_context("spawn")
    gate = ctx.Barrier(3)
    labels = ("Writer A committed", "Writer B committed")
    processes = [ctx.Process(target=worker, args=(root, identifier, label, gate)) for label in labels]
    for process in processes:
        process.start()
    gate.wait(timeout=10)
    for process in processes:
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join()
            raise RuntimeError("writer timed out")
        assert process.exitcode == 0
    stored = {m.text for m in reopened.get(identifier).branch()}
    assert set(labels).issubset(stored)
    record("Write from two independent processes", [
        ('Process A and Process B call store.append(cid, ...)', "code"),
        (f'Process A  PID {processes[0].pid}  exit code {processes[0].exitcode}', "result"),
        (f'Process B  PID {processes[1].pid}  exit code {processes[1].exitcode}', "result"),
        ('>>> store.get(cid).branch()', "code"),
        (f'2 / 2 new messages verified in the same XML record.', "result"),
    ])
    assert reopened.copy_message(identifier, prompt) == "What is XML?"
    return transcript


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, help="save the demonstration transcript")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        stages = run_demo(Path(folder) / "store")
    for stage in stages:
        print("\n" + stage["title"])
        for line, _ in stage["lines"]:
            print(line)
    if args.json:
        args.json.write_text(json.dumps(stages, indent=2) + "\n", encoding="utf-8")
