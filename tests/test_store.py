import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from app import domain
from app.store import Store


class MemoryGroveStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.tmp.name) / "app.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, subject="客户A", fact="偏好邮件", source="会议纪要"):
        payload = {"subject": subject, "fact": fact, "source": source}
        return self.store.save(domain.KIND, payload, domain.create(payload))

    def create(self, subject="客户A", fact="偏好邮件", source="会议纪要", supersedes_id=""):
        form = {"subject": subject, "fact": fact, "source": source, "supersedes_id": supersedes_id}
        target = self.store.get(supersedes_id) if supersedes_id else None
        return self.store.create_memory(form, expected_target_version=int(target["version"]) if target else None)

    def seed_filler(self, count, prefix):
        for index in range(count):
            payload = {"subject": f"{prefix}{index}", "fact": f"事实{index}", "source": "填充来源"}
            self.store.save(domain.KIND, payload, domain.create(payload))

    def attach_review(self, item):
        version = int(item["version"])
        result = {
            **item["result"],
            "review_state": "model_reviewed",
            "model_review": {
                "bound_version": version + 1,
                "context_digest": domain.context_digest(self.store.context_records()),
                "updated_at": "2026-12-09T00:00:00+00:00",
                "entries": {
                    "judge": {"run_id": "judge-run", "model": "synthetic", "created_at": "t", "output": {"verdict": "needs_tuning", "risk": "medium", "findings": [], "next_action": "处理冲突"}},
                    "generate": {"run_id": "generate-run", "model": "synthetic", "created_at": "t", "output": {"title": "方案", "body": "正文", "suggestions": [{"qid": item["id"], "suggestion": "核对来源"}]}},
                },
            },
        }
        return self.store.update_result(item["id"], result, expected_version=version)

    def test_atomic_create_supersedes_target_and_keeps_other_conflicts(self):
        a = self.create(fact="偏好电话")
        b = self.create(fact="偏好邮件")
        c = self.create(fact="偏好短信")
        persisted_a = self.store.get(a["id"])
        self.assertEqual(persisted_a["result"]["status"], "conflict")
        self.assertEqual(set(persisted_a["result"]["conflict_ids"]), {b["id"], c["id"]})
        replacement = self.create(fact="偏好微信", supersedes_id=a["id"])
        self.assertEqual(self.store.get(a["id"])["result"]["status"], "superseded")
        self.assertEqual(replacement["result"]["status"], "conflict")
        self.assertEqual(set(replacement["result"]["conflict_ids"]), {b["id"], c["id"]})
        self.assertNotEqual(replacement["result"]["conflict_with"], "")

    def test_resolve_one_conflict_does_not_clear_remaining(self):
        a = self.create(fact="一")
        b = self.create(fact="二")
        c = self.create(fact="三")
        self.assertEqual(set(c["result"]["conflict_ids"]), {a["id"], b["id"]})
        c = self.attach_review(c)
        updated = self.store.resolve_memory(c["id"], {"choice": "keep_new", "target_id": a["id"]}, expected_version=c["version"])
        self.assertEqual(updated["result"]["status"], "conflict")
        self.assertEqual(updated["result"]["conflict_ids"], [b["id"]])
        self.assertEqual(self.store.get(a["id"])["result"]["status"], "superseded")
        updated = self.attach_review(updated)
        final = self.store.resolve_memory(c["id"], {"choice": "keep_new", "target_id": b["id"]}, expected_version=updated["version"])
        self.assertEqual(final["result"]["status"], "active")
        self.assertEqual(final["result"]["conflict_ids"], [])

    def test_keep_old_and_retract_are_atomic(self):
        old = self.create(fact="旧")
        new = self.create(fact="新")
        new = self.attach_review(new)
        kept = self.store.resolve_memory(new["id"], {"choice": "keep_old"}, expected_version=new["version"])
        self.assertEqual(kept["result"]["status"], "superseded")
        self.assertEqual(self.store.get(old["id"])["result"]["status"], "active")
        third = self.create(subject="客户D", fact="第三")
        fourth = self.create(subject="客户D", fact="第四")
        fourth = self.attach_review(fourth)
        retracted = self.store.resolve_memory(fourth["id"], {"choice": "retract"}, expected_version=fourth["version"])
        self.assertEqual(retracted["result"]["status"], "superseded")
        self.assertEqual(self.store.get(third["id"])["result"]["status"], "active")

    def test_resolve_requires_current_adopted_model_review(self):
        old = self.create(fact="旧")
        new = self.create(fact="新")
        with self.assertRaisesRegex(ValueError, "判断与生成"):
            self.store.resolve_memory(new["id"], {"choice": "keep_new", "target_id": old["id"]}, expected_version=new["version"])
        self.assertEqual(self.store.get(new["id"])["result"]["status"], "conflict")
        self.assertEqual(self.store.get(old["id"])["result"]["status"], "conflict")

    def test_atomic_create_rolls_back_when_target_update_fails(self):
        old = self.create(fact="旧")
        before = len(self.store.list(domain.KIND, limit=500))
        with sqlite3.connect(self.store.path) as conn:
            conn.execute(
                "CREATE TRIGGER fail_target BEFORE UPDATE ON records "
                f"WHEN NEW.id = '{old['id']}' BEGIN SELECT RAISE(ABORT, 'boom'); END"
            )
            conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.create(fact="新", supersedes_id=old["id"])
        self.assertEqual(self.store.get(old["id"])["result"]["status"], "active")
        self.assertEqual(len(self.store.list(domain.KIND, limit=500)), before)

    def test_atomic_create_rolls_back_when_reconcile_update_fails(self):
        first = self.create(fact="旧一")
        second = self.create(fact="旧二")
        before = {item["id"]: item["version"] for item in self.store.list(domain.KIND, limit=500)}
        with sqlite3.connect(self.store.path) as conn:
            conn.execute(
                "CREATE TRIGGER fail_reconcile BEFORE UPDATE ON records "
                f"WHEN NEW.id = '{first['id']}' BEGIN SELECT RAISE(ABORT, 'boom'); END"
            )
            conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.create(fact="新三")
        after = {item["id"]: item["version"] for item in self.store.list(domain.KIND, limit=500)}
        self.assertEqual(before, after)
        self.assertEqual(self.store.get(first["id"])["result"]["status"], "conflict")
        self.assertEqual(self.store.get(second["id"])["result"]["status"], "conflict")

    def test_concurrent_create_does_not_leave_two_active_facts(self):
        barrier = threading.Barrier(2)
        errors = []

        def worker(fact):
            try:
                barrier.wait(timeout=5)
                self.create(fact=fact)
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(fact,)) for fact in ("并发一", "并发二")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertFalse(errors)
        items = [item for item in self.store.list(domain.KIND, limit=500) if item["result"].get("subject") == "客户A"]
        self.assertEqual(len(items), 2)
        self.assertTrue(all(item["result"]["status"] == "conflict" for item in items))
        self.assertEqual(sum(1 for item in items if item["result"]["status"] == "active"), 0)

    def test_concurrent_resolve_has_one_winner_without_partial_state(self):
        old = self.create(fact="旧")
        new = self.create(fact="新")
        new = self.attach_review(new)
        barrier = threading.Barrier(2)
        outcomes = []

        def worker():
            try:
                barrier.wait(timeout=5)
                self.store.resolve_memory(
                    new["id"],
                    {"choice": "keep_new", "target_id": old["id"]},
                    expected_version=new["version"],
                )
                outcomes.append("ok")
            except ValueError as exc:
                outcomes.append(str(exc))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(outcomes.count("ok"), 1)
        self.assertEqual(len(outcomes), 2)
        self.assertNotIn("active", [self.store.get(old["id"])["result"]["status"]])
        self.assertEqual(self.store.get(new["id"])["result"]["status"], "active")
        self.assertEqual(self.store.get(new["id"])["result"]["conflict_ids"], [])

    def test_resolve_rejects_stale_version_without_partial_change(self):
        old = self.create(fact="旧")
        new = self.create(fact="新")
        new = self.attach_review(new)
        stale_version = int(new["version"])
        self.store.update_result(new["id"], {**new["result"], "memo": "changed"}, expected_version=stale_version)
        with self.assertRaisesRegex(ValueError, "发生变化"):
            self.store.resolve_memory(new["id"], {"choice": "keep_new", "target_id": old["id"]}, expected_version=stale_version)
        self.assertEqual(self.store.get(old["id"])["result"]["status"], "conflict")
        self.assertEqual(self.store.get(new["id"])["result"]["status"], "conflict")

    def test_context_digest_changes_when_related_set_changes(self):
        self.save()
        before = self.store.context_digest()
        self.store.create_memory({"subject": "客户A", "fact": "偏好微信", "source": "新来源"})
        self.assertNotEqual(self.store.context_digest(), before)

    def test_context_snapshot_covers_records_beyond_ui_limit(self):
        self.create(subject="边界客户", fact="旧事实")
        self.create(subject="边界客户", fact="新事实")
        self.seed_filler(498, "边界填充")
        self.assertEqual(len(self.store.context_records()), 500)
        self.assertEqual(len(self.store.list(domain.KIND, limit=500)), 500)
        self.assertEqual(self.store.context_digest(), domain.context_digest(self.store.context_records()))

        self.seed_filler(1, "边界溢出")
        self.assertEqual(len(self.store.context_records()), 501)
        self.assertEqual(len(self.store.list(domain.KIND, limit=500)), 500)
        self.assertEqual(self.store.dashboard()["total"], 501)
        ui_ids = {item["id"] for item in self.store.list(domain.KIND, limit=500)}
        overflow = next(item for item in self.store.context_records() if item["id"] not in ui_ids)
        before = self.store.context_digest()
        self.store.update_result(
            overflow["id"],
            {**overflow["result"], "memo": "超过UI上限但必须进入摘要"},
            expected_version=int(overflow["version"]),
        )
        self.assertNotEqual(self.store.context_digest(), before)

    def test_pending_claim_rejects_context_change(self):
        item = self.save()
        self.configure_byok()
        pending = self.make_pending(item)
        self.store.create_memory({"subject": "客户B", "fact": "另一主题", "source": "新来源"})
        with self.assertRaisesRegex(ValueError, "作废"):
            self.claim(pending, item)
        self.assertEqual(self.store.get_pending(pending["id"])["status"], "stale")

    def configure_byok(self, limit=20, model="gpt-test"):
        self.store.save_settings(
            {
                "mode": "byok",
                "base_url": "https://example.test/v1",
                "model_name": model,
                "timeout_seconds": 10,
                "max_output_tokens": 200,
                "daily_limit": limit,
            },
            api_key="sk-test-secret-123456",
        )

    def make_pending(self, item, capability="judge", messages=None):
        messages = messages or [{"role": "user", "content": "hello"}]
        ctx = self.store.config_context()
        request = {
            "endpoint": "https://example.test/v1/chat/completions",
            "model": ctx["settings"]["model_name"],
            "messages": messages,
            "max_tokens": int(ctx["settings"]["max_output_tokens"]),
            "timeout": int(ctx["settings"]["timeout_seconds"]),
        }
        snapshot = domain.snapshot(item["result"])
        return self.store.create_pending(
            record_id=item["id"],
            capability=capability,
            payload={},
            messages=messages,
            preview="preview",
            request=request,
            request_digest=domain.digest(snapshot),
            config_digest=ctx["config_digest"],
            send_digest=domain.digest(messages),
            request_snapshot=snapshot,
            config_snapshot=ctx["config_snapshot"],
            record_version=int(item["version"]),
            context_digest=self.store.context_digest(),
        )

    def claim(self, pending, item):
        return self.store.claim_pending(
            pending["id"],
            item["id"],
            request_digest=pending["request_digest"],
            config_digest=pending["config_digest"],
            send_digest=domain.digest(pending["messages"]),
            record_version=int(item["version"]),
        )

    def test_schema_is_version_five(self):
        with sqlite3.connect(self.store.path) as conn:
            version = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_pending)")}
        self.assertEqual(version, 5)
        self.assertTrue({"next_pending_id", "previous_pending_id", "run_id", "claim_token", "record_version", "context_digest"} <= columns)

    def test_save_and_conditional_update(self):
        item = self.save()
        self.assertEqual(item["version"], 0)
        updated = self.store.update_result(item["id"], {**item["result"], "memo": "x"}, expected_version=0)
        self.assertEqual(updated["version"], 1)
        with self.assertRaisesRegex(ValueError, "发生变化"):
            self.store.update_result(item["id"], item["result"], expected_version=0)

    def test_supersede_links_old_record(self):
        old = self.save(fact="偏好电话")
        new = self.save(fact="偏好邮件")
        result = self.store.supersede(old["id"], new["id"], expected_version=old["version"])
        self.assertEqual(result["result"]["status"], "superseded")
        self.assertEqual(result["result"]["superseded_by"], new["id"])
        self.assertEqual(result["version"], 1)

    def test_settings_encrypt_key_and_bump_generation(self):
        self.configure_byok()
        settings = self.store.get_settings()
        self.assertEqual(settings["mode"], "byok")
        self.assertTrue(settings["api_key_saved"])
        self.assertEqual(len(settings["api_key_fingerprint"]), 12)
        self.assertEqual(settings["settings_generation"], 1)
        with sqlite3.connect(self.store.path) as conn:
            raw = conn.execute("SELECT value FROM settings WHERE key='api_key_ciphertext'").fetchone()[0]
        self.assertNotIn("sk-test-secret-123456", raw)
        self.assertTrue(raw.startswith("v1."))

    def test_pending_claim_binds_config_and_record_version(self):
        item = self.save()
        self.configure_byok()
        pending = self.make_pending(item)
        claimed = self.claim(pending, item)
        self.assertEqual(claimed["status"], "running")
        self.assertEqual(self.store.remote_attempts_today(), 1)
        with self.assertRaises(ValueError):
            self.claim(pending, item)

    def test_config_drift_marks_pending_stale(self):
        item = self.save()
        self.configure_byok()
        pending = self.make_pending(item)
        self.store.save_settings(
            {
                "mode": "byok",
                "base_url": "https://example.test/v1",
                "model_name": "gpt-changed",
                "timeout_seconds": 10,
                "max_output_tokens": 200,
                "daily_limit": 20,
            },
            api_key="sk-test-secret-123456",
        )
        with self.assertRaisesRegex(ValueError, "作废"):
            self.claim(pending, item)
        self.assertEqual(self.store.get_pending(pending["id"])["status"], "stale")

    def test_record_change_marks_pending_stale(self):
        item = self.save()
        self.configure_byok()
        pending = self.make_pending(item)
        self.store.update_result(item["id"], {**item["result"], "memo": "changed"}, expected_version=0)
        with self.assertRaisesRegex(ValueError, "作废"):
            self.claim(pending, item)
        self.assertEqual(self.store.get_pending(pending["id"])["status"], "stale")

    def test_daily_budget_is_enforced_for_attempts(self):
        item = self.save()
        self.configure_byok(limit=1)
        first = self.make_pending(item)
        self.claim(first, item)
        second = self.make_pending(item)
        with self.assertRaisesRegex(ValueError, "上限"):
            self.claim(second, item)

    def test_finish_pending_and_recover_run(self):
        item = self.save()
        self.configure_byok()
        pending = self.make_pending(item)
        claimed = self.claim(pending, item)
        run = self.store.finish_pending(
            claimed,
            {"verdict": "usable", "risk": "low", "findings": [], "missing": [], "next_action": "ok"},
            model="gpt-test",
            latency_ms=12,
            input_tokens=3,
            output_tokens=4,
        )
        self.assertEqual(run["capability"], "judge")
        recovered = self.store.recover_confirmation(pending["id"], item["id"])
        self.assertEqual(recovered["kind"], "run")
        self.assertEqual(recovered["run"]["id"], run["id"])
        self.assertEqual(self.store.get_pending(pending["id"])["status"], "completed")

    def test_intermediate_step_and_next_pending_are_atomic(self):
        item = self.save()
        self.configure_byok()
        pending = self.make_pending(item, capability="observe", messages=[{"role": "user", "content": "step"}])
        claimed = self.claim(pending, item)
        next_messages = [{"role": "user", "content": "next"}]
        next_pending = self.store.finish_pending_and_create_next(
            claimed,
            next_messages=next_messages,
            next_preview="next preview",
            next_request={
                "endpoint": "https://example.test/v1/chat/completions",
                "model": "gpt-test",
                "messages": next_messages,
                "max_tokens": 200,
                "timeout": 10,
            },
            next_send_digest=domain.digest(next_messages),
            next_step=1,
            next_tool_history=[{"tool": "list_conflicts"}],
        )
        self.assertEqual(next_pending["previous_pending_id"], pending["id"])
        self.assertEqual(next_pending["step"], 1)
        recovered = self.store.recover_confirmation(pending["id"], item["id"])
        self.assertEqual(recovered["kind"], "pending")
        self.assertEqual(recovered["pending"]["id"], next_pending["id"])

    def test_run_counts_groups_by_provider(self):
        item = self.save()
        self.store.save_run(item["id"], "judge", {}, {"verdict": "usable"}, provider="local", model="local")
        self.store.save_run(item["id"], "judge", {}, {"verdict": "usable"}, provider="byok", model="gpt-test")
        self.assertEqual(self.store.run_counts(), {"local": 1, "byok": 1, "total": 2})

    def test_memo_uses_expected_version(self):
        item = self.save()
        updated = self.store.save_memo(item["id"], "先保留", expected_version=0)
        self.assertEqual(updated["result"]["memo"], "先保留")
        self.assertEqual(updated["version"], 1)


if __name__ == "__main__":
    unittest.main()
