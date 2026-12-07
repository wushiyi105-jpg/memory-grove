import tempfile
import unittest
from pathlib import Path

from app import ai, domain
from app.model import ModelResult
from app.store import Store


class FakeGateway:
    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = []

    def complete(self, *, base_url, api_key, model, messages, max_tokens, timeout):
        self.calls.append({"base_url": base_url, "api_key": api_key, "model": model, "messages": messages})
        content = self.contents.pop(0) if self.contents else '{"action":"finish","args":{},"reason":"done"}'
        return ModelResult(content=content, input_tokens=10, output_tokens=5, latency_ms=7)


class MemoryGroveAITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.tmp.name) / "app.db"))
        payload = {"subject": "客户A", "fact": "偏好邮件", "source": "会议纪要"}
        self.item = self.store.save(domain.KIND, payload, domain.create(payload))

    def tearDown(self):
        self.tmp.cleanup()

    def configure_byok(self, model="gpt-test"):
        self.store.save_settings(
            {
                "mode": "byok",
                "base_url": "https://example.test/v1",
                "model_name": model,
                "timeout_seconds": 10,
                "max_output_tokens": 200,
                "daily_limit": 20,
            },
            api_key="sk-test-secret",
        )

    def test_local_judge_creates_run_without_pending(self):
        outcome = ai.preview(self.store, self.item, "judge")
        self.assertEqual(outcome["kind"], "run")
        self.assertEqual(outcome["run"]["output"]["verdict"], "usable")
        self.assertFalse(self.store.list_pending(self.item["id"]))

    def test_local_observe_has_three_steps_for_clean_memory(self):
        outcome = ai.preview(self.store, self.item, "observe")
        self.assertEqual(outcome["kind"], "run")
        self.assertEqual([step["tool"] for step in outcome["run"]["output"]["steps"]], ["list_conflicts", "source_policy", "finish"])
        self.assertEqual(outcome["run"]["output"]["branch"], "clean")

    def test_byok_preview_creates_pending_without_network(self):
        self.configure_byok()
        outcome = ai.preview(self.store, self.item, "explain")
        self.assertEqual(outcome["kind"], "pending")
        self.assertEqual(outcome["pending"]["status"], "pending")
        self.assertEqual(self.store.run_counts()["total"], 0)

    def test_confirm_judge_writes_run_and_does_not_require_real_network(self):
        self.configure_byok()
        pending = ai.preview(self.store, self.item, "judge")["pending"]
        fake = FakeGateway(['{"verdict":"usable","risk":"low","confidence":0.9,"findings":[],"missing":[],"next_action":"继续"}'])
        outcome = ai.confirm(self.store, pending["id"], self.item, gateway=fake)
        self.assertEqual(outcome["kind"], "run")
        self.assertEqual(outcome["run"]["output"]["verdict"], "usable")
        self.assertEqual(fake.calls[0]["api_key"], "sk-test-secret")
        self.assertEqual(self.store.run_counts(), {"local": 0, "byok": 1, "total": 1})

    def test_observe_chain_uses_tool_results_and_atomic_next_pending(self):
        old_payload = {"subject": "客户A", "fact": "偏好电话", "source": "旧纪要"}
        old = self.store.save(domain.KIND, old_payload, domain.create(old_payload))
        conflict_payload = {"subject": "客户A", "fact": "偏好邮件", "source": "新纪要"}
        conflict = self.store.save(domain.KIND, conflict_payload, domain.create(conflict_payload, existing=[old]))
        self.assertEqual(conflict["result"]["status"], "conflict")
        self.configure_byok()
        pending = ai.preview(self.store, conflict, "observe")["pending"]
        fake = FakeGateway(
            [
                '{"action":"list_conflicts","args":{},"reason":"scan"}',
                '{"action":"fact_detail","args":{"id":"' + old["id"] + '"},"reason":"detail"}',
                '{"action":"source_policy","args":{},"reason":"policy"}',
                '{"action":"finish","args":{},"reason":"done"}',
            ]
        )
        outcome = ai.confirm(self.store, pending["id"], conflict, gateway=fake)
        self.assertEqual(outcome["kind"], "pending")
        self.assertEqual(outcome["step"], 1)
        outcome = ai.confirm(self.store, outcome["pending"]["id"], conflict, gateway=fake)
        self.assertEqual(outcome["kind"], "pending")
        outcome = ai.confirm(self.store, outcome["pending"]["id"], conflict, gateway=fake)
        self.assertEqual(outcome["kind"], "pending")
        outcome = ai.confirm(self.store, outcome["pending"]["id"], conflict, gateway=fake)
        self.assertEqual(outcome["kind"], "run")
        steps = outcome["run"]["output"]["steps"]
        self.assertEqual([step["tool"] for step in steps], ["list_conflicts", "fact_detail", "source_policy", "finish"])
        self.assertEqual(steps[1]["args"]["id"], old["id"])

    def test_completed_pending_recover_does_not_call_model_again(self):
        self.configure_byok()
        pending = ai.preview(self.store, self.item, "judge")["pending"]
        fake = FakeGateway(['{"verdict":"usable","risk":"low","confidence":0.9,"findings":[],"missing":[],"next_action":"继续"}'])
        first = ai.confirm(self.store, pending["id"], self.item, gateway=fake)
        calls = len(fake.calls)
        recovered = ai.confirm(self.store, pending["id"], self.item, gateway=fake)
        self.assertEqual(recovered["kind"], "run")
        self.assertEqual(recovered["run"]["id"], first["run"]["id"])
        self.assertEqual(len(fake.calls), calls)

    def test_config_change_after_pending_prevents_send(self):
        self.configure_byok()
        pending = ai.preview(self.store, self.item, "judge")["pending"]
        self.configure_byok(model="gpt-changed")
        with self.assertRaisesRegex(ValueError, "作废"):
            ai.confirm(self.store, pending["id"], self.item, gateway=FakeGateway([]))
        self.assertEqual(self.store.get_pending(pending["id"])["status"], "stale")

    def test_parse_output_rejects_unknown_observe_tool(self):
        with self.assertRaisesRegex(ai.AIError, "未登记工具"):
            ai.parse_output("observe", '{"action":"delete_all","args":{}}')
        with self.assertRaisesRegex(ai.AIError, "JSON"):
            ai.parse_output("judge", "not json")

    def test_preview_requires_memory_kind(self):
        with self.assertRaisesRegex(ValueError, "记忆不存在"):
            ai.preview(self.store, {"id": "x", "kind": "other"}, "judge")


if __name__ == "__main__":
    unittest.main()
