"""MongoDB persistence for publisher identities, snippets, and publishing limits."""

import hmac
from collections.abc import Iterator
from contextlib import contextmanager
from time import time
from typing import Any

from bson import BSON
from pymongo import ReturnDocument, timeout
from pymongo.client_session import ClientSession
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern


MAX_PUBLISHER_BYTES = 16 * 1024 * 1024


class RepositoryError(Exception):
    """A publishing or storage failure that is safe to describe to the client."""


class UsernameTaken(RepositoryError):
    pass


class StorageFull(RepositoryError):
    pass


class StorageUnavailable(RepositoryError):
    pass


class WriteLimitReached(RepositoryError):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Write limit reached. Try again in a moment.")
        self.retry_after = retry_after


@contextmanager
def _storage_access() -> Iterator[None]:
    try:
        yield
    except PyMongoError as exc:
        raise StorageUnavailable("Storage is temporarily unavailable. Try again.") from exc


class SnippetRepository:
    def __init__(self, db: Database[dict[str, Any]], storage_budget: int, write_limit: int) -> None:
        if storage_budget < 1 or write_limit < 1:
            raise ValueError("MAX_STORAGE_BYTES and MAX_WRITES_PER_MINUTE must be positive")
        self._db = db
        self._storage_budget = storage_budget
        self._write_limit = write_limit

    def check_ready(self) -> None:
        with _storage_access():
            hello = self._db.client.admin.command("hello")
        if not hello.get("isWritablePrimary") or hello.get("setName") != "rs0":
            raise StorageUnavailable("Storage is waiting for the replica set primary.")

    def get_text(self, user: str, snippet: str, *, count_pull: bool = False) -> str | None:
        with _storage_access():
            result = self._db.publishers.find_one(
                {"_id": user},
                {"_id": 0, "text": {"$getField": {"input": "$texts", "field": snippet}}},
            )
            text = result.get("text") if result else None
            if text is not None and count_pull:
                self._db.pull_counts.update_one(
                    {"_id": f"{user}/{snippet}"}, {"$inc": {"pulls": 1}}, upsert=True,
                )
            return text

    def get_pull_count(self, user: str, snippet: str, verifier: str) -> int | None:
        with _storage_access():
            publisher = self._db.publishers.find_one(
                {"_id": user, f"texts.{snippet}": {"$exists": True}}, {"owner_verifier": 1},
            )
            if publisher is None or not hmac.compare_digest(publisher["owner_verifier"], verifier):
                return None
            counter = self._db.pull_counts.find_one({"_id": f"{user}/{snippet}"}, {"pulls": 1})
            return counter["pulls"] if counter else 0

    def count_write_attempt(self) -> None:
        """Reserve a slot in the fixed UTC minute, shared by every worker."""
        now = int(time())
        minute = now // 60
        new_minute = {"$lt": [{"$ifNull": ["$minute", -1]}, minute]}
        increment = {"$min": [{"$add": ["$attempts", 1]}, self._write_limit]}
        with _storage_access():
            previous = self._db.counters.find_one_and_update(
                {"_id": "write_rate"},
                [{"$set": {
                    "minute": {"$max": ["$minute", minute]},
                    "attempts": {"$cond": [new_minute, 1, increment]},
                }}],
                upsert=True,
            )
        if previous and previous["minute"] >= minute and previous["attempts"] >= self._write_limit:
            raise WriteLimitReached((previous["minute"] + 1) * 60 - now)

    def save_text(self, user: str, snippet: str, verifier: str, text: str) -> bool:
        """Atomically save a snippet and account for its storage. Return True on creation."""
        def write(session: ClientSession) -> bool:
            existing = self._db.publishers.find_one(
                {"_id": user},
                {"owner_verifier": 1, "size": {"$bsonSize": "$$ROOT"},
                 "old_text": {"$getField": {"input": "$texts", "field": snippet}}},
                session=session,
            )
            new_field = {snippet: text}
            if existing is None:
                document = {"_id": user, "owner_verifier": verifier, "texts": new_field}
                growth = len(BSON.encode(document))
                created = True
            else:
                if not hmac.compare_digest(existing["owner_verifier"], verifier):
                    raise UsernameTaken("That username is taken.")
                created = "old_text" not in existing
                old_field = {} if created else {snippet: existing["old_text"]}
                growth = len(BSON.encode(new_field)) - len(BSON.encode(old_field))
                if existing["size"] + growth > MAX_PUBLISHER_BYTES:
                    raise StorageFull("This publisher's storage is full.")

            if growth:
                total = self._db.counters.find_one_and_update(
                    {"_id": "storage"}, {"$inc": {"used_bytes": growth}},
                    upsert=True, return_document=ReturnDocument.AFTER, session=session,
                )
                assert total is not None  # Upsert with AFTER returns the new counter.
                if growth > 0 and total["used_bytes"] > self._storage_budget:
                    raise StorageFull("The service's storage is full.")

            if existing is None:
                self._db.publishers.insert_one(document, session=session)
            else:
                self._db.publishers.update_one(
                    {"_id": user, "owner_verifier": verifier},
                    {"$set": {f"texts.{snippet}": text}}, session=session,
                )
            return created

        options = (ReadConcern("snapshot"), WriteConcern("majority"))
        with _storage_access(), timeout(8), self._db.client.start_session() as session:
            try:
                return session.with_transaction(write, *options)
            except DuplicateKeyError:
                # Concurrent first inserts can produce E11000 instead of a transient
                # transaction label. A fresh snapshot observes the winner and its key.
                return session.with_transaction(write, *options)
