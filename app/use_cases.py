"""Memory use cases driven by a store port, independent of HTTP and SQLite."""
from __future__ import annotations

from typing import Any

from . import domain
from .ports import MemoryStorePort


class MemoryUseCase:
    def __init__(self, store: MemoryStorePort):
        self.store = store

    def create(self, form: dict[str, Any]) -> dict[str, Any]:
        target_id = str(form.get("supersedes_id", "")).strip()
        target = self.store.get(target_id) if target_id else None
        expected = int(target["version"]) if target else None
        return self.store.create_memory(form, expected_target_version=expected)

    def resolve(self, rid: str, form: dict[str, Any]) -> dict[str, Any]:
        item = self.store.get(rid)
        if not item or item.get("kind") != domain.KIND:
            raise ValueError("记忆不存在")
        if item["result"].get("status") != "conflict":
            raise ValueError("这条记忆当前不在冲突状态")
        return self.store.resolve_memory(rid, form, expected_version=int(item["version"]))

    def save_memo(self, rid: str, form: dict[str, Any]) -> dict[str, Any]:
        item = self.store.get(rid)
        if not item or item.get("kind") != domain.KIND:
            raise ValueError("记忆不存在")
        return self.store.save_memo(rid, str(form.get("memo", "")), expected_version=int(item["version"]))
