"""Small, explicit ports for the memory store and model gateway."""
from __future__ import annotations

from typing import Any, Protocol

from .model import ModelResult


class MemoryStorePort(Protocol):
    def save(self, kind: str, payload: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]: ...

    def create_memory(
        self,
        form: dict[str, Any],
        *,
        expected_target_version: int | None = None,
    ) -> dict[str, Any]: ...

    def resolve_memory(
        self,
        rid: str,
        form: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]: ...

    def get(self, rid: str) -> dict[str, Any] | None: ...

    def list(self, kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]: ...

    def context_records(self) -> list[dict[str, Any]]: ...

    def update_result(self, rid: str, result: dict[str, Any], *, expected_version: int) -> dict[str, Any]: ...

    def supersede(self, rid: str, new_id: str, *, expected_version: int) -> dict[str, Any]: ...

    def save_memo(self, rid: str, memo: str, *, expected_version: int) -> dict[str, Any]: ...


class ModelGatewayPort(Protocol):
    def complete(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        timeout: float,
    ) -> ModelResult: ...
