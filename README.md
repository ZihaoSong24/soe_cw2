# SOE206TC CW2 — ChatStore: XML persistence library + real DeepSeek extension

This repository has two parts, matching the two-part demo video:

1. **Core library (coursework)** — a standard-library-only Python package that
   persists conversations as XML, supports concurrent processes and large
   histories, and recovers from crashes. Chat input and replies are supplied by
   the caller; the library never calls a large model or external API.
2. **Real browser extension (the product)** — a downloadable Manifest V3
   extension that runs on the actual `chat.deepseek.com` website and exports
   real conversations to XML. Anyone can install it for free from the GitHub
   Pages download page in `docs/`.

---

## Part 1 — Run the core library

Python 3.10 or newer is required; there are no third-party dependencies. From
the directory containing `demo.py`:

```bash
python3 demo.py
python3 -m unittest discover -s tests -v
python3 benchmark.py --counts 16 64 128 --message-kib 32 --out small_results
```

On Windows replace `python3` with `python` in PowerShell. The benchmark writes
results to `small_results/`; the original Linux measurements used in the report
are in `results/`. `data/example.xml` is a sample record you can inspect directly.

### Understand one write

```python
from chatstore import ChatStore

store = ChatStore("my_xml_store")
cid = store.create("My database course")
prompt = store.append(cid, "user", "What is XML?")
store.append(cid, "assistant", "A markup language.", expected_active=prompt)
print(store.get(cid).branch())
```

Start reading at `ChatStore.append` in `chatstore/store.py`. A shard lock is
acquired, the conversation XML is read, the new message is attached to the
current branch tip, and the complete document is written to a temporary file
in the same directory. The file is fsynced before `os.replace` publishes it.
The multiprocess test appends 120 messages to one document without losing any.

### Storage layout

```
<root>/
  conversations/<first two id chars>/<id>.xml   one document per conversation
  personas/<first two id chars>/<id>.xml        one document per persona
  journal/<intent id>.xml                       pending bulk-operation intents
  locks/store.lock, locks/<shard>.lock          OS-level shared/exclusive locks
```

A conversation XML contains messages and embedded shares. A share token is the
32-hex conversation id followed by a 16-hex nonce, so `get_share(token)` resolves
the owning document in O(1) without a separate index. Deleting a conversation
therefore removes all of its shares in the same atomic file removal; no
cross-document cleanup is needed. `SHARE_DESIGN.md` is the full English design
note for this scheme (data model, XSD, API, algorithms, locking, crash analysis,
ACID, complexity, UML class/sequence diagrams and tests); `DESIGN.md` is the
shorter companion note on the write-ahead journal.

### Concurrency, crash safety and recovery

- Two-level OS file locks: a global gate lock plus one lock per ID prefix.
  Ordinary writes take the gate in shared mode and the shard in exclusive mode;
  `delete_all` takes the gate exclusively to exclude all other writers.
- Atomic publication: write a temporary file, fsync it, `os.replace` it, then
  fsync the directory. A reader sees either the old complete file or the new
  complete file, never a partial write.
- Readers are unlocked on POSIX because atomic replacement keeps a consistent
  snapshot. On Windows, readers hold a shared lock because an open file cannot
  be replaced; Windows does not fsync directories, so sudden power loss is not
  covered there.
- Bulk clearing is journaled: `delete_all` first writes an intent listing every
  target, then removes the files, then discards the intent. If the process dies
  in between, the next `ChatStore` construction replays the intent. Replay is
  idempotent because removal tolerates missing files. Call `store.recover()` to
  replay explicitly.
- Integrity: `branch()` rejects dangling parents and cycles with `ValueError`;
  tokens and IDs are validated before use; export refuses destinations inside
  the store to avoid a self-including export.

`chatstore/` is split by responsibility: `models`, `validation`, `xmlio`,
`records`, `conversation_repo`, `persona_repo`, `query`, `exchange`, `journal`,
and `store` (the facade). The public API remains backward compatible.

### Reproduce the experiments

```bash
python3 benchmark.py --counts 16 64 128 --message-kib 32 --out small_results
python3 benchmark.py --out reproduced_results
```

The second command generates roughly 16, 128, and 1,026 MiB of XML and needs
about 1.1 GiB of free disk space. Synthetic data is created automatically and
removed on exit. The XSD can be checked with lxml or any XSD 1.0 validator
against the generated XML files and `data/conversation.xsd`.

---

## Part 2 — The real DeepSeek browser extension

`extension/` is a self-contained Manifest V3 browser extension that runs on
`chat.deepseek.com` and exports the real conversation you are viewing to XML.
`chatstore-deepseek-extension.zip` is the ready-to-download package, and the
`docs/` folder contains the GitHub Pages download page.

**It needs no API key, makes no network calls, and never reads DeepSeek cookies
or `user.json`.** No Google sign-in is required.

### Install (Chrome, Edge, Brave or Opera)

1. Download `chatstore-deepseek-extension.zip` from the GitHub Pages site and unzip it.
2. Open `chrome://extensions` (or `edge://extensions`).
3. Enable **Developer mode** (top-right toggle).
4. Click **Load unpacked** and select the extracted `chatstore-deepseek-extension` folder.
5. Open `chat.deepseek.com`. Click the extension icon to open the side panel,
   or use the floating **XML** button injected into the page.

If a **"Private key file"** field appears, you clicked "Pack extension" by
mistake — close it and use "Load unpacked". No key is ever needed.

### Use

- **Fetch conversation** reads the current chat. It observes the page's own
  chat API responses (read-only fetch/XHR hook) and falls back to DOM scraping
  and page text, so it keeps working as DeepSeek's markup changes.
- **Export XML** downloads the current conversation in the same structured XML
  format as the coursework library.
- **Save to archive** stores the conversation in browser IndexedDB. The
  **Archive** tab lists saved chats, supports full-text search, and can export
  the whole archive as one XML file.
- **Persona** and **Local note** fields let you label each saved conversation.
- Everything stays local — no upload, no telemetry, no account.

Safari cannot load Chromium extensions; this is a Chromium-only download.

---

## Enable the GitHub Pages download page

1. Push the repository to GitHub.
2. In repository **Settings → Pages**, set **Source** to `main` / `docs/`.
3. The page at `https://<user>.github.io/<repo>/` will show the Download button
   linking to `chatstore-deepseek-extension.zip` in `docs/`.

---

## Before submission

Use `WEB_OBSERVATION.md` to record real observations from the DeepSeek website.
In the Word report, replace the student ID and cover options, verify the AI
Disclosure (tool, model version, access date, how AI helped, what you learned),
then rename the DOCX, ZIP and MP4 to your student ID and upload them to LMO.
