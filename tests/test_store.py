import sqlite3
import tempfile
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

    def test_schema_is_version_four(self):
        with sqlite3.connect(self.store.path) as conn:
            version = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_pending)")}
        self.assertEqual(version, 4)
        self.assertTrue({"next_pending_id", "previous_pending_id", "run_id", "claim_token", "record_version"} <= columns)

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
