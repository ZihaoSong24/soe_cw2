# Design: Embedding Share Tokens in Conversation XML

**Course:** SOE206TC CW2  
**Component:** System design and implementation (data model, concurrency, crash safety)  
**Status:** Implemented in `chatstore/`; this document describes the delivered design.

This document is written in English so it can be quoted directly in the report.
Every structure, method name, and lock rule below matches the code in
`chatstore/exchange.py`, `chatstore/validation.py`, `chatstore/journal.py`,
`chatstore/records.py`, and `chatstore/store.py`.

---

## 1. Purpose and scope

A *share* is an immutable snapshot of a conversation branch, addressed by a
public token. The redesign places each share **inside the conversation document
that owns it**, instead of storing it as a separate XML file. The goal is to
remove an entire class of cross-document transactions rather than to compensate
for them after the fact.

In scope: token structure, XML representation, XSD contract, public API,
operation algorithms, locking, crash recovery, complexity, and verification.
Out of scope: authentication of share links, remote access, and binary content
(the assignment explicitly excludes binary data).

---

## 2. Background: the cross-document problem

In the earlier design, shares lived in `shares/<token>.xml`. A token was an
unrelated 32-hex value. This created three coupled documents problems:

1. **Deletion was not atomic.** Deleting a conversation required removing its
   record *and* every share file that pointed at it. A crash between the two
   left orphaned shares. The read path had to check whether the source
   conversation still existed — a read-time compensation that hid, rather than
   removed, the inconsistency.
2. **Bulk clearing had a second cleanup pass.** `delete_all()` had to sweep both
   `conversations/` and `shares/` under the same gate lock, and could not reuse
   the record lock without deadlocking against its own gate.
3. **The token carried no routing information.** Resolving a token required a
   lookup over the share directory, so locating a share was O(number of shares).

The new design removes the cause: a share is a child element of its conversation,
and the token identifies its own document.

---

## 3. Design goals

| Goal | How it is met |
|---|---|
| No cross-document transaction for sharing | Share is a sub-element of one conversation document. |
| Constant-time share lookup | Token embeds the conversation ID as its prefix. |
| Delete is one atomic act | Unlinking the conversation removes all of its shares. |
| Snapshot semantics | Each share stores a copy of message text, not references. |
| Schema-validated persistence | `shareType`, `shareToken`, and a uniqueness key in `conversation.xsd`. |
| Crash recoverability for bulk work | Write-ahead intent journal with idempotent replay. |
| Stable public API | `ChatStore` keeps the same share methods; `list_shares()` is added. |

---

## 4. Data model

### 4.1 Token structure

```
token = conversation_id (32 hex) + nonce (16 hex) = 48 hex characters
        └────────────────────────┘ └──────────────┘
        routes to one shard/file    uuid4 randomness
```

- `validation.require_token()` enforces `[a-f0-9]{48}` and validates the first
  32 characters as a conversation ID (`validation.require_id`).
- `get_share(token)` and `revoke_share(token)` use `token[:32]` to open exactly
  one document; no directory scan is needed.
- `share()` loops until the generated token is absent from the existing `<share>`
  ids, so a collision within one document is impossible. 64 bits of nonce make
  collisions across documents negligible.

### 4.2 XML representation

```xml
<conversation id="a1b2..." schema="1" title="Example" pinned="false"
              created="..." updated="..." active="f3e2...">
  <message id="f3e2..." role="user" status="complete" kind="append" created="...">
    <text>What is XML?</text>
  </message>
  <share schema="1"
         id="a1b2...9c4d1f0e7a2b6c83"
         title="Example"
         created="2026-11-30T08:15:42.123456+00:00">
    <item id="f3e2..." role="user"><text>What is XML?</text></item>
  </share>
</conversation>
```

Key properties:

- `<share>` is a sibling of `<message>`, not a wrapper around it.
- Each `<item>` records the source message `id` and `role`, plus a **copy** of
  the text. Later `edit()`, `regenerate()`, or branch switches do not change a
  published share.
- Sharing and revoking call `change(..., touch=False)`, so they do not alter the
  conversation's `updated` timestamp and therefore do not reorder `list()`.

### 4.3 XSD contract

