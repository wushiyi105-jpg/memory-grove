from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import migrations, security

DEFAULT_SETTINGS = {
    "mode": "local",
    "base_url": "https://api.openai.com/v1",
    "model_name": "gpt-4o-mini",
    "timeout_seconds": 20,
    "max_output_tokens": 900,
    "daily_limit": 20,
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(value: Any) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _as_int(value: Any, label: str, low: int, high: int) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须是整数") from exc
    if not low <= parsed <= high:
        raise ValueError(f"{label}必须在 {low} 到 {high} 之间")
    return parsed


def _public(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["payload"] = json.loads(data["payload"])
    data["result"] = json.loads(data["result"])
    data["version"] = int(data.get("version") or 0)
    return data


class Store:
    def __init__(self, path: str | Path | None = None):
        configured = path or os.environ.get("APP_DB", "data/app.db")
        self.path = Path(configured)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.key_path = self.path.parent / ".memory-grove.key"
        self._init()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        conn = self._conn()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init(self) -> None:
        with self._db() as conn:
            migrations.migrate(conn)
            conn.commit()

    # ---- records ---------------------------------------------------------
    def save(self, kind: str, payload: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        rid = uuid.uuid4().hex[:12]
        now = _now()
        with self._db() as conn:
            conn.execute(
                "INSERT INTO records (id, kind, payload, result, created_at, updated_at, version) "
                "VALUES (?, ?, ?, ?, ?, ?, 0)",
                (rid, kind, json.dumps(payload, ensure_ascii=False), json.dumps(result, ensure_ascii=False), now, now),
            )
            conn.commit()
        return self.get(rid)

    def update_result(
        self,
        rid: str,
        result: dict[str, Any],
        *,
        expected_version: int,
    ) -> dict[str, Any]:
        with self._db() as conn:
            self._write_record_result(conn, rid, result, expected_version=expected_version)
            conn.commit()
        return self.get(rid)

    def _write_record_result(
        self,
        conn: sqlite3.Connection,
        rid: str,
        result: dict[str, Any],
        *,
        expected_version: int,
    ) -> None:
        cursor = conn.execute(
            "UPDATE records SET result = ?, updated_at = ?, version = version + 1 "
            "WHERE id = ? AND version = ?",
            (json.dumps(result, ensure_ascii=False), _now(), rid, expected_version),
        )
        if cursor.rowcount != 1:
            raise ValueError("记忆在提交前发生变化，请刷新后重试")

    def _records_in_conn(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        from . import domain

        rows = conn.execute("SELECT * FROM records WHERE kind = ? ORDER BY id", (domain.KIND,)).fetchall()
        return [_public(row) for row in rows]

    def context_records(self) -> list[dict[str, Any]]:
        """Return the complete memory set used by preview, tools, and confirmation.

        UI lists intentionally keep their pagination cap, but AI context must never
        silently drop records beyond that cap: a truncated preview digest would
        make every later claim stale once the database exceeds 500 memories.
        """
        from . import domain

        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM records WHERE kind = ? ORDER BY id",
                (domain.KIND,),
            ).fetchall()
        return [_public(row) for row in rows]

    def create_memory(
        self,
        form: dict[str, Any],
        *,
        expected_target_version: int | None = None,
    ) -> dict[str, Any]:
        """Create a fact and reconcile every affected record in one transaction."""
        from . import domain

        conn = self._conn()
        new_id = uuid.uuid4().hex[:12]
        try:
            conn.execute("BEGIN IMMEDIATE")
            records = self._records_in_conn(conn)
            target_id = str(form.get("supersedes_id", "")).strip()
            target = next((item for item in records if item.get("id") == target_id), None) if target_id else None
            if target_id and not target:
                raise ValueError("要替代的记忆不存在")
            if target:
                if expected_target_version is not None and int(target["version"]) != int(expected_target_version):
                    raise ValueError("目标记忆在提交前发生变化，请刷新后重试")
                if target.get("payload", {}).get("subject") != str(form.get("subject", "")).strip():
                    raise ValueError("只能替代同一记忆主题的事实")
                if target["result"].get("status") == "superseded":
                    raise ValueError("目标记忆已经被替代")

            result = domain.create(form, existing=records)
            payload = {
                "subject": result["subject"],
                "fact": result["fact"],
                "source": result["source"],
                "valid_until": result["valid_until"],
                "supersedes_id": result["supersedes_id"],
            }
            new_item = {
                "id": new_id,
                "kind": domain.KIND,
                "payload": payload,
                "result": result,
                "created_at": _now(),
                "updated_at": _now(),
                "version": 0,
            }
            if target:
                superseded = domain.superseded_result(target, new_id)
                self._write_record_result(conn, target["id"], superseded, expected_version=int(target["version"]))
                target = {**target, "result": superseded, "version": int(target["version"]) + 1}
                records = [target if item["id"] == target["id"] else item for item in records]
            working = records + [new_item]
            changes = domain.reconcile(working)
            for change in changes:
                if change["id"] == new_id:
                    new_item["result"] = change["result"]
                    continue
                current = next(item for item in records if item["id"] == change["id"])
                self._write_record_result(
                    conn,
                    change["id"],
                    change["result"],
                    expected_version=int(current["version"]),
                )
            conn.execute(
                "INSERT INTO records (id, kind, payload, result, created_at, updated_at, version) "
                "VALUES (?, ?, ?, ?, ?, ?, 0)",
                (
                    new_id,
                    domain.KIND,
                    json.dumps(payload, ensure_ascii=False),
                    json.dumps(new_item["result"], ensure_ascii=False),
                    new_item["created_at"],
                    new_item["updated_at"],
                ),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        item = self.get(new_id)
        if not item:
            raise ValueError("记忆写入失败")
        return item

    def resolve_memory(
        self,
        rid: str,
        form: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        """Resolve one conflict and reconcile the remaining subject atomically."""
        from . import domain

        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            records = self._records_in_conn(conn)
            current = next((item for item in records if item.get("id") == rid), None)
            if not current:
                raise ValueError("记忆不存在")
            if expected_version is not None and int(current["version"]) != int(expected_version):
                raise ValueError("记忆在提交前发生变化，请刷新后重试")
            if current["result"].get("status") != "conflict":
                raise ValueError("这条记忆当前不在冲突状态")
            domain.assert_model_review_current(
                current["result"],
                record_version=int(current["version"]),
                context_digest=domain.context_digest(records),
            )
            choice = str(form.get("choice", "")).strip() or str(form.get("note", "")).strip() or "keep_new"
            result = domain.act(current, "resolve", form)
            target_id = str(result.get("resolution", {}).get("target_id", "") or "")
            if choice == "keep_new" and target_id:
                target = next((item for item in records if item.get("id") == target_id), None)
                if not target:
                    raise ValueError("冲突对象不存在")
                if target["result"].get("status") == "superseded":
                    raise ValueError("冲突对象已经被替代")
                superseded = domain.superseded_result(target, rid)
                self._write_record_result(conn, target["id"], superseded, expected_version=int(target["version"]))
                target = {**target, "result": superseded, "version": int(target["version"]) + 1}
                records = [target if item["id"] == target["id"] else item for item in records]
            current = {**current, "result": result, "version": int(current["version"]) + 1}
            records = [current if item["id"] == rid else item for item in records]
            changes = domain.reconcile(records)
            for change in changes:
                if change["id"] == rid:
                    result = change["result"]
                    continue
                stored = next(item for item in records if item["id"] == change["id"])
                self._write_record_result(
                    conn,
                    change["id"],
                    change["result"],
                    expected_version=int(stored["version"]),
                )
            self._write_record_result(conn, rid, result, expected_version=int(current["version"]) - 1)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        item = self.get(rid)
        if not item:
            raise ValueError("记忆不存在")
        return item


    def save_memo(self, rid: str, memo: str, *, expected_version: int) -> dict[str, Any]:
        from . import domain

        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM records WHERE id = ? AND kind = ?", (rid, domain.KIND)).fetchone()
            if not row:
                raise ValueError("记忆不存在")
            item = _public(row)
            if int(item["version"]) != expected_version:
                raise ValueError("记忆在提交前发生变化，请刷新后重试")
            result = domain.save_memo(item, {"memo": memo})
            cursor = conn.execute(
                "UPDATE records SET result = ?, updated_at = ?, version = version + 1 WHERE id = ? AND version = ?",
                (json.dumps(result, ensure_ascii=False), _now(), rid, expected_version),
            )
            if cursor.rowcount != 1:
                raise ValueError("记忆在提交前发生变化，请刷新后重试")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        updated = self.get(rid)
        if not updated:
            raise ValueError("记忆不存在")
        return updated

    def model_review_status(self, rid: str) -> tuple[bool, str]:
        from . import domain

        item = self.get(rid)
        if not item:
            raise ValueError("记忆不存在")
        return domain.model_review_status(
            item["result"],
            record_version=int(item["version"]),
            context_digest=domain.context_digest(self.context_records()),
        )

    def adopt_model_run(self, rid: str, run_id: str, *, expected_version: int) -> dict[str, Any]:
        """Atomically adopt a validated BYOK review pack into the record."""
        from . import domain

        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM records WHERE id = ? AND kind = ?", (rid, domain.KIND)).fetchone()
            if not row:
                raise ValueError("记忆不存在")
            item = _public(row)
            if int(item["version"]) != int(expected_version):
                raise ValueError("记忆在提交前发生变化，请刷新后重试")
            run_row = conn.execute("SELECT * FROM ai_runs WHERE id = ?", (run_id,)).fetchone()
            if not run_row:
                raise ValueError("AI 运行不存在")
            run = dict(run_row)
            if run["record_id"] != rid:
                raise ValueError("AI 运行不属于这条记忆")
            if run["provider"] != "byok":
                raise ValueError("本地规则运行不能作为正式模型复核")
            capability = run["capability"]
            if capability not in domain.MODEL_REVIEW_CAPABILITIES:
                raise ValueError("未知模型复核能力")
            run_input = json.loads(run["input"])
            run_output = json.loads(run["output"])
            pack = item["result"].get("model_review") if isinstance(item["result"].get("model_review"), dict) else {}
            entries = pack.get("entries") if isinstance(pack.get("entries"), dict) else {}
            existing = entries.get(capability) if isinstance(entries.get(capability), dict) else {}
            if existing.get("run_id") == run_id:
                return item
            if int(run_input.get("record_version", -1)) != int(item["version"]):
                raise ValueError("模型复核基于旧版记忆，请重新运行")
            current_context_digest = domain.context_digest(self._records_in_conn(conn))
            if not run_input.get("context_digest") or run_input.get("context_digest") != current_context_digest:
                raise ValueError("记忆集已变化，模型复核不能采纳")
            result = domain.adopt_model_output(
                item["result"],
                capability,
                run_output,
                run_id=run_id,
                model=str(run["model"]),
                created_at=str(run["created_at"]),
                expected_version=int(item["version"]),
                bound_version=int(item["version"]) + 1,
                context_digest=current_context_digest,
                valid_ids=[str(entry["id"]) for entry in self._records_in_conn(conn)],
            )
            self._write_record_result(conn, rid, result, expected_version=int(item["version"]))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        updated = self.get(rid)
        if not updated:
            raise ValueError("记忆不存在")
        return updated

    def get(self, rid: str) -> dict[str, Any] | None:
        with self._db() as conn:
            row = conn.execute("SELECT * FROM records WHERE id = ?", (rid,)).fetchone()
        return _public(row) if row else None

    def list(self, kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._db() as conn:
            if kind:
                rows = conn.execute(
                    "SELECT * FROM records WHERE kind = ? ORDER BY COALESCE(updated_at, created_at) DESC LIMIT ?",
                    (kind, max(1, min(limit, 500))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM records ORDER BY COALESCE(updated_at, created_at) DESC LIMIT ?",
                    (max(1, min(limit, 500)),),
                ).fetchall()
        return [_public(row) for row in rows]

    def dashboard(self) -> dict[str, int]:
        items = self.context_records()
        return {
            "total": len(items),
            "active": sum(1 for item in items if item["result"].get("status") == "active"),
            "conflicts": sum(1 for item in items if item["result"].get("status") == "conflict"),
            "expired": sum(1 for item in items if item["result"].get("status") == "expired"),
            "superseded": sum(1 for item in items if item["result"].get("status") == "superseded"),
        }

    def supersede(self, rid: str, new_id: str, *, expected_version: int) -> dict[str, Any]:
        from . import domain

        with self._db() as conn:
            row = conn.execute("SELECT * FROM records WHERE id = ? AND kind = ?", (rid, domain.KIND)).fetchone()
            if not row:
                raise ValueError("要替代的记忆不存在")
            item = _public(row)
            if int(item["version"]) != expected_version:
                raise ValueError("记忆在提交前发生变化，请刷新后重试")
            result = domain.superseded_result(item, new_id)
            cursor = conn.execute(
                "UPDATE records SET result = ?, updated_at = ?, version = version + 1 WHERE id = ? AND version = ?",
                (json.dumps(result, ensure_ascii=False), _now(), rid, expected_version),
            )
            if cursor.rowcount != 1:
                raise ValueError("记忆在提交前发生变化，请刷新后重试")
            conn.commit()
        updated = self.get(rid)
        if not updated:
            raise ValueError("要替代的记忆不存在")
        return updated

    # ---- settings --------------------------------------------------------
    def _settings_from_raw(self, raw: dict[str, str]) -> tuple[dict[str, Any], str]:
        values: dict[str, Any] = dict(DEFAULT_SETTINGS)
        for key in DEFAULT_SETTINGS:
            if key in raw:
                values[key] = raw[key]
        for key in ("timeout_seconds", "max_output_tokens", "daily_limit"):
            values[key] = int(values[key])
        values["settings_generation"] = int(raw.get("settings_generation", "0") or 0)
        ciphertext = raw.get("api_key_ciphertext", "")
        api_key = security.decrypt_secret(ciphertext, self.key_path) if ciphertext else ""
        values["api_key_saved"] = bool(ciphertext)
        values["api_key_fingerprint"] = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12] if ciphertext else ""
        return values, api_key

    def _settings_raw(self, conn: sqlite3.Connection | None = None) -> dict[str, str]:
        if conn is not None:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        else:
            with self._db() as own:
                rows = own.execute("SELECT key, value FROM settings").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def get_settings(self) -> dict[str, Any]:
        values, _ = self._settings_from_raw(self._settings_raw())
        return values

    def config_context(self) -> dict[str, Any]:
        raw = self._settings_raw()
        settings, api_key = self._settings_from_raw(raw)
        snapshot = self._config_snapshot_from_settings(settings)
        return {
            "settings": settings,
            "api_key": api_key,
            "config_snapshot": snapshot,
            "config_digest": _digest(snapshot),
        }

    def save_settings(
        self,
        values: dict[str, Any],
        *,
        api_key: str = "",
        clear_key: bool = False,
    ) -> dict[str, Any]:
        mode = str(values.get("mode", "local")).strip()
        if mode not in {"local", "byok"}:
            raise ValueError("模式只能是 local 或 byok")
        base_url = str(values.get("base_url", DEFAULT_SETTINGS["base_url"])).strip()
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("模型端点必须以 http:// 或 https:// 开头")
        model_name = str(values.get("model_name", DEFAULT_SETTINGS["model_name"])).strip()
        if len(model_name) > 120:
            raise ValueError("模型名不能超过 120 个字符")
        timeout_seconds = _as_int(values.get("timeout_seconds", 20), "超时", 1, 60)
        max_output_tokens = _as_int(values.get("max_output_tokens", 900), "输出 tokens", 64, 4000)
        daily_limit = _as_int(values.get("daily_limit", 20), "每日请求上限", 1, 200)
        if mode == "byok" and not model_name:
            raise ValueError("BYOK 模式必须填写模型名")
        with self._db() as conn:
            raw = self._settings_raw(conn)
            existing_key = bool(raw.get("api_key_ciphertext", ""))
            if mode == "byok" and (clear_key or not (existing_key or api_key.strip())):
                raise ValueError("BYOK 模式需要保存 API Key")
            generation = int(raw.get("settings_generation", "0") or 0) + 1
            updates: dict[str, str] = {
                "mode": mode,
                "base_url": base_url.rstrip("/"),
                "model_name": model_name,
                "timeout_seconds": str(timeout_seconds),
                "max_output_tokens": str(max_output_tokens),
                "daily_limit": str(daily_limit),
                "settings_generation": str(generation),
            }
            if clear_key:
                updates["api_key_ciphertext"] = ""
            elif api_key.strip():
                updates["api_key_ciphertext"] = security.encrypt_secret(api_key.strip(), self.key_path)
            for key, value in updates.items():
                conn.execute(
                    "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                    (key, value, _now()),
                )
            conn.commit()
        return self.get_settings()

    def get_api_key(self) -> str:
        values, api_key = self._settings_from_raw(self._settings_raw())
        return api_key if values["api_key_saved"] else ""

    def config_snapshot(self) -> dict[str, Any]:
        return self._config_snapshot_from_settings(self.get_settings())

    def _config_snapshot_from_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        return {
            "mode": settings["mode"],
            "base_url": settings["base_url"],
            "model_name": settings["model_name"],
            "timeout_seconds": settings["timeout_seconds"],
            "max_output_tokens": settings["max_output_tokens"],
            "daily_limit": settings["daily_limit"],
            "key_fingerprint": settings["api_key_fingerprint"],
            "settings_generation": settings["settings_generation"],
        }

    def config_digest(self) -> str:
        return _digest(self.config_snapshot())

    def key_fingerprint(self) -> str:
        return self.get_settings()["api_key_fingerprint"]

    def context_digest(self) -> str:
        from . import domain

        return domain.context_digest(self.context_records())

    def assert_claim_current(self, claimed: dict[str, Any]) -> None:
        conn = self._conn()
        try:
            self._assert_claim_current(conn, claimed)
        finally:
            conn.close()

    # ---- pending confirmations ------------------------------------------
    def _insert_pending(
        self,
        conn: sqlite3.Connection,
        *,
        rid: str,
        record_id: str,
        capability: str,
        payload: dict[str, Any],
        messages: list[dict[str, str]],
        preview: str,
        request: dict[str, Any],
        request_digest: str,
        config_digest: str,
        send_digest: str,
        request_snapshot: dict[str, Any],
        config_snapshot: dict[str, Any],
        record_version: int,
        step: int,
        tool_history: list[dict[str, Any]],
        previous_pending_id: str,
        ttl_seconds: int,
        context_digest: str,
    ) -> None:
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=ttl_seconds)
        conn.execute(
            "INSERT INTO ai_pending ("
            "id, record_id, capability, payload, messages, preview, request_json, provider, model, "
            "status, error, created_at, expires_at, request_digest, config_digest, send_digest, "
            "request_snapshot, config_snapshot, attempted_at, step, tool_history, record_version, "
            "previous_pending_id, claim_token, context_digest"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '', ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, '', ?)",
            (
                rid,
                record_id,
                capability,
                json.dumps(payload, ensure_ascii=False),
                json.dumps(messages, ensure_ascii=False),
                preview,
                json.dumps(request, ensure_ascii=False),
                "byok",
                request["model"],
                now.isoformat(timespec="seconds"),
                expires.isoformat(timespec="seconds"),
                request_digest,
                config_digest,
                send_digest,
                json.dumps(request_snapshot, ensure_ascii=False),
                json.dumps(config_snapshot, ensure_ascii=False),
                int(step),
                json.dumps(tool_history, ensure_ascii=False),
                int(record_version),
                previous_pending_id,
                context_digest,
            ),
        )

    def create_pending(
        self,
        *,
        record_id: str,
        capability: str,
        payload: dict[str, Any],
        messages: list[dict[str, str]],
        preview: str,
        request: dict[str, Any],
        request_digest: str,
        config_digest: str,
        send_digest: str,
        request_snapshot: dict[str, Any],
        config_snapshot: dict[str, Any],
        record_version: int = 0,
        step: int = 0,
        tool_history: list[dict[str, Any]] | None = None,
        previous_pending_id: str = "",
        ttl_seconds: int = 600,
        context_digest: str = "",
    ) -> dict[str, Any]:
        rid = uuid.uuid4().hex[:12]
        with self._db() as conn:
            self._insert_pending(
                conn,
                rid=rid,
                record_id=record_id,
                capability=capability,
                payload=payload,
                messages=messages,
                preview=preview,
                request=request,
                request_digest=request_digest,
                config_digest=config_digest,
                send_digest=send_digest,
                request_snapshot=request_snapshot,
                config_snapshot=config_snapshot,
                record_version=record_version,
                step=step,
                tool_history=tool_history or [],
                previous_pending_id=previous_pending_id,
                ttl_seconds=ttl_seconds,
                context_digest=context_digest,
            )
            conn.commit()
        return self.get_pending(rid, record_id)

    def get_pending(self, rid: str, record_id: str | None = None) -> dict[str, Any] | None:
        with self._db() as conn:
            if record_id:
                row = conn.execute(
                    "SELECT * FROM ai_pending WHERE id = ? AND record_id = ?", (rid, record_id)
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM ai_pending WHERE id = ?", (rid,)).fetchone()
        if not row:
            return None
        data = dict(row)
        for field in ("payload", "messages", "request_json", "request_snapshot", "config_snapshot", "tool_history"):
            data[field] = json.loads(data[field])
        data["step"] = int(data.get("step") or 0)
        data["record_version"] = int(data.get("record_version") or 0)
        return data

    def _mark_pending(self, conn: sqlite3.Connection, rid: str, status: str, error: str) -> None:
        conn.execute(
            "UPDATE ai_pending SET status=?, error=?, finished_at=?, claim_token='' WHERE id=?",
            (status, error[:1000], _now(), rid),
        )

    def remote_attempts_today(self) -> int:
        today = datetime.now(timezone.utc).date().isoformat()
        with self._db() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS count FROM ai_pending "
                "WHERE provider = 'byok' AND attempted_at IS NOT NULL AND substr(attempted_at, 1, 10) = ?",
                (today,),
            ).fetchone()
        return int(row["count"] if row else 0)

    def claim_pending(
        self,
        rid: str,
        record_id: str,
        *,
        request_digest: str,
        config_digest: str | None = None,
        send_digest: str,
        record_version: int | None = None,
        daily_limit: int | None = None,
    ) -> dict[str, Any]:
        """Atomically bind the pending request to the current config and record version."""
        from . import domain

        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM ai_pending WHERE id = ? AND record_id = ?", (rid, record_id)
            ).fetchone()
            if not row:
                raise ValueError("待确认请求不存在")
            if row["status"] != "pending":
                raise ValueError(f"待确认请求状态为 {row['status']}，不能重复确认")
            if row["expires_at"] < _now():
                self._mark_pending(conn, rid, "expired", "待确认请求已过期")
                conn.commit()
                raise ValueError("待确认请求已过期，请重新生成")
            record = conn.execute(
                "SELECT * FROM records WHERE id = ? AND kind = ?", (record_id, domain.KIND)
            ).fetchone()
            if not record:
                raise ValueError("记忆不存在")
            raw_settings = self._settings_raw(conn)
            settings, api_key = self._settings_from_raw(raw_settings)
            current_config = self._config_snapshot_from_settings(settings)
            current_config_digest = _digest(current_config)
            current_version = int(record["version"] or 0)
            pending_version = int(row["record_version"] or 0)
            try:
                pending_request = json.loads(row["request_json"])
                pending_messages = json.loads(row["messages"])
                pending_snapshot = json.loads(row["request_snapshot"])
                pending_config = json.loads(row["config_snapshot"])
            except (TypeError, json.JSONDecodeError) as exc:
                self._mark_pending(conn, rid, "stale", "待确认请求内容损坏")
                conn.commit()
                raise ValueError("待确认请求内容损坏，请重新生成") from exc
            if not isinstance(pending_request, dict) or not isinstance(pending_config, dict):
                self._mark_pending(conn, rid, "stale", "待确认请求结构损坏")
                conn.commit()
                raise ValueError("待确认请求结构损坏，请重新生成")
            from . import model as model_module

            reasons = []
            if row["request_digest"] != request_digest:
                reasons.append("记忆内容")
            if pending_snapshot != domain.snapshot(json.loads(record["result"])):
                reasons.append("记忆快照")
            current_context_digest = domain.context_digest(self._records_in_conn(conn))
            if not row["context_digest"] or row["context_digest"] != current_context_digest:
                reasons.append("记忆集")
            if row["config_digest"] != current_config_digest:
                reasons.append("模型配置或 Key")
            if config_digest is not None and config_digest != current_config_digest:
                reasons.append("确认时配置")
            if pending_config != current_config:
                reasons.append("持久化配置快照")
            if pending_config.get("settings_generation") != settings["settings_generation"]:
                reasons.append("配置代际")
            if pending_config.get("key_fingerprint") != settings["api_key_fingerprint"]:
                reasons.append("Key 指纹")
            if row["send_digest"] != send_digest:
                reasons.append("发送内容")
            if row["send_digest"] != domain.digest(pending_messages):
                reasons.append("持久化发送内容")
            if pending_request.get("messages") != pending_messages:
                reasons.append("发送消息")
            if pending_request.get("endpoint") != model_module.endpoint(settings["base_url"]):
                reasons.append("目标端点")
            if pending_request.get("model") != settings["model_name"]:
                reasons.append("目标模型")
            try:
                request_max_tokens = int(pending_request.get("max_tokens"))
            except (TypeError, ValueError):
                reasons.append("输出上限")
            else:
                if request_max_tokens != int(settings["max_output_tokens"]):
                    reasons.append("输出上限")
            try:
                request_timeout = int(pending_request.get("timeout"))
            except (TypeError, ValueError):
                reasons.append("超时参数")
            else:
                if request_timeout != int(settings["timeout_seconds"]):
                    reasons.append("超时参数")
            if pending_version != current_version or current_version != int(record["version"]):
                reasons.append("记录版本")
            if record_version is not None and record_version != current_version:
                reasons.append("记录版本")
            if reasons:
                self._mark_pending(conn, rid, "stale", "确认前发生变化：" + "、".join(dict.fromkeys(reasons)))
                conn.commit()
                raise ValueError("记忆、配置或发送内容已变化，原确认作废")
            today = datetime.now(timezone.utc).date().isoformat()
            count = conn.execute(
                "SELECT COUNT(*) AS count FROM ai_pending "
                "WHERE provider='byok' AND attempted_at IS NOT NULL AND substr(attempted_at,1,10)=?",
                (today,),
            ).fetchone()["count"]
            limit = int(settings["daily_limit"] if daily_limit is None else daily_limit)
            if int(count) >= limit:
                raise ValueError("今日 BYOK 请求次数已达上限")
            now = _now()
            token = uuid.uuid4().hex
            cursor = conn.execute(
                "UPDATE ai_pending SET status='running', started_at=?, attempted_at=?, claim_token=? "
                "WHERE id=? AND status='pending'",
                (now, now, token, rid),
            )
            if cursor.rowcount != 1:
                raise ValueError("待确认请求已被其他确认领取")
            conn.commit()
            claimed = dict(row)
            claimed["status"] = "running"
            claimed["started_at"] = now
            claimed["attempted_at"] = now
            claimed["claim_token"] = token
            claimed["api_key"] = api_key
            claimed["settings"] = settings
            claimed["config_snapshot"] = current_config
            claimed["config_digest"] = current_config_digest
            claimed["record_version"] = pending_version
            for field in ("payload", "messages", "request_json", "request_snapshot", "tool_history"):
                claimed[field] = json.loads(claimed[field])
            claimed["step"] = int(claimed.get("step") or 0)
            return claimed
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _assert_claim_current(self, conn: sqlite3.Connection, claimed: dict[str, Any]) -> None:
        from . import domain

        row = conn.execute("SELECT * FROM ai_pending WHERE id=?", (claimed["id"],)).fetchone()
        if not row or row["status"] != "running" or row["claim_token"] != claimed["claim_token"]:
            raise ValueError("模型请求已被取消、重复确认或状态已变化")
        record = conn.execute(
            "SELECT * FROM records WHERE id=? AND kind=?", (claimed["record_id"], domain.KIND)
        ).fetchone()
        if not record:
            raise ValueError("记忆已不存在")
        raw_settings = self._settings_raw(conn)
        settings, _ = self._settings_from_raw(raw_settings)
        current_config_digest = _digest(self._config_snapshot_from_settings(settings))
        if current_config_digest != claimed["config_digest"]:
            raise ValueError("模型配置或 Key 在模型返回前发生变化，结果未写入")
        if int(record["version"] or 0) != int(claimed["record_version"]):
            raise ValueError("记忆在模型返回前发生变化，结果未写入")
        current_context_digest = domain.context_digest(self._records_in_conn(conn))
        if not claimed.get("context_digest") or claimed["context_digest"] != current_context_digest:
            raise ValueError("记忆集在模型返回前发生变化，结果未写入")

    def finish_pending(
        self,
        claimed: dict[str, Any],
        output: dict[str, Any],
        *,
        model: str,
        latency_ms: int,
        input_tokens: int,
        output_tokens: int,
        input_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._assert_claim_current(conn, claimed)
            except ValueError as exc:
                conn.execute(
                    "UPDATE ai_pending SET status='superseded', error=?, finished_at=?, claim_token='' "
                    "WHERE id=? AND status='running' AND claim_token=?",
                    (str(exc)[:1000], _now(), claimed["id"], claimed["claim_token"]),
                )
                conn.commit()
                raise
            run_id = uuid.uuid4().hex[:12]
            conn.execute(
                "INSERT INTO ai_runs (id, record_id, capability, input, output, provider, model, "
                "latency_ms, input_tokens, output_tokens, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'byok', ?, ?, ?, ?, ?)",
                (
                    run_id,
                    claimed["record_id"],
                    claimed["capability"],
                    json.dumps(input_data if input_data is not None else claimed["payload"], ensure_ascii=False),
                    json.dumps(output, ensure_ascii=False),
                    model,
                    max(0, latency_ms),
                    max(0, input_tokens),
                    max(0, output_tokens),
                    _now(),
                ),
            )
            cursor = conn.execute(
                "UPDATE ai_pending SET status='completed', finished_at=?, claim_token='', run_id=? "
                "WHERE id=? AND status='running' AND claim_token=?",
                (_now(), run_id, claimed["id"], claimed["claim_token"]),
            )
            if cursor.rowcount != 1:
                raise ValueError("模型请求已被取消或重复确认，结果未写入")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        run = self.get_run(run_id)
        if not run:
            raise ValueError("AI 运行写入失败")
        return run

    def finish_pending_and_create_next(
        self,
        claimed: dict[str, Any],
        *,
        next_messages: list[dict[str, str]],
        next_preview: str,
        next_request: dict[str, Any],
        next_send_digest: str,
        next_step: int,
        next_tool_history: list[dict[str, Any]],
        ttl_seconds: int = 600,
    ) -> dict[str, Any]:
        """Commit an intermediate observation step and its next confirmation together."""
        next_id = uuid.uuid4().hex[:12]
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._assert_claim_current(conn, claimed)
            self._insert_pending(
                conn,
                rid=next_id,
                record_id=claimed["record_id"],
                capability=claimed["capability"],
                payload=claimed["payload"],
                messages=next_messages,
                preview=next_preview,
                request=next_request,
                request_digest=claimed["request_digest"],
                config_digest=claimed["config_digest"],
                send_digest=next_send_digest,
                request_snapshot=claimed["request_snapshot"],
                config_snapshot=claimed["config_snapshot"],
                record_version=int(claimed["record_version"]),
                step=int(next_step),
                tool_history=next_tool_history,
                previous_pending_id=claimed["id"],
                ttl_seconds=ttl_seconds,
                context_digest=claimed["context_digest"],
            )
            cursor = conn.execute(
                "UPDATE ai_pending SET status='completed', finished_at=?, claim_token='', next_pending_id=? "
                "WHERE id=? AND status='running' AND claim_token=?",
                (_now(), next_id, claimed["id"], claimed["claim_token"]),
            )
            if cursor.rowcount != 1:
                raise ValueError("模型请求已被取消或重复确认，下一步未创建")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        next_pending = self.get_pending(next_id, claimed["record_id"])
        if not next_pending:
            raise ValueError("下一步待确认写入失败")
        return next_pending

    def recover_confirmation(self, rid: str, record_id: str) -> dict[str, Any]:
        """Follow durable links from a completed pending row without calling the model again."""
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM ai_pending WHERE id=? AND record_id=?", (rid, record_id)
            ).fetchone()
        if not row:
            raise ValueError("待确认请求不存在")
        current = dict(row)
        if current["status"] != "completed":
            raise ValueError(f"待确认请求状态为 {current['status']}，不能恢复")
        seen: set[str] = set()
        while True:
            if current["id"] in seen:
                raise ValueError("待确认恢复链存在循环")
            seen.add(current["id"])
            next_id = str(current.get("next_pending_id") or "")
            run_id = str(current.get("run_id") or "")
            if next_id:
                next_pending = self.get_pending(next_id, record_id)
                if not next_pending:
                    raise ValueError("恢复链接指向的下一步不存在")
                if next_pending["status"] == "completed":
                    current = next_pending
                    continue
                if next_pending["status"] in {"pending", "running"}:
                    return {"kind": "pending", "pending": next_pending}
                raise ValueError(f"下一步状态为 {next_pending['status']}，不能续接")
            if run_id:
                run = self.get_run(run_id)
                if not run:
                    raise ValueError("恢复链接指向的最终运行不存在")
                return {"kind": "run", "run": run}
            raise ValueError("已完成的确认没有持久恢复链接")

    def fail_pending(self, rid: str, error: str, token: str = "") -> None:
        with self._db() as conn:
            if token:
                conn.execute(
                    "UPDATE ai_pending SET status='failed', error=?, finished_at=?, claim_token='' "
                    "WHERE id=? AND status='running' AND claim_token=?",
                    (error[:1000], _now(), rid, token),
                )
            else:
                conn.execute(
                    "UPDATE ai_pending SET status='failed', error=?, finished_at=? WHERE id=?",
                    (error[:1000], _now(), rid),
                )
            conn.commit()

    def cancel_pending(self, rid: str, record_id: str) -> bool:
        with self._db() as conn:
            cursor = conn.execute(
                "UPDATE ai_pending SET status='cancelled', finished_at=? "
                "WHERE id=? AND record_id=? AND status='pending'",
                (_now(), rid, record_id),
            )
            conn.commit()
            return cursor.rowcount == 1

    def list_pending(self, record_id: str, limit: int = 10) -> list[dict[str, Any]]:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT id FROM ai_pending WHERE record_id = ? AND status='pending' "
                "ORDER BY created_at DESC LIMIT ?",
                (record_id, max(1, min(limit, 50))),
            ).fetchall()
        return [item for row in rows if (item := self.get_pending(row["id"], record_id))]

    # ---- AI runs ---------------------------------------------------------
    def save_run(
        self,
        record_id: str,
        capability: str,
        payload: dict[str, Any],
        output: dict[str, Any],
        *,
        provider: str = "local",
        model: str = "",
        latency_ms: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> dict[str, Any]:
        rid = uuid.uuid4().hex[:12]
        with self._db() as conn:
            conn.execute(
                "INSERT INTO ai_runs (id, record_id, capability, input, output, provider, model, "
                "latency_ms, input_tokens, output_tokens, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    rid,
                    record_id,
                    capability,
                    json.dumps(payload, ensure_ascii=False),
                    json.dumps(output, ensure_ascii=False),
                    provider,
                    model,
                    max(0, latency_ms),
                    max(0, input_tokens),
                    max(0, output_tokens),
                    _now(),
                ),
            )
            conn.commit()
        return self.get_run(rid)

    def get_run(self, rid: str) -> dict[str, Any] | None:
        with self._db() as conn:
            row = conn.execute("SELECT * FROM ai_runs WHERE id = ?", (rid,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["input"] = json.loads(data["input"])
        data["output"] = json.loads(data["output"])
        return data

    def list_runs(self, record_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._db() as conn:
            if record_id:
                rows = conn.execute(
                    "SELECT * FROM ai_runs WHERE record_id = ? ORDER BY created_at DESC LIMIT ?",
                    (record_id, max(1, min(limit, 200))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM ai_runs ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(limit, 200)),),
                ).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["input"] = json.loads(data["input"])
            data["output"] = json.loads(data["output"])
            result.append(data)
        return result

    def run_counts(self) -> dict[str, int]:
        with self._db() as conn:
            rows = conn.execute("SELECT provider, COUNT(*) AS count FROM ai_runs GROUP BY provider").fetchall()
        data = {"local": 0, "byok": 0}
        data.update({row["provider"]: int(row["count"]) for row in rows})
        data["total"] = sum(value for key, value in data.items() if key != "total")
        return data


