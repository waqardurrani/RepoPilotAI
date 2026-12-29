"""Optional MongoDB Atlas persistence; session memory remains the default."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


class MongoMemoryStore:
    def __init__(self, uri: str | None, database: str = "repopilot", collection: str = "history"):
        self.collection = None
        self.error = None
        if not uri:
            return
        try:
            from pymongo import MongoClient
            client = MongoClient(uri, serverSelectionTimeoutMS=2500)
            client.admin.command("ping")
            self.collection = client[database][collection]
        except Exception as exc:  # optional integration must never block the app
            self.error = str(exc)

    @property
    def available(self) -> bool:
        return self.collection is not None

    def save(self, user_key: str, repository_url: str, info: dict[str, Any]) -> None:
        if not self.collection:
            return
        self.collection.insert_one({
            "user_key": user_key,
            "repository_url": repository_url,
            "repository": info,
            "created_at": datetime.now(timezone.utc),
        })

    def recent(self, user_key: str, limit: int = 10) -> list[dict[str, Any]]:
        if not self.collection:
            return []
        cursor = self.collection.find({"user_key": user_key}, {"_id": 0}).sort("created_at", -1).limit(limit)
        return list(cursor)