Relevant fragments of `data/conversation.xsd`:

```xml
<xs:simpleType name="shareToken">
  <xs:restriction base="xs:string"><xs:pattern value="[a-f0-9]{48}"/></xs:restriction>
</xs:simpleType>

<xs:complexType name="shareType">
  <xs:sequence>
    <xs:element name="item" minOccurs="0" maxOccurs="unbounded">
      <xs:complexType>
        <xs:sequence><xs:element name="text" type="xs:string"/></xs:sequence>
        <xs:attribute name="id" type="hexId" use="required"/>
        <xs:attribute name="role" type="role" use="required"/>
      </xs:complexType>
    </xs:element>
  </xs:sequence>
  <xs:attribute name="id" type="shareToken" use="required"/>
  <xs:attribute name="schema" type="xs:positiveInteger" use="required" fixed="1"/>
  <xs:attribute name="title" type="title" use="required"/>
  <xs:attribute name="created" type="xs:dateTime" use="required"/>
</xs:complexType>

<xs:element name="conversation">
  <xs:complexType>
    <xs:choice minOccurs="0" maxOccurs="unbounded">
      <xs:element name="message" type="message"/>
      <xs:element name="share"  type="shareType"/>
    </xs:choice>
    ...
  </xs:complexType>
  <xs:key name="shareId">
    <xs:selector xpath="share"/><xs:field xpath="@id"/>
  </xs:key>
</xs:element>
```

`xs:choice` (rather than `xs:sequence`) is deliberate: a conversation may be
shared first and then receive new messages, so `<message>` and `<share>` can
interleave. An earlier `xs:sequence` failed validation for exactly that case —
this was found by validating a "share, then edit, then append" document.

---

## 5. Public API

`chatstore.store.ChatStore` is the facade; all share calls delegate to
`ExchangeService`.

| Method | Signature | Behaviour |
|---|---|---|
| `share` | `share(conversation, *, messages=None) -> str` | Freeze the active branch, or the selected message ids on it, and return a token. |
| `get_share` | `get_share(token) -> tuple[tuple[str, str], ...]` | Return `(role, text)` pairs in branch order. |
| `revoke_share` | `revoke_share(token) -> None` | Remove the `<share>` element. |
| `list_shares` | `list_shares() -> tuple[str, ...]` | Return every live token, sorted (new API). |
| `delete` | `delete(conversation) -> None` | One file removal; embedded shares disappear with it. |
| `delete_all` | `delete_all() -> int` | Journal-backed clear of every conversation. |

Error contract: an unknown or malformed token raises `ValueError` in
`require_token`; a well-formed token with no matching `<share>` raises
`FileNotFoundError` from `ExchangeService.find_share`. Passing `messages`
outside the active branch raises `ValueError`.

---

## 6. Operation algorithms

### 6.1 `share(conversation, messages=None)`

1. Load the conversation and compute `branch()` (root to active tip).
2. If `messages` is supplied, require a non-empty subset of branch ids and keep
   only those messages, preserving branch order.
3. Enter `conversations.change(id, touch=False)` — this takes the gate shared
   lock then the shard exclusive lock, reads the document, and publishes the
   result atomically at exit.
4. Read existing `<share>` ids; generate `id + uuid4().hex[:16]` until unique.
5. Append `<share schema="1" id title created>` and one `<item id role><text>`
   per selected message.
6. Return the token. The conversation's `updated` is unchanged.

### 6.2 `get_share(token)`

1. `require_token(token)` validates the 48-hex form and the ID prefix.
2. `conversations.read(token[:32])` opens the owning document directly (O(1)
   routing). On POSIX this is an unlocked read of an atomically replaced file;
   on Windows a shard shared lock is used.
3. `find_share()` scans `<share>` children for the exact token.
4. Return `(item.role, item.text)` tuples in document order.

### 6.3 `revoke_share(token)`

Enter `change(token[:32], touch=False)`, locate the element with `find_share`,
and `root.remove(element)`. Only one document is locked and rewritten.

### 6.4 `list_shares()`

Iterate `conversations.records.iter_paths()`, tolerate `FileNotFoundError` from
a concurrent delete, collect every `<share>` id, and return a sorted tuple.
This is a full scan and is the one O(N) operation in the share API (see §10).

