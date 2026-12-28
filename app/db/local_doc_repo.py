"""Local JSON document repository mirroring MongoDB collections for offline execution."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class LocalDocRepo:
    """File-backed BSON/JSON store matching MongoRepo API and query semantics."""

    def __init__(self, doc_dir: Path | str) -> None:
        self.doc_dir = Path(doc_dir)
        self.doc_dir.mkdir(parents=True, exist_ok=True)
        self.files = {
            "call_transcripts": self.doc_dir / "call_transcripts.json",
            "extracted_details": self.doc_dir / "extracted_details.json",
            "agent_decision_logs": self.doc_dir / "agent_decision_logs.json",
        }

    def reset_collections(self) -> None:
        for path in self.files.values():
            path.write_text("[]", encoding="utf-8")

    def _read(self, col: str) -> list[dict[str, Any]]:
        path = self.files[col]
        if not path.exists():
            return []
        return json.loads(path.read_text(encoding="utf-8"))

    def _append(self, col: str, doc: dict[str, Any]) -> str:
        items = self._read(col)
        oid = uuid.uuid4().hex[:24]
        payload = {"_id": oid, **doc, "created_at": datetime.now(timezone.utc).isoformat()}
        items.append(payload)
        self.files[col].write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
        return oid

    def save_call_transcript(self, doc: dict[str, Any]) -> str:
        return self._append("call_transcripts", doc)

    def save_extracted_details(self, doc: dict[str, Any]) -> str:
        return self._append("extracted_details", doc)

    def save_decision_log(self, doc: dict[str, Any]) -> str:
        return self._append("agent_decision_logs", doc)

    def find_human_handoff_cases(self) -> list[dict[str, Any]]:
        docs = [d for d in self._read("agent_decision_logs") if d.get("escalate_to_human") is True]
        docs.sort(key=lambda d: d.get("created_at", ""), reverse=True)
        return docs

    def list_all_decision_logs(self) -> list[dict[str, Any]]:
        docs = self._read("agent_decision_logs")
        docs.sort(key=lambda d: d.get("visit_id", ""))
        return docs

    def get_sample_document(self, visit_id: str) -> dict[str, Any] | None:
        for d in self._read("agent_decision_logs"):
            if d.get("visit_id") == visit_id:
                return d
        return None
