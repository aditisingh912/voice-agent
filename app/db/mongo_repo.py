"""MongoDB repository implementation using pymongo."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

try:
    from pymongo import DESCENDING, MongoClient

    PYMONGO_AVAILABLE = True
except ImportError:
    PYMONGO_AVAILABLE = False
    DESCENDING = -1


class MongoRepo:
    """MongoDB document store for call transcripts, extracted JSON, and agent decision logs."""

    def __init__(self, uri: str, db_name: str) -> None:
        if not PYMONGO_AVAILABLE:
            raise RuntimeError("pymongo package is not installed. Run `pip install pymongo`.")
        self.client: Any = MongoClient(uri)
        self.db = self.client[db_name]
        self.transcripts = self.db["call_transcripts"]
        self.extracted = self.db["extracted_details"]
        self.decisions = self.db["agent_decision_logs"]

    def reset_collections(self) -> None:
        self.transcripts.delete_many({})
        self.extracted.delete_many({})
        self.decisions.delete_many({})
        self.decisions.create_index([("escalate_to_human", 1), ("created_at", DESCENDING)])
        self.transcripts.create_index([("visit_id", 1)])
        self.extracted.create_index([("visit_id", 1)])

    def save_call_transcript(self, doc: dict[str, Any]) -> str:
        payload = {**doc, "created_at": datetime.now(timezone.utc).isoformat()}
        res = self.transcripts.insert_one(payload)
        return str(res.inserted_id)

    def save_extracted_details(self, doc: dict[str, Any]) -> str:
        payload = {**doc, "created_at": datetime.now(timezone.utc).isoformat()}
        res = self.extracted.insert_one(payload)
        return str(res.inserted_id)

    def save_decision_log(self, doc: dict[str, Any]) -> str:
        payload = {**doc, "created_at": datetime.now(timezone.utc).isoformat()}
        res = self.decisions.insert_one(payload)
        return str(res.inserted_id)

    def find_human_handoff_cases(self) -> list[dict[str, Any]]:
        """Equivalent MongoDB query: db.agent_decision_logs.find({'escalate_to_human': true}).sort({'created_at': -1})"""
        cursor = self.decisions.find({"escalate_to_human": True}).sort("created_at", DESCENDING)
        results: list[dict[str, Any]] = []
        for doc in cursor:
            doc["_id"] = str(doc["_id"])
            results.append(doc)
        return results

    def list_all_decision_logs(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for doc in self.decisions.find({}).sort("visit_id", 1):
            doc["_id"] = str(doc["_id"])
            results.append(doc)
        return results

    def get_sample_document(self, visit_id: str) -> dict[str, Any] | None:
        doc = self.decisions.find_one({"visit_id": visit_id})
        if doc:
            doc["_id"] = str(doc["_id"])
        return doc
