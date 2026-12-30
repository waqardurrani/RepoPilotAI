"""Session-first conversation memory with optional MongoDB Atlas persistence."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from pymongo import MongoClient
from pymongo.errors import (AuthenticationFailure, ConfigurationError,
                            OperationFailure, ServerSelectionTimeoutError, PyMongoError)


class MemoryStore:
    def __init__(self, uri: str | None = None, database_name: str = "repopilot", collection: Any = None):
        self.client = None
        self.db = None
        self.collection = collection
        self.diagnostic = "Session memory active; MongoDB is not configured."
        if uri:
            self._connect(uri, database_name)

    def _connect(self, uri: str, database_name: str) -> None:
        try:
            parsed = urlparse(uri)
            if parsed.scheme not in {"mongodb", "mongodb+srv"} or not parsed.hostname:
                raise ConfigurationError("The MongoDB URI format is invalid.")
            self.client = MongoClient(uri, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000)
            self.client.admin.command("ping")
            self.db = self.client[database_name]
            if self.collection is None:
                self.collection = self.db["conversations"]
            self.diagnostic = "MongoDB Atlas connected and ping succeeded."
        except AuthenticationFailure:
            self.diagnostic = "MongoDB authentication failed. Use a Database Access user and verify its password."
            self._close()
        except ServerSelectionTimeoutError as exc:
            if "dns" in str(exc).lower() or "resolve" in str(exc).lower():
                self.diagnostic = "MongoDB DNS lookup failed. Verify the cluster hostname and network/DNS access."
            else:
                self.diagnostic = "MongoDB server selection timed out. Check cluster status and Atlas Network Access."
            self._close()
        except ConfigurationError:
            self.diagnostic = "MongoDB URI is invalid or unsupported. Check the connection string format."
            self._close()
        except OperationFailure:
            self.diagnostic = "MongoDB operation was rejected. Check database permissions for the configured user."
            self._close()
        except PyMongoError:
            self.diagnostic = "MongoDB connection failed. Check cluster availability, network access, and URI settings."
            self._close()
        except Exception:
            self.diagnostic = "MongoDB configuration could not be validated. The app will continue with session memory."
            self._close()

    def _close(self) -> None:
        if self.client is not None:
            self.client.close()
        self.client = None
        self.db = None
        self.collection = None

    @property
    def connected(self) -> bool:
        return self.collection is not None

    def save_message(self, session_id: str, repository: str, role: str, content: str) -> bool:
        if self.collection is None:
            return False
        try:
            self.collection.insert_one({
                "session_id": session_id, "repository": repository, "role": role,
                "content": content, "created_at": datetime.now(timezone.utc),
            })
            return True
        except PyMongoError:
            self.diagnostic = "MongoDB write failed; this conversation remains available in session memory."
            return False

    def recent_messages(self, session_id: str, repository: str, limit: int = 8) -> list[dict[str, str]]:
        if self.collection is None:
            return []
        try:
            rows = self.collection.find(
                {"session_id": session_id, "repository": repository},
                {"_id": 0, "role": 1, "content": 1},
            ).sort("created_at", -1).limit(limit)
            return [{"role": r.get("role", "user"), "content": r.get("content", "")} for r in reversed(list(rows))]
        except PyMongoError:
            self.diagnostic = "MongoDB read failed; using the current session's conversation history."
            return []