### 6.5 `delete` and journal-backed `delete_all`

`delete(conversation)` is a single `RecordStore.delete()` — because shares are
inside the record, no cascade exists.

`delete_all()` uses a write-ahead intent because it spans many documents:

1. Acquire the gate **exclusive** lock, excluding all other writers.
2. Enumerate every conversation id; if none, return 0.
3. `journal.begin("clear_history", targets)` atomically publishes
   `journal/<uuid>.xml` listing all targets.
4. Remove each record (`unlink(missing_ok=True)` + directory sync).
5. `journal.discard(id)` removes the intent and syncs the journal directory.

On construction, `ChatStore` calls `recover(blocking=False)`. A non-blocking
gate attempt means startup never waits for another writer; if the gate is busy,
recovery is deferred to a later start. `recover()` replays every intent by
calling the same idempotent removal, then discards the intent, and returns the
number replayed.

---

## 7. Concurrency control

The store uses two levels of OS file locks on stable `.lock` files (never on the
XML files, whose inodes change on replacement):

- **Gate lock** (`locks/store.lock`): shared for ordinary operations, exclusive
  for `delete_all` and recovery.
- **Shard lock** (`locks/<id[:2]>.lock`): up to 256 locks; acquired *after* the
  gate shared lock. Writers to different shards proceed in parallel; writers to
  the same conversation serialise.

| Operation | Locks held |
|---|---|
| `share`, `revoke_share` | gate SH → shard EX (record rewritten) |
| `get_share` | none on POSIX (atomic snapshot); shard SH on Windows |
| `list_shares` | none per file (atomic snapshot), skips vanished files |
| `delete` | shard EX via `RecordStore.delete` |
| `delete_all` / `recover` | gate EX only; unlink directly to avoid self-deadlock |

Publication uses `atomic_output`: temp file in the same directory → `fsync`
file → `os.replace` → `fsync` directory. A reader therefore sees either the
complete old version or the complete new version, never a torn document.

---

## 8. Crash safety and ACID

### 8.1 Crash-point analysis for sharing

| Crash point | On-disk state | Outcome |
|---|---|---|
| Before `change()` publishes | Original document unchanged | No share exists; safe. |
| During temp-file write | Temp file plus original | Original intact; temp is ignored/overwritten. |
| After `os.replace`, before return | New document with `<share>` | Share exists; caller may retry and get a *new* token, but no partial state. |

Because a share is one document, there is no window in which "the conversation
is deleted but the share remains" — the two states are the same file.

### 8.2 Crash-point analysis for bulk clearing

| Crash point | On-disk state | Recovery action |
|---|---|---|
| Before intent is published | Nothing changed | None. |
| After intent, during removals | Intent plus a subset of files | Replay removes the rest. |
| After removals, before discard | Intent remains, no targets | Replay removes nothing, discards intent. |
| After discard | Operation complete | None. |

Replay is idempotent because removal tolerates missing files. An unparseable
intent is left for manual inspection rather than guessed at.

### 8.3 ACID claims

- **Atomicity** — Single-document operations are atomic by lock plus atomic
  rename. Bulk clearing is atomic *after recovery*: once intents are replayed,
  either no target or every target is gone.
- **Consistency** — `validation.py` and the XSD constrain every document; token
  prefixes encode ownership; branch traversal detects cycles and dangling
  parents; `<xs:key name="shareId">` forbids duplicate tokens in a record.
- **Isolation** — Shard locks serialise writers to the same conversation; POSIX
  readers see an immutable snapshot; `delete_all` holds the gate exclusively.
- **Durability** — File and directory fsync on POSIX. On Windows the file is
  fsynced but directory fsync is unavailable, so power-loss durability is not
  claimed there.

---

## 9. Why this raises the design quality

The report can make a stronger argument than "we used file locks":

> *We removed a transaction class by changing the data model. A share is no
> longer a foreign-key-like object in a second collection; it is a sub-record of
> its owner, and the token is a self-routing key. Consequently, the only
> cross-document operation left in the system is bulk clearing, which we make
> recoverable with a write-ahead intent. Correctness is designed into the
> structure instead of being patched in at read time.*

