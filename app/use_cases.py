"""Memory use cases driven by a store port, independent of HTTP and SQLite."""
from __future__ import annotations

from typing import Any

from . import domain
from .ports import MemoryStorePort


class MemoryUseCase:
    def __init__(self, store: MemoryStorePort):
        self.store = store

    def create(self, form: dict[str, Any]) -> dict[str, Any]:
        records = self.store.list(domain.KIND, limit=500)
        result = domain.create(form, existing=records)
        item = self.store.save(domain.KIND, form, result)
        target_id = str(result.get("supersedes_id") or "")
        if target_id:
            target = self.store.get(target_id)
            if target and target.get("kind") == domain.KIND and target["result"].get("status") != "superseded":
                self.store.supersede(target_id, item["id"], expected_version=int(target["version"]))
        return self.store.get(item["id"]) or item

    def resolve(self, rid: str, form: dict[str, Any]) -> dict[str, Any]:
        item = self.store.get(rid)
        if not item or item.get("kind") != domain.KIND:
            raise ValueError("记忆不存在")
        if item["result"].get("status") != "conflict":
            raise ValueError("这条记忆当前不在冲突状态")
        conflict_with = str(item["result"].get("conflict_with") or "")
        result = domain.act(item, "resolve", form)
        updated = self.store.update_result(rid, result, expected_version=int(item["version"]))
        choice = str(form.get("choice", "")).strip() or str(form.get("note", "")).strip() or "keep_new"
        if choice == "keep_new" and conflict_with:
            target = self.store.get(conflict_with)
            if target and target.get("kind") == domain.KIND and target["result"].get("status") != "superseded":
                self.store.supersede(conflict_with, rid, expected_version=int(target["version"]))
        return self.store.get(updated["id"]) or updated

    def save_memo(self, rid: str, form: dict[str, Any]) -> dict[str, Any]:
        item = self.store.get(rid)
        if not item or item.get("kind") != domain.KIND:
            raise ValueError("记忆不存在")
        return self.store.save_memo(rid, str(form.get("memo", "")), expected_version=int(item["version"]))
