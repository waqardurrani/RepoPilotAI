"""Optional MongoDB Atlas persistence with actionable, credential-safe diagnostics."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from pymongo import MongoClient
from pymongo.errors import (
    ConfigurationError,
    InvalidURI,
    OperationFailure,
    PyMongoError,
    ServerSelectionTimeoutError,
)


def _diagnose_mongo_error(exc: Exception) -> str:
    """Return useful troubleshooting guidance without echoing the supplied URI."""
    message = str(exc).lower()

    if isinstance(exc, (InvalidURI, ConfigurationError, ValueError)):
        return (
            "MongoDB URI configuration error. Copy the standard Atlas Driver URI "
            "(mongodb+srv://...), replace the username and password, and URL-encode "
            "special characters in the password."
        )

    if isinstance(exc, OperationFailure):
        if getattr(exc, "code", None) in (18, 8000) or "authentication failed" in message:
            return (
                "MongoDB authentication failed. Check the Database Access username and password "
                "(not your Atlas website login). URL-encode special characters in the password."
            )
        return f"MongoDB rejected the operation (code {getattr(exc, 'code', 'unknown')}). Check the database user's permissions."

    if isinstance(exc, ServerSelectionTimeoutError):
        dns_markers = ("dns", "querysrv", "nxdomain", "name or service not known", "temporary failure in name resolution")
        if any(marker in message for marker in dns_markers):
            return (
                "Atlas SRV/DNS lookup failed. Re-copy the standard mongodb+srv URI from Atlas, "
                "check the cluster hostname, and ensure the hosting environment can resolve DNS."
            )
        return (
            "Could not reach the Atlas cluster before the connection timeout. Check that the "
            "cluster is running (not paused), the Atlas Network Access list allows the app's "
            "outbound IP, and the cluster hostname is correct. For a temporary Streamlit Cloud "
            "test, Atlas 0.0.0.0/0 permits all IPv4 addresses; restrict it again if possible."
        )

    if isinstance(exc, PyMongoError):
        return f"MongoDB driver error ({type(exc).__name__}). Check Atlas connectivity, database user permissions, and URI options."

    return f"MongoDB connection error ({type(exc).__name__}). Check the Atlas URI and network settings."


class MongoMemoryStore:
    def __init__(self, uri: str | None, database: str = "repopilot", collection: str = "history"):
        self.collection = None
        self.client = None
        self.error = None
        self.error_detail = None

        if not uri or not uri.strip():
            return

        cleaned_uri = uri.strip()
        try:
            parsed = urlsplit(cleaned_uri)
            if parsed.scheme not in {"mongodb", "mongodb+srv"}:
                raise InvalidURI("URI must start with mongodb:// or mongodb+srv://")
            if not parsed.netloc or "@" not in parsed.netloc:
                raise InvalidURI("URI must include the Atlas cluster host and database credentials")

            self.client = MongoClient(
                cleaned_uri,
                serverSelectionTimeoutMS=10000,
                connectTimeoutMS=10000,
                socketTimeoutMS=10000,
                appname="RepoPilotAI",
            )
            self.client.admin.command("ping")
            self.collection = self.client[database][collection]
        except Exception as exc:  # optional integration must never block the app
            self.error = _diagnose_mongo_error(exc)
            self.error_detail = type(exc).__name__
            if self.client is not None:
                self.client.close()
                self.client = None

    @property
    def available(self) -> bool:
        return self.collection is not None

    def save(self, user_key: str, repository_url: str, info: dict[str, Any]) -> None:
        if self.collection is None:
            return
        try:
            self.collection.insert_one({
                "user_key": user_key,
                "repository_url": repository_url,
                "repository": info,
                "created_at": datetime.now(timezone.utc),
            })
        except PyMongoError as exc:
            self.error = _diagnose_mongo_error(exc)
            self.error_detail = type(exc).__name__

    def recent(self, user_key: str, limit: int = 10) -> list[dict[str, Any]]:
        if self.collection is None:
            return []
        try:
            cursor = self.collection.find(
                {"user_key": user_key}, {"_id": 0}
            ).sort("created_at", -1).limit(limit)
            return list(cursor)
        except PyMongoError as exc:
            self.error = _diagnose_mongo_error(exc)
            self.error_detail = type(exc).__name__
            return []