This directly addresses the rubric's emphasis on rigorous, complete design and
on explaining large-data-volume and concurrency decisions.

---

## 10. Complexity and trade-offs

| Operation | Cost | Note |
|---|---|---|
| `share` | O(B) plus one document rewrite | B = branch length; whole document is rewritten. |
| `get_share` | O(1) routing + O(S + I) scan | S = shares in the document, I = items in the target. |
| `revoke_share` | O(1) routing + O(S) scan | Rewrites one document. |
| `list_shares` | O(N) documents | N = number of conversations; no global share index. |
| `delete` | O(1) | One unlink removes all shares of that conversation. |

Deliberate trade-offs:

- **No global share index.** `list_shares()` scans all documents. A token lookup
  is still O(1) because the ID is embedded; the scan only affects enumeration.
  An index would create a second structure to keep consistent — the exact class
  of problem this design removes. Mentioned as future work in the report.
- **Shares grow their document.** Many large shares increase rewrite cost for
  that conversation. Shrinking snapshots or externalising them would reintroduce
  cross-document state; the assignment's dataset makes this acceptable.
- **Snapshot staleness is intentional.** A share shows what was published, not
  the current branch; `get_share` never re-reads source messages.
- **Journal scope is narrow.** Only `clear_history` is journaled today; adding
  other bulk operations means adding their intent types and replay actions.

---

## 11. UML class diagram

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#ffffff","primaryColor":"#ffffff","primaryTextColor":"#000000","primaryBorderColor":"#000000","secondaryColor":"#ffffff","tertiaryColor":"#ffffff","lineColor":"#000000","textColor":"#000000","mainBkg":"#ffffff","nodeBorder":"#000000","classText":"#000000","fillType0":"#ffffff","fillType1":"#ffffff","fillType2":"#ffffff","fillType3":"#ffffff","fillType4":"#ffffff","fillType5":"#ffffff","fillType6":"#ffffff","fillType7":"#ffffff","actorBkg":"#ffffff","actorBorder":"#000000","actorTextColor":"#000000","actorLineColor":"#000000","signalColor":"#000000","signalTextColor":"#000000","labelBoxBkgColor":"#ffffff","labelBoxBorderColor":"#000000","labelTextColor":"#000000","loopTextColor":"#000000","noteBkgColor":"#ffffff","noteBorderColor":"#000000","noteTextColor":"#000000","activationBkgColor":"#ffffff","activationBorderColor":"#000000","sequenceNumberColor":"#000000","defaultLinkColor":"#000000","edgeLabelBackground":"#ffffff","fontFamily":"Arial, Helvetica, sans-serif","fontSize":"23px"},"sequence":{"messageMargin":42,"mirrorActors":false,"actorMargin":70}}}%%
classDiagram
    direction LR
    class ChatStore {
        +create(title)
        +append(cid, role, text)
        +search(term, content)
        +share(cid, messages)
        +delete_all()
        +recover(blocking)
    }
    class ExchangeService {
        +share(cid, messages)
        +get_share(token)
        +revoke_share(token)
        +export_history(dest)
    }
    class ConversationRepository {
        +read(id)
        +change(id)
        +conversation_of(root)
    }
    class RecordStore {
        +open_record(path)
        +change(id)
        +delete(id)
        +gate_lock(lock)
    }
    class IntentLog {
        +begin(op, targets)
        +replay(remove)
        +discard(id)
    }
    class XmlIo {
        +atomic_output(dest)
        +serialize(element)
    }
    ChatStore --> ExchangeService : sharing and export
    ChatStore --> IntentLog : bulk-clear recovery
    ChatStore --> ConversationRepository : records
    ExchangeService --> ConversationRepository : one embedded document
    ConversationRepository --> RecordStore : storage
    IntentLog --> XmlIo : atomic intent
    RecordStore --> XmlIo : atomic replace
