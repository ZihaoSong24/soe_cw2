# Design notes: durability beyond single-document transactions

This note explains the redesign that removes the cross-document atomicity gap
and the crash window in bulk clearing. It is written in English so it can be
quoted directly in the CW2 report (Component 2: system design and ACID).

## 1. Problem with the previous design

Shares used to be independent XML files. Creating a share and deleting a
conversation required two documents to be updated. Under a crash, a share token
could outlive the conversation it exposed. The read path guarded against this,
but orphan files remained and the operation was not atomic.

Bulk clearing deleted many conversation files. Even with a gate lock, a crash
halfway through left an arbitrary subset deleted, with no record of what the
complete operation was supposed to do.

## 2. Share records embedded in the conversation

A share is now a child element of its conversation document:

```xml
<conversation id="..." ...>
  <message .../>
  <share id="&lt;conversation id&gt;&lt;nonce&gt;" title="..." created="...">
    <item id="..." role="user"><text>...</text></item>
  </share>
</conversation>
```

The token is 48 hex characters: the 32-character conversation ID followed by a
16-character random nonce. Consequences:

- `get_share(token)` resolves the owning document from the token prefix in O(1).
- `share()` and `revoke_share()` modify exactly one document under its shard lock.
- `delete(conversation)` removes the document and therefore all of its shares in
  one atomic replacement. No cascade, no cross-document transaction, no orphan.
- The share keeps a text snapshot, so later edits do not change what was shared.

XSD changes: `shareType` is defined once and used for the `share` child of
`conversation`; `shareToken` constrains the 48-character token; journal intents
have their own element.

## 3. Write-ahead intent journal for bulk clearing

`delete_all` publishes a durable intent before touching any file:

1. Acquire the gate lock exclusively, excluding all other writers.
2. Enumerate conversation IDs and write `journal/<intent>.xml` atomically. The
   intent lists every target that will be removed.
3. Remove each target file.
4. Discard the intent and sync the journal directory.

Crash cases:

| Crash point | On-disk state | Recovery action |
|---|---|---|
| Before intent is published | Nothing changed | None |
| After intent, during removals | Some targets remain | Replay removes the rest |
| After removals, before discard | Intent still present | Replay removes nothing, discards intent |
| After discard | Operation complete | None |

Replay is idempotent because removal tolerates missing files. Recovery runs
automatically on `ChatStore` construction with a non-blocking gate lock: if
another writer currently holds the gate, recovery is deferred to a later start
instead of blocking startup. `store.recover()` replays explicitly and returns
the number of intents processed.

## 4. ACID discussion for the report

- **Atomicity**: one-document operations are atomic by lock plus atomic rename.
  Bulk clearing is atomic after recovery: either no target or every target is
  removed once the journal has been replayed.
- **Consistency**: validation and the XSD constrain every XML document; branch
  traversal detects cycles and dangling parents; tokens encode their owner.
- **Isolation**: shard locks serialise writers to the same conversation; readers
  on POSIX see an immutable snapshot because replacement is atomic; `delete_all`
  takes the gate exclusively.
- **Durability**: file and directory fsync on POSIX. On Windows the file is
  fsynced but directory fsync is unavailable, so power-loss durability is not
  claimed there.
- **Known limits**: transactions do not span two different conversations; the
  journal currently covers only `clear_history`; an unparseable journal file is
  left for manual inspection rather than guessed at. These are deliberate,
  documented trade-offs of a dependency-free XML store.

## 5. Tests

`tests/test_durability.py` covers embedded shares, token ownership, share
snapshots, cascading removal, journal lifecycle, replay idempotence, malformed
tokens, and a simulated crash during `delete_all` followed by recovery on reopen.
`tests/test_store.py` retains the original fault-injection test that kills a
child process before `os.replace`.
