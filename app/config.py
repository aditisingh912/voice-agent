"""Application configuration with safe environment loading."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    agent_mode: str
    google_api_key: str
    gemini_model: str
    langchain_tracing_v2: bool
    langchain_api_key: str
    langchain_project: str
    langchain_endpoint: str
    postgres_dsn: str
    mongo_uri: str
    mongo_db: str
    sqlite_path: Path
    local_doc_dir: Path
    default_visit_date: str

    @classmethod
    def from_env(cls) -> "Settings":
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        return cls(
            agent_mode=os.getenv("AGENT_MODE", "local").lower(),
            google_api_key=os.getenv("GOOGLE_API_KEY", ""),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            langchain_tracing_v2=os.getenv("LANGCHAIN_TRACING_V2", "false").lower() == "true",
            langchain_api_key=os.getenv("LANGSMITH_API_KEY", os.getenv("LANGCHAIN_API_KEY", "")),
            langchain_project=os.getenv("LANGCHAIN_PROJECT", "voice-repair-agent-demo"),
            langchain_endpoint=os.getenv("LANGCHAIN_ENDPOINT", "https://api.smith.langchain.com"),
            postgres_dsn=os.getenv(
                "POSTGRES_DSN",
                "postgresql://repair_user:repair_pass@localhost:5432/repair_ops",
            ),
            mongo_uri=os.getenv(
                "MONGO_URI",
                "mongodb://repair_user:repair_pass@localhost:27017/?authSource=admin",
            ),
            mongo_db=os.getenv("MONGO_DB", "repair_logs"),
            sqlite_path=Path(
                os.getenv("SQLITE_PATH", str(PROJECT_ROOT / "runtime_data" / "repair_ops.db"))
            ),
            local_doc_dir=Path(
                os.getenv("LOCAL_DOC_DIR", str(PROJECT_ROOT / "runtime_data" / "mongo_docs"))
            ),
            default_visit_date=os.getenv("VISIT_DATE", tomorrow),
        )