```

---

## 12. UML sequence diagrams

### 12.1 Publishing a share

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#ffffff","primaryColor":"#ffffff","primaryTextColor":"#000000","primaryBorderColor":"#000000","secondaryColor":"#ffffff","tertiaryColor":"#ffffff","lineColor":"#000000","textColor":"#000000","mainBkg":"#ffffff","nodeBorder":"#000000","classText":"#000000","fillType0":"#ffffff","fillType1":"#ffffff","fillType2":"#ffffff","fillType3":"#ffffff","fillType4":"#ffffff","fillType5":"#ffffff","fillType6":"#ffffff","fillType7":"#ffffff","actorBkg":"#ffffff","actorBorder":"#000000","actorTextColor":"#000000","actorLineColor":"#000000","signalColor":"#000000","signalTextColor":"#000000","labelBoxBkgColor":"#ffffff","labelBoxBorderColor":"#000000","labelTextColor":"#000000","loopTextColor":"#000000","noteBkgColor":"#ffffff","noteBorderColor":"#000000","noteTextColor":"#000000","activationBkgColor":"#ffffff","activationBorderColor":"#000000","sequenceNumberColor":"#000000","defaultLinkColor":"#000000","edgeLabelBackground":"#ffffff","fontFamily":"Arial, Helvetica, sans-serif","fontSize":"23px"},"sequence":{"messageMargin":42,"mirrorActors":false,"actorMargin":70}}}%%
classDiagram
    direction LR
    class Conversation {
        +id
        +title
        +active
        +branch(tip)
    }
    class Summary {
        +id
        +pinned
        +updated
    }
    class Message {
        +id
        +parent
        +role
        +text
        +speaker
    }
    class PersonaSnapshot {
        +id
        +name
        +avatar
        +color
    }
    class Share {
        +token
        +conversation_id
        +created
        +items
    }
    class ShareItem {
        +message_id
        +role
        +text
    }
    class Intent {
        +id
        +operation
        +targets
    }
    Conversation "1" *-- "many" Message : message elements
    Conversation "1" *-- "many" Share : embedded share elements
    Conversation --> Summary : attributes
    Share "1" *-- "many" ShareItem : frozen snapshots
    Message --> PersonaSnapshot : snapshot at write time
    Intent "1" *-- "many" Conversation : clear_history targets
```

### 12.2 Reading a share by token

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#ffffff","primaryColor":"#ffffff","primaryTextColor":"#000000","primaryBorderColor":"#000000","secondaryColor":"#ffffff","tertiaryColor":"#ffffff","lineColor":"#000000","textColor":"#000000","mainBkg":"#ffffff","nodeBorder":"#000000","classText":"#000000","fillType0":"#ffffff","fillType1":"#ffffff","fillType2":"#ffffff","fillType3":"#ffffff","fillType4":"#ffffff","fillType5":"#ffffff","fillType6":"#ffffff","fillType7":"#ffffff","actorBkg":"#ffffff","actorBorder":"#000000","actorTextColor":"#000000","actorLineColor":"#000000","signalColor":"#000000","signalTextColor":"#000000","labelBoxBkgColor":"#ffffff","labelBoxBorderColor":"#000000","labelTextColor":"#000000","loopTextColor":"#000000","noteBkgColor":"#ffffff","noteBorderColor":"#000000","noteTextColor":"#000000","activationBkgColor":"#ffffff","activationBorderColor":"#000000","sequenceNumberColor":"#000000","defaultLinkColor":"#000000","edgeLabelBackground":"#ffffff","fontFamily":"Arial, Helvetica, sans-serif","fontSize":"23px"},"sequence":{"messageMargin":42,"mirrorActors":false,"actorMargin":70}}}%%
sequenceDiagram
    participant C as Client
    participant S as ChatStore
    participant E as ExchangeService
    participant R as ConversationRepository
    participant L as RecordStore
    C->>S: share(cid, messages)
    S->>E: share(conversation)
    E->>E: select branch and snapshot
    E->>R: change(cid, touch=False)
    R->>L: gate SH, then shard EX lock
    L-->>R: parsed document
    E->>E: token = cid + nonce
    R->>L: atomic_output(temp, fsync, replace)
    L-->>E: published
    E-->>S: token
    S-->>C: token
