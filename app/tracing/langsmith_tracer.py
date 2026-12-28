"""LangSmith integration with @traceable / RunTree plus local RunTree export for auditability."""

from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, TypeVar

from app.config import Settings

F = TypeVar("F", bound=Callable[..., Any])

try:
    from langsmith import Client as LangSmithClient
    from langsmith import traceable

    LANGSMITH_AVAILABLE = True
except ImportError:
    LANGSMITH_AVAILABLE = False

    def traceable(*args: Any, **kwargs: Any) -> Callable[[F], F]:  # type: ignore[misc]
        def decorator(fn: F) -> F:
            return fn

        return decorator


def configure_langsmith_env(settings: Settings) -> bool:
    """Configure environment variables expected by LangChain & LangSmith SDK."""
    if settings.langchain_tracing_v2 and settings.langchain_api_key:
        os.environ["LANGCHAIN_TRACING_V2"] = "true"
        os.environ["LANGCHAIN_API_KEY"] = settings.langchain_api_key
        os.environ["LANGCHAIN_PROJECT"] = settings.langchain_project
        os.environ["LANGCHAIN_ENDPOINT"] = settings.langchain_endpoint
        return True
    return False


class LocalTraceRecorder:
    """Records LangSmith-compatible RunTree JSON spans for every workflow run."""

    def __init__(self, project_name: str = "voice-repair-agent-demo") -> None:
        self.project_name = project_name

    def start_run(self, name: str, inputs: dict[str, Any], run_type: str = "chain") -> dict[str, Any]:
        run_id = str(uuid.uuid4())
        return {
            "id": run_id,
            "trace_id": run_id,
            "name": name,
            "run_type": run_type,
            "project_name": self.project_name,
            "start_time": datetime.now(timezone.utc).isoformat(),
            "end_time": None,
            "status": "running",
            "inputs": inputs,
            "outputs": None,
            "error": None,
            "child_runs": [],
        }

    @contextmanager
    def span(
        self, parent_run: dict[str, Any], name: str, inputs: dict[str, Any], run_type: str = "chain"
    ) -> Iterator[dict[str, Any]]:
        child = {
            "id": str(uuid.uuid4()),
            "trace_id": parent_run["trace_id"],
            "parent_run_id": parent_run["id"],
            "name": name,
            "run_type": run_type,
            "start_time": datetime.now(timezone.utc).isoformat(),
            "end_time": None,
            "status": "running",
            "inputs": inputs,
            "outputs": None,
            "error": None,
        }
        try:
            yield child
            child["status"] = "success"
        except Exception as exc:
            child["status"] = "error"
            child["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            child["end_time"] = datetime.now(timezone.utc).isoformat()
            parent_run["child_runs"].append(child)

    def finish_run(
        self,
        run: dict[str, Any],
        outputs: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        run["end_time"] = datetime.now(timezone.utc).isoformat()
        run["outputs"] = outputs
        run["error"] = error
        run["status"] = "error" if error else "success"
        return run

    def get_langsmith_url(self, run_id: str, settings: Settings) -> str | None:
        if not (LANGSMITH_AVAILABLE and settings.langchain_tracing_v2 and settings.langchain_api_key):
            return None
        try:
            client = LangSmithClient(api_key=settings.langchain_api_key, api_url=settings.langchain_endpoint)
            run = client.read_run(run_id)
            return getattr(run, "url", None)
        except Exception:
            return None
