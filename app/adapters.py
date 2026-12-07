"""Concrete adapters for the ports declared in :mod:`app.ports`."""
from __future__ import annotations

from typing import Any

from . import model as model_module
from .model import ModelResult
from .store import Store


class SqliteMemoryStore:
    """Memory store adapter backed by the local SQLite :class:`Store`."""

    def __init__(self, store: Store):
        self._store = store

    def save(self, kind: str, payload: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        return self._store.save(kind, payload, result)

    def create_memory(
        self,
        form: dict[str, Any],
        *,
        expected_target_version: int | None = None,
    ) -> dict[str, Any]:
        return self._store.create_memory(form, expected_target_version=expected_target_version)

    def resolve_memory(
        self,
        rid: str,
        form: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        return self._store.resolve_memory(rid, form, expected_version=expected_version)

    def get(self, rid: str) -> dict[str, Any] | None:
        return self._store.get(rid)

    def list(self, kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        return self._store.list(kind, limit)

    def context_records(self) -> list[dict[str, Any]]:
        return self._store.context_records()

    def update_result(self, rid: str, result: dict[str, Any], *, expected_version: int) -> dict[str, Any]:
        return self._store.update_result(rid, result, expected_version=expected_version)

    def supersede(self, rid: str, new_id: str, *, expected_version: int) -> dict[str, Any]:
        return self._store.supersede(rid, new_id, expected_version=expected_version)

    def save_memo(self, rid: str, memo: str, *, expected_version: int) -> dict[str, Any]:
        return self._store.save_memo(rid, memo, expected_version=expected_version)


class HttpModelGateway:
    """OpenAI-compatible HTTP model adapter; only called after confirmation."""

    def complete(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        timeout: float,
    ) -> ModelResult:
        return model_module.complete(
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            timeout=timeout,
        )