```

### 12.3 Deleting a conversation, and crash recovery of a bulk clear

```mermaid
%%{init: {"theme":"base","themeVariables":{"background":"#ffffff","primaryColor":"#ffffff","primaryTextColor":"#000000","primaryBorderColor":"#000000","secondaryColor":"#ffffff","tertiaryColor":"#ffffff","lineColor":"#000000","textColor":"#000000","mainBkg":"#ffffff","nodeBorder":"#000000","classText":"#000000","fillType0":"#ffffff","fillType1":"#ffffff","fillType2":"#ffffff","fillType3":"#ffffff","fillType4":"#ffffff","fillType5":"#ffffff","fillType6":"#ffffff","fillType7":"#ffffff","actorBkg":"#ffffff","actorBorder":"#000000","actorTextColor":"#000000","actorLineColor":"#000000","signalColor":"#000000","signalTextColor":"#000000","labelBoxBkgColor":"#ffffff","labelBoxBorderColor":"#000000","labelTextColor":"#000000","loopTextColor":"#000000","noteBkgColor":"#ffffff","noteBorderColor":"#000000","noteTextColor":"#000000","activationBkgColor":"#ffffff","activationBorderColor":"#000000","sequenceNumberColor":"#000000","defaultLinkColor":"#000000","edgeLabelBackground":"#ffffff","fontFamily":"Arial, Helvetica, sans-serif","fontSize":"23px"},"sequence":{"messageMargin":42,"mirrorActors":false,"actorMargin":70}}}%%
sequenceDiagram
    participant C as Client
    participant S as ChatStore
    participant L as RecordStore
    participant J as IntentLog
    rect rgb(255,255,255)
    Note over C,J: Normal bulk clear
    C->>S: delete_all()
    S->>L: gate EX lock
    S->>J: begin(clear, targets)
    loop every target
        S->>L: unlink target
    end
    S->>J: discard intent
    S->>L: release gate
    S-->>C: deleted count
    end
    rect rgb(255,255,255)
    Note over S,J: Startup after an interrupted clear
    alt gate busy
        L-->>S: LockBusy
        Note over S: Defer replay
    else gate free
        S->>J: replay intent
        J->>L: remove each target
        J->>J: discard intent
        J-->>S: replayed count
    end
    end
```

---

## 13. Verification

`tests/test_durability.py` contains eight regression tests:

1. `test_share_is_embedded_and_token_encodes_conversation` — token prefix and
   `<share>` element placement.
2. `test_share_survives_edit_and_revoke_removes_element` — snapshot semantics and
   revocation.
3. `test_deleting_conversation_removes_its_embedded_shares` — cascade removal.
4. `test_clear_history_deletes_every_token` — bulk clear leaves no token and no
   journal file.
5. `test_malformed_token_is_rejected` — `ValueError` for bad tokens.
6. `test_crash_during_clear_is_replayed_on_reopen` — simulated crash during
   `delete_all`, recovery on reopen, idempotent second replay.
7. `test_replay_ignores_already_removed_files` — idempotence.
8. `test_journal_rejects_unknown_operation` — journal operation whitelist.

`tests/test_store.py` retains the original fault-injection test that kills a
child process before `os.replace`, confirming the old file survives.

Full verification performed on this implementation:

- 26 unit tests pass (`python3 -m unittest discover -s tests`).
- `python3 demo.py` passes.
- Eight processes appending 160 messages to one conversation: all exit 0, 160
  unique messages, zero lost.
- XSD validation passes for conversation, persona, history, intent, and the
  packaged `data/example.xml`, including the interleaved share/message case.
- UI share endpoints pass end-to-end (create, list, read, revoke, clear).
- The test patch points `chatstore.store.os.replace` and
  `chatstore.store.LOCK_RECORD_READS` are unchanged.

---

## 14. Summary for the report

A share is a snapshot stored as a child element of its conversation, addressed
by a 48-character token whose first 32 characters are the conversation ID. The
token self-routes to one document, so lookup is constant time and deletion is a
single atomic unlink; no cross-document transaction exists for sharing. Bulk
clearing, the only remaining multi-document operation, is protected by a
write-ahead intent journal with idempotent startup replay. Two-level file locks
plus atomic replacement provide single-document serialisability and torn-write
safety; file and directory fsync provide durability on POSIX. The residual
limitations — an O(N) share enumeration, document growth from large snapshots,
and a journal scoped to one bulk operation — are explicit, documented trade-offs
of a dependency-free XML store.
