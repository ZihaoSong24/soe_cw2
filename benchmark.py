"""Run reproducible corpus and contention benchmarks with synthetic XML."""
from __future__ import annotations

import argparse
import csv
import json
import multiprocessing as mp
import os
from pathlib import Path
import platform
import random
import statistics
import string
import tempfile
import time
from uuid import UUID
import xml.etree.ElementTree as ET

from chatstore import ChatStore


def peak_rss_kib():
    if os.name == "nt":
        return None  # resource is Unix-only. The timing tests still run.
    import resource

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(rss / 1024) if platform.system() == "Darwin" else round(rss)


def seed(store, count, message_bytes):
    randomizer = random.Random(206)
    body = "".join(randomizer.choices(string.ascii_letters + " ", k=message_bytes))
    timestamp = "2026-11-23T12:00:00.000000+00:00"
    size = 0
    for index in range(count):
        identifier = UUID(int=randomizer.getrandbits(128)).hex
        message_id = UUID(int=randomizer.getrandbits(128)).hex
        title = "Weekly XML seminar" if index % 32 == 0 else f"Synthetic chat {index}"
        record = ET.Element("conversation", id=identifier, schema="1", title=title,
                            pinned="false", created=timestamp, updated=timestamp, active=message_id)
        message = ET.SubElement(record, "message", id=message_id, role="user", kind="append",
                                status="complete", created=timestamp)
        ET.SubElement(message, "text").text = body
        path = store.records / identifier[:2] / (identifier + ".xml")
        if not path.parent.is_dir():  # Some sandboxed filesystems reject redundant mkdir.
            path.parent.mkdir(exist_ok=True)
        ET.ElementTree(record).write(path, encoding="utf-8", xml_declaration=True)
        size += path.stat().st_size
    return size


def measure(operation, repetitions, expected_count):
    assert len(operation()) == expected_count
    durations = []
    for _ in range(repetitions):
        start = time.perf_counter()
        result = operation()
        durations.append((time.perf_counter() - start) * 1000)
        assert len(result) == expected_count
    return durations


def writer(root, cid, worker, per_worker, barrier):
    store = ChatStore(root)
    barrier.wait(timeout=20)
    for number in range(per_worker):
        store.append(cid, "user", f"Worker {worker} message {number}")


def contention(root, workers, total=120):
    store = ChatStore(root)
    cid = store.create("Contended chat")
    context = mp.get_context("spawn")
    barrier = context.Barrier(workers + 1)
    per_worker = total // workers
    processes = [context.Process(target=writer, args=(root, cid, i, per_worker, barrier))
                 for i in range(workers)]
    for process in processes:
        process.start()
    start = time.perf_counter()
    barrier.wait(timeout=20)
    for process in processes:
        process.join(30)
        if process.is_alive():
            process.terminate()
            process.join()
            raise RuntimeError("worker timed out")
        assert process.exitcode == 0
    elapsed = time.perf_counter() - start
    messages = store.get(cid).branch()
    expected = {f"Worker {i} message {j}" for i in range(workers) for j in range(per_worker)}
    assert len(messages) == total and {m.text for m in messages} == expected
    return round(total / elapsed, 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--counts", type=int, nargs="+", default=[64, 512, 4096])
    parser.add_argument("--message-kib", type=int, default=256)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--out", type=Path, default=Path("results"))
    parser.add_argument("--work-dir", type=Path, default=Path("."))
    args = parser.parse_args()
    if min([*args.counts, args.repeats, args.message_kib]) < 1:
        parser.error("counts, repeats and message size must be positive")
    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    with tempfile.TemporaryDirectory(dir=args.work_dir) as workspace:
        base = Path(workspace)
        for count in args.counts:
            with tempfile.TemporaryDirectory(dir=base) as folder:
                store = ChatStore(Path(folder) / "store")
                size = seed(store, count, args.message_kib * 1024)
                operations = (
                    ("list_20", store.list, min(20, count)),
                    ("title_search", lambda: store.search("XML seminar"), min(20, (count + 31) // 32)),
                    ("content_miss", lambda: store.search("§OMITTED§", content=True), 0),
                )
                for name, operation, expected in operations:
                    samples = measure(operation, args.repeats, expected)
                    row = {"conversations": count, "xml_bytes": size, "operation": name,
                           "median_ms": round(statistics.median(samples), 2),
                           "samples_ms": [round(sample, 2) for sample in samples]}
                    rows.append(row)
                    print(row, flush=True)
        concurrency = []
        for workers in (1, 4):
            samples = [contention(base / "writers", workers) for _ in range(3)]
            concurrency.append({"workers": workers, "messages_per_trial": 120,
                                "median_ops_s": round(statistics.median(samples), 2),
                                "samples_ops_s": samples})
    cpu = platform.processor()
    if Path("/proc/cpuinfo").exists():
        cpu = next((line.split(":", 1)[1].strip() for line in
                    Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name")), cpu)
    output = {"environment": {"system": platform.system(), "release": platform.release(),
                              "python": platform.python_version(), "processor": cpu,
                              "logical_cpus_visible": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(),
                              "parent_peak_rss_kib": peak_rss_kib()},
              "query_runs": rows, "contention_runs": concurrency}
    (args.out / "benchmark.json").write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    with (args.out / "query_runs.csv").open("w", newline="", encoding="utf-8") as target:
        csv_writer = csv.writer(target)
        csv_writer.writerow(("conversations", "xml_bytes", "operation", "trial", "latency_ms"))
        for row in rows:
            for trial, sample in enumerate(row["samples_ms"], 1):
                csv_writer.writerow((row["conversations"], row["xml_bytes"], row["operation"], trial, sample))
    print(concurrency, flush=True)


if __name__ == "__main__":
    main()
