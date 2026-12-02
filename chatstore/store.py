"""ChatStore: a small facade over the conversation, persona and exchange subsystems.

Callers depend only on this public surface; the XML mapping, locking and
validation layers can be replaced without touching application code.
"""
from __future__ import annotations

from itertools import islice
import os
from pathlib import Path
from uuid import uuid4

from . import validation
from .conversation_repo import ConversationRepository
from .exchange import ExchangeService
from .journal import IntentLog
from .locking import LockBusy
from .models import Conversation, Message, Persona, PersonaSnapshot, Summary
from .persona_repo import PersonaRepository
from .query import page, summaries
from .records import RecordStore
from .xmlio import sync_dir, text_of, texts_of

LOCK_RECORD_READS = os.name == "nt"


class ChatStore:
    """A single-workspace store for cooperating processes on a local filesystem."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        lock_policy = lambda: LOCK_RECORD_READS
        self._records = RecordStore(self.root, "conversations", lock_reads=lock_policy)
        self._persona_records = RecordStore(self.root, "personas", lock_reads=lock_policy)
        self._conversations = ConversationRepository(self._records)
        self._personas = PersonaRepository(self._persona_records)
        self._journal = IntentLog(self.root)
        self._exchange = ExchangeService(self._conversations, self._records, self.root)
        # Replay unfinished bulk operations before any new request is served.
        # A concurrent holder is left alone: it either finishes or the next
        # start retries, so recovery never blocks ordinary startup.
        self.recover(blocking=False)

    @property
    def records(self):
        return self._records.directory

    @property
    def journal(self):
        return self._journal.directory

    @property
    def locks(self):
        return self._records.locks

    @property
    def gate(self):
        return self._records.gate

    def _path(self, conversation):
        return self._conversations.path(conversation)

    def _open_record(self, path):
        return self._records.open_record(path)

    def _speaker_for(self, root, role, persona):
        """Resolve the speaker snapshot stored with a new message.

        Persona and conversation records share the same shard-lock namespace.
        Taking a persona read lock while the caller already holds that shard's
        exclusive lock deadlocks (LockFileEx on Windows, a second flock fd on
        POSIX). Atomic replacement already gives readers a complete document,
        so snapshot resolution reads the persona record without a second lock.
        An explicit persona is still validated before the conversation lock is
        acquired by ``append``; here it is resolved from its already validated
        identifier.
        """
        if persona is not None:
            return self._personas.snapshot_unlocked(validation.require_id(persona))
        attribute = "user_persona" if role == "user" else "assistant_persona"
        assigned = root.get(attribute)
        if assigned is None:
            return None
        try:
            return self._personas.snapshot_unlocked(assigned)
        except FileNotFoundError:
            return None  # A deleted persona must not break existing conversations.

    # -- conversations -----------------------------------------------------

    def create(self, title="New chat", *, user_persona=None, assistant_persona=None):
        identifier = uuid4().hex
        root = self._conversations.build(
            identifier, title, user_persona=user_persona,
            assistant_persona=assistant_persona,
        )
        self._records.insert(identifier, root)
        return identifier

    def get(self, conversation):
        root = self._conversations.read(conversation)
        return self._conversations.conversation_of(root)

    def rename(self, conversation, title):
        with self._conversations.change(conversation) as root:
            root.set("title", validation.require_title(title))

    def pin(self, conversation, pinned=True):
        if not isinstance(pinned, bool):
            raise ValueError("pinned must be a Boolean")
        with self._conversations.change(conversation, touch=False) as root:
            root.set("pinned", str(pinned).lower())

    def delete(self, conversation):
        # Shares live inside the conversation, so one record delete is enough.
        self._records.delete(conversation)

    def delete_all(self):
        """Journal the target list, then clear every conversation.

        The intent is published before any file is removed. If the process
        dies during the sweep, the next ChatStore start replays the intent.
        Personas are deliberately kept.
        """
        with self._records.gate_lock():
            targets = [path.stem for shard in self.records.iterdir()
                       for path in shard.glob("*.xml")]
            if not targets:
                return 0
            identifier = self._journal.begin("clear_history", targets)
            for target in targets:
                self._remove_record(target)
            self._journal.discard(identifier)
        return len(targets)

    def _remove_record(self, identifier):
        """Delete one shard file inside an already held gate lock."""
        path = self._records.path(identifier)
        path.unlink(missing_ok=True)
        sync_dir(path.parent)

    def recover(self, *, blocking=True):
        """Finish interrupted bulk operations; return the number replayed."""
        try:
            with self._records.gate_lock(exclusive=True, blocking=blocking):
                return self._journal.replay(self._remove_record)
        except LockBusy:
            return 0  # Another writer owns the gate; retry on a later start.

    def append(self, conversation, role, text, *, expected_active=None,
               status="complete", reasoning=None, sources=(), attachments=(),
               persona=None):
        with self._conversations.change(conversation) as root:
            parent = root.get("active")
            if expected_active is not None and parent != expected_active:
                raise ValueError("active branch changed")
            speaker = self._speaker_for(root, role, persona)
            return self._conversations.add_message(
                root, role=role, text=text, parent=parent, kind="append",
                status=status, reasoning=reasoning, sources=sources,
                attachments=attachments, speaker=speaker,
            )

    def edit(self, conversation, message, text, *, attachments=None):
        with self._conversations.change(conversation) as root:
            original = self._conversations.find_message(root, message)
            if original.get("role") != "user":
                raise ValueError("only a user prompt can be edited")
            if attachments is None:
                attachments = texts_of(original, "attachment")
            return self._conversations.add_message(
                root, role="user", text=text, parent=original.get("parent"),
                kind="edit", status="complete", reasoning=None, sources=(),
                attachments=attachments, speaker=self._conversations.speaker_of(original),
            )

    def regenerate(self, conversation, message, text, *, status="complete",
                   reasoning=None, sources=()):
        with self._conversations.change(conversation) as root:
            original = self._conversations.find_message(root, message)
            if original.get("role") != "assistant":
                raise ValueError("only assistant replies can be regenerated")
            return self._conversations.add_message(
                root, role="assistant", text=text, parent=original.get("parent"),
                kind="regenerate", status=status, reasoning=reasoning,
                sources=sources, attachments=(),
                speaker=self._conversations.speaker_of(original),
            )

    def continue_reply(self, conversation, message, suffix, *, status="complete"):
        with self._conversations.change(conversation) as root:
            original = self._conversations.find_message(root, message)
            if original.get("role") != "assistant" or original.get("status") != "stopped":
                raise ValueError("only a stopped assistant reply can be continued")
            body = text_of(original, "text") + validation.require_text(suffix)
            return self._conversations.add_message(
                root, role="assistant", text=body, parent=original.get("parent"),
                kind="continue", status=status,
                reasoning=text_of(original, "reasoning", None),
                sources=texts_of(original, "source"),
                attachments=texts_of(original, "attachment"),
                speaker=self._conversations.speaker_of(original),
            )

    def select(self, conversation, message):
        with self._conversations.change(conversation, touch=False) as root:
            self._conversations.find_message(root, message)
            root.set("active", message)

    def feedback(self, conversation, message, vote):
        validation.require_choice(vote, ("up", "down", None), "vote")
        with self._conversations.change(conversation, touch=False) as root:
            element = self._conversations.find_message(root, message)
            if element.get("role") != "assistant":
                raise ValueError("feedback applies to assistant replies")
            if vote is None:
                element.attrib.pop("feedback", None)
            else:
                element.set("feedback", vote)

    def copy_message(self, conversation, message):
        with self._conversations.open(conversation) as handle:
            element = self._conversations.find_message(self._records.read(handle), message)
            return text_of(element, "text")

    def list(self, *, limit=20, before=None):
        return page(summaries(self._conversations), limit, before)

    def search(self, term, *, content=False, limit=20, before=None):
        needle = validation.require_text(term).strip().casefold()
        if not needle:
            raise ValueError("search term is empty")
        return page(summaries(self._conversations, needle, content), limit, before)

    # -- personas ----------------------------------------------------------

    def create_persona(self, name, *, avatar="🤖", color="#4F6BED", description=""):
        return self._personas.create(name, avatar, color, description).id

    def get_persona(self, persona):
        return self._personas.get(persona)

    def list_personas(self, *, limit=200):
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be from 1 to 1000")
        return tuple(islice(self._personas.list(), limit))

    def update_persona(self, persona, **changes):
        return self._personas.update(validation.require_id(persona), changes)

    def delete_persona(self, persona):
        self._personas.delete(persona)

    def assign_persona(self, conversation, role, persona=None):
        validation.require_choice(role, ("user", "assistant"), "role")
        attribute = "user_persona" if role == "user" else "assistant_persona"
        if persona is not None:
            identifier = validation.require_id(persona)
            try:
                self._personas.get(identifier)  # Fail early on a stale persona ID.
            except FileNotFoundError as error:
                raise ValueError("unknown persona") from error
        with self._conversations.change(conversation, touch=False) as root:
            if persona is None:
                root.attrib.pop(attribute, None)
            else:
                root.set(attribute, identifier)

    # -- sharing and export ------------------------------------------------

    def share(self, conversation, *, messages=None):
        return self._exchange.share(self.get(conversation), messages=messages)

    def get_share(self, token):
        return self._exchange.get_share(token)

    def revoke_share(self, token):
        self._exchange.revoke_share(token)

    def list_shares(self):
        """Every share token currently embedded in the history."""
        return self._exchange.list_shares()

    def export_history(self, destination):
        return self._exchange.export_history(destination)
